"""Re-review after approval and the schedule it keeps (Story 34-24, Decision D5).

Any content edit to an Approved Campaign sends it back to Needs review
(``pending_approval``) in the same transaction as the edit. Its scheduled time
and scheduled job stay: the scheduled run checks the status when it fires and
holds (publishes nothing) until the Campaign is approved again.

Approve after the time has passed and Reject both drop the held schedule
(social or headless Blog), so the catch-up sweep can never publish late.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.jobs import get_publish_job_for_campaign, get_scheduled_job
from app.db.repositories.models import CampaignStatus, Job, utcnow
from app.scheduler.job_ids import headless_job_id

logger = logging.getLogger(__name__)

# The catch-up sweep leaves a schedule alone for this long after its time, so
# an on-time APScheduler fire is never raced (``publish_catchup``).
CATCHUP_MARGIN_SECONDS = 60


# Campaign statuses in which its media and its posts' selections may change.
# failed and partially_published stay editable so unpublished posts can be
# fixed and retried.
EDITABLE_STATUSES = frozenset({"pending_approval", "approved", "failed", "partially_published"})


def _status_value(status) -> str:
    return status.value if hasattr(status, "value") else str(status)


def is_editable(campaign) -> bool:
    return _status_value(campaign.status) in EDITABLE_STATUSES


async def lock_status(db: AsyncSession, campaign) -> None:
    """Re-read the Campaign's status under its row lock, kept until the caller commits.

    The Campaign may have been approved, published or rejected since the
    caller loaded it (a video check takes a while, for example), so check the
    status again after this. Every writer that may call ``return_to_review``
    takes its locks in one order: the media lock (when it needs it), the
    Campaign, then the Campaign's posts.

    404 ``CAMPAIGN_NOT_FOUND`` when the Campaign was deleted meanwhile. The
    lock is ``FOR NO KEY UPDATE``: it stops every other writer of the row, but
    not an insert that only refers to the Campaign (a rendered PDF's row).
    """
    try:
        await db.refresh(campaign, attribute_names=["status"], with_for_update={"key_share": True})
    except InvalidRequestError as exc:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "CAMPAIGN_NOT_FOUND", "message": "Campaign not found.", "detail": {}}},
        ) from exc


def return_to_review(db: Optional[AsyncSession], campaign) -> bool:
    """Send an Approved Campaign back to Needs review after a content edit.

    Call it only when the edit actually changed something. Keeps
    ``scheduled_at`` and the scheduled job. Does not commit: the caller's edit
    and this status change commit together. Returns True when the status
    changed, False for any other status (nothing to do).
    """
    if campaign is None or _status_value(campaign.status) != CampaignStatus.approved.value:
        return False
    campaign.status = CampaignStatus.pending_approval.value
    campaign.updated_at = utcnow()
    if db is not None:
        db.add(campaign)
    logger.info("campaign=%s edited after approval, back to needs review", getattr(campaign, "id", None))
    return True


def schedule_time_passed(campaign, *, margin_seconds: int = 0) -> bool:
    """True when the Campaign's scheduled time is more than ``margin_seconds`` ago.

    Late Approve uses no margin: at the time the trigger has fired and held,
    so any time at or before now is past.
    """
    scheduled_at = getattr(campaign, "scheduled_at", None)
    if not isinstance(scheduled_at, datetime):
        return False
    if scheduled_at.tzinfo is not None:
        scheduled_at = scheduled_at.astimezone(timezone.utc).replace(tzinfo=None)
    return scheduled_at <= utcnow() - timedelta(seconds=margin_seconds)


async def drop_schedule(db: AsyncSession, campaign) -> Optional[str]:
    """Cancel the Campaign's waiting schedule; returns the APScheduler trigger id to remove.

    A social schedule (a ``scheduled_publish`` job row) is re-read under a row
    lock and deleted, unless it has already started publishing (None is
    returned and nothing changes). A lock that cannot be taken raises: the
    schedule is never deleted on a guess.

    A Campaign with a time but no waiting job row is a headless Blog schedule
    (its trigger is ``headless_{id}``), unless a publish of the Campaign is
    running, which is left alone.

    Clears ``scheduled_at``. Does not commit; after the caller commits it calls
    ``unregister_scheduled_job`` with the returned id, so a failed commit never
    leaves a row without its trigger.
    """
    job = await get_scheduled_job(db, campaign.id)
    if job is not None:
        if isinstance(job, Job):
            locked = (
                await db.execute(
                    select(Job).where(Job.id == job.id).with_for_update().execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if not isinstance(locked, Job):
                # The row is gone (cancelled or fired meanwhile): nothing to drop.
                return None
            job = locked
        if getattr(job, "status", "scheduled") != "scheduled":
            return None
        trigger_id = str(job.id)
        await db.delete(job)
    else:
        if getattr(campaign, "scheduled_at", None) is None:
            return None
        running = await get_publish_job_for_campaign(db, campaign.id)
        if getattr(running, "status", None) in ("pending", "in_progress"):
            return None
        trigger_id = headless_job_id(campaign.id)
    campaign.scheduled_at = None
    campaign.updated_at = utcnow()
    db.add(campaign)
    return trigger_id


def unregister_scheduled_job(trigger_id) -> None:
    """Remove a dropped schedule's APScheduler trigger (best effort, never raises)."""
    if trigger_id is None:
        return
    from apscheduler.jobstores.base import JobLookupError

    from app.scheduler.scheduler import scheduler

    try:
        scheduler.remove_job(str(trigger_id))
    except JobLookupError:
        pass
    except Exception:
        logger.warning("could not remove the scheduler trigger %s", trigger_id, exc_info=True)
