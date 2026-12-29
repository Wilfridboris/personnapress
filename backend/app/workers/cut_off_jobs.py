"""Close the jobs a former process left open (Story 36-4).

Writing, scans, transcriptions and the like run inside the API process. A
restart ends them, and nothing would ever close their jobs: the page shows them
as running for good, and a Client with a dead scan could not start another.

There is one process, so an open job that was started before this one is left
over. The sweep runs right after the start, and every 5 minutes in case that
one failed. It only closes: nothing is run a second time. Each row is closed in
a transaction of its own, checked again under its lock, and what the person
paid for and did not get is given back in that transaction. A row that
something else holds is left for the next sweep.

Only the types in ``_CLOSERS`` are touched. Publishes (``publish_continuation``)
and media imports (``media_import``) have a recovery of their own.
"""
import json
import logging
import uuid
from typing import Awaitable, Callable

import sentry_sdk
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import async_session_factory
from app.db.repositories.jobs import COUNTED_KEY, TEXT_WRITTEN_KEY, note_on_job
from app.db.repositories.models import (
    Article,
    Campaign,
    CampaignPost,
    CampaignStatus,
    Client,
    GenerationLog,
    Job,
    MediaItem,
    PublishedPost,
    Roadmap,
    RoadmapStatus,
    SourceRecording,
    utcnow,
)
from app.services.clipping.clip_campaign import CLIP_COPY_JOB_TYPE
from app.services.clipping.suggestion_job import JOB_TYPE as SUGGESTION_JOB_TYPE, fail_job as fail_suggestions
from app.services.image import IMAGE_FAILED_MESSAGE
from app.services.roadmap import campaign_lane
from app.services.subscription_service import give_back_campaign, give_back_roadmap
from app.services.transcription.job import (
    JOB_TYPE as RECORDING_JOB_TYPE,
    fail_run as fail_transcription_run,
    lock_recording_of,
)
from app.workers.running_publishes import stopping

logger = logging.getLogger(__name__)

#: Everything started before this moment was started by a former process.
STARTED_AT = utcnow()
#: How long one row waits for whatever else holds it, or its recording, plan or subscription.
LOCK_TIMEOUT = "3s"
_LOCK_NOT_AVAILABLE = "55P03"

WRITING_STOPPED = "Writing stopped because PersonPress restarted. Start it again."
WEEK_PLAN_STOPPED = "Planning your week stopped because PersonPress restarted. Start it again."
WEEK_PLAN_BLOG_STOPPED = "Writing stopped because PersonPress restarted. Plan the week again."
GITHUB_STOPPED = (
    "Publishing to GitHub stopped because PersonPress restarted. Check your repository first, then publish again."
)
#: Job types that only need their reason.
_REASONS = {
    "ingestion": "Reading your content stopped because PersonPress restarted. Start it again.",
    "questionnaire": "Creating the voice profile stopped because PersonPress restarted. Send your answers again.",
    "transcription": "Transcription stopped because PersonPress restarted. Please record again.",
    "format_generation": "Drafting stopped because PersonPress restarted. Please try again.",
    "metrics_poll": "Reading post numbers stopped because PersonPress restarted.",
    CLIP_COPY_JOB_TYPE: "Writing the post text stopped because PersonPress restarted. Try again, or write it yourself.",
}


def _end(job: Job, status: str, details: str | None) -> None:
    job.status = status
    job.completed_at = utcnow()
    job.error_details = details


async def _with_reason(db: AsyncSession, job: Job) -> None:
    _end(job, "failed", _REASONS[job.job_type])


async def _campaign_of(db: AsyncSession, job: Job) -> Campaign | None:
    return (await db.execute(select(Campaign).where(Campaign.id == job.campaign_id))).scalar_one_or_none()


def _texts(campaign: Campaign) -> list[str]:
    fields = (
        campaign.blog_html, campaign.x_post, campaign.linkedin_post,
        campaign.instagram_caption, campaign.facebook_post, campaign.threads_post,
    )
    return [field for field in fields if field]


def _text_is_there(job: Job, campaign: Campaign) -> bool:
    """True when the job had stored all the text it was for.

    The writer stores it all at once and says so on the job, so this does not
    depend on what a person removed since. A job of a release before that is
    judged by the texts every Campaign of its kind gets, or by its Campaign
    being approved already.
    """
    if (job.result or {}).get(TEXT_WRITTEN_KEY) is True:
        return True
    wanted = [campaign.x_post, campaign.linkedin_post]
    if campaign.campaign_type != "social_only":
        wanted.append(campaign.blog_html)
    if all(wanted):
        return True
    undecided = (CampaignStatus.pending_approval.value, CampaignStatus.rejected.value)
    return campaign.status not in undecided and bool(_texts(campaign))


async def _writing(db: AsyncSession, job: Job) -> None:
    campaign = await _campaign_of(db, job)
    if campaign is not None and _text_is_there(job, campaign):
        # Only the image was cut off, when there was to be one.
        _end(job, "complete", None if campaign.skip_image else IMAGE_FAILED_MESSAGE)
        return
    _end(job, "failed", WRITING_STOPPED)
    if campaign is not None and (job.result or {}).get(COUNTED_KEY) is True:
        user_id = (await db.execute(select(Client.user_id).where(Client.id == campaign.client_id))).scalar_one()
        if await give_back_campaign(db, user_id, counted_at=job.created_at):
            note_on_job(job, COUNTED_KEY, False)


async def _week_plan_blog(db: AsyncSession, job: Job) -> None:
    campaign = await _campaign_of(db, job)
    if campaign is not None and _text_is_there(job, campaign):
        _end(job, "complete", None)
    else:
        _end(job, "failed", WEEK_PLAN_BLOG_STOPPED)


async def _github(db: AsyncSession, job: Job) -> None:
    _end(job, "failed", json.dumps({"platform": "github_pages", "message": GITHUB_STOPPED}))


async def _suggestions(db: AsyncSession, job: Job) -> None:
    fail_suggestions(job, "interrupted")


_CLOSERS: dict[str, Callable[[AsyncSession, Job], Awaitable[None]]] = {
    "generation": _writing,
    "generate": _week_plan_blog,
    "github_publish": _github,
    SUGGESTION_JOB_TYPE: _suggestions,
    **dict.fromkeys(_REASONS, _with_reason),
}


def _left_over_jobs() -> tuple:
    return (
        Job.job_type.in_([*_CLOSERS, RECORDING_JOB_TYPE]),
        Job.status.in_(["pending", "in_progress"]),
        func.coalesce(Job.started_at, Job.created_at) < STARTED_AT,
    )


def _left_over_roadmaps() -> tuple:
    return (Roadmap.status.in_([RoadmapStatus.pending, RoadmapStatus.generating]), Roadmap.updated_at < STARTED_AT)


async def _every_post_is_written(db: AsyncSession, roadmap: Roadmap, written: list[Campaign]) -> bool:
    """True when each post the plan was to have is there with its text.

    How many it was to have is on the Client, where the next plan or a change
    of the settings replaces it. A plan that may have had other numbers is not
    called complete.
    """
    client = (await db.execute(select(Client).where(Client.id == roadmap.client_id))).scalar_one()
    if client.updated_at > roadmap.updated_at:
        return False
    config = client.roadmap_config or {}
    planned = {
        "blog_full": 0 if roadmap.skip_blog else 1,
        "x": config.get("twitter_count", 0),
        "linkedin": config.get("linkedin_count", 0),
        "facebook": config.get("facebook_count", 0),
        "instagram": config.get("instagram_count", 0),
    }
    lanes = [campaign_lane(campaign) for campaign in written]
    return bool(lanes) and all(lanes.count(lane) >= count for lane, count in planned.items())


async def _remove_empty_posts(db: AsyncSession, empty: list[uuid.UUID]) -> None:
    """The cut left them without a word, and a plan that failed does not let anybody remove them."""
    kept = set()
    for used_by in (CampaignPost, MediaItem, Article, PublishedPost):  # somebody has worked on it
        kept.update((await db.execute(select(used_by.campaign_id).where(used_by.campaign_id.in_(empty)))).scalars())
    ids = [campaign_id for campaign_id in empty if campaign_id not in kept]
    for model, key in ((GenerationLog, GenerationLog.campaign_id), (Job, Job.campaign_id), (Campaign, Campaign.id)):
        await db.execute(delete(model).where(key.in_(ids)))


async def _do_not_wait_long(db: AsyncSession) -> None:
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))


async def _close_job(db: AsyncSession, job_id: uuid.UUID, job_type: str) -> bool:
    recording: SourceRecording | None = None
    if job_type == RECORDING_JOB_TYPE:
        # The recording first, as everywhere else.
        recording = await lock_recording_of(db, job_id)
    job = (
        await db.execute(select(Job).where(Job.id == job_id, *_left_over_jobs()).with_for_update())
    ).scalar_one_or_none()
    if job is None:
        return False
    if job_type == RECORDING_JOB_TYPE:
        await fail_transcription_run(db, recording, job, "interrupted")
    else:
        await _CLOSERS[job_type](db, job)
    await db.commit()
    logger.warning("cut off by a restart: closed job=%s type=%s as %s", job_id, job_type, job.status)
    return True


async def _close_roadmap(db: AsyncSession, roadmap_id: uuid.UUID) -> bool:
    roadmap = (
        await db.execute(select(Roadmap).where(Roadmap.id == roadmap_id, *_left_over_roadmaps()).with_for_update())
    ).scalar_one_or_none()
    if roadmap is None:
        return False
    posts = (await db.execute(select(Campaign).where(Campaign.roadmap_id == roadmap_id))).scalars().all()
    if await _every_post_is_written(db, roadmap, [post for post in posts if _texts(post)]):
        roadmap.status = RoadmapStatus.ready  # only images were cut off, and each post can still get one
    else:
        roadmap.status = RoadmapStatus.failed
        roadmap.error_message = WEEK_PLAN_STOPPED
        # Its one creator counts every plan, and the status, changed under the lock, says that it was given back.
        await give_back_roadmap(db, roadmap.user_id, counted_at=roadmap.created_at)
    roadmap.updated_at = utcnow()
    await _remove_empty_posts(db, [post.id for post in posts if not _texts(post)])
    await db.commit()
    logger.warning("cut off by a restart: closed week plan=%s as %s", roadmap_id, roadmap.status)
    return True


async def close_cut_off_jobs() -> int:
    """Close everything a former process left open. Returns how many rows. Never raises."""
    closed = 0
    try:
        async with async_session_factory() as db:
            jobs = (
                await db.execute(select(Job.id, Job.job_type).where(*_left_over_jobs()).order_by(Job.created_at))
            ).all()
            roadmaps = (await db.execute(select(Roadmap.id).where(*_left_over_roadmaps()))).scalars().all()
    except Exception as exc:
        logger.error("close_cut_off_jobs: could not read the open jobs", exc_info=True)
        sentry_sdk.capture_message(f"close_cut_off_jobs: could not read the open jobs: {exc}", level="error")
        return closed
    work = [(_close_job, (job_id, job_type)) for job_id, job_type in jobs]
    work += [(_close_roadmap, (roadmap_id,)) for roadmap_id in roadmaps]
    for close, row in work:
        if stopping():
            break
        try:
            async with async_session_factory() as db:
                await _do_not_wait_long(db)
                closed += await close(db, *row)
        except Exception as exc:
            if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                logger.warning("close_cut_off_jobs: %s is locked, left for the next sweep", row)
                continue
            logger.error("close_cut_off_jobs: %s failed", row, exc_info=True)
            sentry_sdk.capture_message(f"close_cut_off_jobs: {row} failed: {exc}", level="error")
    return closed
