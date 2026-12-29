"""Publish the articles whose scheduled time has come (Story 36-1a).

``articles.scheduled_at`` is the only place an article's time is kept, and
this sweep, every minute and once at startup, the only thing that acts on it.
There are no per-article triggers to lose, so an article that came due while
the server was down goes out at the first sweep.

Each article is published in its own transaction, with its Campaign and its
row locked. A row that something else holds is left for the next sweep, so two
sweeps never publish the same article and a sweep never waits. An article that
fails is tried again after 2, 4, 8 minutes and so on, at most an hour apart.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Collection, Optional

import sentry_sdk
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import async_session_factory
from app.db.repositories.articles import (
    clear_article_schedule,
    is_published,
    set_article_schedule,
    set_article_status,
)
from app.db.repositories.models import (
    Article,
    ArticleOrigin,
    ArticleStatus,
    Campaign,
    CampaignStatus,
    UnscheduledReason,
    utcnow,
)
from app.scheduler.job_ids import HEADLESS_JOB_PREFIX
from app.services.articles import copy_campaign_text, has_content, settle_campaign_after_blog
from app.services.campaign_schedule import open_publish, set_next_time
from app.workers.running_publishes import stopping, tracked

logger = logging.getLogger(__name__)

BATCH_LIMIT = 200
MAX_RETRY_MINUTES = 60

#: Articles that failed: how often in a row, and when to try again. In memory: a restart tries them all at once.
_failed: dict[uuid.UUID, tuple[int, datetime]] = {}


def due_articles_statement(now, skip: Collection[uuid.UUID] = ()):
    """Due articles with their Campaign, the longest waiting first, without those in ``skip``.

    One whose Campaign was edited after approval is held: it keeps its time,
    and is due again once the Campaign is approved. It is left out here so that
    held articles never fill the batch. An article that lost its Campaign lost
    its time with it (``unlink_articles``): a time it has now was set by hand.
    """
    return (
        select(Article.id, Article.campaign_id)
        .outerjoin(Campaign, Campaign.id == Article.campaign_id)
        .where(
            Article.scheduled_at.is_not(None),
            Article.scheduled_at <= now,
            or_(
                Article.campaign_id.is_(None),
                Campaign.status != CampaignStatus.pending_approval.value,
            ),
            Article.id.not_in(skip),
        )
        .order_by(Article.scheduled_at.asc(), Article.id.asc())
        .limit(BATCH_LIMIT)
    )


async def _locked(db: AsyncSession, model, row_id: uuid.UUID):
    result = await db.execute(
        select(model).where(model.id == row_id).with_for_update(key_share=True, skip_locked=True)
    )
    return result.scalar_one_or_none()


async def _publish_if_due(db: AsyncSession, article_id: uuid.UUID, campaign_id: Optional[uuid.UUID]) -> bool:
    """Publish one article, or take its time away when it can no longer go out. True when published."""
    campaign = None
    if campaign_id is not None:
        campaign = await _locked(db, Campaign, campaign_id)
        if campaign is None or campaign.status == CampaignStatus.pending_approval.value:
            return False
    article = await _locked(db, Article, article_id)
    if article is None or article.scheduled_at is None or article.scheduled_at > utcnow():
        return False

    if is_published(article):
        # Only by a direct change in the database: every route clears the time.
        await clear_article_schedule(db, article, None)
        await db.commit()
        return False
    reason = None
    if campaign is not None and campaign.status == CampaignStatus.rejected.value:
        reason = UnscheduledReason.campaign_rejected
    elif campaign is not None and not await copy_campaign_text(db, article, campaign):
        reason = UnscheduledReason.blog_removed
    elif not has_content(article.html):
        reason = UnscheduledReason.empty
    if reason is not None:
        await clear_article_schedule(db, article, reason)
        await db.commit()
        logger.warning("publish_due_articles: article=%s schedule dropped, reason=%s", article_id, reason.value)
        return False

    await set_article_status(db, article, ArticleStatus.published, on_schedule=True)
    if campaign is not None:
        await settle_campaign_after_blog(db, campaign)
    await db.commit()
    logger.info("publish_due_articles: article=%s published campaign=%s", article_id, campaign_id)
    return True


@tracked
async def publish_due_articles() -> int:
    """Publish every due article. Returns how many went out. Never raises.

    Cut off anywhere it loses nothing: an article loses its time in the same
    transaction that publishes it.
    """
    published = 0
    now = utcnow()
    resting = [article_id for article_id, (_, retry_at) in _failed.items() if retry_at > now]
    try:
        async with async_session_factory() as db:
            due = (await db.execute(due_articles_statement(now, resting))).all()
    except Exception as exc:
        logger.error("publish_due_articles: could not read the due articles", exc_info=True)
        sentry_sdk.capture_message(f"publish_due_articles: could not read the due articles: {exc}", level="error")
        return published
    for article_id, campaign_id in due:
        if stopping():
            break  # the others keep their time and go out after the start
        try:
            async with async_session_factory() as db:
                published += await _publish_if_due(db, article_id, campaign_id)
            _failed.pop(article_id, None)
        except Exception as exc:
            times = _failed.get(article_id, (0, now))[0] + 1
            _failed[article_id] = (times, now + timedelta(minutes=min(2 ** min(times, 10), MAX_RETRY_MINUTES)))
            logger.error("publish_due_articles: article=%s failed", article_id, exc_info=True)
            sentry_sdk.capture_message(f"publish_due_articles: article={article_id} failed: {exc}", level="error")
    return published


# ---------------------------------------------------------------------------
# What the release before Story 36-1a wrote while the migration was running
# ---------------------------------------------------------------------------


async def take_over_old_schedule(
    db: AsyncSession, campaign_id: uuid.UUID, fires_at: Optional[datetime], *, fired: bool = False
) -> None:
    """Move a Blog schedule of the old release to its article, and leave the Campaign with its social time only.

    ``fires_at`` is the trigger's own time. Which time counts is decided as in
    the migration's ``backfill``: the Campaign's, or the trigger's when the
    social posts are going out or went out. Commits.

    ``fired``: the trigger has just fired, so nobody cancelled it (that removed
    the trigger) and the Blog's time has come, also when the Campaign has none. A
    later time of the Campaign wins: its posts were moved after the trigger was
    made, and the Blog with them, so it is never early. In review the Campaign's
    time counts if it has one, because approving decides then; a rejected one
    gets no time, as always.
    """
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id).with_for_update(key_share=True))
    ).scalar_one_or_none()
    if campaign is None:
        return
    running = await open_publish(db, campaign_id) is not None
    cancelled = campaign.scheduled_at is None and not running and campaign.status in (
        CampaignStatus.approved.value, CampaignStatus.pending_approval.value,
    )
    if fired and campaign.status != CampaignStatus.pending_approval.value:
        at = max(fires_at, campaign.scheduled_at or fires_at)
    elif cancelled and not fired:
        at = None
    elif running:
        at = fires_at or campaign.scheduled_at
    else:
        at = campaign.scheduled_at or fires_at
    article = (
        await db.execute(select(Article).where(Article.campaign_id == campaign_id).with_for_update(key_share=True))
    ).scalars().first()
    if (
        article is not None
        and at is not None
        and article.status == ArticleStatus.hidden
        and campaign.status != CampaignStatus.rejected.value
    ):
        await set_article_schedule(db, article, at)
        logger.info("take_over_old_schedule: article=%s waits until %s", article.id, at)
    await set_next_time(db, campaign)
    await db.commit()


async def take_over_from_old_release(scheduler) -> None:
    """Once at startup: bring what the old release wrote between the migration and the restart up to date.

    ``deploy.sh`` migrates while the old code still runs. In that time it may
    have scheduled a Blog with a trigger of its own, published an article
    without ``first_published_at``, or stored an API article, which then has
    the column's default origin. Doing it again changes nothing. Never raises.
    """
    try:
        async with async_session_factory() as db:
            await db.execute(
                update(Article)
                .where(Article.campaign_id.is_(None), Article.origin == ArticleOrigin.campaign.value)
                .values(origin=ArticleOrigin.api.value)
            )
            await db.execute(
                update(Article)
                .where(Article.status == ArticleStatus.published, Article.first_published_at.is_(None))
                .values(first_published_at=Article.published_at)
            )
            await db.commit()
        triggers = [job for job in scheduler.get_jobs() if job.id.startswith(HEADLESS_JOB_PREFIX)]
    except Exception as exc:
        logger.error("take_over_from_old_release failed", exc_info=True)
        sentry_sdk.capture_message(f"take_over_from_old_release failed: {exc}", level="error")
        return
    for trigger in triggers:
        try:
            fires_at = trigger.next_run_time
            async with async_session_factory() as db:
                await take_over_old_schedule(
                    db,
                    uuid.UUID(trigger.id.removeprefix(HEADLESS_JOB_PREFIX)),
                    fires_at.astimezone(timezone.utc).replace(tzinfo=None) if fires_at else None,
                )
            scheduler.remove_job(trigger.id)
        except Exception as exc:
            logger.error("take_over_from_old_release: trigger=%s failed", trigger.id, exc_info=True)
            sentry_sdk.capture_message(f"take_over_from_old_release: trigger={trigger.id} failed: {exc}", level="error")
