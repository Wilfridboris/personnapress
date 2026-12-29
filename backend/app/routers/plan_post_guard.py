"""When a week plan post's format and video may change (batch 13, s40).

A Plan My Week post is a full Campaign, so its format and video change through
the shipped Campaign routes (format switch, video upload, media selection).
Those routes call ``refuse_if_plan_post_locked`` first:

- while the plan is Needs review (``ready``) every post may change;
- once the plan is approved, only a post that was left unscheduled (still
  waiting: Needs review or Approved, no time for its posts or its Blog, no
  live publish job) may change,
  so it can be fixed and scheduled later; a scheduled post is fixed;
- while the plan is still being written (or failed) nothing changes.

A Campaign that is not part of a week plan (or whose plan row is gone) is not
affected. ``refuse_if_format_outside_plan`` keeps a week plan post to Post plus
its lane's one-video format (Reel or Video).
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.articles import waiting_articles_by_campaign
from app.db.repositories.jobs import get_campaign_ids_with_live_publish_job
from app.db.repositories.models import CampaignStatus, Roadmap, RoadmapStatus
from app.services.post_formats import format_display_name, platform_display_name
from app.services.roadmap_video import lane_formats, lane_platform

PLAN_NOT_EDITABLE_CODE = "PLAN_NOT_EDITABLE"
PLAN_POST_SCHEDULED_MESSAGE = "This post is already scheduled with its week plan."
PLAN_POST_REMOVED_MESSAGE = "This post was removed from its week plan."
PLAN_NOT_READY_MESSAGE = "This week plan is not ready yet."
PLAN_FAILED_MESSAGE = "This week plan did not finish."

_WAITING_STATUSES = frozenset({CampaignStatus.pending_approval.value, CampaignStatus.approved.value})


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item)


def plan_id(campaign) -> uuid.UUID | None:
    """The Campaign's week plan id, or None for a Campaign outside a week plan."""
    value = getattr(campaign, "roadmap_id", None)
    return value if isinstance(value, uuid.UUID) else None


def plan_not_editable_message(plan_status: str, campaign_status: str | None = None) -> str:
    """Why a week plan post cannot change now, in the user's words."""
    if campaign_status == CampaignStatus.rejected.value:
        return PLAN_POST_REMOVED_MESSAGE
    if plan_status == RoadmapStatus.approved.value:
        return PLAN_POST_SCHEDULED_MESSAGE
    if plan_status == RoadmapStatus.failed.value:
        return PLAN_FAILED_MESSAGE
    return PLAN_NOT_READY_MESSAGE


def plan_not_editable(plan_status: str, campaign_status: str | None = None) -> dict:
    """The one 409 ``PLAN_NOT_EDITABLE`` body for a week plan post that cannot change now
    (remove and restore in ``campaigns.py`` use it too)."""
    return {
        "error": {
            "code": PLAN_NOT_EDITABLE_CODE,
            "message": plan_not_editable_message(plan_status, campaign_status),
            "detail": {"plan_status": plan_status},
        }
    }


def _refuse(plan_status: str, campaign_status: str | None = None) -> None:
    raise HTTPException(status_code=409, detail=plan_not_editable(plan_status, campaign_status))


async def refuse_if_plan_post_locked(db: AsyncSession, campaign) -> None:
    """409 ``PLAN_NOT_EDITABLE`` when a week plan post's format or video may not change now.

    The plan row is locked until the caller commits, so a concurrent approve
    (a conditional UPDATE of the same row) waits for this change and then
    checks the post's video as it is. The post's status and time are read
    again under that lock: an approve that finished between loading the
    Campaign and taking the lock is seen. A removed post never changes.
    """
    roadmap_id = plan_id(campaign)
    if roadmap_id is None:
        return
    roadmap = (
        await db.execute(
            select(Roadmap)
            .where(Roadmap.id == roadmap_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().first()
    if roadmap is None:
        return
    await db.refresh(campaign, ["status", "scheduled_at"])
    status = _value(roadmap.status)
    campaign_status = _value(campaign.status)
    if campaign_status == CampaignStatus.rejected.value:
        _refuse(status, campaign_status)
    if status == RoadmapStatus.ready.value:
        return
    if status != RoadmapStatus.approved.value:
        _refuse(status, campaign_status)
    waiting = (
        campaign_status in _WAITING_STATUSES
        and getattr(campaign, "scheduled_at", None) is None
        and campaign.id not in await get_campaign_ids_with_live_publish_job(db, [campaign.id])
        and not await waiting_articles_by_campaign(db, [campaign.id])
    )
    if not waiting:
        _refuse(status, campaign_status)


async def plan_post_decision(db: AsyncSession, campaign) -> None:
    """``refuse_if_plan_post_locked``, then release the plan lock at once.

    For a route whose next step is a call to Storage (an upload or a probe):
    the decision is taken under the lock, and the lock is not held across the
    external call. Nothing is written before this point, so the commit only
    ends the read. Sessions keep their objects on commit (``expire_on_commit``
    is off), so the Campaign stays loaded.
    """
    if plan_id(campaign) is None:
        return
    await refuse_if_plan_post_locked(db, campaign)
    await db.commit()


def refuse_if_format_outside_plan(campaign, platform: str, post_format: str) -> None:
    """422 ``POST_FORMAT_NOT_AVAILABLE`` for a week plan post's own platform outside Post, Reel or Video."""
    if plan_id(campaign) is None or platform != lane_platform(campaign):
        return
    if post_format in lane_formats(platform):
        return
    raise HTTPException(
        status_code=422,
        detail={
            "error": {
                "code": "POST_FORMAT_NOT_AVAILABLE",
                "message": (
                    f"{format_display_name(post_format)} is not available for a week plan "
                    f"{platform_display_name(platform)} post."
                ),
                "detail": {},
            }
        },
    )
