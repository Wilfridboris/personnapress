"""Video Asset API shapes (Story 29.2)."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.campaign import VideoLimits


class VideoAssetMetadata(BaseModel):
    """Facts verified on the server from the stored file's byte ranges."""

    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    rotation: int = 0
    container: Optional[str] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    frame_rate: Optional[float] = None
    byte_size: Optional[int] = None
    has_audio: bool = False


class VideoFormatFit(BaseModel):
    """Whether one Video Asset fits one connected video-capable format."""

    platform: str
    post_format: str
    label: str
    fits: bool
    messages: list[str]
    # Set while the format's rules are incomplete (video_format_blocker).
    blocker: Optional[str] = None


class VideoAsset(BaseModel):
    id: str
    # "removed": deleted from our storage after it was posted (Story 36-9). No url, and ``removed_at`` says when.
    status: Literal["pending", "ready", "removed"]
    url: Optional[str] = None
    filename: Optional[str] = None
    created_at: datetime
    expires_at: Optional[datetime] = None
    removed_at: Optional[datetime] = None
    # When a ready video will be deleted. Only while nothing needs it any more; it moves when a post needs it again.
    deletes_at: Optional[datetime] = None
    metadata: Optional[VideoAssetMetadata] = None
    fits: list[VideoFormatFit] = Field(default_factory=list)


class VideoUploadLimits(BaseModel):
    """What the upload control shows before a file is chosen (all numbers from the server)."""

    max_bytes: int
    containers: list[str]
    container_summary: str
    mime_types: list[str]
    extensions: list[str]
    max_items: int


class VideoTargetFormat(BaseModel):
    """A connected video-capable format and its rules (the 29.1 ``video_limits`` payload)."""

    platform: str
    post_format: str
    limits: VideoLimits
    blocker: Optional[str] = None


class VideoAssetListResponse(BaseModel):
    items: list[VideoAsset]
    upload_limits: VideoUploadLimits
    formats: list[VideoTargetFormat]


class VideoUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    byte_size: int = Field(gt=0)
    # A ready video of this campaign this upload replaces: it does not count
    # toward the per-campaign maximum (the panel removes it after confirm).
    replaces_id: Optional[str] = Field(default=None, max_length=64)


class VideoUploadTicket(BaseModel):
    """Everything the browser needs for ONE resumable upload to a server-chosen path."""

    endpoint: str
    bucket: str
    object_name: str
    token: str
    content_type: str
    chunk_size: int
    expires_at: datetime
    api_key: Optional[str] = None


class VideoUploadResponse(BaseModel):
    item: VideoAsset
    upload: VideoUploadTicket
