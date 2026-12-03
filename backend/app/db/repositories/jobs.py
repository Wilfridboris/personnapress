import json
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.models import Job, utcnow

# A format_generation job (drafting plus, for a LinkedIn Document, a render
# bounded at DOCUMENT_RENDER_TIMEOUT_SECONDS) finishes in a few minutes; one
# still in flight after this window is dead.
FORMAT_JOB_STALE_AFTER = timedelta(minutes=15)


async def create_job(
    session: AsyncSession,
    job_type: str,
    status: str,
    campaign_id: Optional[uuid.UUID] = None,
    client_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
) -> Job:
    job = Job(
        job_type=job_type,
        status=status,
        campaign_id=campaign_id,
        client_id=client_id,
        user_id=user_id,
    )
    session.add(job)
    await session.flush()
    await session.refresh(job)
    return job


async def get_job(session: AsyncSession, job_id: uuid.UUID) -> Optional[Job]:
    result = await session.execute(select(Job).where(Job.id == job_id))
    return result.scalar_one_or_none()


async def update_job_status(
    session: AsyncSession,
    job_id: uuid.UUID,
    status: str,
    started_at: Optional[datetime] = None,
    completed_at: Optional[datetime] = None,
    error_details: Optional[str] = None,
) -> Optional[Job]:
    job = await get_job(session, job_id)
    if not job:
        return None
    job.status = status
    if started_at is not None:
        job.started_at = started_at
    if completed_at is not None:
        job.completed_at = completed_at
    if error_details is not None:
        job.error_details = error_details
    await session.flush()
    await session.refresh(job)
    return job


_MUTABLE_JOB_FIELDS = frozenset(
    {"status", "started_at", "completed_at", "error_details", "attempt_count", "scheduled_at"}
)


async def update_job(
    session: AsyncSession,
    job_id: uuid.UUID,
    **kwargs,
) -> Optional[Job]:
    """Generic job updater — accepts mutable Job fields as keyword args."""
    job = await get_job(session, job_id)
    if not job:
        return None
    for key, value in kwargs.items():
        if key not in _MUTABLE_JOB_FIELDS:
            raise ValueError(f"update_job: field '{key}' is not mutable")
        setattr(job, key, value)
    await session.flush()
    await session.refresh(job)
    return job


SCHEDULED_PLATFORMS_KEY = "scheduled_platforms"


def set_scheduled_platforms(job: Job, platforms: Optional[list[str]]) -> None:
    """Keep the platform list of a scheduled publish on its job (``[]`` means all connected).

    The page reads it back without asking APScheduler. A new dict is assigned so
    the JSONB change is tracked; any other key already in ``result`` is kept.
    """
    existing = job.result if isinstance(getattr(job, "result", None), dict) else {}
    job.result = {**existing, SCHEDULED_PLATFORMS_KEY: list(platforms or [])}


def read_scheduled_platforms(job: Optional[Job]) -> Optional[list[str]]:
    """The platform list stored on a scheduled publish job, or None for an older job."""
    result = getattr(job, "result", None) if job is not None else None
    if not isinstance(result, dict):
        return None
    stored = result.get(SCHEDULED_PLATFORMS_KEY)
    if not isinstance(stored, list):
        return None
    return [str(p) for p in stored]


async def get_scheduled_job(session: AsyncSession, campaign_id: uuid.UUID) -> Optional[Job]:
    result = await session.execute(
        select(Job).where(
            Job.campaign_id == campaign_id,
            Job.job_type == "scheduled_publish",
            Job.status == "scheduled",
        )
    )
    return result.scalar_one_or_none()


# A publish job in these states has not finished (or not started) yet.
LIVE_PUBLISH_JOB_STATUSES = ("pending", "scheduled", "in_progress")


async def get_campaign_ids_with_live_publish_job(
    session: AsyncSession, campaign_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """The campaigns among ``campaign_ids`` with a publish or scheduled publish still to run."""
    if not campaign_ids:
        return set()
    result = await session.execute(
        select(Job.campaign_id).where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type.in_(["publish", "scheduled_publish"]),
            Job.status.in_(LIVE_PUBLISH_JOB_STATUSES),
        )
    )
    return {cid for cid in result.scalars().all() if cid is not None}


async def get_publish_job_for_campaign(
    session: AsyncSession, campaign_id: uuid.UUID
) -> Optional[Job]:
    """Get the most recent publish or scheduled_publish job for a campaign.

    A publish that only found another run still holding every post (all
    results ``already_publishing``) changed nothing; the run it met is the one
    that counts, so it is passed over when an older job exists.
    """
    result = await session.execute(
        select(Job)
        .where(Job.campaign_id == campaign_id, Job.job_type.in_(["publish", "scheduled_publish"]))
        .order_by(Job.created_at.desc())
        .limit(10)
    )
    jobs = list(result.scalars().all())
    for job in jobs:
        if not _refused_only(job):
            return job
    return jobs[0] if jobs else None


def _refused_only(job: Job) -> bool:
    if job.status != "failed" or not job.error_details:
        return False
    try:
        details = json.loads(job.error_details)
    except (TypeError, ValueError):
        return False
    return isinstance(details, dict) and bool(details) and all(v == "already_publishing" for v in details.values())


async def get_published_platforms_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> set[str]:
    """Return the set of platform names successfully published for this campaign.

    Unions results across all complete publish/scheduled_publish jobs, so partial
    successes on earlier attempts are captured correctly.
    """
    result = await session.execute(
        select(Job)
        .where(
            Job.campaign_id == campaign_id,
            Job.job_type.in_(["publish", "scheduled_publish"]),
            Job.status == "complete",
        )
    )
    jobs = result.scalars().all()
    published: set[str] = set()
    for job in jobs:
        if job.error_details:
            try:
                details = json.loads(job.error_details)
                for platform, status in details.items():
                    if status in ("success", "already_published"):
                        published.add(platform)
            except (ValueError, AttributeError, TypeError):
                pass
    return published


async def get_published_platforms_for_campaigns(
    session: AsyncSession,
    campaign_ids: list[uuid.UUID],
) -> dict[uuid.UUID, set[str]]:
    """Return, per campaign, the set of platform names successfully published.

    Batched sibling of get_published_platforms_for_campaign — resolves the whole
    campaign list in a single query (no N+1). Unions results across all complete
    publish/scheduled_publish jobs for each campaign, counting platforms whose
    error_details status is in {"success", "already_published", "success_text_only"}.
    Returns {} for empty input. Malformed error_details is swallowed per job.
    """
    if not campaign_ids:
        return {}
    result = await session.execute(
        select(Job)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type.in_(["publish", "scheduled_publish"]),
            Job.status == "complete",
        )
    )
    jobs = result.scalars().all()
    published: dict[uuid.UUID, set[str]] = {}
    for job in jobs:
        if not job.error_details:
            continue
        try:
            details = json.loads(job.error_details)
        except (ValueError, AttributeError, TypeError):
            continue
        if not isinstance(details, dict):
            continue
        for platform, status in details.items():
            if status in ("success", "already_published", "success_text_only"):
                published.setdefault(job.campaign_id, set()).add(platform)
    return published


async def get_active_format_generation_job(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> Optional[Job]:
    """Return the most recent in-flight format_generation job for a campaign (Story 27.7).

    Used so a reloaded composer can resume polling an in-progress draft. A job
    created more than ``FORMAT_JOB_STALE_AFTER`` ago is treated as dead (the
    worker crashed or the process restarted): it is never reported or reused,
    so no leg looks stuck drafting or rendering forever (Story 28.9).
    """
    cutoff = utcnow() - FORMAT_JOB_STALE_AFTER
    result = await session.execute(
        select(Job)
        .where(
            Job.campaign_id == campaign_id,
            Job.job_type == "format_generation",
            Job.status.in_(["pending", "in_progress"]),
            Job.created_at >= cutoff,
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_active_ingestion_job_for_client(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> Optional[Job]:
    result = await session.execute(
        select(Job)
        .where(Job.client_id == client_id)
        .where(Job.job_type.in_(["ingestion", "questionnaire"]))
        .where(Job.status.in_(["pending", "in_progress"]))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_latest_voice_job_for_client(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> Optional[Job]:
    """Return the most recently created ingestion or questionnaire job for a client.

    Unlike get_active_ingestion_job_for_client this includes all statuses so callers
    can detect a previous failed extraction attempt.
    """
    result = await session.execute(
        select(Job)
        .where(Job.client_id == client_id)
        .where(Job.job_type.in_(["ingestion", "questionnaire"]))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
