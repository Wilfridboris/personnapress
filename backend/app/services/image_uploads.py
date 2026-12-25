"""Images an agent brings: which type they really are, a signed upload, and adding one to a Campaign.

The web app sends images through the API. An agent that can send a file sends
it to Storage instead, with one signed PUT:

1. ``sign_upload`` returns the request for one server-chosen path in the
   private ``image-uploads`` bucket, in a folder of the person's own, and a
   token signed by us that names the path, the person, the Client and, when
   there is one, the Campaign. There is no database row.
2. The agent sends the file. Nobody can open it: it has not been checked.
3. ``read_uploaded`` reads it back and decides the type from its content. The
   caller then stages it or adds it to the Campaign, as a public file, and
   deletes the private one.

An upload that is never confirmed is swept a few hours later.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import httpx
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import ALGORITHM
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.media_items import (
    MEDIA_POOL_MAX_ITEMS,
    append_media_item,
    count_media_items,
    list_media_items_for_campaign,
    lock_campaign_media,
)
from app.db.repositories.models import Campaign, MediaItem
from app.integrations import supabase_storage
from app.services.campaign_review import is_editable, lock_status
from app.services.media_staging import StagingRefused, delete_staged_object, sweep_folder, utc_now
from app.services.video_assets import clean_filename

logger = logging.getLogger(__name__)

UPLOAD_BUCKET = "image-uploads"
UPLOAD_FOLDER = "unchecked"
TOKEN_TYPE = "image_upload"
IMAGE_MIME_TYPES = ("image/jpeg", "image/png", "image/webp")
#: Storage takes the file for two hours after signing. The token lives longer, so a late file can still be confirmed.
UPLOAD_MINUTES = 120
TOKEN_TTL = timedelta(hours=3)
SWEEP_GRACE = timedelta(hours=1)
#: Pages of people's folders one sweep reads. More than ever send images within a few hours.
SWEEP_FOLDER_PAGES = 100

INVALID_TOKEN_MESSAGE = "This upload is not valid here or has expired. Start the image upload again."
NOT_UPLOADED_MESSAGE = (
    "There is no uploaded image to check. Send the file first: the PUT request must answer 200. It is refused when the "
    "file is over 5 MB, is not a PNG, JPG or WEBP image, or is sent more than two hours after the start."
)
TOKEN_GIVEN_MESSAGE = (
    " If you confirmed this upload before, use the media_token you got then, or start the image upload again."
)
ADDED_BEFORE_MESSAGE = " If you confirmed this upload before, the image was already added to the Campaign."
EMPTY_MESSAGE = "The uploaded file is empty. Start the image upload again."
WRONG_TYPE_MESSAGE = "This file is not a PNG, JPG or WEBP image, so it was removed."
TOO_LARGE_MESSAGE = "Images can be at most 5 MB. This file is larger, so it was removed."
UNAVAILABLE_MESSAGE = "Image uploads are not available right now. Try again in a moment."
CAMPAIGN_GONE_MESSAGE = "This Campaign does not exist any more, so nothing was added."
NOT_EDITABLE_MESSAGE = "Images cannot change for this Campaign in its current state."


def is_whole_image(ext: str, data: bytes) -> bool:
    """Whether an image reaches its own end. Bytes after it do not matter."""
    if ext == ".webp":
        return len(data) >= 8 + int.from_bytes(data[4:8], "little")
    return _png_ends(data) if ext == ".png" else _jpg_ends(data)


def _png_ends(data: bytes) -> bool:
    at = 8
    while at + 12 <= len(data):
        length, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        at += 12 + length
        if kind == b"IEND":
            return at <= len(data)
    return False


def _jpg_ends(data: bytes) -> bool:
    """Goes from mark to mark up to the end mark, over each part that has a length: a thumbnail in one has its own end."""
    at = 2
    while (at := data.find(b"\xff", at)) != -1 and at + 1 < len(data):
        mark = data[at + 1]
        if mark == 0xD9:
            return True
        if mark == 0xFF:  # a filler
            at += 1
        elif mark <= 0x01 or 0xD0 <= mark <= 0xD8:  # a plain FF byte in the picture, or a mark on its own
            at += 2
        else:
            at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
    return False


def max_image_bytes() -> int:
    from app.routers.images import MAX_IMAGE_SIZE

    return MAX_IMAGE_SIZE


def image_ext(data: bytes) -> Optional[str]:
    """``.png``, ``.jpg`` or ``.webp`` from the first bytes, or None for anything else."""
    from app.routers.images import _check_magic

    return next((ext for ext in (".png", ".jpg", ".webp") if _check_magic(ext, data)), None)


# ── Signed upload ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ImageUpload:
    """What an upload token names."""

    upload_id: str
    path: str
    name: str
    for_campaign: bool


async def sign_upload(
    *,
    user_id: uuid.UUID,
    client_id: uuid.UUID,
    campaign_id: Optional[uuid.UUID],
    filename: str,
    content_type: str,
) -> tuple[dict, str]:
    """The one PUT request that stores the file, and the token that confirms it."""
    upload_id = uuid.uuid4()
    path = _upload_path(user_id, upload_id)
    try:
        await supabase_storage.ensure_private_bucket(
            UPLOAD_BUCKET, file_size_limit=max_image_bytes(), allowed_mime_types=list(IMAGE_MIME_TYPES)
        )
        url = await supabase_storage.create_signed_upload_url(UPLOAD_BUCKET, path, upsert=False)
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("image upload sign failed client=%s: %s", client_id, type(exc).__name__)
        raise StagingRefused("STORAGE_UNAVAILABLE", UNAVAILABLE_MESSAGE, 503) from exc
    token = jwt.encode(
        {
            "typ": TOKEN_TYPE, "sid": str(upload_id), "uid": str(user_id), "cid": str(client_id),
            "gid": str(campaign_id) if campaign_id else None, "name": clean_filename(filename),
            "exp": utc_now() + TOKEN_TTL,
        },
        settings.JWT_SECRET, algorithm=ALGORITHM,
    )
    request = {
        "method": "PUT", "url": url, "headers": {"Content-Type": content_type}, "expires_in_minutes": UPLOAD_MINUTES,
    }
    return request, token


def _upload_path(user_id: uuid.UUID, upload_id: uuid.UUID) -> str:
    return f"{UPLOAD_FOLDER}/{user_id}/{upload_id}"


def read_upload_token(
    token: str, *, user_id: uuid.UUID, client_id: uuid.UUID, campaign_id: Optional[uuid.UUID]
) -> ImageUpload:
    """Verify an upload token for exactly this person and target, or refuse plainly (422)."""
    try:
        claims = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
        wanted = (TOKEN_TYPE, str(user_id), str(client_id), str(campaign_id) if campaign_id else None)
        if tuple(claims.get(k) for k in ("typ", "uid", "cid", "gid")) != wanted:
            raise ValueError("another target")
        upload_id = uuid.UUID(claims["sid"])
    except (JWTError, KeyError, TypeError, ValueError) as exc:
        raise StagingRefused("IMAGE_UPLOAD_INVALID", INVALID_TOKEN_MESSAGE) from exc
    return ImageUpload(
        upload_id=str(upload_id), path=_upload_path(user_id, upload_id), name=str(claims.get("name") or "image"),
        for_campaign=campaign_id is not None,
    )


async def read_uploaded(upload: ImageUpload) -> tuple[bytes, str, str]:
    """The stored file as ``(bytes, ext, name)``. A file that is no image we take is deleted and refused (422)."""
    limit = max_image_bytes()
    try:
        # One bounded read, whatever the size of the stored file.
        stored = await supabase_storage.read_range(UPLOAD_BUCKET, upload.path, 0, limit + 1)
    except supabase_storage.StorageObjectMissing as exc:
        # Storage gives the same answer for no file and for an empty one.
        if await _is_stored(upload.path):
            await discard_upload(upload)
            raise StagingRefused("IMAGE_EMPTY", EMPTY_MESSAGE) from exc
        before = ADDED_BEFORE_MESSAGE if upload.for_campaign else TOKEN_GIVEN_MESSAGE
        raise StagingRefused("IMAGE_NOT_UPLOADED", NOT_UPLOADED_MESSAGE + before) from exc
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("image upload read failed: %s", type(exc).__name__)
        raise StagingRefused("STORAGE_UNAVAILABLE", UNAVAILABLE_MESSAGE, 503) from exc
    if stored.total_size > limit:
        await discard_upload(upload)
        raise StagingRefused("IMAGE_TOO_LARGE", TOO_LARGE_MESSAGE)
    ext = image_ext(stored.data)
    if ext is None:
        await discard_upload(upload)
        raise StagingRefused("IMAGE_TYPE_NOT_ALLOWED", WRONG_TYPE_MESSAGE)
    return stored.data, ext, f"{Path(upload.name).stem or 'image'}{ext}"


async def _is_stored(path: str) -> bool:
    try:
        return await supabase_storage.object_info(UPLOAD_BUCKET, path) is not None
    except (httpx.HTTPError, RuntimeError):
        return False


async def discard_upload(upload: ImageUpload) -> None:
    await delete_staged_object(UPLOAD_BUCKET, upload.path)


async def sweep_image_uploads(now: Optional[datetime] = None) -> int:
    """Delete uploads nobody confirmed while their token was valid. Returns how many.

    Every person's folder, the oldest files first. A folder is there only
    while it holds files, so this list stays as short as the last hours were
    busy.
    """
    cutoff = (now or utc_now()) - TOKEN_TTL - SWEEP_GRACE
    page_size, folders = supabase_storage.LIST_PAGE_MAX, []
    for page in range(SWEEP_FOLDER_PAGES):
        entries = await supabase_storage.list_objects_page(
            UPLOAD_BUCKET, UPLOAD_FOLDER, limit=page_size, offset=page * page_size
        )
        folders += [e["name"] for e in entries if e.get("name") and e.get("id") is None]
        if len(entries) < page_size:
            break
    removed = 0
    for name in folders:
        removed += await sweep_folder(UPLOAD_BUCKET, f"{UPLOAD_FOLDER}/{name}", cutoff, oldest_first=True)
    return removed


# ── Into a Campaign ──────────────────────────────────────────────────────────


async def confirmed_item(db: AsyncSession, campaign_id: uuid.UUID, upload_id: str) -> Optional[MediaItem]:
    """The image this upload already became, when it was confirmed before."""
    items = await list_media_items_for_campaign(db, campaign_id)
    return next((i for i in items if (i.meta or {}).get("upload_id") == upload_id), None)


async def has_place_for_image(db: AsyncSession, campaign_id: uuid.UUID) -> bool:
    """A first look, without a lock: ``append_campaign_image`` decides."""
    return await count_media_items(db, campaign_id) < MEDIA_POOL_MAX_ITEMS


async def append_campaign_image(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    url: str,
    *,
    problem: Optional[Callable[[Campaign], Optional[str]]] = None,
    upload_id: Optional[str] = None,
) -> MediaItem:
    """Add a stored image to the Campaign's media, if the Campaign may change now. Never touches a post.

    Everything is checked again under the locks: the file took a while to get
    here. ``problem`` adds a caller's own reason to refuse. Does not commit,
    and deletes no file: on any error the caller removes the stored image.
    """
    from app.routers.plan_post_guard import refuse_if_plan_post_locked

    campaign = await get_campaign(db, campaign_id)
    if campaign is None:
        raise StagingRefused("CAMPAIGN_NOT_FOUND", CAMPAIGN_GONE_MESSAGE, 404)
    await refuse_if_plan_post_locked(db, campaign)
    await lock_campaign_media(db, campaign_id)
    await lock_status(db, campaign)
    refusal = None
    if problem is not None:
        await db.refresh(campaign, attribute_names=["scheduled_at"])
        refusal = problem(campaign)
    if refusal is None and not is_editable(campaign):
        refusal = NOT_EDITABLE_MESSAGE
    if refusal is not None:
        raise StagingRefused("CAMPAIGN_NOT_EDITABLE", refusal, 409)
    if upload_id and (known := await confirmed_item(db, campaign_id, upload_id)):
        return known
    if await count_media_items(db, campaign_id) >= MEDIA_POOL_MAX_ITEMS:
        raise StagingRefused(
            "MEDIA_POOL_FULL",
            f"A Campaign can hold at most {MEDIA_POOL_MAX_ITEMS} images. Remove one, then try this again.",
        )
    item = await append_media_item(db, campaign_id=campaign_id, client_id=campaign.client_id, url=url)
    if upload_id:
        item.meta = {"upload_id": upload_id}
        db.add(item)
    return item
