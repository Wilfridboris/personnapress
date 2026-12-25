"""Staged media for "Post my media" (Story 34-29, batch 10).

Files are stored BEFORE any Campaign exists and have no ``media_items`` row
(``media_items.campaign_id`` is NOT NULL; no migration). Each staged file is
described by a server-signed token instead (the app's JWT signing, HS256 with
``JWT_SECRET``), so later calls trust only the token, never facts the browser
sends.

Paths (chosen by the server, never by the browser):

- Images: ``article-images/{client_id}/media-staging/{uuid}_{stem}{ext}``,
  checked with the existing image rules (JPEG, PNG, WebP, magic bytes, 5 MB).
- Videos: ``campaign-videos/media-staging/{client_id}/{uuid}.{ext}``, uploaded
  with a resumable signed upload, then probed with the existing video
  verification (``video_assets.verify_stored_video``); the verified facts go
  into the token.

Token claims (``typ`` is checked, so a session cookie is never a staging token
and a staging token is never a session: it carries no ``user_id`` claim):

``{typ: "media_staging", st: "pending" | "ready", sid, cid, uid, kind,
bucket, path, name, exp}``, plus ``url`` for an image, ``declared_bytes`` for a
pending video and ``video`` (the verified facts) for a ready video.

Lifetime: 24 hours. A ready video token never outlives the pending token it was
confirmed from, so the stored file (created after signing) always outlives its
token. ``sweep_media_staging`` deletes staged objects older than 24 hours plus
1 hour of grace; creating a Campaign copies the files and deletes the staged
copies.
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import sqlalchemy as sa
from jose import JWTError, jwt
from jose.exceptions import ExpiredSignatureError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import ALGORITHM
from app.db.repositories.models import Client
from app.integrations import supabase_storage
from app.schemas.media_campaign import TOKEN_MAX_CHARS
from app.services import video_assets
from app.services.video_assets import VideoUploadRefused
from app.services.video_constraints import (
    VIDEO_UPLOAD_MIME_TYPES,
    format_bytes,
)

logger = logging.getLogger(__name__)

TOKEN_TYPE = "media_staging"
STATE_PENDING = "pending"
STATE_READY = "ready"
KIND_IMAGE = "image"
KIND_VIDEO = "video"

IMAGE_BUCKET = "article-images"
VIDEO_BUCKET = video_assets.VIDEO_BUCKET
STAGING_FOLDER = "media-staging"

#: How long a staged file (and its token) lives.
STAGING_TTL = timedelta(hours=24)
#: Extra time before the sweeper deletes a staged object.
SWEEP_GRACE = timedelta(hours=1)
#: Clients whose staged images one sweep run looks at (rotates by the hour).
SWEEP_MAX_CLIENTS = 200
#: Client folders of staged videos one sweep run looks at (rotates by the hour).
SWEEP_FOLDER_CAP = 100
#: Listing pages read per staging folder in one sweep run (100 objects a page).
SWEEP_PAGES_PER_FOLDER = 10

#: Caps per batch (one "Post my media" plan or create call).
BATCH_IMAGE_CAP = 20
BATCH_VIDEO_CAP = 5

_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

EXPIRED_MESSAGE = "This file expired. Add it again."
INVALID_MESSAGE = "This file could not be read. Add it again."
FORBIDDEN_MESSAGE = "This file belongs to another account or Client. Add it again."
MISSING_MESSAGE = EXPIRED_MESSAGE
WRONG_STATE_MESSAGE = "This video is still being checked. Wait until it is ready."
STORAGE_UNAVAILABLE_MESSAGE = "We could not store this image right now. Try again in a moment."


class StagingRefused(Exception):
    """A plain, user-facing refusal: ``code`` for the API, ``status`` the HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422, tokens: Optional[list[str]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        #: For ``STAGED_FILE_EXPIRED``: the exact token strings that expired or are gone.
        self.tokens = list(tokens or [])


def expired_refusal(tokens: list[str]) -> StagingRefused:
    """410 ``STAGED_FILE_EXPIRED`` naming the token strings that expired or whose file is gone."""
    return StagingRefused("STAGED_FILE_EXPIRED", EXPIRED_MESSAGE, 410, tokens=tokens)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ── Paths ────────────────────────────────────────────────────────────────────


def image_prefix(client_id: uuid.UUID) -> str:
    return f"{client_id}/{STAGING_FOLDER}"


def video_prefix(client_id: uuid.UUID) -> str:
    return f"{STAGING_FOLDER}/{client_id}"


def staged_image_path(client_id: uuid.UUID, staged_id: uuid.UUID, stem: str, ext: str) -> str:
    return f"{image_prefix(client_id)}/{staged_id}_{stem}{ext}"


def staged_video_path(client_id: uuid.UUID, staged_id: uuid.UUID, container: str) -> str:
    return f"{video_prefix(client_id)}/{staged_id}.{container}"


def image_mime_for(path: str) -> str:
    return _IMAGE_MIME.get(os.path.splitext(path.lower())[1], "image/jpeg")


def image_suffix(path: str) -> str:
    """``{stem}{ext}`` of a staged image path (the part after ``{uuid}_``)."""
    base = path.rsplit("/", 1)[-1]
    return base.split("_", 1)[1] if "_" in base else base


# ── Tokens ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StagedFile:
    """The verified claims of a staging token."""

    staged_id: str
    client_id: uuid.UUID
    user_id: uuid.UUID
    kind: str
    state: str
    bucket: str
    path: str
    name: str
    expires_at: datetime
    url: Optional[str] = None
    declared_bytes: Optional[int] = None
    video: Optional[dict] = None
    #: The token string this was read from (named back in a 410).
    token: str = ""

    @property
    def is_video(self) -> bool:
        return self.kind == KIND_VIDEO

    @property
    def is_image(self) -> bool:
        return self.kind == KIND_IMAGE


def _encode(claims: dict) -> str:
    return jwt.encode(claims, settings.JWT_SECRET, algorithm=ALGORITHM)


def sign_token(
    *,
    staged_id: uuid.UUID | str,
    client_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    state: str,
    bucket: str,
    path: str,
    name: str,
    expires_at: datetime,
    url: Optional[str] = None,
    declared_bytes: Optional[int] = None,
    video: Optional[dict] = None,
) -> str:
    claims: dict[str, Any] = {
        "typ": TOKEN_TYPE,
        "st": state,
        "sid": str(staged_id),
        "cid": str(client_id),
        "uid": str(user_id),
        "kind": kind,
        "bucket": bucket,
        "path": path,
        "name": name,
        "exp": expires_at,
    }
    if url is not None:
        claims["url"] = url
    if declared_bytes is not None:
        claims["declared_bytes"] = int(declared_bytes)
    if video is not None:
        claims["video"] = video
    return _encode(claims)


def _expected_prefix(kind: str, client_id: uuid.UUID) -> tuple[str, str]:
    if kind == KIND_IMAGE:
        return IMAGE_BUCKET, image_prefix(client_id) + "/"
    return VIDEO_BUCKET, video_prefix(client_id) + "/"


def read_token(
    token: str,
    *,
    client_id: uuid.UUID,
    user_id: uuid.UUID,
    allow_expired: bool = False,
) -> StagedFile:
    """Verify a staging token for this Client and user, or refuse plainly.

    Signature, type and shape are checked first (422 ``STAGED_FILE_INVALID``),
    then the owner (403 ``STAGED_FILE_FORBIDDEN`` for another user's or
    Client's token), then the expiry (410 ``STAGED_FILE_EXPIRED``) unless
    ``allow_expired`` (a delete of an expired file is still allowed).
    """
    if not isinstance(token, str) or not token or len(token) > TOKEN_MAX_CHARS:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE)
    expired = False
    try:
        claims = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    except ExpiredSignatureError:
        expired = True
        try:
            claims = jwt.decode(
                token, settings.JWT_SECRET, algorithms=[ALGORITHM], options={"verify_exp": False}
            )
        except JWTError as exc:
            raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE) from exc
    except JWTError as exc:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE) from exc

    if not isinstance(claims, dict) or claims.get("typ") != TOKEN_TYPE:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE)
    kind = claims.get("kind")
    state = claims.get("st")
    if kind not in (KIND_IMAGE, KIND_VIDEO) or state not in (STATE_PENDING, STATE_READY):
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE)
    try:
        token_client = uuid.UUID(str(claims.get("cid")))
        token_user = uuid.UUID(str(claims.get("uid")))
    except (TypeError, ValueError) as exc:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE) from exc
    if token_client != client_id or token_user != user_id:
        raise StagingRefused("STAGED_FILE_FORBIDDEN", FORBIDDEN_MESSAGE, 403)

    bucket, prefix = _expected_prefix(kind, client_id)
    path = claims.get("path")
    if claims.get("bucket") != bucket or not isinstance(path, str) or not path.startswith(prefix) or ".." in path:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE)
    if expired and not allow_expired:
        raise expired_refusal([token])

    exp = claims.get("exp")
    expires_at = datetime.fromtimestamp(int(exp), tz=timezone.utc) if isinstance(exp, (int, float)) else utc_now()
    video = claims.get("video") if isinstance(claims.get("video"), dict) else None
    declared = claims.get("declared_bytes")
    return StagedFile(
        staged_id=str(claims.get("sid") or ""),
        client_id=token_client,
        user_id=token_user,
        kind=kind,
        state=state,
        bucket=bucket,
        path=path,
        name=str(claims.get("name") or ""),
        expires_at=expires_at,
        url=claims.get("url") if isinstance(claims.get("url"), str) else None,
        declared_bytes=int(declared) if isinstance(declared, int) else None,
        video=video,
        token=token,
    )


def read_ready_tokens(tokens: list[str], *, client_id: uuid.UUID, user_id: uuid.UUID) -> list[StagedFile]:
    """Verify an ordered batch: every token ready, no duplicates, within the batch caps."""
    if not tokens:
        raise StagingRefused("NO_MEDIA", "Add at least one image or video.")
    files: list[StagedFile] = []
    expired: list[str] = []
    for t in tokens:
        try:
            files.append(read_token(t, client_id=client_id, user_id=user_id))
        except StagingRefused as exc:
            if exc.code != "STAGED_FILE_EXPIRED":
                raise
            expired.append(t)
    if expired:
        # Every expired token in one answer, so the tray can mark each file.
        raise expired_refusal(expired)
    for f in files:
        if f.state != STATE_READY:
            raise StagingRefused("STAGED_VIDEO_NOT_READY", WRONG_STATE_MESSAGE, 409)
    ids = [f.staged_id for f in files]
    if len(set(ids)) != len(ids) or len({f.path for f in files}) != len(files):
        raise StagingRefused("MEDIA_DUPLICATE", "Each file can be added only once.")
    images = sum(1 for f in files if f.is_image)
    videos = sum(1 for f in files if f.is_video)
    if images > BATCH_IMAGE_CAP:
        raise StagingRefused(
            "MEDIA_TOO_MANY", f"You can post at most {BATCH_IMAGE_CAP} images at once. Remove {images - BATCH_IMAGE_CAP}."
        )
    if videos > BATCH_VIDEO_CAP:
        raise StagingRefused(
            "MEDIA_TOO_MANY", f"You can post at most {BATCH_VIDEO_CAP} videos at once. Remove {videos - BATCH_VIDEO_CAP}."
        )
    return files


# ── Images ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StagedImage:
    token: str
    url: str
    name: str
    expires_at: datetime
    staged_id: str


async def stage_image(
    *,
    client_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: Optional[str],
    file_bytes: bytes,
    ext: str,
    staged_id: Optional[uuid.UUID] = None,
) -> StagedImage:
    """Store already-validated image bytes in the staging folder and sign its token.

    A caller that must find the file again, whatever happens here, chooses its ``staged_id``.
    """
    from app.routers.images import _slugify_filename

    staged_id = staged_id or uuid.uuid4()
    stem = _slugify_filename(Path(filename).stem if filename else "image")
    path = staged_image_path(client_id, staged_id, stem, ext)
    try:
        await supabase_storage.upload_file(IMAGE_BUCKET, path, file_bytes, public=True)
    except Exception as exc:
        logger.warning("media staging image upload failed client=%s: %s", client_id, type(exc).__name__)
        raise StagingRefused("STORAGE_UNAVAILABLE", STORAGE_UNAVAILABLE_MESSAGE, 503) from exc
    url = supabase_storage.public_object_url(IMAGE_BUCKET, path)
    name = video_assets.clean_filename(filename or f"image{ext}")
    expires_at = utc_now() + STAGING_TTL
    token = sign_token(
        staged_id=staged_id, client_id=client_id, user_id=user_id, kind=KIND_IMAGE, state=STATE_READY,
        bucket=IMAGE_BUCKET, path=path, name=name, expires_at=expires_at, url=url,
    )
    return StagedImage(token=token, url=url, name=name, expires_at=expires_at, staged_id=str(staged_id))


# ── Videos ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StagedVideoUpload:
    staged_id: str
    upload_token: str
    ticket: dict
    expires_at: datetime


async def sign_video(
    *,
    client_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    content_type: str,
    byte_size: int,
) -> StagedVideoUpload:
    """Check type and size, then sign one resumable upload to a server-chosen staging path.

    Returns the ticket for the browser and a pending token that the confirm
    route needs (it holds the path and the declared size). Raises
    ``VideoUploadRefused`` with the existing plain messages.
    """
    container = video_assets._container_for(filename, content_type)
    cap = video_assets.max_upload_bytes()
    if byte_size <= 0:
        raise VideoUploadRefused("VIDEO_EMPTY", "This file is empty. Choose a video file.")
    if byte_size > cap:
        raise VideoUploadRefused(
            "VIDEO_TOO_LARGE", f"This video is {format_bytes(byte_size)}. Videos can be at most {format_bytes(cap)}."
        )
    staged_id = uuid.uuid4()
    path = staged_video_path(client_id, staged_id, container)
    mime_type = next(m for m, c in VIDEO_UPLOAD_MIME_TYPES.items() if c == container)
    try:
        await supabase_storage.ensure_public_bucket(
            VIDEO_BUCKET, file_size_limit=cap, allowed_mime_types=sorted(VIDEO_UPLOAD_MIME_TYPES)
        )
        signed = await supabase_storage.create_signed_upload(VIDEO_BUCKET, path)
    except supabase_storage.StorageNotConfigured as exc:
        raise VideoUploadRefused("STORAGE_UNAVAILABLE", "Video uploads are not available right now.", 503) from exc
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("media staging video sign failed client=%s: %s", client_id, type(exc).__name__)
        raise VideoUploadRefused(
            "STORAGE_UNAVAILABLE", "We could not start the upload. Try again in a moment.", 503
        ) from exc
    expires_at = utc_now() + STAGING_TTL
    ticket = {
        "endpoint": supabase_storage.resumable_upload_endpoint(),
        "bucket": VIDEO_BUCKET,
        "object_name": path,
        "token": signed,
        "content_type": mime_type,
        "chunk_size": supabase_storage.TUS_CHUNK_SIZE,
        "expires_at": expires_at,
        "api_key": settings.SUPABASE_ANON_KEY or None,
    }
    upload_token = sign_token(
        staged_id=staged_id, client_id=client_id, user_id=user_id, kind=KIND_VIDEO, state=STATE_PENDING,
        bucket=VIDEO_BUCKET, path=path, name=video_assets.clean_filename(filename), expires_at=expires_at,
        declared_bytes=byte_size,
    )
    return StagedVideoUpload(staged_id=str(staged_id), upload_token=upload_token, ticket=ticket, expires_at=expires_at)


#: Verified facts kept in a ready video token (the source object's ETag and
#: probe bookkeeping do not describe the copy).
_DROP_FACTS = ("etag", "probe_bytes_read")


@dataclass(frozen=True)
class StagedVideo:
    token: str
    name: str
    facts: dict
    expires_at: datetime


async def confirm_video(
    *, staged: StagedFile, staged_id: str
) -> StagedVideo:
    """Probe the stored staging object and sign a ready token with its verified facts.

    ``staged`` is the verified pending token. A refused file is deleted (the
    caller re-raises the plain message); a temporary storage error keeps it so
    the confirm can be retried.
    """
    if not staged.is_video or staged.state != STATE_PENDING or staged.staged_id != staged_id:
        raise StagingRefused("STAGED_FILE_INVALID", INVALID_MESSAGE)
    try:
        facts = await video_assets.verify_stored_video(VIDEO_BUCKET, staged.path, declared_bytes=staged.declared_bytes)
    except VideoUploadRefused as exc:
        if not exc.retryable:
            await delete_staged_object(staged.bucket, staged.path)
        raise
    kept = {k: v for k, v in facts.items() if k not in _DROP_FACTS}
    # Never outlive the pending token: the object was created after signing,
    # so the sweep (created_at + TTL + grace) always comes after this expiry.
    expires_at = min(staged.expires_at, utc_now() + STAGING_TTL)
    token = sign_token(
        staged_id=staged.staged_id, client_id=staged.client_id, user_id=staged.user_id, kind=KIND_VIDEO,
        state=STATE_READY, bucket=VIDEO_BUCKET, path=staged.path, name=staged.name, expires_at=expires_at,
        video=kept,
    )
    return StagedVideo(token=token, name=staged.name, facts=kept, expires_at=expires_at)


# ── Delete and sweep ─────────────────────────────────────────────────────────


async def delete_staged_object(bucket: str, path: str) -> bool:
    """Delete one staged object (best effort). True when the delete call succeeded."""
    try:
        await supabase_storage.delete_file(bucket, path)
        return True
    except Exception as exc:  # best effort
        logger.warning("media staging delete failed bucket=%s: %s", bucket, type(exc).__name__)
        return False


async def delete_staged_files(files: list[StagedFile]) -> None:
    for f in files:
        await delete_staged_object(f.bucket, f.path)


def _parse_time(value) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


async def sweep_folder(bucket: str, prefix: str, cutoff: datetime, *, oldest_first: bool = False) -> int:
    """Delete the stale objects of one folder, reading up to ``SWEEP_PAGES_PER_FOLDER`` pages.

    With ``oldest_first`` the stale ones are always in those pages, however
    many newer ones the folder holds. All pages are listed first, then
    deleted, so deleting never shifts a page that is still to be read.
    """
    page_size = supabase_storage.LIST_PAGE_MAX
    stale: list[str] = []
    for page in range(SWEEP_PAGES_PER_FOLDER):
        try:
            entries = await supabase_storage.list_objects_page(
                bucket, prefix, limit=page_size, offset=page * page_size,
                **({"oldest_first": True} if oldest_first else {}),
            )
        except Exception as exc:
            logger.warning("media staging sweep: could not list a folder: %s", type(exc).__name__)
            break
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("name") or entry.get("id") is None:
                continue  # a folder, not an object
            created = _parse_time(entry.get("created_at"))
            if created is not None and created <= cutoff:
                stale.append(f"{prefix}/{entry['name']}")
        if len(entries) < page_size:
            break
    removed = 0
    for path in stale:
        if await delete_staged_object(bucket, path):
            removed += 1
    return removed


def _rotating_offset(now: datetime, total: int, window: int) -> int:
    """Where this hour's slice starts, so every item is reached within a few runs."""
    if total <= window:
        return 0
    hour = int(now.timestamp() // 3600)
    return (hour * window) % total


async def _video_folders(now: datetime) -> list[str]:
    """This hour's slice of the Client folders under ``campaign-videos/media-staging``."""
    page_size = supabase_storage.LIST_PAGE_MAX
    names: list[str] = []
    offset = 0
    # Count the folders (bounded), then take a rotating window of them.
    for _ in range(SWEEP_PAGES_PER_FOLDER * 10):
        try:
            entries = await supabase_storage.list_objects_page(
                VIDEO_BUCKET, STAGING_FOLDER, limit=page_size, offset=offset
            )
        except Exception as exc:
            logger.warning("media staging sweep: could not list video folders: %s", type(exc).__name__)
            break
        names.extend(
            e["name"] for e in entries if isinstance(e, dict) and e.get("name") and e.get("id") is None
        )
        if len(entries) < page_size:
            break
        offset += page_size
    start = _rotating_offset(now, len(names), SWEEP_FOLDER_CAP)
    window = names[start:start + SWEEP_FOLDER_CAP]
    if len(window) < SWEEP_FOLDER_CAP and len(names) > SWEEP_FOLDER_CAP:
        window += names[: SWEEP_FOLDER_CAP - len(window)]
    return window


async def sweep_media_staging(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Delete staged objects older than ``STAGING_TTL + SWEEP_GRACE``; returns how many.

    Videos: a slice of up to ``SWEEP_FOLDER_CAP`` Client folders under
    ``campaign-videos/media-staging`` that rotates by the hour. Images: ``article-images/{client_id}/media-staging`` for a
    bounded slice of Clients that rotates by the hour, so every Client is
    reached within a few runs however many there are. Each folder is read
    page by page (bounded). A listing failure skips that folder.
    """
    now = now or utc_now()
    cutoff = now - STAGING_TTL - SWEEP_GRACE
    removed = 0

    for name in await _video_folders(now):
        removed += await sweep_folder(VIDEO_BUCKET, f"{STAGING_FOLDER}/{name}", cutoff)

    total = int((await db.execute(sa.select(sa.func.count()).select_from(Client))).scalar_one_or_none() or 0)
    if total:
        offset = _rotating_offset(now, total, SWEEP_MAX_CLIENTS)
        result = await db.execute(
            sa.select(Client.id).order_by(Client.id).offset(offset).limit(SWEEP_MAX_CLIENTS)
        )
        for client_id in result.scalars().all():
            removed += await sweep_folder(IMAGE_BUCKET, image_prefix(client_id), cutoff)
    if removed:
        logger.info("media staging sweep removed %d object(s)", removed)
    return removed


__all__ = [
    "BATCH_IMAGE_CAP",
    "BATCH_VIDEO_CAP",
    "StagedFile",
    "StagingRefused",
    "TOKEN_MAX_CHARS",
    "confirm_video",
    "expired_refusal",
    "delete_staged_files",
    "read_ready_tokens",
    "read_token",
    "sign_video",
    "stage_image",
    "sweep_media_staging",
]
