import json
import uuid
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.campaign_posts import CONFIRMED_LIVE_KEY
from app.db.repositories.models import Campaign, Job, PublishedPost, utcnow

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


#: On a ``generation`` job: a Campaign of the plan was counted for it, and not given back (Story 36-4).
COUNTED_KEY = "counted"
#: On a job that writes a Campaign: all its text was stored, whatever a person did with it since.
TEXT_WRITTEN_KEY = "text_written"


def note_on_job(job: Job, key: str, value: bool) -> None:
    """Set one key of ``job.result`` and keep the others. A new dict, so that the change is stored."""
    existing = job.result if isinstance(getattr(job, "result", None), dict) else {}
    job.result = {**existing, key: value}


WITH_BLOG_KEY = "with_blog"


def set_with_blog(job: Job, with_blog: bool) -> None:
    """Keep on a publish job whether the Campaign's Blog goes live with it."""
    existing = job.result if isinstance(getattr(job, "result", None), dict) else {}
    job.result = {**existing, WITH_BLOG_KEY: with_blog}


def publishes_with_blog(job: Optional[Job]) -> bool:
    """Whether the Campaign's Blog goes live when this publish succeeds: yes, unless its request said no."""
    result = getattr(job, "result", None)
    return not isinstance(result, dict) or result.get(WITH_BLOG_KEY) is not False


async def waiting_runs(session: AsyncSession, campaign_id: uuid.UUID) -> list[Job]:
    """The scheduled publishes of a Campaign that wait for their time, the next one first (Story 36-6a)."""
    return (await waiting_runs_by_campaign(session, [campaign_id])).get(campaign_id, [])


async def waiting_runs_by_campaign(
    session: AsyncSession, campaign_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[Job]]:
    """``waiting_runs`` of many campaigns, in one query. A campaign without any is left out."""
    if not campaign_ids:
        return {}
    result = await session.execute(
        select(Job)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type == "scheduled_publish",
            Job.status == "scheduled",
        )
    )
    runs: dict[uuid.UUID, list[Job]] = {}
    for job in sorted(result.scalars().all(), key=lambda j: (j.scheduled_at or datetime.min, j.created_at, str(j.id))):
        runs.setdefault(job.campaign_id, []).append(job)
    return runs


async def get_due_runs(
    session: AsyncSession, cutoff: datetime, limit: int, skip: Collection[uuid.UUID] = (),
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(job id, campaign id) of the runs of Approved Campaigns whose time has passed the cutoff, the longest
    first, without the jobs in ``skip``.

    Only a job that is still ``scheduled``: a run that started has taken it. A job
    without a time of its own (an old row) counts by the time of its Campaign.
    Nothing is claimed here, ``run_publish`` locks the job.
    """
    due_at = func.coalesce(Job.scheduled_at, Campaign.scheduled_at)
    result = await session.execute(
        select(Job.id, Job.campaign_id)
        .join(Campaign, Campaign.id == Job.campaign_id)
        .where(
            Campaign.status == "approved",
            Job.job_type == "scheduled_publish",
            Job.status == "scheduled",
            due_at <= cutoff,
            Job.id.not_in(skip),
        )
        .order_by(due_at, Job.created_at, Job.id)
        .limit(limit)
    )
    return [(job_id, campaign_id) for job_id, campaign_id in result.all()]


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
    """The publish or scheduled_publish job that says where a campaign stands now.

    The one that is open, else the next one that waits for its time, else the
    last one that finished. The runs of a schedule are created together, so
    their age says nothing (Story 36-6a).

    A publish that only found another run still holding every post (all
    results ``already_publishing``) changed nothing; the run it met is the one
    that counts, so it is passed over when an older job exists.
    """
    result = await session.execute(
        select(Job)
        .where(Job.campaign_id == campaign_id, Job.job_type.in_(["publish", "scheduled_publish"]))
        .order_by(Job.created_at.desc())
        .limit(100)
    )
    jobs = list(result.scalars().all())
    for job in jobs:
        if job.status in ("pending", "in_progress"):
            return job
    waiting = [job for job in jobs if job.status == "scheduled"]
    if waiting:
        return min(waiting, key=lambda j: (j.scheduled_at or datetime.min, j.created_at, str(j.id)))
    return last_finished(jobs)


def last_finished(jobs: Collection):
    """The finished publish job that counts for the page (see ``get_publish_job_for_campaign``)."""
    newest_first = sorted(jobs, key=lambda j: (j.completed_at or j.created_at, j.created_at), reverse=True)
    for job in newest_first:
        if not _refused_only(job):
            return job
    return newest_first[0] if newest_first else None


async def get_finished_publish_job(
    session: AsyncSession, campaign_id: uuid.UUID, platform: str
) -> Optional[Job]:
    """The last finished publish job that says something about this platform, else the last finished one."""
    jobs = [job for job in reversed(await finished_publish_jobs(session, [campaign_id])) if not _refused_only(job)]
    for job in jobs:
        try:
            if platform in json.loads(job.error_details or "{}"):
                return job
        except (TypeError, ValueError):
            continue
    return jobs[0] if jobs else None


def _refused_only(job: Job) -> bool:
    if job.status != "failed" or not job.error_details:
        return False
    try:
        details = json.loads(job.error_details)
    except (TypeError, ValueError):
        return False
    return isinstance(details, dict) and bool(details) and all(v == "already_publishing" for v in details.values())


#: Results that say the post is on its platform.
_REACHED_RESULTS = frozenset({"success", "success_text_only", "already_published"})


def is_reached_result(result: Optional[str]) -> bool:
    return result in _REACHED_RESULTS


#: Results that say nothing about the post itself, so an older one still counts.
_NO_NEWS_RESULTS = frozenset({"skipped", "already_publishing", "processing", "retrying"})
#: Keys of a publish job's results that are not platforms.
_JOB_LEVEL_RESULTS = frozenset({"general", "error"})


async def get_last_publish_results(session: AsyncSession, campaign_id: uuid.UUID) -> dict[str, str]:
    """What is known of each platform's post, over every finished publish job of the campaign.

    The newest result counts, but a post that went out stays out.
    """
    return (await get_last_publish_results_for_campaigns(session, [campaign_id])).get(campaign_id, {})


async def get_last_publish_results_for_campaigns(
    session: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, str]]:
    """``get_last_publish_results`` of many campaigns, in one query."""
    return _last_results(await finished_publish_jobs(session, campaign_ids))


async def finished_publish_jobs(session: AsyncSession, campaign_ids: list[uuid.UUID]) -> list[Job]:
    """The finished publish jobs of these campaigns, in the order in which their results count."""
    result = await session.execute(
        select(Job)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type.in_(["publish", "scheduled_publish"]),
            Job.status.in_(["complete", "failed"]),
        )
        .order_by(func.coalesce(Job.completed_at, Job.created_at), Job.created_at)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


def _last_results(jobs: list[Job]) -> dict[uuid.UUID, dict[str, str]]:
    known: dict[uuid.UUID, dict[str, str]] = {}
    for job in jobs:
        if not job.error_details:
            continue
        try:
            details = json.loads(job.error_details)
        except (ValueError, TypeError):
            continue
        if not isinstance(details, dict):
            continue
        results = known.setdefault(job.campaign_id, {})
        for platform, value in details.items():
            if platform in _JOB_LEVEL_RESULTS or not isinstance(value, str) or value in _NO_NEWS_RESULTS:
                continue
            if results.get(platform) not in _REACHED_RESULTS:
                results[platform] = value
    return known


async def get_published_platforms_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> set[str]:
    """Return the set of platform names successfully published for this campaign."""
    return (await get_published_platforms_for_campaigns(session, [campaign_id])).get(campaign_id, set())


async def get_published_platforms_for_campaigns(
    session: AsyncSession,
    campaign_ids: list[uuid.UUID],
) -> dict[uuid.UUID, set[str]]:
    """Return, per campaign, the platforms where its post is out. Nothing is sent there again.

    Two queries for the whole list (no N+1), and three sources:
    - the successes of every finished publish job: one that ended failed still
      reached the platforms it has a success for;
    - the platforms where a person saw the post (``confirmed_live``);
    - ``published_posts``. A row is written only with the id the platform gave
      for a live post, and goes only with its campaign. Before 36-8a a retry
      that worked wiped the results of its job, so the row is all that is left.
    Returns {} for empty input.
    """
    if not campaign_ids:
        return {}
    published: dict[uuid.UUID, set[str]] = {}
    jobs = await finished_publish_jobs(session, campaign_ids)
    for campaign_id, results in _last_results(jobs).items():
        published.setdefault(campaign_id, set()).update(p for p, value in results.items() if value in _REACHED_RESULTS)
    for job in jobs:
        note = job.result.get(CONFIRMED_LIVE_KEY) if isinstance(job.result, dict) else None
        if isinstance(note, dict):
            published.setdefault(job.campaign_id, set()).update(note)
    rows = await session.execute(
        select(PublishedPost.campaign_id, PublishedPost.platform).where(PublishedPost.campaign_id.in_(campaign_ids))
    )
    for campaign_id, platform in rows.all():
        published.setdefault(campaign_id, set()).add(platform)
    return {campaign_id: platforms for campaign_id, platforms in published.items() if platforms}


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
