"""Story 31.3 routes: start (dedup), status, ranged transcript, tenant isolation,
and that no key, token, object path, or signed URL appears in a response.
"""
import json
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.db.repositories.models import Job, SourceRecording, SourceTranscript
from app.schemas.recording import TranscriptionStartRequest
from app.services.transcription.base import TranscribedSegment, TranscribedWord
from app.services.transcription.job import JOB_TYPE, TranscriptionStartError
from app.services.transcription.store import encode_segments, encode_words

R = "app.routers.recordings"
SECRET = "sk-test-DO-NOT-LEAK-789"


def _client(user_id):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id
    return c


def _user(user_id):
    return {"user_id": str(user_id)}


def _recording(client_id, user_id, status="audio_ready", **kw):
    now = datetime(2026, 11, 30, 12, 0, 0)
    parts = [{"index": 0, "start_seconds": 0.0, "duration_seconds": 30.0, "byte_size": 10,
              "content_type": "audio/webm", "object_path": f"{client_id}/x/part-000.webm",
              "confirmed_at": "2026-11-30T12:00:00"}]
    data = dict(
        id=uuid.uuid4(), client_id=client_id, user_id=user_id, file_name="talk.mp4", byte_size=1000,
        duration_seconds=30.0, width=1920, height=1080, container="mp4", has_audio=True,
        fingerprint="v1:1000:" + "ab" * 32, status=status, audio_parts=parts, audio_part_count=1,
        created_at=now, updated_at=now,
    )
    data.update(kw)
    return SourceRecording(**data)


def _transcript(rec):
    words = [TranscribedWord(0.0, 0.4, "hello", "Hello,"), TranscribedWord(0.5, 0.9, "world", "world."),
             TranscribedWord(5.0, 5.5, "next", "Next")]
    return SourceTranscript(
        recording_id=rec.id, client_id=rec.client_id, provider="openai", model="whisper-1", language="english",
        duration_seconds=30.0, word_count=3, words=encode_words(words),
        segments=encode_segments([TranscribedSegment(0.0, 0.9, "Hello, world.", 0), TranscribedSegment(5.0, 5.5, "Next", 2)]),
        text="Hello, world. Next",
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


def _assert_clean(model):
    body = json.dumps(model.model_dump(mode="json"))
    for needle in (SECRET, "Bearer", "object_path", "part-000", "token", "sign"):
        assert needle not in body


async def test_foreign_tenant_gets_404_on_every_transcription_route(owner, db):
    from app.routers.recordings import (
        get_recording_transcript,
        get_recording_transcription,
        start_recording_transcription,
    )

    _, client = owner
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            start_recording_transcription(client.id, uuid.uuid4(), BackgroundTasks(), None, stranger, db),
            get_recording_transcription(client.id, uuid.uuid4(), stranger, db),
            get_recording_transcript(client.id, uuid.uuid4(), None, None, 0, 100, stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404


async def test_recording_of_another_client_is_404(owner, db):
    from app.routers.recordings import get_recording_transcript

    user_id, client = owner
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await get_recording_transcript(client.id, uuid.uuid4(), None, None, 0, 100, _user(user_id), db)
    assert exc.value.status_code == 404


async def test_start_queues_one_job_and_dedups(owner, db):
    from app.routers.recordings import start_recording_transcription

    user_id, client = owner
    rec = _recording(client.id, user_id)
    job = Job(job_type=JOB_TYPE, status="pending", result={"recording_id": str(rec.id), "parts_total": 1})

    async def fake_start(db_, recording, uid, *, language=None):
        recording.status = "transcribing"
        return job, fake_start.created

    fake_start.created = True
    tasks = BackgroundTasks()
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{R}.start_transcription", side_effect=fake_start) as start,
        patch(f"{R}.get_latest_transcription_job", AsyncMock(return_value=job)),
        patch(f"{R}.count_done_parts", AsyncMock(return_value=0)),
    ):
        res = await start_recording_transcription(
            client.id, rec.id, tasks, TranscriptionStartRequest(language="en"), _user(user_id), db
        )
        assert start.call_args.kwargs["language"] == "en"
        assert len(tasks.tasks) == 1 and res.recording_status == "transcribing" and res.parts_total == 1
        _assert_clean(res)
        fake_start.created = False
        again = BackgroundTasks()
        await start_recording_transcription(client.id, rec.id, again, None, _user(user_id), db)
        assert again.tasks == []


@pytest.mark.parametrize(
    "code, status", [("ALREADY_TRANSCRIBED", 409), ("AUDIO_NOT_READY", 409), ("TRANSCRIPTION_LIMIT", 422),
                     ("TRANSCRIPTION_UNAVAILABLE", 503)],
)
async def test_start_refusals_map_to_http(owner, db, code, status):
    from app.routers.recordings import start_recording_transcription

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(
            f"{R}.start_transcription",
            AsyncMock(side_effect=TranscriptionStartError(code, "Plain message.", {"resets_on": "2027-01-01"})),
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await start_recording_transcription(client.id, rec.id, BackgroundTasks(), None, _user(user_id), db)
    assert exc.value.status_code == status and exc.value.detail["error"]["code"] == code
    # Story 31.11: the refusal detail (reset date, upgrade link) reaches the client.
    assert exc.value.detail["error"]["detail"] == {"resets_on": "2027-01-01"}


async def test_status_reports_plain_failure_and_progress(owner, db):
    from app.routers.recordings import get_recording_transcription

    user_id, client = owner
    rec = _recording(client.id, user_id, status="transcription_failed", failure_reason="provider_unavailable")
    job = Job(job_type=JOB_TYPE, status="failed", result={"recording_id": str(rec.id), "parts_total": 1})
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{R}.get_latest_transcription_job", AsyncMock(return_value=job)),
        patch(f"{R}.count_done_parts", AsyncMock(return_value=0)),
    ):
        res = await get_recording_transcription(client.id, rec.id, _user(user_id), db)
    assert res.failure_code == "provider_unavailable"
    assert res.failure_message.startswith("The transcription service is busy")
    assert res.parts_done == 0 and res.parts_total == 1 and not res.transcript_available
    _assert_clean(res)


async def test_status_reaps_a_dead_run(owner, db):
    from app.routers.recordings import get_recording_transcription

    user_id, client = owner
    rec = _recording(client.id, user_id, status="transcribing", updated_at=datetime(2026, 1, 1))
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch("app.services.transcription.job.get_latest_transcription_job", AsyncMock(return_value=None)),
        patch(f"{R}.get_latest_transcription_job", AsyncMock(return_value=None)),
        patch(f"{R}.count_done_parts", AsyncMock(return_value=0)),
    ):
        res = await get_recording_transcription(client.id, rec.id, _user(user_id), db)
    assert res.recording_status == "transcription_failed" and res.failure_code == "timed_out"
    db.commit.assert_awaited()


async def test_status_when_transcribed(owner, db):
    from app.routers.recordings import get_recording_transcription

    user_id, client = owner
    rec = _recording(client.id, user_id, status="transcribed", audio_parts=[])
    job = Job(job_type=JOB_TYPE, status="complete", result={"recording_id": str(rec.id), "parts_total": 1})
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{R}.get_latest_transcription_job", AsyncMock(return_value=job)),
        patch(f"{R}.get_transcript_row", AsyncMock(return_value=_transcript(rec))),
    ):
        res = await get_recording_transcription(client.id, rec.id, _user(user_id), db)
    assert res.transcript_available and res.word_count == 3 and res.parts_done == 1


async def test_transcript_whole_ranged_and_paged(owner, db):
    from app.routers.recordings import get_recording_transcript

    user_id, client = owner
    rec = _recording(client.id, user_id, status="transcribed")
    row = _transcript(rec)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{R}.get_transcript_row", AsyncMock(return_value=row)) as get_row,
    ):
        whole = await get_recording_transcript(client.id, rec.id, None, None, 0, 2000, _user(user_id), db)
        assert [w.text for w in whole.words] == ["Hello,", "world.", "Next"] and whole.next_offset is None
        assert get_row.await_args.args[1] == client.id
        ranged = await get_recording_transcript(client.id, rec.id, 0.45, 6.0, 0, 2000, _user(user_id), db)
        assert [w.i for w in ranged.words] == [1, 2] and ranged.words[0].raw == "world"
        page = await get_recording_transcript(client.id, rec.id, None, None, 0, 2, _user(user_id), db)
        assert len(page.words) == 2 and page.next_offset == 2
        rest = await get_recording_transcript(client.id, rec.id, None, None, 2, 2, _user(user_id), db)
        assert [w.i for w in rest.words] == [2] and rest.next_offset is None
        assert [s.first_word for s in rest.segments] == [2]
        _assert_clean(whole)
        with pytest.raises(HTTPException) as exc:
            await get_recording_transcript(client.id, rec.id, 5.0, 4.0, 0, 10, _user(user_id), db)
        assert exc.value.status_code == 422


async def test_transcript_missing_is_404(owner, db):
    from app.routers.recordings import get_recording_transcript

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{R}.get_transcript_row", AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc:
            await get_recording_transcript(client.id, rec.id, None, None, 0, 10, _user(user_id), db)
    assert exc.value.status_code == 404
