"""Format and video of each week plan post (batch 13, s40).

A Plan My Week post is a full Campaign, so its format lives in that
Campaign's ``campaign_posts`` leg for the post's own platform and its video in
that Campaign's ``media_items`` (set through the shipped Campaign routes). This
module only reads them for the week plan review and for approve:

- ``load_post_video_states`` reads every post's active leg and selected video
  in two queries and builds the review fields (``platform``, ``post_format``,
  ``video``, ``fit``, ``video_formats``).
- ``approval_video_reasons`` runs the shipped selection validation
  (``video_item_violations``, the body of ``video_selection_violations``) on
  the items already loaded, for every post whose format takes a video, so
  approve can leave a post with no ready or no fitting video unscheduled
  without one query per post.

No limit is written here: fit comes from ``video_assets.fits_for_meta`` and
``pre_publish_validation``, which read ``video_constraints``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaign_posts import pick_active_campaign_post
from app.db.repositories.models import CampaignPost, MediaItem, PostFormat
from app.services.post_formats import (
    available_formats,
    is_single_video_format,
    media_post_subject,
)
from app.services.pre_publish_validation import video_item_violations
from app.services.roadmap import campaign_lane
from app.services.video_assets import fits_for_meta
from app.services.video_removed import is_removed

logger = logging.getLogger(__name__)

# The publish platform of each week plan lane, as the review names it.
LANE_PLATFORM: dict[str, str] = {
    "blog_full": "blog",
    "linkedin": "linkedin",
    "x": "x",
    "instagram": "instagram",
    "facebook": "facebook_page",
}

_FEED = PostFormat.feed.value


def lane_platform(campaign) -> Optional[str]:
    """The platform a week plan post is written for: linkedin, x, facebook_page, instagram or blog.

    None (with a warning) for a post with no text of any lane: it is never
    taken for an X post, and it offers Post only.
    """
    lane = campaign_lane(campaign)
    if lane == "x" and getattr(campaign, "x_post", None) is None:
        lane = None
    platform = LANE_PLATFORM.get(lane) if lane else None
    if platform is None:
        logger.warning("week plan post campaign=%s has no known lane", getattr(campaign, "id", None))
    return platform


def lane_formats(platform: Optional[str]) -> list[str]:
    """The formats a week plan post may switch to: Post, plus the lane's one-video format.

    Instagram and Facebook give ``["feed", "reel"]``, X and LinkedIn
    ``["feed", "video"]``, the blog ``["feed"]``. Read from the Post Format
    allow-list, so a week plan never offers Carousel, Story, Document, Poll or
    Thread. An unknown lane (None) offers Post only.
    """
    if not platform or platform == "blog":
        return [_FEED]
    return [_FEED] + [
        fmt.value for fmt in available_formats(platform) if is_single_video_format(platform, fmt)
    ]


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item)


@dataclass
class PostVideoState:
    """The review fields of one week plan post."""

    platform: Optional[str]
    post_format: str = _FEED
    video_formats: list[str] = field(default_factory=lambda: [_FEED])
    video: Optional[dict] = None
    fit: Optional[dict] = None
    # The active leg's selection (media_refs) when its format takes a video.
    media_refs: Optional[list[str]] = None
    # The selected item (any media type) keyed by id, for the approval check.
    items: dict = field(default_factory=dict)

    @property
    def takes_video(self) -> bool:
        return self.media_refs is not None


def _video_payload(item: MediaItem) -> dict:
    meta = item.meta if isinstance(item.meta, dict) else {}
    return {
        "id": str(item.id),
        "url": item.url or None,
        "thumbnail_url": meta.get("thumbnail_url"),
        "status": meta.get("status", "pending"),
        "duration_seconds": meta.get("duration_seconds"),
        "width": meta.get("width"),
        "height": meta.get("height"),
    }


def _fit_payload(item: MediaItem, platform: str, post_format: str) -> Optional[dict]:
    """``{fits, messages, blocker}`` for a ready video in its format, else None."""
    meta = item.meta if isinstance(item.meta, dict) else None
    fits = fits_for_meta(meta, [(platform, post_format)])
    if not fits:
        return None
    entry = fits[0]
    return {"fits": entry["fits"], "messages": list(entry["messages"]), "blocker": entry["blocker"]}


def _refs(leg: CampaignPost) -> list[str]:
    refs = leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else []
    return [str(ref) for ref in refs]


def _uuid(value: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def load_post_video_states(db: AsyncSession, campaigns: Iterable) -> dict:
    """``{campaign_id: PostVideoState}`` for the given week plan posts, in two queries."""
    campaigns = list(campaigns)
    if not campaigns:
        return {}
    ids = [c.id for c in campaigns]
    rows = (
        await db.execute(sa.select(CampaignPost).where(CampaignPost.campaign_id.in_(ids)))
    ).scalars().all()
    legs_by_campaign: dict = {}
    for row in rows:
        legs_by_campaign.setdefault(row.campaign_id, []).append(row)

    states: dict = {}
    wanted: dict = {}  # media item id -> campaign id
    for campaign in campaigns:
        platform = lane_platform(campaign)
        state = PostVideoState(platform=platform, video_formats=lane_formats(platform))
        states[campaign.id] = state
        if platform is None or platform == "blog":
            continue
        leg = pick_active_campaign_post(
            [r for r in legs_by_campaign.get(campaign.id, []) if _value(r.platform) == platform]
        )
        if leg is None:
            continue
        state.post_format = _value(leg.post_format)
        if not is_single_video_format(platform, state.post_format):
            continue
        state.media_refs = _refs(leg)
        if len(state.media_refs) == 1:
            item_id = _uuid(state.media_refs[0])
            if item_id is not None:
                wanted[item_id] = campaign.id

    if wanted:
        items = (
            await db.execute(sa.select(MediaItem).where(MediaItem.id.in_(list(wanted))))
        ).scalars().all()
        for item in items:
            campaign_id = wanted.get(item.id)
            # Tenant and pool safety: a ref only counts for its own Campaign.
            if campaign_id is None or item.campaign_id != campaign_id:
                continue
            state = states[campaign_id]
            state.items[item.id] = item
            # A video deleted after it was posted has no address (Story 36-9): the review still shows what it was.
            if (item.media_type or "image") != "video" or not (is_removed(item) or (item.url or "").strip()):
                continue
            state.video = _video_payload(item)
            state.fit = _fit_payload(item, state.platform, state.post_format)
    return states


def approval_video_reason(state: PostVideoState) -> Optional[str]:
    """Why approve must leave this post unscheduled, or None.

    Only for a post whose format takes one video (a Reel or a Video post): no
    video chosen, a video gone, still being checked, or one that does not fit
    the format. The words are the backend's own (``video_item_violations``
    reading ``video_constraints``). A Post (feed) is never checked here.
    """
    if not state.takes_video:
        return None
    refs = state.media_refs or []
    if len(refs) != 1:
        return f"{media_post_subject(state.platform, state.post_format)} needs exactly one video."
    messages = video_item_violations(state.platform, state.post_format, refs, state.items)
    return " ".join(messages) if messages else None


def approval_video_reasons(states: dict) -> dict:
    """``{campaign_id: reason}`` for the loaded posts approve must leave unscheduled."""
    reasons = {}
    for campaign_id, state in states.items():
        reason = approval_video_reason(state)
        if reason:
            reasons[campaign_id] = reason
    return reasons
