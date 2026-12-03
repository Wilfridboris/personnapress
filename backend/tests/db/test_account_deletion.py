"""Account delete and client delete remove every row of a rich Client.

The seed gives one Client every child table: platform connections, a Plan My
Week roadmap with its Campaign, jobs, generation logs, articles with
revisions, delivery tokens, rich-media rows, a source recording, and the
user's own subscription, usage and jobs. Several of these foreign keys have no
``ON DELETE``, so the delete order matters.

Runs on SQLite with foreign keys enforced (always), and on Postgres when
``TEST_POSTGRES_URL`` is set (opt-in, migrations applied, backend stopped;
see ``test_campaign_posts_postgres.py``). Each Postgres test removes exactly
the rows it created.
"""
import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

from app.db.repositories.clients import delete_client
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    Client,
    ClipSuggestionUsage,
    DeliveryToken,
    GenerationLog,
    Job,
    MediaItem,
    PlatformConnection,
    PostMetric,
    PublishedPost,
    Roadmap,
    SourceRecording,
    Subscription,
    TranscriptionUsage,
    User,
    utcnow,
)
from app.services.account_service import wipe_user

_TABLES = [
    User, Subscription, Client, PlatformConnection, Roadmap, Campaign, Job, GenerationLog,
    PublishedPost, PostMetric, CampaignPost, MediaItem, SourceRecording,
    Article, ArticleRevision, DeliveryToken, TranscriptionUsage, ClipSuggestionUsage,
]

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):  # pragma: no cover - DDL helper
    return "JSON"


async def _sqlite_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    def _create(sync):
        for model in _TABLES:
            model.__table__.create(sync)

    async with engine.begin() as conn:
        await conn.run_sync(_create)
    return engine


def _postgres_engine():
    from tests.db.test_campaign_posts_postgres import _require_local

    return create_async_engine(_require_local(TEST_POSTGRES_URL), poolclass=NullPool)


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def db(request):
    """A session factory plus a tracker of seeded users (removed after a Postgres run)."""
    if request.param == "postgres":
        if not TEST_POSTGRES_URL:
            pytest.skip("TEST_POSTGRES_URL is not set")
        engine = _postgres_engine()
    else:
        engine = await _sqlite_factory()
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    seeded: list[uuid.UUID] = []
    try:
        yield sessions, seeded
    finally:
        if request.param == "postgres" and seeded:
            async with sessions() as s:
                for user_id in seeded:
                    await wipe_user(s, user_id)
                    await s.execute(delete(User).where(User.id == user_id))
                await s.commit()
        await engine.dispose()


async def _seed(session, seeded: list, email: str | None = None) -> dict:
    """One user with a Client that has a row in every child table."""
    now = utcnow()
    user = User(
        email=email or f"account-delete-{uuid.uuid4().hex}@example.com", hashed_password="x", verified=True,
        google_sub=f"google-{uuid.uuid4().hex}", github_installation_id="12345",
    )
    session.add(user)
    await session.flush()
    seeded.append(user.id)
    session.add(Subscription(
        user_id=user.id, stripe_sub_id="sub_1", plan_tier="growth", status="active",
        billing_cycle_start=now, billing_cycle_end=now + timedelta(days=30),
    ))
    client = Client(user_id=user.id, name="Rich client")
    session.add(client)
    await session.flush()
    session.add(PlatformConnection(client_id=client.id, platform="x", encrypted_credentials="enc"))
    roadmap = Roadmap(user_id=user.id, client_id=client.id, brain_dump="week")
    session.add(roadmap)
    await session.flush()
    campaign = Campaign(client_id=client.id, brain_dump="dump", roadmap_id=roadmap.id)
    session.add(campaign)
    await session.flush()
    publish_job = Job(campaign_id=campaign.id, client_id=client.id, user_id=user.id, job_type="publish", status="scheduled")
    ingestion_job = Job(client_id=client.id, job_type="ingestion", status="complete")
    user_job = Job(user_id=user.id, job_type="roadmap", status="complete")
    session.add_all([
        publish_job,
        ingestion_job,
        user_job,
        GenerationLog(user_id=user.id, campaign_id=campaign.id, gemini_tokens=1),
        DeliveryToken(client_id=client.id, name="Site", token_prefix="pp_abc", token_hash="h"),
        CampaignPost(campaign_id=campaign.id, client_id=client.id, platform="linkedin",
                     post_format="document", content={}, status="pending", meta={}, media_refs=[]),
        MediaItem(campaign_id=campaign.id, client_id=client.id, url="https://a/1.pdf",
                  media_type="document", position=0),
        SourceRecording(
            client_id=client.id, user_id=user.id, file_name="talk.mp4", byte_size=10, duration_seconds=60.0,
            width=1920, height=1080, container="mp4", has_audio=True,
            fingerprint=f"v1:10:{uuid.uuid4().hex}{uuid.uuid4().hex}",
        ),
        TranscriptionUsage(user_id=user.id, client_id=client.id, month=date(2026, 12, 1)),
        ClipSuggestionUsage(user_id=user.id, client_id=client.id, month=date(2026, 12, 1)),
    ])
    article = Article(client_id=client.id, campaign_id=campaign.id, slug=f"post-{uuid.uuid4().hex[:8]}",
                      title="Post", html="<p>x</p>")
    published = PublishedPost(campaign_id=campaign.id, client_id=client.id, platform="x",
                              platform_post_id="1", published_at=now)
    session.add_all([article, published])
    await session.flush()
    session.add_all([
        ArticleRevision(article_id=article.id, revision_number=1, title="Post", html="<p>x</p>", source="initial"),
        PostMetric(published_post_id=published.id, client_id=client.id, platform="x", captured_at=now),
    ])
    await session.commit()
    return {
        "user_id": user.id, "client_id": client.id, "campaign_id": campaign.id, "email": user.email,
        "client_job_ids": [str(publish_job.id), str(ingestion_job.id)], "user_job_id": str(user_job.id),
    }


def _job_ids_with_continuations(job_ids) -> set[str]:
    from app.workers.publish_continuation import continuation_job_id

    return {job_id for job_id in job_ids} | {continuation_job_id(job_id) for job_id in job_ids}


async def _count(session, model, column, value) -> int:
    stmt = select(func.count()).select_from(model).where(column == value)
    return (await session.execute(stmt)).scalar_one()


def _client_rows(ids):
    cid, camp = ids["client_id"], ids["campaign_id"]
    return [
        (Client, Client.id, cid),
        (Campaign, Campaign.client_id, cid),
        (PlatformConnection, PlatformConnection.client_id, cid),
        (Roadmap, Roadmap.client_id, cid),
        (Job, Job.client_id, cid),
        (Job, Job.campaign_id, camp),
        (GenerationLog, GenerationLog.campaign_id, camp),
        (Article, Article.client_id, cid),
        (DeliveryToken, DeliveryToken.client_id, cid),
        (CampaignPost, CampaignPost.client_id, cid),
        (MediaItem, MediaItem.client_id, cid),
        (PublishedPost, PublishedPost.client_id, cid),
        (PostMetric, PostMetric.client_id, cid),
        (SourceRecording, SourceRecording.client_id, cid),
    ]


@pytest.mark.asyncio
async def test_client_delete_removes_a_client_with_every_child_table(db):
    from app.services.account_service import add_deleted_campaigns, collect_wipe_targets

    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        article_id = (await session.execute(select(Article.id).where(Article.client_id == ids["client_id"]))).scalar_one()
        targets = await collect_wipe_targets(session, [ids["client_id"]])
        deleted = await delete_client(session, ids["client_id"])
        assert deleted == [ids["campaign_id"]]
        await session.commit()
        targets = add_deleted_campaigns(targets, deleted)
        for model, column, value in _client_rows(ids):
            assert await _count(session, model, column, value) == 0, model.__tablename__
        assert await _count(session, ArticleRevision, ArticleRevision.article_id, article_id) == 0
        # Client delete keeps the account and its subscription.
        assert await _count(session, User, User.id, ids["user_id"]) == 1
        assert await _count(session, Subscription, Subscription.user_id, ids["user_id"]) == 1

        # Scheduler clean-up: the Client's jobs and headless job, not the user's own job.
        job_ids = set(targets.scheduler_job_ids)
        assert _job_ids_with_continuations(ids["client_job_ids"]) <= job_ids
        assert f"headless_{ids['campaign_id']}" in job_ids
        assert not _job_ids_with_continuations([ids["user_job_id"]]) & job_ids


@pytest.mark.asyncio
async def test_client_delete_keeps_another_clients_article_and_unlinks_it(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        other = Client(user_id=ids["user_id"], name="Other client")
        session.add(other)
        await session.flush()
        stray = Article(client_id=other.id, campaign_id=ids["campaign_id"], slug=f"stray-{uuid.uuid4().hex[:8]}",
                        title="Stray", html="<p>y</p>")
        session.add(stray)
        await session.flush()
        session.add(ArticleRevision(article_id=stray.id, revision_number=1, title="Stray", html="<p>y</p>",
                                    source="initial"))
        await session.commit()
        stray_id = stray.id

        await delete_client(session, ids["client_id"])
        await session.commit()

        kept = (await session.execute(select(Article).where(Article.id == stray_id))).scalar_one()
        await session.refresh(kept)
        assert kept.campaign_id is None
        assert kept.client_id == other.id
        assert await _count(session, ArticleRevision, ArticleRevision.article_id, stray_id) == 1


@pytest.mark.asyncio
async def test_account_delete_removes_every_row_and_anonymizes_the_user(db):
    sessions, seeded = db
    async with sessions() as session:
        ids = await _seed(session, seeded)
        article_id = (await session.execute(select(Article.id).where(Article.client_id == ids["client_id"]))).scalar_one()
        targets = await wipe_user(session, ids["user_id"])
        await session.commit()

        assert targets.client_ids == [ids["client_id"]]
        assert targets.campaign_ids == [ids["campaign_id"]]
        assert len(targets.recording_keys) == 1
        job_ids = set(targets.scheduler_job_ids)
        assert f"headless_{ids['campaign_id']}" in job_ids
        assert _job_ids_with_continuations(ids["client_job_ids"] + [ids["user_job_id"]]) <= job_ids

        uid = ids["user_id"]
        for model, column, value in _client_rows(ids):
            assert await _count(session, model, column, value) == 0, model.__tablename__
        assert await _count(session, ArticleRevision, ArticleRevision.article_id, article_id) == 0
        for model, column in (
            (Client, Client.user_id), (Roadmap, Roadmap.user_id), (Job, Job.user_id),
            (GenerationLog, GenerationLog.user_id), (Subscription, Subscription.user_id),
            (SourceRecording, SourceRecording.user_id), (TranscriptionUsage, TranscriptionUsage.user_id),
            (ClipSuggestionUsage, ClipSuggestionUsage.user_id),
        ):
            assert await _count(session, model, column, uid) == 0, model.__tablename__

        user = (await session.execute(select(User).where(User.id == uid))).scalar_one()
        assert user.email.startswith("deleted_") and user.email.endswith("@anonymized.invalid")
        assert user.hashed_password is None and user.google_sub is None and user.stripe_customer_id is None
        assert user.github_installation_id is None
        assert ids["email"] not in user.email


@pytest.mark.asyncio
async def test_deleted_email_cannot_log_in_and_can_register_and_delete_again(db):
    from app.services.auth_service import login_user

    sessions, seeded = db
    email = f"again-{uuid.uuid4().hex}@example.com"
    async with sessions() as session:
        first = await _seed(session, seeded, email=email)
        await wipe_user(session, first["user_id"])
        await session.commit()

        response = await login_user(email, "x", session)
        assert response.status_code == 401

        # The same email registers again, and a second delete does not collide.
        second = await _seed(session, seeded, email=email)
        await wipe_user(session, second["user_id"])
        await session.commit()
        emails = (await session.execute(
            select(User.email).where(User.id.in_([first["user_id"], second["user_id"]]))
        )).scalars().all()
        assert len(set(emails)) == 2
