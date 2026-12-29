"""Tests for the scheduled-publish catch-up worker (spec: fix-scheduled-publish-catchup-reconciler).

Covers every row in the I/O & Edge-Case Matrix:
  1. Social orphaned       -> run_publish called, which clears scheduled_at when it ends
  2. Social within grace   -> no dispatch, scheduled_at unchanged
  3. In-flight social      -> no dispatch, left untouched
  4. Dispatch throws       -> other campaigns still dispatched
  5. No due campaigns      -> no-op
  6. Query guard           -> get_due_runs only reads waiting jobs of approved Campaigns

What a restart does to it is in tests/db/test_safe_restarts.py.
Scheduled articles have their own sweep: tests/db/test_article_schedule_postgres.py.
"""

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch, call

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _campaign(campaign_id=None, scheduled_at_offset_seconds=-7200):
    """Build a minimal MagicMock Campaign that's 2 hours overdue by default."""
    c = MagicMock()
    c.id = campaign_id or uuid.uuid4()
    c.status = "approved"
    # scheduled_at is naive UTC, 2 h in the past
    c.scheduled_at = _utcnow_naive() + timedelta(seconds=scheduled_at_offset_seconds)
    c.updated_at = _utcnow_naive()
    return c


def _job(job_id=None, campaign_id=None):
    j = MagicMock()
    j.id = job_id or uuid.uuid4()
    j.campaign_id = campaign_id or uuid.uuid4()
    j.job_type = "scheduled_publish"
    j.status = "scheduled"
    j.scheduled_at = None
    j.result = None  # an older job: no stored platform list, so all connected
    return j


def _make_session(campaigns):
    """Build an async-context-manager mock whose session returns *campaigns* from get_due."""
    session = AsyncMock()
    session.commit = AsyncMock()

    @asynccontextmanager
    async def _factory():
        yield session

    return _factory, session


def _reader(campaigns):
    """``get_campaign``: the sweep reads each Campaign again right before it is sent."""
    async def _get(_db, campaign_id):
        return next((c for c in campaigns if c.id == campaign_id), None)

    return _get


# ── Helper to run catchup with all collaborators mocked ─────────────────────

async def _catchup(
    campaigns,
    scheduled_job=None,
    scheduler_get_job_return=None,
    run_publish=None,
):
    """Run scheduled_publish_catchup with mocked collaborators.

    scheduler_get_job_return can be:
      - None (default) -> APScheduler job is gone
      - a MagicMock    -> APScheduler job exists (within grace)
      - a callable(job_id_str) -> used as side_effect
    """
    from app.workers.publish_catchup import scheduled_publish_catchup

    run_publish = run_publish or AsyncMock()

    mock_scheduler = MagicMock()
    if callable(scheduler_get_job_return) and not isinstance(scheduler_get_job_return, MagicMock):
        mock_scheduler.get_job.side_effect = scheduler_get_job_return
    else:
        mock_scheduler.get_job.return_value = scheduler_get_job_return

    factory, session = _make_session(campaigns)
    due = [(scheduled_job.id if scheduled_job else uuid.uuid4(), campaign.id) for campaign in campaigns]

    with (
        patch("app.workers.publish_catchup.async_session_factory", factory),
        patch("app.workers.publish_catchup.get_due_runs", AsyncMock(return_value=due)),
        patch("app.workers.publish_catchup.get_campaign", AsyncMock(side_effect=_reader(campaigns))),
        patch("app.workers.publish_catchup.get_job", AsyncMock(return_value=scheduled_job)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
        patch("app.workers.publish.run_publish", run_publish),
    ):
        await scheduled_publish_catchup()

    return run_publish, mock_scheduler, session


# ── 1. Social orphaned ────────────────────────────────────────────────────────

async def test_social_orphaned_v2():
    """Social: job row present, APScheduler job gone -> run_publish dispatched.

    The sweep leaves the time alone: a restart in between must not lose the post.
    """
    campaign = _campaign()
    original_scheduled_at = campaign.scheduled_at
    job = _job(campaign_id=campaign.id)

    run_publish, sched, session = await _catchup(
        campaigns=[campaign],
        scheduled_job=job,
        scheduler_get_job_return=None,  # APScheduler job gone
    )

    run_publish.assert_awaited_once_with(job.id, campaign.id, [])
    assert campaign.scheduled_at == original_scheduled_at
    session.commit.assert_not_awaited()


async def test_social_orphaned_runs_with_the_stored_platform_list():
    """A job that stored its platform list is dispatched with that list, not all connected."""
    campaign = _campaign()
    job = _job(campaign_id=campaign.id)
    job.result = {"scheduled_platforms": ["instagram", "linkedin"]}

    run_publish, _sched, _session = await _catchup(
        campaigns=[campaign],
        scheduled_job=job,
        scheduler_get_job_return=None,
    )

    run_publish.assert_awaited_once_with(job.id, campaign.id, ["instagram", "linkedin"])


# ── 2. Social within grace ────────────────────────────────────────────────────

async def test_social_within_grace():
    """Social: job row present, APScheduler job still alive -> skip, scheduled_at unchanged."""
    campaign = _campaign()
    original_scheduled_at = campaign.scheduled_at
    job = _job(campaign_id=campaign.id)
    live_job = MagicMock()  # APScheduler job present

    run_publish, sched, session = await _catchup(
        campaigns=[campaign],
        scheduled_job=job,
        scheduler_get_job_return=live_job,
    )

    run_publish.assert_not_awaited()
    # scheduled_at should be unchanged (still the original value)
    assert campaign.scheduled_at == original_scheduled_at


# ── 3. In-flight social ───────────────────────────────────────────────────────

async def test_in_flight_social_left_untouched():
    """In-flight: no job row (moved to in_progress) -> leave untouched."""
    campaign = _campaign()
    original_scheduled_at = campaign.scheduled_at

    run_publish, sched, session = await _catchup(
        campaigns=[campaign],
        scheduled_job=None,    # job_type changed away from scheduled / in_progress
        scheduler_get_job_return=None,
    )

    run_publish.assert_not_awaited()
    # scheduled_at should remain unchanged (campaign left alone)
    assert campaign.scheduled_at == original_scheduled_at


# ── 4. Dispatch throws — fault isolation ─────────────────────────────────────

async def test_dispatch_throws_others_still_dispatched():
    """If one dispatch raises, remaining campaigns are still dispatched."""
    from app.workers.publish_catchup import scheduled_publish_catchup

    campaign1 = _campaign()
    campaign2 = _campaign()
    job1 = _job(campaign_id=campaign1.id)
    job2 = _job(campaign_id=campaign2.id)

    call_count = 0

    async def flaky_run_publish(job_id, campaign_id, platforms):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("simulated publish error")

    mock_scheduler = MagicMock()
    mock_scheduler.get_job.return_value = None

    factory, session = _make_session([campaign1, campaign2])

    async def _get_job(_db, job_id):
        return job1 if job_id == job1.id else job2

    with (
        patch("app.workers.publish_catchup.async_session_factory", factory),
        patch("app.workers.publish_catchup.get_due_runs",
              AsyncMock(return_value=[(job1.id, campaign1.id), (job2.id, campaign2.id)])),
        patch("app.workers.publish_catchup.get_campaign", AsyncMock(side_effect=_reader([campaign1, campaign2]))),
        patch("app.workers.publish_catchup.get_job", AsyncMock(side_effect=_get_job)),
        patch("app.scheduler.scheduler.scheduler", mock_scheduler),
        patch("app.workers.publish.run_publish", flaky_run_publish),
    ):
        await scheduled_publish_catchup()

    # Second campaign was still dispatched despite first raising
    assert call_count == 2


# ── 5. No due campaigns — no-op ──────────────────────────────────────────────

async def test_no_due_campaigns_noop():
    """No campaigns returned -> worker does nothing."""
    run_publish, sched, session = await _catchup(
        campaigns=[],
        scheduled_job=None,
    )

    run_publish.assert_not_awaited()
    session.commit.assert_not_awaited()


# ── 6. Query guard for get_due_runs ──────────────────────────────────────────

async def test_get_due_runs_sql_restrictions():
    """The statement the function really sends."""
    from sqlalchemy.dialects import postgresql

    from app.db.repositories.jobs import get_due_runs

    result = MagicMock()
    result.all.return_value = []
    session = AsyncMock()
    session.execute.return_value = result
    await get_due_runs(session, datetime(2026, 9, 22, 10, 0, 0), 20)

    sql = " ".join(str(session.execute.await_args.args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )).split())
    assert "campaigns.status = 'approved'" in sql
    assert "coalesce(jobs.scheduled_at, campaigns.scheduled_at) <= '2026-09-22 10:00:00'" in sql
    assert "jobs.job_type = 'scheduled_publish' AND jobs.status = 'scheduled'" in sql
    assert "ORDER BY coalesce(jobs.scheduled_at, campaigns.scheduled_at), jobs.created_at, jobs.id" in sql
    assert sql.endswith("LIMIT 20")
