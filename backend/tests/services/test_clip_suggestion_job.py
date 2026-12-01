"""Story 31.4: the durable clip suggestion job (start dedup, lost and stale
runs, cost guard, windows with bounded concurrency, one repair, resume,
timeout, superseded runs) and Anthropic/Gemini parity through the provider
adapter with fake clients. No live LLM call is made.

A small fake stands in for the SQLAlchemy session (jobs, one recording, one
Client); the clip repository and transcript loader are patched.
"""
import asyncio
import json
import re
import uuid
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import Client, Job, SourceRecording, utcnow
from app.services.clipping import suggestion_job as sj
from app.services.clipping.suggestion_llm import ProviderSuggestionLLM, get_suggestion_llm
from app.services.clipping.suggestion_usage import SuggestionAllowance
from tests.services.test_clip_suggestion_validation import make_transcript

M = "app.services.clipping.suggestion_job"


class _Result:
    def __init__(self, items):
        self._items = list(items)

    def scalars(self):
        return self

    def first(self):
        return self._items[0] if self._items else None

    def all(self):
        return self._items


class FakeSession:
    def __init__(self, recording, client=None, jobs=()):
        self.jobs = list(jobs)
        self.recording = recording
        self.client = client
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        if entity is Job:
            ids = [v for v in stmt.compile().params.values() if isinstance(v, uuid.UUID)]
            items = sorted(self.jobs, key=lambda j: j.created_at, reverse=True)
            if any(j.id in ids for j in self.jobs):  # lookup by job id (else: latest for the recording)
                items = [j for j in items if j.id in ids]
            return _Result(items)
        if entity is SourceRecording:
            return _Result([self.recording] if self.recording else [])
        if entity is Client:
            return _Result([self.client] if self.client else [])
        raise AssertionError(f"unexpected statement {stmt}")

    def add(self, obj):
        if isinstance(obj, Job):
            obj.id = obj.id or uuid.uuid4()
            obj.created_at = obj.created_at or utcnow()
            self.jobs.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


_WINDOW_RE = re.compile(r"Every time lies between ([0-9.]+) and ([0-9.]+)\.")


class FakeLLM:
    """Answers each window prompt with clips derived from the window bounds."""

    def __init__(self, reply=None, *, configured=True, name="fake"):
        self.name = name
        self.configured = configured
        self.prompts = []
        self.reply = reply or default_reply
        self.active = 0
        self.max_active = 0

    def is_configured(self):
        return self.configured

    async def complete(self, prompt, *, max_tokens):
        self.prompts.append(prompt)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            out = self.reply(prompt, len(self.prompts))
            if isinstance(out, BaseException):
                raise out
            return out
        finally:
            self.active -= 1


def window_of(prompt):
    m = _WINDOW_RE.search(prompt)
    return float(m.group(1)), float(m.group(2))


def default_reply(prompt, n):
    if prompt.startswith("Your previous reply"):
        return json.dumps({"clips": []})
    ws, we = window_of(prompt)
    clips = []
    t = ws
    score = 90
    while t + 25 <= we and len(clips) < 3:
        clips.append({"start": t, "end": t + 22, "title": f"Clip at {t:.0f}", "hook": "Listen", "score": score,
                      "reason": "It stands alone."})
        t += 40
        score -= 10
    return json.dumps({"clips": clips})


def _recording(status="transcribed"):
    now = utcnow()
    return SourceRecording(
        id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(), file_name="talk.mp4", byte_size=1,
        duration_seconds=3600.0, width=1920, height=1080, container="mp4", has_audio=True,
        fingerprint="v1:1:" + "ab" * 32, status=status, created_at=now, updated_at=now,
    )


def _client(rec):
    c = Client(user_id=rec.user_id, name="Acme")
    c.id = rec.client_id
    c.brand_voice_profile = {"voice_brief": "Warm and direct. Short sentences."}
    return c


def _job(rec, status="pending", age_minutes=0.0, **result):
    j = Job(job_type=sj.JOB_TYPE, status=status, client_id=rec.client_id, user_id=rec.user_id,
            result={"recording_id": str(rec.id), **result})
    j.id = uuid.uuid4()
    j.created_at = utcnow() - timedelta(minutes=age_minutes)
    return j


def _patches(stack, transcript, *, kept=(), allowed=True):
    replace = AsyncMock(return_value=[])
    stack.enter_context(patch(f"{M}.load_transcript", AsyncMock(return_value=transcript)))
    stack.enter_context(patch(f"{M}.kept_clip_ranges", AsyncMock(return_value=list(kept))))
    stack.enter_context(patch(f"{M}.replace_suggested_clips", replace))
    stack.enter_context(patch(
        f"{M}.check_suggestion_allowance",
        AsyncMock(return_value=SuggestionAllowance(allowed=allowed, used_runs=3, limit_runs=100)),
    ))
    record = AsyncMock()
    stack.enter_context(patch(f"{M}.record_suggestion_run", record))
    stack.enter_context(patch(f"{M}.lock_user_allowance", AsyncMock()))
    return replace, record


async def _start_and_run(db, rec, llm, **run_kw):
    job, created = await sj.start_suggestions(db, rec, rec.user_id, llm=llm)
    assert created
    outcome = await sj.run_suggestion_job(db, job.id, llm=llm, **run_kw)
    return job, outcome


# ── Happy path, repair, invalid output ───────────────────────────────────────


async def test_run_stores_ranked_snapped_candidates():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    t = make_transcript(30)
    llm = FakeLLM()
    with ExitStack() as stack:
        replace, record = _patches(stack, t)
        job, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "complete" and job.status == "complete"
    record.assert_awaited_once()
    clips = replace.call_args.kwargs["candidates"]
    assert [c["score"] for c in clips] == sorted((c["score"] for c in clips), reverse=True)
    for c in clips:
        assert 15 <= c["end"] - c["start"] <= 90
        assert c["start"] in t.starts and c["end"] in t.ends  # snapped to words
    assert replace.call_args.kwargs["job_id"] == job.id and job.result["clip_count"] == len(clips)
    assert "Warm and direct" in llm.prompts[0]  # Brand Voice note reaches the prompt


async def test_malformed_reply_is_repaired_once():
    rec = _recording()
    db = FakeSession(rec, _client(rec))

    def reply(prompt, n):
        if n == 1:
            return "Here are your clips: [start=0"
        return json.dumps({"clips": [{"start": 0, "end": 22, "title": "Fixed", "score": 60, "reason": "r."}]})

    llm = FakeLLM(reply)
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(10))
        _, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "complete" and len(llm.prompts) == 2
    assert llm.prompts[1].startswith("Your previous reply") and "Here are your clips" in llm.prompts[1]
    assert replace.call_args.kwargs["candidates"][0]["title"] == "Fixed"


async def test_unrepairable_reply_fails_with_plain_reason_and_keeps_old_clips():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    llm = FakeLLM(lambda p, n: "nope")
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(10))
        job, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "failed" and job.result["failure_code"] == "no_valid_candidates"
    assert len(llm.prompts) == 2  # exactly one repair attempt
    replace.assert_not_awaited()
    assert sj.plain_failure_message("no_valid_candidates")


async def test_all_invalid_candidates_fail_the_run():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    bad = {"clips": [{"start": 20, "end": 10, "title": "x", "score": 50},
                     {"start": 0, "end": 3, "title": "short", "score": 50},
                     {"start": 0, "end": 30, "title": "x", "score": 500}]}
    llm = FakeLLM(lambda p, n: json.dumps(bad))
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(10))
        job, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "failed" and job.result["failure_code"] == "no_valid_candidates"
    replace.assert_not_awaited()


EMPTY = json.dumps({"clips": []})


async def test_a_run_that_finds_nothing_is_given_back():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        _, record = _patches(stack, make_transcript(10))
        refund = stack.enter_context(patch(f"{M}.refund_suggestion_run", AsyncMock(return_value=True)))
        job, outcome = await _start_and_run(db, rec, FakeLLM(lambda p, n: EMPTY))
    assert outcome == "failed" and job.error_details == "no_valid_candidates" and job.completed_at
    record.assert_awaited_once()
    refund.assert_awaited_once()
    assert refund.call_args.kwargs == {
        "user_id": rec.user_id, "client_id": rec.client_id, "month": date.fromisoformat(job.result["charges"][0]),
    }
    assert job.result["refunded"] is True and job.result["empty_runs"] == 1
    assert sj.plain_failure_message("no_valid_candidates", refunded=True).endswith("This run was not counted.")


async def test_empty_runs_in_a_row_are_given_back_only_a_few_times():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    refunded = []
    with ExitStack() as stack:
        _, record = _patches(stack, make_transcript(10))
        refund = stack.enter_context(patch(f"{M}.refund_suggestion_run", AsyncMock(return_value=True)))
        for i in range(sj.FREE_EMPTY_RUNS + 2):
            job, _ = await _start_and_run(db, rec, FakeLLM(lambda p, n: EMPTY))
            job.created_at = utcnow() - timedelta(minutes=10 - i)
            refunded.append(job.result["refunded"])
    assert refunded == [True] * sj.FREE_EMPTY_RUNS + [False, False]
    assert record.await_count == sj.FREE_EMPTY_RUNS + 2 and refund.await_count == sj.FREE_EMPTY_RUNS


async def test_a_run_with_clips_or_a_failure_of_the_service_is_not_given_back():
    for llm in (FakeLLM(), FakeLLM(lambda p, n: RuntimeError("down"))):
        rec = _recording()
        db = FakeSession(rec, _client(rec))
        with ExitStack() as stack:
            _patches(stack, make_transcript(10))
            refund = stack.enter_context(patch(f"{M}.refund_suggestion_run", AsyncMock(return_value=True)))
            job, _ = await _start_and_run(db, rec, llm)
        refund.assert_not_awaited()
        assert job.result["refunded"] is False


async def test_a_resumed_run_that_finds_nothing_gives_back_the_count_of_the_run_it_continues():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        _, record = _patches(stack, make_transcript(10))
        refund = stack.enter_context(patch(f"{M}.refund_suggestion_run", AsyncMock(return_value=True)))
        first, _ = await _start_and_run(db, rec, FakeLLM(lambda p, n: RuntimeError("down")))
        first.created_at = utcnow() - timedelta(minutes=1)
        second, _ = await _start_and_run(db, rec, FakeLLM(lambda p, n: EMPTY))
    assert record.await_count == 1 and second.result["counted"] is False
    refund.assert_awaited_once()
    assert second.result["refunded"] is True


async def test_a_run_ended_elsewhere_is_not_given_back():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    job = _job(rec, status="failed", failure_code="timed_out", charges=["2026-12-01"], empty_runs=0)
    db.jobs.append(job)
    with patch(f"{M}.refund_suggestion_run", AsyncMock(return_value=True)) as refund:
        await sj._finish_empty(db, job.id)
    refund.assert_not_awaited()
    assert job.result["failure_code"] == "timed_out"


async def test_a_refund_that_fails_still_ends_the_run():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        _patches(stack, make_transcript(10))
        stack.enter_context(patch(f"{M}.refund_suggestion_run", AsyncMock(side_effect=RuntimeError("db"))))
        job, outcome = await _start_and_run(db, rec, FakeLLM(lambda p, n: EMPTY))
    assert outcome == "failed" and job.status == "failed" and job.result["refunded"] is False


async def test_new_suggestions_never_overlap_kept_clips():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(30), kept=[(0.0, 30.0)])
        _, outcome = await _start_and_run(db, rec, FakeLLM())
    assert outcome == "complete"
    assert all(c["start"] >= 29.0 for c in replace.call_args.kwargs["candidates"])


# ── Windows: concurrency, dedup, caps ────────────────────────────────────────


async def test_long_transcript_uses_bounded_concurrent_windows_and_dedups(monkeypatch):
    monkeypatch.setattr(sj, "SUGGESTION_WINDOW_TOKENS", 1200)
    monkeypatch.setattr(sj, "SUGGESTION_MAX_CANDIDATES", 5)
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    t = make_transcript(200)
    windows, _ = sj.build_plan(t)
    assert len(windows) > sj.SUGGESTION_CONCURRENCY

    def reply(prompt, n):
        ws, we = window_of(prompt)
        # Every window also proposes the same global moment (seen through overlap).
        return json.dumps({"clips": [
            {"start": 0, "end": 22, "title": "Same", "score": 99, "reason": "r."} if ws <= 0.5 else
            {"start": ws, "end": ws + 22, "title": "Own", "score": 40, "reason": "r."},
            {"start": ws, "end": ws + 22, "title": "Dup", "score": 30, "reason": "r."},
        ]})

    llm = FakeLLM(reply)
    with ExitStack() as stack:
        replace, _ = _patches(stack, t)
        job, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "complete"
    assert len(llm.prompts) == len(windows) and llm.max_active <= sj.SUGGESTION_CONCURRENCY
    clips = replace.call_args.kwargs["candidates"]
    assert len(clips) <= 5
    for a in clips:
        for b in clips:
            if a is not b:
                assert min(a["end"], b["end"]) - max(a["start"], b["start"]) <= 1.0
    assert job.result["windows_done"] == job.result["windows_total"] == len(windows)


async def test_too_many_windows_is_refused_at_start(monkeypatch):
    monkeypatch.setattr(sj, "SUGGESTION_WINDOW_TOKENS", 50)
    monkeypatch.setattr(sj, "SUGGESTION_MAX_WINDOWS", 2)
    rec = _recording()
    db = FakeSession(rec)
    with ExitStack() as stack:
        _patches(stack, make_transcript(50))
        with pytest.raises(sj.SuggestionStartError) as exc:
            await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert exc.value.code == "TRANSCRIPT_TOO_LONG"


# ── Failures, resume, timeout ────────────────────────────────────────────────


async def test_provider_failure_fails_run_and_retry_resumes_missing_windows(monkeypatch):
    monkeypatch.setattr(sj, "SUGGESTION_WINDOW_TOKENS", 1200)
    monkeypatch.setattr(sj, "SUGGESTION_CONCURRENCY", 1)
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    t = make_transcript(150)
    windows, _ = sj.build_plan(t)
    assert len(windows) >= 3

    def flaky(prompt, n):
        return RuntimeError("overloaded") if n == 2 else default_reply(prompt, n)

    first_llm = FakeLLM(flaky)
    with ExitStack() as stack:
        replace, record = _patches(stack, t)
        first, outcome = await _start_and_run(db, rec, first_llm)
        assert outcome == "failed" and first.result["failure_code"] == "provider_unavailable"
        assert first.result["windows_done"] == 1 and replace.await_count == 0
        assert record.await_count == 1

        second_llm = FakeLLM()
        second, outcome = await _start_and_run(db, rec, second_llm)
        assert record.await_count == 1  # resuming a run that failed on our side is not a new run
    assert outcome == "complete"
    assert second.result["resumed_from"] == str(first.id) and second.result["counted"] is False
    assert len(second_llm.prompts) == len(windows) - 1  # the finished window is not sent again


async def test_free_resumes_are_bounded_and_then_need_the_allowance():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    t = make_transcript(10)
    _, key = sj.build_plan(t, provider="fake", brand_voice_profile=_client(rec).brand_voice_profile)
    db.jobs.append(_job(rec, status="failed", age_minutes=1, plan_key=key, failure_code="timed_out",
                        windows={}, free_retries=sj.FREE_RETRIES))
    with ExitStack() as stack:
        _, record = _patches(stack, t, allowed=False)
        with pytest.raises(sj.SuggestionStartError) as exc:
            await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert exc.value.code == "SUGGESTION_LIMIT"
    # Story 31.11: the refusal carries the upgrade path for the UI.
    assert exc.value.detail["upgrade_url"] == "/account#choose-plan" and "plan" in exc.value.detail
    record.assert_not_awaited()


async def test_retry_after_no_valid_candidates_starts_fresh_and_counts():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    t = make_transcript(10)
    _, key = sj.build_plan(t, provider="fake", brand_voice_profile=_client(rec).brand_voice_profile)
    db.jobs.append(_job(rec, status="failed", age_minutes=1, plan_key=key, failure_code="no_valid_candidates",
                        windows={"0": []}))
    with ExitStack() as stack:
        _, record = _patches(stack, t)
        job, created = await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert created and job.result["windows"] == {} and job.result["resumed_from"] is None
    record.assert_awaited_once()


async def test_full_recording_fails_with_clip_limit(monkeypatch):
    monkeypatch.setattr(sj, "MAX_CLIPS_PER_RECORDING", 2)
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(30), kept=[(500.0, 520.0), (600.0, 620.0)])
        job, outcome = await _start_and_run(db, rec, FakeLLM())
    assert outcome == "failed" and job.result["failure_code"] == "clip_limit"
    replace.assert_not_awaited()


async def test_room_below_the_candidate_cap_limits_new_suggestions(monkeypatch):
    monkeypatch.setattr(sj, "MAX_CLIPS_PER_RECORDING", 3)
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(40), kept=[(900.0, 910.0), (950.0, 960.0)])
        _, outcome = await _start_and_run(db, rec, FakeLLM())
    assert outcome == "complete" and len(replace.call_args.kwargs["candidates"]) == 1


async def test_timeout_waits_for_an_in_flight_window_commit():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    order = []

    async def slow_commit():
        order.append("commit-start")
        await asyncio.sleep(0.2)
        order.append("commit-end")

    async def rollback():
        order.append("rollback")

    with ExitStack() as stack:
        _patches(stack, make_transcript(10))
        job, _ = await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
        db.commit = slow_commit
        db.rollback = rollback
        outcome = await sj.run_suggestion_job(db, job.id, llm=FakeLLM(), timeout_seconds=0.1)
    assert outcome == "failed" and job.result["failure_code"] == "timed_out"
    # The window's commit started before the timeout and finished before the failure path rolled back.
    window_commit_end = [i for i, x in enumerate(order) if x == "commit-end"][2]  # 3rd: the window commit
    assert order.index("rollback") > window_commit_end


async def test_changed_plan_does_not_reuse_old_windows():
    rec = _recording()
    db = FakeSession(rec, _client(rec), jobs=[_job(rec, status="failed", age_minutes=1, plan_key="other",
                                                    windows={"0": [{"start": 0, "end": 20}]})])
    with ExitStack() as stack:
        _patches(stack, make_transcript(10))
        job, created = await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert created and job.result["windows"] == {} and job.result["resumed_from"] is None


async def test_timeout_fails_and_keeps_finished_windows():
    rec = _recording()
    db = FakeSession(rec, _client(rec))

    class Slow(FakeLLM):
        async def complete(self, prompt, *, max_tokens):
            await asyncio.sleep(5)

    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(10))
        job, outcome = await _start_and_run(db, rec, Slow(), timeout_seconds=0.05)
    assert outcome == "failed" and job.result["failure_code"] == "timed_out"
    replace.assert_not_awaited()


async def test_unconfigured_provider_at_run_time_fails():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    job = _job(rec, plan_key="k", windows={}, windows_total=1, windows_done=0)
    db.jobs.append(job)
    with ExitStack() as stack:
        _patches(stack, make_transcript(10))
        outcome = await sj.run_suggestion_job(db, job.id, llm=FakeLLM(configured=False))
    assert outcome == "failed" and job.result["failure_code"] == "not_configured"


async def test_superseded_run_never_writes_clips():
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    old = _job(rec, age_minutes=1)
    newer = _job(rec, status="in_progress", age_minutes=0)
    db.jobs += [old, newer]
    with ExitStack() as stack:
        replace, _ = _patches(stack, make_transcript(10))
        outcome = await sj.run_suggestion_job(db, old.id, llm=FakeLLM())
    assert outcome == "failed" and old.result["failure_code"] == "interrupted"
    replace.assert_not_awaited()


async def test_run_skips_non_pending_and_fails_without_recording_or_transcript():
    rec = _recording()
    done = _job(rec, status="complete")
    db = FakeSession(rec, jobs=[done])
    assert await sj.run_suggestion_job(db, done.id, llm=FakeLLM()) == "skipped"

    gone = _job(rec)
    db2 = FakeSession(None, jobs=[gone])
    assert await sj.run_suggestion_job(db2, gone.id, llm=FakeLLM()) == "failed"
    assert gone.result["failure_code"] == "interrupted"

    no_t = _job(rec)
    db3 = FakeSession(rec, jobs=[no_t])
    with ExitStack() as stack:
        _patches(stack, None)
        assert await sj.run_suggestion_job(db3, no_t.id, llm=FakeLLM()) == "failed"
    assert no_t.result["failure_code"] == "transcript_missing"


# ── Start rules ──────────────────────────────────────────────────────────────


async def test_start_dedups_an_active_run():
    rec = _recording()
    active = _job(rec, status="in_progress", age_minutes=2)
    db = FakeSession(rec, jobs=[active])
    with ExitStack() as stack:
        _, record = _patches(stack, make_transcript(10))
        job, created = await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert job is active and not created
    record.assert_not_awaited()  # joining is not a new run


@pytest.mark.parametrize("status,age,code", [("in_progress", 30, "timed_out"), ("pending", 6, "interrupted")])
async def test_start_replaces_stale_or_lost_runs(status, age, code):
    rec = _recording()
    dead = _job(rec, status=status, age_minutes=age)
    db = FakeSession(rec, jobs=[dead])
    with ExitStack() as stack:
        _patches(stack, make_transcript(10))
        job, created = await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM())
    assert created and job is not dead
    assert dead.status == "failed" and dead.result["failure_code"] == code


async def test_reap_if_dead_handles_stale_and_lost_runs():
    rec = _recording()
    dead = _job(rec, status="in_progress", age_minutes=sj.SUGGESTION_STALE_MINUTES + 1)
    assert sj.reap_if_dead(dead) and dead.result["failure_code"] == "timed_out"
    lost = _job(rec, status="pending", age_minutes=sj.SUGGESTION_LOST_PENDING_MINUTES + 1)
    assert sj.reap_if_dead(lost) and lost.result["failure_code"] == "interrupted"
    live = _job(rec, status="in_progress", age_minutes=6)
    assert not sj.reap_if_dead(live) and live.status == "in_progress"
    assert not sj.reap_if_dead(None)


async def test_latest_job_lookup_is_scoped_to_type_tenant_and_recording():
    from sqlalchemy.dialects import postgresql

    captured = {}

    class Capture:
        async def execute(self, stmt):
            captured["sql"] = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
            return _Result([])

    cid, rid = uuid.uuid4(), uuid.uuid4()
    await sj.get_latest_suggestion_job(Capture(), cid, rid, for_update=True)
    sql = captured["sql"]
    assert "'clip_suggestion'" in sql and str(cid) in sql and f"'{rid}'" in sql and "->>" in sql
    assert "ORDER BY jobs.created_at DESC" in sql and "LIMIT 1" in sql and "FOR UPDATE" in sql


def test_plan_key_follows_provider_and_brand_voice():
    t = make_transcript(10)
    base = sj.build_plan(t, provider="anthropic", brand_voice_profile=None)[1]
    assert base != sj.build_plan(t, provider="gemini", brand_voice_profile=None)[1]
    assert base != sj.build_plan(t, provider="anthropic", brand_voice_profile={"voice_brief": "Playful."})[1]


@pytest.mark.parametrize(
    "status,transcript,configured,allowed,code",
    [
        ("transcribing", "yes", True, True, "TRANSCRIPT_NOT_READY"),
        ("transcribed", None, True, True, "TRANSCRIPT_NOT_READY"),
        ("transcribed", "yes", False, True, "SUGGESTIONS_UNAVAILABLE"),
        ("transcribed", "yes", True, False, "SUGGESTION_LIMIT"),
    ],
)
async def test_start_refusals(status, transcript, configured, allowed, code):
    rec = _recording(status=status)
    db = FakeSession(rec)
    with ExitStack() as stack:
        _, record = _patches(stack, make_transcript(10) if transcript else None, allowed=allowed)
        with pytest.raises(sj.SuggestionStartError) as exc:
            await sj.start_suggestions(db, rec, rec.user_id, llm=FakeLLM(configured=configured))
    assert exc.value.code == code
    record.assert_not_awaited()
    assert db.jobs == []


# ── Provider parity (fake clients, no network) ───────────────────────────────

_PARITY_REPLY = json.dumps({"clips": [
    {"start": 0.0, "end": 22.0, "title": "Opening — idea", "hook": "Here is why", "score": 81, "reason": "Strong start."},
    {"start": 30.0, "end": 55.0, "title": "Second", "hook": "", "score": 64, "reason": "Complete thought."},
]})


async def _run_with_provider(provider):
    rec = _recording()
    db = FakeSession(rec, _client(rec))
    with ExitStack() as stack:
        stack.enter_context(patch("app.core.config.settings.ANTHROPIC_API_KEY", "test-key"))
        stack.enter_context(patch("app.core.config.settings.GEMINI_API_KEY", "test-key"))
        if provider == "anthropic":
            client = MagicMock()
            client.messages.create = AsyncMock(return_value=MagicMock(content=[MagicMock(text=_PARITY_REPLY)]))
            stack.enter_context(patch("app.integrations.anthropic_client._client", client))
        else:
            client = MagicMock()
            client.aio.models.generate_content = AsyncMock(return_value=MagicMock(text=_PARITY_REPLY))
            stack.enter_context(patch("app.integrations.gemini._client", client))
        llm = get_suggestion_llm(provider)
        assert isinstance(llm, ProviderSuggestionLLM) and llm.name == provider and llm.is_configured()
        replace, _ = _patches(stack, make_transcript(20))
        _, outcome = await _start_and_run(db, rec, llm)
    assert outcome == "complete"
    return replace.call_args.kwargs["candidates"], client


async def test_anthropic_and_gemini_produce_identical_clips():
    a, a_client = await _run_with_provider("anthropic")
    g, g_client = await _run_with_provider("gemini")
    assert a == g and len(a) == 2 and a[0]["title"] == "Opening, idea"
    assert a_client.messages.create.await_args.kwargs["max_tokens"] == sj.SUGGESTION_MAX_OUTPUT_TOKENS
    g_kwargs = g_client.aio.models.generate_content.await_args.kwargs
    assert "TRANSCRIPT" in g_kwargs["contents"] and "config" in g_kwargs


def test_provider_without_key_or_unknown_is_not_configured():
    with patch("app.core.config.settings.GEMINI_API_KEY", ""):
        assert not get_suggestion_llm("gemini").is_configured()
    with patch("app.core.config.settings.ANTHROPIC_API_KEY", "k"), patch("app.core.config.settings.GEMINI_API_KEY", "k"):
        assert not get_suggestion_llm("openai").is_configured()
