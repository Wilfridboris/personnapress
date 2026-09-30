import uuid
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import MediaItem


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
    order; ``position`` is a stable per-item ordinal within the pool.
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


async def list_media_items_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> list[MediaItem]:
    """Return all media_items for a campaign ordered by position then created_at."""
    result = await session.execute(
        sa.select(MediaItem)
        .where(MediaItem.campaign_id == campaign_id)
        .order_by(MediaItem.position, MediaItem.created_at)
    )
    return list(result.scalars().all())
