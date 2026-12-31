"""A person looked at the platform and says that the post is live (Story 36-8a).

A post whose answer was lost ends as ``outcome_unknown``. Nobody but a person can
tell whether it went out. When it did, this module writes down what a normal
success would have: the result on the publish job, the post itself, the Campaign
status over all results, and the Blog that follows. Nothing is sent anywhere.

The platform's id of the post stays unknown, so there are no numbers for it.
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import (
    CONFIRMED_LIVE_KEY,
    FORMAT_PLAN_META_KEYS,
    list_campaign_posts_for_campaign,
    pick_active_campaign_post,
)
from app.db.repositories.jobs import (
    get_last_publish_results,
    get_last_publish_results_for_campaigns,
    is_reached_result,
    publishes_with_blog,
)
from app.db.repositories.models import Campaign, CampaignPost, CampaignPostStatus, CampaignStatus, Job, PostFormat, utcnow
from app.services.campaign_schedule import blog_written, schedule_key, settle_without_runs, write_blog
from app.services.post_formats import available_formats, excluded_platforms
from app.services.publish_results import OUTCOME_UNKNOWN_RESULT
from app.services.publishing import _resolve_platform_content, derive_campaign_status
from app.services.video_publish import leg_publish_in_flight
from app.services.youtube_publish import answer_note

logger = logging.getLogger(__name__)

# An existing success token, so a page that was opened before knows it too.
CONFIRMED_RESULT = "success"
_RUNNING = ("pending", "in_progress")
_FINISHED = ("complete", "failed")
# Keys of a job's results that are not platforms.
_JOB_LEVEL_KEYS = ("general", "error")
_DERIVED_STATUSES = (CampaignStatus.failed.value, CampaignStatus.partially_published.value)


class PublishRunsError(Exception):
    """A publish of the Campaign is running, so its results can still change."""


class ResultKnownError(Exception):
    """The result of this platform is not unknown: there is nothing to confirm."""


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item or "")


def _meta(leg) -> dict:
    return leg.meta if isinstance(leg.meta, dict) else {}


def _publish_jobs(campaign_ids):
    """The publish jobs of these Campaigns, in the order in which their results count."""
    return (
        select(Job)
        .where(Job.campaign_id.in_(campaign_ids), Job.job_type.in_(["publish", "scheduled_publish"]))
        .order_by(func.coalesce(Job.completed_at, Job.created_at), Job.created_at)
    )


def _runs(jobs, legs) -> bool:
    return any(job.status in _RUNNING for job in jobs) or any(leg_publish_in_flight(leg) for leg in legs)


def platforms_with_unknown_result(legs, last: dict) -> set[str]:
    """The platforms whose last post may be live, from the posts and ``get_last_publish_results``.

    An open attempt counts too, unless the post is known to be out: it outlives
    the result of a platform that was removed from the Campaign. The one rule for the page, the agents, the retry,
    the next publish and ``confirm_live``.
    """
    return {platform for platform, result in last.items() if result == OUTCOME_UNKNOWN_RESULT} | {
        leg.platform for leg in legs
        if _meta(leg).get("publish_attempt") and not is_reached_result(last.get(leg.platform))
    }


async def unknown_result_platforms(db: AsyncSession, campaign_id: uuid.UUID) -> list[str]:
    """The platforms where the person has to decide now: it is live, or post it again.

    Over every finished publish of the Campaign, not only the last one. [] while
    a publish runs. Never raises.
    """
    return (await unknown_result_platforms_by_campaign(db, [campaign_id])).get(campaign_id, [])


async def unknown_result_platforms_by_campaign(
    db: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """``unknown_result_platforms`` of many Campaigns, in at most three queries. One without any is left out."""
    return {
        campaign_id: sorted(times) for campaign_id, times in (await unknown_results_by_campaign(db, campaign_ids)).items()
    }


async def unknown_results_by_campaign(
    db: AsyncSession, campaign_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Optional[datetime]]]:
    """The platforms of ``unknown_result_platforms`` with the time at which the post was sent, as far as known.

    That is when the attempt began, else when its publish did. It says nothing about whether the
    post is out. Many Campaigns, in at most three queries. Never raises.
    """
    if not campaign_ids:
        return {}
    try:
        legs: dict[uuid.UUID, list] = {}
        for leg in (
            await db.execute(select(CampaignPost).where(CampaignPost.campaign_id.in_(campaign_ids)))
        ).scalars().all():
            legs.setdefault(leg.campaign_id, []).append(leg)
        last = await get_last_publish_results_for_campaigns(db, campaign_ids)
        found = {
            campaign_id: unknown for campaign_id in campaign_ids
            if (unknown := platforms_with_unknown_result(legs.get(campaign_id, []), last.get(campaign_id, {})))
        }
        if not found:
            return {}
        jobs: dict[uuid.UUID, list] = {}
        for job in (
            await db.execute(_publish_jobs(found).where(Job.status.in_((*_RUNNING, *_FINISHED))))
        ).scalars().all():
            jobs.setdefault(job.campaign_id, []).append(job)
        return {
            campaign_id: {
                platform: _sent_at(platform, legs.get(campaign_id, []), jobs.get(campaign_id, []))
                for platform in sorted(unknown)
            }
            for campaign_id, unknown in found.items()
            if not _runs(jobs.get(campaign_id, []), legs.get(campaign_id, []))
        }
    except Exception:
        logger.warning("could not read the unknown results of %d campaigns", len(campaign_ids), exc_info=True)
        return {}


def _results(job) -> dict:
    try:
        results = json.loads(job.error_details or "{}")
    except (TypeError, ValueError):
        return {}
    return results if isinstance(results, dict) else {}


def _job_to_correct(finished: list, platform: str):
    """The job that holds the unknown result, else the last one that says anything about the platform."""
    newest_first = finished[::-1]
    for holds in (
        lambda results: results.get(platform) == OUTCOME_UNKNOWN_RESULT,
        lambda results: platform in results,
        lambda results: True,
    ):
        for job in newest_first:
            if holds(_results(job)):
                return job
    return None


def _when(value) -> Optional[datetime]:
    """A stored time as the naive UTC the tables use."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _attempt_time(leg) -> Optional[datetime]:
    for key in ("publish_attempt", "publish_sent_before"):
        attempt = _meta(leg).get(key)
        if isinstance(attempt, dict) and _when(attempt.get("started_at")):
            return _when(attempt["started_at"])
    return None


def _sent_at(platform: str, legs: list, jobs: list) -> Optional[datetime]:
    """When the post with the unknown result was sent, as far as anybody knows.

    That was the first publish that says so. A later one left the post out and only repeats it.
    """
    own = [leg for leg in legs if leg.platform == platform]
    leg = pick_active_campaign_post([leg for leg in own if _meta(leg).get("publish_attempt")]) or pick_active_campaign_post(own)
    finished = [job for job in jobs if job.status in _FINISHED]
    job = next(
        (job for job in finished if _results(job).get(platform) == OUTCOME_UNKNOWN_RESULT), None,
    ) or _job_to_correct(finished, platform)
    return (
        (_attempt_time(leg) if leg is not None else None)
        or _when(getattr(job, "started_at", None)) or _when(getattr(job, "completed_at", None))
        or _when(getattr(job, "created_at", None))
    )


def _confirm_post(db: AsyncSession, campaign: Campaign, platform: str, legs: list, jobs: list, now: datetime) -> datetime:
    """Mark the platform's post as published. Returns when it was sent, as far as anybody knows."""
    tried = [leg for leg in legs if _meta(leg).get("publish_attempt")]
    leg = pick_active_campaign_post(tried) or pick_active_campaign_post(legs)
    sent_at = _sent_at(platform, legs, jobs) or now
    if leg is None and available_formats(platform):
        leg = CampaignPost(
            campaign_id=campaign.id, client_id=campaign.client_id, platform=platform,
            post_format=PostFormat.feed.value, content={}, meta={}, media_refs=[],
        )
    if leg is None:
        return sent_at  # A blog destination has no post of its own: the job holds its result.
    told = answer_note(_meta(leg))  # needs the attempt, which goes now
    for other in legs:
        # Whatever is left of the run is over, for a post in an earlier format too.
        other.meta = {
            key: value for key, value in _meta(other).items()
            if key not in FORMAT_PLAN_META_KEYS and key != "publish_failure"
        }
        db.add(other)
    leg.meta = {**_meta(leg), **told, CONFIRMED_LIVE_KEY: {"at": now.isoformat(), "sent_at": sent_at.isoformat()}}
    if _value(leg.status) != CampaignPostStatus.published.value:
        leg.status = CampaignPostStatus.published.value
        leg.published_at = sent_at
        if _value(leg.post_format) == PostFormat.feed.value and not leg.content:
            leg.content = {"text": _resolve_platform_content(campaign, platform)}
        if _value(leg.post_format) == PostFormat.thread.value:
            # The parts before the unknown one are recorded: the first one is the post.
            first = next((r for r in _meta(leg).get("publish_progress") or [] if r.get("posted") and r.get("ref")), None)
            leg.platform_post_id = leg.platform_post_id or (first["ref"] if first else None)
    leg.updated_at = now
    db.add(leg)
    return sent_at


async def confirm_live(db: AsyncSession, campaign: Campaign, platform: str) -> str:
    """Record the platform's post as live because a person saw it there. Returns the Campaign's status.

    Harmless when it is done already. ``PublishRunsError`` while a publish runs,
    ``ResultKnownError`` when the result is not unknown. Commits.
    """
    campaign_id = campaign.id
    # The same order as every publish: Campaign, jobs, posts.
    await db.execute(
        select(Campaign).where(Campaign.id == campaign_id).with_for_update().execution_options(populate_existing=True)
    )
    jobs = list((
        await db.execute(_publish_jobs([campaign_id]).with_for_update().execution_options(populate_existing=True))
    ).scalars().all())
    legs = await list_campaign_posts_for_campaign(db, campaign_id, for_update=True)
    own = [leg for leg in legs if leg.platform == platform]
    last = await get_last_publish_results(db, campaign_id)

    if platform not in platforms_with_unknown_result(own, {platform: last.get(platform)}):
        noted = any(platform in ((job.result or {}).get(CONFIRMED_LIVE_KEY) or {}) for job in jobs)
        if noted and is_reached_result(last.get(platform)):
            await db.rollback()
            await db.refresh(campaign)
            return _value(campaign.status)
        raise PublishRunsError() if _runs(jobs, legs) else ResultKnownError()
    if _runs(jobs, legs):
        raise PublishRunsError()

    now = utcnow()
    job = _job_to_correct([job for job in jobs if job.status in _FINISHED], platform)
    sent_at = _confirm_post(db, campaign, platform, own, jobs, now)
    run_worked = False
    if job is not None:
        results = {**_results(job), platform: CONFIRMED_RESULT}
        job.error_details = json.dumps(results)
        noted = (job.result or {}).get(CONFIRMED_LIVE_KEY)
        job.result = {
            **(job.result or {}), CONFIRMED_LIVE_KEY: {**(noted or {}), platform: now.isoformat()},
        }
        left_out = {*_JOB_LEVEL_KEYS, *excluded_platforms(campaign)} - {platform}
        of_platforms = {key: value for key, value in results.items() if key not in left_out}
        if derive_campaign_status(of_platforms) == CampaignStatus.published:
            job.status = "complete"
            run_worked = True
        db.add(job)

    excluded = excluded_platforms(campaign)
    if platform in excluded:
        # It was taken out of the Campaign, and its post is live all the same.
        excluded = excluded - {platform}
        campaign.excluded_platforms = sorted(excluded)
    became_published = False
    key = schedule_key(job) if job is not None else None
    with_blog, noted_on = publishes_with_blog(job), job.id if job is not None else None
    waits = campaign.scheduled_at is not None or any(job.status == "scheduled" for job in jobs)
    status = _value(campaign.status)
    if status == CampaignStatus.approved.value and not waits and job is not None:
        # The other runs of its schedule were cancelled or dropped, and nothing had gone out.
        closed = await settle_without_runs(db, campaign, key)
        became_published, with_blog, noted_on = closed.blog_follows, closed.with_blog, closed.job_id
    elif status in _DERIVED_STATUSES or (status == CampaignStatus.approved.value and not waits):
        derived = derive_campaign_status(
            {name: result for name, result in {**last, platform: CONFIRMED_RESULT}.items() if name not in excluded}
        )
        campaign.status = derived.value
        became_published = derived == CampaignStatus.published and not await blog_written(db, campaign_id, key)
    elif status == CampaignStatus.approved.value:
        # Other runs still wait, and settle the status. The Blog follows the first one that worked.
        became_published = run_worked and not await blog_written(db, campaign_id, key)
    campaign.updated_at = now
    db.add(campaign)
    status = _value(campaign.status)
    await db.commit()
    logger.warning(
        "a person confirmed that the post is live campaign=%s platform=%s sent_at=%s status=%s",
        campaign_id, platform, sent_at, status,
    )
    if became_published:
        # The Blog follows as after every publish that worked.
        await write_blog(db, campaign_id, noted_on, with_blog)
    return status
