"""Tests for Story 28.2: Media Items manager for ordered multi-image posts.

Covers the I/O & Edge-Case Matrix:
  - upload to pool (201 appended; bad type 400 with the existing message)
  - select and order (media_refs and aligned content.slides; caption kept)
  - id not in pool / duplicate id (422)
  - over max (422 "An Instagram Carousel can have at most 10 images.")
  - wrong format (feed or poll leg, 422)
  - published leg (409 "Images cannot change after publishing.")
  - under min (review validation names the 2 to 20 range; publish gate 422)
  - pool delete (ids and slides stripped from unpublished legs, order kept;
    published leg 409)
  - legacy image sync (idempotent pool append)
  - not publishable yet (publish gate message; dispatcher marks leg failed and
    posts nothing)
  - format switch (feed to carousel seeds caption, media_refs preserved)
plus the registry, limits, and order preservation through approve and
publish capture.

Unit tests with mocks (no live DB), matching tests/services/test_post_format_selection.py.
"""
import io
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy.dialects import postgresql

from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat


@pytest.fixture(autouse=True)
def _no_leg_in_flight():
    """Epic 29 retro FN-3: routes now read the legs for a publish in flight; none here by default."""
    from unittest.mock import AsyncMock as _AsyncMock, patch as _patch

    with _patch("app.routers.campaign_media.list_campaign_posts_for_campaign", _AsyncMock(return_value=[])):
        yield



def _gate_linkedin_multi_image():
    """Synthetic not-yet-publishable pair (Story 28.5 made every real one publishable).

    Removes LinkedIn multi_image from ``PUBLISHABLE_FORMATS_BY_PLATFORM`` for the
    duration of a test so the 28.2 gate mechanism stays covered.
    """
    return patch.dict(
        "app.services.post_formats.PUBLISHABLE_FORMATS_BY_PLATFORM",
        # Poll stays publishable (Story 28.8) so only multi_image is gated.
        {"linkedin": frozenset({PostFormat.feed, PostFormat.poll})},
    )


# ---------------------------------------------------------------------------
# Limits and format registry
# ---------------------------------------------------------------------------

def test_media_count_ranges():
    from app.services.platform_limits import (
        INSTAGRAM_CAROUSEL_RANGE,
        LINKEDIN_MULTI_IMAGE_RANGE,
        X_MULTI_IMAGE_RANGE,
        media_count_range,
    )

    assert (INSTAGRAM_CAROUSEL_RANGE.min_items, INSTAGRAM_CAROUSEL_RANGE.max_items) == (2, 10)
    assert (X_MULTI_IMAGE_RANGE.min_items, X_MULTI_IMAGE_RANGE.max_items) == (1, 4)
    assert media_count_range("instagram", "carousel") is INSTAGRAM_CAROUSEL_RANGE
    assert media_count_range("x", PostFormat.multi_image) is X_MULTI_IMAGE_RANGE
    assert media_count_range("linkedin", "multi_image") is LINKEDIN_MULTI_IMAGE_RANGE
    assert media_count_range("instagram", "feed") is None
    assert media_count_range("linkedin", "carousel") is None


def test_publish_readiness_and_messages():
    from app.services.post_formats import (
        MEDIA_SELECTION_FORMATS,
        format_not_publishable_message,
        is_format_publishable,
        unpublishable_formats,
    )

    assert MEDIA_SELECTION_FORMATS == frozenset(
        {
            PostFormat.carousel, PostFormat.multi_image, PostFormat.story, PostFormat.reel, PostFormat.video,
            PostFormat.short,
        }
    )
    assert is_format_publishable("x", "poll") is True
    assert is_format_publishable("x", "thread") is True
    assert is_format_publishable("instagram", "feed") is True
    # Stories 28.3, 28.4, 28.5: Instagram Carousel, X Multi-image, and
    # LinkedIn Multi-image are publishable, so no selectable format is gated.
    assert is_format_publishable("instagram", "carousel") is True
    assert is_format_publishable("instagram", "story") is True  # Story 28.6
    assert is_format_publishable("linkedin", "multi_image") is True
    assert is_format_publishable("x", "multi_image") is True
    assert unpublishable_formats("x") == []
    assert is_format_publishable("wordpress", "feed") is True
    assert unpublishable_formats("instagram") == []
    assert unpublishable_formats("linkedin") == []  # Story 28.10 made LinkedIn Document publishable
    with _gate_linkedin_multi_image():
        assert is_format_publishable("linkedin", "multi_image") is False
        assert unpublishable_formats("linkedin") == [PostFormat.multi_image, PostFormat.document, PostFormat.video]
    assert unpublishable_formats("facebook_page") == []
    assert (
        format_not_publishable_message("instagram", "carousel")
        == "Instagram Carousel publishing is not available yet."
    )
    assert (
        format_not_publishable_message("linkedin", PostFormat.multi_image)
        == "LinkedIn Multi-image publishing is not available yet."
    )


# ---------------------------------------------------------------------------
# Pre-publish validation for media formats
# ---------------------------------------------------------------------------

def test_validate_under_min_names_range():
    from app.services.pre_publish_validation import validate_post

    messages = validate_post("instagram", PostFormat.carousel, {"caption": "hi"}, ["a"])
    assert messages == ["An Instagram Carousel needs between 2 and 10 images."]


def test_validate_counts_even_with_empty_content():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("x", "multi_image", {}, []) == [
        "An X Multi-image post needs between 1 and 4 images."
    ]
    assert validate_post("x", "multi_image", None, ["a", "b"]) == []


def test_validate_over_max():
    from app.services.pre_publish_validation import validate_post

    refs = [str(i) for i in range(21)]
    assert validate_post("instagram", "carousel", {"caption": ""}, refs) == [
        "An Instagram Carousel can have at most 10 images."
    ]


def test_validate_caption_and_slide_caption_limits():
    from app.services.pre_publish_validation import validate_post

    content = {"caption": "x" * 281, "slides": [{"caption": "ok"}, {"caption": "y" * 281}]}
    messages = validate_post("x", "multi_image", content, ["a", "b"])
    # FN-13: the X per-image note is never published, so it never blocks.
    assert messages == ["The caption is over the 280 character limit."]

    content = {"caption": "Post", "slides": [{"caption": "ok"}, {"caption": "y" * 1001}]}
    assert validate_post("instagram", "carousel", content, ["a", "b"]) == [
        "The caption for image 2 is over the 1000 character limit."
    ]


@pytest.mark.parametrize(
    "platform,fmt,expected",
    [
        ("linkedin", "poll", "The LinkedIn Poll is not drafted yet. Draft it, then publish."),
        ("x", "thread", "The X Thread is not drafted yet. Draft it, then publish."),
        ("linkedin", "document", "The LinkedIn Document is not drafted yet. Draft it, then publish."),
    ],
)
def test_validate_undrafted_poll_thread_document(platform, fmt, expected):
    """FN-9: an empty Poll, Thread or Document blocks with a plain message."""
    from app.services.pre_publish_validation import validate_post

    assert validate_post(platform, fmt, {}) == [expected]
    assert validate_post(platform, "feed", {}) == []


def test_validate_valid_linkedin_multi_image():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("linkedin", "multi_image", {"caption": "Post"}, ["a", "b"]) == []


def _leg(platform, post_format, content=None, media_refs=None, status=CampaignPostStatus.pending):
    p = MagicMock()
    p.platform = platform
    p.post_format = PostFormat(post_format)
    p.content = content if content is not None else {}
    p.media_refs = media_refs if media_refs is not None else []
    p.status = status
    return p


@pytest.mark.asyncio
async def test_publish_gate_reports_not_publishable_and_range():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    posts = [
        _leg("instagram", "carousel", {"caption": "c"}, ["a"]),
        _leg("linkedin", "multi_image", {"caption": "c"}, ["a"]),
        _leg("x", "feed", {"text": "fine"}),
    ]
    with _gate_linkedin_multi_image(), patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())

    # Story 28.3: Instagram Carousel is publishable, so only its range applies;
    # LinkedIn Multi-image is gated here only by the synthetic gate.
    assert violations == [
        {
            "platform": "instagram",
            "post_format": "carousel",
            "messages": ["An Instagram Carousel needs between 2 and 10 images."],
        },
        {
            "platform": "linkedin",
            "post_format": "multi_image",
            "messages": [
                "LinkedIn Multi-image publishing is not available yet.",
                "A LinkedIn Multi-image post needs between 2 and 20 images.",
            ],
        },
    ]


@pytest.mark.asyncio
async def test_publish_gate_scoped_out_platform_not_blocked():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    posts = [_leg("instagram", "carousel", {"caption": "c"}, ["a", "b"])]
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=posts),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4(), platforms=["x"]) == []


# ---------------------------------------------------------------------------
# Repository helpers
# ---------------------------------------------------------------------------

def test_strip_media_ref_keeps_order_and_aligns_slides():
    from app.db.repositories.campaign_posts import strip_media_ref

    out = strip_media_ref(
        ["a", "b", "c"],
        {"caption": "x", "slides": [{"caption": "A"}, {"caption": "B"}, {"caption": "C"}]},
        "b",
    )
    assert out == (["a", "c"], {"caption": "x", "slides": [{"caption": "A"}, {"caption": "C"}]})
    assert strip_media_ref(["a"], {}, "zzz") is None


def _cp(platform, post_format, refs, content, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform=platform,
        post_format=PostFormat(post_format),
        media_refs=list(refs),
        content=dict(content),
        status=status,
    )


@pytest.mark.asyncio
async def test_strip_media_ref_from_posts_updates_unpublished_legs():
    from app.db.repositories.campaign_posts import strip_media_ref_from_posts

    item_id = uuid.uuid4()
    other = str(uuid.uuid4())
    ig = _cp(
        "instagram", "carousel", [other, str(item_id)],
        {"caption": "c", "slides": [{"caption": "keep"}, {"caption": "drop"}]},
    )
    li = _cp("linkedin", "multi_image", [other], {"caption": "", "slides": [{"caption": None}]})
    session = MagicMock()
    with patch(
        "app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[ig, li]),
    ):
        changed = await strip_media_ref_from_posts(session, uuid.uuid4(), item_id)

    assert changed == [ig]
    assert ig.media_refs == [other]
    assert ig.content == {"caption": "c", "slides": [{"caption": "keep"}]}
    assert li.media_refs == [other]


@pytest.mark.asyncio
async def test_strip_media_ref_from_posts_published_conflict_changes_nothing():
    from app.db.repositories.campaign_posts import (
        MediaInPublishedPostError,
        strip_media_ref_from_posts,
    )

    item_id = uuid.uuid4()
    pending = _cp("linkedin", "multi_image", [str(item_id)], {"caption": ""})
    published = _cp(
        "instagram", "carousel", [str(item_id)], {"caption": ""},
        status=CampaignPostStatus.published,
    )
    with patch(
        "app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[pending, published]),
    ):
        with pytest.raises(MediaInPublishedPostError):
            await strip_media_ref_from_posts(MagicMock(), uuid.uuid4(), item_id)
    assert pending.media_refs == [str(item_id)]


@pytest.mark.asyncio
async def test_strip_media_ref_ignores_stale_refs_on_a_published_non_media_leg():
    """FN-11: a published Poll that kept refs from an earlier format never blocks a delete."""
    from app.db.repositories.campaign_posts import strip_media_ref_from_posts

    item_id = uuid.uuid4()
    pending = _cp("instagram", "carousel", [str(item_id)], {"caption": ""})
    poll = _cp(
        "linkedin", "poll", [str(item_id)], {"question": "Q", "options": ["a", "b"], "duration_minutes": 1440},
        status=CampaignPostStatus.published,
    )
    with patch(
        "app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[pending, poll]),
    ):
        changed = await strip_media_ref_from_posts(MagicMock(), uuid.uuid4(), item_id)
    assert changed == [pending]
    assert pending.media_refs == []
    # The published leg itself is never rewritten.
    assert poll.media_refs == [str(item_id)]


def _session_scalar(first=None, scalar=None):
    """Session whose execute() answers both scalars().first() and scalar_one_or_none()."""
    result = MagicMock()
    scalars = MagicMock()
    scalars.first = MagicMock(return_value=first)
    result.scalars = MagicMock(return_value=scalars)
    result.scalar_one_or_none = MagicMock(return_value=scalar)
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_ensure_media_item_for_url_is_idempotent():
    from app.db.repositories.media_items import ensure_media_item_for_url

    existing = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="https://a/x.png")
    session = _session_scalar(first=existing)
    out = await ensure_media_item_for_url(
        session, campaign_id=existing.campaign_id, client_id=existing.client_id, url=existing.url
    )
    assert out is existing
    session.add.assert_not_called()
    # The advisory lock is taken before the lookup (race safety).
    first_sql = str(session.execute.await_args_list[0].args[0])
    assert "pg_advisory_xact_lock" in first_sql


@pytest.mark.asyncio
async def test_ensure_media_item_for_url_appends_at_next_position():
    from app.db.repositories.media_items import ensure_media_item_for_url

    session = _session_scalar(first=None, scalar=3)
    out = await ensure_media_item_for_url(
        session, campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="https://a/new.png", alt="alt"
    )
    session.add.assert_called_once()
    assert out.url == "https://a/new.png"
    assert out.position == 3
    assert out.alt == "alt"


@pytest.mark.asyncio
async def test_ensure_media_item_for_url_blank_is_noop():
    from app.db.repositories.media_items import ensure_media_item_for_url

    session = _session_scalar()
    assert await ensure_media_item_for_url(
        session, campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="  "
    ) is None
    session.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# Order preservation: approve, schedule, and publish capture never write media_refs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upsert_campaign_post_never_overwrites_media_refs():
    from app.db.repositories.campaign_posts import upsert_campaign_post

    session = AsyncMock()
    await upsert_campaign_post(
        session,
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="instagram",
        post_format="carousel",
        content={"caption": "c"},
        status="published",
        platform_post_id="123",
    )
    stmt = session.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    on_conflict = sql.split("ON CONFLICT", 1)[1]
    assert "media_refs" not in on_conflict


@pytest.mark.asyncio
async def test_set_post_format_switch_keeps_media_refs_order():
    from app.db.repositories.campaign_posts import set_post_format

    row = _cp("instagram", "carousel", ["b", "a"], {"caption": "c"})
    scalars = MagicMock()
    scalars.all = MagicMock(return_value=[row])
    result = MagicMock()
    result.scalars = MagicMock(return_value=scalars)
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()

    await set_post_format(
        session, campaign_id=row.campaign_id, client_id=row.client_id,
        platform="instagram", post_format="feed",
    )
    assert row.media_refs == ["b", "a"]


# ---------------------------------------------------------------------------
# Router: PUT /campaigns/{id}/post-formats/{platform}/media
# ---------------------------------------------------------------------------

def _campaign(status="pending_approval"):
    return SimpleNamespace(
        id=uuid.uuid4(), client_id=uuid.uuid4(), status=status,
        instagram_caption="IG text", linkedin_post="LI text", x_post="X text",
        facebook_post=None, threads_post=None, image_url=None,
    )


def _owner(user_id):
    return SimpleNamespace(user_id=user_id)


def _pool(*ids, media_type="image"):
    return [SimpleNamespace(id=i, media_type=media_type) for i in ids]


def _body(ids, caption=None, captions=None):
    from app.schemas.campaign import SetMediaSelectionRequest

    items = []
    for index, media_id in enumerate(ids):
        item = {"media_item_id": str(media_id)}
        if captions and captions[index]:
            item["caption"] = captions[index]
        items.append(item)
    payload = {"items": items}
    if caption is not None:
        payload["caption"] = caption
    return SetMediaSelectionRequest(**payload)


async def _put(campaign, user_id, leg_rows, pool, body, platform="instagram"):
    from app.routers.campaign_media import set_post_media_selection

    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaign_media.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform=platform)]),
        ),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch(
            "app.routers.campaign_media.list_campaign_posts_for_campaign",
            AsyncMock(return_value=leg_rows),
        ),
        patch(
            "app.routers.campaign_media.get_media_items_by_ids",
            AsyncMock(side_effect=lambda db, cid, ids: [p for p in pool if p.id in set(ids)]),
        ),
    ):
        resp = await set_post_media_selection(
            campaign_id=campaign.id,
            platform=platform,
            body=body,
            current_user={"user_id": str(user_id)},
            db=db,
        )
    return resp, db


@pytest.mark.asyncio
async def test_put_selection_orders_refs_and_aligns_slides_keeping_caption():
    a, b = uuid.uuid4(), uuid.uuid4()
    user_id = uuid.uuid4()
    leg = _cp("instagram", "carousel", [], {"caption": "Keep me", "slides": []})
    resp, db = await _put(
        _campaign(), user_id, [leg], _pool(a, b), _body([b, a], captions=["Step two", None])
    )
    assert leg.media_refs == [str(b), str(a)]
    assert leg.content == {
        "caption": "Keep me",
        "slides": [{"caption": "Step two"}, {"caption": None}],
    }
    db.commit.assert_awaited_once()
    assert resp.media_refs == [str(b), str(a)]
    assert resp.media_limits.min_items == 2 and resp.media_limits.max_items == 10
    # Story 28.3: Instagram Carousel publishes.
    assert resp.publish_ready is True
    assert resp.validation.valid is True


@pytest.mark.asyncio
async def test_put_selection_replaces_caption_when_given():
    a = uuid.uuid4()
    leg = _cp("x", "multi_image", [], {"caption": "old"})
    await _put(_campaign(), uuid.uuid4(), [leg], _pool(a), _body([a], caption="new"), platform="x")
    assert leg.content["caption"] == "new"


@pytest.mark.asyncio
async def test_put_selection_rejects_id_not_in_pool():
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(uuid.uuid4()), _body([uuid.uuid4()]))
    assert exc.value.status_code == 422
    assert leg.media_refs == []


@pytest.mark.asyncio
async def test_put_selection_rejects_malformed_id():
    from app.schemas.campaign import SetMediaSelectionRequest

    leg = _cp("instagram", "carousel", [], {"caption": ""})
    body = SetMediaSelectionRequest(items=[{"media_item_id": "not-a-uuid"}])
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(), body)
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_put_selection_rejects_duplicate_id():
    a = uuid.uuid4()
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(a), _body([a, a]))
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_put_selection_over_max_message():
    ids = [uuid.uuid4() for _ in range(21)]
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(*ids), _body(ids))
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == "An Instagram Carousel can have at most 10 images."


@pytest.mark.asyncio
async def test_put_selection_story_second_image_message():
    """Story 28.6: a Story takes exactly one image."""
    ids = [uuid.uuid4() for _ in range(2)]
    leg = _cp("instagram", "story", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(*ids), _body(ids))
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == "An Instagram Story needs exactly one image or one video."


@pytest.mark.asyncio
async def test_put_selection_story_one_image_saves():
    ids = [uuid.uuid4()]
    leg = _cp("instagram", "story", [], {"caption": ""})
    state, _ = await _put(_campaign(), uuid.uuid4(), [leg], _pool(*ids), _body(ids))
    assert state.media_refs == [str(ids[0])]
    assert state.post_format == "story"
    assert state.validation.valid is True


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["feed", "poll"])
async def test_put_selection_wrong_format_422(fmt):
    platform = "x"
    content = {"text": "t"} if fmt == "feed" else {"question": "q", "options": ["a", "b"], "duration_minutes": 60}
    leg = _cp(platform, fmt, [], content)
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(), _body([]), platform=platform)
    assert exc.value.status_code == 422
    assert "Carousel, Multi-image, or Story" in exc.value.detail["error"]["message"]


@pytest.mark.asyncio
async def test_put_selection_no_leg_422():
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [], _pool(), _body([]))
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_put_selection_published_leg_409():
    a = uuid.uuid4()
    leg = _cp("instagram", "carousel", [str(a)], {"caption": ""}, status=CampaignPostStatus.published)
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(a), _body([a]))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["message"] == "Images cannot change after publishing."


@pytest.mark.asyncio
async def test_put_selection_campaign_not_editable_409():
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(status="published"), uuid.uuid4(), [leg], _pool(), _body([]))
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_put_selection_foreign_campaign_404():
    from app.routers.campaign_media import set_post_media_selection

    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(uuid.uuid4()))),
    ):
        with pytest.raises(HTTPException) as exc:
            await set_post_media_selection(
                campaign_id=campaign.id, platform="instagram", body=_body([]),
                current_user={"user_id": str(uuid.uuid4())}, db=AsyncMock(),
            )
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Router: pool GET / POST / DELETE
# ---------------------------------------------------------------------------

def _media_item(campaign_id, position=0):
    return MediaItem(
        id=uuid.uuid4(), campaign_id=campaign_id, client_id=uuid.uuid4(),
        url="https://cdn.example.com/a.png", alt=None, media_type="image", position=position,
    )


@pytest.mark.asyncio
async def test_list_media_items_foreign_campaign_404():
    from app.routers.campaign_media import list_campaign_media_items

    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(uuid.uuid4()))),
    ):
        with pytest.raises(HTTPException) as exc:
            await list_campaign_media_items(
                campaign_id=campaign.id, current_user={"user_id": str(uuid.uuid4())}, db=AsyncMock(),
            )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_list_media_items_returns_pool():
    from app.routers.campaign_media import list_campaign_media_items

    user_id = uuid.uuid4()
    campaign = _campaign()
    items = [_media_item(campaign.id, 0), _media_item(campaign.id, 1)]
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.list_media_items_for_campaign", AsyncMock(return_value=items)),
        patch("app.routers.campaign_media.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
    ):
        resp = await list_campaign_media_items(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    assert [i.id for i in resp.items] == [items[0].id, items[1].id]
    assert [i.cover_only for i in resp.items] == [False, False]


def _upload(name, data):
    return UploadFile(filename=name, file=io.BytesIO(data))


@pytest.mark.asyncio
async def test_upload_media_item_appends_201():
    from app.routers.campaign_media import upload_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _media_item(campaign.id, 4)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    db = AsyncMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=0)),
        patch(
            "app.routers.campaign_media.store_validated_image",
            AsyncMock(return_value=("https://cdn.example.com/a.png", "p")),
        ) as store,
        patch("app.routers.campaign_media.append_media_item", AsyncMock(return_value=item)) as append,
    ):
        resp = await upload_campaign_media_item(
            campaign_id=campaign.id, file=_upload("photo.png", png), alt=" ",
            current_user={"user_id": str(user_id)}, db=db,
        )
    store.assert_awaited_once()
    assert append.await_args.kwargs["url"] == "https://cdn.example.com/a.png"
    assert append.await_args.kwargs["alt"] is None
    db.commit.assert_awaited_once()
    assert resp.position == 4


@pytest.mark.asyncio
async def test_upload_media_item_bad_type_400_existing_message():
    from app.routers.campaign_media import upload_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=0)),
        patch("app.routers.campaign_media.append_media_item", AsyncMock()) as append,
    ):
        with pytest.raises(HTTPException) as exc:
            await upload_campaign_media_item(
                campaign_id=campaign.id, file=_upload("doc.gif", b"GIF89a"), alt=None,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 400
    assert exc.value.detail["error"]["message"] == "Only .png, .jpg, .jpeg, and .webp files are supported."
    append.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_media_item_bad_magic_400():
    from app.routers.campaign_media import upload_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=0)),
    ):
        with pytest.raises(HTTPException) as exc:
            await upload_campaign_media_item(
                campaign_id=campaign.id, file=_upload("fake.png", b"not a png"), alt=None,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 400
    assert exc.value.detail["error"]["code"] == "INVALID_IMAGE"


@pytest.mark.asyncio
async def test_delete_media_item_strips_and_returns_204():
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _media_item(campaign.id)
    db = AsyncMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)),
        patch("app.routers.campaign_media.strip_media_ref_from_posts", AsyncMock(return_value=[])) as strip,
        patch("app.routers.campaign_media.delete_media_item", AsyncMock()) as delete,
    ):
        resp = await delete_campaign_media_item(
            campaign_id=campaign.id, media_item_id=item.id,
            current_user={"user_id": str(user_id)}, db=db,
        )
    assert resp.status_code == 204
    strip.assert_awaited_once()
    delete.assert_awaited_once_with(db, item)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_media_item_in_published_post_409():
    from app.db.repositories.campaign_posts import MediaInPublishedPostError
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _media_item(campaign.id)
    db = AsyncMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)),
        patch(
            "app.routers.campaign_media.strip_media_ref_from_posts",
            AsyncMock(side_effect=MediaInPublishedPostError("x")),
        ),
        patch("app.routers.campaign_media.delete_media_item", AsyncMock()) as delete,
    ):
        with pytest.raises(HTTPException) as exc:
            await delete_campaign_media_item(
                campaign_id=campaign.id, media_item_id=item.id,
                current_user={"user_id": str(user_id)}, db=db,
            )
    assert exc.value.status_code == 409
    delete.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_media_item_unknown_404():
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc:
            await delete_campaign_media_item(
                campaign_id=campaign.id, media_item_id=uuid.uuid4(),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Format switch seeds the caption and keeps media_refs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_switch_feed_to_carousel_seeds_caption_and_keeps_refs():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    campaign = _campaign()
    row = _cp("instagram", "carousel", ["m2", "m1"], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="instagram")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="instagram",
            body=SetPostFormatRequest(post_format="carousel"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.content == {"caption": "IG text", "slides": [{"caption": None}, {"caption": None}]}
    assert row.media_refs == ["m2", "m1"]
    assert resp.media_refs == ["m2", "m1"]
    assert resp.media_limits.max_items == 10
    cj.assert_not_awaited()  # no LLM drafting for media formats


@pytest.mark.asyncio
async def test_switch_feed_to_story_seeds_no_caption_and_keeps_refs():
    """Story 28.6: an image-only Story is seeded without the platform text."""
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    campaign = _campaign()
    row = _cp("instagram", "story", ["m1"], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="instagram")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="instagram",
            body=SetPostFormatRequest(post_format="story"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.content == {"caption": "", "slides": [{"caption": None}]}
    assert resp.media_limits.max_items == 1
    assert resp.media_limits.text_supported is False
    assert resp.validation.valid is True
    cj.assert_not_awaited()


# ---------------------------------------------------------------------------
# Dispatcher guard: a carousel leg is failed, never posted as feed
# ---------------------------------------------------------------------------

def _dispatch_campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.image_url = "https://cdn.example.com/a.png"
    c.instagram_caption = "IG text"
    c.linkedin_post = "LI text"
    return c


def _conn(platform, creds):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = platform
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds))
    return conn


@pytest.mark.asyncio
async def test_dispatch_publish_fails_multi_image_leg_and_posts_nothing():
    # Every real media format is publishable after Story 28.5, so a synthetic
    # gate on LinkedIn Multi-image proves the dispatcher guard.
    from app.services.publishing import dispatch_publish

    campaign = _dispatch_campaign()
    campaign.linkedin_post = "LI text"
    leg = _cp("linkedin", "multi_image", ["a", "b"], {"caption": "c"})

    async def _get_leg(db, campaign_id, platform, post_format, for_update=False):
        return leg if (platform, post_format) == ("linkedin", "multi_image") else None

    with (
        _gate_linkedin_multi_image(),
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch(
            "app.services.publishing.get_connections_for_client",
            AsyncMock(return_value=[_conn("linkedin", {"access_token": "t"})]),
        ),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_get_leg)),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())

    assert results == {"linkedin": "LinkedIn Multi-image publishing is not available yet."}
    ugc.assert_not_awaited()
    fail.assert_awaited_once()
    assert fail.await_args.kwargs["post_format"] == "multi_image"
    assert fail.await_args.kwargs["reason"] == "LinkedIn Multi-image publishing is not available yet."


@pytest.mark.asyncio
async def test_retry_dispatch_fails_multi_image_leg():
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _dispatch_campaign()
    leg = _cp("linkedin", "multi_image", ["a", "b"], {"caption": "c"})

    async def _get_leg(db, campaign_id, platform, post_format, for_update=False):
        return leg if (platform, post_format) == ("linkedin", "multi_image") else None

    with (
        _gate_linkedin_multi_image(),
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch(
            "app.services.publishing.get_connection_for_platform",
            AsyncMock(return_value=_conn("linkedin", {"access_token": "t"})),
        ),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_get_leg)),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")

    assert results == {"linkedin": "LinkedIn Multi-image publishing is not available yet."}
    ugc.assert_not_awaited()
    fail.assert_awaited_once()


@pytest.mark.asyncio
async def test_dispatch_feed_leg_not_blocked():
    from app.services.publishing import dispatch_publish

    campaign = _dispatch_campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch(
            "app.services.publishing.get_connections_for_client",
            AsyncMock(return_value=[_conn("instagram", {"instagram_user_id": "1", "page_access_token": "t"})]),
        ),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=None)),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch(
            "app.services.publishing.meta_integration.publish_instagram_feed_post",
            AsyncMock(return_value="m1"),
        ) as ig,
        patch("app.services.publishing._capture_meta_post", AsyncMock()),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())

    assert results == {"instagram": "success"}
    ig.assert_awaited_once()
    fail.assert_not_awaited()


# ---------------------------------------------------------------------------
# Legacy image sync from the image service
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_image_service_pool_sync_is_best_effort():
    from app.services import image as image_service

    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    campaign_id, client_id = uuid.uuid4(), uuid.uuid4()
    with patch.object(
        image_service.media_items_repo, "ensure_media_item_for_url",
        AsyncMock(side_effect=RuntimeError("boom")),
    ):
        await image_service._sync_media_pool(db, campaign_id, client_id, "https://a/x.png", "alt")
    db.rollback.assert_awaited_once()

    with patch.object(
        image_service.media_items_repo, "ensure_media_item_for_url", AsyncMock()
    ) as ensure:
        await image_service._sync_media_pool(db, campaign_id, client_id, "https://a/x.png", "alt")
    ensure.assert_awaited_once()
    assert ensure.await_args.kwargs["url"] == "https://a/x.png"
    db.commit.assert_awaited()


# ---------------------------------------------------------------------------
# Review fixes (Story 28.2 review)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_dispatch_stray_carousel_row_does_not_block_active_feed():
    """A stray unpublished carousel row next to the ACTIVE (older) feed row
    must not fail the feed publish: only the active leg decides."""
    from datetime import datetime

    from app.services.publishing import _reject_unpublishable_format

    campaign = _dispatch_campaign()
    feed = _cp("instagram", "feed", [], {"text": "t"})
    feed.created_at = datetime(2026, 1, 1)
    stray = _cp("instagram", "carousel", ["a", "b"], {"caption": "c"})
    stray.created_at = datetime(2026, 2, 1)
    legs = {"feed": feed, "carousel": stray}

    async def _get_leg(db, campaign_id, platform, post_format, for_update=False):
        return legs.get(post_format) if platform == "instagram" else None

    with (
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_get_leg)),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
    ):
        assert await _reject_unpublishable_format(AsyncMock(), campaign, "instagram") is None
    fail.assert_not_awaited()


@pytest.mark.asyncio
async def test_dispatch_x_multi_image_leg_is_no_longer_blocked():
    # Story 28.4: an X Multi-image leg routes to its publisher, never to the
    # 28.2 "not available yet" guard and never to the legacy feed tweet.
    from app.services.publishing import dispatch_publish

    campaign = _dispatch_campaign()
    campaign.x_post = "X text"
    leg = _cp("x", "multi_image", ["a"], {"caption": "c"})

    async def _get_leg(db, campaign_id, platform, post_format, for_update=False):
        return leg if (platform, post_format) == ("x", "multi_image") else None

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch(
            "app.services.publishing.get_connections_for_client",
            AsyncMock(return_value=[_conn("x", {"access_token": "t"})]),
        ),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_get_leg)),
        patch("app.services.publishing.set_publish_failure", AsyncMock()) as fail,
        patch("app.services.publishing._publish_x_multi_image", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as tweet,
        patch("app.services.publishing.twitter_integration.create_tweet_with_media", AsyncMock()) as tweet_media,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())

    assert results == {"x": "success"}
    pub.assert_awaited_once()
    tweet.assert_not_awaited()
    tweet_media.assert_not_awaited()
    fail.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "partially_published"])
async def test_put_selection_allowed_for_failed_and_partial_campaigns(status):
    a, b = uuid.uuid4(), uuid.uuid4()
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    await _put(_campaign(status=status), uuid.uuid4(), [leg], _pool(a, b), _body([a, b]))
    assert leg.media_refs == [str(a), str(b)]


@pytest.mark.asyncio
async def test_put_selection_whitespace_slide_caption_is_absent():
    a = uuid.uuid4()
    leg = _cp("x", "multi_image", [], {"caption": ""})
    await _put(_campaign(), uuid.uuid4(), [leg], _pool(a), _body([a], captions=["   "]), platform="x")
    assert leg.content["slides"] == [{"caption": None}]


@pytest.mark.asyncio
async def test_put_selection_rejects_non_image_media():
    a = uuid.uuid4()
    leg = _cp("instagram", "carousel", [], {"caption": ""})
    with pytest.raises(HTTPException) as exc:
        await _put(_campaign(), uuid.uuid4(), [leg], _pool(a, media_type="video"), _body([a]))
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "MEDIA_NOT_IMAGE"


@pytest.mark.asyncio
async def test_put_selection_on_destination_without_formats():
    from app.routers.campaign_media import set_post_media_selection

    user_id = uuid.uuid4()
    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
    ):
        with pytest.raises(HTTPException) as exc:
            await set_post_media_selection(
                campaign_id=campaign.id, platform="wordpress", body=_body([]),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "MEDIA_NOT_SUPPORTED"
    assert exc.value.detail["error"]["message"] == "Images cannot be selected for this destination."


@pytest.mark.asyncio
async def test_delete_main_image_409():
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    item = _media_item(campaign.id)
    campaign.image_url = item.url
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)),
        patch("app.routers.campaign_media.strip_media_ref_from_posts", AsyncMock()) as strip,
        patch("app.routers.campaign_media.delete_media_item", AsyncMock()) as delete,
    ):
        with pytest.raises(HTTPException) as exc:
            await delete_campaign_media_item(
                campaign_id=campaign.id, media_item_id=item.id,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["message"] == (
        "This image is the campaign's main image. Replace the main image before removing it here."
    )
    strip.assert_not_awaited()
    delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_pool_cap_422():
    from app.routers.campaign_media import MEDIA_POOL_MAX_ITEMS, upload_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=MEDIA_POOL_MAX_ITEMS)),
        patch("app.routers.campaign_media.store_validated_image", AsyncMock()) as store,
    ):
        with pytest.raises(HTTPException) as exc:
            await upload_campaign_media_item(
                campaign_id=campaign.id, file=_upload("a.png", b"\x89PNG\r\n\x1a\n0"), alt=None,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "MEDIA_POOL_FULL"
    store.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_cleans_up_stored_object_when_pool_write_fails():
    from app.routers.campaign_media import upload_campaign_media_item

    user_id = uuid.uuid4()
    campaign = _campaign()
    db = AsyncMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=0)),
        patch(
            "app.routers.campaign_media.store_validated_image",
            AsyncMock(return_value=("https://cdn.example.com/a.png", "client/obj.png")),
        ),
        patch("app.routers.campaign_media.append_media_item", AsyncMock(side_effect=RuntimeError("db"))),
        patch("app.routers.campaign_media.supabase_storage.delete_file", AsyncMock()) as delete_file,
    ):
        with pytest.raises(RuntimeError):
            await upload_campaign_media_item(
                campaign_id=campaign.id, file=_upload("a.png", b"\x89PNG\r\n\x1a\n0"), alt=None,
                current_user={"user_id": str(user_id)}, db=db,
            )
    delete_file.assert_awaited_once_with("article-images", "client/obj.png")
    db.rollback.assert_awaited()


@pytest.mark.asyncio
async def test_append_media_item_locks_then_uses_next_position():
    from app.db.repositories.media_items import append_media_item

    session = _session_scalar(scalar=7)
    item = await append_media_item(
        session, campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="https://a/b.png"
    )
    first_sql = str(session.execute.await_args_list[0].args[0])
    assert "pg_advisory_xact_lock" in first_sql
    assert item.position == 7
    session.add.assert_called_once()


@pytest.mark.asyncio
async def test_get_post_formats_exposes_media_fields():
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    row = _cp("instagram", "carousel", ["m1"], {"caption": "c", "slides": [{"caption": None}]})
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="instagram")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[row])),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    state = resp.posts[0]
    assert state.media_refs == ["m1"]
    assert (state.media_limits.min_items, state.media_limits.max_items) == (2, 10)
    assert state.publish_ready is True
    assert state.publishable_formats == ["feed", "carousel", "story", "reel"]
    # Story 28.3: per-image text is Instagram alt text, capped at 1,000.
    assert state.media_limits.slide_caption_max_chars == 1000
    assert "alt text" in state.media_limits.slide_caption_hint
    assert state.validation.messages == ["An Instagram Carousel needs between 2 and 10 images."]


@pytest.mark.asyncio
@pytest.mark.parametrize("turned", [False, True])
async def test_get_post_formats_gives_the_row_that_the_publisher_takes(turned):
    """Two rows on one platform: the published one, in whatever order they come."""
    from app.routers.campaigns import get_campaign_post_formats

    user_id = uuid.uuid4()
    campaign = _campaign()
    rows = [_cp("instagram", "feed", [], {"text": "out"}), _cp("instagram", "reel", [], {})]
    rows[0].status, rows[1].status = "published", "pending"
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="instagram")]),
        ),
        patch(
            "app.routers.campaigns.list_campaign_posts_for_campaign",
            AsyncMock(return_value=rows[::-1] if turned else rows),
        ),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=None)),
    ):
        resp = await get_campaign_post_formats(
            campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    assert [state.post_format for state in resp.posts] == ["feed"]


@pytest.mark.asyncio
async def test_format_switch_commits_once_and_includes_validation():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    campaign = _campaign()
    row = _cp("linkedin", "multi_image", [], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="linkedin")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)) as sp,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="linkedin",
            body=SetPostFormatRequest(post_format="multi_image"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert sp.await_args.kwargs["commit"] is False
    db.commit.assert_awaited_once()
    assert row.content["caption"] == "LI text"
    assert resp.validation is not None
    assert resp.validation.messages == ["A LinkedIn Multi-image post needs between 2 and 20 images."]
    # Story 28.5: LinkedIn Multi-image is publishable.
    assert resp.publishable_formats == ["feed", "multi_image", "poll", "document", "video"]  # 28.8, 28.10, 29.9
    assert resp.publish_ready is True


def _publish_campaign(status="approved"):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = status
    c.scheduled_at = None
    return c


@pytest.mark.asyncio
async def test_publish_now_rejects_out_of_range_carousel_leg_422():
    from app.routers.publishing import publish_campaign_now

    user_id = uuid.uuid4()
    campaign = _publish_campaign()
    background_tasks = MagicMock()
    create_job = AsyncMock()
    legs = [_leg("instagram", "carousel", {"caption": "c"}, ["a"])]
    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.publishing.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="instagram")]),
        ),
        patch(
            "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
            AsyncMock(return_value=legs),
        ),
        patch("app.routers.publishing.create_job", create_job),
    ):
        with pytest.raises(HTTPException) as exc:
            await publish_campaign_now(
                campaign_id=campaign.id, background_tasks=background_tasks,
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 422
    message = exc.value.detail["error"]["message"]
    assert "An Instagram Carousel needs between 2 and 10 images." in message
    assert "not available yet" not in message
    create_job.assert_not_awaited()
    background_tasks.add_task.assert_not_called()


@pytest.mark.asyncio
async def test_schedule_rejects_multi_image_leg_422():
    from datetime import datetime, timedelta, timezone

    from app.routers.publishing import ScheduleRequest, schedule_campaign_publish

    user_id = uuid.uuid4()
    campaign = _publish_campaign()
    create_job = AsyncMock()
    legs = [_leg("linkedin", "multi_image", {"caption": "c"}, ["a", "b"])]
    with (
        _gate_linkedin_multi_image(),
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
            AsyncMock(return_value=legs),
        ),
        patch("app.routers.publishing.create_job", create_job),
    ):
        with pytest.raises(HTTPException) as exc:
            await schedule_campaign_publish(
                campaign_id=campaign.id,
                body=ScheduleRequest(scheduled_at=datetime.now(timezone.utc) + timedelta(days=1)),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 422
    assert "LinkedIn Multi-image publishing is not available yet." in exc.value.detail["error"]["message"]
    create_job.assert_not_awaited()


# ---------------------------------------------------------------------------
# Image service entry points sync the new image into the pool
# ---------------------------------------------------------------------------

def _image_db(campaign, client, job=None, sub=None):
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.add = MagicMock()

    async def _execute(stmt):
        result = MagicMock()
        text = str(stmt)
        if "FROM jobs" in text:
            result.scalar_one_or_none = MagicMock(return_value=job)
        elif "FROM campaigns" in text:
            result.scalar_one_or_none = MagicMock(return_value=campaign)
        elif "FROM clients" in text:
            result.scalar_one_or_none = MagicMock(return_value=client)
        else:
            scalars = MagicMock()
            scalars.first = MagicMock(return_value=sub)
            result.scalars = MagicMock(return_value=scalars)
        return result

    db.execute = AsyncMock(side_effect=_execute)
    return db


def _image_campaign():
    return SimpleNamespace(
        id=uuid.uuid4(), client_id=uuid.uuid4(), blog_html="<h1>Title</h1>",
        linkedin_post=None, brain_dump="", target_keyword=None, target_audience=None,
        excerpt=None, image_url=None, image_alt=None, image_regen_count=0,
    )


def _image_client(campaign):
    return SimpleNamespace(id=campaign.client_id, user_id=uuid.uuid4(), brand_voice_profile=None)


_NEW_URL = "https://supabase.example.com/storage/v1/object/public/generated-images/x.png"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry", ["run_image_generation", "generate_image_for_roadmap_campaign", "regenerate_image"]
)
async def test_image_entry_points_sync_new_url_into_pool(entry):
    from app.services import image as image_service

    campaign = _image_campaign()
    client = _image_client(campaign)
    job = SimpleNamespace(id=uuid.uuid4(), status="pending", completed_at=None, error_details=None)
    db = _image_db(campaign, client, job=job, sub=SimpleNamespace(image_gen_used=0))
    with (
        patch.object(image_service, "subscription_service") as subs,
        patch.object(image_service, "_generate_with_retry", AsyncMock(return_value=b"png")),
        patch.object(image_service, "_upload_generated_image", AsyncMock(return_value=_NEW_URL)),
        patch.object(image_service, "generation_logs_repo") as logs,
        patch.object(image_service.media_items_repo, "ensure_media_item_for_url", AsyncMock()) as ensure,
    ):
        subs.check_image_limit = AsyncMock()
        logs.create_generation_log = AsyncMock()
        if entry == "run_image_generation":
            await image_service.run_image_generation(campaign.id, job.id, db)
        elif entry == "generate_image_for_roadmap_campaign":
            await image_service.generate_image_for_roadmap_campaign(campaign.id, client.user_id, "Title", db)
        else:
            await image_service.regenerate_image(campaign.id, client.user_id, db)

    ensure.assert_awaited_once()
    assert ensure.await_args.kwargs["url"] == _NEW_URL
    assert ensure.await_args.kwargs["campaign_id"] == campaign.id
    assert ensure.await_args.kwargs["client_id"] == campaign.client_id


@pytest.mark.parametrize(
    "urls,single,expected",
    [
        (["https://s/a.jpg", "https://s/b.JPEG"], False, []),
        (["https://s/a.jpg", "https://s/b.png"], False,
         ["Instagram asks for JPEG images. Image 2 is a PNG and may be refused."]),
        (["https://s/a.webp"], False, ["Instagram asks for JPEG images. Image 1 is a WEBP and may be refused."]),
        (["https://s/a.png"], True, ["Instagram asks for JPEG images. This PNG may be refused."]),
        ([""], True, []),
    ],
)
def test_instagram_jpeg_warnings_never_block(urls, single, expected):
    """FN-8: non-JPEG Instagram Carousel and Story images get a warning, not a block."""
    from app.services.pre_publish_validation import instagram_jpeg_warnings

    assert instagram_jpeg_warnings(urls, single_image=single) == expected


@pytest.mark.asyncio
async def test_post_format_state_carries_instagram_warnings_without_blocking():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    ids = [uuid.uuid4(), uuid.uuid4()]
    leg = _cp("instagram", "carousel", [str(i) for i in ids], {"caption": "c"})
    state = build_post_format_state(
        "instagram", available_formats("instagram"), leg,
        extra_warnings=["Instagram asks for JPEG images. Image 2 is a PNG and may be refused."],
    )
    assert state.validation.valid is True
    assert state.validation.messages == []
    assert state.validation.warnings == ["Instagram asks for JPEG images. Image 2 is a PNG and may be refused."]
