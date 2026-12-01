"""Recording state machine, audio release, storage helpers, and the sweep (Story 31.2)."""
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.db.repositories.models import SourceRecording
from app.services import recordings as svc
from app.services.clipping_limits import (
    DEFAULT_CLIPPING_LIMITS,
    OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES,
    get_clipping_limits,
)


def _storage(remaining=None):
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(patch.object(svc.supabase_storage, "storage_configured", return_value=True))
    stack.enter_context(patch.object(svc.supabase_storage, "list_files", AsyncMock(return_value=remaining or [])))
    return stack


def _rec(status="created", parts=None, **kw):
    return SourceRecording(
        id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(), file_name="a.mp4", byte_size=1,
        duration_seconds=10.0, width=2, height=2, container="mp4", has_audio=True,
        fingerprint="v1:1:" + "0" * 64, status=status, audio_parts=parts or [],
        created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 1), **kw,
    )


# ── State machine ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "current, target, ok",
    [
        ("created", "audio_uploading", True),
        ("created", "failed", True),
        ("created", "audio_ready", False),
        ("audio_uploading", "audio_ready", True),
        ("audio_uploading", "failed", True),
        ("audio_ready", "audio_expired", True),
        ("audio_ready", "failed", False),
        ("audio_ready", "audio_uploading", False),
        ("audio_expired", "audio_uploading", True),
        ("failed", "audio_uploading", True),
        ("failed", "audio_ready", False),
    ],
)
def test_transitions(current, target, ok):
    rec = _rec(status=current)
    if ok:
        svc.transition(rec, target, reason="cancelled")
        assert rec.status == target
        assert rec.failure_reason == ("cancelled" if target == "failed" else None)
    else:
        with pytest.raises(svc.InvalidTransitionError):
            svc.transition(rec, target)


def test_every_in_progress_status_can_fail():
    """CNFR-1: nothing can be left in progress."""
    for status in svc.IN_PROGRESS_STATUSES:
        assert svc.can_transition(status, "failed")


def test_part_paths_are_tenant_scoped():
    cid, rid = uuid.uuid4(), uuid.uuid4()
    assert svc.part_object_path(cid, rid, 3, "webm") == f"{cid}/{rid}/part-003.webm"


# ── Release ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status, reason, expected",
    [
        ("audio_ready", "expired", "audio_expired"),
        ("audio_uploading", "cancelled", "failed"),
        ("created", "upload_timed_out", "failed"),
        ("audio_ready", "transcribed", "audio_ready"),
        ("failed", "deleted", "failed"),
    ],
)
async def test_release_deletes_audio_and_moves_status(status, reason, expected):
    rec = _rec(status=status, parts=[{"index": 0}], audio_ready_at=datetime(2026, 1, 1))
    with _storage(), patch.object(svc.supabase_storage, "delete_prefix", AsyncMock(return_value=1)) as dp:
        await svc.release_recording_audio(rec, reason=reason)
    dp.assert_awaited_once_with("recording-audio", f"{rec.client_id}/{rec.id}")
    assert rec.status == expected
    assert rec.audio_parts == []
    assert rec.audio_deleted_at is not None


@pytest.mark.asyncio
async def test_release_keeps_unconfirmed_parts_when_objects_remain():
    """A delete that leaves objects keeps the bookkeeping so the sweep retries it."""
    rec = _rec(status="audio_uploading", parts=[{"index": 0, "confirmed_at": "x"}])
    with _storage(remaining=[{"name": "part-000.webm", "id": "1"}]), patch.object(
        svc.supabase_storage, "delete_prefix", AsyncMock(return_value=0)
    ):
        await svc.release_recording_audio(rec, reason="cancelled")
    assert rec.status == "failed"
    assert rec.audio_parts == [{"index": 0, "confirmed_at": None}]


@pytest.mark.asyncio
async def test_delete_audio_objects_reports_listing_errors():
    with _storage(), patch.object(svc.supabase_storage, "delete_prefix", AsyncMock(side_effect=RuntimeError("x"))):
        assert await svc.delete_audio_objects(uuid.uuid4(), uuid.uuid4()) is False


# ── Limits ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_default_limits_hook_and_margin():
    # Story 31.11: a db that cannot be read fails closed to the "unverified"
    # tier; the audio part sizing is the same for every tier.
    limits = await get_clipping_limits(AsyncMock(), uuid.uuid4())
    assert limits.plan_key == "unverified" and limits.monthly_transcription_seconds == 0
    assert limits.max_audio_part_bytes == DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes
    assert limits.max_audio_part_bytes <= OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES * 0.85
    # A 600 s WAV part (16 kHz mono 16-bit) fits under the part cap.
    assert 600 * 16000 * 2 + 44 < limits.max_audio_part_bytes


# ── Sweep ─────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sweep_fails_stale_uploads_and_expires_old_audio():
    from app.workers import recording_cleanup

    stale = _rec(status="audio_uploading", parts=[{"index": 0}])
    old = _rec(status="audio_ready", parts=[{"index": 0}], audio_ready_at=datetime(2026, 1, 1))
    leftover = _rec(status="failed", parts=[{"index": 0}])
    db = _sweep_db([[stale], [], [old], [leftover]])
    with _storage(), patch.object(svc.supabase_storage, "delete_prefix", AsyncMock(return_value=1)):
        counts = await recording_cleanup.sweep_recordings(db)
    assert counts == {"stale_uploads": 1, "stale_transcriptions": 0, "expired_audio": 1, "leftover_audio": 1}
    assert stale.status == "failed" and stale.failure_reason == "upload_timed_out"
    assert old.status == "audio_expired"
    assert leftover.audio_parts == []
    assert db.commit.await_count == 3


@pytest.mark.asyncio
async def test_sweep_continues_after_a_failing_row():
    from app.workers import recording_cleanup

    a, b = _rec(status="created"), _rec(status="created")
    db = _sweep_db([[a, b], [], [], []])
    calls = {"n": 0}

    async def flaky(*_args, **_kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return 0

    with patch.object(recording_cleanup, "release_recording_audio", side_effect=flaky), patch.object(
        recording_cleanup, "sentry_sdk"
    ):
        counts = await recording_cleanup.sweep_recordings(db)
    assert counts["stale_uploads"] == 1
    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_sweep_skips_a_row_locked_or_changed_meanwhile():
    from app.workers import recording_cleanup

    a = _rec(status="created")
    db = _sweep_db([[a], [], [], []], gone={a.id})
    with patch.object(recording_cleanup, "release_recording_audio", AsyncMock()) as release:
        counts = await recording_cleanup.sweep_recordings(db)
    release.assert_not_awaited()
    assert counts["stale_uploads"] == 0


def _where(stmt) -> str:
    from sqlalchemy.dialects import postgresql

    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_sweep_statements_select_the_right_rows():
    """Each phase's predicate: statuses, column, direction, and cutoff."""
    from app.workers import recording_cleanup

    seen = []
    db = _sweep_db([[], [], [], []], record=seen)
    fixed = datetime(2026, 11, 30, 12, 0, 0)
    calls = []

    def fake_hours_ago(hours):
        calls.append(hours)
        return fixed

    import asyncio

    with patch.object(recording_cleanup, "hours_ago", side_effect=fake_hours_ago):
        asyncio.run(recording_cleanup.sweep_recordings(db))
    stale, transcribing, expired, leftover = (_where(s) for s in seen)
    assert calls == [recording_cleanup.STALE_UPLOAD_HOURS, recording_cleanup.AUDIO_RETENTION_HOURS]
    assert "status IN ('audio_uploading', 'created')" in stale
    assert "updated_at <= '2026-11-30 12:00:00'" in stale
    assert "status = 'transcribing'" in transcribing and "updated_at <=" in transcribing
    assert "status IN ('audio_ready', 'transcription_failed')" in expired
    assert "audio_ready_at <= '2026-11-30 12:00:00'" in expired
    assert "status IN ('failed', 'audio_expired', 'transcribed')" in leftover
    assert "jsonb_array_length(source_recordings.audio_parts) > 0" in leftover
    assert all("LIMIT 50" in w for w in (stale, transcribing, expired, leftover))


def _sweep_db(phases, gone=frozenset(), record=None):
    """A session whose id queries return each phase's rows and whose per-row
    locked re-select returns that row (or nothing for ids in ``gone``)."""
    phases = list(phases)
    by_id = {}
    db = AsyncMock()

    async def execute(stmt):
        pass
        if getattr(stmt, "_for_update_arg", None) is not None:
            # Locked re-select of one row.
            rid = stmt.whereclause.clauses[-1].right.value
            row = None if rid in gone else by_id.get(rid)
            return MagicMock(**{"scalars.return_value.first.return_value": row})
        if record is not None:
            record.append(stmt)
        rows = phases.pop(0)
        for r in rows:
            by_id[r.id] = r

        return MagicMock(**{"all.return_value": [(r.id,) for r in rows]})

    db.execute = AsyncMock(side_effect=execute)
    return db


def test_sweep_is_scheduled_hourly():
    import importlib.util
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "app" / "scheduler" / "scheduler.py").read_text(encoding="utf-8")
    assert "recording_audio_sweep" in src and 'id="recording_audio_sweep"' in src
    assert importlib.util.find_spec("app.workers.recording_cleanup") is not None


# ── Storage helpers ───────────────────────────────────────────────────────────


class _FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def _do(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.responses.pop(0)

    async def post(self, url, **kw):
        return await self._do("POST", url, **kw)

    async def put(self, url, **kw):
        return await self._do("PUT", url, **kw)

    async def get(self, url, **kw):
        return await self._do("GET", url, **kw)


def _resp(status, json=None, text=""):
    return httpx.Response(status, json=json, request=httpx.Request("GET", "https://x")) if json is not None else httpx.Response(
        status, text=text, request=httpx.Request("GET", "https://x")
    )


@pytest.fixture
def configured():
    from app.integrations import supabase_storage as st

    with patch.object(st.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
        st.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
    ):
        st._ensured_private_buckets.clear()
        yield st


@pytest.mark.asyncio
async def test_signed_upload_url_is_absolute_and_upserts(configured):
    st = configured
    fake = _FakeHttp([_resp(200, {"url": "/object/upload/sign/recording-audio/c/r/part-000.webm?token=abc"})])
    with patch.object(st.httpx, "AsyncClient", return_value=fake):
        url = await st.create_signed_upload_url("recording-audio", "c/r/part-000.webm")
    assert url == "https://proj.supabase.co/storage/v1/object/upload/sign/recording-audio/c/r/part-000.webm?token=abc"
    method, called, kw = fake.calls[0]
    assert method == "POST" and called.endswith("/storage/v1/object/upload/sign/recording-audio/c/r/part-000.webm")
    assert kw["headers"]["x-upsert"] == "true"


@pytest.mark.asyncio
async def test_signed_upload_url_without_token_raises(configured):
    st = configured
    fake = _FakeHttp([_resp(200, {"url": "/object/upload/sign/b/p"})])
    with patch.object(st.httpx, "AsyncClient", return_value=fake):
        with pytest.raises(RuntimeError):
            await st.create_signed_upload_url("b", "p")


@pytest.mark.asyncio
async def test_object_info_shapes(configured):
    st = configured
    fake = _FakeHttp([
        _resp(200, {"size": 12, "content_type": "audio/webm"}),
        _resp(200, {"metadata": {"size": "7", "mimetype": "audio/wav"}}),
        _resp(404, {"error": "not found"}),
    ])
    with patch.object(st.httpx, "AsyncClient", return_value=fake):
        assert await st.object_info("b", "p") == {"size": 12, "content_type": "audio/webm"}
        assert await st.object_info("b", "p") == {"size": 7, "content_type": "audio/wav"}
        assert await st.object_info("b", "p") is None


@pytest.mark.asyncio
async def test_private_bucket_created_with_limits_once(configured):
    st = configured
    fake = _FakeHttp([_resp(409, {"error": "exists"}), _resp(200, {"message": "ok"})])
    with patch.object(st.httpx, "AsyncClient", return_value=fake):
        await st.ensure_private_bucket("recording-audio", file_size_limit=10, allowed_mime_types=["audio/webm"])
        await st.ensure_private_bucket("recording-audio", file_size_limit=10, allowed_mime_types=["audio/webm"])
    assert [c[0] for c in fake.calls] == ["POST", "PUT"]
    body = fake.calls[0][2]["json"]
    assert body["public"] is False and body["file_size_limit"] == 10


@pytest.mark.asyncio
async def test_storage_helpers_refuse_when_not_configured():
    from app.integrations import supabase_storage as st

    with patch.object(st.settings, "SUPABASE_URL", ""):
        with pytest.raises(st.StorageNotConfiguredError):
            await st.create_signed_upload_url("b", "p")
        with pytest.raises(st.StorageNotConfiguredError):
            await st.object_info("b", "p")
