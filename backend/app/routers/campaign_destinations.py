"""Destination card routes (Story 34-20).

Two writes the Campaign page's destination cards need:

- ``PUT /campaigns/{id}/post-formats/{platform}/inclusion`` adds a connected
  platform to the Campaign or removes it. Removed platforms live in
  ``campaigns.excluded_platforms`` and every publish path skips them.
- ``PUT /campaigns/{id}/post-formats/{platform}/content`` saves Thread and
  Poll content the user wrote, checked by the format's content schema and the
  platform limits (``HARD_LIMITS`` per part, ``POLL_LIMITS``).

Both answer with the platform's ``CampaignPostFormatState``, the same shape as
the post-formats GET, so the page updates without a reload.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.campaign_posts import (
    list_campaign_posts_for_campaign,
    pick_active_campaign_post,
    set_post_format,
)
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.clients import get_client
from app.db.repositories.jobs import (
    get_active_format_generation_job,
    get_publish_job_for_campaign,
    get_published_platforms_for_campaign,
    publishes_with_blog,
    read_scheduled_platforms,
    waiting_runs,
)
from app.db.repositories.models import Campaign, CampaignPost, CampaignStatus, Job, PostFormat, utcnow
from app.db.repositories.platform_connections import get_connections_for_client
from app.routers.campaigns import (
    _format_is_locked,
    build_post_format_state,
    last_publish_results,
    post_format_file_messages,
    post_format_file_warnings,
    post_state_context,
)
from app.services.campaign_review import return_to_review
from app.services.campaign_schedule import cancel_runs, unregister
from app.routers.leg_guard import refuse_if_leg_in_flight
from app.schemas.campaign import CampaignPostFormatState, SetInclusionRequest, SetPostContentRequest
from app.schemas.content_schemas import validate_content
from app.services.document_render import RENDER_PENDING, render_state
from app.services.platform_limits import poll_limits
from app.services.post_formats import (
    available_formats,
    excluded_platforms,
    has_feed_format,
    is_platform_included,
    platform_display_name,
)
from app.services.pre_publish_validation import leg_video_title, selected_item_is_video, validate_post
from app.services import youtube_short
from app.services.publish_results import is_lasting_result
from app.services.publishing import (
    campaign_status_after,
    connected_publish_targets,
    has_publish_continuation,
    has_publish_in_flight,
    not_taking_part,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/campaigns", tags=["campaign-destinations"])

# The media routes' editable Campaign statuses: failed and partially published
# stay editable so unpublished posts can be fixed and retried.
EDITABLE_STATUSES = frozenset({"pending_approval", "approved", "failed", "partially_published"})

# Formats whose content the user writes through the content route.
WRITABLE_FORMATS = frozenset({PostFormat.thread.value, PostFormat.poll.value})

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "CAMPAIGN_NOT_FOUND", "message": "Campaign not found.", "detail": {}}}
_NOT_CONNECTED = {
    "error": {
        "code": "PLATFORM_NOT_CONNECTED",
        "message": "That platform is not connected for this Campaign.",
        "detail": {},
    }
}
_ACTIVE_JOB_STATUSES = frozenset({"pending", "in_progress"})
_PUBLISH_IN_PROGRESS_MESSAGE = (
    "This Campaign is being published. Wait for the result before changing its platforms."
)
_POST_PUBLISHING_MESSAGE = "This Campaign is being published. Wait for the result before changing this post."
SCHEDULE_NEEDS_PLATFORM_MESSAGE = (
    "This Campaign is scheduled. Keep at least one of its platforms, or cancel the schedule first."
)
# Campaign statuses whose publish results are recomputed when a platform is removed.
_RESULT_STATUSES = frozenset({"failed", "partially_published"})


def _error(code: str, message: str, detail: Optional[dict] = None) -> dict:
    return {"error": {"code": code, "message": message, "detail": detail or {}}}


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item)


async def _owned_campaign(campaign_id: uuid.UUID, current_user: dict, db: AsyncSession) -> Campaign:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)
    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return campaign


async def _connected_social_options(db: AsyncSession, campaign: Campaign, platform: str) -> tuple[list, list[str]]:
    """The platform's formats and the Client's connected platform ids.

    404 when ``platform`` is not a connected social platform.
    """
    options = available_formats(platform)
    if not options:
        raise HTTPException(status_code=404, detail=_NOT_CONNECTED)
    connections = await get_connections_for_client(db, campaign.client_id)
    names = [_value(c.platform) for c in connections]
    if platform not in names:
        raise HTTPException(status_code=404, detail=_NOT_CONNECTED)
    return options, names


async def _lock_campaign(db: AsyncSession, campaign: Campaign) -> Campaign:
    """The Campaign re-read under a row lock, held until the caller commits.

    Two writes at once (two inclusion changes, or a change and a publish,
    which locks the same row) then run one after the other, and every check
    after this reads the row as it is now. The same object comes back when it
    cannot be re-read (a test double).
    """
    result = await db.execute(
        select(Campaign)
        .where(Campaign.id == campaign.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked = result.scalar_one_or_none()
    return locked if isinstance(locked, Campaign) else campaign


async def _refuse_while_publish_runs(db: AsyncSession, campaign_id: uuid.UUID, message: str):
    """409 ``PUBLISH_IN_PROGRESS`` while the Campaign's publish job is open; returns that job."""
    publish_job = await get_publish_job_for_campaign(db, campaign_id)
    if publish_job is not None and getattr(publish_job, "status", None) in _ACTIVE_JOB_STATUSES:
        raise HTTPException(status_code=409, detail=_error("PUBLISH_IN_PROGRESS", message))
    return publish_job


async def _runs_left_empty(
    db: AsyncSession, campaign: Campaign, names: list[str], wanted: frozenset[str]
) -> list[Job]:
    """The waiting runs a removal leaves nothing to post: they are cancelled with it (Story 36-6a).

    409 ``SCHEDULE_NEEDS_PLATFORM`` when no run would be left, or when no connected
    platform would stay included.
    """
    runs = await waiting_runs(db, campaign.id)
    if not runs:
        return []
    out = wanted | await not_taking_part(db, campaign, names, None)
    empty = [
        job for job in runs if (stored := read_scheduled_platforms(job)) and not [p for p in stored if p not in wanted]
    ]
    if len(empty) == len(runs) or not connected_publish_targets(names, None, out):
        raise HTTPException(
            status_code=409, detail=_error("SCHEDULE_NEEDS_PLATFORM", SCHEDULE_NEEDS_PLATFORM_MESSAGE)
        )
    return empty


def _job_results(job) -> Optional[dict]:
    """The per-platform results stored on a publish job, or None when unreadable."""
    raw = getattr(job, "error_details", None)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        results = json.loads(raw)
    except ValueError:
        return None
    return results if isinstance(results, dict) else None


async def _settle_results_without(
    db: AsyncSession, campaign: Campaign, publish_job, platform: str
) -> bool:
    """Leave a removed platform out of the results of a failed or partly published Campaign.

    A plain failure is dropped from the latest publish job. An unknown result
    stays on it: it may be all that says that the post can be live, and the
    platform can come back. The Campaign status is then derived again without
    the removed platforms (``campaign_status_after``), so a Campaign whose only
    failure was the removed platform becomes published. Nothing changes while a
    leg is still uploading, processing or held by another run. True when the
    Campaign became published. The caller commits.
    """
    if _value(campaign.status) not in _RESULT_STATUSES or publish_job is None:
        return False
    if not isinstance(publish_job, Job):
        return False
    locked = (
        await db.execute(
            select(Job).where(Job.id == publish_job.id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    job = locked if isinstance(locked, Job) else publish_job
    results = _job_results(job)
    if results is None or platform not in results:
        return False
    remaining = {key: value for key, value in results.items() if key != platform}
    if has_publish_continuation(remaining) or has_publish_in_flight(remaining):
        return False
    if not is_lasting_result(results[platform]):
        job.error_details = json.dumps(remaining)
        db.add(job)
    if not set(remaining) - excluded_platforms(campaign):
        return False
    status = await campaign_status_after(db, campaign, remaining)
    campaign.status = status.value
    if status == CampaignStatus.published:
        job.status = "complete"
        job.completed_at = utcnow()
        return True
    return False


def _require_editable(campaign: Campaign, message: str) -> None:
    if _value(campaign.status) not in EDITABLE_STATUSES:
        raise HTTPException(status_code=409, detail=_error("CAMPAIGN_NOT_EDITABLE", message))


async def _drafting_job_id(db: AsyncSession, campaign_id: uuid.UUID, row) -> Optional[uuid.UUID]:
    """The format_generation job drafting this leg, as the post-formats GET reports it."""
    if row is None:
        return None
    active = _value(row.post_format)
    drafting = (active in WRITABLE_FORMATS and not row.content) or (
        active == PostFormat.document.value
        and (not row.content or render_state(row).get("status") == RENDER_PENDING)
    )
    if not drafting:
        return None
    job = await get_active_format_generation_job(db, campaign_id)
    return job.id if job else None


async def _state(
    db: AsyncSession, campaign: Campaign, platform: str, options: list, row
) -> CampaignPostFormatState:
    campaign_id = campaign.id
    return build_post_format_state(
        platform, options, row,
        job_id=await _drafting_job_id(db, campaign_id, row),
        extra_messages=await post_format_file_messages(db, campaign_id, platform, row),
        extra_warnings=await post_format_file_warnings(db, campaign_id, platform, row),
        selected_is_video=await selected_item_is_video(db, campaign_id, row),
        video_title=await leg_video_title(db, campaign_id, row),
        included=is_platform_included(campaign, platform),
        **post_state_context(campaign, platform, await last_publish_results(db, campaign_id)),
    )


@router.put(
    "/{campaign_id}/post-formats/{platform}/inclusion",
    response_model=CampaignPostFormatState,
)
async def set_platform_inclusion(
    campaign_id: uuid.UUID,
    platform: str,
    body: SetInclusionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatState:
    """Add a connected platform to the Campaign, or remove it.

    404 when the platform is not connected; 409 when the Campaign is not in an
    editable state, the platform's post is out (by its row, a publish result or
    a person's word), or a publish is in flight. A removed platform is skipped by publish now, schedule, the
    scheduled run, retry, the readiness gate and the Dashboard.

    YouTube has no Post, so it takes part only once it has a Short: adding it makes one (Story 32-5).
    """
    campaign = await _owned_campaign(campaign_id, current_user, db)
    options, names = await _connected_social_options(db, campaign, platform)
    name = platform_display_name(platform)
    # Every check below runs under the Campaign row lock (the publish routes
    # take the same lock), so two changes at once never lose a write.
    campaign = await _lock_campaign(db, campaign)
    _require_editable(campaign, f"{name} cannot be added or removed while the Campaign is in this state.")

    legs = [p for p in await list_campaign_posts_for_campaign(db, campaign_id) if p.platform == platform]
    # A plain Post can be out without a row that says so: the results of the publish jobs know it.
    if any(_format_is_locked(leg.status) for leg in legs) or (
        not body.included and platform in await get_published_platforms_for_campaign(db, campaign_id)
    ):
        raise HTTPException(
            status_code=409,
            detail=_error("POST_PUBLISHED", f"The {name} post is published, so it stays in this Campaign."),
        )
    # A post with an unknown result can leave the Campaign, and come back. Its result stays on
    # the job and its row keeps the attempt, so no publish sends it again without the person's word.
    refuse_if_leg_in_flight(legs)
    publish_job = await _refuse_while_publish_runs(db, campaign_id, _PUBLISH_IN_PROGRESS_MESSAGE)

    with_blog = publishes_with_blog(publish_job)
    current = excluded_platforms(campaign)
    wanted = (current - {platform}) if body.included else (current | {platform})
    became_published = False
    needs_short = body.included and not legs and not has_feed_format(platform)
    if wanted != current or needs_short:
        empty_runs = [] if body.included else await _runs_left_empty(db, campaign, names, wanted)
        try:
            # A new list (never an in-place change), so the JSONB write is seen.
            campaign.excluded_platforms = sorted(wanted)
            campaign.updated_at = utcnow()
            if needs_short:
                legs = [await _add_short(db, campaign, platform)]
            if not body.included:
                became_published = await _settle_results_without(db, campaign, publish_job, platform)
            # Story 34-24 (D5): adding or removing a platform is a content edit.
            return_to_review(db, campaign)
            db.add(campaign)
            cancelled = await cancel_runs(db, campaign, empty_runs) if empty_runs else []
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        unregister(cancelled)
        await db.refresh(campaign)
        if became_published:
            await _record_article(db, campaign, with_blog)

    row = pick_active_campaign_post(legs) if legs else None
    return await _state(db, campaign, platform, options, row)


async def _add_short(db: AsyncSession, campaign: Campaign, platform: str) -> CampaignPost:
    """The Short this Campaign starts with, still without a video."""
    row = await set_post_format(
        db, campaign_id=campaign.id, client_id=campaign.client_id, platform=platform,
        post_format=PostFormat.short.value, commit=False,
    )
    row.content = youtube_short.seed_for(campaign)
    db.add(row)
    return row


async def _record_article(db: AsyncSession, campaign: Campaign, with_blog: bool) -> None:
    """The Article a published Campaign gets, as after a publish run (best effort)."""
    from app.services.articles import create_or_update_article_from_campaign

    try:
        await create_or_update_article_from_campaign(db, campaign, with_blog=with_blog)
        await db.commit()
    except Exception:
        await db.rollback()
        logger.error("Article creation failed for campaign=%s", campaign.id, exc_info=True)


def _choice_count_message(platform: str) -> str:
    rules = poll_limits(platform)
    return f"A poll needs {rules.min_options} to {rules.max_options} choices."


def _shape_messages(platform: str, post_format: str, exc: ValidationError) -> list[str]:
    """Plain messages for a Thread or Poll the content schema refused."""
    messages: list[str] = []
    for error in exc.errors():
        loc = tuple(error.get("loc") or ())
        if post_format == PostFormat.thread.value:
            if len(loc) >= 2 and loc[0] == "posts" and isinstance(loc[1], int):
                message = f"Part {loc[1] + 1} needs text."
            else:
                message = "A Thread needs at least one part."
        elif loc[:1] == ("question",):
            message = "The poll needs a question."
        elif loc[:1] == ("options",):
            if "empty values" in str(error.get("msg", "")):
                message = "Each choice needs text."
            else:
                message = _choice_count_message(platform)
        elif loc[:1] == ("duration_minutes",):
            message = "The poll needs a duration."
        else:
            message = "This post could not be saved. Check each field."
        if message not in messages:
            messages.append(message)
    return messages or ["This post could not be saved. Check each field."]


def _with_default_duration(platform: str, post_format: str, content):
    """A Poll with no duration (missing, None or 0) gets the platform's default."""
    if post_format != PostFormat.poll.value or not isinstance(content, dict):
        return content
    duration = content.get("duration_minutes")
    if duration is None or (isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration == 0):
        return {**content, "duration_minutes": poll_limits(platform).default_duration}
    return content


def _content_messages(platform: str, post_format: str, content: dict) -> list[str]:
    """The platform limit messages, with a Poll's choice count worded for the card."""
    messages = validate_post(platform, post_format, content)
    if post_format != PostFormat.poll.value:
        return messages
    rules = poll_limits(platform)
    count = len(content.get("options") or []) if isinstance(content, dict) else 0
    if rules.min_options <= count <= rules.max_options:
        return messages
    count_suffix = f"needs between {rules.min_options} and {rules.max_options} options."
    return [_choice_count_message(platform)] + [m for m in messages if not m.endswith(count_suffix)]


async def _leg_drafting_job_id(db: AsyncSession, campaign_id: uuid.UUID, row) -> Optional[uuid.UUID]:
    """The format_generation job that will still draft THIS leg, if any.

    The Campaign's one format job drafts every empty Thread, Poll and Document
    leg, picking its legs when it starts. So a job counts only while this leg
    is empty, and an already running job counts only when this leg had its
    format before the job started. The worker writes only into a leg that is
    still empty (``update_campaign_post_content_if_empty``), so a save never
    loses to a late draft either way.
    """
    if row is None or _value(row.post_format) not in WRITABLE_FORMATS or row.content:
        return None
    job = await get_active_format_generation_job(db, campaign_id)
    if job is None:
        return None
    started = getattr(job, "started_at", None)
    if getattr(job, "status", None) == "in_progress" and started is not None:
        changed = getattr(row, "updated_at", None) or getattr(row, "created_at", None)
        try:
            if changed is not None and changed > started:
                return None
        except TypeError:
            pass
    return job.id


@router.put(
    "/{campaign_id}/post-formats/{platform}/content",
    response_model=CampaignPostFormatState,
)
async def set_post_content(
    campaign_id: uuid.UUID,
    platform: str,
    body: SetPostContentRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatState:
    """Save Thread or Poll content the user wrote.

    The body's ``content`` is the format's stored shape: Thread
    ``{posts: [{text}]}``, Poll ``{question, options, duration_minutes}``.
    409 when published, while a publish is in flight, or while the format is
    still being drafted; 422 with plain messages when the content does not
    pass the content schema or the platform limits.
    """
    campaign = await _owned_campaign(campaign_id, current_user, db)
    options, _names = await _connected_social_options(db, campaign, platform)
    # The same lock and publish-run check as the inclusion route: a save that
    # lands while the Campaign publishes could change what goes out.
    campaign = await _lock_campaign(db, campaign)
    _require_editable(campaign, "This post cannot change while the Campaign is in this state.")

    legs = [p for p in await list_campaign_posts_for_campaign(db, campaign_id) if p.platform == platform]
    row = pick_active_campaign_post(legs) if legs else None
    active = _value(row.post_format) if row is not None else PostFormat.feed.value
    if row is None or active not in WRITABLE_FORMATS:
        raise HTTPException(
            status_code=422,
            detail=_error("FORMAT_NOT_WRITABLE", "Only a Thread or a Poll is saved here."),
        )
    if _format_is_locked(row.status):
        raise HTTPException(
            status_code=409,
            detail=_error("POST_PUBLISHED", "This post is published and cannot change."),
        )
    # One leg or a list both work (leg_guard); the attempt marker is not
    # checked here, as in the media routes: it only guards a format switch.
    refuse_if_leg_in_flight([row])
    await _refuse_while_publish_runs(db, campaign_id, _POST_PUBLISHING_MESSAGE)
    if await _leg_drafting_job_id(db, campaign_id, row) is not None:
        raise HTTPException(
            status_code=409,
            detail=_error("POST_DRAFTING", "This post is still being written. Try again when it is ready."),
        )

    submitted = _with_default_duration(platform, active, body.content)
    try:
        content = validate_content(PostFormat(active), submitted)
    except ValidationError as exc:
        messages = _shape_messages(platform, active, exc)
        raise HTTPException(
            status_code=422,
            detail=_error("POST_CONTENT_INVALID", " ".join(messages), {"messages": messages}),
        )
    messages = _content_messages(platform, active, content)
    if messages:
        raise HTTPException(
            status_code=422,
            detail=_error("POST_CONTENT_INVALID", " ".join(messages), {"messages": messages}),
        )

    changed = content != row.content
    try:
        row.content = content
        db.add(row)
        if changed:
            # Story 34-24 (D5): new Thread or Poll content is a content edit.
            return_to_review(db, campaign)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(row)
    return await _state(db, campaign, platform, options, row)
