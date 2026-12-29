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

# Scheduled Campaigns in these states will not go out. One in review still can, once it is approved.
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
    """The runs of social posts scheduled after ``now`` (naive UTC), soonest first (Story 36-6a).

    Each as its Campaign, its job and its time. A Campaign with several times
    has a row for each. The job is None for a time that has none (an old row).
    One that waits for review is held, so it is not listed.
    """
    at = func.coalesce(Job.scheduled_at, Campaign.scheduled_at)
    return (
        select(Campaign, Job, at)
        .outerjoin(
            Job,
            and_(Job.campaign_id == Campaign.id, Job.job_type == "scheduled_publish", Job.status == "scheduled"),
        )
        .where(
            Campaign.client_id == client_id,
            Campaign.scheduled_at.is_not(None),
            at > now,
            Campaign.status == CampaignStatus.approved.value,
        )
        .order_by(at.asc(), Campaign.id.asc(), Job.id.asc())
        .limit(DASHBOARD_SECTION_LIMIT)
    )


def articles_going_out_next_statement(client_id: uuid.UUID, now: datetime):
    """Articles scheduled after ``now`` with their Campaign (None for one written in Blog), soonest first.

    An article still goes out after the social posts of its Campaign did or
    failed; only a rejected Campaign stops it, and one in review holds it.
    """
    return (
        select(Article, Campaign)
        .outerjoin(Campaign, Campaign.id == Article.campaign_id)
        .where(
            Article.client_id == client_id,
            Article.status == ArticleStatus.hidden,
            Article.scheduled_at > now,
            or_(
                Campaign.id.is_(None),
                Campaign.status.not_in((CampaignStatus.rejected.value, CampaignStatus.pending_approval.value)),
            ),
        )
        .order_by(Article.scheduled_at.asc(), Article.id.asc())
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


async def list_going_out_next(
    db: AsyncSession, client_id: uuid.UUID, now: datetime
) -> list[tuple[Campaign, Optional[Job], datetime]]:
    result = await db.execute(going_out_next_statement(client_id, now))
    return [(row[0], row[1], row[2]) for row in result.all()]


async def list_articles_going_out_next(
    db: AsyncSession, client_id: uuid.UUID, now: datetime
) -> list[tuple[Article, Optional[Campaign]]]:
    result = await db.execute(articles_going_out_next_statement(client_id, now))
    return [(row[0], row[1]) for row in result.all()]


async def list_recent_results(db: AsyncSession, client_id: uuid.UUID) -> list[tuple[CampaignPost, Campaign]]:
    result = await db.execute(recent_results_statement(client_id))
    return [(row[0], row[1]) for row in result.all()]


def stored_job_platforms(job: Job) -> Optional[list[str]]:
    """The platform list of one scheduled publish job ([] means all connected).

    Read from the job's ``result``; a job scheduled before the list was stored
    falls back to the APScheduler args. Any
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
