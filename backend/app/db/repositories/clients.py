import uuid
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import and_, case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.campaigns import delete_campaign_children
from app.db.repositories.source_recordings import delete_recordings_for_clients
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    Client,
    DeliveryToken,
    GenerationLog,
    Job,
    PlatformConnection,
    Roadmap,
    UnscheduledReason,
)


async def create_client(
    session: AsyncSession,
    user_id: uuid.UUID,
    name: str,
    website_url: Optional[str],
) -> Client:
    client = Client(user_id=user_id, name=name, website_url=website_url)
    session.add(client)
    await session.flush()
    await session.refresh(client)
    return client


async def get_client(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> Optional[Client]:
    result = await session.execute(select(Client).where(Client.id == client_id))
    return result.scalar_one_or_none()


async def get_clients_by_user(
    session: AsyncSession,
    user_id: uuid.UUID,
) -> list:
    stmt = (
        select(
            Client,
            func.count(Campaign.id).label("campaign_count"),
            func.max(
                case(
                    (Job.status.in_(["pending", "in_progress"]), 1),
                    else_=0,
                )
            ).label("has_active_ingestion"),
        )
        .outerjoin(Campaign, Campaign.client_id == Client.id)
        .outerjoin(
            Job,
            and_(Job.client_id == Client.id, Job.job_type == "ingestion"),
        )
        .where(Client.user_id == user_id)
        .group_by(Client.id)
        .order_by(Client.name)
    )
    result = await session.execute(stmt)
    return result.all()


async def get_campaign_count(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> int:
    result = await session.execute(
        select(func.count()).select_from(Campaign).where(Campaign.client_id == client_id)
    )
    return result.scalar_one()


async def update_client(
    session: AsyncSession,
    client_id: uuid.UUID,
    **fields: object,
) -> Optional[Client]:
    client = await get_client(session, client_id)
    if not client:
        return None
    for key, value in fields.items():
        setattr(client, key, value)
    client.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.add(client)
    await session.flush()
    await session.refresh(client)
    return client


async def unlink_articles(session: AsyncSession, campaign_ids: Sequence[uuid.UUID]) -> None:
    """Take these Campaigns off the articles of other Clients before the Campaigns are deleted.

    Such an article is not the deleted Client's data: it stays, and without the
    link the Campaign delete cannot fail on the foreign key. A scheduled one
    loses its time and says why, since nobody can approve its text any more.
    """
    await session.execute(
        update(Article).where(Article.campaign_id.in_(campaign_ids)).values(
            campaign_id=None,
            scheduled_at=None,
            unscheduled_reason=case(
                (Article.scheduled_at.is_not(None), UnscheduledReason.blog_removed.value),
                else_=Article.unscheduled_reason,
            ),
        )
    )


async def delete_client_rows(
    session: AsyncSession,
    client_ids: Sequence[uuid.UUID],
) -> list[uuid.UUID]:
    """Delete these Clients and every row that hangs off them; return the deleted Campaign ids.

    One FK-safe order serves client delete and account delete (several of
    these foreign keys have no ``ON DELETE``): generation_logs, jobs (by
    Campaign and by Client), platform_connections, article_revisions then
    articles, Campaign children then campaigns, roadmaps, delivery_tokens,
    recordings, clients. Runs in the caller's transaction; no commit. The
    returned ids let the caller remove stored files after the commit.
    """
    ids = list(client_ids)
    if not ids:
        return []
    campaign_ids_result = await session.execute(
        select(Campaign.id).where(Campaign.client_id.in_(ids))
    )
    campaign_ids = [row[0] for row in campaign_ids_result.all()]

    if campaign_ids:
        await session.execute(
            delete(GenerationLog).where(GenerationLog.campaign_id.in_(campaign_ids))
        )
        await session.execute(delete(Job).where(Job.campaign_id.in_(campaign_ids)))
    await session.execute(delete(Job).where(Job.client_id.in_(ids)))

    await session.execute(
        delete(PlatformConnection).where(PlatformConnection.client_id.in_(ids))
    )

    # Articles reference both the Client and (optionally) a Campaign.
    article_ids = select(Article.id).where(Article.client_id.in_(ids))
    await session.execute(delete(ArticleRevision).where(ArticleRevision.article_id.in_(article_ids)))
    await session.execute(delete(Article).where(Article.client_id.in_(ids)))
    if campaign_ids:
        await unlink_articles(session, campaign_ids)

    # Rows that reference those Campaigns without a cascade
    # (the metrics of its posts, published_posts, campaign_posts, media_items).
    await delete_campaign_children(session, campaign_ids)
    await session.execute(delete(Campaign).where(Campaign.client_id.in_(ids)))

    await session.execute(delete(Roadmap).where(Roadmap.client_id.in_(ids)))
    await session.execute(delete(DeliveryToken).where(DeliveryToken.client_id.in_(ids)))

    # Source recordings (Story 31.2). The FK also cascades; deleting here keeps
    # SQLite tests and databases without the cascade consistent. The caller
    # removes their stored audio after commit.
    await delete_recordings_for_clients(session, ids)

    await session.execute(delete(Client).where(Client.id.in_(ids)))
    await session.flush()
    return campaign_ids


async def delete_client(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Delete a client and its rows; return the deleted Campaign ids.

    The ids let the caller remove stored files (rendered LinkedIn Document
    PDFs, Story 28.9) after the transaction commits.
    """
    return await delete_client_rows(session, [client_id])
