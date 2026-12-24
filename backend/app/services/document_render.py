"""Render, store, and reference a LinkedIn Document PDF (Story 28.9).

Runs inside the durable ``format_generation`` job (never on the request path).
The PDF is rendered by ``services.document_pdf`` in a worker thread under a
wall-clock bound, stored in the public Supabase Storage bucket
``campaign-documents`` at ``{campaign_id}/{leg_id}-{sha256[:16]}.pdf``, and
recorded as a ``media_items`` row (``media_type="document"``) in the Campaign's
pool (AD-2). The leg references it the same way every media format does:
``campaign_posts.media_refs = [<that media item id>]``. Render facts live under
``campaign_posts.meta.document_render`` (see ``DOCUMENT_RENDER_KEY``).

Render state (``meta.document_render.status``):
- ``pending``: a render was requested and the job has not finished it.
- ``ready``: the PDF in ``media_refs[0]`` matches ``content_hash``.
- ``failed``: the last render failed; ``error`` is a plain message.

A pending render whose job is no longer active (finished, failed, or older than
the job staleness window) reads as failed on the review state, so a leg never
looks stuck in a generating state.

Cleanup: everything a Campaign renders sits under one storage prefix,
``campaign-documents/{campaign_id}/``, which ``delete_campaign_documents``
removes when the Campaign is deleted (client deletion and account cleanup),
and a superseded PDF is removed when a newer render replaces it.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.media_items import DOCUMENT_MEDIA_TYPE, create_media_item, lock_campaign_media
from app.db.repositories.models import CampaignPost, MediaItem, PostFormat
from app.integrations import supabase_storage
from app.schemas.content_schemas import DocumentContent, parse_content
from app.services.document_pdf import (
    DocumentRenderError,
    RenderedDocument,
    SlideText,
    content_fingerprint,
    render_document_pdf,
)
from app.services.platform_limits import DOCUMENT_RENDER_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

DOCUMENT_BUCKET = "campaign-documents"
DOCUMENT_RENDER_KEY = "document_render"

RENDER_PENDING = "pending"
RENDER_READY = "ready"
RENDER_FAILED = "failed"

RENDER_FAILED_MESSAGE = "The PDF could not be created. Try again in a moment."
RENDER_TIMEOUT_MESSAGE = "Creating the PDF took too long. Try again in a moment."
RENDER_STORE_MESSAGE = "The PDF was created but could not be saved. Try again in a moment."
RENDER_INTERRUPTED_MESSAGE = "Creating the PDF did not finish. Try again."


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def document_object_prefix(campaign_id: uuid.UUID) -> str:
    return str(campaign_id)


def document_object_path(campaign_id: uuid.UUID, leg_id: uuid.UUID, sha256: str) -> str:
    return f"{document_object_prefix(campaign_id)}/{leg_id}-{sha256[:16]}.pdf"


def render_state(leg) -> dict:
    """Return the leg's ``meta.document_render`` dict (empty when none)."""
    meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
    value = meta.get(DOCUMENT_RENDER_KEY)
    return dict(value) if isinstance(value, dict) else {}


def with_render_state(meta: Optional[dict], state: Optional[dict]) -> dict:
    """Return a copy of ``meta`` with ``document_render`` replaced (or removed when None)."""
    new_meta = dict(meta) if isinstance(meta, dict) else {}
    if state is None:
        new_meta.pop(DOCUMENT_RENDER_KEY, None)
    else:
        new_meta[DOCUMENT_RENDER_KEY] = state
    return new_meta


# Story 28.10: the PDF must be ready, referenced, and current before publishing.
DOCUMENT_PDF_NOT_READY_MESSAGE = (
    "The LinkedIn Document PDF is not ready to publish. Wait for it to finish, or if it "
    "stopped, create the PDF again, then publish."
)
# Step-name prefix of a recorded LinkedIn Document post (Story 28.10 publisher).
DOCUMENT_POST_STEP_PREFIX = "li_document_post_"


def document_post_recorded(leg) -> bool:
    """True when the leg's progress already holds a LinkedIn Document post step."""
    meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
    return any(
        str(record.get("step", "")).startswith(DOCUMENT_POST_STEP_PREFIX)
        for record in meta.get("publish_progress") or []
        if isinstance(record, dict)
    )


# FN-6: plain refusal while a LinkedIn Document publish is running.
DOCUMENT_PUBLISH_IN_FLIGHT_MESSAGE = (
    "The PDF cannot be created again while this LinkedIn Document is being published. "
    "Wait for publishing to finish."
)
_DOCUMENT_STEP_PREFIX = "li_document_"


def document_publish_in_flight(leg, now_epoch: Optional[float] = None) -> bool:
    """True when a LinkedIn Document publish has started on this leg and not settled (FN-6).

    Any of: an unexpired run-level claim, an attempt marker, or a recorded
    Document step (upload, ready or post). A publish failure keeps its upload
    and ready records for the next retry, so the PDF stays pinned to them
    until the leg is switched away from Document or the upload is discarded.
    """
    meta = leg.meta if isinstance(getattr(leg, "meta", None), dict) else {}
    claim = meta.get("publish_claim")
    if isinstance(claim, dict):
        now_epoch = now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp()
        try:
            if float(claim.get("expires_at", 0)) > now_epoch:
                return True
        except (TypeError, ValueError):
            pass
    if meta.get("publish_attempt"):
        return True
    return any(
        str(record.get("step", "")).startswith(_DOCUMENT_STEP_PREFIX)
        for record in meta.get("publish_progress") or []
        if isinstance(record, dict)
    )


DOCUMENT_PDF_MISSING_MESSAGE = (
    "The LinkedIn Document PDF is no longer attached to this post. Create the PDF again, then publish."
)
DOCUMENT_PDF_STALE_MESSAGE = (
    "The slides changed after the PDF was made. Create the PDF again before publishing."
)


def document_publish_blocker(leg) -> Optional[str]:
    """Return why a document leg cannot publish its PDF, or None (Story 28.10).

    All three must hold: ``meta.document_render.status == "ready"``;
    ``media_refs == [meta.document_render.media_item_id]``; and
    ``meta.document_render.content_hash == content_fingerprint(leg.content)``.
    Shared by the publish and schedule gate, the inline review state, and the
    publisher, so a stale or missing PDF is refused the same way everywhere.
    """
    state = render_state(leg)
    if state.get("status") != RENDER_READY or not state.get("media_item_id"):
        return DOCUMENT_PDF_NOT_READY_MESSAGE
    refs = leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else []
    if [str(ref) for ref in refs] != [str(state.get("media_item_id"))]:
        return DOCUMENT_PDF_MISSING_MESSAGE
    content = leg.content if isinstance(getattr(leg, "content", None), dict) else {}
    if state.get("content_hash") != content_fingerprint(content):
        return DOCUMENT_PDF_STALE_MESSAGE
    return None


def mark_render_pending(leg) -> None:
    """Flag a document leg for (re)rendering by the next format_generation job."""
    previous = render_state(leg)
    state = {"status": RENDER_PENDING, "requested_at": _now_iso()}
    # Keep the last good PDF's facts so the review state can still link it
    # while the new one renders.
    for key in ("media_item_id", "url", "page_count", "byte_size", "content_hash", "slide_count"):
        if key in previous and previous.get("status") == RENDER_READY:
            state[f"previous_{key}"] = previous[key]
    leg.meta = with_render_state(leg.meta, state)


def needs_render(leg) -> bool:
    """True when a document leg has content and a render was requested."""
    return bool(leg.content) and render_state(leg).get("status") == RENDER_PENDING


async def _render_with_bounds(content: DocumentContent, client_name: Optional[str] = None) -> RenderedDocument:
    slides = [SlideText(title=s.title, body=s.body) for s in content.slides]
    return await asyncio.wait_for(
        asyncio.to_thread(
            functools.partial(render_document_pdf, content.title, slides, client_name=client_name)
        ),
        timeout=DOCUMENT_RENDER_TIMEOUT_SECONDS,
    )


async def lock_document_leg(db: AsyncSession, campaign_id: uuid.UUID, platform: str) -> Optional[CampaignPost]:
    result = await db.execute(
        select(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == PostFormat.document,
        )
        .with_for_update()
        # The leg as it is now, not as this session read it before the lock.
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _record_failure(db: AsyncSession, campaign_id: uuid.UUID, platform: str, message: str) -> None:
    leg = await lock_document_leg(db, campaign_id, platform)
    if leg is None:
        return
    previous = render_state(leg)
    state = {"status": RENDER_FAILED, "error": message, "failed_at": _now_iso()}
    for key, value in previous.items():
        if key.startswith("previous_"):
            state[key] = value
    leg.meta = with_render_state(leg.meta, state)
    db.add(leg)


async def render_document_leg(
    db: AsyncSession, campaign, leg: CampaignPost, *, client_name: Optional[str] = None
) -> bool:
    """Render, store, and reference the PDF for one document leg.

    ``client_name`` (the Campaign's Client) is drawn on the cover and in each
    page's footer when given; the name actually drawn (or None) is recorded as
    ``meta.document_render.client_name`` so the preview shows the same. It is
    not part of ``content_hash``: renaming a Client never makes a PDF stale.

    Never raises for an expected failure: a render or storage failure is
    recorded on the leg as ``failed`` with a plain message and False is
    returned, so the Campaign and its other legs are never blocked. The caller
    commits. Returns True when the leg now references a fresh PDF.
    """
    platform = leg.platform
    try:
        content = parse_content(PostFormat.document, leg.content)
    except Exception:
        logger.warning("document render: unreadable content campaign=%s", campaign.id, exc_info=True)
        await _record_failure(db, campaign.id, platform, RENDER_FAILED_MESSAGE)
        return False
    fingerprint = content_fingerprint(leg.content)

    try:
        rendered = await _render_with_bounds(content, client_name)
    except DocumentRenderError as exc:
        await _record_failure(db, campaign.id, platform, str(exc))
        return False
    except asyncio.TimeoutError:
        logger.error("document render: timed out campaign=%s", campaign.id)
        await _record_failure(db, campaign.id, platform, RENDER_TIMEOUT_MESSAGE)
        return False
    except Exception:
        logger.exception("document render: unexpected failure campaign=%s", campaign.id)
        await _record_failure(db, campaign.id, platform, RENDER_FAILED_MESSAGE)
        return False

    object_path = document_object_path(campaign.id, leg.id, rendered.sha256)
    try:
        url = await supabase_storage.upload_public_bytes(DOCUMENT_BUCKET, object_path, rendered.pdf)
    except Exception:
        logger.exception("document render: storage upload failed campaign=%s", campaign.id)
        await _record_failure(db, campaign.id, platform, RENDER_STORE_MESSAGE)
        return False

    try:
        return await _reference_render(db, campaign, platform, content, rendered, fingerprint, url, object_path)
    except Exception:
        # A database failure after the upload: never leave the object orphaned.
        logger.exception("document render: could not record the PDF campaign=%s", campaign.id)
        await _delete_objects_quietly([object_path])
        raise


async def _reference_render(db, campaign, platform, content, rendered, fingerprint, url, object_path) -> bool:
    # Write under the media lock and the row lock; skip when the user switched
    # format or regenerated meanwhile (the content no longer matches).
    await lock_campaign_media(db, campaign.id)
    locked = await lock_document_leg(db, campaign.id, platform)
    locked_status = getattr(getattr(locked, "status", None), "value", getattr(locked, "status", None))
    if locked is not None and (locked_status == "published" or document_publish_in_flight(locked)):
        # FN-6: never repoint a published leg, or one a publish is uploading
        # or posting, at a new PDF (the old one may be live on LinkedIn).
        logger.info("document render: leg is published or publishing, discarding campaign=%s", campaign.id)
        if render_state(locked).get("url") != url:
            await _delete_objects_quietly([object_path])
        return False
    if locked is None or content_fingerprint(locked.content or {}) != fingerprint:
        logger.info("document render: leg changed during render, discarding campaign=%s", campaign.id)
        current = render_state(locked) if locked is not None else {}
        # Same slides render to the same object path: never delete the file
        # the leg's current PDF still points at.
        if current.get("url") != url:
            await _delete_objects_quietly([object_path])
        return False

    item = await create_media_item(
        db,
        campaign_id=campaign.id,
        client_id=campaign.client_id,
        url=url,
        alt=content.title.strip()[:500],
        media_type=DOCUMENT_MEDIA_TYPE,
        meta={
            "storage_bucket": DOCUMENT_BUCKET,
            "storage_path": object_path,
            "mime_type": "application/pdf",
            "byte_size": len(rendered.pdf),
            "page_count": rendered.page_count,
            "sha256": rendered.sha256,
        },
    )
    superseded = [str(ref) for ref in (locked.media_refs or []) if str(ref) != str(item.id)]
    locked.media_refs = [str(item.id)]
    locked.meta = with_render_state(locked.meta, {
        "status": RENDER_READY,
        "media_item_id": str(item.id),
        "url": url,
        "page_count": rendered.page_count,
        "slide_count": len(content.slides),
        "byte_size": len(rendered.pdf),
        "sha256": rendered.sha256,
        "content_hash": fingerprint,
        "replaced_characters": rendered.replaced_characters,
        "client_name": rendered.client_name,
        "rendered_at": _now_iso(),
    })
    db.add(locked)
    await drop_document_items(db, campaign.id, superseded, keep_paths={object_path})
    logger.info(
        "document render: stored campaign=%s pages=%d bytes=%d",
        campaign.id, rendered.page_count, len(rendered.pdf),
    )
    return True


async def drop_document_items(
    db: AsyncSession,
    campaign_id: uuid.UUID,
    ids: list[str],
    *,
    keep_paths: Optional[set[str]] = None,
) -> None:
    """Remove document media rows (by id) and their stored PDFs.

    Used when a newer render replaces a PDF and when a leg leaves the Document
    format. Only ``media_type="document"`` rows of this campaign are touched;
    a storage object in ``keep_paths`` (the PDF the leg now points at) is kept.
    Object deletion is best effort.
    """
    uuids = []
    for value in ids:
        try:
            uuids.append(uuid.UUID(value))
        except (TypeError, ValueError):
            continue
    if not uuids:
        return
    result = await db.execute(
        select(MediaItem).where(
            MediaItem.campaign_id == campaign_id,
            MediaItem.id.in_(uuids),
            MediaItem.media_type == DOCUMENT_MEDIA_TYPE,
        )
    )
    paths = []
    for item in result.scalars().all():
        path = (item.meta or {}).get("storage_path") if isinstance(item.meta, dict) else None
        if path and path not in (keep_paths or set()):
            paths.append(path)
        await db.delete(item)
    await db.flush()
    await _delete_objects_quietly(paths)


async def _delete_objects_quietly(paths: list[str]) -> None:
    for path in paths:
        try:
            await supabase_storage.delete_file(DOCUMENT_BUCKET, path)
        except Exception as exc:
            logger.warning("document render: could not delete %s: %s", path, exc)


async def delete_campaign_documents(campaign_ids: list[uuid.UUID]) -> None:
    """Delete every stored document PDF for these Campaigns (best effort).

    Called after a Campaign's rows are deleted (client deletion, account
    cleanup). Never raises: a storage failure is logged, never blocks deletion.
    """
    if not isinstance(campaign_ids, (list, tuple)):
        return
    for campaign_id in campaign_ids:
        try:
            await supabase_storage.delete_prefix(DOCUMENT_BUCKET, document_object_prefix(campaign_id))
        except Exception as exc:
            logger.warning("document cleanup failed campaign=%s: %s", campaign_id, exc)
