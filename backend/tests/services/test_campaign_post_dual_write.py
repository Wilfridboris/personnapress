"""Tests for Story 27.1: campaign_posts repository, media_items repository,
and the publish dual-write into campaign_posts.

These are unit tests using mocks (no live DB), matching the project pattern in
tests/services/test_published_posts_capture.py.
"""
import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _make_campaign(client_id=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.blog_html = "<h1>Title</h1><p>Body</p>"
    c.x_post = "X post text"
    c.linkedin_post = "LinkedIn post text"
    c.instagram_caption = None
    c.facebook_post = None
    c.threads_post = None
    c.image_url = "https://cdn.example.com/img.png"
    return c


def _make_connection(platform, creds):
    from app.core.security import encrypt_credential
    conn = MagicMock()
    conn.platform = platform
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds))
    return conn


# ---------------------------------------------------------------------------
# Repository: upsert_campaign_post — ON CONFLICT (campaign_id, platform, post_format)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upsert_campaign_post_is_on_conflict_three_column_key():
    """UPSERT targets the (campaign_id, platform, post_format) unique key and DO UPDATEs."""
    from app.db.repositories.campaign_posts import upsert_campaign_post
    from sqlalchemy.dialects import postgresql

    execute_calls = []
    committed = []
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=lambda stmt: execute_calls.append(stmt) or MagicMock())
    session.commit = AsyncMock(side_effect=lambda: committed.append(True))

    await upsert_campaign_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="linkedin",
        post_format="feed",
        content={"text": "hi"},
        status="published",
        platform_post_id="urn:li:share:1",
        permalink="https://linkedin.com/x",
        published_at=datetime.now(timezone.utc),
    )

    assert len(execute_calls) == 1
    assert len(committed) == 1
    compiled = str(execute_calls[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT" in compiled
    # conflict target must include all three columns
    for col in ("campaign_id", "platform", "post_format"):
        assert col in compiled


@pytest.mark.asyncio
async def test_upsert_campaign_post_rolls_back_on_error():
    """A DB error rolls back and re-raises (caller's fault isolation handles it)."""
    from app.db.repositories.campaign_posts import upsert_campaign_post

    session = AsyncMock()
    session.execute = AsyncMock(side_effect=RuntimeError("db down"))
    session.rollback = AsyncMock()

    with pytest.raises(RuntimeError):
        await upsert_campaign_post(
            session,
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform="x",
            post_format="feed",
            content={"text": "hi"},
            status="published",
        )
    session.rollback.assert_awaited_once()


# ---------------------------------------------------------------------------
# Repository: set_publish_progress — atomic jsonb_set on meta.publish_progress
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_set_publish_progress_uses_jsonb_set_without_meta_clobber():
    """set_publish_progress writes only meta.publish_progress via jsonb_set over
    coalesce(meta, '{}') so other meta keys survive; it never re-assigns meta to a
    whole new value."""
    from app.db.repositories.campaign_posts import set_publish_progress
    from sqlalchemy.dialects import postgresql

    execute_calls = []
    committed = []
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=lambda stmt: execute_calls.append(stmt) or MagicMock())
    session.commit = AsyncMock(side_effect=lambda: committed.append(True))

    await set_publish_progress(
        session,
        campaign_id=uuid.uuid4(),
        platform="x",
        post_format="thread",
        progress=[{"step": "s1", "ref": "111", "done_at": "2026-09-30T00:00:00"}],
    )

    assert len(execute_calls) == 1
    assert len(committed) == 1
    compiled = str(execute_calls[0].compile(dialect=postgresql.dialect()))
    # It is an UPDATE on campaign_posts that sets meta via jsonb_set over coalesce.
    assert "UPDATE campaign_posts" in compiled
    assert "jsonb_set" in compiled
    assert "coalesce" in compiled.lower()
    assert "publish_progress" in compiled
    # updated_at is bumped in the same statement.
    assert "updated_at" in compiled


@pytest.mark.asyncio
async def test_set_publish_failure_uses_jsonb_set_and_sets_failed(monkeypatch):
    """set_publish_failure sets status='failed' and writes only meta.publish_failure
    via jsonb_set over coalesce(meta, '{}') so other meta keys (publish_progress)
    survive; it never re-assigns the whole meta column."""
    from app.db.repositories import campaign_posts as cp_repo
    from app.db.repositories.campaign_posts import set_publish_failure
    from sqlalchemy.dialects import postgresql

    # Freeze failed_at so the compiled literal is deterministic.
    import datetime as _dt
    monkeypatch.setattr(
        cp_repo, "utcnow", lambda: _dt.datetime(2026, 10, 1, 0, 0, 0)
    )

    execute_calls = []
    committed = []
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=lambda stmt: execute_calls.append(stmt) or MagicMock())
    session.commit = AsyncMock(side_effect=lambda: committed.append(True))

    await set_publish_failure(
        session,
        campaign_id=uuid.uuid4(),
        platform="x",
        post_format="poll",
        reason="X returned 400: invalid poll options",
    )

    assert len(execute_calls) == 1
    assert len(committed) == 1
    compiled = str(execute_calls[0].compile(dialect=postgresql.dialect()))
    assert "UPDATE campaign_posts" in compiled
    assert "jsonb_set" in compiled
    assert "coalesce" in compiled.lower()
    assert "publish_failure" in compiled
    assert "status" in compiled
    assert "updated_at" in compiled


@pytest.mark.asyncio
async def test_set_publish_failure_rolls_back_on_error():
    """A DB error rolls back and re-raises."""
    from app.db.repositories.campaign_posts import set_publish_failure

    session = AsyncMock()
    session.execute = AsyncMock(side_effect=RuntimeError("db down"))
    session.rollback = AsyncMock()

    with pytest.raises(RuntimeError):
        await set_publish_failure(
            session,
            campaign_id=uuid.uuid4(),
            platform="x",
            post_format="poll",
            reason="boom",
        )
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_set_publish_progress_commit_false_does_not_commit():
    """With commit=False the statement executes but the caller owns the txn boundary."""
    from app.db.repositories.campaign_posts import set_publish_progress

    committed = []
    session = AsyncMock()
    session.execute = AsyncMock()
    session.commit = AsyncMock(side_effect=lambda: committed.append(True))

    await set_publish_progress(
        session,
        campaign_id=uuid.uuid4(),
        platform="x",
        post_format="thread",
        progress=[],
        commit=False,
    )

    session.execute.assert_awaited_once()
    assert committed == []


# ---------------------------------------------------------------------------
# Dual-write: LinkedIn capture writes both PublishedPost and campaign_posts
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_capture_linkedin_dual_writes_campaign_post():
    """_capture_linkedin_post writes both upsert_published_post and upsert_campaign_post."""
    from app.services.publishing import _capture_linkedin_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_linkedin_post(db, campaign, "urn:li:share:123")

    up_pp.assert_awaited_once()
    up_cp.assert_awaited_once()
    kwargs = up_cp.await_args.kwargs
    assert kwargs["platform"] == "linkedin"
    assert kwargs["post_format"] == "feed"
    assert kwargs["status"] == "published"
    assert kwargs["platform_post_id"] == "urn:li:share:123"
    assert kwargs["content"] == {"text": "LinkedIn post text"}


# ---------------------------------------------------------------------------
# Dual-write: Meta captures write both, with fallback content resolution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_capture_meta_instagram_dual_writes_with_fallback_content():
    """Instagram dual-write uses instagram_caption or linkedin_post fallback."""
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()  # instagram_caption None -> falls back to linkedin_post
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_instagram_permalink", AsyncMock(return_value="https://ig/p/1")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_meta_post(db, campaign, "instagram", "media_1", "tok")

    up_pp.assert_awaited_once()
    up_cp.assert_awaited_once()
    kwargs = up_cp.await_args.kwargs
    assert kwargs["platform"] == "instagram"
    assert kwargs["post_format"] == "feed"
    assert kwargs["status"] == "published"
    assert kwargs["platform_post_id"] == "media_1"
    assert kwargs["permalink"] == "https://ig/p/1"
    # instagram_caption is None -> resolved to linkedin_post
    assert kwargs["content"] == {"text": "LinkedIn post text"}


@pytest.mark.asyncio
async def test_capture_meta_facebook_dual_writes_with_fallback_content():
    """Facebook dual-write uses facebook_post or linkedin_post fallback."""
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()  # facebook_post None -> falls back to linkedin_post
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_facebook_permalink", AsyncMock(return_value="https://fb/p/1")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_meta_post(db, campaign, "facebook_page", "fb_1", "tok")

    up_pp.assert_awaited_once()
    up_cp.assert_awaited_once()
    kwargs = up_cp.await_args.kwargs
    assert kwargs["platform"] == "facebook_page"
    assert kwargs["post_format"] == "feed"
    assert kwargs["status"] == "published"
    assert kwargs["permalink"] == "https://fb/p/1"
    # facebook_post is None -> resolved to linkedin_post
    assert kwargs["content"] == {"text": "LinkedIn post text"}


@pytest.mark.asyncio
async def test_capture_meta_threads_dual_writes_with_x_fallback():
    """Threads dual-write uses threads_post or x_post fallback."""
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()  # threads_post None -> falls back to x_post
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_threads_permalink", AsyncMock(return_value=None)),
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        await _capture_meta_post(db, campaign, "threads", "th_1", "tok")

    kwargs = up_cp.await_args.kwargs
    assert kwargs["platform"] == "threads"
    assert kwargs["content"] == {"text": "X post text"}


# ---------------------------------------------------------------------------
# Fault isolation: a campaign_posts write failure must not raise (AC / Design Note)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_dual_write_failure_does_not_raise_from_capture():
    """If upsert_campaign_post raises, _capture_meta_post still swallows it (never raises)."""
    from app.services.publishing import _capture_meta_post

    campaign = _make_campaign()
    db = AsyncMock()

    with (
        patch("app.services.publishing.meta_integration.fetch_facebook_permalink", AsyncMock(return_value=None)),
        patch("app.services.publishing.upsert_published_post", AsyncMock()),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=RuntimeError("cp down"))),
    ):
        # Must not raise
        await _capture_meta_post(db, campaign, "facebook_page", "fb_1", "tok")


@pytest.mark.asyncio
async def test_dispatch_publish_linkedin_dual_writes_end_to_end():
    """Through dispatch_publish, a LinkedIn publish fires the campaign_posts dual-write."""
    from app.services.publishing import dispatch_publish

    campaign = _make_campaign()
    campaign.status = "approved"
    campaign.image_url = None  # text-only path
    li_creds = {"access_token": "tok", "target": "personal"}
    li_conn = _make_connection("linkedin", li_creds)
    db = AsyncMock()

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[li_conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock(return_value="urn:li:ugcPost:9")),
        patch("app.services.publishing.upsert_published_post", AsyncMock()) as up_pp,
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()) as up_cp,
    ):
        results = await dispatch_publish(db, campaign.id, uuid.uuid4())

    assert results.get("linkedin") == "success"
    up_pp.assert_awaited_once()
    up_cp.assert_awaited_once()
    assert up_cp.await_args.kwargs["platform"] == "linkedin"


# ---------------------------------------------------------------------------
# media_items repository
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_create_media_item_defaults():
    """create_media_item adds a MediaItem with image defaults and flushes."""
    from app.db.repositories.media_items import create_media_item

    added = {}
    session = AsyncMock()
    session.add = MagicMock(side_effect=lambda obj: added.setdefault("obj", obj))
    session.flush = AsyncMock()
    session.refresh = AsyncMock()

    campaign_id = uuid.uuid4()
    client_id = uuid.uuid4()
    item = await create_media_item(
        session,
        campaign_id=campaign_id,
        client_id=client_id,
        url="https://cdn/x.png",
        alt="alt text",
    )
    assert item.url == "https://cdn/x.png"
    assert item.alt == "alt text"
    assert item.media_type == "image"
    assert item.position == 0
    assert item.meta == {}
    session.flush.assert_awaited_once()
