"""Request and response shapes for media an AI agent brings (Story 35-3)."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.schemas.media_campaign import TOKEN_MAX_CHARS

#: Signed links to a file are long, but not longer than this.
LINK_MAX_CHARS = 8192


class MediaImportRequest(BaseModel):
    """``link`` may carry a secret, so it is a type that never prints itself."""

    model_config = ConfigDict(extra="forbid")

    link: SecretStr = Field(min_length=1, max_length=LINK_MAX_CHARS)


class MediaImportResponse(BaseModel):
    job_id: uuid.UUID


class ImageUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: Literal["image/png", "image/jpeg", "image/webp"]


class SignedImageRequest(BaseModel):
    """The one request that stores the file: send it as the body."""

    method: Literal["PUT"]
    url: str
    headers: dict[str, str]
    expires_in_minutes: int


class ImageUploadResponse(BaseModel):
    upload: SignedImageRequest
    upload_token: str


class ImageUploadConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upload_token: str = Field(min_length=1, max_length=TOKEN_MAX_CHARS)


__all__ = [
    "ImageUploadConfirmRequest", "ImageUploadRequest", "ImageUploadResponse", "MediaImportRequest",
    "MediaImportResponse", "SignedImageRequest",
]
