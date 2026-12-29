"""GET /clients/{client_id}/dashboard: the Dashboard summary for one Client."""
import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.campaign import ORIGIN_TYPES, CampaignOrigin, CampaignResponse


class DashboardNeedsReview(BaseModel):
    """Campaigns waiting for review (not while they are still being written)."""

    items: list[CampaignResponse] = Field(default_factory=list)
    total: int = 0


class DashboardArticle(BaseModel):
    """The scheduled Blog article of a Going out next row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str


class DashboardScheduledItem(BaseModel):
    """What goes out at one time: a Campaign's social posts, its Blog, both, or an article of its own.

    ``campaign`` is None for an article written directly in Blog. ``article``
    is set when the Blog goes out, and ``platforms`` then has ``headless``.
    ``has_social_posts`` says whether the Campaign's social posts go out: their
    platforms can be unknown, so do not tell it from ``platforms``.
    """

    campaign: Optional[CampaignResponse] = None
    article: Optional[DashboardArticle] = None
    scheduled_at: datetime
    platforms: list[str] = Field(default_factory=list)
    has_social_posts: bool = False


class DashboardCampaignTitle(BaseModel):
    """The Campaign fields the frontend reads to name a Campaign."""

    model_config = ConfigDict(from_attributes=True)

    blog_html: Optional[str] = None
    x_post: Optional[str] = None
    linkedin_post: Optional[str] = None
    facebook_post: Optional[str] = None
    instagram_caption: Optional[str] = None
    threads_post: Optional[str] = None
    origin: Optional[CampaignOrigin] = None

    @field_validator("origin", mode="before")
    @classmethod
    def _origin_or_none(cls, value):
        # Same rule as CampaignResponse: only a stored clip or media origin is shown.
        if isinstance(value, dict) and value.get("type") in ORIGIN_TYPES:
            return value
        if isinstance(value, BaseModel) and getattr(value, "type", None) in ORIGIN_TYPES:
            return value
        return None


class DashboardRecentResult(BaseModel):
    """One published post (a published campaign_posts row)."""

    campaign_id: uuid.UUID
    campaign: DashboardCampaignTitle
    platform: str
    post_format: str
    published_at: Optional[datetime] = None
    permalink: Optional[str] = None


class DashboardResponse(BaseModel):
    has_campaigns: bool
    needs_review: DashboardNeedsReview = Field(default_factory=DashboardNeedsReview)
    going_out_next: list[DashboardScheduledItem] = Field(default_factory=list)
    recent_results: list[DashboardRecentResult] = Field(default_factory=list)
