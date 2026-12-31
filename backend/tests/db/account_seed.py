"""Shared seed for the account delete and account export tests.

``_seed`` gives one user a Client with a row in every child table: platform
connections, a Plan My Week roadmap with its Campaign, jobs, generation logs,
articles with revisions, delivery tokens, rich-media rows, a source recording
with its transcript and a clip, and the user's own subscription, usage,
access token and jobs. Secret and internal values are planted with distinctive strings (see
``PLANTED``) so the export test can prove none of them leaks.

The ``db`` fixture runs on SQLite with foreign keys enforced (always), and on
Postgres when ``TEST_POSTGRES_URL`` is set (opt-in, migrations applied, backend
stopped; see ``test_campaign_posts_postgres.py``). Each Postgres test removes
exactly the rows it created.
"""
import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

from app.db.repositories.models import (
    AgentToken,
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
    OAuthApp,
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
    utcnow,
)
from app.services.account_service import wipe_user

_TABLES = [
    User, Subscription, Client, PlatformConnection, Roadmap, Campaign, Job, GenerationLog,
    PublishedPost, PostMetric, CampaignPost, MediaItem, SourceRecording, SourceTranscript, Clip,
    Article, ArticleRevision, DeliveryToken, TranscriptionUsage, YouTubeUploadDay, ClipSuggestionUsage,
    AgentToken, OAuthApp, OAuthConnection, OAuthRequest, OAuthToken,
]

TEST_POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")

#: Secret or internal values planted by ``_seed``; none may appear in an export.
PLANTED = {
    "hashed_password": "PLANTED_HASHED_PASSWORD_7f3a",
    "google_sub": "PLANTED_GOOGLE_SUB_7f3a",
    "stripe_customer_id": "cus_PLANTED_7f3a",
    "stripe_sub_id": "sub_PLANTED_7f3a",
    "github_installation_id": "PLANTED_GITHUB_INSTALL_7f3a",
    "encrypted_credentials": "PLANTED_ENCRYPTED_CREDENTIALS_7f3a",
    "token_hash": "PLANTED_TOKEN_HASH_7f3a",
    "agent_token_hash": "PLANTED_AGENT_TOKEN_HASH_7f3a",
    "oauth_token_hash": "PLANTED_OAUTH_TOKEN_HASH_7f3a",
    "oauth_code_hash": "PLANTED_OAUTH_CODE_HASH_7f3a",
    "oauth_state": "PLANTED_OAUTH_STATE_7f3a",
    "media_storage_path": "PLANTED_MEDIA_STORAGE_PATH_7f3a",
    "pending_media_url": "https://storage.example/PLANTED_PENDING_VIDEO_7f3a.mp4",
    "metric_raw": "PLANTED_METRIC_RAW_7f3a",
    "audio_part_path": "PLANTED_AUDIO_PART_PATH_7f3a",
    "fingerprint": "PLANTED_FINGERPRINT_7f3a",
    "clip_storage_path": "PLANTED_CLIP_STORAGE_PATH_7f3a",
    "clip_storage_bucket": "PLANTED_CLIP_BUCKET_7f3a",
    "clip_pending_delete": "PLANTED_CLIP_PENDING_DELETE_7f3a",
    "job_result": "PLANTED_JOB_RESULT_7f3a",
    "publish_progress": "PLANTED_PUBLISH_PROGRESS_7f3a",
    "transcript_word": "PLANTED_WORD_TIMING_7f3a",
    "document_sha": "PLANTED_DOCUMENT_SHA_7f3a",
    "clip_fingerprint": "PLANTED_CLIP_FINGERPRINT_7f3a",
    "clip_render": "PLANTED_CLIP_RENDER_7f3a",
}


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
        email=email or f"account-delete-{uuid.uuid4().hex}@example.com",
        hashed_password=PLANTED["hashed_password"], verified=True,
        google_sub=f"{PLANTED['google_sub']}-{uuid.uuid4().hex}",
        stripe_customer_id=PLANTED["stripe_customer_id"],
        github_installation_id=PLANTED["github_installation_id"], github_installation_proven_at=now,
    )
    session.add(user)
    await session.flush()
    seeded.append(user.id)
    session.add(Subscription(
        user_id=user.id, stripe_sub_id=PLANTED["stripe_sub_id"], plan_tier="growth", status="active",
        billing_cycle_start=now, billing_cycle_end=now + timedelta(days=30),
    ))
    session.add(AgentToken(
        user_id=user.id, name="My agent", token_prefix="ppa_seed", scope="draft",
        token_hash=f"{PLANTED['agent_token_hash']}-{uuid.uuid4().hex}",
    ))
    app = OAuthApp(name="My AI app", redirect_uris=["https://ai.example/callback"], auth_method="none", connected_at=now)
    session.add(app)
    await session.flush()
    connected = OAuthConnection(
        user_id=user.id, app_id=app.id, name=app.name, redirect_uri=app.redirect_uris[0], scope="full",
    )
    session.add(connected)
    await session.flush()
    session.add(OAuthRequest(
        app_id=app.id, ticket_hash=uuid.uuid4().hex, redirect_uri=app.redirect_uris[0], state=PLANTED["oauth_state"],
        code_challenge="x", user_id=user.id, scope="full", decided_at=now, code_used_at=now,
        code_hash=f"{PLANTED['oauth_code_hash']}-{uuid.uuid4().hex}", connection_id=connected.id,
    ))
    session.add(OAuthToken(
        connection_id=connected.id, kind="refresh", token_hash=f"{PLANTED['oauth_token_hash']}-{uuid.uuid4().hex}",
    ))
    client = Client(user_id=user.id, name="Rich client", voice_samples=[{"text": "Voice sample text"}])
    session.add(client)
    await session.flush()
    session.add(PlatformConnection(client_id=client.id, platform="x",
                                   encrypted_credentials=PLANTED["encrypted_credentials"]))
    roadmap = Roadmap(user_id=user.id, client_id=client.id, brain_dump="Roadmap brain dump")
    session.add(roadmap)
    await session.flush()
    campaign = Campaign(client_id=client.id, brain_dump="Campaign brain dump", roadmap_id=roadmap.id,
                        blog_html="<p>Campaign blog body</p>", linkedin_post="Campaign LinkedIn text",
                        image_url="https://storage.example/generated-images/featured.png")
    session.add(campaign)
    await session.flush()
    publish_job = Job(campaign_id=campaign.id, client_id=client.id, user_id=user.id, job_type="publish",
                      status="scheduled", result={"detail": PLANTED["job_result"]})
    ingestion_job = Job(client_id=client.id, job_type="ingestion", status="complete")
    user_job = Job(user_id=user.id, job_type="roadmap", status="complete")
    image_item = MediaItem(
        campaign_id=campaign.id, client_id=client.id, url="https://storage.example/pool/image.png",
        media_type="image", position=1,
        meta={"status": "ready", "storage_path": PLANTED["media_storage_path"]},
    )
    session.add_all([
        publish_job,
        ingestion_job,
        user_job,
        GenerationLog(user_id=user.id, campaign_id=campaign.id, gemini_tokens=1),
        DeliveryToken(client_id=client.id, name="Site", token_prefix="pp_abc", token_hash=PLANTED["token_hash"]),
        document_post := CampaignPost(campaign_id=campaign.id, client_id=client.id, platform="linkedin",
                     post_format="document", content={"text": "Campaign post text"}, status="pending",
                     meta={"publish_progress": {"step": PLANTED["publish_progress"]},
                           "publish_attempt": {"id": PLANTED["publish_progress"]},
                           "document_render": {"status": "ready", "url": "https://storage.example/docs/1.pdf",
                                               "page_count": 3, "media_item_id": "doc-item-1",
                                               "sha256": PLANTED["document_sha"], "content_hash": "h"}},
                     media_refs=[]),
        MediaItem(campaign_id=campaign.id, client_id=client.id, url="https://storage.example/docs/1.pdf",
                  media_type="document", position=0),
        image_item,
        MediaItem(campaign_id=campaign.id, client_id=client.id, url=PLANTED["pending_media_url"],
                  media_type="video", position=2, meta={"status": "pending"}),
        TranscriptionUsage(user_id=user.id, client_id=client.id, month=date(2026, 12, 1), seconds=42.0),
        YouTubeUploadDay(user_id=user.id, day=date(2026, 12, 1), sessions=3),
        ClipSuggestionUsage(user_id=user.id, client_id=client.id, month=date(2026, 12, 1), runs=2),
    ])
    recording = SourceRecording(
        client_id=client.id, user_id=user.id, file_name="talk.mp4", byte_size=10, duration_seconds=60.0,
        width=1920, height=1080, container="mp4", has_audio=True,
        fingerprint=f"v1:10:{PLANTED['fingerprint']}-{uuid.uuid4().hex}",
        audio_parts=[{"index": 0, "start_seconds": 0, "duration_seconds": 60, "byte_size": 10,
                      "path": PLANTED["audio_part_path"]}],
    )
    article = Article(client_id=client.id, campaign_id=campaign.id, slug=f"post-{uuid.uuid4().hex[:8]}",
                      title="Post", html="<p>Article body</p>")
    published = PublishedPost(campaign_id=campaign.id, client_id=client.id, platform="x",
                              platform_post_id="1", published_at=now)
    session.add_all([recording, article, published])
    await session.flush()
    session.add_all([
        ArticleRevision(article_id=article.id, revision_number=1, title="Post", html="<p>Revision body</p>",
                        source="initial"),
        PostMetric(published_post_id=published.id, client_id=client.id, platform="x", captured_at=now,
                   impressions=10, raw={"payload": PLANTED["metric_raw"]}),
        PostMetric(campaign_post_id=document_post.id, client_id=client.id, platform="linkedin", captured_at=now,
                   impressions=20, reach=15, avg_watch_ms=4200, raw={"payload": PLANTED["metric_raw"]}),
        SourceTranscript(
            recording_id=recording.id, client_id=client.id, provider="test", model="test",
            duration_seconds=60.0, word_count=2,
            words={"v": 1, "start": [0.0, 0.5], "end": [0.4, 0.9], "raw": [PLANTED["transcript_word"], "x"],
                   "text": [PLANTED["transcript_word"], "x"]},
            segments={"v": 1, "start": [0.0], "end": [0.9], "text": ["Transcript segment text"],
                      "first_word": [0]},
            text="Transcript full text",
        ),
        Clip(
            recording_id=recording.id, client_id=client.id, user_id=user.id, start_seconds=0.0,
            end_seconds=10.0, title="Clip title", status="accepted", origin="manual",
            export_state="exported",
            export={"target": "local", "url": "https://storage.example/clip-exports/clip.mp4",
                    "storage_path": PLANTED["clip_storage_path"],
                    "storage_bucket": PLANTED["clip_storage_bucket"],
                    "pending_delete_path": PLANTED["clip_pending_delete"], "declared_bytes": 987654321,
                    "fingerprint": PLANTED["clip_fingerprint"], "render": {"encoder": PLANTED["clip_render"]}},
            video_media_item_id=image_item.id, campaign_id=campaign.id,
        ),
    ])
    await session.commit()
    return {
        "user_id": user.id, "client_id": client.id, "campaign_id": campaign.id, "email": user.email,
        "recording_id": recording.id, "article_id": article.id,
        "client_job_ids": [str(publish_job.id), str(ingestion_job.id)], "user_job_id": str(user_job.id),
    }
