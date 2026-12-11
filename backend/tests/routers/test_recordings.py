"""Source recording routes (Story 31.2): ownership, limits, fingerprint match,
upload plan and signed targets, part confirmation, completion, cancel, delete.

Route functions are called directly with a mocked session and patched
repository and storage calls (no database, no network).
"""
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from app.db.repositories.models import SourceRecording
from app.schemas.recording import AudioPartSpec, AudioUploadPlan, RecordingCreate, RecordingResponse
from app.services.clipping_limits import DEFAULT_CLIPPING_LIMITS

R = "app.routers.recordings"
FP = "v1:1000:" + "ab" * 32


def _client(user_id):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id
    return c


def _user(user_id):
    return {"user_id": str(user_id)}


def _recording(client_id, user_id, **kw):
    now = datetime(2026, 11, 30, 12, 0, 0)
    data = dict(
        id=uuid.uuid4(), client_id=client_id, user_id=user_id, file_name="talk.mp4", byte_size=1000,
        duration_seconds=1300.0, width=1920, height=1080, frame_rate=30.0, container="mp4",
        video_codec="avc", audio_codec="aac", has_audio=True, fingerprint=FP, status="created",
        audio_parts=[], created_at=now, updated_at=now,
    )
    data.update(kw)
    return SourceRecording(**data)


def _create_body(**kw):
    data = dict(
        file_name="talk.mp4", byte_size=1000, duration_seconds=1300.0, width=1920, height=1080,
        frame_rate=29.97, container="mp4", video_codec="avc", audio_codec="aac", has_audio=True,
        fingerprint=FP,
    )
    data.update(kw)
    return RecordingCreate(**data)


def _plan(fmt="opus-webm", sizes=(500_000, 500_000, 300_000)):
    parts, start = [], 0.0
    durations = [600.0, 600.0, 100.0][: len(sizes)]
    for i, (size, dur) in enumerate(zip(sizes, durations)):
        parts.append(AudioPartSpec(index=i, start_seconds=start, duration_seconds=dur, byte_size=size))
        start += dur
    return AudioUploadPlan(format=fmt, sample_rate=16000, parts=parts)


@pytest.fixture
def owner():
    user_id = uuid.uuid4()
    client = _client(user_id)
    return user_id, client


@pytest.fixture
def db():
    session = AsyncMock()
    session.add = MagicMock()
    return session


# ── Ownership ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_foreign_client_is_404(owner, db):
    from app.routers.recordings import list_client_recordings

    _, client = owner
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        with pytest.raises(HTTPException) as exc:
            await list_client_recordings(client.id, _user(uuid.uuid4()), db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_missing_client_is_404(db):
    from app.routers.recordings import get_recording_limits

    with patch(f"{R}.get_client", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await get_recording_limits(uuid.uuid4(), _user(uuid.uuid4()), db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_invalid_session_is_401(db):
    from app.routers.recordings import list_client_recordings

    with pytest.raises(HTTPException) as exc:
        await list_client_recordings(uuid.uuid4(), {"user_id": "nope"}, db)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_recording_of_another_client_is_404(owner, db):
    """The recording lookup is scoped by client id, so another tenant's id finds nothing."""
    from app.routers.recordings import get_client_recording

    user_id, client = owner
    get_rec = AsyncMock(return_value=None)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", get_rec):
        with pytest.raises(HTTPException) as exc:
            await get_client_recording(client.id, uuid.uuid4(), _user(user_id), db)
    assert exc.value.status_code == 404
    assert get_rec.await_args.args[1] == client.id


# ── Limits and create ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_limits_come_from_the_config_module(owner, db):
    from app.routers.recordings import get_recording_limits

    from app.services.clipping_limits import clipping_limits_for_tier

    user_id, client = owner
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch("app.services.subscription_service.get_clipping_tier", AsyncMock(return_value="starter")),
    ):
        res = await get_recording_limits(client.id, _user(user_id), db)
    # Story 31.11: the plan sets the duration (starter: 2 hours).
    assert res.max_recording_seconds == clipping_limits_for_tier("starter").max_recording_seconds == 7200
    assert res.max_audio_part_bytes == DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes
    assert res.sample_rate == 16000


@pytest.mark.asyncio
async def test_create_registers_metadata_only(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    db.refresh = AsyncMock()
    response = Response()
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch(f"{R}.count_recordings", AsyncMock(return_value=0)),
    ):
        res = await create_recording(client.id, _create_body(), response, _user(user_id), db)
    added = db.add.call_args.args[0]
    assert isinstance(added, SourceRecording)
    assert added.client_id == client.id and added.user_id == user_id
    assert added.fingerprint == FP and added.status == "created"
    db.commit.assert_awaited_once()
    assert res.status == "created"


@pytest.mark.asyncio
async def test_create_with_known_fingerprint_reopens_existing(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    existing = _recording(client.id, user_id, status="audio_ready")
    response = Response()
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=existing)),
    ):
        res = await create_recording(client.id, _create_body(), response, _user(user_id), db)
    assert res.id == existing.id
    assert response.status_code == 200
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_create_rejects_no_audio(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        with pytest.raises(HTTPException) as exc:
            await create_recording(client.id, _create_body(has_audio=False), Response(), _user(user_id), db)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "NO_AUDIO_TRACK"


@pytest.mark.asyncio
async def test_create_rejects_over_duration_limit(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    too_long = DEFAULT_CLIPPING_LIMITS.max_recording_seconds + 1
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch("app.services.subscription_service.get_clipping_tier", AsyncMock(return_value="agency")),
    ):
        with pytest.raises(HTTPException) as exc:
            await create_recording(
                client.id, _create_body(duration_seconds=too_long), Response(), _user(user_id), db
            )
    assert exc.value.status_code == 422
    error = exc.value.detail["error"]
    assert error["code"] == "DURATION_LIMIT"
    # Story 31.11: plan-aware wording with an upgrade path.
    assert "4 hours" in error["message"] and "Agency plan" in error["message"]
    assert error["detail"] == {"plan": "agency", "max_recording_seconds": 14400, "upgrade_url": "/account#choose-plan"}


@pytest.mark.asyncio
async def test_create_holds_a_new_recording_to_the_plan_maximum(owner, db):
    """Story 31.11: a starter plan takes 2 hours, below the 4 hour pipeline cap."""
    from app.routers.recordings import create_recording

    user_id, client = owner
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch("app.services.subscription_service.get_clipping_tier", AsyncMock(return_value="starter")),
    ):
        with pytest.raises(HTTPException) as exc:
            await create_recording(client.id, _create_body(duration_seconds=3 * 3600), Response(), _user(user_id), db)
    error = exc.value.detail["error"]
    assert error["code"] == "DURATION_LIMIT" and "2 hours" in error["message"] and "Starter plan" in error["message"]
    assert error["detail"]["max_recording_seconds"] == 7200


@pytest.mark.asyncio
async def test_create_reopens_an_existing_recording_longer_than_the_plan_now_allows(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    existing = _recording(client.id, user_id, status="audio_ready")
    existing.duration_seconds = 3 * 3600
    response = Response()
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=existing)),
        patch("app.services.subscription_service.get_clipping_tier", AsyncMock(return_value="lapsed")),
        patch(f"{R}.recording_usage_notice", AsyncMock(return_value="Choose a plan.")),
    ):
        res = await create_recording(
            client.id, _create_body(duration_seconds=3 * 3600), response, _user(user_id), db
        )
    assert res.id == existing.id and response.status_code == 200 and res.usage_notice == "Choose a plan."


@pytest.mark.asyncio
@pytest.mark.parametrize("status, expected", [("created", "Warn."), ("transcribing", None), ("transcribed", None)])
async def test_create_attaches_the_usage_notice_only_when_transcription_is_still_ahead(owner, db, status, expected):
    from app.routers.recordings import create_recording

    user_id, client = owner
    existing = _recording(client.id, user_id, status=status)
    notice = AsyncMock(return_value="Warn.")
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=existing)),
        patch(f"{R}.recording_usage_notice", notice),
    ):
        res = await create_recording(client.id, _create_body(), Response(), _user(user_id), db)
    assert res.usage_notice == expected
    assert notice.await_count == (1 if expected else 0)


@pytest.mark.asyncio
async def test_a_failing_usage_notice_never_breaks_create(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    db.refresh = AsyncMock()
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch(f"{R}.count_recordings", AsyncMock(return_value=0)),
        patch("app.services.subscription_service.get_clipping_tier", AsyncMock(return_value="growth")),
        patch(f"{R}.recording_usage_notice", AsyncMock(side_effect=RuntimeError("db"))),
    ):
        res = await create_recording(client.id, _create_body(), Response(), _user(user_id), db)
    assert res.status == "created" and res.usage_notice is None


@pytest.mark.asyncio
async def test_create_rejects_fingerprint_size_mismatch(owner, db):
    from app.routers.recordings import create_recording

    user_id, client = owner
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        with pytest.raises(HTTPException) as exc:
            await create_recording(client.id, _create_body(byte_size=999), Response(), _user(user_id), db)
    assert exc.value.detail["error"]["code"] == "FINGERPRINT_MISMATCH"


@pytest.mark.asyncio
async def test_create_respects_per_client_cap(owner, db):
    from app.routers.recordings import MAX_RECORDINGS_PER_CLIENT, create_recording

    user_id, client = owner
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch(f"{R}.count_recordings", AsyncMock(return_value=MAX_RECORDINGS_PER_CLIENT)),
    ):
        with pytest.raises(HTTPException) as exc:
            await create_recording(client.id, _create_body(), Response(), _user(user_id), db)
    assert exc.value.detail["error"]["code"] == "RECORDING_LIMIT"


def test_create_body_rejects_bad_fingerprint():
    with pytest.raises(ValidationError):
        _create_body(fingerprint="sha:abc")


# ── Fingerprint match ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_match_returns_exact_recording(owner, db):
    from app.routers.recordings import match_recording

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=rec)),
    ):
        res = await match_recording(client.id, FP, "talk.mp4", _user(user_id), db)
    assert res.recording.id == rec.id and res.same_name == []


@pytest.mark.asyncio
async def test_match_reports_same_name_with_different_content(owner, db):
    from app.routers.recordings import match_recording

    user_id, client = owner
    other = _recording(client.id, user_id, fingerprint="v1:1000:" + "cd" * 32)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording_by_fingerprint", AsyncMock(return_value=None)),
        patch(f"{R}.list_same_name_recordings", AsyncMock(return_value=[other])),
    ):
        res = await match_recording(client.id, FP, "talk.mp4", _user(user_id), db)
    assert res.recording is None
    assert [r.id for r in res.same_name] == [other.id]


# ── Upload targets ────────────────────────────────────────────────────────────


def _storage_patches(signed=None):
    signed = signed or AsyncMock(side_effect=lambda bucket, path: f"signed://{bucket}/{path}?token=t")
    return (
        patch(f"{R}.supabase_storage.storage_configured", return_value=True),
        patch(f"{R}.supabase_storage.ensure_private_bucket", AsyncMock()),
        patch(f"{R}.supabase_storage.create_signed_upload_url", signed),
    )


@pytest.mark.asyncio
async def test_upload_targets_store_plan_and_server_chosen_paths(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    a, b, c = _storage_patches()
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), a, b, c:
        res = await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
    assert rec.status == "audio_uploading"
    assert rec.audio_part_count == 3 and rec.audio_format == "opus-webm"
    paths = [p["object_path"] for p in rec.audio_parts]
    assert paths[0] == f"{client.id}/{rec.id}/part-000.webm"
    assert [t.index for t in res.targets] == [0, 1, 2]
    assert all(t.content_type == "audio/webm" for t in res.targets)
    assert res.targets[1].upload_url.startswith(f"signed://recording-audio/{client.id}/{rec.id}/part-001")
    # Object paths are never returned to the browser.
    assert "object_path" not in res.recording.model_dump_json()


@pytest.mark.asyncio
async def test_upload_targets_resume_skips_confirmed_parts(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    a, b, c = _storage_patches()
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), a, b, c:
        await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
        rec.audio_parts[0]["confirmed_at"] = "2026-11-30T12:00:00"
        res = await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
    assert [t.index for t in res.targets] == [1, 2]
    assert rec.audio_parts[0]["confirmed_at"]


@pytest.mark.asyncio
async def test_upload_targets_new_format_starts_over(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    a, b, c = _storage_patches()
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch("app.services.recordings.delete_audio_objects", AsyncMock(return_value=True)) as deleted, a, b, c:
        await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
        rec.audio_parts[0]["confirmed_at"] = "x"
        commits_before = db.commit.await_count
        res = await issue_upload_targets(client.id, rec.id, _plan(fmt="wav-pcm16"), _user(user_id), db)
    deleted.assert_awaited()
    # The cleared bookkeeping is committed before new URLs are signed, then the new plan.
    assert db.commit.await_count == commits_before + 2
    assert [t.index for t in res.targets] == [0, 1, 2]
    assert rec.audio_parts[0]["object_path"].endswith("part-000.wav")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plan_kwargs, code",
    [
        ({"sizes": (DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes + 1,)}, "AUDIO_PART_TOO_LARGE"),
    ],
)
async def test_upload_targets_reject_oversized_part(owner, db, plan_kwargs, code):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ):
        with pytest.raises(HTTPException) as exc:
            await issue_upload_targets(client.id, rec.id, _plan(**plan_kwargs), _user(user_id), db)
    assert exc.value.detail["error"]["code"] == code
    assert rec.status == "created"


@pytest.mark.asyncio
async def test_upload_targets_reject_gapped_or_wrong_rate_plans(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    gapped = AudioUploadPlan(
        format="opus-webm",
        sample_rate=16000,
        parts=[
            AudioPartSpec(index=0, start_seconds=0, duration_seconds=600, byte_size=10),
            AudioPartSpec(index=1, start_seconds=600.5, duration_seconds=600, byte_size=10),
        ],
    )
    wrong_rate = AudioUploadPlan(format="opus-webm", sample_rate=48000, parts=_plan().parts)
    too_short = AudioUploadPlan(
        format="opus-webm",
        sample_rate=16000,
        parts=[AudioPartSpec(index=0, start_seconds=0, duration_seconds=600, byte_size=10)],
    )
    too_long = AudioUploadPlan(
        format="opus-webm",
        sample_rate=16000,
        parts=[AudioPartSpec(index=0, start_seconds=0, duration_seconds=900, byte_size=10),
               AudioPartSpec(index=1, start_seconds=900, duration_seconds=900, byte_size=10)],
    )
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ):
        for plan in (gapped, wrong_rate, too_long, too_short):
            with pytest.raises(HTTPException) as exc:
                await issue_upload_targets(client.id, rec.id, plan, _user(user_id), db)
            assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_upload_targets_refused_when_audio_ready(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id, status="audio_ready")
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ):
        with pytest.raises(HTTPException) as exc:
            await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_upload_targets_without_storage_is_503_and_state_unchanged(owner, db):
    from app.routers.recordings import issue_upload_targets

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.supabase_storage.storage_configured", return_value=False):
        with pytest.raises(HTTPException) as exc:
            await issue_upload_targets(client.id, rec.id, _plan(), _user(user_id), db)
    assert exc.value.status_code == 503
    assert rec.status == "created"


# ── Confirm, complete, abandon, delete ────────────────────────────────────────


def _uploading(client, user_id, confirmed=()):
    parts = []
    for i, size in enumerate((500_000, 300_000)):
        parts.append({
            "index": i, "start_seconds": i * 600.0, "duration_seconds": 600.0 if i == 0 else 100.0,
            "byte_size": size, "content_type": "audio/webm",
            "object_path": f"{client.id}/rec/part-00{i}.webm",
            "confirmed_at": "2026-11-30T12:00:00" if i in confirmed else None,
        })
    return _recording(client.id, user_id, status="audio_uploading", audio_parts=parts, audio_part_count=2,
                      audio_format="opus-webm", audio_sample_rate=16000)


@pytest.mark.asyncio
async def test_confirm_checks_size_and_type(owner, db):
    from app.routers.recordings import confirm_audio_part

    user_id, client = owner
    rec = _uploading(client, user_id)
    info = AsyncMock(return_value={"size": 500_000, "content_type": "audio/webm"})
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.supabase_storage.object_info", info):
        res = await confirm_audio_part(client.id, rec.id, 0, _user(user_id), db)
    assert rec.audio_parts[0]["confirmed_at"]
    assert res.audio_parts[0].confirmed is True and res.audio_parts[1].confirmed is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "info",
    [
        {"size": 499_999, "content_type": "audio/webm"},
        {"size": 500_000, "content_type": "video/mp4"},
        {"size": None, "content_type": "audio/webm"},
    ],
)
async def test_confirm_rejects_and_deletes_wrong_object(owner, db, info):
    from app.routers.recordings import confirm_audio_part

    user_id, client = owner
    rec = _uploading(client, user_id)
    delete = AsyncMock()
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.supabase_storage.object_info", AsyncMock(return_value=info)), patch(
        f"{R}.supabase_storage.delete_file", delete
    ):
        with pytest.raises(HTTPException) as exc:
            await confirm_audio_part(client.id, rec.id, 0, _user(user_id), db)
    assert exc.value.status_code == 422
    delete.assert_awaited_once_with("recording-audio", rec.audio_parts[0]["object_path"])
    assert not rec.audio_parts[0]["confirmed_at"]


@pytest.mark.asyncio
async def test_confirm_missing_object_is_409(owner, db):
    from app.routers.recordings import confirm_audio_part

    user_id, client = owner
    rec = _uploading(client, user_id)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.supabase_storage.object_info", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await confirm_audio_part(client.id, rec.id, 1, _user(user_id), db)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_confirm_unknown_part_is_404(owner, db):
    from app.routers.recordings import confirm_audio_part

    user_id, client = owner
    rec = _uploading(client, user_id)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ):
        with pytest.raises(HTTPException) as exc:
            await confirm_audio_part(client.id, rec.id, 7, _user(user_id), db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_complete_needs_every_part(owner, db):
    from app.routers.recordings import complete_audio

    user_id, client = owner
    partial = _uploading(client, user_id, confirmed=(0,))
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=partial)
    ):
        with pytest.raises(HTTPException) as exc:
            await complete_audio(client.id, partial.id, _user(user_id), db)
    assert exc.value.status_code == 409

    done = _uploading(client, user_id, confirmed=(0, 1))
    infos = AsyncMock(side_effect=[
        {"size": 500_000, "content_type": "audio/webm"},
        {"size": 300_000, "content_type": "audio/webm; charset=binary"},
    ])
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=done)
    ), patch(f"{R}.supabase_storage.object_info", infos):
        res = await complete_audio(client.id, done.id, _user(user_id), db)
    assert res.status == "audio_ready" and done.audio_ready_at is not None


@pytest.mark.asyncio
async def test_complete_rechecks_objects_and_unconfirms_missing_ones(owner, db):
    """A part removed or replaced after its confirm never reaches audio_ready."""
    from app.routers.recordings import complete_audio

    user_id, client = owner
    rec = _uploading(client, user_id, confirmed=(0, 1))
    infos = AsyncMock(side_effect=[None, {"size": 300_000, "content_type": "audio/webm"}])
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.supabase_storage.object_info", infos):
        with pytest.raises(HTTPException) as exc:
            await complete_audio(client.id, rec.id, _user(user_id), db)
    assert exc.value.status_code == 409
    assert rec.status == "audio_uploading"
    assert rec.audio_parts[0]["confirmed_at"] is None and rec.audio_parts[1]["confirmed_at"]
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_transition_is_409_not_500(owner, db):
    from app.routers.recordings import _transition

    user_id, client = owner
    rec = _recording(client.id, user_id, status="audio_ready")
    with pytest.raises(HTTPException) as exc:
        _transition(rec, "audio_uploading")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_abandon_deletes_audio_and_fails(owner, db):
    from app.routers.recordings import abandon_audio

    user_id, client = owner
    rec = _uploading(client, user_id, confirmed=(0,))
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch("app.services.recordings.delete_audio_objects", AsyncMock(return_value=True)) as deleted:
        res = await abandon_audio(client.id, rec.id, _user(user_id), db)
    deleted.assert_awaited_once_with(client.id, rec.id)
    assert res.status == "failed" and res.failure_reason == "cancelled"
    assert rec.audio_parts == []


@pytest.mark.asyncio
async def test_abandon_leaves_ready_audio_alone(owner, db):
    from app.routers.recordings import abandon_audio

    user_id, client = owner
    rec = _recording(client.id, user_id, status="audio_ready")
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch("app.services.recordings.delete_audio_objects", AsyncMock()) as deleted:
        res = await abandon_audio(client.id, rec.id, _user(user_id), db)
    deleted.assert_not_awaited()
    assert res.status == "audio_ready"


@pytest.mark.asyncio
async def test_delete_removes_audio_and_row(owner, db):
    from app.routers.recordings import delete_recording

    user_id, client = owner
    rec = _uploading(client, user_id)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{R}.delete_audio_objects", AsyncMock(return_value=True)) as deleted:
        order = []
        db.commit = AsyncMock(side_effect=lambda: order.append("commit"))
        deleted.side_effect = lambda *a: order.append("audio")
        res = await delete_recording(client.id, rec.id, _user(user_id), db)
    assert res.status_code == 204
    deleted.assert_awaited_once_with(client.id, rec.id)
    db.delete.assert_awaited_once_with(rec)
    assert order == ["commit", "audio"]


def test_response_hides_object_paths():
    client_id, user_id = uuid.uuid4(), uuid.uuid4()
    rec = _recording(client_id, user_id, audio_parts=[{
        "index": 0, "start_seconds": 0.0, "duration_seconds": 1.0, "byte_size": 5,
        "content_type": "audio/webm", "object_path": "secret/path", "confirmed_at": None,
    }])
    dumped = RecordingResponse.model_validate(rec).model_dump_json()
    assert "secret/path" not in dumped


# ── Library clip counts (Story 31.12) ────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_carries_clip_counts_with_zeros_for_recordings_without_clips(owner, db):
    from app.routers.recordings import list_client_recordings

    user_id, client = owner
    with_clips = _recording(client.id, user_id, status="transcribed")
    without = _recording(client.id, user_id)
    counts = {with_clips.id: {"suggested": 3, "accepted": 1, "exported": 1, "in_campaign": 1}}
    count_fn = AsyncMock(return_value=counts)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.list_recordings", AsyncMock(return_value=[with_clips, without])
    ), patch(f"{R}.clip_counts_by_recording", count_fn), patch(
        f"{R}.campaigns_by_recording", AsyncMock(return_value={})
    ):
        res = await list_client_recordings(client.id, _user(user_id), db)
    assert res.items[0].clip_counts == counts[with_clips.id]
    assert res.items[0].campaigns == [] and res.items[0].campaign_count == 0
    assert res.items[1].clip_counts == {"suggested": 0, "accepted": 0, "exported": 0, "in_campaign": 0}
    # One grouped query for the page, scoped to the Client.
    count_fn.assert_awaited_once()
    assert count_fn.await_args.args[1] == client.id
    assert set(count_fn.await_args.args[2]) == {with_clips.id, without.id}


@pytest.mark.asyncio
async def test_clip_counts_query_is_client_scoped_and_skips_discarded():
    from sqlalchemy.dialects import postgresql

    from app.db.repositories.clips import clip_counts_by_recording

    session = AsyncMock()
    rid = uuid.uuid4()
    result = MagicMock()
    result.all.return_value = [(rid, 2, 1, 1, 0)]
    session.execute = AsyncMock(return_value=result)
    out = await clip_counts_by_recording(session, uuid.uuid4(), [rid])
    assert out == {rid: {"suggested": 2, "accepted": 1, "exported": 1, "in_campaign": 0}}
    sql = str(session.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "clips.client_id" in sql and "GROUP BY clips.recording_id" in sql
    # Four counters, each filtered to live (not discarded) clips plus its own condition, in key order.
    filters = sql.split("FILTER (WHERE ")[1:]
    assert len(filters) == 4
    assert all("clips.status != %(status_" in f for f in filters)
    compiled = session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    params = compiled.params
    def cond(f):
        return f.split(" AND ", 1)[1].split(")")[0]
    conds = [cond(f) for f in filters]
    assert params[conds[0].split("%(")[1]] == "suggested"
    assert params[conds[1].split("%(")[1]] == "accepted"
    assert "export_state" in conds[2] and params[conds[2].split("%(")[1]] == "exported"
    assert "campaign_id IS NOT NULL" in conds[3]
    assert "discarded" in params.values()
    assert await clip_counts_by_recording(AsyncMock(), uuid.uuid4(), []) == {}
