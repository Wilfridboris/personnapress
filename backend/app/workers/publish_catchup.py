"""Scheduled catch-up worker for missed / orphaned publish jobs.

Causes for silent missed posts that are addressed here:
  1. Deploy wipes the APScheduler job store (alembic drops apscheduler_jobs).
  2. Misfire beyond grace_time (server down > 1 h).
  3. The process stops as a trigger fires, which has then left the job store.

This worker runs every 5 minutes (and once at startup) and re-dispatches every
run of an ``approved`` campaign whose time has passed but whose APScheduler
job is gone. A Campaign can have several (Story 36-6a): each goes out once, one
after the other. Only ``approved`` campaigns are swept: a Campaign edited after
approval is back in Needs review and its schedule is held (Story 34-24).
Scheduled articles have their own sweep (``publish_articles``).

It can be cut off anywhere (Story 36-4). A run waits until it starts, so the
ones it did not get to are due again after the start. The job row, which
``run_publish`` locks and marks as started, is what keeps a post from going out
twice.

A run that is more than ``STILL_SENT`` late is not sent any more, whatever
kept it: it ends like one in which every post failed, with the reason at each
post and its Retry. The other runs of its Campaign go out as planned. Scheduled
articles have no such limit.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import sentry_sdk
from sqlalchemy import select

from app.db.connection import async_session_factory
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.jobs import get_due_runs, get_job, read_scheduled_platforms
from app.db.repositories.models import CampaignStatus, Job, utcnow
from app.services import campaign_schedule
from app.services.campaign_review import CATCHUP_MARGIN_SECONDS
from app.services.campaign_schedule import STILL_SENT
from app.services.publish_results import TOO_LATE
from app.services.publishing import resolve_publish_targets, results_without_connection
from app.workers.running_publishes import stopping, tracked

logger = logging.getLogger(__name__)

#: How many runs one sweep sends.
BATCH_LIMIT = 20

#: A trigger that fires within this time is on its way.
_SOON = timedelta(seconds=60)

#: The first sweep of a process has no margin: no trigger can be on its way for what the stopped one refused.
_margin = timedelta(0)


@dataclass(frozen=True)
class _Due:
    job_id: UUID
    platforms: list[str]
    late: timedelta


def _due_at(campaign, job) -> datetime | None:
    return job.scheduled_at or campaign.scheduled_at


def _fires_soon(trigger) -> bool:
    """A live trigger sends the run itself. One for a much later time is left from a move that was not saved,
    and would send it that late."""
    at = getattr(trigger, "next_run_time", None)
    if trigger is None or not isinstance(at, datetime):
        return trigger is not None
    return at <= datetime.now(at.tzinfo) + _SOON


async def _due_now(job_id: UUID, campaign_id: UUID, cutoff: datetime) -> _Due | None:
    """What to send for this run, or None. Read right before it is sent: the posts
    before it can take minutes, and somebody may have moved, cancelled or edited it meanwhile."""
    # Lazy import to avoid a circular dependency (scheduler -> worker -> scheduler).
    from app.scheduler.scheduler import scheduler

    async with async_session_factory() as db:
        campaign = await get_campaign(db, campaign_id)
        if campaign is None or campaign.status != CampaignStatus.approved.value:
            return None
        job = await get_job(db, job_id)
        if job is None or job.status != "scheduled":
            return None  # it started, or was cancelled
        due_at = _due_at(campaign, job)
        if due_at is None or due_at > cutoff:
            return None
        if _fires_soon(scheduler.get_job(str(job.id))):
            logger.debug("catchup: job=%s still has a live APScheduler job, skipping", job_id)
            return None
        return _Due(job.id, read_scheduled_platforms(job) or [], utcnow() - due_at)


async def _give_up(campaign_id: UUID, due: _Due) -> bool:
    """End a run that is too late, like a publish in which every post failed. False when it was moved, cancelled
    or edited meanwhile (both rows are read again under their locks, the Campaign first, as everywhere), or
    while another publish of the Campaign is open: the next sweep ends it then."""
    async with async_session_factory() as db:
        campaign = await campaign_schedule.lock_campaign(db, campaign_id)
        job = (
            await db.execute(select(Job).where(Job.id == due.job_id, Job.status == "scheduled").with_for_update())
        ).scalar_one_or_none()
        if campaign is None or job is None or campaign.status != CampaignStatus.approved.value:
            return False
        due_at = _due_at(campaign, job)
        if due_at is None or due_at >= utcnow() - STILL_SENT:
            return False
        if await campaign_schedule.open_publish(db, campaign_id) is not None:
            return False
        targets = await resolve_publish_targets(db, campaign, due.platforms)
        results = {
            **dict.fromkeys(targets, TOO_LATE), **await results_without_connection(db, campaign, due.platforms),
        } or {"general": TOO_LATE}
        results = await campaign_schedule.for_each_platform(db, job.id, results, TOO_LATE)
        closed = await campaign_schedule.close_run(db, job.id, campaign_id, results)
        await db.commit()
        if closed.blog_follows:  # an earlier run worked, and its Blog was held back
            await campaign_schedule.write_blog(db, campaign_id, due.job_id, closed.with_blog)
    logger.warning("catchup: job=%s campaign=%s is too late, not sent", due.job_id, campaign_id)
    return True


@tracked
async def scheduled_publish_catchup() -> None:
    """Find and recover orphaned scheduled publishes.

    Never raises: all failures of a run are caught and logged so the
    APScheduler job store never marks the interval job as failed.
    """
    global _margin
    from app.workers.publish import PublishOutcome, run_publish

    cutoff = utcnow() - _margin
    recovered: list[str] = []
    too_late: list[str] = []
    seen: set[UUID] = set()
    tried = 0
    # Until enough were tried or none is left: those that cannot start are passed over, so they block nobody.
    while tried < BATCH_LIMIT and not stopping():
        try:
            async with async_session_factory() as db:
                page = await get_due_runs(db, cutoff, BATCH_LIMIT, seen)
        except Exception as exc:
            logger.error("catchup: could not read the due runs: %s", exc, exc_info=True)
            sentry_sdk.capture_message(f"catchup: could not read the due runs: {exc}", level="error")
            break
        _margin = timedelta(seconds=CATCHUP_MARGIN_SECONDS)
        page = [(job_id, campaign_id) for job_id, campaign_id in page if job_id not in seen]
        if not page:
            break
        for job_id, campaign_id in page:
            if tried >= BATCH_LIMIT or stopping():
                break  # the others keep their time: the next sweep, or the one after the start, sends them
            seen.add(job_id)
            try:
                due = await _due_now(job_id, campaign_id, cutoff)
                if due is None:
                    continue
                if due.late > STILL_SENT:
                    if await _give_up(campaign_id, due):
                        too_late.append(str(campaign_id))
                    continue
                outcome = await run_publish(due.job_id, campaign_id, due.platforms)
                if outcome in (PublishOutcome.sent, PublishOutcome.failed):
                    tried += 1
                if outcome == PublishOutcome.sent:
                    recovered.append(f"campaign={campaign_id} late={due.late.total_seconds():.0f}s")
            except Exception as exc:
                msg = f"catchup: dispatch failed for campaign={campaign_id}: {exc}"
                logger.error(msg, exc_info=True)
                sentry_sdk.capture_message(msg, level="error")

    if too_late:
        summary = f"catchup: {len(too_late)} post(s) more than 24 hours late were not sent: {'; '.join(too_late)}"
        logger.warning(summary)
        sentry_sdk.capture_message(summary, level="warning")
    if recovered:
        summary = f"catchup: recovered {len(recovered)} post(s): {'; '.join(recovered)}"
        logger.warning(summary)
        sentry_sdk.capture_message(summary, level="warning")
