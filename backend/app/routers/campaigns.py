import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Annotated, Optional

import nh3
from bs4 import BeautifulSoup
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.dependencies import get_current_user
from app.core.html_sanitize import is_allowed_image_src
from app.core.safe_fetch import is_storage_media_url
from app.db.connection import get_session
from app.db.repositories.campaigns import create_campaign, get_campaign
from app.db.repositories.clients import get_client
from app.db.repositories.jobs import (
    COUNTED_KEY,
    create_job,
    get_active_format_generation_job,
    get_last_publish_results,
    get_publish_job_for_campaign,
    get_published_platforms_for_campaigns,
    note_on_job,
    publishes_with_blog,
    waiting_runs,
)
from app.db.repositories.campaign_posts import (
    list_campaign_posts_for_campaign,
    pick_active_campaign_post,
    set_post_format,
)
from app.db.repositories.media_items import ensure_media_item_for_url, get_media_items_by_ids, lock_campaign_media
from app.db.repositories.models import Article, Campaign, CampaignPostStatus, Client, Job, PostFormat, Roadmap, RoadmapStatus, UnscheduledReason, utcnow
from app.db.repositories.platform_connections import get_connections_for_client
from app.schemas.content_schemas import validate_content
from app.schemas.campaign import (
    CampaignCreate,
    CampaignCreateResponse,
    CampaignDetailResponse,
    CampaignListItem,
    CampaignListResponse,
    CampaignPatch,
    CampaignPostFormatsResponse,
    CampaignPostFormatState,
    CampaignResponse,
    DocumentRenderInfo,
    FormatLimits,
    MediaLimits,
    PollLimitsInfo,
    PostValidation,
    RegenerateDocumentRequest,
    SetPostFormatRequest,
    VideoLimits,
)
from app.services import image as image_service
from app.services import campaign_list, running_work
from app.services.campaign_title import campaign_list_title
from app.db.repositories.dashboard import WRITING_JOB_STATUSES
from app.services.video_constraints import video_limits_payload
from app.services.video_cover import cover_left_out, cover_ref
from app.services.video_publish import leg_publish_in_flight, publish_activity
from app.routers.leg_guard import platform_legs, refuse_if_leg_in_flight
from app.routers.plan_post_guard import (
    plan_not_editable,
    refuse_if_format_outside_plan,
    refuse_if_plan_post_locked,
)
from app.services.document_pdf import content_fingerprint
from app.services.document_render import (
    RENDER_FAILED,
    RENDER_FAILED_MESSAGE,
    RENDER_INTERRUPTED_MESSAGE,
    RENDER_PENDING,
    RENDER_READY,
    DOCUMENT_PDF_STALE_MESSAGE,
    DOCUMENT_PUBLISH_IN_FLIGHT_MESSAGE,
    document_post_recorded,
    document_publish_in_flight,
    document_publish_blocker,
    drop_document_items,
    lock_document_leg,
    mark_render_pending,
    needs_render,
    render_state,
    with_render_state,
)
from app.services.platform_limits import (
    DOCUMENT_SLIDE_RANGE,
    media_count_range,
    poll_limits,
    media_text_note,
    media_text_supported,
    slide_caption_hint,
    slide_caption_limit,
)
from app.services.post_formats import (
    available_formats,
    excluded_platforms,
    has_feed_format,
    is_platform_included,
    format_display_name,
    is_format_publishable,
    is_format_valid,
    is_media_selection_format,
    is_single_video_format,
    selection_media_types,
    platform_display_name,
    takes_cover,
)
from app.services.articles import blog_follows_posts
from app.services.campaign_review import (
    drop_blog_schedule,
    drop_schedule,
    lock_status,
    resume_schedule,
    return_to_review,
)
from app.services.campaign_schedule import (
    blog_written,
    is_unsettled,
    merge_results,
    platforms_of,
    publishing_platforms,
    results_of,
    results_of_schedule,
    schedule_key,
    unregister,
    write_blog,
)
from app.services.confirm_live import unknown_result_platforms, unknown_results_by_campaign
from app.services.publish_results import (
    INTERRUPTED_RESULT,
    NEVER_BEGAN,
    OUTCOME_UNKNOWN_RESULT,
    is_failed_result,
    job_failure_message,
    publish_result_message,
    request_began,
)
from app.services.pre_publish_validation import (
    THREAD_MAX_POSTS,
    FeedPost,
    feed_over_limit_message,
    feed_post,
    leg_video_title,
    media_file_violations,
    media_file_warnings,
    ordered_messages,
    selected_item_is_video,
    short_post_messages,
    validate_post,
    video_selection_violations,
)
from app.services import youtube_publish, youtube_short

_logger = logging.getLogger(__name__)
from app.services.publishing import resolve_platform_text
from app.services.subscription_service import check_campaign_limit, check_trial_not_expired
from app.workers.generate import run_format_generation, run_generation
from app.workers.clip_copy import run_clip_copy_generation
from app.services.clipping import clip_copy


_ALLOWED_HTML_TAGS = {"h1", "h2", "h3", "h4", "p", "ul", "ol", "li", "strong", "em", "a", "br", "blockquote", "code", "pre", "img", "figure", "figcaption"}
_ALLOWED_HTML_ATTRS: dict[str, set[str]] = {"a": {"href", "title", "rel", "target"}, "img": {"src", "alt", "width", "height"}}
_ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}
_PATCHABLE_FIELDS = frozenset({
    "blog_html", "x_post", "linkedin_post", "facebook_post", "instagram_caption", "threads_post",
})
# The leg each editable post text feeds (Epic 29 retro FN-3 in-flight guard).
_BLOG_DESTINATION_PLATFORMS = ("wordpress", "wordpress-com", "webflow")
# Story 34-24: the same editable set as the media, content and inclusion
# routes, so autosave works on Failed and Partly published Campaigns.
_TEXT_EDITABLE_STATUSES = frozenset({"pending_approval", "approved", "failed", "partially_published"})
# Every destination the blog (``blog_html`` and its title) is published to.
_BLOG_PUBLISHED_PLATFORMS = frozenset({"wordpress", "wordpress-com", "webflow", "github_pages"})
_SUCCESS_RESULTS = frozenset({"success", "success_text_only", "already_published"})
_TEXT_FIELD_PLATFORMS = {
    "x_post": "x",
    "linkedin_post": "linkedin",
    "facebook_post": "facebook_page",
    "instagram_caption": "instagram",
    "threads_post": "threads",
}


def _nh3_attribute_filter(tag: str, attr: str, value: str) -> Optional[str]:
    """Filter img src to own-bucket URLs only; restrict target to _blank only."""
    if tag == "img" and attr == "src":
        return value if is_allowed_image_src(value) else None
    if tag == "a" and attr == "target":
        return value if value == "_blank" else None
    return value


def _retitle_blog_html(html: str, title: str) -> str:
    """Replace the text of the first H1 with ``title`` (escaped), or insert one."""
    soup = BeautifulSoup(html or "", "html.parser")
    h1 = soup.find("h1")
    if h1 is None:
        h1 = soup.new_tag("h1")
        soup.insert(0, h1)
    h1.clear()
    h1.append(title)  # a NavigableString: BeautifulSoup escapes it on output
    return str(soup)


def _sanitize_blog_html(html: str) -> str:
    """Sanitize blog HTML through nh3, then remove any <img> left without a src."""
    cleaned = nh3.clean(
        html,
        tags=_ALLOWED_HTML_TAGS,
        attributes=_ALLOWED_HTML_ATTRS,
        attribute_filter=_nh3_attribute_filter,
        url_schemes=_ALLOWED_URL_SCHEMES,
        link_rel=None,
    )
    # Post-pass: nh3 strips a disallowed src attribute but leaves the tag; remove empty-src imgs
    soup = BeautifulSoup(cleaned, "html.parser")
    for img in soup.find_all("img"):
        if not img.get("src"):
            img.decompose()
    return str(soup)


class ImageRegenerateResponse(BaseModel):
    image_url: str
    image_alt: str
    image_regen_count: int
    # Story 34-24: the Campaign status after the change (a new image sends an
    # Approved Campaign back to Needs review).
    campaign_status: Optional[str] = None


class CampaignImagePatchResponse(BaseModel):
    image_url: Optional[str] = None
    image_alt: Optional[str] = None
    # Story 34-24: the Campaign status after the change.
    campaign_status: Optional[str] = None


class CampaignImagePatch(BaseModel):
    image_url: Optional[str] = None
    image_alt: Optional[str] = Field(None, max_length=500)

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        # Only our own stored media (uploaded or generated) may become the
        # campaign image: the server fetches it when publishing (FN-1).
        if not is_storage_media_url(v):
            raise ValueError("image_url must be an image uploaded to or generated by PersonPress.")
        return v


class RevoiceResponse(BaseModel):
    new_campaign_id: uuid.UUID
    job_id: uuid.UUID


class ApproveResponse(BaseModel):
    id: uuid.UUID
    status: str
    client_id: uuid.UUID
    # The platforms whose time passed while the Campaign waited for review (Story 36-6a). Their
    # posts did not go out and have no time any more.
    dropped_platforms: list[str] = Field(default_factory=list)


class RejectRequest(BaseModel):
    reason: Optional[str] = None


class RejectResponse(BaseModel):
    id: uuid.UUID
    status: str
    rejection_reason: Optional[str]


router = APIRouter(prefix="/campaigns", tags=["campaigns"])

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "CAMPAIGN_NOT_FOUND", "message": "Campaign not found.", "detail": {}}}
_CLIP_COPY_RUNNING = {
    "error": {
        "code": "CLIP_COPY_RUNNING",
        "message": "The post text is still being written. Approve once it is ready.",
        "detail": {},
    }
}
_CLIP_CAMPAIGN_NO_REGENERATE = {
    "error": {
        "code": "CLIP_CAMPAIGN_USE_RETRY",
        "message": "This Campaign was made from a clip. Use Write the post text, or make a new Campaign from the clip.",
        "detail": {},
    }
}
# Batch 10: a Campaign made with "Post my media" shares the clip copy job and its guards.
_MEDIA_CAMPAIGN_NO_REGENERATE = {
    "error": {
        "code": "MEDIA_CAMPAIGN_USE_RETRY",
        "message": "This Campaign was made from your media. Use Write the post text, or start again with Post my media.",
        "detail": {},
    }
}


def _copy_job_refusal(campaign) -> dict:
    """The regenerate and revoice refusal for a clip or media Campaign."""
    return _MEDIA_CAMPAIGN_NO_REGENERATE if clip_copy.is_media_campaign(campaign) else _CLIP_CAMPAIGN_NO_REGENERATE


@router.post("", response_model=CampaignCreateResponse, status_code=202)
async def create_new_campaign(
    body: CampaignCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignCreateResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, body.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail={"error": {"code": "CLIENT_NOT_FOUND", "message": "Client not found.", "detail": {}}})

    await check_trial_not_expired(user_id, db, "create campaigns")
    await check_campaign_limit(db, user_id)

    campaign = await create_campaign(
        db,
        body.client_id,
        body.brain_dump,
        target_keyword=body.target_keyword,
        target_audience=body.target_audience,
        secondary_keywords=body.secondary_keywords,
        campaign_type=body.campaign_type,
        skip_image=body.skip_image,
        target_word_count=body.target_word_count,
        article_template=body.article_template,
        generation_mode=body.generation_mode,
    )
    job = await create_job(db, job_type="generation", status="pending", campaign_id=campaign.id)
    note_on_job(job, COUNTED_KEY, True)

    await db.commit()

    running_work.note_started(running_work.GENERATION, campaign.id, job.id)
    background_tasks.add_task(run_generation, job.id)

    return CampaignCreateResponse(campaign_id=campaign.id, job_id=job.id)


@router.post("/{campaign_id}/clip-copy", response_model=CampaignCreateResponse, status_code=202)
async def retry_clip_copy(
    campaign_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignCreateResponse:
    """Draft (again) the post text of a Campaign made from a clip (Story 31.10) or from media (batch 10).

    Joins the copy job already running; otherwise starts one. The job only fills
    text that is still empty, so nothing the user wrote is replaced.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)
    campaign = await get_campaign(db, campaign_id)
    if not campaign or not clip_copy.is_copy_job_campaign(campaign):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    status = campaign.status.value if hasattr(campaign.status, "value") else campaign.status
    if status not in ("pending_approval", "approved", "failed"):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "CAMPAIGN_NOT_EDITABLE", "message": "This campaign can no longer change.", "detail": {}}},
        )
    if all(getattr(campaign, f, None) for f in clip_copy.chosen_text_columns(campaign).values()):
        raise HTTPException(
            status_code=409,
            detail={"error": {"code": "NOTHING_TO_DRAFT", "message": "Every post already has text.", "detail": {}}},
        )
    await check_trial_not_expired(user_id, db, "generate content")
    job, created = await clip_copy.ensure_copy_job(db, campaign)
    if created:
        background_tasks.add_task(run_clip_copy_generation, job.id)
    return CampaignCreateResponse(campaign_id=campaign.id, job_id=job.id)


@router.get("", response_model=CampaignListResponse)
async def list_campaigns(
    client_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[str | None, Query(max_length=300)] = None,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
    platform: Annotated[str | None, Query(max_length=200)] = None,
    post_format: Annotated[str | None, Query(max_length=200)] = None,
    source: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignListResponse:
    """The owner's Campaigns, newest first, with the Content list and Calendar filters (Story 34-25).

    Filters are optional and combine with AND; a comma list ORs within
    itself. ``status`` takes the display keys (``needs_review``, ``approved``,
    ``scheduled``, ``published``, ``partially_published``, ``failed``,
    ``rejected``, ``writing``) or stored statuses, and ``may_be_live``: a post
    has an unknown result and waits for the person's answer, or one failed while
    others still wait. ``from`` (inclusive)
    and ``to`` (exclusive) keep Campaigns with a post published or scheduled in
    that range, or sent in it with an unknown result.
    """
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    query = (
        select(Campaign)
        .join(Client, Campaign.client_id == Client.id)
        .where(Client.user_id == user_id)
    )
    if client_id:
        client = await get_client(db, client_id)
        if not client or client.user_id != user_id:
            raise HTTPException(status_code=403, detail={"error": {"code": "FORBIDDEN", "message": "Access denied.", "detail": {}}})
        query = query.where(Campaign.client_id == client_id)
    unknown = {}
    if campaign_list.needs_unknown_results(status, from_, to):
        unknown = await campaign_list.load_unknown_results(db, user_id, client_id)
    try:
        conditions = campaign_list.list_filter_conditions(
            unknown=unknown,
            status=status,
            platform=platform,
            post_format=post_format,
            source=source,
            q=q,
            start=from_,
            end=to,
        )
    except campaign_list.ListFilterError as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "INVALID_FILTER", "message": str(exc), "detail": {}}},
        )
    if conditions:
        query = query.where(*conditions)

    count_result = await db.execute(select(func.count()).select_from(query.subquery()))
    total = count_result.scalar_one()

    # created_at alone ties for Campaigns made together (Plan My Week); the id
    # keeps every page stable.
    ordered_query = query.order_by(Campaign.created_at.desc(), Campaign.id.desc())
    result = await db.execute(
        ordered_query
             .offset((page - 1) * per_page)
             .limit(per_page)
    )
    campaigns = result.scalars().all()

    return CampaignListResponse(
        items=await build_campaign_responses(db, campaigns, with_list_details=True),
        total=total,
    )


async def build_campaign_responses(
    db: AsyncSession, campaigns, *, with_list_details: bool = False
) -> list[CampaignListItem]:
    """List-shaped responses for ``campaigns``, in the order given.

    Client names, published platforms and the latest generation job status are
    read in bulk (three queries whatever the number of Campaigns). Shared by
    GET /campaigns and GET /clients/{id}/dashboard. ``with_list_details``
    (GET /campaigns only) adds the title, source, first publish time, posts
    and thumbnail (``campaign_list.load_list_details``), the platforms with
    an unknown result and those that failed, and reports an open clip-copy job as the writing status.
    """
    client_ids = list({c.client_id for c in campaigns})
    client_name_map: dict[uuid.UUID, str] = {}
    if client_ids:
        name_rows = await db.execute(
            select(Client.id, Client.name).where(Client.id.in_(client_ids))
        )
        client_name_map = {row.id: row.name for row in name_rows.all()}

    campaign_ids = [c.id for c in campaigns]
    pub_map = await get_published_platforms_for_campaigns(db, campaign_ids)
    gen_job_map: dict[uuid.UUID, str] = {}
    if campaign_ids:
        gen_job_rows = await db.execute(
            select(Job.campaign_id, Job.status)
            .where(
                Job.campaign_id.in_(campaign_ids),
                Job.job_type == "generation",
            )
            .order_by(Job.campaign_id, Job.created_at.desc(), Job.id.desc())
        )
        seen: set[uuid.UUID] = set()
        for row in gen_job_rows.all():
            if row.campaign_id not in seen:
                gen_job_map[row.campaign_id] = row.status
                seen.add(row.campaign_id)

    details = await campaign_list.load_list_details(db, campaigns) if with_list_details else {}
    unknown = await unknown_results_by_campaign(db, campaign_ids) if with_list_details else {}

    responses: list[CampaignListItem] = []
    for c in campaigns:
        gen_status = gen_job_map.get(c.id)
        extra: dict = {}
        if with_list_details:
            sent = unknown.get(c.id, {})
            extra = {
                "title": campaign_list_title(c),
                "source": campaign_list.campaign_source(c),
                "unknown_result_platforms": sorted(sent),
            }
            row_details = details.get(c.id)
            if row_details is not None:
                # A clip-copy job drafting the text reads as Writing, like generation.
                if row_details.copy_job_status and gen_status not in WRITING_JOB_STATUSES:
                    gen_status = row_details.copy_job_status
                extra.update(
                    published_at=row_details.published_at,
                    # When a post without an answer was sent: not a publish time.
                    posts=[
                        {**post, "sent_at": sent[post["platform"]]}
                        if post["platform"] in sent and post["status"] != "published" else post
                        for post in row_details.posts
                    ],
                    failed_platforms=_without_known(row_details.failed_platforms, sent, pub_map.get(c.id, set())),
                    publish_failure_reason=row_details.publish_failure_reason,
                    thumbnail=row_details.thumbnail,
                    article_id=row_details.article_id,
                    article_status=row_details.article_status,
                    article_scheduled_at=row_details.article_scheduled_at,
                )
        responses.append(
            CampaignListItem.model_validate({
                **c.__dict__,
                "client_name": client_name_map.get(c.client_id),
                "generation_job_status": gen_status,
                "published_platforms": sorted(pub_map.get(c.id, set())),
                **extra,
            })
        )
    return responses


async def _with_blog(db: AsyncSession, campaign: Campaign, waiting: list) -> Optional[bool]:
    """Whether the next scheduled post puts the Campaign's Blog live, None when no post waits (Story 36-6a)."""
    if not waiting:
        return None
    return (
        publishes_with_blog(waiting[0])
        and await blog_follows_posts(db, campaign)
        and not await blog_written(db, campaign.id, schedule_key(waiting[0]))
    )


def _schedule_runs(campaign: Campaign, waiting: list) -> list[dict]:
    """The Campaign's waiting runs, the next one first (Story 36-6a).

    ``platforms`` without those removed from the Campaign: [] means every connected
    one, None that nobody knows (the page shows the time only).
    """
    return [
        {
            "scheduled_at": job.scheduled_at or campaign.scheduled_at,
            "platforms": _without_excluded(platforms_of(job), campaign),
        }
        for job in waiting
        if job.scheduled_at or campaign.scheduled_at
    ]


def _scheduled_platforms(runs: list[dict]) -> Optional[list[str]]:
    """The platforms of all waiting runs together, in the same words as one run's list."""
    lists = [run["platforms"] for run in runs]
    if not lists or None in lists:
        return None
    return [] if [] in lists else list(dict.fromkeys(p for platforms in lists for p in platforms))


def _without_excluded(platforms: Optional[list[str]], campaign) -> Optional[list[str]]:
    """A stored platform list without the platforms removed from the Campaign (Story 34-20).

    ``[]`` means "every connected platform", so a named list is never turned
    into ``[]``: when every platform it names was removed the answer is None,
    which the page reads as "show the date only". The inclusion route refuses
    a removal that would empty a pending schedule, so this is a safety net.
    """
    if not platforms:
        return platforms
    excluded = excluded_platforms(campaign)
    kept = [p for p in platforms if p not in excluded]
    return kept or None


@router.get("/{campaign_id}", response_model=CampaignDetailResponse)
async def get_campaign_by_id(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignDetailResponse:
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

    publish_job = await get_publish_job_for_campaign(db, campaign_id)

    article_result = await db.execute(
        select(
            Article.id, Article.slug, Article.status, Article.scheduled_at, Article.unscheduled_reason
        ).where(Article.campaign_id == campaign_id)
    )
    article_row = article_result.first()

    pub_map = await get_published_platforms_for_campaigns(db, [campaign_id])
    waiting = await waiting_runs(db, campaign_id)
    runs = _schedule_runs(campaign, waiting)
    unknown = await unknown_result_platforms(db, campaign_id)
    # Nothing has failed while the first publish is still ahead.
    results = await last_publish_results(db, campaign_id) if publish_job is not None else {}
    failed = {platform for platform, result in results.items() if is_failed_result(result)}

    return CampaignDetailResponse.model_validate(
        {
            **campaign.__dict__,
            "publish_job": publish_job,
            "article_id": article_row[0] if article_row else None,
            "article_slug": article_row[1] if article_row else None,
            "article_status": article_row[2] if article_row else None,
            "article_scheduled_at": article_row[3] if article_row else None,
            "article_unscheduled_reason": article_row[4] if article_row else None,
            "published_platforms": sorted(pub_map.get(campaign_id, set())),
            "scheduled_platforms": _scheduled_platforms(runs),
            "schedule_runs": runs,
            "with_blog": await _with_blog(db, campaign, waiting),
            "publishing_platforms": publishing_platforms(publish_job, campaign),
            "publish_failure_reason": _job_failure_reason(publish_job),
            "unknown_result_platforms": unknown,
            "failed_platforms": _without_known(
                failed - {"general", "error"} - set(excluded_platforms(campaign)), unknown, pub_map.get(campaign_id, set())
            ),
        }
    )


def _without_known(failed, unknown, published) -> list[str]:
    """The failed platforms without those that may be live or are out."""
    return sorted(set(failed) - set(unknown) - set(published))


def _job_failure_reason(job) -> Optional[str]:
    """The plain reason the last publish failed as a whole (its ``general`` or ``error`` result)."""
    raw = getattr(job, "error_details", None) if job is not None else None
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return job_failure_message(json.loads(raw))
    except ValueError:
        return None


async def _published_blog_destinations(db: AsyncSession, campaign_id: uuid.UUID, posts) -> set[str]:
    """The blog destinations this Campaign's blog is already published on.

    A published leg, a success on any publish job (a partial publish leaves
    its job failed), or a finished GitHub publish (a pull request or a commit).
    """
    published = {
        leg.platform for leg in posts or []
        if getattr(leg, "platform", None) in _BLOG_PUBLISHED_PLATFORMS and _format_is_locked(leg.status)
    }
    jobs = (
        await db.execute(
            select(Job).where(
                Job.campaign_id == campaign_id,
                Job.job_type.in_(["publish", "scheduled_publish", "github_publish"]),
            )
        )
    ).scalars().all()
    for job in jobs if isinstance(jobs, (list, tuple)) else []:
        if not isinstance(job, Job):
            continue
        if job.job_type == "github_publish":
            if job.status == "complete":
                published.add("github_pages")
            continue
        try:
            results = json.loads(job.error_details or "{}")
        except ValueError:
            continue
        if isinstance(results, dict):
            published.update(
                platform for platform, result in results.items()
                if platform in _BLOG_PUBLISHED_PLATFORMS and result in _SUCCESS_RESULTS
            )
    return published


@router.patch("/{campaign_id}", response_model=CampaignResponse)
async def patch_campaign(
    campaign_id: uuid.UUID,
    body: CampaignPatch,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignResponse:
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

    if campaign.status not in _TEXT_EDITABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_STATUS_FOR_EDIT", "message": "This Campaign's content cannot change in its current state.", "detail": {}}},
        )

    patch_data = {k: v for k, v in body.model_dump(exclude_none=True).items() if k in _PATCHABLE_FIELDS}
    if body.blog_title is not None:
        title = body.blog_title.strip()
        if not title:
            raise HTTPException(
                status_code=422,
                detail={"error": {"code": "BLOG_TITLE_REQUIRED", "message": "Enter a title.", "detail": {}}},
            )
        # A blog_html sent in the same request is applied first, then the title.
        base_html = patch_data.get("blog_html", campaign.blog_html)
        if not base_html:
            raise HTTPException(
                status_code=422,
                detail={"error": {"code": "NO_BLOG_POST", "message": "This post has no blog to title.", "detail": {}}},
            )
        patch_data["blog_html"] = _retitle_blog_html(base_html, title)
    edited_platforms = {_TEXT_FIELD_PLATFORMS[k] for k in patch_data if k in _TEXT_FIELD_PLATFORMS}
    if "blog_html" in patch_data:
        # The blog (and so its title) feeds every blog destination leg.
        edited_platforms.update(_BLOG_DESTINATION_PLATFORMS)
    posts: list = []
    if edited_platforms:
        # Epic 29 retro FN-3: the post text is part of a publish in flight
        # (an X or LinkedIn video upload); changing it now would post a text
        # the publish did not start with. Wait for the result first.
        posts = await list_campaign_posts_for_campaign(db, campaign_id)
        for edited in sorted(edited_platforms):
            refuse_if_leg_in_flight(platform_legs(posts, edited))
    if "blog_html" in patch_data:
        sanitized = _sanitize_blog_html(patch_data["blog_html"])
        patch_data["blog_html"] = sanitized or None

    # Only the columns whose value really changes are written, so a save of
    # the same text is a no-op (no write, no return to review).
    changed = {key: value for key, value in patch_data.items() if getattr(campaign, key, None) != value}
    # A Failed or Partly published Campaign stays editable (autosave), but a
    # post that already went out keeps its text.
    for key in sorted(changed):
        platform = _TEXT_FIELD_PLATFORMS.get(key)
        if platform and any(
            _format_is_locked(leg.status) for leg in platform_legs(posts, platform)
        ):
            raise HTTPException(
                status_code=409,
                detail={"error": {
                    "code": "POST_PUBLISHED",
                    "message": f"The {platform_display_name(platform)} post is published, so its text cannot change.",
                    "detail": {},
                }},
            )
    if "blog_html" in changed:
        # The blog (and its title) already went out to a blog destination.
        published_blog = await _published_blog_destinations(db, campaign_id, posts)
        if published_blog:
            names = " and ".join(platform_display_name(p) for p in sorted(published_blog))
            raise HTTPException(
                status_code=409,
                detail={"error": {
                    "code": "POST_PUBLISHED",
                    "message": f"The blog is published on {names}, so it cannot change.",
                    "detail": {},
                }},
            )
    for key, value in changed.items():
        setattr(campaign, key, value)

    if changed:
        # Story 34-24 (D5): a content edit sends an Approved Campaign back to
        # Needs review in the same transaction; its schedule stays.
        return_to_review(db, campaign)
        db.add(campaign)
        await db.commit()
        await db.refresh(campaign)

    return CampaignResponse.model_validate(campaign)


@router.patch("/{campaign_id}/image", response_model=CampaignImagePatchResponse)
async def patch_campaign_image(
    campaign_id: uuid.UUID,
    body: CampaignImagePatch,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignImagePatchResponse:
    """Update campaign image_url and/or image_alt — unrestricted by campaign status."""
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

    if body.image_url is None and body.image_alt is None:
        return CampaignImagePatchResponse(
            image_url=campaign.image_url, image_alt=campaign.image_alt, campaign_status=_status_text(campaign),
        )

    changed = (body.image_url is not None and body.image_url != campaign.image_url) or (
        body.image_alt is not None and body.image_alt != campaign.image_alt
    )
    if changed:
        # Story 34-24 (D5): the featured image is part of the posts.
        return_to_review(db, campaign)
    if body.image_url is not None:
        campaign.image_url = body.image_url
    if body.image_alt is not None:
        campaign.image_alt = body.image_alt

    db.add(campaign)
    # Keep the legacy image in the Campaign media pool (Story 28.2): a new
    # image_url is appended once, idempotently, in the same transaction.
    if body.image_url is not None:
        await ensure_media_item_for_url(
            db,
            campaign_id=campaign.id,
            client_id=campaign.client_id,
            url=body.image_url,
            alt=campaign.image_alt,
        )
    await db.commit()
    await db.refresh(campaign)

    return CampaignImagePatchResponse(
        image_url=campaign.image_url, image_alt=campaign.image_alt, campaign_status=_status_text(campaign),
    )


@router.post("/{campaign_id}/image/regenerate", response_model=ImageRegenerateResponse)
async def regenerate_campaign_image(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ImageRegenerateResponse:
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

    await check_trial_not_expired(user_id, db, "generate content")

    new_url, image_alt, regen_count = await image_service.regenerate_image(campaign_id, user_id, db)
    # Story 34-24 (D5): a new featured image is a content edit.
    if return_to_review(db, campaign):
        await db.commit()
    return ImageRegenerateResponse(
        image_url=new_url, image_alt=image_alt, image_regen_count=regen_count,
        campaign_status=_status_text(campaign),
    )


def _status_text(campaign) -> Optional[str]:
    """The Campaign status as text, or None for a value that is not one."""
    status = getattr(campaign, "status", None)
    status = status.value if hasattr(status, "value") else status
    return status if isinstance(status, str) else None


_INVALID_TRANSITION = {"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Campaign can only be approved from pending_approval status.", "detail": {}}}
_INVALID_RESTORE = {"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Only a removed post can be restored.", "detail": {}}}
_INVALID_RESTORE_NOT_PLAN = {"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Only a post of a plan can be restored.", "detail": {}}}


def _plan_not_editable(roadmap_status: str, campaign_status: Optional[str] = None) -> dict:
    """409 detail for a plan post that can no longer be removed or restored
    (the one ``PLAN_NOT_EDITABLE`` body, batch 13)."""
    return plan_not_editable(roadmap_status, campaign_status)


@router.post("/{campaign_id}/approve", response_model=ApproveResponse)
async def approve_campaign(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> ApproveResponse:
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

    if clip_copy.is_copy_job_campaign(campaign) and await clip_copy.active_copy_job(db, campaign.id) is not None:
        # Story 31.10 (and batch 10 media): approve after the post text is drafted (or failed).
        raise HTTPException(status_code=409, detail=_CLIP_COPY_RUNNING)

    # No run can start, and nobody else can decide, before the commit.
    await lock_status(db, campaign)
    if campaign.status != "pending_approval":
        raise HTTPException(status_code=400, detail=_INVALID_TRANSITION)

    # Batch 12 s37: approving leads to publishing, so a blocked plan cannot approve.
    await check_trial_not_expired(user_id, db, "approve Campaigns")

    campaign.status = "approved"
    campaign.rejection_reason = None
    db.add(campaign)
    # Story 34-24: a time that passed while the Campaign waited for review (the
    # run held). Approving now must not publish late, so that run is dropped.
    # The ones before their time stay and fire as planned.
    resumed = await resume_schedule(db, campaign)
    await db.commit()
    unregister(resumed.trigger_ids)
    if resumed.closed.blog_follows:
        await write_blog(db, campaign_id, resumed.closed.job_id, resumed.closed.with_blog)
    await db.refresh(campaign)

    return ApproveResponse(
        id=campaign.id, status=campaign.status, client_id=campaign.client_id,
        dropped_platforms=resumed.dropped_platforms,
    )


@router.post("/{campaign_id}/reject", response_model=RejectResponse)
async def reject_campaign(
    campaign_id: uuid.UUID,
    body: RejectRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RejectResponse:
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

    await _refuse_if_plan_not_editable(db, campaign)

    await lock_status(db, campaign)
    if campaign.status != "pending_approval":
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Campaign can only be rejected from pending_approval status.", "detail": {}}},
        )

    campaign.status = "rejected"
    campaign.updated_at = utcnow()
    stripped_reason = body.reason.strip() if body.reason else None
    campaign.rejection_reason = stripped_reason if stripped_reason else None
    # Story 34-24: a Campaign edited after scheduling keeps its schedule while
    # it waits for review; rejecting it cancels all its runs, also one whose
    # Campaign has lost its time.
    db.add(campaign)
    dropped = await drop_schedule(db, campaign)
    await drop_blog_schedule(db, campaign.id, UnscheduledReason.campaign_rejected)
    await db.commit()
    unregister(dropped)
    await db.refresh(campaign)

    return RejectResponse(id=campaign.id, status=campaign.status, rejection_reason=campaign.rejection_reason)


class RestoreResponse(BaseModel):
    id: uuid.UUID
    status: str


async def _refuse_if_plan_not_editable(db: AsyncSession, campaign: Campaign) -> None:
    """A Plan My Week post can only be removed or restored while its plan is
    ready: once the plan is scheduled (or still generating) its posts are fixed.

    The plan row is locked until the caller commits, so a concurrent approve
    (a conditional UPDATE of the same row) waits and then sees the new post
    status. A post whose plan row is gone is treated as a plain post.
    """
    if campaign.roadmap_id is None:
        return
    roadmap = (
        await db.execute(
            select(Roadmap)
            .where(Roadmap.id == campaign.roadmap_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().first()
    if roadmap is None:
        return
    status = roadmap.status.value if hasattr(roadmap.status, "value") else str(roadmap.status)
    if status != RoadmapStatus.ready.value:
        # A plan still writing (or that failed) explains itself; once it is
        # scheduled, the post's own state does (removed, or scheduled).
        post_status = _status_text(campaign) if status == RoadmapStatus.approved.value else None
        raise HTTPException(status_code=409, detail=_plan_not_editable(status, post_status))


@router.post("/{campaign_id}/restore", response_model=RestoreResponse)
async def restore_campaign(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RestoreResponse:
    """Undo a reject: the post goes back to pending approval (Plan My Week)."""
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

    if campaign.roadmap_id is None:
        raise HTTPException(status_code=400, detail=_INVALID_RESTORE_NOT_PLAN)

    await _refuse_if_plan_not_editable(db, campaign)

    if campaign.status != "rejected":
        raise HTTPException(status_code=400, detail=_INVALID_RESTORE)

    campaign.status = "pending_approval"
    campaign.rejection_reason = None
    campaign.updated_at = utcnow()
    db.add(campaign)
    await db.commit()
    await db.refresh(campaign)

    return RestoreResponse(id=campaign.id, status=campaign.status)


@router.post("/{campaign_id}/regenerate", response_model=CampaignCreateResponse, status_code=202)
async def regenerate_campaign(
    campaign_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignCreateResponse:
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

    if clip_copy.is_copy_job_campaign(campaign):
        # Story 31.10: a clip (or media) Campaign drafts its text with the copy job; never as a brain dump.
        raise HTTPException(status_code=409, detail=_copy_job_refusal(campaign))

    if campaign.status != "rejected":
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_STATUS_TRANSITION", "message": "Only rejected campaigns can be regenerated.", "detail": {}}},
        )

    await check_trial_not_expired(user_id, db, "generate content")
    await check_campaign_limit(db, user_id)

    new_campaign = await create_campaign(
        db,
        campaign.client_id,
        campaign.brain_dump,
        target_keyword=campaign.target_keyword,
        target_audience=campaign.target_audience,
        secondary_keywords=campaign.secondary_keywords,
        campaign_type=campaign.campaign_type,
        skip_image=campaign.skip_image,
        target_word_count=campaign.target_word_count,
        article_template=campaign.article_template,
        generation_mode=campaign.generation_mode,
    )
    new_job = await create_job(db, job_type="generation", status="pending", campaign_id=new_campaign.id)
    note_on_job(new_job, COUNTED_KEY, True)

    await db.commit()

    running_work.note_started(running_work.GENERATION, new_campaign.id, new_job.id)
    background_tasks.add_task(run_generation, new_job.id)

    return CampaignCreateResponse(campaign_id=new_campaign.id, job_id=new_job.id)


@router.post("/{campaign_id}/revoice", response_model=RevoiceResponse, status_code=202)
async def revoice_campaign(
    campaign_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RevoiceResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    campaign = await get_campaign(db, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    client = await get_client(db, campaign.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=403, detail={"error": {"code": "FORBIDDEN", "message": "Access denied.", "detail": {}}})

    if clip_copy.is_copy_job_campaign(campaign):
        # Story 31.10: a clip (or media) Campaign drafts its text with the copy job; never as a brain dump.
        raise HTTPException(status_code=409, detail=_copy_job_refusal(campaign))

    if campaign.status not in ("approved", "published"):
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "REVOICE_INVALID_STATUS", "message": "Only approved or published campaigns can be re-voiced."}},
        )

    if not campaign.brain_dump or not campaign.brain_dump.strip():
        raise HTTPException(
            status_code=422,
            detail={"error": {"code": "REVOICE_NO_BRAIN_DUMP", "message": "This campaign has no brain dump to re-generate from."}},
        )

    new_campaign = await create_campaign(
        db,
        campaign.client_id,
        campaign.brain_dump,
        generation_mode=campaign.generation_mode,
    )
    new_job = await create_job(db, job_type="generation", status="pending", campaign_id=new_campaign.id)

    await db.commit()

    running_work.note_started(running_work.GENERATION, new_campaign.id, new_job.id)
    background_tasks.add_task(run_generation, new_job.id)

    return RevoiceResponse(new_campaign_id=new_campaign.id, job_id=new_job.id)


# ── Per-platform Post Format selection (Story 27.6) ───────────────────────────

_POST_FORMAT_PLATFORM_NOT_CONNECTED = {
    "error": {"code": "PLATFORM_NOT_CONNECTED", "message": "That platform is not connected for this campaign.", "detail": {}}
}


# Campaign statuses in which the LinkedIn Document PDF can be created again
# (Story 28.9): the review states, matching the media pool's editable set.
_DOCUMENT_REGENERATE_STATUSES = frozenset(
    {"pending_approval", "approved", "failed", "partially_published"}
)


# Job statuses of a publish that has not settled yet.
_ACTIVE_JOB_STATUSES = frozenset({"pending", "in_progress"})


def _format_is_locked(status) -> bool:
    """A platform's Post Format is immutable once that leg is published."""
    value = status.value if hasattr(status, "value") else status
    return value == CampaignPostStatus.published.value


def _media_limits_for(platform: str, post_format: str) -> Optional[MediaLimits]:
    count_range = media_count_range(platform, post_format)
    if count_range is None:
        return None
    return MediaLimits(
        min_items=count_range.min_items,
        max_items=count_range.max_items,
        slide_caption_max_chars=slide_caption_limit(platform, post_format),
        slide_caption_hint=slide_caption_hint(platform, post_format),
        text_supported=media_text_supported(platform, post_format),
        text_note=media_text_note(platform, post_format),
    )


def _video_limits_for(platform: str, post_format: str) -> Optional[VideoLimits]:
    """Video rules for a leg from the constraint-map (Story 29.1), or None."""
    payload = video_limits_payload(platform, post_format)
    return VideoLimits(**payload) if payload is not None else None


def format_limits_for(platform: str, options: list) -> list[FormatLimits]:
    """The limits of each publishable format of ``platform`` (Story 34-20).

    Built from the same helpers as the active format's ``media_limits`` and
    ``video_limits``, plus the poll rules for a poll, so the destination card
    words every format's hint from backend values only.
    """
    limits: list[FormatLimits] = []
    for option in options:
        fmt = option.value if hasattr(option, "value") else str(option)
        if not is_format_publishable(platform, fmt):
            continue
        poll = None
        if fmt == PostFormat.poll.value:
            rules = poll_limits(platform)
            poll = PollLimitsInfo(
                min_options=rules.min_options,
                max_options=rules.max_options,
                max_question_chars=rules.max_question_chars,
                max_option_chars=rules.max_option_chars,
                default_duration_minutes=rules.default_duration,
            )
        media = _media_limits_for(platform, fmt)
        if media is None and fmt == PostFormat.document.value:
            # A Document's slides are its items: the drafted slide range.
            media = MediaLimits(
                min_items=DOCUMENT_SLIDE_RANGE.min_items, max_items=DOCUMENT_SLIDE_RANGE.max_items
            )
        limits.append(
            FormatLimits(
                post_format=fmt,
                media_limits=media,
                video_limits=_video_limits_for(platform, fmt),
                poll=poll,
                max_parts=THREAD_MAX_POSTS if fmt == PostFormat.thread.value else None,
            )
        )
    return limits


async def post_format_file_messages(db: AsyncSession, campaign_id: uuid.UUID, platform: str, row) -> list[str]:
    """Inline file-type messages for a media leg (Story 28.5), best effort.

    Surfaces a WEBP (or other unsupported file) in a LinkedIn Multi-image
    selection or a Facebook Story (Story 28.7) on the review surface before
    publish. The publish gate is the hard check, so a lookup failure here only
    drops the inline message.
    """
    if row is None:
        return []
    try:
        messages = await media_file_violations(
            db, campaign_id, platform, row.post_format,
            row.media_refs if isinstance(row.media_refs, list) else [], row.status,
        )
        if platform == youtube_short.PLATFORM:
            messages += await short_post_messages(db, row)
        return messages
    except Exception:
        _logger.warning("post-format file check failed campaign=%s platform=%s", campaign_id, platform, exc_info=True)
        return []


async def post_format_file_warnings(db: AsyncSession, campaign_id: uuid.UUID, platform: str, row) -> list[str]:
    """Non-blocking file notes for a media leg (FN-8), best effort."""
    if row is None:
        return []
    try:
        return await media_file_warnings(
            db, campaign_id, platform, row.post_format,
            row.media_refs if isinstance(row.media_refs, list) else [], row.status,
        )
    except Exception:
        _logger.warning("post-format file warning check failed campaign=%s platform=%s", campaign_id, platform, exc_info=True)
        return []


def _is_after(first: Optional[str], second: Optional[str]) -> bool:
    """True when ISO time ``first`` is later than ``second`` (naive values read as UTC)."""
    def _parse(value):
        if not isinstance(value, str) or not value:
            return None
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            return None
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)

    a, b = _parse(first), _parse(second)
    return a is not None and b is not None and a > b


def document_render_info(row, *, job_active: bool) -> Optional[DocumentRenderInfo]:
    """Derive the review-surface PDF state for a document leg (Story 28.9).

    A render requested but with no live job reads as failed with a retry
    message, so the leg never looks stuck generating.
    """
    if row is None:
        return None
    active = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
    if active != PostFormat.document.value:
        return None
    state = render_state(row)
    status = state.get("status")
    leg_status = row.status.value if hasattr(row.status, "value") else row.status
    # Story 28.10: publish outcome for the panel (published link or the plain
    # failure reason recorded by the publisher).
    published = leg_status == "published"
    permalink = getattr(row, "permalink", None) if published else None
    publish_error = None
    if leg_status == "failed":
        failure = (row.meta or {}).get("publish_failure") if isinstance(row.meta, dict) else None
        if isinstance(failure, dict) and isinstance(failure.get("reason"), str):
            publish_error = failure["reason"] or None
        # A PDF made (or being made) after the failure supersedes it: the old
        # reason would only point at a problem the user already acted on.
        if publish_error and (
            status != RENDER_READY or _is_after(state.get("rendered_at"), failure.get("failed_at"))
        ):
            publish_error = None
    outcome = {"published": published, "permalink": permalink, "publish_error": publish_error}
    if status == RENDER_READY or published:
        # A published Document is never stale: the PDF on LinkedIn is final.
        stale = (
            not published
            and bool(row.content)
            and state.get("content_hash") != content_fingerprint(row.content)
        )
        return DocumentRenderInfo(
            status="ready",
            url=state.get("url"),
            page_count=state.get("page_count"),
            slide_count=state.get("slide_count"),
            byte_size=state.get("byte_size"),
            rendered_at=state.get("rendered_at"),
            stale=stale,
            stale_message=DOCUMENT_PDF_STALE_MESSAGE if stale else None,
            replaced_characters=int(state.get("replaced_characters") or 0),
            client_name=state.get("client_name") if isinstance(state.get("client_name"), str) else None,
            **outcome,
        )
    if status == RENDER_FAILED:
        return DocumentRenderInfo(
            status="failed", error=state.get("error") or RENDER_FAILED_MESSAGE, **outcome
        )
    if job_active:
        return DocumentRenderInfo(status="rendering", **outcome)
    # Pending with no live job (the worker died or the job went stale), or no
    # render recorded at all: say so plainly and offer a retry.
    return DocumentRenderInfo(status="failed", error=RENDER_INTERRUPTED_MESSAGE, **outcome)


def _document_messages(info: Optional[DocumentRenderInfo], row=None) -> list[str]:
    """Inline review messages for a document leg's PDF (Stories 28.9 and 28.10).

    A ready, current PDF that the leg no longer references (or any other rule
    the publish gate applies through ``document_publish_blocker``) is reported
    too, so the review surface and the gate agree before publish.
    """
    if info is None or info.published:
        return []
    if row is not None and document_post_recorded(row):
        # FN-14: same skip as the publish gate. LinkedIn already accepted the
        # post; the publisher stamps it published instead of posting again.
        return []
    if info.status == "ready" and info.stale:
        return [DOCUMENT_PDF_STALE_MESSAGE]
    if info.status == "failed":
        return [info.error or RENDER_FAILED_MESSAGE]
    if info.status == "rendering":
        return ["The PDF is still being created."]
    if row is not None:
        blocker = document_publish_blocker(row)
        if blocker:
            return [blocker]
    return []


def build_post_format_state(
    platform: str,
    options: list,
    row,
    *,
    job_id: Optional[uuid.UUID] = None,
    include_validation: bool = True,
    extra_messages: Optional[list[str]] = None,
    extra_warnings: Optional[list[str]] = None,
    selected_is_video: bool = False,
    video_title: Optional[str] = None,
    included: bool = True,
    feed: Optional[FeedPost] = None,
    publish_result: Optional[str] = None,
    campaign_status: Optional[str] = None,
) -> CampaignPostFormatState:
    """Build the per-platform Post Format state from its leg (or none).

    Story 34-22: ``feed`` is what a Post (feed) publish sends (``feed_post``):
    an Instagram Post needs an image, and the text must not be empty and must
    be within the platform limit; ``publish_result``
    is this platform's result on the last publish job, read for
    ``publish_error``; ``campaign_status`` is echoed so an edit that sends an
    Approved Campaign back to Needs review is seen at once. Callers pass them
    with ``**post_state_context(...)``.

    ``selected_is_video`` (Story 29.7, from ``selected_item_is_video``) lets
    the status line treat a published or failed video Story as a video publish.

    Shared by the GET and PATCH post-format routes and the media selection
    route (Story 28.2), so every response carries the same media_refs,
    media_limits, publish_ready, and validation.
    """
    if row is not None:
        active = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
        locked = _format_is_locked(row.status)
        status = row.status.value if hasattr(row.status, "value") else row.status
        content = row.content or None
        raw_refs = row.media_refs if isinstance(row.media_refs, list) else []
        media_refs = [str(ref) for ref in raw_refs]
    else:
        # A connected YouTube without a Short takes no part in the Campaign (Story 32-5).
        active = "feed" if has_feed_format(platform) else options[0].value
        included = included and has_feed_format(platform)
        locked = False
        status = None
        content = None
        media_refs = []
    document = document_render_info(row, job_active=job_id is not None)
    validation = None
    if include_validation:
        # Pre-publish format validation (Stories 27.8 and 28.2): surface
        # violations inline on the review surface. Additive and non-destructive;
        # publish is the hard gate. feed and not-yet-draftable legs read as valid.
        messages = (
            validate_post(
                platform, active, content, media_refs,
                feed=feed if status != "published" else None,
            )
            + list(extra_messages or [])
            + _document_messages(document, row)
        )
        if active == PostFormat.short.value:
            messages = ordered_messages(platform, messages)
        validation = PostValidation(valid=not messages, messages=messages, warnings=list(extra_warnings or []))
    return CampaignPostFormatState(
        platform=platform,
        post_format=active,
        available_formats=[fmt.value for fmt in options],
        locked=locked,
        content=content,
        status=status,
        job_id=job_id,
        validation=validation,
        media_refs=media_refs,
        media_limits=_media_limits_for(platform, active),
        video_limits=_video_limits_for(platform, active),
        publish_ready=is_format_publishable(platform, active),
        publishable_formats=[
            fmt.value for fmt in options if is_format_publishable(platform, fmt.value)
        ],
        document=document,
        publish_activity=publish_activity(row, selected_is_video=selected_is_video),
        video_title=video_title,
        included=included,
        format_limits=format_limits_for(platform, options),
        permalink=_typed(getattr(row, "permalink", None), str),
        published_at=_typed(getattr(row, "published_at", None), datetime),
        publish_error=leg_publish_error(platform, row, publish_result, feed) if included else None,
        campaign_status=campaign_status,
        still_processing=status == "published" and youtube_publish.is_still_processing(row),
        **youtube_state(platform, row, included),
        **cover_and_trial_state(platform, active, status, content, getattr(row, "meta", None)),
    )


def youtube_state(platform: str, row, included: bool) -> dict:
    """What only a Short has: the answer YouTube got, and a video it refused (Story 32-6)."""
    if platform != youtube_publish.PLATFORM:
        return {}
    return {
        "sent_made_for_kids": youtube_publish.sent_made_for_kids(row),
        "refused_video": youtube_publish.refused_video(row) if included else None,
    }


def cover_and_trial_state(platform: str, active: str, status: Optional[str], content, meta) -> dict:
    """The cover and Trial Reel fields of a post's state (Story 36-8a)."""
    stored = content if isinstance(content, dict) else {}
    offset = stored.get("cover_offset_ms")
    trial = stored.get("trial")
    return {
        "cover_media_id": cover_ref(stored),
        "cover_offset_ms": offset if isinstance(offset, int) and not isinstance(offset, bool) else None,
        "trial": trial if trial in ("manual", "auto") else None,
        "takes_cover": takes_cover(platform, active),
        "cover_left_out": status == "published" and takes_cover(platform, active) and cover_left_out(meta),
    }


def _typed(value, kind):
    """``value`` when it is a ``kind``, else None (a leg double or a missing column)."""
    return value if isinstance(value, kind) else None


def leg_publish_error(platform: str, row, publish_result: Optional[str], feed: Optional[FeedPost]) -> Optional[str]:
    """The plain reason this platform's post failed, or None when it is not failed (Story 34-23).

    Only a ``failed`` leg, or a platform with no leg whose last publish result
    is a failure, has an error. A leg that changed since (a new format, a
    retry under way) shows none, so no stale alert stays on the card. The
    leg's own recorded reason (``meta.publish_failure``) wins over the job
    result. A run that was cut off leaves a ``pending`` leg: when the job says
    the result is unknown, so does the card, because only its alert offers
    "Post again anyway". When nothing was sent, the leg still holds the record
    of that run, and the card offers a plain Retry. A run whose time passed
    (``NEVER_BEGAN``) left no record on the leg, and the card says so too.
    """
    began = False
    if row is not None:
        status = row.status.value if hasattr(row.status, "value") else row.status
        meta = row.meta if isinstance(getattr(row, "meta", None), dict) else {}
        began = request_began(meta)
        cut_off = status == "pending" and (
            publish_result == OUTCOME_UNKNOWN_RESULT
            or (publish_result == INTERRUPTED_RESULT and bool(meta.get("publish_claim") or meta.get("publish_progress")))
        )
        never_began = status == "pending" and publish_result in NEVER_BEGAN
        if status != "failed" and not cut_off and not never_began:
            return None
        failure = meta.get("publish_failure") if status == "failed" else None
        if isinstance(failure, dict) and isinstance(failure.get("reason"), str) and failure["reason"].strip():
            # Some formats store the platform's raw answer.
            return publish_result_message(platform, failure["reason"].strip()) or failure["reason"].strip()
    text = feed.text if feed is not None else None
    return publish_result_message(
        platform, publish_result, over_limit_message=feed_over_limit_message(platform, text), began=began
    )


async def last_publish_results(db: AsyncSession, campaign_id: uuid.UUID) -> dict[str, str]:
    """Each platform's result on the Campaign's last publish job (best effort, never raises).

    Until its schedule is settled (other runs wait, one is open, or the rest was cancelled or dropped)
    the results of all its runs that ended count (Story 36-6a). An unknown result of an earlier job stays until a person decides, so a last
    job that says nothing about that platform does not hide it.
    """
    try:
        job = await get_publish_job_for_campaign(db, campaign_id)
        earlier = await get_last_publish_results(db, campaign_id)
        still_going = job is not None and job.status in ("scheduled", "pending", "in_progress")
        of_schedule = await results_of_schedule(db, job) if still_going or (job and is_unsettled(job)) else {}
    except Exception:
        _logger.warning("could not read the last publish job of campaign=%s", campaign_id, exc_info=True)
        return {}
    own = {k: v for k, v in results_of(job).items() if isinstance(v, str)}
    results = {**of_schedule, **own} if still_going else merge_results([of_schedule], own)
    unknown = {k: v for k, v in earlier.items() if v == OUTCOME_UNKNOWN_RESULT and results.get(k) in (None, "skipped")}
    return {**results, **unknown}


def post_state_context(campaign, platform: str, results: Optional[dict] = None) -> dict:
    """The Campaign-level inputs of ``build_post_format_state`` (Story 34-22)."""
    status = getattr(campaign, "status", None)
    status = status.value if hasattr(status, "value") else status
    return {
        "feed": feed_post(campaign, platform),
        "publish_result": (results or {}).get(platform),
        "campaign_status": status if isinstance(status, str) else None,
    }


@router.get("/{campaign_id}/post-formats", response_model=CampaignPostFormatsResponse)
async def get_campaign_post_formats(
    campaign_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatsResponse:
    """Return the active Post Format and options for each connected social platform.

    A connected platform with no ``campaign_posts`` row reads as ``feed``.
    Non-social platforms (empty available_formats) are omitted.
    """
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

    connections = await get_connections_for_client(db, campaign.client_id)
    connected_platforms = {c.platform for c in connections}

    posts = await list_campaign_posts_for_campaign(db, campaign_id)
    post_by_platform = {
        platform: pick_active_campaign_post([p for p in posts if p.platform == platform])
        for platform in {p.platform for p in posts}
    }

    # A single format_generation job drafts every non-feed leg for the campaign.
    # Surface its id so a reloaded composer can resume polling an in-flight draft.
    active_format_job = await get_active_format_generation_job(db, campaign_id)
    active_format_job_id = active_format_job.id if active_format_job else None

    results = await last_publish_results(db, campaign_id)
    states: list[CampaignPostFormatState] = []
    for platform in sorted(connected_platforms):
        options = available_formats(platform)
        if not options:
            continue  # non-social platform: no selectable Post Format
        row = post_by_platform.get(platform)
        job_id = None
        if row is not None:
            active = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            # Report the in-flight draft job only for a non-feed leg still empty.
            if active in ("thread", "poll") and not row.content:
                job_id = active_format_job_id
            # A document leg is in flight while drafting or rendering (Story 28.9).
            if active == PostFormat.document.value and (
                not row.content or render_state(row).get("status") == RENDER_PENDING
            ):
                job_id = active_format_job_id
        states.append(
            build_post_format_state(
                platform, options, row, job_id=job_id,
                extra_messages=await post_format_file_messages(db, campaign_id, platform, row),
                extra_warnings=await post_format_file_warnings(db, campaign_id, platform, row),
                selected_is_video=await selected_item_is_video(db, campaign_id, row),
                video_title=await leg_video_title(db, campaign_id, row),
                included=is_platform_included(campaign, platform),
                **post_state_context(campaign, platform, results),
            )
        )

    return CampaignPostFormatsResponse(posts=states)


@router.patch("/{campaign_id}/post-formats/{platform}", response_model=CampaignPostFormatState)
async def set_campaign_post_format(
    campaign_id: uuid.UUID,
    platform: str,
    body: SetPostFormatRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatState:
    """Set the active Post Format for one connected platform.

    Validates ownership, that the platform is connected, that the requested
    format is valid for the platform, and that the platform's leg is not
    already published (format is immutable after publishing).

    When the new format is thread or poll and the surviving leg's content is
    empty, a ``format_generation`` job is enqueued to draft the format in the
    Client's voice (Story 27.7); its ``job_id`` is returned so the client polls.
    """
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

    options = available_formats(platform)
    if not options:
        raise HTTPException(status_code=404, detail=_POST_FORMAT_PLATFORM_NOT_CONNECTED)

    connections = await get_connections_for_client(db, campaign.client_id)
    if platform not in {c.platform for c in connections}:
        raise HTTPException(status_code=404, detail=_POST_FORMAT_PLATFORM_NOT_CONNECTED)

    if not is_format_valid(platform, body.post_format):
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "POST_FORMAT_NOT_AVAILABLE",
                    "message": f"{format_display_name(body.post_format)} is not available for {platform_display_name(platform)}.",
                    "detail": {},
                }
            },
        )

    # Batch 13 s40: a week plan post offers Post plus its lane's Reel or
    # Video, and changes only while its plan is in review or it was left
    # unscheduled.
    refuse_if_format_outside_plan(campaign, platform, body.post_format)
    await refuse_if_plan_post_locked(db, campaign)

    # Lock the Campaign before its posts, and read both as they are now. The
    # media lock comes first (Story 36-9): a format that takes a video again
    # and the deletion of posted videos never run side by side.
    await lock_campaign_media(db, campaign_id)
    await lock_status(db, campaign)
    posts = await list_campaign_posts_for_campaign(db, campaign_id, for_update=True)
    platform_posts = [p for p in posts if p.platform == platform]
    if any(_format_is_locked(p.status) for p in platform_posts):
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "POST_FORMAT_LOCKED",
                    "message": "Format cannot change after publishing.",
                    "detail": {},
                }
            },
        )

    # Epic 29 retro FN-2: a leg uploading, processing, held by a claim or an
    # attempt marker, or waiting on a continuation keeps its format until the
    # publish settles; a switch now would let the continuation post the new
    # format with no click and no gate.
    refuse_if_leg_in_flight(platform_posts, include_attempt=True)

    previous_format = None
    if platform_posts:
        previous = platform_posts[0]
        previous_format = (
            previous.post_format.value if hasattr(previous.post_format, "value") else previous.post_format
        )

    # The format change and the media caption seed below commit together in
    # ONE transaction, so a reader never sees a media leg with empty content.
    try:
        row = await set_post_format(
            db,
            campaign_id=campaign_id,
            client_id=campaign.client_id,
            platform=platform,
            post_format=body.post_format,
            commit=False,
        )

        active = row.post_format.value if hasattr(row.post_format, "value") else row.post_format

        # LinkedIn Document (Story 28.9): the leg's media_refs hold only its
        # rendered PDF, never pool images, so a switch into or out of document
        # starts the selection empty (set_post_format preserves media_refs).
        # This runs BEFORE the media seed so seeded slides match the refs. A
        # PDF left behind by a switch out of document is removed with its row.
        document = PostFormat.document.value
        if previous_format != active and document in (previous_format, active):
            old_refs = [str(r) for r in (row.media_refs if isinstance(row.media_refs, list) else [])]
            if previous_format == document and old_refs:
                await drop_document_items(db, campaign_id, old_refs)
            row.media_refs = []
            row.meta = with_render_state(row.meta, None)
            db.add(row)
        if active == document and not row.content:
            mark_render_pending(row)
            db.add(row)

        # Seed a media format's caption (Story 28.2). A switch into carousel or
        # multi_image resets content to {}; seed it with the text a feed publish
        # would have used for this platform so the caption is not lost.
        # media_refs is preserved by set_post_format; seed one empty slide per
        # ref so the two stay index-aligned.
        # An image-only Story (Story 28.6) shows no caption, so it is seeded
        # empty; the platform text stays on the campaign for the feed format.
        # Epic 29: a switch into a media format keeps only the refs that format
        # can hold (a Reel takes one video, a Carousel images only), so a
        # video never lands in an image selection and an image never in a Reel.
        if previous_format != active and active != document and is_media_selection_format(active):
            old_refs = [str(r) for r in (row.media_refs if isinstance(row.media_refs, list) else [])]
            if old_refs:
                kept = await _refs_for_format(db, campaign_id, platform, active, old_refs)
                if kept != old_refs:
                    row.media_refs = kept
                    if row.content:
                        row.content = {}
                    db.add(row)

        if is_media_selection_format(active) and not row.content:
            refs = row.media_refs if isinstance(row.media_refs, list) else []
            # Nothing writes a text for YouTube, and another platform's text is never put there.
            seed_caption = "" if active == PostFormat.short.value else (
                resolve_platform_text(campaign, platform) or ""
                if media_text_supported(platform, active)
                else ""
            )
            if active == PostFormat.short.value:
                seed = youtube_short.seed_for(campaign)
            elif is_single_video_format(platform, active):
                # A Reel (Story 29.4) reuses the caption a feed publish would
                # use (the Client-voice ``instagram_caption``), so no separate
                # drafting job runs; it shows in the Feed too by default. A
                # Facebook Reel (Story 29.6) seeds its description the same
                # way from ``facebook_post``; its Feed choice is never sent.
                seed = {"caption": seed_caption, "share_to_feed": True}
            else:
                seed = {"caption": seed_caption, "slides": [{} for _ in refs]}
            row.content = validate_content(PostFormat(active), seed)
            db.add(row)
        if (
            previous_format != active
            and isinstance(getattr(campaign, "scheduled_at", None), datetime)
            and is_media_selection_format(active)
        ):
            # Epic 29 retro FN-6: the video fit check never runs at fire
            # time, so a scheduled campaign's kept video must fit the new
            # format now.
            refs = [str(r) for r in (row.media_refs if isinstance(row.media_refs, list) else [])]
            fit = await video_selection_violations(db, campaign_id, platform, active, refs) if refs else []
            if fit:
                raise HTTPException(
                    status_code=409,
                    detail={"error": {
                        "code": "SCHEDULED_CHANGE_DOES_NOT_FIT",
                        "message": (
                            "This change does not fit the scheduled post. Unschedule first or choose "
                            f"another format. {' '.join(fit)}"
                        ),
                        "detail": {},
                    }},
                )
        # Story 34-24 (D5): a new format is a content edit; an Approved
        # Campaign returns to Needs review in this same transaction. A
        # re-select of the current format changes nothing.
        if (previous_format or PostFormat.feed.value) != active:
            return_to_review(db, campaign)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(row)
    active = row.post_format.value if hasattr(row.post_format, "value") else row.post_format

    # Auto-draft thread/poll/document content (Stories 27.7 and 28.9). Only when
    # the surviving leg's content is empty: a re-select of the same
    # already-drafted format is a no-op and must not re-draft (the matrix's
    # "re-select same -> no-op").
    job_id = await _ensure_format_job(db, background_tasks, campaign_id, active, row)

    return build_post_format_state(
        platform, options, row, job_id=job_id,
        extra_messages=await post_format_file_messages(db, campaign_id, platform, row),
        extra_warnings=await post_format_file_warnings(db, campaign_id, platform, row),
        selected_is_video=await selected_item_is_video(db, campaign_id, row),
        video_title=await leg_video_title(db, campaign_id, row),
        included=is_platform_included(campaign, platform),
        **post_state_context(campaign, platform, await last_publish_results(db, campaign_id)),
    )


async def _refs_for_format(
    db: AsyncSession, campaign_id: uuid.UUID, platform: str, post_format: str, refs: list[str]
) -> list[str]:
    """Drop the refs whose media type the format's selection refuses, keeping order (Epic 29)."""
    allowed = selection_media_types(platform, post_format)
    ids: list[uuid.UUID] = []
    for ref in refs:
        try:
            ids.append(uuid.UUID(str(ref)))
        except (TypeError, ValueError):
            continue
    items = await get_media_items_by_ids(db, campaign_id, ids) if ids else []
    types = {str(item.id): (item.media_type or "image") for item in items}
    # An unknown ref is kept: the publish checks report a missing item plainly.
    return [ref for ref in refs if str(ref) not in types or types[str(ref)] in allowed]


async def _ensure_format_job(
    db: AsyncSession,
    background_tasks: BackgroundTasks,
    campaign_id: uuid.UUID,
    active: str,
    row,
) -> Optional[uuid.UUID]:
    """Enqueue (or reuse) the campaign's format_generation job when a leg needs it."""
    job_id = None
    needs_job = (active in ("thread", "poll", "document") and not row.content) or (
        active == "document" and needs_render(row)
    )
    if needs_job:
        # Reuse an already in-flight draft job rather than stacking a second one
        # on rapid format toggles: the worker derives its target from the live
        # rows, so one job drafts whatever format is current when it runs.
        existing_job = await get_active_format_generation_job(db, campaign_id)
        # A document render request needs a job that has not yet picked its
        # targets: a job already running may have passed this leg by.
        reusable = existing_job is not None and (
            active != "document" or getattr(existing_job, "status", None) == "pending"
        )
        if reusable:
            job_id = existing_job.id
        else:
            new_job = await create_job(
                db,
                job_type="format_generation",
                status="pending",
                campaign_id=campaign_id,
            )
            await db.commit()
            job_id = new_job.id
            background_tasks.add_task(run_format_generation, new_job.id)
    return job_id


@router.post(
    "/{campaign_id}/post-formats/{platform}/document/regenerate",
    response_model=CampaignPostFormatState,
    status_code=202,
)
async def regenerate_campaign_document(
    campaign_id: uuid.UUID,
    platform: str,
    background_tasks: BackgroundTasks,
    body: Optional[RegenerateDocumentRequest] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> CampaignPostFormatState:
    """Create the LinkedIn Document PDF again, before approval (Story 28.9).

    ``redraft`` False re-renders the current slides (the retry after a failed
    render); True drafts new slides in the Client's voice first. Either way the
    work runs in the campaign's durable format_generation job; the response
    carries its ``job_id`` to poll. 409 once the campaign is past review or the
    leg is published; 422 when the platform's active format is not Document.
    """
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

    options = available_formats(platform)
    if not options:
        raise HTTPException(status_code=404, detail=_POST_FORMAT_PLATFORM_NOT_CONNECTED)

    document_locked = HTTPException(
        status_code=409,
        detail={"error": {
            "code": "DOCUMENT_LOCKED",
            "message": "The PDF cannot be created again while the campaign is in this state.",
            "detail": {},
        }},
    )
    if campaign.status not in _DOCUMENT_REGENERATE_STATUSES:
        raise document_locked

    posts = await list_campaign_posts_for_campaign(db, campaign_id)
    row = next(
        (
            p for p in posts
            if p.platform == platform
            and (p.post_format.value if hasattr(p.post_format, "value") else p.post_format)
            == PostFormat.document.value
        ),
        None,
    )
    if row is None:
        raise HTTPException(
            status_code=422,
            detail={"error": {
                "code": "DOCUMENT_NOT_SELECTED",
                "message": "Choose the Document format before creating a PDF.",
                "detail": {},
            }},
        )
    if _format_is_locked(row.status):
        raise HTTPException(
            status_code=409,
            detail={"error": {
                "code": "DOCUMENT_LOCKED",
                "message": "The PDF cannot change after publishing.",
                "detail": {},
            }},
        )

    redraft = bool(body and body.redraft)
    try:
        # The Campaign before its post, like every writer of both.
        await lock_status(db, campaign)
        if campaign.status not in _DOCUMENT_REGENERATE_STATUSES:
            raise document_locked
        # Re-read under the row lock so a render finishing right now cannot
        # overwrite this request's pending state afterwards.
        row = await lock_document_leg(db, campaign_id, platform) or row
        # FN-6: a publish uploading or posting this PDF pins it until it settles.
        publish_job = await get_publish_job_for_campaign(db, campaign_id)
        job_active = publish_job is not None and getattr(publish_job, "status", None) in _ACTIVE_JOB_STATUSES
        # Epic 29 retro FN-3: the shared in-flight predicate also applies.
        if (
            _format_is_locked(row.status) or job_active or document_publish_in_flight(row)
            or leg_publish_in_flight(row)
        ):
            await db.rollback()
            raise HTTPException(
                status_code=409,
                detail={"error": {
                    "code": "DOCUMENT_PUBLISHING",
                    "message": DOCUMENT_PUBLISH_IN_FLIGHT_MESSAGE,
                    "detail": {},
                }},
            )
        if redraft:
            row.content = {}
        mark_render_pending(row)
        db.add(row)
        # Story 34-24 (D5): a new PDF (or new slides) is a content edit.
        return_to_review(db, campaign)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(row)

    job_id = await _ensure_format_job(db, background_tasks, campaign_id, PostFormat.document.value, row)
    return build_post_format_state(
        platform, options, row, job_id=job_id,
        extra_messages=await post_format_file_messages(db, campaign_id, platform, row),
        extra_warnings=await post_format_file_warnings(db, campaign_id, platform, row),
        selected_is_video=await selected_item_is_video(db, campaign_id, row),
        video_title=await leg_video_title(db, campaign_id, row),
        included=is_platform_included(campaign, platform),
        **post_state_context(campaign, platform, await last_publish_results(db, campaign_id)),
    )
