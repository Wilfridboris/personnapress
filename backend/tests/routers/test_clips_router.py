"""Story 31.4 routes: start (dedup, refusals), status (stale reaping), list
ordered by score, get one, and 404 for any foreign Client, recording or clip.
"""
import uuid
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.db.repositories.models import Clip, Job, SourceRecording, utcnow
from app.services.clipping.suggestion_job import JOB_TYPE, SuggestionStartError
from app.services.clipping.suggestion_usage import SuggestionAllowance

R = "app.routers.recordings"
C = "app.routers.clips"


def _client(user_id):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id
    return c


def _user(user_id):
    return {"user_id": str(user_id)}


def _recording(client_id, user_id, status="transcribed"):
    now = datetime(2026, 11, 30, 12, 0, 0)
    return SourceRecording(
        id=uuid.uuid4(), client_id=client_id, user_id=user_id, file_name="talk.mp4", byte_size=1000,
        duration_seconds=600.0, width=1920, height=1080, container="mp4", has_audio=True,
        fingerprint="v1:1000:" + "ab" * 32, status=status, created_at=now, updated_at=now,
    )


def _clip(rec, score, start=0.0, status="suggested", origin="suggested"):
    now = utcnow()
    return Clip(
        id=uuid.uuid4(), recording_id=rec.id, client_id=rec.client_id, user_id=rec.user_id, status=status,
        origin=origin, start_seconds=start, end_seconds=start + 30.0, title="A moment", hook="Listen",
        score=score, reason="It stands alone.", created_at=now, updated_at=now,
    )


@pytest.fixture
def owner():
    user_id = uuid.uuid4()
    return user_id, _client(user_id)


@pytest.fixture
def db():
    session = AsyncMock()
    session.add = MagicMock()
    return session


def _status_patches(job=None, suggested=0):
    return (
        patch(f"{C}.get_latest_suggestion_job", AsyncMock(return_value=job)),
        patch(f"{C}.count_clips", AsyncMock(return_value=suggested)),
        patch(f"{C}.check_suggestion_allowance",
              AsyncMock(return_value=SuggestionAllowance(allowed=True, used_runs=2, limit_runs=100))),
    )


async def test_foreign_tenant_gets_404_on_every_clip_route(owner, db):
    from app.routers.clips import (
        get_clip_suggestions_status,
        get_recording_clip,
        list_recording_clips,
        start_clip_suggestions,
    )

    _, client = owner
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            start_clip_suggestions(client.id, uuid.uuid4(), BackgroundTasks(), stranger, db),
            get_clip_suggestions_status(client.id, uuid.uuid4(), stranger, db),
            list_recording_clips(client.id, uuid.uuid4(), None, stranger, db),
            get_recording_clip(client.id, uuid.uuid4(), uuid.uuid4(), stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404


async def test_recording_of_another_client_and_unknown_clip_are_404(owner, db):
    from app.routers.clips import get_recording_clip, list_recording_clips

    user_id, client = owner
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await list_recording_clips(client.id, uuid.uuid4(), None, _user(user_id), db)
        assert exc.value.status_code == 404
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=None)) as get_clip,
    ):
        with pytest.raises(HTTPException) as exc:
            await get_recording_clip(client.id, rec.id, uuid.uuid4(), _user(user_id), db)
    assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"
    assert get_clip.await_args.args[1] == client.id  # tenant in the query


async def test_start_queues_one_run_and_dedups(owner, db):
    from app.routers.clips import start_clip_suggestions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    job = Job(job_type=JOB_TYPE, status="pending", result={"recording_id": str(rec.id), "windows_total": 2})
    job.id = uuid.uuid4()
    created = {"value": True}

    async def fake_start(db_, recording, uid):
        assert uid == user_id
        return job, created["value"]

    p1, p2, p3 = _status_patches(job)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)) as get_rec,
        patch(f"{C}.start_suggestions", side_effect=fake_start),
        p1, p2, p3,
    ):
        tasks = BackgroundTasks()
        res = await start_clip_suggestions(client.id, rec.id, tasks, _user(user_id), db)
        assert get_rec.await_args.kwargs["for_update"] is True  # starts are serialised
        assert len(tasks.tasks) == 1 and res.job_status == "pending" and res.windows_total == 2
        assert res.runs_used == 2 and res.runs_limit == 100 and res.transcript_available
        created["value"] = False
        again = BackgroundTasks()
        await start_clip_suggestions(client.id, rec.id, again, _user(user_id), db)
        assert again.tasks == []


@pytest.mark.parametrize(
    "code,status",
    [("TRANSCRIPT_NOT_READY", 409), ("TRANSCRIPT_TOO_LONG", 422), ("SUGGESTION_LIMIT", 422),
     ("SUGGESTIONS_UNAVAILABLE", 503)],
)
async def test_start_refusals_map_to_http(owner, db, code, status):
    from app.routers.clips import start_clip_suggestions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(
            f"{C}.start_suggestions",
            AsyncMock(side_effect=SuggestionStartError(code, "Plain message.", {"upgrade_url": "/account#choose-plan"})),
        ),
    ):
        tasks = BackgroundTasks()
        with pytest.raises(HTTPException) as exc:
            await start_clip_suggestions(client.id, rec.id, tasks, _user(user_id), db)
    assert exc.value.status_code == status and exc.value.detail["error"]["code"] == code
    assert exc.value.detail["error"]["detail"] == {"upgrade_url": "/account#choose-plan"}
    assert tasks.tasks == []
    db.commit.assert_awaited()  # a dead run failed on the way is kept


async def test_status_fails_a_run_that_never_started(owner, db):
    from app.routers.clips import get_clip_suggestions_status

    user_id, client = owner
    rec = _recording(client.id, user_id)
    job = Job(job_type=JOB_TYPE, status="pending", result={"recording_id": str(rec.id)})
    job.id = uuid.uuid4()
    job.created_at = utcnow() - timedelta(minutes=6)
    p1, p2, p3 = _status_patches(job)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=rec)), p1 as latest, p2, p3:
        res = await get_clip_suggestions_status(client.id, rec.id, _user(user_id), db)
    assert res.job_status == "failed" and res.failure_code == "interrupted"
    assert any(c.kwargs.get("for_update") for c in latest.await_args_list)  # reaped under a row lock
    db.commit.assert_awaited()


async def test_live_run_is_not_reaped_by_status(owner, db):
    from app.routers.clips import get_clip_suggestions_status

    user_id, client = owner
    rec = _recording(client.id, user_id)
    job = Job(job_type=JOB_TYPE, status="in_progress", result={"recording_id": str(rec.id), "windows_total": 2})
    job.id = uuid.uuid4()
    job.created_at = utcnow() - timedelta(minutes=1)
    p1, p2, p3 = _status_patches(job)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=rec)), p1, p2, p3:
        res = await get_clip_suggestions_status(client.id, rec.id, _user(user_id), db)
    assert res.job_status == "in_progress"
    db.commit.assert_awaited()  # releases the row lock
    db.rollback.assert_not_awaited()  # would expire the recording read for the answer


async def test_suggestions_available_needs_a_configured_provider(owner, db):
    from app.routers.clips import get_clip_suggestions_status

    user_id, client = owner
    rec = _recording(client.id, user_id)
    for configured in (True, False):
        llm = MagicMock()
        llm.is_configured.return_value = configured
        p1, p2, p3 = _status_patches(None)
        with (
            patch(f"{R}.get_client", AsyncMock(return_value=client)),
            patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
            patch(f"{C}.get_suggestion_llm", return_value=llm),
            p1, p2, p3,
        ):
            res = await get_clip_suggestions_status(client.id, rec.id, _user(user_id), db)
        assert res.suggestions_available is configured


async def test_status_reaps_a_dead_run_and_reports_plain_failure(owner, db):
    from app.routers.clips import get_clip_suggestions_status

    user_id, client = owner
    rec = _recording(client.id, user_id)
    job = Job(job_type=JOB_TYPE, status="in_progress", result={"recording_id": str(rec.id), "windows_total": 3,
                                                                 "windows_done": 1})
    job.id = uuid.uuid4()
    job.created_at = utcnow() - timedelta(hours=2)
    p1, p2, p3 = _status_patches(job, suggested=4)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        p1, p2, p3,
    ):
        res = await get_clip_suggestions_status(client.id, rec.id, _user(user_id), db)
    assert res.job_status == "failed" and res.failure_code == "timed_out"
    assert res.failure_message and "—" not in res.failure_message and "--" not in res.failure_message
    assert res.windows_done == 1 and res.suggested_count == 4
    db.commit.assert_awaited()


async def test_status_before_any_run(owner, db):
    from app.routers.clips import get_clip_suggestions_status

    user_id, client = owner
    rec = _recording(client.id, user_id, status="audio_ready")
    p1, p2, p3 = _status_patches(None)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=rec)), p1, p2, p3:
        res = await get_clip_suggestions_status(client.id, rec.id, _user(user_id), db)
    assert res.job_id is None and not res.transcript_available and res.failure_code is None


async def test_list_returns_repository_order_and_filters(owner, db):
    from app.routers.clips import get_recording_clip, list_recording_clips

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clips = [_clip(rec, 90, 100), _clip(rec, 70, 0), _clip(rec, None, 300, status="accepted", origin="manual")]
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.list_clips", AsyncMock(return_value=clips)) as list_clips,
        patch(f"{C}.get_clip", AsyncMock(return_value=clips[0])),
    ):
        res = await list_recording_clips(client.id, rec.id, ["suggested", "accepted"], _user(user_id), db)
        one = await get_recording_clip(client.id, rec.id, clips[0].id, _user(user_id), db)
    assert [c.score for c in res.clips] == [90, 70, None]
    assert res.clips[0].duration_seconds == 30.0 and res.clips[2].origin == "manual"
    assert list_clips.await_args.kwargs["statuses"] == ["suggested", "accepted"]
    assert list_clips.await_args.args[1] == client.id
    assert one.id == clips[0].id and one.keep_segments is None and one.export_stale is False


async def test_routes_are_registered():
    from app.main import app

    paths = {r.path for r in app.routes}
    base = "/api/v1/clients/{client_id}/recordings/{recording_id}"
    assert {f"{base}/clip-suggestions", f"{base}/clips", f"{base}/clips/{{clip_id}}"} <= paths


# ── Pause cleanup (Story 31.6) ───────────────────────────────────────────────


def _stored(words):
    from app.services.transcription.store import StoredTranscript

    return StoredTranscript(
        starts=[w[0] for w in words], ends=[w[1] for w in words], raw=["w"] * len(words),
        text=["w"] * len(words), segments=[],
    )


def _paused_transcript():
    words = [(round(0.5 * k, 6), round(0.5 * k + 0.4, 6)) for k in range(17)]
    words += [(round(10.4 + 0.5 * k, 6), round(10.8 + 0.5 * k, 6)) for k in range(40)]
    return _stored(words)


def _cleanup_clip(rec, status="accepted", **kw):
    clip = _clip(rec, 80, 0.0, status=status)
    clip.end_seconds = 20.0
    for k, v in kw.items():
        setattr(clip, k, v)
    return clip


async def test_pause_cleanup_routes_are_404_for_foreign_tenants(owner, db):
    from app.routers.clips import delete_clip_pause_cleanup, set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest

    user_id, client = owner
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            set_clip_pause_cleanup(client.id, uuid.uuid4(), uuid.uuid4(), PauseCleanupRequest(), stranger, db),
            delete_clip_pause_cleanup(client.id, uuid.uuid4(), uuid.uuid4(), stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(side_effect=[None, rec])),
        patch(f"{C}.get_clip", AsyncMock(return_value=None)) as get_clip,
    ):
        with pytest.raises(HTTPException) as exc:  # recording of another Client
            await set_clip_pause_cleanup(client.id, rec.id, uuid.uuid4(), PauseCleanupRequest(), _user(user_id), db)
        assert exc.value.detail["error"]["code"] == "RECORDING_NOT_FOUND"
        with pytest.raises(HTTPException) as exc:  # unknown clip
            await delete_clip_pause_cleanup(client.id, rec.id, uuid.uuid4(), _user(user_id), db)
        assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"
    assert get_clip.await_args.args[1] == client.id and get_clip.await_args.kwargs["for_update"] is True
    db.commit.assert_not_awaited()


async def test_enable_pause_cleanup_returns_effective_and_removed_seconds(owner, db):
    from app.routers.clips import set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec, export_state="exported")
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_paused_transcript())) as load,
    ):
        res = await set_clip_pause_cleanup(client.id, rec.id, clip.id, PauseCleanupRequest(), _user(user_id), db)
    assert load.await_args.args[1:] == (client.id, rec.id)
    assert res.keep_segments == [[0.0, 8.48], [10.32, 20.0]] and res.pause_threshold == 0.6
    assert res.duration_seconds == 20.0 and res.effective_duration_seconds == 18.16
    assert res.removed_seconds == 1.84 and res.export_stale is True
    db.commit.assert_awaited()


@pytest.mark.parametrize("kind,code", [("none", "CLEANUP_NO_WORDS"), ("short", "CLEANUP_TOO_SHORT")])
async def test_enable_pause_cleanup_refusals_are_422_and_change_nothing(owner, db, kind, code):
    from app.routers.clips import set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec)
    words = []
    if kind == "short":
        words = [(0.5 * k, 0.5 * k + 0.4) for k in range(12)] + [(15.0 + 0.5 * k, 15.4 + 0.5 * k) for k in range(10)]
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_stored(words))),
    ):
        with pytest.raises(HTTPException) as exc:
            await set_clip_pause_cleanup(client.id, rec.id, clip.id, PauseCleanupRequest(), _user(user_id), db)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == code
    msg = exc.value.detail["error"]["message"]
    assert msg and "—" not in msg and "--" not in msg
    assert clip.keep_segments is None and clip.pause_threshold is None
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited()


async def test_disable_pause_cleanup_returns_the_continuous_clip(owner, db):
    from app.routers.clips import delete_clip_pause_cleanup

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec, keep_segments=[[0.0, 8.48], [10.32, 20.0]], pause_threshold=0.6,
                         export_state="exported", export_stale=False)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
    ):
        res = await delete_clip_pause_cleanup(client.id, rec.id, clip.id, _user(user_id), db)
    assert res.keep_segments is None and res.pause_threshold is None
    assert res.effective_duration_seconds == 20.0 and res.removed_seconds == 0.0 and res.export_stale is True
    db.commit.assert_awaited()


async def test_discarded_clip_cannot_change_pause_cleanup(owner, db):
    from app.routers.clips import delete_clip_pause_cleanup, set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec, status="discarded")
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=None)),
    ):
        for call in (
            set_clip_pause_cleanup(client.id, rec.id, clip.id, PauseCleanupRequest(), _user(user_id), db),
            delete_clip_pause_cleanup(client.id, rec.id, clip.id, _user(user_id), db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("value", [0.19, 3.01, float("nan")])
def test_pause_cleanup_request_bounds_the_threshold(value):
    from pydantic import ValidationError

    from app.schemas.clip import PauseCleanupRequest

    assert PauseCleanupRequest().threshold_seconds == 0.6
    assert PauseCleanupRequest(threshold_seconds=0.2).threshold_seconds == 0.2
    assert PauseCleanupRequest(threshold_seconds=3.0).threshold_seconds == 3.0
    with pytest.raises(ValidationError):
        PauseCleanupRequest(threshold_seconds=value)


async def test_pause_cleanup_route_is_registered():
    from app.main import app

    methods = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set())}
    path = "/api/v1/clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/pause-cleanup"
    assert {(path, "PUT"), (path, "DELETE")} <= methods


async def test_a_new_threshold_reaches_the_service_and_changes_the_cuts(owner, db):
    from app.routers.clips import set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_paused_transcript())),
    ):
        wide = await set_clip_pause_cleanup(
            client.id, rec.id, clip.id, PauseCleanupRequest(threshold_seconds=3.0), _user(user_id), db
        )
        assert wide.keep_segments == [[0.0, 20.0]] and wide.pause_threshold == 3.0 and wide.removed_seconds == 0
        tight = await set_clip_pause_cleanup(
            client.id, rec.id, clip.id, PauseCleanupRequest(threshold_seconds=0.6), _user(user_id), db
        )
    assert tight.keep_segments == [[0.0, 8.48], [10.32, 20.0]] and tight.pause_threshold == 0.6


@pytest.mark.parametrize(
    "code,http_code",
    [("invalid_range", "CLEANUP_INVALID_RANGE"), ("invalid_threshold", "CLEANUP_INVALID_THRESHOLD")],
)
async def test_cleanup_error_codes_map_to_http(owner, db, code, http_code):
    from app.routers.clips import set_clip_pause_cleanup
    from app.schemas.clip import PauseCleanupRequest
    from app.services.clipping.pause_cleanup import PauseCleanupError

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_paused_transcript())),
        patch(f"{C}.enable_pause_cleanup", AsyncMock(side_effect=PauseCleanupError(code))),
    ):
        with pytest.raises(HTTPException) as exc:
            await set_clip_pause_cleanup(client.id, rec.id, clip.id, PauseCleanupRequest(), _user(user_id), db)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == http_code


async def test_list_and_get_include_the_effective_length(owner, db):
    from app.routers.clips import get_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _cleanup_clip(rec, keep_segments=[[0.0, 8.48], [10.32, 20.0]], pause_threshold=0.6)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
    ):
        one = await get_recording_clip(client.id, rec.id, clip.id, _user(user_id), db)
    body = one.model_dump()
    assert body["effective_duration_seconds"] == 18.16 and body["removed_seconds"] == 1.84
