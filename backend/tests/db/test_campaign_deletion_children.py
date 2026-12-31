"""Deleting Campaigns removes the rich-media rows that reference them (engine hardening).

``campaign_posts``, ``media_items``, and ``published_posts`` (plus the
``post_metrics`` that reference published posts) have foreign keys to
``campaigns`` without ON DELETE CASCADE. The delete paths now remove them in
FK order first. Runs the real ``delete_client`` on SQLite with foreign keys
enforced (JSONB rendered as JSON); it proves the delete order, not Postgres.
"""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.db.repositories.clients import delete_client
from app.db.repositories.models import (
    AgentToken,
    Article,
    ArticleRevision,
    Campaign,
    ClipSuggestionUsage,
    DeliveryToken,
    TranscriptionUsage,
    CampaignPost,
    Client,
    GenerationLog,
    Job,
    MediaItem,
    OAuthApp,
    OAuthConnection,
    OAuthRequest,
    OAuthToken,
    PlatformConnection,
    Subscription,
    PostMetric,
    PublishedPost,
    Roadmap,
    SourceRecording,
    User,
    YouTubeUploadDay,
    utcnow,
)

_TABLES = [
    User, Subscription, Client, PlatformConnection, Roadmap, Campaign, Job, GenerationLog,
    PublishedPost, PostMetric, CampaignPost, MediaItem, SourceRecording,
    AgentToken, OAuthApp, OAuthConnection, OAuthRequest, OAuthToken, Article, ArticleRevision, DeliveryToken, TranscriptionUsage, ClipSuggestionUsage,
    YouTubeUploadDay,
]


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):  # pragma: no cover - DDL helper
    return "JSON"


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    def _create(sync):
        for model in _TABLES:
            model.__table__.create(sync)

    async with engine.begin() as conn:
        await conn.run_sync(_create)
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


async def _seed(session) -> tuple[uuid.UUID, uuid.UUID]:
    user = User(email=f"{uuid.uuid4().hex}@example.com")
    session.add(user)
    await session.flush()
    client = Client(user_id=user.id, name="Client")
    session.add(client)
    await session.flush()
    campaign = Campaign(client_id=client.id, brain_dump="dump")
    session.add(campaign)
    await session.flush()
    published = PublishedPost(
        campaign_id=campaign.id, client_id=client.id, platform="x",
        platform_post_id="1", published_at=utcnow(),
    )
    session.add(published)
    await session.flush()
    session.add(PostMetric(published_post_id=published.id, client_id=client.id, platform="x", captured_at=utcnow()))
    document = CampaignPost(campaign_id=campaign.id, client_id=client.id, platform="linkedin",
                            post_format="document", content={}, status="published", meta={}, media_refs=[])
    session.add(document)
    await session.flush()
    session.add(PostMetric(campaign_post_id=document.id, client_id=client.id, platform="linkedin", captured_at=utcnow()))
    session.add(MediaItem(campaign_id=campaign.id, client_id=client.id, url="https://a/1.pdf",
                          media_type="document", position=0))
    session.add(SourceRecording(
        client_id=client.id, user_id=user.id, file_name="talk.mp4", byte_size=10, duration_seconds=60.0,
        width=1920, height=1080, container="mp4", has_audio=True, fingerprint="v1:10:" + "a" * 64,
    ))
    await session.commit()
    return client.id, campaign.id


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.asyncio
async def test_delete_client_removes_campaign_children_in_fk_order(session_factory):
    async with session_factory() as session:
        client_id, campaign_id = await _seed(session)
        deleted = await delete_client(session, client_id)
        await session.commit()
        assert deleted == [campaign_id]
        for model in (Campaign, CampaignPost, MediaItem, PublishedPost, PostMetric, SourceRecording):
            assert await _count(session, model) == 0, model.__tablename__


@pytest.mark.asyncio
async def test_without_the_child_deletes_the_campaign_delete_fails(session_factory):
    # Guards the test itself: the FKs really block a bare Campaign delete.
    async with session_factory() as session:
        client_id, _ = await _seed(session)
        with patch("app.db.repositories.clients.delete_campaign_children", AsyncMock()):
            with pytest.raises(IntegrityError):
                await delete_client(session, client_id)
                await session.commit()


@pytest.mark.asyncio
async def test_account_deletion_removes_campaign_children_and_returns_ids(session_factory):
    from app.services.account_service import wipe_user

    async with session_factory() as session:
        client_id, campaign_id = await _seed(session)
        user_id = (await session.execute(select(Client.user_id).where(Client.id == client_id))).scalar_one()
        targets = await wipe_user(session, user_id)
        await session.commit()
        assert targets.campaign_ids == [campaign_id]
        for model in (Campaign, CampaignPost, MediaItem, PublishedPost, PostMetric, SourceRecording):
            assert await _count(session, model) == 0, model.__tablename__


@pytest.mark.asyncio
async def test_collect_wipe_targets_lists_recording_audio_keys(session_factory):
    """Story 31.2: the recording keys whose stored audio and exports a wipe removes after commit."""
    from app.services.account_service import collect_wipe_targets

    async with session_factory() as session:
        client_id, _ = await _seed(session)
        rec_id = (await session.execute(select(SourceRecording.id))).scalar_one()
        assert (await collect_wipe_targets(session, [client_id])).recording_keys == [(client_id, rec_id)]
        assert (await collect_wipe_targets(session, [uuid.uuid4()])).recording_keys == []
