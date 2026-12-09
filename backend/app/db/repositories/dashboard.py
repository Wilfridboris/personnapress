"""Read-only queries behind GET /clients/{client_id}/dashboard."""
import logging
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.jobs import read_scheduled_platforms
from app.db.repositories.models import (
    Article,
    ArticleStatus,
    Campaign,
    CampaignPost,
    CampaignPostStatus,
    CampaignStatus,
    Job,
)

_logger = logging.getLogger(__name__)

# Each Dashboard section shows at most this many rows.
DASHBOARD_SECTION_LIMIT = 5

# A generation job in these states means the Campaign is still being written.
WRITING_JOB_STATUSES = ("pending", "in_progress")

# Scheduled Campaigns in these states will not go out.
NOT_GOING_OUT_STATUSES = (
    CampaignStatus.published.value,
    CampaignStatus.failed.value,
    CampaignStatus.rejected.value,
)


def _latest_generation_status():
    """Correlated subquery: the status of the Campaign's newest generation job."""
    return (
        select(Job.status)
        .where(Job.campaign_id == Campaign.id, Job.job_type == "generation")
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
        .correlate(Campaign)
        .scalar_subquery()
    )


def needs_review_filter(client_id: uuid.UUID):
    """Pending approval and not being written (same rule as the Writing status)."""
    latest = _latest_generation_status()
    return and_(
        Campaign.client_id == client_id,
        Campaign.status == CampaignStatus.pending_approval.value,
        or_(latest.is_(None), latest.not_in(WRITING_JOB_STATUSES)),
    )


def needs_review_count_statement(client_id: uuid.UUID):
    return select(func.count()).select_from(Campaign).where(needs_review_filter(client_id))


def needs_review_statement(client_id: uuid.UUID):
    return (
        select(Campaign)
        .where(needs_review_filter(client_id))
        .order_by(Campaign.created_at.desc(), Campaign.id.desc())
        .limit(DASHBOARD_SECTION_LIMIT)
    )


def going_out_next_statement(client_id: uuid.UUID, now: datetime):
    """Campaigns scheduled after ``now`` (naive UTC), soonest first."""
    return (
        select(Campaign)
        .where(
            Campaign.client_id == client_id,
            Campaign.scheduled_at.is_not(None),
            Campaign.scheduled_at > now,
            Campaign.status.not_in(NOT_GOING_OUT_STATUSES),
        )
        .order_by(Campaign.scheduled_at.asc(), Campaign.id.asc())
        .limit(DASHBOARD_SECTION_LIMIT)
    )


def recent_results_statement(client_id: uuid.UUID):
    """Published posts with their Campaign, newest first (no date last)."""
    return (
        select(CampaignPost, Campaign)
        .join(Campaign, Campaign.id == CampaignPost.campaign_id)
        .where(
            CampaignPost.client_id == client_id,
            Campaign.client_id == client_id,
            CampaignPost.status == CampaignPostStatus.published.value,
        )
        .order_by(
            CampaignPost.published_at.desc().nulls_last(),
            CampaignPost.updated_at.desc(),
            CampaignPost.id.desc(),
        )
        .limit(DASHBOARD_SECTION_LIMIT)
    )


async def count_needs_review(db: AsyncSession, client_id: uuid.UUID) -> int:
    result = await db.execute(needs_review_count_statement(client_id))
    return int(result.scalar_one() or 0)


async def list_needs_review(db: AsyncSession, client_id: uuid.UUID) -> list[Campaign]:
    result = await db.execute(needs_review_statement(client_id))
    return list(result.scalars().all())


async def list_going_out_next(db: AsyncSession, client_id: uuid.UUID, now: datetime) -> list[Campaign]:
    result = await db.execute(going_out_next_statement(client_id, now))
    return list(result.scalars().all())


async def list_recent_results(db: AsyncSession, client_id: uuid.UUID) -> list[tuple[CampaignPost, Campaign]]:
    result = await db.execute(recent_results_statement(client_id))
    return [(row[0], row[1]) for row in result.all()]


# Scheduled platforms, read in bulk for the Going out next rows.

def scheduled_jobs_statement(campaign_ids: list[uuid.UUID]):
    """The pending scheduled publish jobs of these Campaigns.

    Same filters as ``jobs.get_scheduled_job``, for many Campaigns at once.
    Oldest first, so the newest job wins when a Campaign has more than one.
    """
    return (
        select(Job)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type == "scheduled_publish",
            Job.status == "scheduled",
        )
        .order_by(Job.created_at.asc(), Job.id.asc())
    )


def hidden_article_campaigns_statement(campaign_ids: list[uuid.UUID]):
    """The Campaigns among these with a hidden Article (a scheduled Blog post)."""
    return select(Article.campaign_id).where(
        Article.campaign_id.in_(campaign_ids),
        Article.status == ArticleStatus.hidden,
    )


async def scheduled_jobs_by_campaign(
    db: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Job]:
    if not campaign_ids:
        return {}
    result = await db.execute(scheduled_jobs_statement(campaign_ids))
    return {job.campaign_id: job for job in result.scalars().all()}


async def campaign_ids_with_hidden_article(
    db: AsyncSession, campaign_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    if not campaign_ids:
        return set()
    result = await db.execute(hidden_article_campaigns_statement(campaign_ids))
    return set(result.scalars().all())


def stored_job_platforms(job: Job) -> Optional[list[str]]:
    """The platform list of one scheduled publish job ([] means all connected).

    Read from the job's ``result``; a job scheduled before the list was stored
    falls back to the APScheduler args, as ``_scheduled_platforms`` does. Any
    failure reads as None.
    """
    stored = read_scheduled_platforms(job)
    if stored is not None:
        return stored
    try:
        from app.scheduler.scheduler import scheduler

        aps_job = scheduler.get_job(str(job.id))
        if aps_job is not None and len(aps_job.args) > 2:
            args_platforms = aps_job.args[2]
            if args_platforms is None:
                return []
            if isinstance(args_platforms, list):
                return [str(p) for p in args_platforms]
    except Exception:
        _logger.warning("could not read the APScheduler job args job=%s", job.id, exc_info=True)
    return None
