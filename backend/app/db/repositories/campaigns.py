import uuid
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

    ``post_metrics`` (references ``published_posts`` and ``campaign_posts``), then
    ``published_posts``, ``campaign_posts``, and ``media_items``. Only the key from
    ``post_metrics`` to ``campaign_posts`` cascades, so a Campaign delete fails without this. Explicit ordered deletes in the
    service (not ``ON DELETE CASCADE``): every delete path already runs inside
    one transaction that collects the Campaign ids first, so the stored files
    (rendered LinkedIn Document PDFs) are still removed after the commit, and
    no schema migration is needed. Runs in the caller's transaction; no commit.
    """
    ids = list(campaign_ids)
    if not ids:
        return
    published_ids = select(PublishedPost.id).where(PublishedPost.campaign_id.in_(ids))
    post_ids = select(CampaignPost.id).where(CampaignPost.campaign_id.in_(ids))
    await session.execute(delete(PostMetric).where(PostMetric.campaign_post_id.in_(post_ids)))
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


async def campaign_statuses(session: AsyncSession, campaign_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The status of each of these Campaigns, in one query."""
    if not campaign_ids:
        return {}
    result = await session.execute(select(Campaign.id, Campaign.status).where(Campaign.id.in_(campaign_ids)))
    return {campaign_id: getattr(status, "value", status) for campaign_id, status in result.all()}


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
