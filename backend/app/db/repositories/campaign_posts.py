import uuid
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import CampaignPost, utcnow


async def upsert_campaign_post(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    platform: str,
    post_format: str,
    content: dict,
    status: str,
    platform_post_id: Optional[str] = None,
    permalink: Optional[str] = None,
    published_at: Optional[datetime] = None,
) -> None:
    """Insert or update a campaign_posts row for (campaign_id, platform, post_format).

    Mirrors ``upsert_published_post`` semantics: the conflict target is the
    ``(campaign_id, platform, post_format)`` unique key and on conflict we
    update the result fields (content/status/platform_post_id/permalink/
    published_at) while keeping the existing ``id``/``created_at``.

    Commits internally so the dual-write shares the fault-isolated,
    self-committing behavior of the ``PublishedPost`` capture path.
    """
    stmt = (
        pg_insert(CampaignPost)
        .values(
            id=uuid.uuid4(),
            campaign_id=campaign_id,
            client_id=client_id,
            platform=platform,
            post_format=post_format,
            content=content,
            status=status,
            platform_post_id=platform_post_id,
            permalink=permalink,
            published_at=published_at,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        .on_conflict_do_update(
            index_elements=["campaign_id", "platform", "post_format"],
            set_={
                "content": content,
                "status": status,
                "platform_post_id": platform_post_id,
                "permalink": permalink,
                "published_at": published_at,
                "updated_at": utcnow(),
            },
        )
    )
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def get_campaign_post(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
) -> Optional[CampaignPost]:
    """Return the campaign_posts row for (campaign_id, platform, post_format), or None."""
    result = await session.execute(
        sa.select(CampaignPost).where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
        )
    )
    return result.scalar_one_or_none()


async def list_campaign_posts_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> list[CampaignPost]:
    """Return all campaign_posts rows for a campaign."""
    result = await session.execute(
        sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign_id)
    )
    return list(result.scalars().all())
