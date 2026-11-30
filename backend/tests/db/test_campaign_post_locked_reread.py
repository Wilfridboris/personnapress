"""The locked re-read of a campaign_posts leg sees changes made by another transaction.

Engine hardening (Epic 28 retrospective): ``get_campaign_post(for_update=True)``
must not hand back the session's identity-map copy with stale attributes.
Runs the real repository function on an in-memory SQLite database (JSONB is
rendered as JSON there; SQLite has no row locks, so FOR UPDATE is dropped):
it proves the identity-map refresh, not Postgres locking.
"""
import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.db.repositories.campaign_posts import get_campaign_post
from app.db.repositories.models import CampaignPost


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):  # pragma: no cover - DDL helper
    return "JSON"


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: CampaignPost.__table__.create(sync))
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


@pytest.mark.asyncio
async def test_locked_reread_sees_status_meta_and_media_refs_changed_elsewhere(session_factory):
    campaign_id = uuid.uuid4()
    async with session_factory() as setup:
        setup.add(
            CampaignPost(
                campaign_id=campaign_id,
                client_id=uuid.uuid4(),
                platform="x",
                post_format="poll",
                content={"question": "q"},
                status="pending",
                meta={},
                media_refs=[],
            )
        )
        await setup.commit()

    async with session_factory() as worker:
        snapshot = await get_campaign_post(worker, campaign_id, "x", "poll")
        assert snapshot.status == "pending"

        # Another transaction publishes the leg and records progress meanwhile.
        async with session_factory() as other:
            await other.execute(
                update(CampaignPost)
                .where(CampaignPost.campaign_id == campaign_id)
                .values(status="published", meta={"publish_progress": [{"step": "s", "ref": "1"}]}, media_refs=["m1"])
            )
            await other.commit()

        # Without the lock option the identity map still says pending.
        plain = await get_campaign_post(worker, campaign_id, "x", "poll")
        assert plain is snapshot and plain.status == "pending"

        locked = await get_campaign_post(worker, campaign_id, "x", "poll", for_update=True)
        assert locked is snapshot
        status = locked.status.value if hasattr(locked.status, "value") else locked.status
        assert status == "published"
        assert locked.meta == {"publish_progress": [{"step": "s", "ref": "1"}]}
        assert locked.media_refs == ["m1"]
