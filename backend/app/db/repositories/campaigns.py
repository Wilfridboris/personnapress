import uuid
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.db.repositories.models import (
    Campaign,
    CampaignPost,
    MediaItem,
    PostMetric,
    PublishedPost,
    utcnow,
)


async def delete_campaign_children(session: AsyncSession, campaign_ids: Sequence[uuid.UUID]) -> None:
    """Delete the rich-media rows that reference these Campaigns, in FK order.

    ``post_metrics`` (references ``published_posts``), then ``published_posts``,
    ``campaign_posts``, and ``media_items``. None of these foreign keys cascade,
    so a Campaign delete fails without this. Explicit ordered deletes in the
    service (not ``ON DELETE CASCADE``): every delete path already runs inside
    one transaction that collects the Campaign ids first, so the stored files
    (rendered LinkedIn Document PDFs) are still removed after the commit, and
    no schema migration is needed. Runs in the caller's transaction; no commit.
    """
    ids = list(campaign_ids)
    if not ids:
        return
    published_ids = select(PublishedPost.id).where(PublishedPost.campaign_id.in_(ids))
    await session.execute(delete(PostMetric).where(PostMetric.published_post_id.in_(published_ids)))
    await session.execute(delete(PublishedPost).where(PublishedPost.campaign_id.in_(ids)))
    await session.execute(delete(CampaignPost).where(CampaignPost.campaign_id.in_(ids)))
    await session.execute(delete(MediaItem).where(MediaItem.campaign_id.in_(ids)))


async def create_campaign(
    session: AsyncSession,
    client_id: uuid.UUID,
    brain_dump: str,
    target_keyword: Optional[str] = None,
    target_audience: Optional[str] = None,
    secondary_keywords: Optional[str] = None,
    campaign_type: str = "blog_full",
    skip_image: bool = False,
    target_word_count: Optional[str] = None,
    article_template: Optional[str] = None,
    generation_mode: Optional[str] = None,
) -> Campaign:
    campaign = Campaign(
        client_id=client_id,
        brain_dump=brain_dump,
        status="pending_approval",
        target_keyword=target_keyword,
        target_audience=target_audience,
        secondary_keywords=secondary_keywords,
        campaign_type=campaign_type,
        skip_image=skip_image,
        target_word_count=target_word_count,
        article_template=article_template,
        generation_mode=generation_mode,
    )
    session.add(campaign)
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def get_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
) -> Optional[Campaign]:
    result = await session.execute(select(Campaign).where(Campaign.id == campaign_id))
    return result.scalar_one_or_none()


async def update_campaign_status(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    status: str,
) -> Optional[Campaign]:
    campaign = await get_campaign(session, campaign_id)
    if not campaign:
        return None
    campaign.status = status
    campaign.updated_at = utcnow()
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def update_campaign_scheduled_at(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    scheduled_at: Optional[datetime],
) -> Optional[Campaign]:
    campaign = await get_campaign(session, campaign_id)
    if not campaign:
        return None
    campaign.scheduled_at = scheduled_at
    campaign.updated_at = utcnow()
    await session.flush()
    await session.refresh(campaign)
    return campaign


async def get_due_scheduled_campaigns(
    session: AsyncSession,
    cutoff: datetime,
    limit: int,
) -> Sequence[Campaign]:
    """Return approved campaigns whose scheduled_at has passed the cutoff.

    Uses ``with_for_update(skip_locked=True)`` so concurrent workers never
    claim the same campaign.  Callers should set ``cutoff = utcnow() -
    timedelta(seconds=60)`` to avoid racing an on-time APScheduler fire.
    """
    result = await session.execute(
        select(Campaign)
        .where(
            Campaign.status == "approved",
            Campaign.scheduled_at.is_not(None),
            Campaign.scheduled_at <= cutoff,
        )
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return result.scalars().all()


async def update_campaign_content(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    blog_html: str,
    voice_score: dict,
    x_post: str,
    linkedin_post: str,
) -> Optional[Campaign]:
    """Atomically update all text generation fields on a campaign."""
    campaign = await get_campaign(session, campaign_id)
    if not campaign:
        return None
    campaign.blog_html = blog_html
    campaign.voice_score = voice_score
    campaign.x_post = x_post
    campaign.linkedin_post = linkedin_post
    await session.flush()
    await session.refresh(campaign)
    return campaign
