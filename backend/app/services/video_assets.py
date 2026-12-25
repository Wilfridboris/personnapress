"""User-provided Video Assets: sign, confirm, list, delete, retain (Story 29.2).

Flow (the API never touches video bytes beyond small ranges):

1. ``sign_video_upload``: checks the file name, MIME type and declared size
   against the upload rules in ``video_constraints``, creates a PENDING
   ``media_items`` row (``media_type="video"``, ``meta.status="pending"``,
   ``meta.expires_at``) and returns a signed token for exactly
   ``campaign-videos/{campaign_id}/{item_id}.{ext}`` (the server's path).
2. The browser uploads to Storage with the resumable (TUS) protocol.
3. ``confirm_video_upload``: reads the first range (existence, real size,
   ETag), probes the MP4/MOV boxes within a hard byte budget
   (``mp4_probe``), and on success writes the verified facts to ``meta`` and
   sets ``status="ready"``. Any failure deletes the object and the row.

Retention: rows go with their Campaign (``delete_campaign_children``) and the
objects are removed by prefix after commit (``delete_campaign_videos``); an
upload never confirmed is swept after ``PENDING_UPLOAD_TTL`` by the cleanup
scheduler (``sweep_expired_video_uploads``).
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.db.repositories.campaign_posts import strip_media_ref_from_posts
from app.db.repositories.media_items import VIDEO_MEDIA_TYPE, lock_campaign_media
from app.db.repositories.models import Campaign, MediaItem
from app.db.repositories.platform_connections import get_connections_for_client
from app.integrations import supabase_storage
from app.services.campaign_review import is_editable, lock_status, return_to_review
from app.services.mp4_probe import ProbeError, probe_mp4
from app.services.video_constraints import (
    VIDEO_ASSETS_MAX_PER_CAMPAIGN,
    VIDEO_CONSTRAINTS,
    VIDEO_UPLOAD_CONTAINERS,
    VIDEO_UPLOAD_EXTENSIONS,
    VIDEO_UPLOAD_MIME_TYPES,
    format_bytes,
    upload_container_summary,
    validate_video,
    video_format_blocker,
    video_limits_payload,
    video_metadata_from_meta,
    video_upload_max_bytes,
)

logger = logging.getLogger(__name__)

VIDEO_BUCKET = "campaign-videos"
# A pending upload may take this long before the sweeper removes it. Matches
# how long Supabase keeps a resumable upload URL valid (up to 24 hours).
PENDING_UPLOAD_TTL = timedelta(hours=24)
# Extra time before the sweeper acts, so a confirm racing the expiry wins.
SWEEP_GRACE = timedelta(hours=1)
SWEEP_BATCH = 100
# The first range read: existence, size, ETag and usually the whole index.
_FIRST_RANGE_BYTES = 64 * 1024

STATUS_PENDING = "pending"
STATUS_READY = "ready"
# Epic 29 retro FN-5: a cancelled or refused upload keeps its row as a
# tombstone until its upload link has expired, so the signed token cannot
# land an untracked object and the slot under the video cap is not freed.
STATUS_CANCELLED = "cancelled"


class VideoUploadRefused(Exception):
    """A plain, user-facing refusal; ``code`` is the API error code, ``status`` the HTTP status.

    ``retryable`` is True for a temporary storage error: the stored object is
    kept so the user can confirm again; every other refusal discards it.
    """

    def __init__(self, code: str, message: str, status: int = 422, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def max_upload_bytes() -> int:
    return video_upload_max_bytes(settings.VIDEO_UPLOAD_MAX_BYTES)


def object_prefix(campaign_id: uuid.UUID) -> str:
    return str(campaign_id)


def object_path(campaign_id: uuid.UUID, item_id: uuid.UUID, container: str) -> str:
    return f"{object_prefix(campaign_id)}/{item_id}.{container}"


_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f<>\\/]+")


def clean_filename(filename: str) -> str:
    """A display-only file name: no path parts or control characters, at most 120 characters."""
    base = os.path.basename(filename.replace("\\", "/"))
    base = _UNSAFE_NAME.sub("", base).strip()
    return base[:120] or "video"


def upload_limits_payload() -> dict:
    return {
        "max_bytes": max_upload_bytes(),
        "containers": sorted(VIDEO_UPLOAD_CONTAINERS),
        "container_summary": upload_container_summary(),
        "mime_types": sorted(VIDEO_UPLOAD_MIME_TYPES),
        "extensions": sorted(VIDEO_UPLOAD_EXTENSIONS),
        "max_items": VIDEO_ASSETS_MAX_PER_CAMPAIGN,
    }


def _container_for(filename: str, content_type: str) -> str:
    ext = os.path.splitext(filename.lower())[1]
    by_ext = VIDEO_UPLOAD_EXTENSIONS.get(ext)
    by_mime = VIDEO_UPLOAD_MIME_TYPES.get(content_type.split(";", 1)[0].strip().lower())
    if by_ext is None or by_mime is None or by_ext != by_mime:
        raise VideoUploadRefused(
            "VIDEO_TYPE_NOT_ALLOWED",
            f"Upload an {upload_container_summary()} file. Other video types are not accepted yet.",
        )
    return by_ext


def _parse_time(value) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def is_pending(item: MediaItem) -> bool:
    return (item.meta or {}).get("status") != STATUS_READY


def is_tombstone(item: MediaItem) -> bool:
    return (item.meta or {}).get("status") == STATUS_CANCELLED


def is_expired(item: MediaItem, now: Optional[datetime] = None) -> bool:
    expires = _parse_time((item.meta or {}).get("expires_at"))
    return expires is None or (now or utc_now()) >= expires


async def list_video_items(db: AsyncSession, campaign_id: uuid.UUID) -> list[MediaItem]:
    result = await db.execute(
        sa.select(MediaItem)
        .where(MediaItem.campaign_id == campaign_id, MediaItem.media_type == VIDEO_MEDIA_TYPE)
        .order_by(MediaItem.created_at, MediaItem.id)
    )
    return list(result.scalars().all())


async def get_video_item(db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID) -> Optional[MediaItem]:
    result = await db.execute(
        sa.select(MediaItem).where(
            MediaItem.id == item_id,
            MediaItem.campaign_id == campaign_id,
            MediaItem.media_type == VIDEO_MEDIA_TYPE,
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


# ── Per-format fit ───────────────────────────────────────────────────────────


async def connected_video_formats(db: AsyncSession, campaign: Campaign) -> list[tuple[str, str]]:
    """The ``(platform, post_format)`` video keys whose platform is connected for the Campaign's client."""
    return await connected_video_formats_for_client(db, campaign.client_id)


async def connected_video_formats_for_client(db: AsyncSession, client_id: uuid.UUID) -> list[tuple[str, str]]:
    """The ``(platform, post_format)`` video keys whose platform is connected for a Client (clip exports use it too)."""
    connections = await get_connections_for_client(db, client_id)
    platforms = {getattr(c.platform, "value", c.platform) for c in connections}
    return [key for key in VIDEO_CONSTRAINTS if key[0] in platforms]


def target_formats_payload(keys: list[tuple[str, str]]) -> list[dict]:
    out = []
    for platform, fmt in keys:
        limits = video_limits_payload(platform, fmt)
        if limits is None:
            continue
        out.append(
            {
                "platform": platform,
                "post_format": fmt,
                "limits": limits,
                "blocker": video_format_blocker(platform, fmt),
            }
        )
    return out


def format_fits(item: MediaItem, keys: list[tuple[str, str]]) -> list[dict]:
    """``validate_video`` for every given format; empty for a video that is not ready."""
    return fits_for_meta(item.meta, keys)


def fits_for_meta(meta: Optional[dict], keys: list[tuple[str, str]]) -> list[dict]:
    """``validate_video`` for every given format from verified facts (``status="ready"``); empty otherwise."""
    metadata = video_metadata_from_meta(meta)
    if metadata is None:
        return []
    fits = []
    for platform, fmt in keys:
        entry = VIDEO_CONSTRAINTS[(platform, fmt)]
        messages = validate_video(platform, fmt, metadata)
        fits.append(
            {
                "platform": platform,
                "post_format": fmt,
                "label": entry.label,
                "fits": not messages,
                "messages": messages,
                "blocker": video_format_blocker(platform, fmt),
            }
        )
    return fits


_METADATA_KEYS = (
    "duration_seconds", "width", "height", "rotation", "container", "video_codec",
    "audio_codec", "frame_rate", "byte_size", "has_audio",
)


def video_asset_payload(item: MediaItem, keys: list[tuple[str, str]]) -> dict:
    meta = item.meta or {}
    status = meta.get("status", STATUS_PENDING)
    return {
        "id": str(item.id),
        "status": status,
        "url": item.url,
        "filename": meta.get("filename"),
        "created_at": item.created_at,
        "expires_at": _parse_time(meta.get("expires_at")) if status == STATUS_PENDING else None,
        "metadata": {k: meta.get(k) for k in _METADATA_KEYS} if status == STATUS_READY else None,
        "fits": format_fits(item, keys),
    }


# ── Sign ─────────────────────────────────────────────────────────────────────


def _takes_a_place(item: MediaItem) -> bool:
    """Whether a video counts under the cap: ready, or an upload whose link still works (FN-5: a tombstone too)."""
    return (item.meta or {}).get("status") == STATUS_READY or not is_expired(item)


async def has_place_for_video(db: AsyncSession, campaign_id: uuid.UUID) -> bool:
    """A first look, without a lock: ``sign_video_upload`` decides."""
    videos = await list_video_items(db, campaign_id)
    return sum(_takes_a_place(i) for i in videos) < VIDEO_ASSETS_MAX_PER_CAMPAIGN


async def sign_video_upload(
    db: AsyncSession,
    campaign: Campaign,
    *,
    filename: str,
    content_type: str,
    byte_size: int,
    replaces_id: Optional[str] = None,
    item_id: Optional[uuid.UUID] = None,
) -> tuple[MediaItem, dict]:
    """Create a pending video row and a signed upload ticket for its server-chosen path.

    Commits the row. Raises ``VideoUploadRefused`` with a plain message. A
    caller that must find the row again, whatever happens here, chooses its
    ``item_id``.
    """
    container = _container_for(filename, content_type)
    cap = max_upload_bytes()
    if byte_size <= 0:
        raise VideoUploadRefused("VIDEO_EMPTY", "This file is empty. Choose a video file.")
    if byte_size > cap:
        raise VideoUploadRefused(
            "VIDEO_TOO_LARGE",
            f"This video is {format_bytes(byte_size)}. Videos can be at most {format_bytes(cap)}.",
        )

    # Count and insert under the campaign media lock, then commit (releasing
    # the lock) BEFORE any Storage call, so a slow Storage API never blocks
    # the campaign's other media writes.
    await lock_campaign_media(db, campaign.id)
    existing = await list_video_items(db, campaign.id)
    # FN-11: ``replaces_id`` frees a slot only when it names a READY video of
    # this campaign (the one the confirm replaces); anything else counts.
    replaced = next(
        (
            str(i.id) for i in existing
            if str(i.id) == str(replaces_id or "") and (i.meta or {}).get("status") == STATUS_READY
        ),
        None,
    )
    live = [i for i in existing if str(i.id) != replaced and _takes_a_place(i)]
    if len(live) >= VIDEO_ASSETS_MAX_PER_CAMPAIGN:
        message = (
            f"A campaign can hold at most {VIDEO_ASSETS_MAX_PER_CAMPAIGN} videos. Remove one before uploading another."
        )
        if any(is_tombstone(i) for i in live):
            message += " A cancelled upload keeps its place until its upload link expires."
        raise VideoUploadRefused("VIDEO_LIMIT_REACHED", message)

    item_id = item_id or uuid.uuid4()
    path = object_path(campaign.id, item_id, container)
    mime_type = next(m for m, c in VIDEO_UPLOAD_MIME_TYPES.items() if c == container)
    expires_at = utc_now() + PENDING_UPLOAD_TTL
    item = MediaItem(
        id=item_id,
        campaign_id=campaign.id,
        client_id=campaign.client_id,
        url=supabase_storage.public_object_url(VIDEO_BUCKET, path),
        alt=None,
        media_type=VIDEO_MEDIA_TYPE,
        position=0,
        meta={
            "status": STATUS_PENDING,
            "storage_bucket": VIDEO_BUCKET,
            "storage_path": path,
            "mime_type": mime_type,
            "declared_bytes": byte_size,
            "filename": clean_filename(filename),
            "expires_at": expires_at.isoformat(),
            # FN-8: the ready video this upload replaces on confirm.
            **({"replaces_id": replaced} if replaced else {}),
        },
    )
    db.add(item)
    await db.flush()
    await db.refresh(item)
    # Last: a read after it would open a transaction for as long as Storage takes.
    await db.commit()

    try:
        await supabase_storage.ensure_public_bucket(
            VIDEO_BUCKET,
            file_size_limit=cap,
            allowed_mime_types=sorted(VIDEO_UPLOAD_MIME_TYPES),
        )
        token = await supabase_storage.create_signed_upload(VIDEO_BUCKET, path)
    except Exception as exc:
        # No token was handed out: drop the pending row again.
        await db.delete(item)
        await db.commit()
        if isinstance(exc, supabase_storage.StorageNotConfigured):
            raise VideoUploadRefused("STORAGE_UNAVAILABLE", "Video uploads are not available right now.", 503) from exc
        if not isinstance(exc, (httpx.HTTPError, RuntimeError)):
            raise
        logger.warning("video sign failed campaign=%s: %s", campaign.id, type(exc).__name__)
        raise VideoUploadRefused(
            "STORAGE_UNAVAILABLE", "We could not start the upload. Try again in a moment.", 503
        ) from exc

    ticket = {
        "endpoint": supabase_storage.resumable_upload_endpoint(),
        "bucket": VIDEO_BUCKET,
        "object_name": path,
        "token": token,
        "content_type": mime_type,
        "chunk_size": supabase_storage.TUS_CHUNK_SIZE,
        "expires_at": expires_at,
        "api_key": settings.SUPABASE_ANON_KEY or None,
    }
    return item, ticket


# ── Confirm ──────────────────────────────────────────────────────────────────

NOT_FOUND_MESSAGE = "We could not find the uploaded video. Upload it again."
EXPIRED_MESSAGE = "This upload took too long and expired. Upload the video again."
SIZE_MISMATCH_MESSAGE = "The upload did not finish. Upload the video again."
CHECK_FAILED_MESSAGE = "We could not check the uploaded video. Try again in a moment."


CANCELLED_MESSAGE = "This upload was cancelled. Upload the video again."
NOT_EDITABLE_MESSAGE = "Videos cannot change for this campaign in its current state."


async def _discard(db: AsyncSession, item: MediaItem) -> None:
    """Refuse a pending upload: keep a tombstone row and delete the object (FN-5)."""
    await tombstone_video_upload(db, item)


async def tombstone_video_upload(db: AsyncSession, item: MediaItem) -> None:
    """Turn a pending upload into a tombstone and delete its object (Epic 29 retro FN-5).

    The signed upload token cannot be revoked, so the row stays (status
    ``cancelled``: hidden from the list, refused by confirm, still counted
    under the video cap) until ``expires_at`` plus the sweep grace; the
    sweeper then deletes the object again (an upload may have finished in
    between) and the row. The object is also deleted now, best effort.
    """
    meta = dict(item.meta or {})
    path = meta.get("storage_path")
    meta["status"] = STATUS_CANCELLED
    meta["cancelled_at"] = utc_now().isoformat()
    item.meta = meta
    flag_modified(item, "meta")
    db.add(item)
    await db.commit()
    if path:
        await delete_video_object(path)


async def delete_video_object(path: str) -> None:
    try:
        await supabase_storage.delete_file(VIDEO_BUCKET, path)
    except Exception as exc:  # best effort
        logger.warning("video object delete failed path=%s: %s", path, type(exc).__name__)


async def confirm_video_upload(
    db: AsyncSession,
    campaign: Campaign,
    item: MediaItem,
    *,
    problem: Optional[Callable[[Campaign], Optional[str]]] = None,
    facts: Optional[dict] = None,
) -> MediaItem:
    """Verify the stored object and mark the row ready, or delete both and refuse.

    A ready row is returned unchanged (idempotent). A temporary storage error
    keeps the pending row so the user can try again. When the Campaign was
    published or rejected while the file was checked, the upload is dropped
    and refused (409), like an upload confirmed after that moment, and no
    post changes. ``problem`` adds a caller's own reason to refuse, read from
    the Campaign under the same lock. ``facts`` are what
    ``verify_stored_video`` gave a caller that checked the file before it took
    any lock: then nothing here waits for Storage.
    """
    # Serialize with delete and with a second confirm of the same video:
    # re-read the row under the campaign media lock (held until commit).
    await lock_campaign_media(db, campaign.id)
    current = await get_video_item(db, campaign.id, item.id)
    if current is None:
        raise VideoUploadRefused("VIDEO_NOT_FOUND", NOT_FOUND_MESSAGE, 404)
    item = current
    meta = dict(item.meta or {})
    if meta.get("status") == STATUS_CANCELLED:
        # FN-5: a cancelled or refused upload never becomes a video, even if
        # the signed token was used to finish it afterwards.
        raise VideoUploadRefused("VIDEO_UPLOAD_CANCELLED", CANCELLED_MESSAGE, 409)
    if meta.get("status") == STATUS_READY:
        return item
    path = meta.get("storage_path")
    expected_path_prefix = f"{object_prefix(campaign.id)}/{item.id}."
    if not isinstance(path, str) or not path.startswith(expected_path_prefix):
        await _discard(db, item)
        raise VideoUploadRefused("VIDEO_NOT_FOUND", NOT_FOUND_MESSAGE, 404)
    if is_expired(item):
        await _discard(db, item)
        raise VideoUploadRefused("VIDEO_UPLOAD_EXPIRED", EXPIRED_MESSAGE)

    if facts is None:
        try:
            facts = await verify_stored_video(VIDEO_BUCKET, path, declared_bytes=meta.get("declared_bytes"))
        except VideoUploadRefused as exc:
            if not exc.retryable:
                await _discard(db, item)
            raise
    # The check above can take a while: read the status again, under its lock.
    await lock_status(db, campaign)
    refusal = None
    if problem is not None:
        await db.refresh(campaign, attribute_names=["scheduled_at"])
        refusal = problem(campaign)
    if refusal is None and not is_editable(campaign):
        refusal = NOT_EDITABLE_MESSAGE
    if refusal is not None:
        await _discard(db, item)
        raise VideoUploadRefused("CAMPAIGN_NOT_EDITABLE", refusal, 409)
    meta.update(facts)
    meta.pop("expires_at", None)
    meta.pop("declared_bytes", None)
    replaces_id = meta.pop("replaces_id", None)
    item.meta = meta
    flag_modified(item, "meta")
    db.add(item)
    old_path = None
    if replaces_id:
        # Still under the campaign media lock and the Campaign's row lock.
        old_path = await _swap_replaced_video(db, campaign, replaces_id, item)
    await db.commit()
    await db.refresh(item)
    if old_path:
        await delete_video_object(old_path)
    return item


async def verify_stored_video(bucket: str, path: str, *, declared_bytes) -> dict:
    """Read a stored video by ranges and return its verified facts (``status="ready"`` plus the probe facts).

    Shared by Campaign video uploads (29.2) and clip exports (31.9). Checks the
    real size against the cap and ``declared_bytes``, probes the MP4/MOV boxes
    within a byte budget, and checks the probed container against the path's
    extension. Raises ``VideoUploadRefused``: ``retryable`` is True only for a
    temporary storage error (the caller keeps the object); on any other
    refusal the caller discards it. Never deletes anything itself.
    """
    try:
        first = await supabase_storage.read_range(bucket, path, 0, _FIRST_RANGE_BYTES)
    except supabase_storage.StorageObjectMissing:
        raise VideoUploadRefused("VIDEO_NOT_UPLOADED", NOT_FOUND_MESSAGE)
    except (httpx.HTTPError, supabase_storage.StorageNotConfigured) as exc:
        logger.warning("video verify read failed path=%s: %s", path, type(exc).__name__)
        raise VideoUploadRefused("STORAGE_UNAVAILABLE", CHECK_FAILED_MESSAGE, 503, retryable=True) from exc

    size = first.total_size
    cap = max_upload_bytes()
    if size > cap:
        raise VideoUploadRefused(
            "VIDEO_TOO_LARGE",
            f"This video is {format_bytes(size)}. Videos can be at most {format_bytes(cap)}.",
        )
    if size != declared_bytes:
        raise VideoUploadRefused("VIDEO_SIZE_MISMATCH", SIZE_MISMATCH_MESSAGE)

    async def read(offset: int, length: int) -> bytes:
        if offset + length <= len(first.data):
            return first.data[offset:offset + length]
        return (await supabase_storage.read_range(bucket, path, offset, length)).data

    try:
        probe = await probe_mp4(read, size, accepted_containers=VIDEO_UPLOAD_CONTAINERS)
    except ProbeError as exc:
        logger.info("video probe refused path=%s: %s", path, exc.detail)
        raise VideoUploadRefused("VIDEO_UNREADABLE", exc.message) from exc
    except (httpx.HTTPError, supabase_storage.StorageObjectMissing) as exc:
        logger.warning("video probe read failed path=%s: %s", path, type(exc).__name__)
        raise VideoUploadRefused("STORAGE_UNAVAILABLE", CHECK_FAILED_MESSAGE, 503, retryable=True) from exc

    declared_container = os.path.splitext(path)[1].lstrip(".")
    if probe.container not in VIDEO_UPLOAD_CONTAINERS:
        raise VideoUploadRefused(
            "VIDEO_TYPE_NOT_ALLOWED",
            f"Upload an {upload_container_summary()} file. Other video types are not accepted yet.",
        )
    if probe.container != declared_container:
        # The stored URL and content type follow the extension; platforms
        # pulling the URL must get a file that is what its name says.
        actual = probe.container.upper()
        raise VideoUploadRefused(
            "VIDEO_EXTENSION_MISMATCH",
            f"This file is a {actual} video with a .{declared_container} name. "
            f"Rename it to .{probe.container} and upload it again.",
        )

    probed = probe.to_metadata(size)
    return {
        "status": STATUS_READY,
        "byte_size": size,
        "duration_seconds": probe.duration_seconds,
        "width": probe.width,
        "height": probe.height,
        "coded_width": probe.coded_width,
        "coded_height": probe.coded_height,
        "rotation": probe.rotation,
        "container": probe.container,
        "major_brand": probe.major_brand,
        "declared_container": declared_container,
        "video_codec": probed.video_codec,
        "audio_codec": probed.audio_codec,
        "video_codec_tag": probe.video_codec,
        "audio_codec_tag": probe.audio_codec,
        "frame_rate": probe.frame_rate,
        "has_audio": probe.has_audio,
        "moov_at_end": probe.moov_at_end,
        "etag": first.etag,
        "probe_bytes_read": probe.bytes_read,
        "verified_at": utc_now().isoformat(),
    }


async def _swap_replaced_video(db: AsyncSession, campaign: Campaign, replaces_id: str, new_item: MediaItem):
    """Point unpublished legs at the new video and remove the replaced one (Epic 29 retro FN-8).

    Runs inside the confirm's transaction, media lock and Campaign row lock. A leg that
    is published or has a publish in flight keeps the old video, and then the
    old video is kept too; otherwise its row is deleted here and its stored
    path is returned for deletion after commit. Returns None when nothing is
    deleted. An Approved Campaign with a leg that moved goes back to Needs
    review in the same transaction (Story 34-24 rule).
    """
    from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign
    from app.services.video_publish import leg_publish_in_flight

    try:
        old_id = uuid.UUID(str(replaces_id))
    except (TypeError, ValueError):
        return None
    old = await get_video_item(db, campaign.id, old_id)
    if old is None or (old.meta or {}).get("status") != STATUS_READY:
        return None
    wanted, new_ref = str(old.id), str(new_item.id)
    still_used = changed = False
    for leg in await list_campaign_posts_for_campaign(db, campaign.id, for_update=True):
        refs = [str(r) for r in (leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else [])]
        if wanted not in refs:
            continue
        status = leg.status.value if hasattr(leg.status, "value") else leg.status
        if status == "published" or leg_publish_in_flight(leg) or new_ref in refs:
            still_used = True
            continue
        leg.media_refs = [new_ref if r == wanted else r for r in refs]
        db.add(leg)
        changed = True
    if changed:
        return_to_review(db, campaign)
    if still_used:
        logger.info("video replace kept the earlier video campaign=%s (still used)", campaign.id)
        return None
    path = (old.meta or {}).get("storage_path")
    await db.delete(old)
    return path


# ── Delete and retention ─────────────────────────────────────────────────────


VIDEO_IN_USE_BY_PUBLISH_MESSAGE = (
    "A post using this video is being published. Wait for the result before removing it."
)


async def delete_video_asset(
    db: AsyncSession, campaign: Campaign, item: MediaItem, *, pending_only: bool = False
) -> None:
    """Remove a video from the Campaign and every unpublished leg, then its object.

    Epic 29 retro FN-3 (SEC6): pending versus ready is re-read after taking
    the campaign media lock (a confirm may have finished in between).
    Cancelling a pending upload is always allowed; with ``pending_only`` a
    video that became ready is left alone.

    A ready video is checked against the Campaign and the posts as they are
    under their locks: 409 ``VideoUploadRefused`` while a leg using it has a
    publish in flight or the Campaign is no longer editable,
    ``MediaInPublishedPostError`` when a published leg uses it. When a leg
    lost the video, an Approved Campaign goes back to Needs review in the same
    transaction (Story 34-24 rule).
    """
    await lock_campaign_media(db, campaign.id)
    try:
        await db.refresh(item)
    except Exception:
        # Already removed by a concurrent delete or the sweeper.
        logger.info("video delete: item already gone campaign=%s", campaign.id)
        return
    if is_pending(item):
        # Cancelling an upload (or a tombstone again): keep a tombstone (FN-5).
        if not is_tombstone(item):
            await tombstone_video_upload(db, item)
        return
    if pending_only:
        return
    from app.db.repositories.campaign_posts import list_campaign_posts_for_campaign
    from app.services.video_publish import leg_publish_in_flight

    await lock_status(db, campaign)
    wanted = str(item.id)
    for leg in await list_campaign_posts_for_campaign(db, campaign.id, for_update=True):
        refs = leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else []
        if wanted in {str(ref) for ref in refs} and leg_publish_in_flight(leg):
            raise VideoUploadRefused("MEDIA_PUBLISH_IN_PROGRESS", VIDEO_IN_USE_BY_PUBLISH_MESSAGE, 409)
    if not is_editable(campaign):
        raise VideoUploadRefused("CAMPAIGN_NOT_EDITABLE", NOT_EDITABLE_MESSAGE, 409)
    if await strip_media_ref_from_posts(db, campaign.id, item.id):
        return_to_review(db, campaign)
    path = (item.meta or {}).get("storage_path")
    await db.delete(item)
    await db.commit()
    if path:
        await delete_video_object(path)


async def delete_campaign_videos(campaign_ids: list[uuid.UUID]) -> None:
    """Delete every stored video for these Campaigns (best effort, after their rows are gone)."""
    for campaign_id in list(campaign_ids or []):
        try:
            await supabase_storage.delete_prefix(VIDEO_BUCKET, object_prefix(campaign_id))
        except Exception as exc:
            logger.warning("video cleanup failed campaign=%s: %s", campaign_id, type(exc).__name__)


async def sweep_expired_video_uploads(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Delete pending uploads past their expiry (plus a grace period): object first, then row.

    Returns how many were removed. Bounded per run.
    """
    now = now or utc_now()
    cutoff = (now - PENDING_UPLOAD_TTL - SWEEP_GRACE).replace(tzinfo=None)
    result = await db.execute(
        sa.select(MediaItem)
        .where(
            MediaItem.media_type == VIDEO_MEDIA_TYPE,
            MediaItem.meta["status"].astext.in_([STATUS_PENDING, STATUS_CANCELLED]),
            MediaItem.created_at < cutoff,
        )
        .limit(SWEEP_BATCH)
    )
    items = list(result.scalars().all())
    removed = 0
    for item in items:
        path = (item.meta or {}).get("storage_path")
        if path:
            await delete_video_object(path)
        await db.delete(item)
        removed += 1
    if removed:
        await db.commit()
    return removed


# Epic 29 retro FN-5: objects under a campaign's video prefix with no row.
ORPHAN_SWEEP_MAX_FOLDERS = 25
ORPHAN_SWEEP_PAGE_SIZE = 100


async def sweep_orphan_video_objects(
    db: AsyncSession, now: Optional[datetime] = None, *, max_folders: int = ORPHAN_SWEEP_MAX_FOLDERS
) -> int:
    """Delete stored videos that no row tracks (Epic 29 retro FN-5).

    Lists the bucket's campaign folders and their objects one bounded page at
    a time (``supabase_storage.list_objects_page``) and deletes each object
    older than the upload link lifetime plus grace whose path no video row
    holds (ready, pending or tombstone). Bounded per run (one page of folders,
    one page per folder); a listing failure skips that folder.
    """
    now = now or utc_now()
    cutoff = now - PENDING_UPLOAD_TTL - SWEEP_GRACE
    removed = 0
    try:
        folders = await supabase_storage.list_objects_page(VIDEO_BUCKET, "", limit=max_folders)
    except Exception as exc:
        logger.warning("orphan video sweep: could not list folders: %s", type(exc).__name__)
        return 0
    for folder in folders:
        name = folder.get("name") if isinstance(folder, dict) else None
        if not name or folder.get("id") is not None:
            continue  # a folder carries no id; root objects are not ours
        try:
            entries = await supabase_storage.list_objects_page(VIDEO_BUCKET, name, limit=ORPHAN_SWEEP_PAGE_SIZE)
        except Exception as exc:
            logger.warning("orphan video sweep: could not list a folder: %s", type(exc).__name__)
            continue
        candidates = []
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("name") or entry.get("id") is None:
                continue
            created = _parse_time(entry.get("created_at"))
            if created is None or created > cutoff:
                continue
            candidates.append(f"{name}/{entry['name']}")
        if not candidates:
            continue
        result = await db.execute(
            sa.select(MediaItem.meta["storage_path"].astext).where(
                MediaItem.media_type == VIDEO_MEDIA_TYPE,
                MediaItem.meta["storage_path"].astext.in_(candidates),
            )
        )
        tracked = set(result.scalars().all())
        for path in candidates:
            if path not in tracked:
                await delete_video_object(path)
                removed += 1
    if removed:
        logger.info("orphan video sweep removed %d object(s)", removed)
    return removed
