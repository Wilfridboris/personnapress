import uuid
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import MediaItem


# Upper bound on one Campaign's media pool, so a single campaign cannot grow
# without limit. Far above every platform's per-post maximum.
MEDIA_POOL_MAX_ITEMS = 100


async def lock_campaign_media(session: AsyncSession, campaign_id: uuid.UUID) -> None:
    """Take the per-campaign media advisory lock for the current transaction.

    Serializes every write to a Campaign's media pool and its posts'
    ``media_refs`` (append, URL sync, selection, delete) so concurrent writers
    never compute the same ``max(position) + 1``, insert the same legacy URL
    twice, or interleave a selection with a pool delete. Released automatically
    at commit or rollback.
    """
    await session.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"campaign_media:{campaign_id}"},
    )


async def create_media_item(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    url: str,
    alt: Optional[str] = None,
    media_type: str = "image",
    position: int = 0,
    meta: Optional[dict] = None,
) -> MediaItem:
    """Create a media_items row in the Campaign-owned asset pool.

    Ordering into a post is via each post's ``media_refs``, never a global
    order; ``position`` is advisory pool display order only.
    """
    item = MediaItem(
        campaign_id=campaign_id,
        client_id=client_id,
        url=url,
        alt=alt,
        media_type=media_type,
        position=position,
        meta=meta if meta is not None else {},
    )
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return item


async def _next_position(session: AsyncSession, campaign_id: uuid.UUID) -> int:
    result = await session.execute(
        sa.select(sa.func.coalesce(sa.func.max(MediaItem.position) + 1, 0)).where(
            MediaItem.campaign_id == campaign_id
        )
    )
    value = result.scalar_one_or_none()
    return int(value or 0)


async def append_media_item(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    url: str,
    alt: Optional[str] = None,
    media_type: str = "image",
) -> MediaItem:
    """Append a media item to the pool at ``max(position) + 1``.

    Takes the per-campaign advisory lock first so two concurrent appends never
    share a position. Does not commit: the caller owns the transaction (the
    lock is held until it ends).
    """
    await lock_campaign_media(session, campaign_id)
    position = await _next_position(session, campaign_id)
    return await create_media_item(
        session,
        campaign_id=campaign_id,
        client_id=client_id,
        url=url,
        alt=alt,
        media_type=media_type,
        position=position,
    )


async def ensure_media_item_for_url(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    url: Optional[str],
    alt: Optional[str] = None,
) -> Optional[MediaItem]:
    """Make sure the pool holds a media item for ``url`` (idempotent, race-safe).

    Used to keep the legacy ``Campaign.image_url`` in the pool whenever image
    generation, regeneration, or the image PATCH sets it. Under the
    per-campaign advisory lock: return the existing row for the URL, or append
    a new one. A blank URL is a no-op and returns None. Does not commit.
    """
    if not url or not url.strip():
        return None
    await lock_campaign_media(session, campaign_id)
    result = await session.execute(
        sa.select(MediaItem)
        .where(MediaItem.campaign_id == campaign_id, MediaItem.url == url)
        .limit(1)
    )
    existing = result.scalars().first()
    if existing is not None:
        return existing
    position = await _next_position(session, campaign_id)
    return await create_media_item(
        session,
        campaign_id=campaign_id,
        client_id=client_id,
        url=url,
        alt=alt,
        position=position,
    )


async def get_media_item(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    media_item_id: uuid.UUID,
) -> Optional[MediaItem]:
    """Return the media item when it belongs to ``campaign_id``, else None."""
    result = await session.execute(
        sa.select(MediaItem).where(
            MediaItem.id == media_item_id,
            MediaItem.campaign_id == campaign_id,
        )
    )
    return result.scalar_one_or_none()


async def get_media_items_by_ids(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    media_item_ids: list[uuid.UUID],
) -> list[MediaItem]:
    """Return the requested media items that belong to ``campaign_id``.

    Ids outside the campaign's pool are simply absent from the result.
    """
    if not media_item_ids:
        return []
    result = await session.execute(
        sa.select(MediaItem).where(
            MediaItem.campaign_id == campaign_id,
            MediaItem.id.in_(media_item_ids),
        )
    )
    return list(result.scalars().all())


# Rendered LinkedIn Document PDFs (Story 28.9) live in media_items too (AD-2),
# but they are generated files, not pool images: the image pool list and the
# pool size cap never include them.
DOCUMENT_MEDIA_TYPE = "document"
# User-provided Video Assets (Story 29.2) live in media_items too, with their
# own list, cap and routes (``services/video_assets``); like documents they are
# never part of the image pool list or its size cap.
VIDEO_MEDIA_TYPE = "video"
_NOT_POOL_IMAGES = (DOCUMENT_MEDIA_TYPE, VIDEO_MEDIA_TYPE)


async def count_media_items(session: AsyncSession, campaign_id: uuid.UUID) -> int:
    """Return the number of images in a Campaign's media pool (documents and videos excluded)."""
    result = await session.execute(
        sa.select(sa.func.count()).select_from(MediaItem).where(
            MediaItem.campaign_id == campaign_id,
            MediaItem.media_type.notin_(_NOT_POOL_IMAGES),
        )
    )
    return int(result.scalar_one_or_none() or 0)


async def delete_media_item(session: AsyncSession, item: MediaItem) -> None:
    """Delete one pool row. Never touches the storage object. Does not commit."""
    await session.delete(item)
    await session.flush()


async def list_media_items_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> list[MediaItem]:
    """Return a campaign's pool images ordered by position then created_at.

    Rendered document PDFs (Story 28.9) and videos (Story 29.2) are excluded: they are not pool images.
    """
    result = await session.execute(
        sa.select(MediaItem)
        .where(
            MediaItem.campaign_id == campaign_id,
            MediaItem.media_type.notin_(_NOT_POOL_IMAGES),
        )
        .order_by(MediaItem.position, MediaItem.created_at)
    )
    return list(result.scalars().all())
