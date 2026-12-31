"""Account delete and client delete remove every row of a rich Client.

The shared seed (``tests/db/account_seed.py``) gives one Client every child
table. Several of these foreign keys have no ``ON DELETE``, so the delete
order matters. Runs on SQLite always and on Postgres when ``TEST_POSTGRES_URL``
is set (see the seed module).
"""
import uuid

import pytest
from sqlalchemy import func, select

from app.db.repositories.clients import delete_client
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    Client,
    Clip,
    ClipSuggestionUsage,
    DeliveryToken,
    GenerationLog,
    Job,
    MediaItem,
    OAuthConnection,
    OAuthRequest,
    OAuthToken,
    PlatformConnection,
    PostMetric,
    PublishedPost,
    Roadmap,
    SourceRecording,
    SourceTranscript,
    Subscription,
    TranscriptionUsage,
    User,
    YouTubeUploadDay,
)
from app.services.account_service import wipe_user
from tests.db.account_seed import _seed, db  # noqa: F401  (db is a fixture)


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
        (SourceTranscript, SourceTranscript.client_id, cid),
        (Clip, Clip.client_id, cid),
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
        connected = (await session.execute(
            select(OAuthConnection.id).where(OAuthConnection.user_id == ids["user_id"])
        )).scalar_one()
        assert await _count(session, OAuthToken, OAuthToken.connection_id, connected) == 1
        targets = await wipe_user(session, ids["user_id"])
        await session.commit()

        assert await _count(session, OAuthToken, OAuthToken.connection_id, connected) == 0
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
            (ClipSuggestionUsage, ClipSuggestionUsage.user_id), (YouTubeUploadDay, YouTubeUploadDay.user_id),
            (OAuthConnection, OAuthConnection.user_id), (OAuthRequest, OAuthRequest.user_id),
        ):
            assert await _count(session, model, column, uid) == 0, model.__tablename__

        user = (await session.execute(select(User).where(User.id == uid))).scalar_one()
        assert user.email.startswith("deleted_") and user.email.endswith("@anonymized.invalid")
        assert user.hashed_password is None and user.google_sub is None and user.stripe_customer_id is None
        assert user.github_installation_id is None and user.github_installation_proven_at is None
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
