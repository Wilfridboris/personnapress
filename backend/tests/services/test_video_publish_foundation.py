"""Durable, processing-aware video publish foundation (Story 29.3).

End to end through the real engine with the test-only fake platform
(``fake_video_platform``): PULL and PUSH step sets, an in-memory leg whose
claim lease honours a fake clock, and continuations fired at their recorded
time. Verified against mocks only: no Postgres, no APScheduler process, no
platform API.
"""

import json
import logging
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import utcnow
from app.services import video_publish as vp
from app.services.publishing import (
    PUBLISH_CLAIM_TTL_SECONDS,
    derive_campaign_status,
    has_publish_continuation,
)
from app.services.video_constraints import VIDEO_CONSTRAINTS
from tests.services.fake_video_platform import (
    PULL,
    PUSH,
    SECRET_TOKEN,
    UPLOAD_URL,
    FakeFile,
    FakeServer,
    Harness,
    publish_once,
    pull_plan,
    push_plan,
)


@pytest.fixture(autouse=True)
def _reset_metrics():
    vp.reset_step_metrics()
    yield
    vp.reset_step_metrics()


# --- Wait policy -------------------------------------------------------------


def test_policy_uses_documented_values_then_overrides_then_defaults():
    ig = vp.processing_wait_policy("instagram", "reel")
    assert (ig.poll_interval_seconds, ig.max_wait_seconds) == (60, 300)
    threads = vp.processing_wait_policy("threads", "video")
    assert threads.initial_delay_seconds == 30 and threads.max_wait_seconds == 300
    x = vp.processing_wait_policy("x", "video")
    assert (x.poll_interval_seconds, x.max_wait_seconds) == (10, 30 * 60)
    unknown = vp.processing_wait_policy("fakepull", "video")
    assert unknown.poll_interval_seconds == vp.PROCESSING_DEFAULT_POLL_INTERVAL_SECONDS
    assert unknown.max_wait_seconds == vp.PROCESSING_DEFAULT_MAX_WAIT_SECONDS


def test_no_wait_slice_or_upload_budget_can_outlive_the_claim():
    for platform, fmt in VIDEO_CONSTRAINTS:
        policy = vp.processing_wait_policy(platform, fmt)
        # inline slice plus one more poll interval stays inside the lease
        assert policy.inline_slice_seconds + policy.poll_interval_seconds < PUBLISH_CLAIM_TTL_SECONDS
    assert vp.UPLOAD_STEP_BUDGET_SECONDS < PUBLISH_CLAIM_TTL_SECONDS


def test_continuation_interval_backs_off_and_respects_retry_after():
    policy = vp.ProcessingWaitPolicy(poll_interval_seconds=10, max_wait_seconds=600)
    assert policy.continuation_interval(0) == 10
    assert policy.continuation_interval(2) == pytest.approx(22.5)
    assert policy.continuation_interval(20) == vp.PROCESSING_MAX_POLL_INTERVAL_SECONDS
    assert policy.continuation_interval(0, retry_after=45) == 45


# --- Results and status derivation -------------------------------------------


def test_processing_is_neutral_and_never_flips_the_campaign():
    assert derive_campaign_status({"x": "success", "instagram": "processing"}).value == "published"
    assert derive_campaign_status({"instagram": "processing", "linkedin": "boom"}).value == "failed"
    assert has_publish_continuation({"instagram": "processing"})
    assert not has_publish_continuation({"instagram": "already_publishing"})


# --- PULL: processing across continuations -----------------------------------


@pytest.mark.asyncio
async def test_pull_processing_completes_after_polls_across_rescheduled_continuations():
    with Harness(PULL, server=FakeServer(processing_polls=3)) as h:
        results = await h.run_until_settled(pull_plan())
    assert results[-1] == "success"
    assert results.count("processing") >= 2  # the worker was released between checks
    assert h.store.leg["status"] == "published"
    assert h.server.calls.count(("pull", "container")) == 1  # never recreated on resume
    assert h.server.posts == 1
    meta = h.store.meta
    assert "publish_continuation" not in meta and "publish_claim" not in meta
    # The worker never slept longer than the inline slice.
    assert all(s <= vp.PROCESSING_INLINE_SLICE_SECONDS for s in h.clock.slept)


@pytest.mark.asyncio
async def test_pull_continuation_records_cadence_and_job_and_releases_the_claim():
    with Harness(PULL, server=FakeServer(processing_polls=10)) as h:
        with vp.publish_job_context("job-1"):
            result = await publish_once(h.store, pull_plan())
        assert result == "processing"
        cont = h.store.meta["publish_continuation"]
        assert cont["kind"] == "processing" and cont["step"] == "await_ready"
        assert cont["job_id"] == "job-1"
        assert cont["next_run_at"] > h.clock.now
        assert "publish_claim" not in h.store.meta
        assert h.store.leg["status"] == "pending"


@pytest.mark.asyncio
async def test_pull_processing_timeout_fails_the_leg_with_a_distinct_reason():
    with Harness(PULL, server=FakeServer(processing_forever=True)) as h:
        results = await h.run_until_settled(pull_plan())
        waited = h.clock.now
    assert results[-1] == vp.processing_timeout_message(PULL)
    assert h.store.leg["status"] == "failed"
    assert "publish_timeout" in h.store.meta
    assert "publish_continuation" not in h.store.meta
    assert h.server.posts == 0
    assert waited > 0


@pytest.mark.asyncio
async def test_retry_after_a_timeout_starts_a_fresh_wait():
    with Harness(PULL, server=FakeServer(processing_forever=True)) as h:
        await h.run_until_settled(pull_plan())
        h.server.processing_forever = False
        h.server.processing_polls = h.server.polls  # ready on the next check
        results = await h.run_until_settled(pull_plan())
    assert results[-1] == "success"
    assert "publish_timeout" not in h.store.meta


@pytest.mark.asyncio
async def test_pull_definite_processing_failure_fails_the_leg():
    with Harness(PULL, server=FakeServer(processing_fails=True)) as h:
        results = await h.run_until_settled(pull_plan())
    assert "could not process the video" in results[-1]
    assert h.store.leg["status"] == "failed"
    assert "publish_continuation" not in h.store.meta
    assert h.server.posts == 0


@pytest.mark.asyncio
async def test_unknown_outcome_on_the_final_post_stops_until_post_again_anyway():
    with Harness(PULL, server=FakeServer(processing_polls=0, post_outcome="unknown")) as h:
        first = await h.run_until_settled(pull_plan())
        assert first[-1] == "outcome_unknown"
        assert h.store.meta["publish_attempt"]["step"] == "publish"
        second = await publish_once(h.store, pull_plan())
        assert second == "outcome_unknown"
        assert h.server.posts == 1  # never re-posted silently
        # RetryPanel "Post again anyway" clears the marker, then the post runs.
        h.store.leg["meta"].pop("publish_attempt")
        third = await publish_once(h.store, pull_plan())
    assert third == "success"
    assert h.server.posts == 2


@pytest.mark.asyncio
async def test_concurrent_second_run_is_refused_with_already_publishing():
    with Harness(PULL, server=FakeServer(processing_polls=0)) as h:
        await publish_once(h.store, pull_plan()[:1])  # creates the leg
        h.store.leg["status"] = "pending"
        h.store.leg["meta"]["publish_claim"] = {"token": "other-run", "expires_at": h.clock.now + 600}
        calls_before = len(h.server.calls)
        result = await publish_once(h.store, pull_plan())
    assert result == "already_publishing"
    assert len(h.server.calls) == calls_before
    assert h.store.leg["status"] == "pending"


@pytest.mark.asyncio
async def test_threads_style_initial_delay_schedules_before_the_first_check():
    with Harness("threads", server=FakeServer(processing_polls=0)) as h:
        # The fake PULL steps registered under the threads key for this test.
        from app.db.repositories.models import PostFormat
        from app.services.publish_dispatch import STEP_REGISTRY

        # Put back afterwards: other tests publish with the real one.
        with patch.dict(STEP_REGISTRY, {("threads", PostFormat.video): STEP_REGISTRY[(PULL, PostFormat.video)]}):
            first = await publish_once(h.store, pull_plan())
            assert first == "processing"
            assert h.server.polls == 0
            assert h.store.meta["publish_continuation"]["next_run_at"] == pytest.approx(h.clock.now + 30)
            results = await h.run_until_settled(pull_plan())
    assert results[-1] == "success"


# --- PUSH: chunked upload ------------------------------------------------------


@pytest.mark.asyncio
async def test_push_crash_mid_upload_resumes_from_the_last_confirmed_chunk():
    server = FakeServer(processing_polls=0, chunk_fail_at=2)
    with Harness(PUSH, server=server, file=FakeFile(size=10), chunk_size=4) as h:
        first = await publish_once(h.store, push_plan(10))
        assert first == "failed"
        checkpoint = h.store.meta["publish_checkpoint"]
        assert checkpoint["next_index"] == 2 and checkpoint["next_offset"] == 8
        assert "publish_continuation" not in h.store.meta  # not in flight any more
        reads_before = list(h.file.reads)
        second = await h.run_until_settled(push_plan(10))
    assert second[-1] == "success"
    # Chunks 0 and 1 were not read or sent again; only chunk 2 was.
    assert h.file.reads[len(reads_before):] == [(8, 2)]
    assert b"".join(h.server.chunks[i] for i in sorted(h.server.chunks)) == h.file.data()
    assert h.server.calls.count(("push", "init")) == 1
    assert "publish_checkpoint" not in h.store.meta


@pytest.mark.asyncio
async def test_push_budget_exhaustion_continues_in_a_later_run_and_renews_the_claim():
    server = FakeServer(processing_polls=0, chunk_seconds=100)
    with Harness(PUSH, server=server, file=FakeFile(size=40), chunk_size=4) as h:
        with patch.object(vp, "UPLOAD_STEP_BUDGET_SECONDS", 250):
            results = await h.run_until_settled(push_plan(40))
    assert results[-1] == "success"
    assert results.count("processing") >= 3  # three chunks per run, ten chunks
    assert len(h.server.chunks) == 10
    assert len(h.file.reads) == 10  # every chunk read exactly once
    # A claim write (take or renew) for every chunk at least.
    assert h.store.claim_writes >= 10


@pytest.mark.asyncio
async def test_push_offset_protocol_resumes_from_the_server_offset():
    calls = []

    async def server_offset():
        calls.append(1)
        return 8

    server = FakeServer(processing_polls=0)
    with Harness(PUSH, server=server, file=FakeFile(size=10), chunk_size=4,
                 protocol=vp.ChunkProtocol.OFFSET, server_offset=server_offset) as h:
        results = await h.run_until_settled(push_plan(10))
    assert results[-1] == "success"
    assert calls and h.file.reads == [(8, 2)]
    assert list(h.server.chunks) == [2]


@pytest.mark.asyncio
async def test_push_upload_refuses_a_file_that_changed_between_runs():
    server = FakeServer(processing_polls=0, chunk_fail_at=1)
    file = FakeFile(size=10)
    with Harness(PUSH, server=server, file=file, chunk_size=4) as h:
        await publish_once(h.store, push_plan(10))
        file.etag = "etag-2"
        result = await publish_once(h.store, push_plan(10))
    assert "changed while it was being sent" in result


@pytest.mark.asyncio
async def test_push_upload_outside_a_step_context_is_a_programming_error():
    with pytest.raises(RuntimeError):
        await vp.push_upload(
            platform="x", bucket="b", path="p", total_bytes=4, chunk_size=4,
            send_chunk=AsyncMock(), read_range=AsyncMock(),
        )


def test_upload_percent():
    assert vp.upload_percent({"total_bytes": 10, "next_offset": 4}) == 40
    assert vp.upload_percent(None) is None
    assert vp.upload_percent({"total_bytes": 0, "next_offset": 0}) is None


# --- Logging and metrics --------------------------------------------------------


@pytest.mark.asyncio
async def test_each_step_logs_one_structured_line_and_a_metric_without_secrets(caplog):
    caplog.set_level(logging.INFO, logger="app.publish.steps")
    server = FakeServer(processing_polls=1, chunk_fail_at=1)
    with Harness(PUSH, server=server, file=FakeFile(size=10), chunk_size=4) as h:
        await publish_once(h.store, push_plan(10))
        await h.run_until_settled(push_plan(10))
    records = [r for r in caplog.records if r.name == "app.publish.steps"]
    assert records
    for record in records:
        payload = record.publish_step
        text = record.getMessage() + json.dumps(payload)
        assert SECRET_TOKEN not in text and UPLOAD_URL not in text
        assert "http" not in text and "signature" not in text.lower()
        assert set(payload) >= {"platform", "post_format", "step", "outcome", "duration_ms"}
    snapshot = vp.step_metrics_snapshot()
    assert snapshot[(PUSH, "video", "upload", "failed")]["count"] == 1
    assert snapshot[(PUSH, "video", "upload", "ok")]["count"] == 1
    assert snapshot[(PUSH, "video", "post", "ok")]["count"] == 1
    assert (PUSH, "video", "status", "continued") in snapshot


def test_step_kind_is_low_cardinality():
    assert vp.step_kind({"name": "li_document_post_abcdef123456", "kwargs": {}}) == "li_document_post"
    assert vp.step_kind({"name": "x", "kwargs": {"action": "publish"}}) == "publish"
    assert vp.step_kind({"name": "x", "metric_step": "upload"}) == "upload"


# --- Workers: single durable job, continuation, recovery -------------------------


@pytest.mark.asyncio
async def test_run_publish_keeps_the_job_in_progress_and_schedules_a_continuation():
    from app.workers import publish as worker

    job_id, campaign_id = uuid.uuid4(), uuid.uuid4()
    db = AsyncMock()
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=db)
    ctx.__aexit__ = AsyncMock(return_value=False)
    update_job = AsyncMock(return_value=SimpleNamespace(result=None))
    finalize = AsyncMock()
    schedule = AsyncMock()
    with (
        patch.object(worker, "get_session_context", return_value=ctx),
        patch.object(worker, "dispatch_publish", AsyncMock(return_value={"x": "success", "instagram": "processing"})),
        patch.object(worker, "update_job", update_job),
        patch.object(worker, "_reason_not_to_start", AsyncMock(return_value=None)),
        patch.object(worker, "get_campaign", AsyncMock(return_value=SimpleNamespace(id=campaign_id, scheduled_at=None))),
        patch.object(worker, "_remember_targets", AsyncMock()),
        patch.object(worker, "finalize_publish_results", finalize),
        patch("app.services.campaign_schedule.waiting_runs", AsyncMock(return_value=[])),
        patch("app.services.campaign_schedule.for_each_platform", AsyncMock(side_effect=lambda _db, _job, results, _why: results)),
        patch("app.workers.publish_continuation.schedule_publish_continuation", schedule),
    ):
        await worker.run_publish(job_id, campaign_id, [])
    finalize.assert_not_awaited()  # never failed or published early
    final = update_job.await_args_list[-1].kwargs
    assert final["status"] == "in_progress"
    assert json.loads(final["error_details"]) == {"x": "success", "instagram": "processing"}
    schedule.assert_awaited_once()


def _job(status="in_progress", details=None):
    return SimpleNamespace(status=status, error_details=json.dumps(details or {}))


def _session_ctx(db):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=db)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


@pytest.mark.asyncio
async def test_continuation_finishes_the_same_job_and_derives_the_campaign_status():
    from app.workers import publish_continuation as cont

    job_id, campaign_id = uuid.uuid4(), uuid.uuid4()
    leg = SimpleNamespace(platform="instagram", status="pending", post_format="reel", campaign_id=campaign_id,
                          meta={"publish_continuation": {"next_run_at": 0, "job_id": str(job_id)}})
    finalize = AsyncMock()
    dispatch = AsyncMock(return_value={"instagram": "success"})
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "get_job", AsyncMock(return_value=_job(details={"x": "success", "instagram": "processing"}))),
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch.object(cont, "get_campaign", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4(), status="approved"))),
        patch("app.services.publishing.dispatch_publish_for_platform", dispatch),
        patch("app.workers.publish.finalize_publish_results", finalize),
    ):
        await cont.run_publish_continuation(str(job_id), str(campaign_id))
    dispatch.assert_awaited_once()
    assert finalize.await_args.args[3] == {"x": "success", "instagram": "success"}


def _cont_leg(job_id, platform="instagram", next_run_at=0.0, post_format="reel"):
    return SimpleNamespace(
        platform=platform, status="pending", post_format=post_format, campaign_id=uuid.uuid4(),
        meta={"publish_continuation": {"next_run_at": next_run_at, "job_id": str(job_id)}},
    )


async def _continue(job, legs, dispatch_result=None, dispatch_error=None, now=1_800_000_000.0):
    from app.workers import publish_continuation as cont

    schedule, finalize, update, clear = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    dispatch = AsyncMock(return_value=dispatch_result, side_effect=dispatch_error)
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "get_job", AsyncMock(return_value=job)),
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch.object(cont, "get_campaign", AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4(), status="approved"))),
        patch.object(cont, "update_job", update),
        patch.object(cont, "set_publish_failure", AsyncMock()),
        patch.object(cont, "set_publish_meta", AsyncMock()),
        patch.object(cont, "clear_publish_meta", clear),
        patch.object(cont, "schedule_publish_continuation", schedule),
        patch.object(vp, "wall_now", lambda: now),
        patch("app.services.publishing.dispatch_publish_for_platform", dispatch),
        patch("app.workers.publish.finalize_publish_results", finalize),
        patch("app.services.campaign_schedule.is_superseded", AsyncMock(return_value=False)),
    ):
        await cont.run_publish_continuation(str(job.id), str(uuid.uuid4()))
    return SimpleNamespace(schedule=schedule, finalize=finalize, update=update, clear=clear, dispatch=dispatch)


def _job_obj(details, status="in_progress", attempt_count=0):
    return SimpleNamespace(id=uuid.uuid4(), status=status, error_details=json.dumps(details),
                           attempt_count=attempt_count, result=None, campaign_id=uuid.uuid4(),
                           created_at=utcnow())


@pytest.mark.asyncio
async def test_continuation_reschedules_while_still_processing():
    job = _job_obj({"instagram": "processing"})
    out = await _continue(job, [_cont_leg(job.id)], {"instagram": "processing"})
    out.schedule.assert_awaited_once()
    assert out.schedule.await_args.kwargs.get("delay_seconds") is None
    out.finalize.assert_not_awaited()


@pytest.mark.asyncio
async def test_continuation_keeps_a_claimed_leg_in_flight_and_retries_after_the_lease():
    from app.workers import publish_continuation as cont

    job = _job_obj({"instagram": "processing"})
    out = await _continue(job, [_cont_leg(job.id)], {"instagram": "already_publishing"})
    out.finalize.assert_not_awaited()
    assert json.loads(out.update.await_args.kwargs["error_details"]) == {"instagram": "processing"}
    assert out.schedule.await_args.kwargs["delay_seconds"] == cont.CONTINUATION_CLAIMED_RETRY_SECONDS


@pytest.mark.asyncio
async def test_continuation_does_not_dispatch_a_leg_that_is_not_due_yet():
    now = 1_800_000_000.0
    job = _job_obj({"instagram": "processing", "x": "success"})
    out = await _continue(job, [_cont_leg(job.id, next_run_at=now + 300)], {"instagram": "success"}, now=now)
    out.dispatch.assert_not_awaited()
    out.schedule.assert_awaited_once()


@pytest.mark.asyncio
async def test_continuation_picks_up_in_flight_legs_missing_from_the_results():
    job = _job_obj({})  # the first run died before it stored any results
    out = await _continue(job, [_cont_leg(job.id)], {"instagram": "success"})
    out.dispatch.assert_awaited_once()
    assert out.finalize.await_args.args[3] == {"instagram": "success"}


@pytest.mark.asyncio
async def test_continuation_ignores_legs_of_other_jobs():
    job = _job_obj({"x": "success"})
    out = await _continue(job, [_cont_leg(uuid.uuid4())], {"instagram": "success"})
    out.dispatch.assert_not_awaited()
    assert out.finalize.await_args.args[3] == {"x": "success"}


@pytest.mark.asyncio
async def test_continuation_error_reschedules_then_gives_up_and_closes_the_job():
    from app.workers import publish_continuation as cont

    job = _job_obj({"instagram": "processing"})
    out = await _continue(job, [_cont_leg(job.id)], dispatch_error=RuntimeError("boom"))
    # Epic 29 retro FN-4: the retry budget (attempt_count) is never touched.
    assert "attempt_count" not in out.update.await_args.kwargs
    assert out.schedule.await_args.kwargs["delay_seconds"] == cont.CONTINUATION_CLAIMED_RETRY_SECONDS
    out.finalize.assert_not_awaited()

    job = _job_obj({"instagram": "processing"})
    leg = _cont_leg(job.id)
    leg.meta["publish_continuation"][cont.CONTINUATION_ERRORS_FIELD] = cont.CONTINUATION_MAX_ERRORS - 1
    out = await _continue(job, [leg], dispatch_error=RuntimeError("boom"))
    assert out.finalize.await_args.args[3] == {"instagram": cont.CONTINUATION_GAVE_UP}
    out.clear.assert_awaited()
    out.schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_continuation_of_a_closed_job_clears_its_legs_and_dispatches_nothing():
    from app.workers import publish_continuation as cont

    job = _job_obj({"instagram": "processing"}, status="failed")
    out = await _continue(job, [_cont_leg(job.id)], {"instagram": "success"})
    out.dispatch.assert_not_awaited()
    # Epic 29 retro FN-1: the stranded leg is failed plainly, never left pending.
    out.clear.assert_awaited_once()
    assert out.finalize.await_args.args[3] == {"instagram": cont.CONTINUATION_STRANDED}


@pytest.mark.asyncio
async def test_retry_worker_holds_the_same_job_while_the_leg_is_processing():
    from app.workers import publish_retry as retry

    hold, finalize = AsyncMock(), AsyncMock()
    with (
        patch.object(retry, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(retry, "update_job", AsyncMock()),
        patch.object(retry, "get_job", AsyncMock(return_value=_job_obj({"x": "success", "instagram": "boom"}))),
        patch.object(retry, "dispatch_publish_for_platform", AsyncMock(return_value={"instagram": "processing"})),
        patch.object(retry, "hold_publish_for_continuation", hold),
        patch.object(retry, "finalize_publish_results", finalize),
        patch.object(retry, "get_campaign", AsyncMock(return_value=None)),
    ):
        await retry.run_publish_retry(uuid.uuid4(), uuid.uuid4(), "instagram")
    finalize.assert_not_awaited()
    assert hold.await_args.args[3] == {"x": "success", "instagram": "processing"}


@pytest.mark.asyncio
async def test_hold_survives_a_scheduler_failure_and_leaves_recovery_to_the_sweep():
    from app.workers import publish as worker

    with (
        patch.object(worker, "update_job", AsyncMock()),
        patch("app.workers.publish_continuation.schedule_publish_continuation",
              AsyncMock(side_effect=RuntimeError("scheduler down"))),
    ):
        await worker.hold_publish_for_continuation(AsyncMock(), uuid.uuid4(), uuid.uuid4(), {"x": "processing"})


def test_recovery_job_is_registered_every_two_minutes():
    import importlib.util
    import sys
    from pathlib import Path

    import apscheduler.schedulers.asyncio as asyncio_mod

    # conftest stubs app.scheduler.scheduler; load the real file under another name.
    path = Path(__file__).resolve().parents[2] / "app" / "scheduler" / "scheduler.py"
    spec = importlib.util.spec_from_file_location("_real_scheduler_29_3", path)
    module = importlib.util.module_from_spec(spec)
    fake = MagicMock()
    jobstores_mod = sys.modules["apscheduler.jobstores.sqlalchemy"]
    with patch.object(jobstores_mod, "SQLAlchemyJobStore", MagicMock(), create=True), patch.object(
        asyncio_mod, "AsyncIOScheduler", MagicMock(return_value=fake)
    ):
        spec.loader.exec_module(module)
    calls = {c.kwargs.get("id"): c for c in fake.add_job.call_args_list}
    call = calls["publish_continuation_recovery"]
    assert call.args[0] is module.recover_publish_continuations
    assert call.kwargs["trigger"] == "interval" and call.kwargs["minutes"] == 2


@pytest.mark.asyncio
async def test_engine_meta_sql_binds_the_key_and_the_sweep_filters_pending_overdue_legs():
    from sqlalchemy.dialects import postgresql

    from app.db.repositories import campaign_posts as repo

    captured = []

    async def fake_exec(_session, stmt):
        captured.append(stmt)
        return MagicMock(rowcount=1)

    with patch.object(repo, "_execute_and_commit", fake_exec):
        await repo.set_publish_meta(MagicMock(), campaign_id=uuid.uuid4(), platform="x",
                                    post_format="video", key="publish_continuation", value={"a": 1})
        await repo.clear_publish_meta(MagicMock(), campaign_id=uuid.uuid4(), platform="x",
                                      post_format="video", keys=("publish_checkpoint", "publish_timeout"))
    set_compiled = captured[0].compile(dialect=postgresql.dialect())
    assert "jsonb_set" in str(set_compiled) and "string_to_array" in str(set_compiled)
    assert "publish_continuation" not in str(set_compiled)  # bound, never interpolated
    assert set_compiled.params["meta_key"] == "publish_continuation"
    clear_params = captured[1].compile(dialect=postgresql.dialect()).params
    assert {v for v in clear_params.values() if isinstance(v, str)} >= {"publish_checkpoint", "publish_timeout"}
    with pytest.raises(ValueError):
        await repo.set_publish_meta(MagicMock(), campaign_id=uuid.uuid4(), platform="x",
                                    post_format="video", key="publish_claim", value={})

    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    await repo.list_legs_with_continuation(session, overdue_before=123.0, limit=7)
    compiled = session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "publish_continuation" in sql and "ORDER BY" in sql and "LIMIT" in sql
    assert "campaign_posts.status" in sql
    assert compiled.params["overdue_before"] == 123.0


@pytest.mark.asyncio
async def test_plan_rejects_a_non_idempotent_wait_or_upload():
    from app.services import publishing

    plan = [{"name": "s", "kwargs": {}, "non_idempotent": True, "processing_wait": True}]
    with pytest.raises(ValueError):
        await publishing.run_resumable_publish(
            AsyncMock(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="x",
            post_format="video", content={}, step_calls=plan,
        )


@pytest.mark.asyncio
async def test_recovery_sweep_runs_an_overdue_continuation_after_a_restart():
    """A worker died mid-wait (continuation recorded, scheduler job gone): the sweep reschedules it."""
    from app.workers import publish_continuation as cont

    with Harness(PULL, server=FakeServer(processing_polls=100)) as h:
        with vp.publish_job_context("job-9"):
            result = await publish_once(h.store, pull_plan())
        assert result == "processing"
        overdue = h.store.meta["publish_continuation"]["next_run_at"] + vp.CONTINUATION_RECOVERY_GRACE_SECONDS + 1
    leg = SimpleNamespace(campaign_id=h.store.campaign_id, platform=PULL, post_format="video",
                          status="pending", meta=h.store.meta)
    orphan = SimpleNamespace(campaign_id=uuid.uuid4(), platform="x", post_format="video", status="pending",
                             meta={"publish_continuation": {"next_run_at": 0, "job_id": None}})
    scheduler = MagicMock()
    scheduler.get_job.return_value = None
    clear = AsyncMock()
    listing = AsyncMock(return_value=[leg, orphan])
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "list_legs_with_continuation", listing),
        patch.object(cont, "clear_publish_meta", clear),
        patch.object(vp, "wall_now", lambda: overdue),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        count = await cont.recover_publish_continuations()
    assert count == 1
    assert listing.await_args.kwargs["overdue_before"] == overdue - vp.CONTINUATION_RECOVERY_GRACE_SECONDS
    kwargs = scheduler.add_job.call_args.kwargs
    assert kwargs["id"] == "publish_continue_job-9"
    assert kwargs["args"] == ["job-9", str(h.store.campaign_id)]
    # The orphan (no job id) is cleared, so the UI stops reporting it in flight.
    assert clear.await_args.kwargs["platform"] == "x"

    # A live scheduler job, or a continuation running here, means nothing is lost.
    for live, running in ((object(), set()), (None, {"job-9"})):
        scheduler = MagicMock()
        scheduler.get_job.return_value = live
        with (
            patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
            patch.object(cont, "list_legs_with_continuation", AsyncMock(return_value=[leg])),
            patch.object(cont, "_RUNNING", running),
            patch.object(vp, "wall_now", lambda: overdue),
            patch("app.scheduler.scheduler.scheduler", scheduler),
        ):
            assert await cont.recover_publish_continuations() == 0
        scheduler.add_job.assert_not_called()


@pytest.mark.asyncio
async def test_crash_mid_slice_leaves_a_watchdog_that_the_next_run_resumes():
    """The process dies during the inline poll: the watchdog continuation survives."""

    class Crash(BaseException):
        pass

    with Harness(PULL, server=FakeServer(processing_polls=1)) as h:
        from app.db.repositories.models import PostFormat
        from app.services.publish_dispatch import STEP_REGISTRY

        real_step = STEP_REGISTRY[(PULL, PostFormat.video)]
        crashed = []

        async def dying_step(**kwargs):
            if kwargs.get("action") == "status" and not crashed:
                crashed.append(1)
                raise Crash()
            return await real_step(**kwargs)

        STEP_REGISTRY[(PULL, PostFormat.video)] = dying_step
        with pytest.raises(Crash):
            await publish_once(h.store, pull_plan())
        cont = h.store.meta["publish_continuation"]
        assert cont["kind"] == "processing" and cont["polls"] == 0
        # The real crash would not release the claim; let the lease expire.
        h.store.leg["meta"]["publish_claim"] = {"token": "dead", "expires_at": h.clock.now + 100}
        refused = await publish_once(h.store, pull_plan())
        assert refused == "already_publishing"
        h.clock.advance(101)
        results = await h.run_until_settled(pull_plan())
    assert results[-1] == "success"
    assert h.server.calls.count(("pull", "container")) == 1


@pytest.mark.asyncio
async def test_schedule_publish_continuation_uses_the_earliest_leg_time():
    from app.workers import publish_continuation as cont

    now = 1_800_000_000.0
    legs = [
        SimpleNamespace(meta={"publish_continuation": {"next_run_at": now + 90}}),
        SimpleNamespace(meta={"publish_continuation": {"next_run_at": now + 30}}),
        SimpleNamespace(meta={}),
    ]
    scheduler = MagicMock()
    with (
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch.object(vp, "wall_now", lambda: now),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        run_at = await cont.schedule_publish_continuation(AsyncMock(), "job-1", "camp-1")
    assert run_at == now + 30
    kwargs = scheduler.add_job.call_args.kwargs
    assert kwargs["id"] == "publish_continue_job-1" and kwargs["replace_existing"] is True
    assert kwargs["args"] == ["job-1", "camp-1"]


# --- Status payload ---------------------------------------------------------------


def _row(status, meta=None, platform="instagram", post_format="reel"):
    return SimpleNamespace(status=status, meta=meta or {}, platform=platform, post_format=post_format)


def test_publish_activity_phases():
    uploading = vp.publish_activity(_row("pending", {
        "publish_continuation": {"kind": "uploading", "next_run_at": 1_800_000_000},
        "publish_checkpoint": {"total_bytes": 100, "next_offset": 25},
    }))
    assert uploading["phase"] == "uploading" and uploading["percent"] == 25 and uploading["in_flight"]
    processing = vp.publish_activity(_row("pending", {
        "publish_continuation": {"kind": "processing", "next_run_at": 1_800_000_000},
    }))
    assert processing["phase"] == "processing" and processing["next_check_at"].endswith("Z")
    timed_out = vp.publish_activity(_row("failed", {
        "publish_timeout": {"step": "s"}, "publish_failure": {"reason": "Took too long."},
    }))
    assert timed_out == {"phase": "timed_out", "in_flight": False, "percent": None,
                         "reason": "Took too long.", "next_check_at": None}
    assert vp.publish_activity(_row("failed", {"publish_failure": {"reason": "No."}}))["phase"] == "failed"
    from datetime import datetime, timedelta, timezone

    fresh = _row("published")
    fresh.published_at = datetime.now(timezone.utc).replace(tzinfo=None)
    assert vp.publish_activity(fresh)["phase"] == "published"
    old = _row("published")
    old.published_at = datetime.now(timezone.utc) - timedelta(days=3)
    assert vp.publish_activity(old) is None
    stale = vp.publish_activity(_row("pending", {"publish_continuation": {"kind": "processing", "next_run_at": 1}}))
    assert stale["phase"] == "processing" and stale["in_flight"] is False and stale["next_check_at"] is None
    # Image formats with no durable state report nothing.
    assert vp.publish_activity(_row("published", platform="x", post_format="feed")) is None
    assert vp.publish_activity(_row("failed", {"publish_failure": {"reason": "x"}}, "x", "poll")) is None
    assert vp.publish_activity(_row("pending", {}, "x", "poll")) is None
    assert vp.publish_activity(None) is None


def test_post_format_state_carries_publish_activity():
    from app.routers.campaigns import build_post_format_state
    from app.db.repositories.models import PostFormat

    row = SimpleNamespace(
        post_format="story", status="pending", content=None, media_refs=[], platform="instagram",
        meta={"publish_continuation": {"kind": "processing", "next_run_at": 1_800_000_000},
              "publish_claim": {"token": SECRET_TOKEN}},
    )
    state = build_post_format_state("instagram", [PostFormat.feed, PostFormat.story], row, include_validation=False)
    assert state.publish_activity is not None and state.publish_activity.phase == "processing"
    assert SECRET_TOKEN not in state.model_dump_json()
