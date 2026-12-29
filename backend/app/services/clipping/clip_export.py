"""Clip export records, storage and verification (Epic 31, Story 31.9).

A clip is exported BEFORE any Campaign exists, so an export is not a
Campaign ``media_items`` row. It is its own object in the public
``campaign-videos`` bucket under a separate prefix:

    clip-exports/{client_id}/{recording_id}/{clip_id}-export-{export_id}.mp4

The verified facts live on the clip (``clips.export``, ``export_state``).
Clip exports never count toward the per-Campaign video cap. Story 31.10
copies an export into a Campaign's own video ``media_items`` row with
``supabase_storage.copy_object`` (independent lifecycles): see
``export_source`` below.

Flow (the browser renders, the API never touches video bytes beyond small
ranges):

1. ``start_export`` (clip row locked by the caller): refuses a second export
   while one is in flight and not expired (``CLIP_EXPORT_TTL``), records a
   fingerprint of everything that changes the output, sets ``exporting``.
   After the commit, ``sign_export_upload`` deletes the clip's earlier
   export objects and returns a signed TUS upload for the server-chosen path.
2. ``confirm_export``: reads the stored object by ranges, probes it
   (``verify_stored_video``, shared with 29.2), checks the declared size,
   stores the facts and public URL, sets ``exported``. ``export_stale`` is
   True when the clip changed since the start (31.6 deferral: an edit made
   during an export is never lost).
3. ``fail_export`` / ``cancel_export``: plain reason stored (fail) or record
   cleared (cancel); the object is deleted.

Never left ``exporting``: the hourly sweep fails exports past their expiry
and deletes their objects, and retries object deletes that failed earlier
(``pending_delete_path``). Seven days after the Campaign video copied from an
export was posted everywhere, the export is released too (``release_export``,
Story 36-9). Objects go with their recording, Client or account
(``delete_recording_exports``, best effort after commit).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.db.repositories.models import Clip
from app.integrations import supabase_storage
from app.services.clipping.clip_time import to_micros
from app.services.video_assets import (
    VIDEO_BUCKET,
    VideoUploadRefused,
    connected_video_formats_for_client,
    fits_for_meta,
    max_upload_bytes,
    verify_stored_video,
)
from app.services.video_constraints import VIDEO_UPLOAD_MIME_TYPES, format_bytes

logger = logging.getLogger(__name__)

#: Bucket of clip exports: the public Campaign video bucket, distinct prefix.
CLIP_EXPORT_BUCKET = VIDEO_BUCKET
CLIP_EXPORT_ROOT = "clip-exports"
CLIP_EXPORT_CONTENT_TYPE = "video/mp4"
#: How long an export may stay in flight (render, upload and confirm). Matches
#: how long a Supabase signed upload token is valid (two hours).
CLIP_EXPORT_TTL = timedelta(hours=2)
#: Extra time before the sweeper fails an expired export, so a confirm racing the expiry wins.
CLIP_EXPORT_SWEEP_GRACE = timedelta(minutes=15)
CLIP_EXPORT_SWEEP_BATCH = 100
#: Longest failure reason kept.
FAIL_REASON_MAX_CHARS = 300

STATE_EXPORTING = "exporting"
STATE_EXPORTED = "exported"
STATE_FAILED = "failed"

#: Keys of ``clips.export`` never sent to the browser.
INTERNAL_EXPORT_KEYS = frozenset({"storage_bucket", "storage_path", "pending_delete_path", "declared_bytes"})

EXPIRED_MESSAGE = "This export took too long and expired. Export the clip again."
START_FAILED_MESSAGE = "We could not start the upload. Try again in a moment."


class ExportRefused(Exception):
    """A plain, user-facing refusal of an export step."""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ── Paths ────────────────────────────────────────────────────────────────────


def recording_export_prefix(client_id: uuid.UUID, recording_id: uuid.UUID) -> str:
    return f"{CLIP_EXPORT_ROOT}/{client_id}/{recording_id}"


def export_object_name(clip_id: uuid.UUID, export_id: uuid.UUID) -> str:
    return f"{clip_id}-export-{export_id}.mp4"


def export_object_path(clip: Clip, export_id: uuid.UUID) -> str:
    return f"{recording_export_prefix(clip.client_id, clip.recording_id)}/{export_object_name(clip.id, export_id)}"


def _is_own_path(clip: Clip, path) -> bool:
    prefix = f"{recording_export_prefix(clip.client_id, clip.recording_id)}/{clip.id}-export-"
    return isinstance(path, str) and path.startswith(prefix) and path.endswith(".mp4") and ".." not in path


# ── Fingerprint ──────────────────────────────────────────────────────────────


def output_fingerprint(clip) -> str:
    """A digest of everything that changes the exported video: range, keep-segments, crop, captions.

    Times are compared at microsecond precision (as the trim route does), so
    a float round trip never makes an export look stale. Title and hook are
    not in the video and are left out. ``clip`` is a ``Clip`` or any object
    with the same five attributes (the edit the browser rendered).
    """
    def micros(value):
        return to_micros(float(value)) if value is not None else None

    payload = {
        "range": [micros(clip.start_seconds), micros(clip.end_seconds)],
        "keep": [[micros(s), micros(e)] for s, e in (clip.keep_segments or [])] or None,
        "crop": clip.crop or None,
        "captions": clip.captions or None,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return "v1:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ── State helpers ────────────────────────────────────────────────────────────


def export_record(clip: Clip) -> dict:
    return dict(clip.export or {})


def is_in_flight(clip: Clip, now: Optional[datetime] = None) -> bool:
    """True when an export is ``exporting`` and not past its expiry."""
    if clip.export_state != STATE_EXPORTING:
        return False
    expires = _parse_time(export_record(clip).get("expires_at"))
    return expires is not None and (now or now_utc()) < expires


def is_current(clip: Clip, export_id: uuid.UUID) -> bool:
    """True when ``export_id`` is the export in flight on this clip."""
    return clip.export_state == STATE_EXPORTING and export_record(clip).get("id") == str(export_id)


def _write(clip: Clip, state: Optional[str], record: Optional[dict]) -> None:
    clip.export_state = state
    clip.export = record
    flag_modified(clip, "export")


def _clean_reason(reason: Optional[str]) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", reason or "").strip()
    text = text.replace("—", ", ").replace("--", ", ")
    return text[:FAIL_REASON_MAX_CHARS] or "The export did not finish."


# ── Start ────────────────────────────────────────────────────────────────────


def start_export(
    clip: Clip,
    *,
    byte_size: int,
    quality: str,
    target: str,
    facts: Optional[dict] = None,
    rendered_edit=None,
) -> uuid.UUID:
    """Mark the clip ``exporting`` with a new export id (caller holds the row lock, then commits).

    The fingerprint is taken from ``rendered_edit`` (the range, keep-segments,
    crop and captions the browser rendered, possibly before an edit made while
    rendering), or from the clip when not given. Raises ``ExportRefused`` (409
    ``EXPORT_IN_PROGRESS`` while another export is in flight; 422 for an empty
    or oversized file). An expired export in flight is superseded. Returns the
    new export id. The previous export's object stays until the new one is
    confirmed (``superseded_cleanup``).
    """
    if is_in_flight(clip):
        raise ExportRefused(
            "EXPORT_IN_PROGRESS", "This clip is already being exported. Wait for it to finish or cancel it.", 409
        )
    cap = max_upload_bytes()
    if byte_size <= 0:
        raise ExportRefused("VIDEO_EMPTY", "The exported file is empty. Export the clip again.")
    if byte_size > cap:
        raise ExportRefused(
            "VIDEO_TOO_LARGE",
            f"The exported file is {format_bytes(byte_size)}. Videos can be at most {format_bytes(cap)}.",
        )
    previous = export_record(clip)
    export_id = uuid.uuid4()
    started = now_utc()
    record = {
        "id": str(export_id),
        "target": target,
        "quality": quality,
        "storage_bucket": CLIP_EXPORT_BUCKET,
        "storage_path": export_object_path(clip, export_id),
        "declared_bytes": byte_size,
        "fingerprint": output_fingerprint(rendered_edit if rendered_edit is not None else clip),
        "started_at": started.isoformat(),
        "expires_at": (started + CLIP_EXPORT_TTL).isoformat(),
        "render": {k: v for k, v in (facts or {}).items() if v is not None},
    }
    if previous.get("pending_delete_path"):
        record["pending_delete_path"] = previous["pending_delete_path"]
    _write(clip, STATE_EXPORTING, record)
    # Stale until confirmed against the fingerprint (an edit during the render counts).
    clip.export_stale = record["fingerprint"] != output_fingerprint(clip)
    return export_id


async def delete_clip_objects(clip: Clip, *, keep: Optional[str] = None) -> bool:
    """Delete every stored export object of this clip except ``keep`` (best effort). True when nothing failed."""
    if not supabase_storage.storage_configured():
        return True
    prefix = recording_export_prefix(clip.client_id, clip.recording_id)
    try:
        entries = await supabase_storage.list_files(CLIP_EXPORT_BUCKET, prefix, search=f"{clip.id}-export-")
    except Exception as exc:
        logger.warning("clip export list failed clip=%s: %s", clip.id, type(exc).__name__)
        return False
    ok = True
    own = f"{clip.id}-export-"
    for entry in entries or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.startswith(own) or entry.get("id") is None:
            continue
        path = f"{prefix}/{name}"
        if path == keep:
            continue
        ok = await delete_export_object(path) and ok
    return ok


async def delete_export_object(path: str) -> bool:
    """Delete one export object; True when it is gone (a missing object counts as gone)."""
    if not supabase_storage.storage_configured():
        return True
    try:
        await supabase_storage.delete_file(CLIP_EXPORT_BUCKET, path)
        return True
    except httpx.HTTPStatusError as exc:
        if exc.response is not None and exc.response.status_code in (400, 404):
            return True
        logger.warning("clip export delete failed path=%s: %s", path, exc.response.status_code)
        return False
    except Exception as exc:
        logger.warning("clip export delete failed path=%s: %s", path, type(exc).__name__)
        return False


async def sign_export_upload(clip: Clip) -> dict:
    """The signed TUS upload for the clip's current export (after the start commit).

    The clip's earlier export objects are kept until the new export is
    confirmed (``delete_clip_objects`` after ``finish_export``), so a failed
    re-export never loses the last good file. Raises ``ExportRefused`` 503
    when Storage cannot sign (any unexpected error is mapped too, so the
    caller always fails the export).
    """
    record = export_record(clip)
    path = record["storage_path"]
    try:
        await supabase_storage.ensure_public_bucket(
            CLIP_EXPORT_BUCKET, file_size_limit=max_upload_bytes(), allowed_mime_types=sorted(VIDEO_UPLOAD_MIME_TYPES)
        )
        token = await supabase_storage.create_signed_upload(CLIP_EXPORT_BUCKET, path)
    except supabase_storage.StorageNotConfigured as exc:
        raise ExportRefused("STORAGE_UNAVAILABLE", "Clip exports cannot be stored right now.", 503) from exc
    except Exception as exc:
        logger.warning("clip export sign failed clip=%s: %s", clip.id, type(exc).__name__)
        raise ExportRefused("STORAGE_UNAVAILABLE", START_FAILED_MESSAGE, 503) from exc
    return {
        "endpoint": supabase_storage.resumable_upload_endpoint(),
        "bucket": CLIP_EXPORT_BUCKET,
        "object_name": path,
        "token": token,
        "content_type": CLIP_EXPORT_CONTENT_TYPE,
        "chunk_size": supabase_storage.TUS_CHUNK_SIZE,
        "expires_at": record["expires_at"],
        "api_key": settings.SUPABASE_ANON_KEY or None,
    }


# ── Fail and cancel ──────────────────────────────────────────────────────────


def fail_export(clip: Clip, export_id: Optional[uuid.UUID], *, code: str, reason: Optional[str]) -> Optional[str]:
    """Mark the current export failed (caller locks and commits). Returns the object path to delete.

    ``export_id`` None fails whatever is in flight (used by the sweep). A
    stale id changes nothing (returns None), so a late or repeated call is safe.
    """
    if export_id is not None and not is_current(clip, export_id):
        return None
    if export_id is None and clip.export_state != STATE_EXPORTING:
        return None
    record = export_record(clip)
    path = record.get("storage_path")
    _write(
        clip,
        STATE_FAILED,
        {
            "id": record.get("id"),
            "target": record.get("target"),
            "quality": record.get("quality"),
            "error_code": code,
            "error_message": _clean_reason(reason),
            "started_at": record.get("started_at"),
            "failed_at": now_utc().isoformat(),
            **({"pending_delete_path": path} if _is_own_path(clip, path) else {}),
        },
    )
    return path if _is_own_path(clip, path) else None


def cancel_export(clip: Clip, export_id: uuid.UUID) -> Optional[str]:
    """Clear the current export (caller locks and commits). Returns the object path to delete; None for a stale id."""
    if not is_current(clip, export_id):
        return None
    path = export_record(clip).get("storage_path")
    own = _is_own_path(clip, path)
    _write(clip, None, {"cancelled_at": now_utc().isoformat(), "pending_delete_path": path} if own else None)
    return path if own else None


def release_export(clip: Clip, *, copied_at: datetime, now: datetime) -> bool:
    """Clear the export a deleted Campaign video was copied from (Story 36-9; caller locks and commits).

    The hourly sweep deletes its object. False, and nothing changes, when the
    clip was exported again after the copy (``copied_at``) or the record does
    not say when: that file is somebody's newer work.
    """
    record = export_record(clip)
    path, finished = record.get("storage_path"), _parse_time(record.get("finished_at"))
    if clip.export_state != STATE_EXPORTED or finished is None or finished > copied_at or not _is_own_path(clip, path):
        return False
    _write(clip, None, {"removed_at": now.isoformat(), "pending_delete_path": path})
    return True


# ── Confirm ──────────────────────────────────────────────────────────────────


def clear_pending_delete(clip: Clip, path: Optional[str]) -> None:
    """Drop ``pending_delete_path`` once that object is known to be gone (caller commits)."""
    record = export_record(clip)
    if path and record.get("pending_delete_path") == path:
        record.pop("pending_delete_path", None)
        _write(clip, clip.export_state, record or None)


#: Largest difference between the probed duration and the render's own duration.
DURATION_TOLERANCE_SECONDS = 1.0
MISMATCH_MESSAGE = "The uploaded video does not match the export. Export the clip again."


def check_against_render(render: dict, facts: dict) -> None:
    """Refuse a stored file whose size in pixels or duration differs from what the browser rendered.

    ``render`` is ``clips.export["render"]`` read at the start of confirm.
    """
    render = render or {}
    for key in ("width", "height"):
        if render.get(key) is not None and facts.get(key) != render.get(key):
            raise VideoUploadRefused("EXPORT_MISMATCH", MISMATCH_MESSAGE)
    declared = render.get("duration_seconds")
    probed = facts.get("duration_seconds")
    if declared is not None and (probed is None or abs(float(probed) - float(declared)) > DURATION_TOLERANCE_SECONDS):
        raise VideoUploadRefused("EXPORT_MISMATCH", MISMATCH_MESSAGE)


def confirm_target(clip: Clip, export_id: uuid.UUID) -> tuple[str, int]:
    """Checks before verification (caller holds the lock): ``(path, declared_bytes)``.

    Raises ``ExportRefused`` 409 ``EXPORT_NOT_IN_PROGRESS`` for an unknown or
    finished export and 422 ``EXPORT_EXPIRED`` past the expiry (the caller
    then fails the export).
    """
    if not is_current(clip, export_id):
        raise ExportRefused("EXPORT_NOT_IN_PROGRESS", "This export is no longer in progress. Export the clip again.", 409)
    record = export_record(clip)
    path = record.get("storage_path")
    if not _is_own_path(clip, path):
        raise ExportRefused("EXPORT_NOT_IN_PROGRESS", "This export is no longer in progress. Export the clip again.", 409)
    if not is_in_flight(clip):
        raise ExportRefused("EXPORT_EXPIRED", EXPIRED_MESSAGE)
    return path, int(record.get("declared_bytes") or 0)


async def verify_export(path: str, declared_bytes: int) -> dict:
    """``verify_stored_video`` on the export object (no lock held). Raises ``VideoUploadRefused``."""
    return await verify_stored_video(CLIP_EXPORT_BUCKET, path, declared_bytes=declared_bytes)


def finish_export(clip: Clip, export_id: uuid.UUID, facts: dict) -> bool:
    """Store the verified facts and public URL, set ``exported`` (caller re-locked and commits).

    Returns False when the export is no longer the current one (cancelled
    meanwhile). ``export_stale`` is True when the clip changed since the start.
    """
    if not is_current(clip, export_id):
        return False
    record = export_record(clip)
    path = record["storage_path"]
    video = {k: v for k, v in facts.items() if k != "status"}
    video["status"] = "ready"
    record.pop("declared_bytes", None)
    record.pop("expires_at", None)
    record.update(
        {
            "url": supabase_storage.public_object_url(CLIP_EXPORT_BUCKET, path),
            "video": video,
            "finished_at": now_utc().isoformat(),
        }
    )
    _write(clip, STATE_EXPORTED, record)
    clip.export_stale = output_fingerprint(clip) != record.get("fingerprint")
    return True


async def export_fits(db: AsyncSession, clip: Clip) -> list[dict]:
    """Per-format fit of an exported clip for the Client's connected video formats (``validate_video``)."""
    if clip.export_state != STATE_EXPORTED:
        return []
    video = export_record(clip).get("video")
    if not isinstance(video, dict):
        return []
    keys = await connected_video_formats_for_client(db, clip.client_id)
    return fits_for_meta(video, keys)


def export_source(clip: Clip) -> Optional[dict]:
    """What Story 31.10 copies into a Campaign: ``{bucket, path, url, video}`` of a confirmed export, else None.

    31.10 calls ``supabase_storage.copy_object(source["bucket"], source["path"],
    VIDEO_BUCKET, video_assets.object_path(campaign_id, item_id, "mp4"))``,
    creates a ready ``media_items`` row whose ``meta`` is ``source["video"]``
    plus its own ``storage_path``, and sets ``clip.video_media_item_id``.
    """
    if clip.export_state != STATE_EXPORTED:
        return None
    record = export_record(clip)
    path = record.get("storage_path")
    if not _is_own_path(clip, path) or not isinstance(record.get("video"), dict):
        return None
    return {"bucket": CLIP_EXPORT_BUCKET, "path": path, "url": record.get("url"), "video": dict(record["video"])}


def refusal_from_video(exc: VideoUploadRefused) -> ExportRefused:
    return ExportRefused(exc.code, exc.message, exc.status)


# ── Retention ────────────────────────────────────────────────────────────────


async def delete_recording_exports(client_id: uuid.UUID, recording_id: uuid.UUID) -> None:
    """Delete every clip export object of one recording (best effort, after its rows are gone)."""
    if not supabase_storage.storage_configured():
        return
    try:
        await supabase_storage.delete_prefix(CLIP_EXPORT_BUCKET, recording_export_prefix(client_id, recording_id))
    except Exception as exc:
        logger.warning("clip export cleanup failed recording=%s: %s", recording_id, type(exc).__name__)


async def sweep_clip_exports(db: AsyncSession, now: Optional[datetime] = None) -> tuple[int, int]:
    """Fail exports past their expiry (plus grace) and retry object deletes that failed earlier.

    Returns ``(failed, cleaned)``. Bounded per run; rows are locked with SKIP
    LOCKED so a confirm in progress is never overwritten.
    """
    now = now or now_utc()
    cutoff = (now - CLIP_EXPORT_SWEEP_GRACE).isoformat()
    result = await db.execute(
        sa.select(Clip)
        .where(Clip.export_state == STATE_EXPORTING, Clip.export["expires_at"].astext < cutoff)
        .limit(CLIP_EXPORT_SWEEP_BATCH)
        .with_for_update(skip_locked=True)
    )
    expired = list(result.scalars().all())
    for clip in expired:
        fail_export(clip, None, code="expired", reason=EXPIRED_MESSAGE)
        db.add(clip)
    if expired:
        await db.commit()

    result = await db.execute(
        sa.select(Clip)
        .where(Clip.export.has_key("pending_delete_path"))  # noqa: W601 (JSONB operator)
        .limit(CLIP_EXPORT_SWEEP_BATCH)
        .with_for_update(skip_locked=True)
    )
    pending = list(result.scalars().all())
    cleaned = 0
    for clip in pending:
        record = export_record(clip)
        path = record.get("pending_delete_path")
        if _is_own_path(clip, path) and not await delete_export_object(path):
            continue
        record.pop("pending_delete_path", None)
        _write(clip, clip.export_state, record or None)
        db.add(clip)
        cleaned += 1
    if cleaned:
        await db.commit()
    else:
        await db.rollback()
    return len(expired), cleaned
