import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class SeriesPoint(BaseModel):
    captured_at: datetime
    impressions: Optional[int]
    engagements: Optional[int]


class BestPost(BaseModel):
    published_post_id: uuid.UUID  # the campaign_posts id since Story 36-5a
    campaign_id: uuid.UUID
    platform: Literal["facebook_page", "instagram", "threads", "linkedin"]
    post_format: Optional[str] = None
    trial: Optional[Literal["manual", "auto"]] = None  # an Instagram Trial Reel
    published_at: Optional[datetime] = None
    campaign_title: str
    engagements: Optional[int]
    permalink: Optional[str]


class ClientSummaryResponse(BaseModel):
    client_id: uuid.UUID
    total_impressions: Optional[int]
    total_engagements: Optional[int]
    total_likes: Optional[int]
    total_comments: Optional[int]
    total_shares: Optional[int]
    engagement_rate: Optional[float]  # over the posts that have both numbers
    posts_tracked: int  # with a reading, with numbers or without
    posts_total: int = 0  # every published post on these platforms
    posts_with_impressions: int = 0
    best_post: Optional[BestPost]  # None without a post that has engagements
    freshest_captured_at: Optional[datetime]  # the newest reading with numbers
    last_checked_at: Optional[datetime] = None  # the newest reading, with numbers or without


class PostMetricItem(BaseModel):
    """One published post with its newest numbers.

    Each number is its newest value since the post went out, and ``captured_at``
    the time of the newest reading with numbers. ``unavailable_reason`` and
    ``last_checked_at`` are of the newest reading, so a reason can stand next to
    numbers: they are the last known ones then. Without any reading the reason is
    ``no_snapshot`` (not read yet), ``post_unknown`` (we have no id or time of the
    post, so it is never read) or ``too_old`` (past the reading window). A Story
    that is over and never had numbers is ``story_ended``, and ``last_reason`` has
    the reason of its last reading, unless a reconnect fixed it. ``not_connected``: the platform is not connected
    (any more), so there are no new numbers.

    On Threads ``latest_shares`` is reposts and shares together.
    """
    published_post_id: uuid.UUID  # the campaign_posts id since Story 36-5a
    campaign_id: uuid.UUID
    platform: Literal["facebook_page", "instagram", "threads", "linkedin"]
    post_format: Optional[str] = None
    trial: Optional[Literal["manual", "auto"]] = None  # an Instagram Trial Reel
    published_at: Optional[datetime] = None
    campaign_title: str
    campaign_excerpt: Optional[str]
    latest_impressions: Optional[int]
    latest_engagements: Optional[int]
    latest_likes: Optional[int]
    latest_comments: Optional[int]
    latest_shares: Optional[int]
    latest_reach: Optional[int] = None
    latest_avg_watch_ms: Optional[int] = None
    engagement_rate: Optional[float]
    permalink: Optional[str]
    captured_at: Optional[datetime]
    last_checked_at: Optional[datetime] = None
    series: list[SeriesPoint]
    unavailable_reason: Optional[str]
    last_reason: Optional[str] = None  # only beside ``story_ended``


class ClientPostMetricsResponse(BaseModel):
    client_id: uuid.UUID
    items: list[PostMetricItem]
    freshest_captured_at: Optional[datetime]  # the newest reading with numbers
    last_checked_at: Optional[datetime] = None  # the newest reading, with numbers or without
