"""Tests for Story 28.6: publish an Instagram image Story.

Covers the thin Meta calls (STORIES container, media details read-back), the
registered ``(instagram, story)`` step and its bounded readiness poll, the
Story plan and pruning, the publisher end to end through the real engine (only
repository writers and Meta HTTP calls are mocked), dispatcher routing in both
chains, the one-image and no-text validation rules, the selection route, the
post-format state, and the format switch seed. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import (
    CampaignPost,
    CampaignPostStatus,
    MediaItem,
    PostFormat,
    utcnow,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resp(status=200, body=None):
    return httpx.Response(status, json=body if body is not None else {}, request=httpx.Request("POST", "https://x"))


class _FakeClient:
    calls: list = []
    response: httpx.Response = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, data=None, **kwargs):
        _FakeClient.calls.append(("POST", url, data))
        return _FakeClient.response

    async def get(self, url, params=None, **kwargs):
        _FakeClient.calls.append(("GET", url, params))
        return _FakeClient.response


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.response = _resp(200, {"id": "s1"})
    with patch("app.integrations.meta.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


def _media(item_id, url, media_type="image"):
    item = MediaItem(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=0,
    )
    item.id = item_id
    return item


def _story_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending, created_at=None):
    leg = CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="instagram",
        post_format=PostFormat.story,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "", "slides": [{}]}),
        status=status,
        meta=dict(meta or {}),
    )
    if created_at is not None:
        leg.created_at = created_at
    return leg


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.image_url = "https://cdn.example.com/legacy.png"
    c.instagram_caption = "IG text"
    c.linkedin_post = "LI text"
    return c


CREDS = {"instagram_user_id": "ig-1", "page_access_token": "secret-token"}


def _one_image_leg(**kwargs):
    item_id = uuid.uuid4()
    pool = [_media(item_id, "https://cdn/story.jpg")]
    return _story_leg([str(item_id)], **kwargs), pool, item_id


# ---------------------------------------------------------------------------
# Thin Meta calls
# ---------------------------------------------------------------------------

async def test_create_story_container_sends_stories_without_caption_or_alt_text(fake_http):
    from app.integrations import meta

    ref = await meta.create_instagram_story_container("ig-1", "tok", "https://cdn/s.jpg")
    assert ref == "s1"
    assert len(fake_http.calls) == 1
    method, url, data = fake_http.calls[0]
    assert method == "POST" and url.endswith("/ig-1/media")
    assert data["media_type"] == "STORIES"
    assert data["image_url"] == "https://cdn/s.jpg"
    assert "caption" not in data
    assert "alt_text" not in data
    assert "is_carousel_item" not in data


async def test_create_story_container_errors_raise_platform_error(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "Bad image"}})
    with pytest.raises(PlatformError) as exc:
        await meta.create_instagram_story_container("ig-1", "tok", "https://cdn/s.jpg")
    assert exc.value.status_code == 400

    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.create_instagram_story_container("ig-1", "tok", "https://cdn/s.jpg")


async def test_fetch_media_details_requests_permalink_and_product_type(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(
        200, {"permalink": "https://www.instagram.com/stories/acme/1/", "media_product_type": "STORY"}
    )
    details = await meta.fetch_instagram_media_details("m1", "tok")
    assert details == {
        "permalink": "https://www.instagram.com/stories/acme/1/",
        "media_product_type": "STORY",
    }
    method, url, params = fake_http.calls[0]
    assert method == "GET" and url.endswith("/m1")
    assert params["fields"] == "permalink,media_product_type"


async def test_fetch_media_details_is_best_effort(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(500, {})
    assert await meta.fetch_instagram_media_details("m1", "tok") == {
        "permalink": None, "media_product_type": None,
    }
    with patch("app.integrations.meta.httpx.AsyncClient", side_effect=RuntimeError("boom")):
        assert (await meta.fetch_instagram_media_details("m1", "tok"))["permalink"] is None


# ---------------------------------------------------------------------------
# Registered step
# ---------------------------------------------------------------------------

async def test_story_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch
    from app.services.publish_dispatch import resolve_step

    step = resolve_step("instagram", PostFormat.story)
    assert step is publish_dispatch.instagram_story_step
    with (
        patch("app.integrations.meta.create_instagram_story_container", AsyncMock(return_value="cont")) as create,
        patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value="FINISHED")),
        patch("app.integrations.meta.publish_instagram_container", AsyncMock(return_value="media")) as pub,
    ):
        r1 = await step(action="container", access_token="t", instagram_user_id="ig", image_url="https://u")
        r2 = await step(action="await_ready", access_token="t", instagram_user_id="ig", creation_id="cont")
        r3 = await step(action="publish", access_token="t", instagram_user_id="ig", creation_id="cont")
    assert (r1.ref, r2.ref, r3.ref) == ("cont", "cont", "media")
    create.assert_awaited_once_with("ig", "t", "https://u")
    pub.assert_awaited_once_with("ig", "t", "cont")


async def test_story_step_rejects_unknown_action_and_missing_inputs():
    from app.services.publish_dispatch import instagram_story_step

    with pytest.raises(ValueError):
        await instagram_story_step(action="nope", access_token="t", instagram_user_id="ig")
    with pytest.raises(ValueError):
        await instagram_story_step(action="container", access_token="t", instagram_user_id="ig")
    with pytest.raises(ValueError):
        await instagram_story_step(action="publish", access_token="t", instagram_user_id="ig")
    with pytest.raises(ValueError):
        await instagram_story_step(action="await_ready", access_token="t", instagram_user_id="ig")


@pytest.mark.parametrize(
    "status,expected",
    [
        ("ERROR", "Instagram could not process the Story image."),
        ("EXPIRED", "The Instagram Story expired before it was published."),
        ("PUBLISHED", "This Instagram Story was already published. Check your Instagram profile before publishing again."),
    ],
)
async def test_story_readiness_uses_story_wording(status, expected):
    from app.services.publish_dispatch import InstagramPublishError, _await_instagram_container_ready

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value=status)):
        with pytest.raises(InstagramPublishError) as exc:
            await _await_instagram_container_ready("c", "t", kind="story")
    assert exc.value.message == expected


async def test_story_readiness_times_out_with_plain_message():
    from app.services import publish_dispatch

    status = AsyncMock(return_value="IN_PROGRESS")
    with (
        patch("app.integrations.meta.get_instagram_container_status", status),
        patch("app.services.publish_dispatch.asyncio.sleep", AsyncMock()) as sleep,
    ):
        with pytest.raises(publish_dispatch.InstagramPublishError) as exc:
            await publish_dispatch._await_instagram_container_ready("c", "t", kind="story")
    assert exc.value.message == "The Instagram Story did not finish processing in time. Try publishing again."
    assert status.await_count == publish_dispatch.INSTAGRAM_CONTAINER_POLL_MAX_CHECKS
    assert sleep.await_count == publish_dispatch.INSTAGRAM_CONTAINER_POLL_MAX_CHECKS - 1


async def test_carousel_wording_and_error_alias_unchanged():
    from app.services import publish_dispatch

    assert publish_dispatch.InstagramCarouselError is publish_dispatch.InstagramPublishError
    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value="ERROR")):
        with pytest.raises(publish_dispatch.InstagramCarouselError) as exc:
            await publish_dispatch._await_instagram_container_ready("c", "t")
    assert exc.value.message == "Instagram could not process the carousel images."


# ---------------------------------------------------------------------------
# Plan and pruning
# ---------------------------------------------------------------------------

def test_story_plan_order_refs_and_no_token_in_names():
    from app.services.publishing import build_instagram_story_step_calls

    calls = build_instagram_story_step_calls(
        access_token="secret-token", instagram_user_id="ig-1", image=("m1", "https://cdn/s.jpg", None)
    )
    assert [c["kwargs"]["action"] for c in calls] == ["container", "await_ready", "publish"]
    assert calls[0]["name"].startswith("ig_story_container_")
    assert calls[1]["refs_from"] == {"creation_id": calls[0]["name"]}
    assert calls[2]["refs_from"] == {"creation_id": calls[0]["name"]}
    assert calls[2]["name"].startswith("ig_story_publish_")
    assert "caption" not in calls[0]["kwargs"]
    assert "secret-token" not in json.dumps([c["name"] for c in calls])


def test_story_fingerprint_changes_with_image_or_account_only():
    from app.services.publishing import build_instagram_story_step_calls

    def names(image, account="ig-1", token="t"):
        return [c["name"] for c in build_instagram_story_step_calls(
            access_token=token, instagram_user_id=account, image=image
        )]

    base = names(("m1", "https://cdn/a.jpg", None))
    assert base == names(("m1", "https://cdn/a.jpg", None), token="other")
    assert set(base).isdisjoint(names(("m2", "https://cdn/a.jpg", None)))
    assert set(base).isdisjoint(names(("m1", "https://cdn/b.jpg", None)))
    assert set(base).isdisjoint(names(("m1", "https://cdn/a.jpg", None), account="ig-2"))


def test_story_prune_rebuilds_stale_and_keeps_recorded_publish():
    from datetime import timedelta

    from app.services.publishing import prune_instagram_story_progress

    now = utcnow()

    def rec(step, hours):
        return {"step": step, "ref": "r", "done_at": (now - timedelta(hours=hours)).isoformat()}

    plan = {"ig_story_container_x", "ig_story_ready_x", "ig_story_publish_x"}
    fresh = [rec("ig_story_container_x", 1), rec("ig_story_other", 1)]
    assert prune_instagram_story_progress(fresh, plan, now) == [fresh[0]]
    assert prune_instagram_story_progress([rec("ig_story_container_x", 30)], plan, now) == []
    published = [rec("ig_story_container_x", 48), rec("ig_story_publish_x", 47)]
    assert prune_instagram_story_progress(published, plan, now) == published


# ---------------------------------------------------------------------------
# Publisher through the real engine
# ---------------------------------------------------------------------------

class _Repo:
    def __init__(self, leg):
        self.leg = leg
        self.progress_writes = []
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        fmt = self.leg.post_format.value if hasattr(self.leg.post_format, "value") else self.leg.post_format
        return self.leg if (platform, post_format) == ("instagram", fmt) else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _meta_mocks(container="cont-1", status="FINISHED", product_type="STORY"):
    return {
        "create_instagram_story_container": AsyncMock(return_value=container),
        "get_instagram_container_status": AsyncMock(return_value=status),
        "publish_instagram_container": AsyncMock(return_value="media-1"),
        "fetch_instagram_media_details": AsyncMock(
            return_value={
                "permalink": "https://www.instagram.com/stories/acme/media-1/",
                "media_product_type": product_type,
            }
        ),
        "publish_instagram_feed_post": AsyncMock(),
        "create_instagram_carousel_item": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None):
    from app.services.publishing import _publish_instagram_story

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for target, mock in [
            ("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            ("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            ("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            ("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            ("app.services.publishing.clear_publish_failure", AsyncMock()),
            ("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
            ("app.services.publish_dispatch.asyncio.sleep", AsyncMock()),
        ]:
            stack.enter_context(patch(target, mock))
        for name, mock in mocks.items():
            stack.enter_context(patch(f"app.integrations.meta.{name}", mock))
        result = await _publish_instagram_story(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


async def test_happy_path_creates_stories_container_publishes_and_captures():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    mocks["create_instagram_story_container"].assert_awaited_once_with("ig-1", "secret-token", "https://cdn/story.jpg")
    mocks["get_instagram_container_status"].assert_awaited_once_with("cont-1", "secret-token")
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-1")
    mocks["fetch_instagram_media_details"].assert_awaited_once_with("media-1", "secret-token")
    mocks["publish_instagram_feed_post"].assert_not_awaited()
    mocks["create_instagram_carousel_item"].assert_not_awaited()

    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["cont-1", "cont-1", "media-1"]
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "media-1"
    assert stamp[0]["permalink"] == "https://www.instagram.com/stories/acme/media-1/"
    assert stamp[0]["post_format"] == "story"
    assert repo.failures == []


async def test_unexpected_product_type_is_logged_but_still_captured(caplog):
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks(product_type="FEED")
    with caplog.at_level("WARNING"):
        result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    assert any("media_product_type=FEED" in r.getMessage() for r in caplog.records)
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "media-1"


async def test_retry_after_publish_failure_reuses_container():
    leg, pool, _ = _one_image_leg()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 500, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "instagram returned 500: temporary"
    assert repo.failures[-1]["post_format"] == "story"
    assert len(leg.meta["publish_progress"]) == 2

    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_instagram_story_container"].assert_not_awaited()
    retry["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-1")


async def test_retry_after_recorded_publish_never_publishes_twice():
    leg, pool, _ = _one_image_leg()
    await _run(leg, pool, _meta_mocks())
    again = _meta_mocks()
    result, _ = await _run(leg, pool, again)
    # Story 29.5: a recorded Story publish is stamped under the lock before
    # anything else (FN-10, as for Reels), so the rerun reports it as published.
    assert result == "already_published"
    again["create_instagram_story_container"].assert_not_awaited()
    again["publish_instagram_container"].assert_not_awaited()


async def test_container_error_reports_story_wording():
    leg, pool, _ = _one_image_leg()
    result, repo = await _run(leg, pool, _meta_mocks(status="ERROR"))
    assert result == "Instagram could not process the Story image."
    assert repo.failures[-1]["reason"] == result


async def test_retry_after_container_error_with_unchanged_image_builds_a_new_container():
    """FN-3: an ERROR container is dropped, so the retry creates a fresh one."""
    leg, pool, _ = _one_image_leg()
    result, repo = await _run(leg, pool, _meta_mocks(status="ERROR"))
    assert result == "Instagram could not process the Story image."
    assert leg.meta["publish_progress"] == []

    retry = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_instagram_story_container"].assert_awaited_once()
    retry["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")


async def test_stale_container_is_rebuilt():
    leg, pool, _ = _one_image_leg()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 500, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    retry["create_instagram_story_container"].assert_awaited_once()
    retry["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")


async def test_publish_recorded_for_earlier_plan_stamps_without_posting():
    leg, pool, _ = _one_image_leg(
        meta={"publish_progress": [{"step": "ig_story_publish_oldplan", "ref": "media-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_instagram_story_container"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[0]["platform_post_id"] == "media-0"
    assert stamp[0]["permalink"] == "https://www.instagram.com/stories/acme/media-1/"


async def test_published_leg_is_never_revalidated_or_reposted():
    leg = _story_leg([], {"caption": "late edit"}, status=CampaignPostStatus.published)
    mocks = _meta_mocks()
    result, repo = await _run(leg, [], mocks)
    assert result == "already_published"
    assert repo.failures == [] and repo.upserts == []
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_locked_reread_published_returns_already_published():
    leg, pool, _ = _one_image_leg()
    fresh = _story_leg(leg.media_refs, status=CampaignPostStatus.published)
    repo = _Repo(fresh)
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "already_published"
    mocks["create_instagram_story_container"].assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_image_count_fails_before_any_meta_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _story_leg([str(i) for i in ids], {"caption": "", "slides": [{} for _ in ids]})
    mocks = _meta_mocks()
    result, repo = await _run(leg, [_media(i, "https://cdn/x.jpg") for i in ids], mocks)
    assert result == "An Instagram Story needs exactly one image or one video."
    mocks["create_instagram_story_container"].assert_not_awaited()
    assert repo.failures[-1]["post_format"] == "story"


async def test_caption_blocks_publish_with_plain_message():
    leg, pool, _ = _one_image_leg(content={"caption": "Hello", "slides": [{"caption": "Alt"}]})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "Instagram Stories do not show a caption. Remove the caption to publish this Story." in result
    assert "Remove the text on the image to publish this Story." in result
    mocks["create_instagram_story_container"].assert_not_awaited()


async def test_missing_or_non_image_item_fails_plainly():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    result, _ = await _run(leg, [], mocks)
    assert result == "The image or video in this Instagram Story is no longer available. Choose one again."
    # Story 29.5: a video item now takes the video Story path, which refuses a
    # video that is not ready (no Meta call).
    pool[0].media_type = "video"
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "The video for this Instagram Story is not ready yet. Wait until the upload is checked, then publish."
    mocks["create_instagram_story_container"].assert_not_awaited()


async def test_unexpected_error_reports_plain_reason():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["create_instagram_story_container"] = AsyncMock(side_effect=RuntimeError("internal 0x1f"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "Instagram Story publishing failed unexpectedly. Try publishing again."


# ---------------------------------------------------------------------------
# Dispatcher routing
# ---------------------------------------------------------------------------

def _conn():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "instagram"
    conn.encrypted_credentials = encrypt_credential(json.dumps(CREDS))
    return conn


def _rows_getter(rows):
    async def _get(db, campaign_id, platform, post_format, for_update=False):
        for row in rows:
            fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            if (row.platform, fmt) == (platform, post_format):
                return row
        return None
    return _get


async def test_dispatch_publish_routes_active_story_and_skips_feed():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _one_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_story", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_instagram_carousel", AsyncMock()) as carousel,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"instagram": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    carousel.assert_not_awaited()
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_story():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _one_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_story", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "instagram")
    assert results == {"instagram": "success"}
    pub.assert_awaited_once()
    feed.assert_not_awaited()


async def test_stray_story_row_next_to_active_feed_row_keeps_feed_path():
    from app.services.publishing import dispatch_publish

    feed_row = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram",
        post_format=PostFormat.feed, content={"text": "IG text"}, status=CampaignPostStatus.pending,
    )
    feed_row.created_at = datetime(2026, 1, 1)
    stray, _, _ = _one_image_leg(created_at=datetime(2026, 2, 1))
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([feed_row, stray]))),
        patch("app.services.publishing._publish_instagram_story", AsyncMock()) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock(return_value="m")) as feed,
        patch("app.services.publishing._capture_meta_post", AsyncMock()),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"instagram": "success"}
    pub.assert_not_awaited()
    feed.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, limits, validation, state
# ---------------------------------------------------------------------------

def test_story_is_selectable_media_and_publishable_on_instagram():
    from app.services.platform_limits import INSTAGRAM_STORY_RANGE, media_count_range
    from app.services.post_formats import (
        available_formats,
        is_format_publishable,
        is_format_valid,
        is_media_selection_format,
        media_post_subject,
    )

    assert PostFormat.story in available_formats("instagram")
    assert is_format_valid("instagram", "story")
    assert not is_format_valid("threads", "story")  # Facebook Page joined in Story 28.7
    assert is_media_selection_format("story")
    assert is_format_publishable("instagram", "story")
    assert media_count_range("instagram", "story") is INSTAGRAM_STORY_RANGE
    assert (INSTAGRAM_STORY_RANGE.min_items, INSTAGRAM_STORY_RANGE.max_items) == (1, 1)
    assert media_post_subject("instagram", "story") == "An Instagram Story"


def test_story_spec_constants_recorded():
    from app.services import platform_limits as pl

    assert pl.INSTAGRAM_STORY_MAX_IMAGE_BYTES == 8 * 1024 * 1024
    assert pl.INSTAGRAM_STORY_IMAGE_FORMATS == frozenset({"jpg", "jpeg"})
    assert pl.INSTAGRAM_STORY_RECOMMENDED_ASPECT_RATIO == (9, 16)
    assert pl.media_text_supported("instagram", "story") is False
    assert pl.media_text_supported("instagram", "carousel") is True
    assert "do not show a caption" in pl.media_text_note("instagram", "story")
    assert pl.media_text_note("instagram", "carousel") is None


def test_story_content_schema_shares_media_shape():
    from app.schemas.content_schemas import CarouselContent, StoryContent, parse_content, validate_content

    assert issubclass(StoryContent, CarouselContent)
    assert validate_content(PostFormat.story, {"caption": "", "slides": [{}]}) == {
        "caption": "", "slides": [{"caption": None}],
    }
    assert isinstance(parse_content(PostFormat.story, {}), StoryContent)
    with pytest.raises(Exception):
        validate_content(PostFormat.story, {"caption": "", "video_url": "x"})


@pytest.mark.parametrize(
    "refs,content,expected",
    [
        (["a"], {"caption": "", "slides": [{}]}, []),
        (["a"], {"caption": "   "}, []),
        ([], {"caption": ""}, ["An Instagram Story needs exactly one image or one video."]),
        (["a", "b"], {"caption": ""}, ["An Instagram Story needs exactly one image or one video."]),
        (["a"], {"caption": "Hi"}, ["Instagram Stories do not show a caption. Remove the caption to publish this Story."]),
        (
            ["a"],
            {"caption": "", "slides": [{"caption": "alt"}]},
            ["Instagram Stories do not show text on the image. Remove the text on the image to publish this Story."],
        ),
    ],
)
def test_validate_story_rules(refs, content, expected):
    from app.services.pre_publish_validation import validate_post

    messages = validate_post("instagram", "story", content, refs)
    assert messages == expected
    for message in messages:
        assert "—" not in message and "--" not in message and "!" not in message


def test_selection_write_over_one_image_uses_exact_message():
    from app.services.pre_publish_validation import media_count_violation

    assert media_count_violation("instagram", "story", 2) == "An Instagram Story needs exactly one image or one video."
    assert media_count_violation("instagram", "story", 1) is None
    # Ranges stay worded as before.
    assert media_count_violation("x", "multi_image", 5) == "An X Multi-image post can have at most 4 images."


async def test_publish_gate_blocks_and_accepts_story():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_image_leg()
    bad = _story_leg([], {"caption": "Hi"})
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[good]),
    ), patch(
        "app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[bad]),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["post_format"] == "story"
    assert "An Instagram Story needs exactly one image or one video." in violations[0]["messages"]


def test_post_format_state_exposes_story_limits_and_text_note():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _, _ = _one_image_leg()
    state = build_post_format_state("instagram", available_formats("instagram"), leg)
    assert state.post_format == "story"
    assert (state.media_limits.min_items, state.media_limits.max_items) == (1, 1)
    assert state.media_limits.text_supported is False
    assert "Stories do not show a caption" in state.media_limits.text_note
    assert state.publish_ready is True
    assert state.validation.valid is True

    carousel_state = build_post_format_state("instagram", available_formats("instagram"), None)
    assert carousel_state.media_limits is None


# ---------------------------------------------------------------------------
# Review follow-ups
# ---------------------------------------------------------------------------

async def test_publisher_uses_locked_row_not_dispatch_snapshot():
    """An image swapped after dispatch is what gets validated and published."""
    snapshot, _, _ = _one_image_leg()
    new_id = uuid.uuid4()
    fresh = _story_leg([str(new_id)])
    mocks = _meta_mocks()
    result, _ = await _run(snapshot, [_media(new_id, "https://cdn/new.jpg")], mocks, repo=_Repo(fresh))
    assert result == "success"
    mocks["create_instagram_story_container"].assert_awaited_once_with("ig-1", "secret-token", "https://cdn/new.jpg")


async def test_publisher_validates_text_added_after_dispatch():
    snapshot, pool, _ = _one_image_leg()
    fresh = _story_leg(snapshot.media_refs, {"caption": "Added later"})
    mocks = _meta_mocks()
    result, _ = await _run(snapshot, pool, mocks, repo=_Repo(fresh))
    assert "do not show a caption" in result
    mocks["create_instagram_story_container"].assert_not_awaited()


async def test_publisher_stops_when_story_row_is_gone():
    leg, pool, _ = _one_image_leg()
    repo = _Repo(leg)

    async def _none(*args, **kwargs):
        return None

    repo.get_campaign_post = _none
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "This Instagram post is no longer a Story. Review it and publish again."
    mocks["create_instagram_story_container"].assert_not_awaited()


async def test_unknown_container_kind_is_rejected_before_any_call():
    from app.services.publish_dispatch import _await_instagram_container_ready

    status = AsyncMock(return_value="FINISHED")
    with patch("app.integrations.meta.get_instagram_container_status", status):
        with pytest.raises(ValueError):
            await _await_instagram_container_ready("c", "t", kind="reel")
    status.assert_not_awaited()


def test_text_rule_and_note_share_one_source_and_accept_enums():
    from app.services import platform_limits as pl

    assert pl.MEDIA_FORMATS_WITHOUT_TEXT == frozenset(pl.MEDIA_TEXT_NOTES)
    assert pl.media_text_supported("instagram", PostFormat.story) is False
    assert pl.media_text_note("instagram", PostFormat.story) == pl.MEDIA_TEXT_NOTES[("instagram", "story")]


def test_unreadable_story_content_is_reported_not_passed():
    from app.services.pre_publish_validation import validate_post

    messages = validate_post("instagram", "story", {"caption": "", "video_url": "x"}, ["a"])
    assert messages == ["This Instagram Story could not be read. Select the image again to publish it."]
