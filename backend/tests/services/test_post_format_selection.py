"""Tests for Story 27.6: per-platform Post Format selection.

Covers the I/O & Edge-Case Matrix:
  - single-row switch (feed -> thread) with content reset and media_refs preserved
  - default-feed read when a platform has no row
  - invalid-format rejection (poll for instagram -> 422)
  - locked-after-publish rejection (409) and no downgrade in the repository
  - unconnected platform rejection
  - feed -> thread -> feed with no duplicate rows (one-active-format)

Unit tests with mocks (no live DB), matching the project pattern in
tests/services/test_campaign_post_dual_write.py and test_resumable_publish.py.
"""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.repositories.models import CampaignPostStatus, PostFormat


# ---------------------------------------------------------------------------
# Service: VALID_FORMATS_BY_PLATFORM single source of truth
# ---------------------------------------------------------------------------

def test_available_formats_x_offers_feed_poll_thread_multi_image_video():
    from app.services.post_formats import available_formats

    vals = [f.value for f in available_formats("x")]
    assert vals == ["feed", "poll", "thread", "multi_image", "video"]


def test_available_formats_media_platforms():
    """Story 28.2: Instagram offers Carousel, LinkedIn offers Multi-image."""
    from app.services.post_formats import available_formats

    assert [f.value for f in available_formats("instagram")] == ["feed", "carousel", "story", "reel"]
    assert [f.value for f in available_formats("linkedin")] == ["feed", "multi_image", "poll", "document", "video"]


def test_available_formats_other_social_feed_only():
    from app.services.post_formats import available_formats

    # Story 29.10: Threads offers Carousel and Video too.
    assert [f.value for f in available_formats("threads")] == ["feed", "carousel", "video"]
    # Facebook Page gained the image Story (Story 28.7).
    assert [f.value for f in available_formats("facebook_page")] == ["feed", "story", "reel"]


def test_available_formats_non_social_empty():
    from app.services.post_formats import available_formats

    for platform in ("wordpress", "webflow", "github_pages"):
        assert available_formats(platform) == []


def test_is_format_valid():
    from app.services.post_formats import is_format_valid

    assert is_format_valid("x", "thread") is True
    assert is_format_valid("x", "poll") is True
    assert is_format_valid("instagram", "poll") is False
    assert is_format_valid("wordpress", "feed") is False


# ---------------------------------------------------------------------------
# Repository: set_post_format
# ---------------------------------------------------------------------------

def _row(post_format="feed", status=CampaignPostStatus.pending, media_refs=None, content=None):
    r = MagicMock()
    r.post_format = PostFormat(post_format) if isinstance(post_format, str) else post_format
    r.status = status
    r.content = content if content is not None else {"text": "old feed text"}
    r.media_refs = media_refs if media_refs is not None else ["m1", "m2"]
    r.platform = "x"
    return r


def _session_returning(rows):
    """AsyncSession mock whose execute(select) returns the given rows."""
    session = AsyncMock()
    scalars = MagicMock()
    scalars.all = MagicMock(return_value=rows)
    result = MagicMock()
    result.scalars = MagicMock(return_value=scalars)
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    session.delete = AsyncMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_set_post_format_switch_resets_content_preserves_media():
    """feed -> thread: single row updated, content reset to {}, media_refs kept."""
    from app.db.repositories.campaign_posts import set_post_format

    row = _row(post_format="feed")
    session = _session_returning([row])

    result = await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="thread",
    )

    assert result is row
    assert row.post_format == "thread"
    assert row.content == {}
    assert row.media_refs == ["m1", "m2"]
    session.delete.assert_not_awaited()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_set_post_format_same_format_keeps_content():
    """Selecting the already-active format does not reset content."""
    from app.db.repositories.campaign_posts import set_post_format

    row = _row(post_format="feed", content={"text": "keep me"})
    session = _session_returning([row])

    await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="feed",
    )

    assert row.content == {"text": "keep me"}


@pytest.mark.asyncio
async def test_set_post_format_no_row_inserts_single_pending_row():
    """No existing row -> one new row with content={}."""
    from app.db.repositories.campaign_posts import set_post_format

    session = _session_returning([])

    result = await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="thread",
    )

    session.add.assert_called_once()
    assert result.content == {}
    assert result.post_format == "thread"


@pytest.mark.asyncio
async def test_set_post_format_deletes_strays_keeps_one():
    """Several rows -> keep first, delete extras (collapse to one active format)."""
    from app.db.repositories.campaign_posts import set_post_format

    keep = _row(post_format="feed")
    stray1 = _row(post_format="poll")
    stray2 = _row(post_format="thread")
    session = _session_returning([keep, stray1, stray2])

    result = await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="thread",
    )

    assert result is keep
    assert session.delete.await_count == 2


@pytest.mark.asyncio
async def test_set_post_format_never_downgrades_published():
    """A published row is returned unchanged (format frozen after publishing)."""
    from app.db.repositories.campaign_posts import set_post_format

    row = _row(post_format="thread", status=CampaignPostStatus.published)
    session = _session_returning([row])

    result = await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="feed",
    )

    assert result is row
    assert row.post_format == "thread"  # unchanged


@pytest.mark.asyncio
async def test_set_post_format_preserves_published_stray_regardless_of_order():
    """A published row is kept and never deleted, even when it is not rows[0]."""
    from app.db.repositories.campaign_posts import set_post_format

    pending_first = _row(post_format="feed", status=CampaignPostStatus.pending)
    published_stray = _row(post_format="thread", status=CampaignPostStatus.published)
    session = _session_returning([pending_first, published_stray])

    result = await set_post_format(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format="feed",
    )

    # Survivor is the published row (frozen, unchanged); only the non-published
    # stray is deleted -- the published leg is never orphaned.
    assert result is published_stray
    assert published_stray.post_format == "thread"
    deleted = [c.args[0] for c in session.delete.await_args_list]
    assert pending_first in deleted
    assert published_stray not in deleted


@pytest.mark.asyncio
async def test_set_post_format_feed_thread_feed_no_duplicates():
    """Repeated selection mutates the same single row; cardinality stays one."""
    from app.db.repositories.campaign_posts import set_post_format

    row = _row(post_format="feed")
    cid = uuid.uuid4()
    client_id = uuid.uuid4()

    for fmt in ("thread", "feed"):
        session = _session_returning([row])
        await set_post_format(
            session, campaign_id=cid, client_id=client_id, platform="x", post_format=fmt,
        )
        session.delete.assert_not_awaited()
        session.add.assert_called_with(row)

    assert row.post_format == "feed"


# ---------------------------------------------------------------------------
# Router: GET /campaigns/{id}/post-formats
# ---------------------------------------------------------------------------

def _campaign(client_id=None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    return c


def _client(user_id):
    cl = MagicMock()
    cl.user_id = user_id
    return cl


def _conn(platform):
    c = MagicMock()
    c.platform = platform
    return c


@pytest.mark.asyncio
async def test_get_post_formats_defaults_feed_and_omits_non_social():
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[_conn("x"), _conn("instagram"), _conn("wordpress")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    by_platform = {p.platform: p for p in resp.posts}
    assert set(by_platform) == {"x", "instagram"}  # wordpress omitted (non-social)
    assert by_platform["x"].post_format == "feed"
    assert by_platform["x"].available_formats == ["feed", "poll", "thread", "multi_image", "video"]
    assert by_platform["x"].locked is False
    assert by_platform["instagram"].available_formats == ["feed", "carousel", "story", "reel"]


@pytest.mark.asyncio
async def test_get_post_formats_reflects_active_and_lock():
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    row = MagicMock()
    row.platform = "x"
    row.post_format = PostFormat.thread
    row.status = CampaignPostStatus.published
    row.content = {"posts": [{"text": "published thread"}]}

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].post_format == "thread"
    assert resp.posts[0].locked is True


@pytest.mark.asyncio
async def test_get_post_formats_surfaces_active_draft_job_for_empty_leg():
    """Reload-resume contract (Story 27.7): an empty thread/poll leg with an
    in-flight draft job surfaces that job_id, status, and content on GET."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    row = MagicMock()
    row.platform = "x"
    row.post_format = PostFormat.thread
    row.status = CampaignPostStatus.pending
    row.content = {}  # reset by set_post_format; drafting pending

    job = MagicMock()
    job.id = uuid.uuid4()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=job)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].post_format == "thread"
    assert resp.posts[0].job_id == job.id
    assert resp.posts[0].status == "pending"


@pytest.mark.asyncio
async def test_get_post_formats_omits_job_id_once_leg_is_drafted():
    """Once a leg has drafted content, no job_id is attached even if a job row
    lingers -- the composer must stop polling and show the draft."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    row = MagicMock()
    row.platform = "x"
    row.post_format = PostFormat.thread
    row.status = CampaignPostStatus.pending
    row.content = {"posts": [{"text": "drafted"}]}

    job = MagicMock()
    job.id = uuid.uuid4()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=job)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].job_id is None
    assert resp.posts[0].content == {"posts": [{"text": "drafted"}]}


@pytest.mark.asyncio
async def test_get_post_formats_includes_validation_valid_leg():
    """Story 27.8 review surface: a valid thread leg carries validation.valid=true."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    row = MagicMock()
    row.platform = "x"
    row.post_format = PostFormat.thread
    row.status = CampaignPostStatus.pending
    row.content = {"posts": [{"text": "within the limit"}]}

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].validation is not None
    assert resp.posts[0].validation.valid is True
    assert resp.posts[0].validation.messages == []


@pytest.mark.asyncio
async def test_get_post_formats_includes_validation_invalid_leg():
    """An over-limit thread leg carries validation.valid=false with a message."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    row = MagicMock()
    row.platform = "x"
    row.post_format = PostFormat.thread
    row.status = CampaignPostStatus.pending
    row.content = {"posts": [{"text": "x" * 281}]}

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].validation.valid is False
    assert resp.posts[0].validation.messages == [
        "Thread post 1 is over the 280 character limit for X."
    ]


@pytest.mark.asyncio
async def test_get_post_formats_feed_leg_always_valid():
    """A feed leg (default, no row) reads valid with no messages."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db,
        )

    assert resp.posts[0].post_format == "feed"
    assert resp.posts[0].validation.valid is True


@pytest.mark.asyncio
async def test_get_post_formats_foreign_campaign_404():
    from app.routers.campaigns import get_campaign_post_formats

    campaign = _campaign()
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(uuid.uuid4()))),
    ):
        with pytest.raises(HTTPException) as exc:
            await get_campaign_post_formats(
                campaign_id=campaign.id, current_user={"user_id": str(uuid.uuid4())}, db=db,
            )
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Router: PATCH /campaigns/{id}/post-formats/{platform}
# ---------------------------------------------------------------------------

def _req(post_format):
    from app.schemas.campaign import SetPostFormatRequest

    return SetPostFormatRequest(post_format=post_format)


def _bg():
    bg = MagicMock()
    bg.add_task = MagicMock()
    return bg


@pytest.mark.asyncio
async def test_set_post_format_route_happy_path():
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    updated = MagicMock()
    updated.post_format = PostFormat.thread
    updated.status = CampaignPostStatus.pending
    updated.content = {}

    new_job = MagicMock()
    new_job.id = uuid.uuid4()
    bg = _bg()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=updated)) as sp,
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=_req("thread"),
            background_tasks=bg, current_user={"user_id": str(user_id)}, db=db,
        )

    sp.assert_awaited_once()
    assert resp.post_format == "thread"
    assert resp.locked is False
    assert resp.available_formats == ["feed", "poll", "thread", "multi_image", "video"]
    # Thread with empty content enqueues a format_generation draft job.
    cj.assert_awaited_once()
    assert cj.await_args.kwargs["job_type"] == "format_generation"
    assert resp.job_id == new_job.id
    bg.add_task.assert_called_once()


@pytest.mark.asyncio
async def test_set_post_format_route_reuses_active_draft_job():
    """A rapid re-toggle reuses an already in-flight draft job rather than
    stacking a second one; no new job is created and nothing new is scheduled."""
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    updated = MagicMock()
    updated.post_format = PostFormat.poll
    updated.status = CampaignPostStatus.pending
    updated.content = {}

    active_job = MagicMock()
    active_job.id = uuid.uuid4()
    bg = _bg()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=updated)),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=active_job)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=_req("poll"),
            background_tasks=bg, current_user={"user_id": str(user_id)}, db=db,
        )

    cj.assert_not_awaited()
    bg.add_task.assert_not_called()
    assert resp.job_id == active_job.id


@pytest.mark.asyncio
async def test_set_post_format_route_feed_enqueues_no_job():
    """Selecting feed never drafts; no job_id is returned."""
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    updated = MagicMock()
    updated.post_format = PostFormat.feed
    updated.status = CampaignPostStatus.pending
    updated.content = {}
    bg = _bg()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=updated)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=_req("feed"),
            background_tasks=bg, current_user={"user_id": str(user_id)}, db=db,
        )

    cj.assert_not_awaited()
    assert resp.job_id is None
    bg.add_task.assert_not_called()


@pytest.mark.asyncio
async def test_set_post_format_route_reselect_drafted_thread_no_job():
    """Re-selecting a thread whose content is already drafted is a no-op (no re-draft)."""
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    updated = MagicMock()
    updated.post_format = PostFormat.thread
    updated.status = CampaignPostStatus.pending
    updated.content = {"posts": [{"text": "already drafted"}]}
    bg = _bg()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=updated)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=_req("thread"),
            background_tasks=bg, current_user={"user_id": str(user_id)}, db=db,
        )

    cj.assert_not_awaited()
    assert resp.job_id is None


@pytest.mark.asyncio
async def test_set_post_format_route_invalid_format_422():
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("instagram")])),
        patch("app.routers.campaigns.set_post_format", AsyncMock()) as sp,
    ):
        with pytest.raises(HTTPException) as exc:
            await set_campaign_post_format(
                campaign_id=campaign.id, platform="instagram", body=_req("poll"),
                background_tasks=_bg(), current_user={"user_id": str(user_id)}, db=db,
            )

    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == "Poll is not available for Instagram."
    sp.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_post_format_route_locked_409():
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    published = MagicMock()
    published.platform = "x"
    published.status = CampaignPostStatus.published

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[published])),
        patch("app.routers.campaigns.set_post_format", AsyncMock()) as sp,
    ):
        with pytest.raises(HTTPException) as exc:
            await set_campaign_post_format(
                campaign_id=campaign.id, platform="x", body=_req("thread"),
                background_tasks=_bg(), current_user={"user_id": str(user_id)}, db=db,
            )

    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["message"] == "Format cannot change after publishing."
    sp.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_post_format_route_unconnected_platform_404():
    from app.routers.campaigns import set_campaign_post_format

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_client(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[_conn("linkedin")])),
        patch("app.routers.campaigns.set_post_format", AsyncMock()) as sp,
    ):
        with pytest.raises(HTTPException) as exc:
            await set_campaign_post_format(
                campaign_id=campaign.id, platform="x", body=_req("thread"),
                background_tasks=_bg(), current_user={"user_id": str(user_id)}, db=db,
            )

    assert exc.value.status_code == 404
    sp.assert_not_awaited()


# ---------------------------------------------------------------------------
# Glossary (Epic 34 s14): the feed format is named "Post" and sentences built
# from the display name read naturally ("An X post", never "X Post post").
# ---------------------------------------------------------------------------

def test_feed_format_display_name_is_post():
    from app.services.post_formats import FORMAT_DISPLAY_NAMES, format_display_name

    assert FORMAT_DISPLAY_NAMES[PostFormat.feed.value] == "Post"
    assert format_display_name("feed") == "Post"
    assert "Feed" not in FORMAT_DISPLAY_NAMES.values()


def test_feed_sentences_read_naturally():
    from app.services.post_formats import (
        format_not_publishable_message,
        format_phrase,
        media_post_subject,
    )
    from app.services.pre_publish_validation import not_drafted_message

    assert format_phrase("x", "feed") == "X post"
    assert format_phrase("instagram", PostFormat.carousel) == "Instagram Carousel"
    assert media_post_subject("x", "feed") == "An X post"
    assert media_post_subject("linkedin", "feed") == "A LinkedIn post"
    assert media_post_subject("linkedin", "video") == "A LinkedIn Video post"
    assert format_not_publishable_message("threads", "feed") == "Threads post publishing is not available yet."
    assert not_drafted_message("x", "feed") == "The X post is not drafted yet. Draft it, then publish."
    for message in (media_post_subject("x", "feed"), not_drafted_message("facebook_page", "feed")):
        assert "Post post" not in message
        assert "Feed" not in message


def test_instagram_subjects_and_video_subject_read_naturally():
    from app.services.post_formats import _indefinite_article, format_phrase, media_post_subject
    from app.services.pre_publish_validation import _video_subject

    assert media_post_subject("instagram", "feed") == "An Instagram post"
    assert media_post_subject("instagram", PostFormat.feed) == "An Instagram post"
    assert format_phrase("instagram", "reel") == "Instagram Reel"
    assert format_phrase("instagram", PostFormat.feed) == "Instagram post"
    assert _video_subject("instagram", "reel") == "this Instagram Reel"
    assert _video_subject("x", "video") == "this X Video"
    assert _video_subject("x", "feed") == "this X post"
    assert _indefinite_article("") == "A"
    assert _indefinite_article("Threads post") == "A"
    assert _indefinite_article("X post") == "An"
