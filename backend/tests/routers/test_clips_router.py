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
        patch(f"{C}.start_suggestions", AsyncMock(side_effect=SuggestionStartError(code, "Plain message."))),
    ):
        tasks = BackgroundTasks()
        with pytest.raises(HTTPException) as exc:
            await start_clip_suggestions(client.id, rec.id, tasks, _user(user_id), db)
    assert exc.value.status_code == status and exc.value.detail["error"]["code"] == code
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
    db.commit.assert_not_awaited()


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
