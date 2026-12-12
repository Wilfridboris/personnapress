"""Roadmap API endpoints (Epic 20).

POST /api/v1/roadmaps      — create roadmap and kick off generation
GET  /api/v1/roadmaps      — list roadmaps for current user (optional client_id filter)
GET  /api/v1/roadmaps/{id} — poll status and list child campaigns
POST /api/v1/roadmaps/{id}/approve — schedule the waiting posts
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.dependencies import get_current_user
from app.db.connection import get_session
from app.db.repositories.clients import get_client
from app.db.repositories.models import Campaign, CampaignStatus, Roadmap, RoadmapStatus, utcnow
from app.db.repositories.jobs import get_campaign_ids_with_live_publish_job
from app.db.repositories.platform_connections import get_connections_for_client
from app.services.roadmap import (
    ZoneName,
    _campaign_platform,
    client_zone,
    distribute_schedule,
    effective_week_start,
    generate_roadmap,
    local_today,
    with_zone,
)
from app.services.subscription_service import check_roadmap_limit, check_trial_not_expired
from app.services.post_formats import is_platform_included
from app.services.roadmap_video import (
    PostVideoState,
    approval_video_reasons,
    lane_formats,
    lane_platform,
    load_post_video_states,
)

router = APIRouter(prefix="/roadmaps", tags=["roadmaps"])

_INVALID_SESSION = {"error": {"code": "INVALID_SESSION", "message": "Invalid session.", "detail": {}}}
_NOT_FOUND = {"error": {"code": "ROADMAP_NOT_FOUND", "message": "Roadmap not found.", "detail": {}}}
_FORBIDDEN = {"error": {"code": "FORBIDDEN", "message": "Access denied.", "detail": {}}}
_ALREADY_APPROVED = {"error": {"code": "ALREADY_APPROVED", "message": "This week plan is already scheduled.", "detail": {}}}
_NOT_READY = {"error": {"code": "ROADMAP_NOT_READY", "message": "This week plan is not ready yet.", "detail": {}}}


class RoadmapListItem(BaseModel):
    id: uuid.UUID
    status: str
    week_start_date: Optional[date] = None
    campaign_count: int
    created_at: datetime


class RoadmapListResponse(BaseModel):
    items: list[RoadmapListItem]


class RoadmapApproveRequest(BaseModel):
    excluded_campaign_ids: list[uuid.UUID] = []


class UnscheduledPost(BaseModel):
    campaign_id: uuid.UUID
    # The backend's plain sentence, e.g. "Reels need a vertical video (9:16)."
    reason: str


class RoadmapApproveResponse(BaseModel):
    """What approve did. The two "not scheduled" fields never overlap:

    - ``unscheduled_count`` counts posts approved without a job because no
      connected account or blog can publish them, or the week had no slot
      left for them;
    - ``unscheduled`` (batch 13 s40) lists, with the backend's reason, the
      posts left out for their video: the format takes one and it is missing,
      not ready or does not fit. They stay in Needs review (never approved).
    """

    scheduled_count: int
    excluded_count: int
    unscheduled_count: int = 0
    unscheduled: list[UnscheduledPost] = Field(default_factory=list)


def _next_monday(ref: date) -> date:
    """Return the next Monday on or after ref."""
    days_ahead = (0 - ref.weekday()) % 7
    return ref + timedelta(days=days_ahead)


class RoadmapCreateRequest(BaseModel):
    brain_dump: str = Field(min_length=20, max_length=10000)
    client_id: uuid.UUID
    linkedin_count: int = Field(default=0, ge=0, le=14)
    twitter_count: int = Field(default=0, ge=0, le=14)
    facebook_count: int = Field(default=0, ge=0, le=14)
    instagram_count: int = Field(default=0, ge=0, le=14)
    blog_enabled: bool = True
    generate_images: bool = True
    week_start_date: Optional[date] = None
    # The browser's IANA zone; the plan's slot hours run in it.
    timezone: Optional[ZoneName] = None

    @model_validator(mode="after")
    def at_least_one_post(self) -> "RoadmapCreateRequest":
        total = (
            self.linkedin_count
            + self.twitter_count
            + self.facebook_count
            + self.instagram_count
            + (1 if self.blog_enabled else 0)
        )
        if total == 0:
            raise ValueError("At least one post type must be enabled (blog, LinkedIn, X, Facebook, or Instagram).")
        return self


class RoadmapCreateResponse(BaseModel):
    roadmap_id: uuid.UUID
    job_id: str


class PostVideo(BaseModel):
    id: str
    url: str
    thumbnail_url: Optional[str] = None
    status: str
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


class PostVideoFit(BaseModel):
    fits: bool
    messages: list[str]
    blocker: Optional[str] = None


class CampaignSummary(BaseModel):
    id: uuid.UUID
    campaign_type: str
    platform_hint: str
    x_post: Optional[str] = None
    linkedin_post: Optional[str] = None
    facebook_post: Optional[str] = None
    instagram_caption: Optional[str] = None
    blog_title: Optional[str] = None
    image_url: Optional[str] = None
    image_alt: Optional[str] = None
    status: str
    scheduled_for: Optional[datetime] = None
    angle: Optional[str] = None
    # Approve would schedule this post now (a waiting post of a ready plan).
    schedulable: bool = False
    # Batch 13 s40: the lane, the active format, its video and fit. The
    # platform is None only for a post with no known lane (Post only).
    platform: Optional[str] = None
    post_format: str = "feed"
    video: Optional[PostVideo] = None
    fit: Optional[PostVideoFit] = None
    video_formats: list[str] = Field(default_factory=lambda: ["feed"])


class RoadmapStatusResponse(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    status: str
    error_message: Optional[str] = None
    generate_images: bool
    skip_blog: bool
    week_start_date: Optional[date] = None
    campaigns: list[CampaignSummary]


def _platform_hint(campaign: Campaign) -> str:
    if campaign.blog_html is not None:
        return "blog_full"
    if campaign.linkedin_post is not None:
        return "linkedin"
    if campaign.instagram_caption is not None:
        return "instagram"
    if campaign.facebook_post is not None:
        return "facebook_page"
    return "x"


# Blog destinations a blog campaign publishes to. GitHub Pages has its own
# publish worker and is never auto-included (as in dispatch_publish).
_BLOG_DESTINATIONS = ("wordpress", "wordpress-com", "webflow")
# The publish platform of each social campaign lane (distribute_schedule names).
_SOCIAL_PLATFORM = {
    "x": "x",
    "linkedin": "linkedin",
    "instagram": "instagram",
    "facebook": "facebook_page",
}


def _status_value(status: object) -> str:
    return status.value if hasattr(status, "value") else str(status)


async def _load_campaigns(db: AsyncSession, roadmap_id: uuid.UUID) -> list[Campaign]:
    """The roadmap's campaigns in the one schedule order: created_at, then id."""
    result = await db.execute(
        select(Campaign)
        .where(Campaign.roadmap_id == roadmap_id)
        .order_by(Campaign.created_at, Campaign.id)
    )
    return list(result.scalars().all())


# Plan My Week fixes: approve schedules only posts still waiting for it.
_SCHEDULABLE_STATUSES = (CampaignStatus.pending_approval.value, CampaignStatus.approved.value)


@dataclass
class _Plan:
    """What approve would do now; the review preview shows the same."""

    week_start: Optional[date]
    excluded: list[Campaign] = field(default_factory=list)
    # Waiting posts: pending approval, or approved with no time and no live job.
    eligible: list[Campaign] = field(default_factory=list)
    targets: dict = field(default_factory=dict)  # campaign id -> platforms
    schedule: dict = field(default_factory=dict)  # campaign id -> slot (naive UTC)

    @property
    def unscheduled(self) -> list[Campaign]:
        """Waiting posts that get no job: no connected account or blog to
        publish to, or (a safety net) no slot in the schedule."""
        return [
            c for c in self.eligible
            if not self.targets.get(c.id) or c.id not in self.schedule
        ]


def _is_waiting(campaign: Campaign, live_job_ids: set) -> bool:
    return (
        _status_value(campaign.status) in _SCHEDULABLE_STATUSES
        and campaign.scheduled_at is None
        and campaign.id not in live_job_ids
    )


def _targets_for(campaign: Campaign, connected: set[str]) -> list[str]:
    """The platforms a post publishes to: its own platform, or the blog
    destinations, and only connected ones. Never [] meaning every account:
    an empty list means the post gets no job. A platform the user removed
    from the post (Story 34-20) is never a target, so such a post lands in
    unscheduled instead of getting a schedule with nothing to publish."""
    lane = _campaign_platform(campaign)
    if lane == "blog_full":
        return [p for p in _BLOG_DESTINATIONS if p in connected and is_platform_included(campaign, p)]
    platform = _SOCIAL_PLATFORM.get(lane)
    if not platform or platform not in connected or not is_platform_included(campaign, platform):
        return []
    return [platform]


async def _plan(
    db: AsyncSession,
    roadmap: Roadmap,
    campaigns: list[Campaign],
    now: datetime,
    excluded_ids: frozenset | set = frozenset(),
) -> _Plan:
    """The one schedule shared by the review preview and approve, in the
    client's zone (UTC when none is stored)."""
    tz = client_zone(await get_client(db, roadmap.client_id))
    plan = _Plan(
        week_start=effective_week_start(roadmap.week_start_date, now, tz) if roadmap.week_start_date else None
    )
    live_job_ids = await get_campaign_ids_with_live_publish_job(db, [c.id for c in campaigns])
    connected = {
        _status_value(conn.platform)
        for conn in await get_connections_for_client(db, roadmap.client_id)
    }
    for c in campaigns:
        if not _is_waiting(c, live_job_ids):
            continue
        if c.id in excluded_ids:
            plan.excluded.append(c)
            continue
        plan.eligible.append(c)
        plan.targets[c.id] = _targets_for(c, connected)
    with_targets = [c for c in plan.eligible if plan.targets[c.id]]
    if plan.week_start and with_targets:
        plan.schedule = distribute_schedule(with_targets, roadmap.week_start_date, now=now, tz=tz)
    return plan


def _blog_title(campaign: Campaign) -> Optional[str]:
    if not campaign.blog_html:
        return None
    import html
    import re
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", campaign.blog_html, re.IGNORECASE | re.DOTALL)
    if not h1:
        return None
    # The H1 text as the user typed it ("&", not "&amp;"), so a re-save of the
    # title does not escape it twice.
    return html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip() or None


async def _run_roadmap_generation(roadmap_id: uuid.UUID) -> None:
    """Background task: owns its own DB session."""
    from app.db.connection import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        await generate_roadmap(roadmap_id, db)


@router.get("", response_model=RoadmapListResponse)
async def list_roadmaps(
    client_id: Optional[uuid.UUID] = Query(default=None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RoadmapListResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    count_subq = (
        sa_select(func.count())
        .where(Campaign.roadmap_id == Roadmap.id)
        .correlate(Roadmap)
        .scalar_subquery()
    )

    stmt = (
        sa_select(Roadmap, count_subq.label("campaign_count"))
        .where(Roadmap.user_id == user_id)
        .order_by(Roadmap.created_at.desc())
    )

    if client_id is not None:
        client = await get_client(db, client_id)
        if not client or client.user_id != user_id:
            raise HTTPException(status_code=404, detail={"error": {"code": "CLIENT_NOT_FOUND", "message": "Client not found.", "detail": {}}})
        stmt = stmt.where(Roadmap.client_id == client_id)

    result = await db.execute(stmt)
    rows = result.all()

    items = [
        RoadmapListItem(
            id=row.Roadmap.id,
            status=row.Roadmap.status.value if isinstance(row.Roadmap.status, RoadmapStatus) else str(row.Roadmap.status),
            week_start_date=row.Roadmap.week_start_date,
            campaign_count=row.campaign_count,
            created_at=row.Roadmap.created_at,
        )
        for row in rows
    ]
    return RoadmapListResponse(items=items)


@router.post("", status_code=202, response_model=RoadmapCreateResponse)
async def create_roadmap(
    body: RoadmapCreateRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RoadmapCreateResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    client = await get_client(db, body.client_id)
    if not client or client.user_id != user_id:
        raise HTTPException(status_code=404, detail={"error": {"code": "CLIENT_NOT_FOUND", "message": "Client not found.", "detail": {}}})

    await check_trial_not_expired(user_id, db, "create week plans")
    await check_roadmap_limit(db, user_id)

    # Upsert roadmap_config on the client; a request without a zone keeps
    # the stored one.
    client.roadmap_config = with_zone({
        "linkedin_count": body.linkedin_count,
        "twitter_count": body.twitter_count,
        "facebook_count": body.facebook_count,
        "instagram_count": body.instagram_count,
        "blog_enabled": body.blog_enabled,
        "images_enabled": body.generate_images,
    }, body.timezone, client.roadmap_config)
    client.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

    ref_date = body.week_start_date or local_today(client_zone(client), utcnow())
    week_start = _next_monday(ref_date)

    roadmap = Roadmap(
        user_id=user_id,
        client_id=body.client_id,
        brain_dump=body.brain_dump,
        status=RoadmapStatus.pending,
        week_start_date=week_start,
        generate_images=body.generate_images,
        skip_blog=not body.blog_enabled,
    )
    db.add(roadmap)
    await db.flush()
    await db.refresh(roadmap)
    await db.commit()

    background_tasks.add_task(_run_roadmap_generation, roadmap.id)

    return RoadmapCreateResponse(roadmap_id=roadmap.id, job_id=str(roadmap.id))


@router.get("/{roadmap_id}", response_model=RoadmapStatusResponse)
async def get_roadmap_status(
    roadmap_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RoadmapStatusResponse:
    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    result = await db.execute(select(Roadmap).where(Roadmap.id == roadmap_id))
    roadmap = result.scalar_one_or_none()
    if not roadmap:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    if roadmap.user_id != user_id:
        raise HTTPException(status_code=403, detail=_FORBIDDEN)

    campaigns = await _load_campaigns(db, roadmap_id)

    # A ready plan shows the real schedule approve would create now, so the
    # preview days and times match the scheduled ones. A waiting post that will
    # get no job (nothing connected to publish it) shows no time.
    plan: Optional[_Plan] = None
    week_start = roadmap.week_start_date
    if roadmap.status == RoadmapStatus.ready:
        plan = await _plan(db, roadmap, campaigns, utcnow())
        week_start = plan.week_start
    waiting = {c.id for c in plan.eligible} if plan else set()

    def _scheduled_for(c: Campaign) -> Optional[datetime]:
        if c.id in waiting:
            return plan.schedule.get(c.id)
        return c.scheduled_at

    video_states = await load_post_video_states(db, campaigns)

    def _video_state(c: Campaign) -> PostVideoState:
        state = video_states.get(c.id)
        if state is None:
            platform = lane_platform(c)
            state = PostVideoState(platform=platform, video_formats=lane_formats(platform))
        return state

    campaign_summaries: list[CampaignSummary] = []
    for c in campaigns:
        video_state = _video_state(c)
        campaign_summaries.append(CampaignSummary(
            id=c.id,
            campaign_type=_platform_hint(c),
            platform_hint=_platform_hint(c),
            x_post=c.x_post,
            linkedin_post=c.linkedin_post,
            facebook_post=c.facebook_post,
            instagram_caption=c.instagram_caption,
            blog_title=_blog_title(c),
            image_url=c.image_url,
            image_alt=c.image_alt,
            status=_status_value(c.status),
            scheduled_for=_scheduled_for(c),
            angle=c.angle,
            schedulable=c.id in waiting,
            platform=video_state.platform,
            post_format=video_state.post_format,
            video=video_state.video,
            fit=video_state.fit,
            video_formats=video_state.video_formats,
        ))

    return RoadmapStatusResponse(
        id=roadmap.id,
        client_id=roadmap.client_id,
        status=roadmap.status.value if isinstance(roadmap.status, RoadmapStatus) else str(roadmap.status),
        error_message=roadmap.error_message,
        generate_images=roadmap.generate_images,
        skip_blog=roadmap.skip_blog,
        week_start_date=week_start,
        campaigns=campaign_summaries,
    )


@router.post("/{roadmap_id}/approve", status_code=200, response_model=RoadmapApproveResponse)
async def approve_roadmap(
    roadmap_id: uuid.UUID,
    body: RoadmapApproveRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> RoadmapApproveResponse:
    from app.db.repositories.jobs import create_job, set_scheduled_platforms
    from app.scheduler.scheduler import scheduler
    from app.workers.publish import run_publish
    from apscheduler.triggers.date import DateTrigger

    try:
        user_id = uuid.UUID(current_user["user_id"])
    except (ValueError, KeyError):
        raise HTTPException(status_code=401, detail=_INVALID_SESSION)

    result = await db.execute(
        select(Roadmap).where(Roadmap.id == roadmap_id, Roadmap.user_id == user_id)
    )
    roadmap = result.scalar_one_or_none()
    if not roadmap:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)

    # Batch 12 s37: approving a week plan schedules its posts.
    await check_trial_not_expired(user_id, db, "approve week plans")

    # One conditional update claims the plan before any job exists: a second
    # (concurrent) approve, or an approve of an unfinished plan, changes no row.
    now = utcnow()
    claim = await db.execute(
        sa_update(Roadmap)
        .where(Roadmap.id == roadmap_id, Roadmap.status == RoadmapStatus.ready)
        .values(status=RoadmapStatus.approved, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if not claim.rowcount:
        current = (
            await db.execute(sa_select(Roadmap.status).where(Roadmap.id == roadmap_id))
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(status_code=404, detail=_NOT_FOUND)
        if _status_value(current) == RoadmapStatus.approved.value:
            raise HTTPException(status_code=409, detail=_ALREADY_APPROVED)
        raise HTTPException(status_code=409, detail=_NOT_READY)

    all_campaigns = await _load_campaigns(db, roadmap_id)
    plan = await _plan(db, roadmap, all_campaigns, now, set(body.excluded_campaign_ids))

    # The plan keeps its week, or moves to the coming Monday once it is over.
    if plan.week_start and plan.week_start != roadmap.week_start_date:
        roadmap.week_start_date = plan.week_start
        db.add(roadmap)

    for campaign in plan.excluded:
        campaign.status = CampaignStatus.rejected.value
        campaign.updated_at = now
        db.add(campaign)

    # Batch 13 s40: a post whose format takes a video is scheduled only with a
    # ready video that fits; otherwise it stays in Needs review with the reason
    # and the rest of the week goes ahead.
    # Every waiting post is checked, with or without a slot or a connection,
    # and the reasons come from items loaded in one query.
    video_reasons = approval_video_reasons(await load_post_video_states(db, plan.eligible))
    unscheduled: list[UnscheduledPost] = []

    pending_jobs: list[tuple[str, str, object, list[str]]] = []
    scheduled_count = 0
    for campaign in plan.eligible:
        reason = video_reasons.get(campaign.id)
        if reason:
            # Never approved and no job: the post stays in Needs review, to
            # be fixed and scheduled later from its Campaign.
            if _status_value(campaign.status) != CampaignStatus.pending_approval.value:
                campaign.status = CampaignStatus.pending_approval.value
                campaign.updated_at = now
                db.add(campaign)
            unscheduled.append(UnscheduledPost(campaign_id=campaign.id, reason=reason))
            continue
        scheduled_at = plan.schedule.get(campaign.id)
        targets = plan.targets.get(campaign.id) or []
        campaign.status = CampaignStatus.approved.value
        campaign.updated_at = now
        if not (scheduled_at and targets):
            # No connected destination, or no room left in the week: the post
            # stays approved without a job, for scheduling by hand.
            db.add(campaign)
            continue
        campaign.scheduled_at = scheduled_at
        db.add(campaign)
        await db.flush()

        job = await create_job(
            db,
            job_type="scheduled_publish",
            status="scheduled",
            campaign_id=campaign.id,
        )
        job.scheduled_at = scheduled_at
        set_scheduled_platforms(job, targets)
        await db.flush()

        pending_jobs.append((str(job.id), str(campaign.id), scheduled_at, targets))
        scheduled_count += 1

    await db.commit()

    for job_id, campaign_id_str, run_date, targets in pending_jobs:
        scheduler.add_job(
            run_publish,
            trigger=DateTrigger(run_date=run_date, timezone=timezone.utc),
            args=[job_id, campaign_id_str, targets],
            id=job_id,
            replace_existing=True,
            misfire_grace_time=3600,
        )

    return RoadmapApproveResponse(
        scheduled_count=scheduled_count,
        excluded_count=len(plan.excluded),
        unscheduled_count=len([c for c in plan.unscheduled if c.id not in video_reasons]),
        unscheduled=unscheduled,
    )
