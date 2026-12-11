"""Publish jobs cut off by an API restart or crash are closed without ever inviting a duplicate post."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories import jobs as jobs_repo
from app.services import video_publish as vp
from app.workers import publish_continuation as cont

NOW = 2_000_000_000.0
STARTED = datetime(2026, 12, 1, 10, 0, 0)
STEP = {"publish_progress": [{"step": "x_thread_0", "ref": "1", "posted": True}]}


def leg(platform="x", status="pending", meta=None, published_at=None):
    return SimpleNamespace(platform=platform, status=status, meta=meta or {}, published_at=published_at, post_format="thread")


def claim(expires_at):
    return {"publish_claim": {"token": "t", "expires_at": expires_at}}


def results(job_results, legs, targets=("x",), never_started=False):
    return cont.interrupted_results(
        job_results, legs, list(targets), job_started_at=STARTED, never_started=never_started, now_epoch=NOW
    )


# ── Which result each platform gets ──────────────────────────────────────────


def test_recorded_steps_without_an_open_attempt_resume():
    assert results({}, [leg(meta=STEP)]) == {"x": "interrupted"}


def test_an_open_attempt_may_be_live():
    assert results({}, [leg(meta={**STEP, "publish_attempt": {"step": "x_thread_1"}})]) == {"x": "outcome_unknown"}


def test_no_step_record_is_never_offered_a_plain_retry():
    # A publisher that keeps no step record (WordPress, an X text post): it may have posted.
    assert results({}, [], targets=("wordpress", "x")) == {"wordpress": "outcome_unknown", "x": "outcome_unknown"}
    assert results({"linkedin": "retrying"}, [], targets=()) == {"linkedin": "outcome_unknown"}


def test_a_run_that_never_started_sent_nothing():
    assert results({}, [], targets=("x", "linkedin"), never_started=True) == {"x": "interrupted", "linkedin": "interrupted"}
    assert results({}, [], targets=(), never_started=True) == {"general": cont._NOTHING_SENT}


def test_published_posts_count_including_ones_from_before_the_job():
    legs = [
        leg("x", meta=STEP),
        leg("instagram", "published", published_at=STARTED + timedelta(minutes=1)),
        leg("threads", "published", published_at=STARTED - timedelta(days=1)),
    ]
    assert results({}, legs, targets=("x", "instagram", "threads")) == {
        "x": "interrupted", "instagram": "success", "threads": "already_published",
    }


def test_final_results_the_job_holds_are_kept():
    held = {"linkedin": "LinkedIn returned 500", "x": "success_text_only"}
    assert results(held, [leg(meta=STEP)], targets=("x", "linkedin")) == held


def test_with_nothing_known_the_general_message_does_not_claim_nothing_was_posted():
    out = results({}, [], targets=())
    assert out == {"general": cont._UNKNOWN_GENERAL} and "nothing was posted" not in out["general"]


@pytest.mark.parametrize("legs, job_results", [
    ([leg(meta={**STEP, **claim(NOW + 60)})], {}),  # a run may still hold it
    ([leg(meta={"publish_continuation": {"job_id": "j"}})], {}),
])
def test_a_leg_still_owned_by_someone_is_left_alone(legs, job_results):
    assert results(job_results, legs) is None


def test_a_checkpoint_without_a_continuation_resumes():
    # A crash between clearing the continuation and recording the step.
    assert results({}, [leg(meta={**STEP, "publish_checkpoint": {"offset": 1}})]) == {"x": "interrupted"}


def test_processing_is_judged_by_the_post_once_its_continuation_is_gone():
    reel = leg("instagram", meta={"publish_progress": [{"step": "ig_reel_container"}], "publish_attempt": {"step": "ig_reel_publish"}})
    assert results({"instagram": "processing"}, [reel], targets=("instagram",)) == {"instagram": "outcome_unknown"}
    waiting = leg("instagram", meta={"publish_continuation": {"job_id": "j"}})
    assert results({"instagram": "processing"}, [waiting], targets=("instagram",)) is None


def test_a_failed_legs_kept_checkpoint_does_not_hold_the_job_open():
    legs = [leg("x", "failed", meta={"publish_checkpoint": {"offset": 1}}), leg("linkedin", meta=STEP)]
    assert results({"x": "X upload failed"}, legs, targets=("x", "linkedin")) == {
        "x": "X upload failed", "linkedin": "interrupted",
    }


def test_an_expired_or_unreadable_claim_does_not_protect_the_job():
    assert results({}, [leg(meta={**STEP, **claim(NOW - 1)})]) == {"x": "interrupted"}
    assert results({}, [leg(meta={**STEP, **claim("soon")})]) == {"x": "interrupted"}


# ── The sweep ────────────────────────────────────────────────────────────────


def job(**kw):
    defaults = dict(
        id=uuid.uuid4(), campaign_id=uuid.uuid4(), status="in_progress", started_at=STARTED,
        created_at=STARTED, error_details=None, result={"targets": ["x"]}, completed_at=None,
    )
    return SimpleNamespace(**{**defaults, **kw})


class Session:
    """Returns the candidate ids first, then each job under its lock."""

    def __init__(self, jobs, relocked=None):
        self.jobs = jobs
        self.relocked = relocked or {}
        self.calls = 0
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.add = MagicMock()

    async def execute(self, _stmt):
        self.calls += 1
        result = MagicMock()
        if self.calls == 1:
            result.scalars.return_value.all.return_value = [j.id for j in self.jobs]
        else:
            current = self.jobs[self.calls - 2] if self.calls - 2 < len(self.jobs) else None
            result.scalar_one_or_none.return_value = self.relocked.get(current.id, current) if current else None
        return result


async def sweep(jobs, legs, latest="self", scheduled=False, relocked=None):
    db = Session(jobs, relocked)
    scheduler = MagicMock()
    scheduler.get_job.return_value = object() if scheduled else None
    status, scheduled_at = AsyncMock(), AsyncMock()
    with (
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch.object(cont, "get_campaign", AsyncMock(return_value=SimpleNamespace(client_id=uuid.uuid4()))),
        patch.object(cont, "get_publish_job_for_campaign", AsyncMock(return_value=jobs[0] if latest == "self" else latest)),
        patch.object(cont, "update_campaign_status", status),
        patch("app.db.repositories.campaigns.update_campaign_scheduled_at", scheduled_at),
    ):
        closed = await cont._close_interrupted_jobs(db, NOW, scheduler)
    return closed, status, scheduled_at, db


async def test_a_cut_off_job_is_closed_and_the_campaign_offers_each_platform():
    j = job(result={"targets": ["x", "instagram"]})
    closed, status, scheduled_at, db = await sweep([j], [leg(meta=STEP), leg("instagram", "published", published_at=STARTED)])
    assert closed == 1 and j.status == "failed" and j.completed_at is not None
    assert json.loads(j.error_details) == {"x": "interrupted", "instagram": "success"}
    assert status.await_args.args[2] == "partially_published"
    scheduled_at.assert_awaited()
    db.commit.assert_awaited()


async def test_a_fully_published_cut_off_job_reads_complete():
    j = job()
    closed, status, *_ = await sweep([j], [leg(status="published", published_at=STARTED)])
    assert closed == 1 and j.status == "complete" and status.await_args.args[2] == "published"


async def test_a_job_with_a_run_here_or_a_scheduled_continuation_is_left_alone():
    j = job()
    with vp.publish_job_context(j.id):
        closed, *_ = await sweep([j], [leg(meta=STEP)])
    assert closed == 0 and j.status == "in_progress"
    j2 = job()
    closed, *_ = await sweep([j2], [leg(meta=STEP)], scheduled=True)
    assert closed == 0 and j2.status == "in_progress"


async def test_a_job_that_changed_under_the_lock_is_left_alone():
    j = job()
    finished = job(id=j.id, status="complete")
    restarted = job(id=j.id, started_at=datetime.fromtimestamp(NOW, tz=timezone.utc).replace(tzinfo=None))
    for relocked in (finished, restarted):
        closed, status, _, db = await sweep([j], [leg(meta=STEP)], relocked={j.id: relocked})
        assert closed == 0 and not status.await_count
        db.rollback.assert_awaited()


async def test_an_older_job_never_rewrites_the_status_a_newer_run_set():
    j = job()
    closed, status, *_ = await sweep([j], [leg(meta=STEP)], latest=job(status="complete"))
    assert closed == 1 and j.status == "failed" and not status.await_count


async def test_a_run_that_never_started_leaves_the_campaign_as_it_was():
    j = job(status="pending", started_at=None, result={})
    closed, status, *_ = await sweep([j], [])
    assert closed == 1 and json.loads(j.error_details) == {"general": cont._NOTHING_SENT}
    assert not status.await_count
    j2 = job(status="pending", started_at=None, result={"targets": ["x", "linkedin"]})
    closed, status, *_ = await sweep([j2], [])
    assert closed == 1 and json.loads(j2.error_details) == {"x": "interrupted", "linkedin": "interrupted"}
    assert not status.await_count  # a published campaign stays published: nothing ran


async def test_targets_are_never_guessed_from_the_connections():
    j = job(result={})  # a job from before targets were recorded
    closed, status, *_ = await sweep([j], [])
    assert closed == 1 and json.loads(j.error_details) == {"general": cont._UNKNOWN_GENERAL}


async def test_a_failure_on_one_job_never_stops_the_sweep():
    jobs = [job(), job()]
    db = Session(jobs)
    scheduler = MagicMock()
    scheduler.get_job.return_value = None
    with (
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(side_effect=[RuntimeError("db"), [leg(meta=STEP)]])),
        patch.object(cont, "get_campaign", AsyncMock(return_value=None)),
        patch.object(cont, "get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch.object(cont, "update_campaign_status", AsyncMock()),
        patch("app.db.repositories.campaigns.update_campaign_scheduled_at", AsyncMock()),
    ):
        assert await cont._close_interrupted_jobs(db, NOW, scheduler) == 1
    db.rollback.assert_awaited()


def test_the_registry_counts_nested_runs():
    key = uuid.uuid4()
    with vp.publish_job_context(key):
        with vp.publish_job_context(key):
            assert vp.publish_job_running_here(key)
        assert vp.publish_job_running_here(key)
    assert not vp.publish_job_running_here(key)


# ── The newest job ───────────────────────────────────────────────────────────


def stored(status, details):
    return SimpleNamespace(status=status, error_details=json.dumps(details) if details is not None else None)


@pytest.mark.parametrize("job_rows, expected", [
    ([stored("failed", {"x": "already_publishing"}), stored("in_progress", None)], 1),
    ([stored("failed", {"x": "already_publishing", "li": "boom"}), stored("complete", {})], 0),
    ([stored("failed", {"x": "already_publishing"})], 0),
    ([stored("complete", {"x": "success"}), stored("failed", {"x": "boom"})], 0),
])
async def test_a_publish_that_only_met_another_run_is_passed_over(job_rows, expected):
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = job_rows
    db.execute = AsyncMock(return_value=result)
    assert await jobs_repo.get_publish_job_for_campaign(db, uuid.uuid4()) is job_rows[expected]


# ── The targets a publish records ────────────────────────────────────────────


def conn(platform):
    return SimpleNamespace(platform=platform)


@pytest.mark.parametrize("status, requested, reached, expected", [
    ("approved", [], set(), ["linkedin", "wordpress", "x"]),
    ("approved", ["x"], set(), ["x"]),
    ("published", [], {"x"}, ["linkedin", "wordpress"]),
])
async def test_targets_follow_the_publishers_rules(status, requested, reached, expected):
    from app.services import publishing

    connections = [conn("x"), conn("linkedin"), conn("wordpress"), conn("wordpress-com"), conn("github_pages")]
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status=status)
    with (
        patch.object(publishing, "get_connections_for_client", AsyncMock(return_value=connections)),
        patch.object(publishing, "get_published_platforms_for_campaign", AsyncMock(return_value=reached)),
    ):
        assert await publishing.resolve_publish_targets(AsyncMock(), campaign, requested) == expected


# ── A run only starts when nothing else of the campaign is publishing ───────


def _db_returning(job_row, others):
    from app.db.repositories.models import Job

    db = AsyncMock()
    first, second = MagicMock(), MagicMock()
    first.scalar_one_or_none.return_value = job_row
    second.scalars.return_value.all.return_value = others
    db.execute = AsyncMock(side_effect=[first, second])
    db.add = MagicMock()
    return db


def _job_row(status):
    from app.db.repositories.models import Job

    row = Job(job_type="publish", status=status, campaign_id=uuid.uuid4())
    row.id = uuid.uuid4()
    return row


@pytest.mark.parametrize("status, others, allowed", [
    ("pending", [], True),
    ("scheduled", [], True),
    ("pending", [uuid.uuid4()], False),
    ("complete", [], False),
    ("failed", [], False),
])
async def test_a_run_starts_only_when_its_job_waits_and_nothing_else_publishes(status, others, allowed):
    from app.workers import publish as worker

    row = _job_row(status)
    db = _db_returning(row, others)
    # A scheduled run reads its Campaign first (Story 34-24 hold); this one is approved.
    approved = SimpleNamespace(id=row.campaign_id, status="approved", scheduled_at=None)
    with patch.object(worker, "get_campaign", AsyncMock(return_value=approved)):
        assert await worker._start_allowed(db, row.id, row.campaign_id) is allowed
    if others and status == "pending":
        assert row.status == "failed" and "not sent" in json.loads(row.error_details)["general"]
        db.commit.assert_awaited()


async def test_a_run_whose_job_is_gone_never_starts():
    from app.workers import publish as worker

    db = AsyncMock()
    gone = MagicMock()
    gone.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=gone)
    assert await worker._start_allowed(db, uuid.uuid4(), uuid.uuid4()) is False
