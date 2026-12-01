"""Story 31.3: the durable transcription job, its start rules, the state
machine additions, the sweep, usage accounting, and that no key reaches a log.

A small in-memory fake stands in for the SQLAlchemy session (dispatching on
each statement's entity); storage and the provider are fakes.
"""
import asyncio
import contextlib
import logging
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy.sql.dml import Delete, Insert

from app.db.repositories.models import (
    Job,
    SourceRecording,
    SourceTranscript,
    SourceTranscriptPart,
    utcnow,
)
from app.services import recordings as rec_svc
from app.services.clipping_limits import (
    TRANSCRIPTION_BACKOFF_CAP_SECONDS,
    TRANSCRIPTION_CONCURRENCY,
    TRANSCRIPTION_MAX_ATTEMPTS,
)
from app.services.transcription import job as job_mod
from app.services.transcription.base import PartTranscript, TranscribedWord, TranscriptionProviderError
from app.services.transcription.openai_whisper import OpenAIWhisperProvider
from app.services.transcription.store import encode_segments, encode_words
from app.services.transcription.usage import TranscriptionAllowance

SECRET = "sk-test-DO-NOT-LEAK-456"


class _Result:
    def __init__(self, items):
        self._items = list(items)

    def scalars(self):
        return self

    def first(self):
        return self._items[0] if self._items else None

    def all(self):
        return self._items

    def scalar(self):
        return self._items[0] if self._items else None


class FakeSession:
    """Just enough of AsyncSession for the job: one recording, its jobs and rows."""

    def __init__(self, recording, jobs=()):
        self.rows = {Job: list(jobs), SourceRecording: [recording], SourceTranscriptPart: [], SourceTranscript: []}
        self.usage = []
        self.commits = 0

    async def execute(self, stmt):
        if isinstance(stmt, Insert):
            self.usage.append(stmt.compile().params)
            return _Result([])
        if isinstance(stmt, Delete):
            model = next(m for m in self.rows if m.__tablename__ == stmt.table.name)
            self.rows[model] = []
            return _Result([])
        desc = stmt.column_descriptions
        entity = desc[0]["entity"]
        items = list(self.rows[entity])
        if entity is SourceTranscriptPart:
            items.sort(key=lambda r: r.part_index)
        if entity is Job:
            items.sort(key=lambda j: j.created_at, reverse=True)
        if desc[0]["expr"] is not entity:  # column select (part_index, part_key)
            return _Result([(r.part_index, r.part_key) for r in items])
        return _Result(items)

    def add(self, obj):
        self.rows[type(obj)].append(obj)

    async def delete(self, obj):
        self.rows[type(obj)].remove(obj)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass

    async def flush(self):
        pass


def _parts(n=3, duration=600.0, last=100.0):
    out, start = [], 0.0
    for i in range(n):
        d = last if i == n - 1 else duration
        out.append({
            "index": i, "start_seconds": start, "duration_seconds": d, "byte_size": 1000 + i,
            "content_type": "audio/webm", "object_path": f"c/r/part-{i:03d}.webm",
            "confirmed_at": "2026-11-30T12:00:00",
        })
        start += d
    return out


def _recording(status="transcribing", parts=None, **kw):
    parts = _parts() if parts is None else parts
    data = dict(
        id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(), file_name="talk.mp4", byte_size=1,
        duration_seconds=sum(p["duration_seconds"] for p in parts) or 10.0, width=2, height=2, container="mp4",
        has_audio=True, fingerprint="v1:1:" + "0" * 64, status=status, audio_parts=parts,
        audio_part_count=len(parts), audio_format="opus-webm", created_at=utcnow(), updated_at=utcnow(),
    )
    data.update(kw)
    return SourceRecording(**data)


def _job(recording, status="pending"):
    return Job(
        job_type=job_mod.JOB_TYPE, status=status, client_id=recording.client_id, user_id=recording.user_id,
        result={"recording_id": str(recording.id), "parts_total": len(recording.audio_parts), "parts_done": 0},
    )


class FakeProvider:
    name = "fake"
    model = "fake-1"

    def __init__(self, failures=None, delay=0.0):
        self.calls = []
        self.failures = failures or {}
        self.delay = delay
        self.active = 0
        self.max_active = 0

    def is_configured(self):
        return True

    async def transcribe(self, audio, *, content_type, filename, language=None, prompt=None):
        self.calls.append(filename)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            plan = self.failures.get(filename)
            if plan:
                exc = plan.pop(0)
                if exc is not None:
                    raise exc
            index = int(filename.split("-")[1].split(".")[0])
            words = [] if index == 99 else [
                TranscribedWord(0.5, 1.0, f"w{index}a", f"W{index}a,"), TranscribedWord(1.2, 1.8, f"w{index}b", f"w{index}b.")
            ]
            return PartTranscript(words=words, text=f"W{index}a, w{index}b.", language="english", duration=600.0)
        finally:
            self.active -= 1


def _storage(recording, *, sizes=None, types=None):
    sizes = sizes or {}
    types = types or {}

    async def info(bucket, path):
        part = next(p for p in recording.audio_parts if p["object_path"] == path)
        return {"size": sizes.get(part["index"], part["byte_size"]), "content_type": types.get(part["index"], "audio/webm")}

    async def download(bucket, path):
        part = next(p for p in recording.audio_parts if p["object_path"] == path)
        return b"x" * part["byte_size"]

    stack = ExitStack()
    stack.enter_context(patch.object(job_mod.supabase_storage, "object_info", side_effect=info))
    stack.enter_context(patch.object(job_mod.supabase_storage, "download_file", side_effect=download))
    release = stack.enter_context(patch.object(job_mod, "release_recording_audio", AsyncMock()))
    return stack, release


async def _no_sleep(_):
    return None


# ── Happy path, merge, usage, audio release ───────────────────────────────────


async def test_job_transcribes_merges_stores_charges_and_releases_audio():
    rec = _recording()
    job = _job(rec)
    db = FakeSession(rec, [job])
    provider = FakeProvider()
    stack, release = _storage(rec)
    with stack:
        outcome = await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep)
    assert outcome == "complete"
    assert sorted(provider.calls) == ["part-000.webm", "part-001.webm", "part-002.webm"]
    assert rec.status == "transcribed" and job.status == "complete"
    [transcript] = db.rows[SourceTranscript]
    assert transcript.word_count == 6 and transcript.provider == "fake" and transcript.model == "fake-1"
    assert transcript.words["start"] == [0.5, 1.2, 600.5, 601.2, 1200.5, 1201.2]
    assert transcript.words["text"][0] == "W0a," and transcript.words["raw"][0] == "w0a"
    assert db.rows[SourceTranscriptPart] == []  # per-part results removed after the merge
    assert len(db.usage) == 1 and db.usage[0]["seconds"] == pytest.approx(1300.0)
    assert db.usage[0]["user_id"] == rec.user_id and db.usage[0]["client_id"] == rec.client_id
    release.assert_awaited_once()
    assert release.await_args.kwargs == {"reason": "transcribed"}
    assert job.result["parts_done"] == 3 and job.result["word_count"] == 6


async def test_parts_run_in_bounded_parallel():
    rec = _recording(parts=_parts(n=7))
    job = _job(rec)
    db = FakeSession(rec, [job])
    provider = FakeProvider(delay=0.01)
    stack, _ = _storage(rec)
    with stack:
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "complete"
    assert len(provider.calls) == 7
    assert 1 < provider.max_active <= TRANSCRIPTION_CONCURRENCY


async def test_a_part_with_no_speech_is_fine():
    parts = _parts(n=2)
    parts[1]["object_path"] = "c/r/part-099.webm"
    rec = _recording(parts=parts)
    job = _job(rec)
    db = FakeSession(rec, [job])
    stack, _ = _storage(rec)
    with stack:
        # Part 1 is sent as part-001 by index; make the provider return no words for it.
        provider = FakeProvider()
        orig = provider.transcribe

        async def silent(audio, **kw):
            out = await orig(audio, **kw)
            return out if kw["filename"] == "part-000.webm" else PartTranscript([], "", "english", 100.0)

        provider.transcribe = silent
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "complete"
    assert db.rows[SourceTranscript][0].word_count == 2


# ── Resume and dedup of finished parts ────────────────────────────────────────


def _done_row(rec, index, key=None):
    part = rec.audio_parts[index]
    return SourceTranscriptPart(
        recording_id=rec.id, part_index=index, part_key=key or job_mod.part_key(part), language="english",
        duration_seconds=part["duration_seconds"],
        words=encode_words([TranscribedWord(0.1, 0.2, f"done{index}", f"Done{index}")]),
        segments=encode_segments([]), text=f"Done{index}",
    )


async def test_resume_after_a_crash_never_resends_finished_parts():
    rec = _recording()
    job = _job(rec)
    db = FakeSession(rec, [job])
    db.rows[SourceTranscriptPart] = [_done_row(rec, 0), _done_row(rec, 1)]
    provider = FakeProvider()
    stack, _ = _storage(rec)
    with stack:
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "complete"
    assert provider.calls == ["part-002.webm"]
    words = db.rows[SourceTranscript][0].words
    assert words["raw"][:2] == ["done0", "done1"] and words["start"][1] == 600.1


async def test_a_result_for_other_audio_is_discarded_and_resent():
    rec = _recording()
    job = _job(rec)
    db = FakeSession(rec, [job])
    db.rows[SourceTranscriptPart] = [_done_row(rec, 0, key="old|1|0.0")]
    provider = FakeProvider()
    stack, _ = _storage(rec)
    with stack:
        await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep)
    assert "part-000.webm" in provider.calls


# ── Retry and backoff bounds; failures keep audio and are not charged ─────────


async def test_retryable_failures_back_off_then_succeed():
    rec = _recording(parts=_parts(n=1, last=60.0))
    job = _job(rec)
    db = FakeSession(rec, [job])
    err = TranscriptionProviderError("rate_limited", "429", retryable=True, retry_after=5.0)
    provider = FakeProvider(failures={"part-000.webm": [err, TranscriptionProviderError("network", "x", retryable=True)]})
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    stack, _ = _storage(rec)
    with stack:
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=sleep) == "complete"
    assert len(provider.calls) == 3
    assert sleeps[0] >= 5.0  # Retry-After honoured
    assert all(0 < s <= TRANSCRIPTION_BACKOFF_CAP_SECONDS for s in sleeps)


def test_backoff_is_capped_and_grows():
    assert job_mod.backoff_seconds(1, rng=lambda: 0.0) == 2.0
    assert job_mod.backoff_seconds(2, rng=lambda: 0.0) == 4.0
    assert job_mod.backoff_seconds(10, rng=lambda: 1.0) == TRANSCRIPTION_BACKOFF_CAP_SECONDS
    assert job_mod.backoff_seconds(1, retry_after=999) == TRANSCRIPTION_BACKOFF_CAP_SECONDS


async def test_retries_are_bounded_and_failure_keeps_audio_and_is_not_charged():
    rec = _recording(parts=_parts(n=2))
    job = _job(rec)
    db = FakeSession(rec, [job])
    always = [TranscriptionProviderError("provider_unavailable", "503", retryable=True)] * 10
    provider = FakeProvider(failures={"part-001.webm": list(always)})
    stack, release = _storage(rec)
    with stack:
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "failed"
    assert provider.calls.count("part-001.webm") == TRANSCRIPTION_MAX_ATTEMPTS
    assert rec.status == "transcription_failed" and rec.failure_reason == "provider_unavailable"
    assert job.status == "failed" and job.result["failure_code"] == "provider_unavailable"
    assert db.usage == [] and db.rows[SourceTranscript] == []
    release.assert_not_awaited()
    # Part 0 finished and is kept for the retry.
    assert [r.part_index for r in db.rows[SourceTranscriptPart]] == [0]


async def test_non_retryable_failure_stops_at_once():
    rec = _recording(parts=_parts(n=1, last=30.0))
    job = _job(rec)
    db = FakeSession(rec, [job])
    provider = FakeProvider(failures={"part-000.webm": [TranscriptionProviderError("provider_rejected", "400", retryable=False)]})
    stack, _ = _storage(rec)
    with stack:
        await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep)
    assert len(provider.calls) == 1 and rec.failure_reason == "provider_rejected"


@pytest.mark.parametrize("sizes, types", [({0: 999}, {}), ({}, {0: "audio/wav"})])
async def test_a_changed_part_is_never_sent(sizes, types):
    rec = _recording(parts=_parts(n=1, last=30.0))
    job = _job(rec)
    db = FakeSession(rec, [job])
    provider = FakeProvider()
    stack, _ = _storage(rec, sizes=sizes, types=types)
    with stack:
        await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep)
    assert provider.calls == [] and rec.failure_reason == "audio_changed"


async def test_a_run_is_bounded_in_time():
    rec = _recording(parts=_parts(n=1, last=30.0))
    job = _job(rec)
    db = FakeSession(rec, [job])
    stack, _ = _storage(rec)
    with stack:
        out = await job_mod.run_transcription_job(
            db, job.id, provider=FakeProvider(delay=5), sleep=_no_sleep, timeout_seconds=0.05
        )
    assert out == "failed" and rec.status == "transcription_failed" and rec.failure_reason == "timed_out"


async def test_job_for_a_recording_no_longer_transcribing_is_failed_not_run():
    rec = _recording(status="audio_ready")
    job = _job(rec)
    db = FakeSession(rec, [job])
    provider = FakeProvider()
    assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "failed"
    assert provider.calls == [] and job.status == "failed"
    assert await job_mod.run_transcription_job(db, job.id, provider=provider) == "skipped"


# ── Start: dedup, states, limit hook ──────────────────────────────────────────


@contextlib.contextmanager
def _allow(allowed=True):
    # Story 31.11: the start takes the per-user allowance lock first and, on a
    # refusal, reads the plan limits for the message.
    from app.services.clipping_limits import clipping_limits_for_tier

    with (
        patch.object(job_mod, "lock_user_allowance", AsyncMock()),
        patch.object(job_mod, "get_clipping_limits", AsyncMock(return_value=clipping_limits_for_tier("growth"))),
        patch.object(
            job_mod, "check_transcription_allowance",
            AsyncMock(return_value=TranscriptionAllowance(allowed, 0.0, 72000 if not allowed else None, 1300.0)),
        ),
    ):
        yield


async def test_start_creates_one_job_and_moves_to_transcribing():
    rec = _recording(status="audio_ready")
    db = FakeSession(rec)
    with _allow():
        job, created = await job_mod.start_transcription(db, rec, rec.user_id, language="en", provider=FakeProvider())
    assert created and rec.status == "transcribing" and job.result["language"] == "en"
    assert job.result["recording_id"] == str(rec.id) and job.result["parts_total"] == 3


async def test_start_while_transcribing_returns_the_active_job():
    rec = _recording(status="transcribing")
    active = _job(rec, status="in_progress")
    db = FakeSession(rec, [active])
    job, created = await job_mod.start_transcription(db, rec, rec.user_id, provider=FakeProvider())
    assert job is active and not created and len(db.rows[Job]) == 1


async def test_start_after_a_dead_run_restarts():
    rec = _recording(status="transcribing", updated_at=utcnow() - timedelta(hours=2))
    dead = _job(rec, status="in_progress")
    db = FakeSession(rec, [dead])
    with _allow():
        job, created = await job_mod.start_transcription(db, rec, rec.user_id, provider=FakeProvider())
    assert created and job is not dead and dead.status == "failed" and rec.status == "transcribing"


@pytest.mark.parametrize(
    "status, code",
    [("transcribed", "ALREADY_TRANSCRIBED"), ("audio_uploading", "AUDIO_NOT_READY"), ("audio_expired", "AUDIO_NOT_READY")],
)
async def test_start_refuses_other_states(status, code):
    rec = _recording(status=status)
    with pytest.raises(job_mod.TranscriptionStartError) as exc:
        await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
    assert exc.value.code == code


async def test_start_refuses_unconfirmed_audio_unconfigured_provider_and_limit():
    parts = _parts()
    parts[1]["confirmed_at"] = None
    rec = _recording(status="audio_ready", parts=parts)
    with pytest.raises(job_mod.TranscriptionStartError) as exc:
        await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
    assert exc.value.code == "AUDIO_NOT_READY"

    rec = _recording(status="audio_ready")
    with pytest.raises(job_mod.TranscriptionStartError) as exc:
        await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=OpenAIWhisperProvider(api_key=""))
    assert exc.value.code == "TRANSCRIPTION_UNAVAILABLE"

    with _allow(False), pytest.raises(job_mod.TranscriptionStartError) as exc:
        await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
    assert exc.value.code == "TRANSCRIPTION_LIMIT" and rec.status == "audio_ready"


async def test_retry_after_failure_is_allowed():
    rec = _recording(status="transcription_failed", failure_reason="timed_out")
    with _allow():
        _, created = await job_mod.start_transcription(FakeSession(rec), rec, rec.user_id, provider=FakeProvider())
    assert created and rec.status == "transcribing" and rec.failure_reason is None


async def test_usage_allowance_uses_clipping_limits():
    from app.services.transcription import usage

    from app.services.clipping_limits import DEFAULT_CLIPPING_LIMITS

    db = AsyncMock()
    with (
        patch.object(usage, "get_clipping_limits", AsyncMock(return_value=DEFAULT_CLIPPING_LIMITS)),
        patch.object(usage, "reserved_seconds_in_flight", AsyncMock(return_value=0.0)),
        patch.object(usage, "transcribed_seconds_this_month", AsyncMock(return_value=71000.0)),
    ):
        assert not (await usage.check_transcription_allowance(db, uuid.uuid4(), 1300.0)).allowed
        assert (await usage.check_transcription_allowance(db, uuid.uuid4(), 900.0)).allowed


# ── State machine and sweep ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "current, target, ok",
    [
        ("audio_ready", "transcribing", True),
        ("transcribing", "transcribed", True),
        ("transcribing", "transcription_failed", True),
        ("transcription_failed", "transcribing", True),
        ("transcription_failed", "audio_expired", True),
        ("transcribed", "transcribing", False),
        ("transcribed", "audio_uploading", False),
        ("transcribing", "audio_ready", False),
        ("created", "transcribing", False),
    ],
)
def test_transcription_transitions(current, target, ok):
    assert rec_svc.can_transition(current, target) is ok


async def test_expired_retention_applies_to_failed_transcriptions():
    rec = _recording(status="transcription_failed")
    with patch.object(rec_svc, "delete_audio_objects", AsyncMock(return_value=True)):
        await rec_svc.release_recording_audio(rec, reason="expired")
    assert rec.status == "audio_expired" and rec.audio_parts == []


async def test_transcribed_release_keeps_status():
    rec = _recording(status="transcribed")
    with patch.object(rec_svc, "delete_audio_objects", AsyncMock(return_value=True)):
        await rec_svc.release_recording_audio(rec, reason="transcribed")
    assert rec.status == "transcribed" and rec.audio_deleted_at is not None


async def test_sweep_fails_a_stale_transcription_and_its_job():
    from app.workers import recording_cleanup

    rec = _recording(status="transcribing", updated_at=datetime(2026, 1, 1))
    job = _job(rec, status="in_progress")
    db = FakeSession(rec, [job])
    await recording_cleanup._fail_stale_transcription(db, rec, "timed_out")
    assert rec.status == "transcription_failed" and rec.failure_reason == "timed_out"
    assert job.status == "failed" and rec.audio_parts  # audio kept for the retry


async def test_sweep_runs_the_stale_transcription_phase():
    from app.workers import recording_cleanup

    calls = []

    async def fake_sweep(db, stmt, reason, *, action=None):
        calls.append((reason, action))
        return 0

    with patch.object(recording_cleanup, "_sweep", fake_sweep):
        counts = await recording_cleanup.sweep_recordings(AsyncMock())
    assert "stale_transcriptions" in counts
    assert ("timed_out", recording_cleanup._fail_stale_transcription) in calls


def test_reaper_only_fires_after_the_stale_window():
    fresh = _recording(status="transcribing")
    old = _recording(status="transcribing", updated_at=utcnow() - timedelta(minutes=61))
    assert not job_mod.is_stale(fresh) and job_mod.is_stale(old)
    assert job_mod.plain_failure_message("timed_out").startswith("Transcription took too long")
    for message in job_mod.FAILURE_MESSAGES.values():
        assert "—" not in message and "--" not in message


# ── Secrets never reach a log line ────────────────────────────────────────────


async def test_no_key_in_any_log_record(caplog):
    caplog.set_level(logging.DEBUG)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, json={"error": {"message": f"bad key {SECRET}"}})
        return httpx.Response(200, json={"text": "Hi.", "duration": 1.0, "language": "english",
                                         "words": [{"word": "Hi", "start": 0.0, "end": 0.4}]})

    provider = OpenAIWhisperProvider(api_key=SECRET, transport=httpx.MockTransport(handler))
    rec = _recording(parts=_parts(n=1, last=30.0))
    job = _job(rec)
    db = FakeSession(rec, [job])
    stack, _ = _storage(rec)
    with stack:
        assert await job_mod.run_transcription_job(db, job.id, provider=provider, sleep=_no_sleep) == "complete"
    assert caplog.records
    for record in caplog.records:
        text = record.getMessage()
        assert SECRET not in text and "Bearer" not in text and "token=" not in text
    assert SECRET not in repr(job.result) and SECRET not in repr(db.rows[SourceTranscript][0].words)


# ── Review fixes: superseded runs, charging, lost jobs, re-upload ─────────────


async def test_an_older_superseded_run_never_touches_the_recording():
    rec = _recording(parts=_parts(n=1, last=30.0))
    old = _job(rec, status="pending")
    old.created_at = utcnow() - timedelta(hours=1)
    newer = _job(rec, status="in_progress")
    db = FakeSession(rec, [old])  # the fake ignores WHERE; the latest run is patched in below
    stack, release = _storage(rec)
    with stack, patch.object(job_mod, "get_latest_transcription_job", AsyncMock(return_value=newer)):
        out = await job_mod.run_transcription_job(db, old.id, provider=FakeProvider(), sleep=_no_sleep)
    assert out == "failed" and old.status == "failed"
    assert rec.status == "transcribing" and newer.status == "in_progress"
    assert db.usage == [] and db.rows[SourceTranscript] == []
    release.assert_not_awaited()


async def test_usage_is_charged_to_the_user_who_started_the_run():
    rec = _recording(parts=_parts(n=1, last=30.0))
    job = _job(rec)
    job.user_id = uuid.uuid4()
    db = FakeSession(rec, [job])
    stack, _ = _storage(rec)
    with stack:
        await job_mod.run_transcription_job(db, job.id, provider=FakeProvider(), sleep=_no_sleep)
    assert db.usage[0]["user_id"] == job.user_id


async def test_a_pending_job_that_never_started_is_replaced():
    rec = _recording(status="transcribing")
    lost = _job(rec, status="pending")
    lost.created_at = utcnow() - timedelta(minutes=10)
    db = FakeSession(rec, [lost])
    with _allow():
        job, created = await job_mod.start_transcription(db, rec, rec.user_id, provider=FakeProvider())
    assert created and job is not lost and lost.status == "failed"


def test_a_failed_transcription_can_prepare_its_sound_again():
    assert rec_svc.can_transition("transcription_failed", "audio_uploading")
    assert "transcription_failed" in rec_svc.UPLOADABLE_STATUSES
    part = _parts(n=1)[0]
    assert job_mod.part_key(part) != job_mod.part_key({**part, "confirmed_at": "2026-12-01T00:00:00"})


def test_overlapping_segments_keep_words_in_time_order():
    from app.services.transcription.openai_whisper import parse_verbose_json

    out = parse_verbose_json({
        "text": "a b c d",
        "segments": [
            {"start": 0.0, "end": 3.0, "text": "a b"},
            {"start": 1.0, "end": 5.0, "text": "c d"},
        ],
        "words": [
            {"word": "a", "start": 0.0, "end": 0.5}, {"word": "b", "start": 0.6, "end": 1.0},
            {"word": "c", "start": 2.8, "end": 3.2}, {"word": "d", "start": 1.5, "end": 2.0},
        ],
    })
    starts = [w.start for w in out.words]
    assert starts == sorted(starts)
