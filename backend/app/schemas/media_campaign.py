"""Request and response shapes for Post my media (Stories 34-29 and 34-30, batch 10)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.video_assets import VideoUploadTicket

#: Longest token accepted in a request (a ready video token is about 1.5 KB).
#: ``services.media_staging.read_token`` refuses longer ones too.
TOKEN_MAX_CHARS = 8192
#: Longest note the user may add ("Anything to say about it?").
NOTE_MAX_CHARS = 2000
#: Most files in one batch (20 images plus 5 videos, ``media_staging`` caps).
BATCH_ITEMS_MAX = 25

StagedToken = Annotated[str, Field(min_length=1, max_length=TOKEN_MAX_CHARS)]


class StagedImageResponse(BaseModel):
    """A staged image: keep ``token``; ``url`` is its public preview."""

    token: str
    kind: Literal["image"] = "image"
    url: str
    name: str
    staged_id: str
    expires_at: datetime


class StagedVideoUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    byte_size: int = Field(gt=0)


class StagedVideoUploadResponse(BaseModel):
    """A signed resumable upload. Send ``upload_token`` to the confirm route once the upload ends."""

    staged_id: str
    upload: VideoUploadTicket
    upload_token: str
    expires_at: datetime


class StagedVideoConfirmRequest(BaseModel):
    upload_token: str = Field(min_length=1, max_length=TOKEN_MAX_CHARS)


class StagedVideoResponse(BaseModel):
    """A checked staged video: keep ``token`` (it carries the verified facts)."""

    token: str
    kind: Literal["video"] = "video"
    status: Literal["ready"] = "ready"
    name: str
    staged_id: str
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    expires_at: datetime


class StagedDeleteRequest(BaseModel):
    """A ready token, or a video's pending ``upload_token``."""

    token: str = Field(min_length=1, max_length=TOKEN_MAX_CHARS)


class MediaPlanRequest(BaseModel):
    items: list[StagedToken] = Field(min_length=1, max_length=BATCH_ITEMS_MAX)


class MediaFormatOption(BaseModel):
    post_format: str
    label: str


class MediaPlanRow(BaseModel):
    platform: str
    label: str
    chosen_format: Optional[str] = None
    formats: list[MediaFormatOption] = Field(default_factory=list)
    text_only: bool = False
    reason: Optional[str] = None


class MediaPlatformRef(BaseModel):
    platform: str
    label: str


class MediaPlanResponse(BaseModel):
    platforms: list[MediaPlanRow]
    unconnected: list[MediaPlatformRef]


class MediaPlatformChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(min_length=1, max_length=40)
    post_format: str = Field(min_length=1, max_length=40)


class MediaCampaignCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[StagedToken] = Field(min_length=1, max_length=BATCH_ITEMS_MAX)
    platforms: list[MediaPlatformChoice] = Field(default_factory=list, max_length=10)
    text_only: list[str] = Field(default_factory=list, max_length=10)
    note: str = Field(default="", max_length=NOTE_MAX_CHARS)


class MediaCampaignCreateResponse(BaseModel):
    campaign_id: uuid.UUID
    job_id: uuid.UUID
