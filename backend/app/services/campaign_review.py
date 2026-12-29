"""Re-review after approval and the schedule it keeps (Story 34-24, Decision D5).

Any content edit to an Approved Campaign sends it back to Needs review
(``pending_approval``) in the same transaction as the edit. Its scheduled time
and scheduled jobs stay: a scheduled run checks the status when it fires and
holds (publishes nothing) until the Campaign is approved again.

Approve drops the runs whose time has passed meanwhile and keeps the others
(``resume_schedule``); Reject drops them all. So nothing is ever published
late. The Blog has a time of its own, on its article (Story 36-1a):
``settle_blog_on_approve`` and ``drop_blog_schedule`` do the same for it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.articles import clear_article_schedule, lock_hidden_article, lock_waiting_article
from app.db.repositories.jobs import get_published_platforms_for_campaign, waiting_runs
from app.db.repositories.models import CampaignStatus, UnscheduledReason, utcnow
from app.services.campaign_schedule import (
    Closed,
    cancel_runs,
    close_unsent,
    open_publish,
    platforms_of,
    schedule_key,
    set_next_time,
    settle_without_runs,
    something_is_out,
    unsettled_schedule,
)
from app.services.post_formats import excluded_platforms
from app.services.publish_results import PASSED_IN_REVIEW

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
    """Re-read the Campaign's status and its social time under its row lock, kept until the caller commits.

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
        await db.refresh(campaign, attribute_names=["status", "scheduled_at"], with_for_update={"key_share": True})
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


async def drop_schedule(db: AsyncSession, campaign) -> list[str]:
    """Cancel the social posts' waiting runs.

    The caller holds the Campaign's lock (``lock_status``), so none of them can
    start meanwhile; one that has started is left alone. Without any run left
    the Campaign has no time any more, also when it had one but no job (a
    release before Story 36-1a left such a time).

    Does not commit; after the caller commits it calls ``unregister`` with the
    returned trigger ids, so a failed commit never leaves a row without its trigger.
    """
    runs = await waiting_runs(db, campaign.id)
    if runs:
        return await cancel_runs(db, campaign, runs)
    await set_next_time(db, campaign)
    return []


@dataclass(frozen=True)
class Resumed:
    """What approving did to a Campaign's schedule. After the commit: ``unregister``, then ``write_blog``."""

    trigger_ids: list[str]
    #: The platforms of the runs that were dropped, whose posts were not sent.
    dropped_platforms: list[str]
    closed: Closed


async def resume_schedule(db: AsyncSession, campaign) -> Resumed:
    """Approving a Campaign: the runs that still have their time ahead stay, those whose time has passed are dropped.

    The posts of a dropped run count as failed and can be retried (``PASSED_IN_REVIEW``), or the Campaign
    would read as published without them. Only when nothing is out and nothing waits does the run simply
    go: then all of it can be scheduled again. A run that is late only because another publish of the
    Campaign is open is kept: it goes out after that one. When none waits any more, the Campaign's status
    says what its schedule came to. The caller set the Campaign to Approved under its lock, and commits.
    """
    now = utcnow()
    open_job = await open_publish(db, campaign.id)
    began = (open_job.started_at or open_job.created_at) if open_job is not None else None
    runs = await waiting_runs(db, campaign.id)
    passed = [
        job for job in runs
        if (at := job.scheduled_at or campaign.scheduled_at) is not None and at <= now and not (began and began <= at)
    ]
    key = schedule_key(runs[0]) if runs else await unsettled_schedule(db, campaign.id)
    unsent = [(job, await _platforms_to_send(db, campaign, job)) for job in passed]
    dropped = sorted({name for _, names in unsent for name in names})
    trigger_ids = []
    if passed and (len(passed) < len(runs) or open_job is not None or await something_is_out(db, campaign, key)):
        trigger_ids = await close_unsent(
            db, campaign, [(job, names) for job, names in unsent if names], PASSED_IN_REVIEW)
        passed = [job for job, names in unsent if not names]
    trigger_ids += await cancel_runs(db, campaign, passed)
    article = await lock_hidden_article(db, campaign.id)
    has_own_time = article is not None and article.scheduled_at is not None
    if article is not None:
        await settle_blog_on_approve(db, article, campaign)
    closed = await settle_without_runs(db, campaign, key)
    if has_own_time:  # it goes live at that time, or stays hidden when the time has passed
        closed = replace(closed, blog_follows=False)
    return Resumed(trigger_ids, dropped, closed)


async def _platforms_to_send(db: AsyncSession, campaign, run) -> list[str]:
    """The platforms this run would still have posted to."""
    from app.services.publishing import resolve_publish_targets

    names = platforms_of(run)
    if not names:  # every connected one, or nobody knows
        return await resolve_publish_targets(db, campaign, None)
    out = await get_published_platforms_for_campaign(db, campaign.id)
    return sorted(set(names) - out - set(excluded_platforms(campaign)))


async def settle_blog_on_approve(db: AsyncSession, article, campaign) -> None:
    """What approving does to the Campaign's hidden Blog, which the caller has locked. Does not commit.

    It takes the approved text (``copy_campaign_text``), scheduled or not: Blog shows what was approved,
    and that is what goes live. A time that has passed is cleared, and so is one ahead when the Campaign
    has no blog any more.
    """
    from app.services.articles import copy_campaign_text

    has_blog = await copy_campaign_text(db, article, campaign)
    if article.scheduled_at is None:
        return
    if article.scheduled_at <= utcnow():
        await clear_article_schedule(db, article, UnscheduledReason.time_passed)
    elif not has_blog:
        await clear_article_schedule(db, article, UnscheduledReason.blog_removed)


async def drop_blog_schedule(db: AsyncSession, campaign_id, reason: Optional[UnscheduledReason]) -> bool:
    """Take the time of the Campaign's scheduled Blog away. False when it has none. Does not commit."""
    article = await lock_waiting_article(db, campaign_id)
    if article is None:
        return False
    await clear_article_schedule(db, article, reason)
    return True
