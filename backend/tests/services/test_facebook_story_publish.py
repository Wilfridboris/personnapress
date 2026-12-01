"""Tests for Story 28.7: publish a Facebook Page image Story.

Covers the thin Meta calls (unpublished photo upload, ``photo_stories``, the
``/{page-id}/stories`` read-back), the registered ``(facebook_page, story)``
step, the plan and pruning, the publisher end to end through the real engine
(only repository writers and Meta HTTP calls are mocked), dispatcher routing in
both chains, the one-image, no-text, and file-type rules, and the post-format
state. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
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
    _FakeClient.response = _resp(200, {"id": "photo-1"})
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
        platform="facebook_page",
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
    c.facebook_post = "FB text"
    c.linkedin_post = "LI text"
    return c


CREDS = {"page_id": "page-1", "page_access_token": "secret-token"}
STORY_URL = "https://www.facebook.com/stories/page-1/story-1/"


def _page_tag(page_id):
    from app.services.publishing import _facebook_page_tag

    return _facebook_page_tag(page_id)


def _one_image_leg(url="https://cdn/story.jpg", **kwargs):
    item_id = uuid.uuid4()
    pool = [_media(item_id, url)]
    return _story_leg([str(item_id)], **kwargs), pool, item_id


# ---------------------------------------------------------------------------
# Thin Meta calls
# ---------------------------------------------------------------------------

async def test_upload_unpublished_photo_sends_published_false_without_caption(fake_http):
    from app.integrations import meta

    ref = await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")
    assert ref == "photo-1"
    assert len(fake_http.calls) == 1
    method, url, data = fake_http.calls[0]
    assert method == "POST" and url.endswith("/v25.0/page-1/photos")
    assert data["url"] == "https://cdn/s.jpg"
    assert data["published"] == "false"
    assert "caption" not in data and "message" not in data


async def test_upload_unpublished_photo_errors(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "Bad photo"}})
    with pytest.raises(PlatformError) as exc:
        await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")
    assert exc.value.status_code == 400 and exc.value.message == "Bad photo"

    fake_http.response = _resp(401, {})
    with pytest.raises(PlatformError) as exc:
        await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")
    assert exc.value.status_code == 401

    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")


async def test_publish_photo_story_posts_photo_id_and_returns_post_id(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": True, "post_id": "story-1"})
    ref = await meta.publish_facebook_photo_story("page-1", "tok", "photo-1")
    assert ref == "story-1"
    method, url, data = fake_http.calls[0]
    assert method == "POST" and url.endswith("/page-1/photo_stories")
    assert data["photo_id"] == "photo-1"
    assert "caption" not in data


async def test_publish_photo_story_without_post_id_fails(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": False})
    with pytest.raises(PlatformError):
        await meta.publish_facebook_photo_story("page-1", "tok", "photo-1")
    fake_http.response = _resp(500, {"error": {"message": "down"}})
    with pytest.raises(PlatformError) as exc:
        await meta.publish_facebook_photo_story("page-1", "tok", "photo-1")
    assert exc.value.status_code == 500


async def test_fetch_story_url_matches_post_id(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"data": [
        {"post_id": "other", "url": "https://www.facebook.com/stories/other/"},
        {"post_id": "story-1", "url": STORY_URL, "status": "PUBLISHED", "media_type": "photo"},
    ]})
    assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") == STORY_URL
    method, url, _ = fake_http.calls[0]
    assert method == "GET" and url.endswith("/page-1/stories")


async def test_fetch_story_url_is_best_effort(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"data": [{"post_id": "other", "url": "u"}]})
    assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") is None
    fake_http.response = _resp(500, {})
    assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") is None
    with patch("app.integrations.meta.httpx.AsyncClient", side_effect=RuntimeError("boom")):
        assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") is None


# ---------------------------------------------------------------------------
# Registered step
# ---------------------------------------------------------------------------

async def test_facebook_story_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch
    from app.services.publish_dispatch import resolve_step

    step = resolve_step("facebook_page", PostFormat.story)
    assert step is publish_dispatch.facebook_story_step
    with (
        patch("app.integrations.meta.upload_facebook_unpublished_photo", AsyncMock(return_value="photo")) as up,
        patch("app.integrations.meta.publish_facebook_photo_story", AsyncMock(return_value="story")) as pub,
    ):
        r1 = await step(action="photo", access_token="t", page_id="p", image_url="https://u")
        r2 = await step(action="publish", access_token="t", page_id="p", photo_id="photo")
    assert (r1.ref, r2.ref) == ("photo", "story")
    assert r2.extra == {"photo_id": "photo"}
    up.assert_awaited_once_with("p", "t", "https://u")
    pub.assert_awaited_once_with("p", "t", "photo")


async def test_facebook_story_step_rejects_unknown_action_and_missing_inputs():
    from app.services.publish_dispatch import facebook_story_step

    with pytest.raises(ValueError):
        await facebook_story_step(action="nope", access_token="t", page_id="p")
    with pytest.raises(ValueError):
        await facebook_story_step(action="photo", access_token="t", page_id="p")
    with pytest.raises(ValueError):
        await facebook_story_step(action="publish", access_token="t", page_id="p")


# ---------------------------------------------------------------------------
# Plan and pruning
# ---------------------------------------------------------------------------

def test_plan_order_refs_and_no_token_in_names():
    from app.services.publishing import build_facebook_story_step_calls

    calls = build_facebook_story_step_calls(
        access_token="secret-token", page_id="page-1", image=("m1", "https://cdn/s.jpg", None)
    )
    assert [c["kwargs"]["action"] for c in calls] == ["photo", "publish"]
    assert calls[0]["name"].startswith("fb_story_photo_")
    assert calls[1]["name"].startswith("fb_story_publish_")
    assert len(calls[1]["name"].split("_")) == 5  # fb story publish <page_tag> <fp>
    assert calls[1]["refs_from"] == {"photo_id": calls[0]["name"]}
    assert "caption" not in calls[0]["kwargs"]
    assert "secret-token" not in json.dumps([c["name"] for c in calls])


def test_fingerprint_changes_with_image_or_page_only():
    from app.services.publishing import build_facebook_story_step_calls

    def names(image, page="page-1", token="t"):
        return [c["name"] for c in build_facebook_story_step_calls(access_token=token, page_id=page, image=image)]

    base = names(("m1", "https://cdn/a.jpg", None))
    assert base == names(("m1", "https://cdn/a.jpg", None), token="other")
    assert set(base).isdisjoint(names(("m2", "https://cdn/a.jpg", None)))
    assert set(base).isdisjoint(names(("m1", "https://cdn/b.jpg", None)))
    assert set(base).isdisjoint(names(("m1", "https://cdn/a.jpg", None), page="page-2"))


def test_prune_rebuilds_stale_photo_and_keeps_recorded_publish():
    from app.services.publishing import prune_facebook_story_progress

    now = utcnow()

    def rec(step, hours):
        return {"step": step, "ref": "r", "done_at": (now - timedelta(hours=hours)).isoformat()}

    plan = {"fb_story_photo_x", "fb_story_publish_x"}
    fresh = [rec("fb_story_photo_x", 1), rec("fb_story_other", 1)]
    assert prune_facebook_story_progress(fresh, plan, now) == [fresh[0]]
    assert prune_facebook_story_progress([rec("fb_story_photo_x", 30)], plan, now) == []
    published = [rec("fb_story_photo_x", 48), rec("fb_story_publish_x", 47)]
    assert prune_facebook_story_progress(published, plan, now) == published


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
        return self.leg if (platform, post_format) == ("facebook_page", fmt) else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _meta_mocks(photo="photo-1", story="story-1", url=STORY_URL):
    return {
        "upload_facebook_unpublished_photo": AsyncMock(return_value=photo),
        "publish_facebook_photo_story": AsyncMock(return_value=story),
        "fetch_facebook_story_url": AsyncMock(return_value=url),
        "publish_facebook_page_post": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None):
    from app.services.publishing import _publish_facebook_story

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for target, mock in [
            ("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            ("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            ("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            ("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            ("app.services.publishing.clear_publish_failure", AsyncMock()),
            ("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
            ("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
        ]:
            stack.enter_context(patch(target, mock))
        for name, mock in mocks.items():
            stack.enter_context(patch(f"app.integrations.meta.{name}", mock))
        result = await _publish_facebook_story(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


async def test_happy_path_uploads_unpublished_photo_posts_story_and_captures():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    mocks["upload_facebook_unpublished_photo"].assert_awaited_once_with("page-1", "secret-token", "https://cdn/story.jpg")
    mocks["publish_facebook_photo_story"].assert_awaited_once_with("page-1", "secret-token", "photo-1")
    mocks["fetch_facebook_story_url"].assert_awaited_once_with("page-1", "secret-token", "story-1")
    mocks["publish_facebook_page_post"].assert_not_awaited()

    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["photo-1", "story-1"]
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform"] == "facebook_page"
    assert stamp[0]["post_format"] == "story"
    assert stamp[0]["platform_post_id"] == "story-1"
    assert stamp[0]["permalink"] == STORY_URL
    assert repo.failures == []


async def test_missing_story_url_still_captures_post_id():
    leg, pool, _ = _one_image_leg()
    result, repo = await _run(leg, pool, _meta_mocks(url=None))
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "story-1"
    assert stamp["permalink"] is None


async def test_retry_after_story_failure_reuses_uploaded_photo():
    leg, pool, _ = _one_image_leg()
    failing = _meta_mocks()
    # A definite refusal (4xx) before acceptance keeps the normal retry.
    failing["publish_facebook_photo_story"] = AsyncMock(side_effect=PlatformError("facebook_page", 400, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "Facebook returned 400: temporary"
    assert repo.failures[-1]["post_format"] == "story"
    assert repo.failures[-1]["platform"] == "facebook_page"
    assert len(leg.meta["publish_progress"]) == 1

    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["upload_facebook_unpublished_photo"].assert_not_awaited()
    retry["publish_facebook_photo_story"].assert_awaited_once_with("page-1", "secret-token", "photo-1")


async def test_story_post_5xx_is_an_unknown_outcome_not_a_plain_failure():
    from app.services.publish_dispatch import publish_outcome_unknown_message

    leg, pool, _ = _one_image_leg()
    failing = _meta_mocks()
    failing["publish_facebook_photo_story"] = AsyncMock(side_effect=PlatformError("facebook_page", 500, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "outcome_unknown"
    assert repo.failures[-1]["reason"] == publish_outcome_unknown_message("facebook_page")


async def test_retry_after_recorded_story_never_posts_twice():
    leg, pool, _ = _one_image_leg()
    await _run(leg, pool, _meta_mocks())
    again = _meta_mocks()
    result, _ = await _run(leg, pool, again)
    # Story 29.7: a recorded Story on this Page is stamped before anything else.
    assert result == "already_published"
    again["upload_facebook_unpublished_photo"].assert_not_awaited()
    again["publish_facebook_photo_story"].assert_not_awaited()


async def test_stale_unposted_photo_is_uploaded_again():
    leg, pool, _ = _one_image_leg()
    failing = _meta_mocks()
    failing["publish_facebook_photo_story"] = AsyncMock(side_effect=PlatformError("facebook_page", 500, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _meta_mocks(photo="photo-2")
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    retry["upload_facebook_unpublished_photo"].assert_awaited_once()
    retry["publish_facebook_photo_story"].assert_awaited_once_with("page-1", "secret-token", "photo-2")


async def test_story_recorded_for_earlier_plan_stamps_without_posting():
    leg, pool, _ = _one_image_leg(
        meta={"publish_progress": [{"step": "fb_story_publish_" + _page_tag("page-1") + "_oldplan", "ref": "story-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()
    mocks["publish_facebook_photo_story"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[0]["platform_post_id"] == "story-0"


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
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=_Repo(fresh))
    assert result == "already_published"
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()


async def test_publisher_uses_locked_row_not_dispatch_snapshot():
    snapshot, _, _ = _one_image_leg()
    new_id = uuid.uuid4()
    fresh = _story_leg([str(new_id)])
    mocks = _meta_mocks()
    result, _ = await _run(snapshot, [_media(new_id, "https://cdn/new.jpg")], mocks, repo=_Repo(fresh))
    assert result == "success"
    mocks["upload_facebook_unpublished_photo"].assert_awaited_once_with("page-1", "secret-token", "https://cdn/new.jpg")


async def test_publisher_stops_when_story_row_is_gone():
    leg, pool, _ = _one_image_leg()
    repo = _Repo(leg)

    async def _none(*args, **kwargs):
        return None

    repo.get_campaign_post = _none
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "This Facebook post is no longer a Story. Review it and publish again."
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_image_count_fails_before_any_meta_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _story_leg([str(i) for i in ids], {"caption": "", "slides": [{} for _ in ids]})
    mocks = _meta_mocks()
    result, repo = await _run(leg, [_media(i, "https://cdn/x.jpg") for i in ids], mocks)
    assert result == "A Facebook Story needs exactly one image or one video."
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()
    assert repo.failures[-1]["post_format"] == "story"


async def test_caption_or_image_text_blocks_publish():
    leg, pool, _ = _one_image_leg(content={"caption": "Hello", "slides": [{"caption": "Alt"}]})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "Facebook Stories do not show a caption. Remove the caption to publish this Story." in result
    assert "Remove the text on the image to publish this Story." in result
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()


async def test_webp_image_blocks_publish_before_any_meta_call():
    leg, pool, _ = _one_image_leg(url="https://cdn/story.webp")
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "The Story image is a WEBP file." in result
    mocks["upload_facebook_unpublished_photo"].assert_not_awaited()


async def test_missing_or_non_image_item_fails_plainly():
    leg, pool, _ = _one_image_leg()
    result, _ = await _run(leg, [], _meta_mocks())
    assert result == "The image or video in this Facebook Story is no longer available. Choose an image or a video again."
    # Story 29.7: a selected video now takes the video Story path, which
    # reports a video that was never checked as not ready.
    pool[0].media_type = "video"
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result.startswith("The video for this Facebook Story is not ready yet")


@pytest.mark.parametrize(
    "status,expected_start",
    [
        (401, "Facebook Page connection expired."),
        (403, "Facebook refused this Story."),
        (400, "Facebook returned 400: Bad"),
    ],
)
async def test_platform_errors_map_to_plain_reasons(status, expected_start):
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["upload_facebook_unpublished_photo"] = AsyncMock(side_effect=PlatformError("facebook_page", status, "Bad"))
    result, repo = await _run(leg, pool, mocks)
    assert result.startswith(expected_start)
    assert repo.failures[-1]["reason"] == result
    assert "secret-token" not in result


async def test_unexpected_error_reports_plain_reason():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["upload_facebook_unpublished_photo"] = AsyncMock(side_effect=RuntimeError("internal 0x1f"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "Facebook Story publishing failed unexpectedly. Try publishing again."


# ---------------------------------------------------------------------------
# Dispatcher routing
# ---------------------------------------------------------------------------

def _conn():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "facebook_page"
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
        patch("app.services.publishing._publish_facebook_story", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"facebook_page": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_story():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _one_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_facebook_story", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "facebook_page")
    assert results == {"facebook_page": "success"}
    pub.assert_awaited_once()
    feed.assert_not_awaited()


async def test_stray_story_row_next_to_active_feed_row_keeps_feed_path():
    from app.services.publishing import dispatch_publish

    feed_row = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="facebook_page",
        post_format=PostFormat.feed, content={"text": "FB text"}, status=CampaignPostStatus.pending,
    )
    feed_row.created_at = datetime(2026, 1, 1)
    stray, _, _ = _one_image_leg(created_at=datetime(2026, 2, 1))
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([feed_row, stray]))),
        patch("app.services.publishing._publish_facebook_story", AsyncMock()) as pub,
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock(return_value="p")) as feed,
        patch("app.services.publishing._capture_meta_post", AsyncMock()),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"facebook_page": "success"}
    pub.assert_not_awaited()
    feed.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, limits, validation, state
# ---------------------------------------------------------------------------

def test_story_is_selectable_media_and_publishable_on_facebook_page():
    from app.services import platform_limits as pl
    from app.services.post_formats import (
        available_formats,
        is_format_publishable,
        is_format_valid,
        media_post_subject,
        unpublishable_formats,
    )

    assert [f.value for f in available_formats("facebook_page")] == ["feed", "story", "reel"]
    assert is_format_valid("facebook_page", "story")
    assert is_format_publishable("facebook_page", "story")
    assert unpublishable_formats("facebook_page") == []
    assert pl.media_count_range("facebook_page", "story") is pl.FACEBOOK_STORY_RANGE
    assert (pl.FACEBOOK_STORY_RANGE.min_items, pl.FACEBOOK_STORY_RANGE.max_items) == (1, 1)
    assert media_post_subject("facebook_page", "story") == "A Facebook Story"


def test_spec_constants_and_text_note_recorded():
    from app.services import platform_limits as pl

    assert pl.FACEBOOK_STORY_MAX_IMAGE_BYTES == 10 * 1024 * 1024
    assert pl.FACEBOOK_STORY_RECOMMENDED_MAX_PNG_BYTES == 1024 * 1024
    assert pl.FACEBOOK_STORY_IMAGE_FORMATS == frozenset({"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff"})
    assert pl.media_text_supported("facebook_page", PostFormat.story) is False
    assert pl.media_text_supported("facebook_page", "feed") is True
    note = pl.media_text_note("facebook_page", "story")
    assert note.startswith("Facebook Stories do not show a caption")
    assert ("facebook_page", "story") in pl.MEDIA_FORMATS_WITHOUT_TEXT


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://cdn/a.jpg", True),
        ("https://cdn/a.JPEG?x=1", True),
        ("https://cdn/a.png", True),
        ("https://cdn/a.gif", True),
        ("https://cdn/a.tiff", True),
        ("https://cdn/a.jfif", True),
        ("https://cdn/a", True),
        ("https://cdn/a.webp", False),
        ("https://cdn/a.svg", False),
    ],
)
def test_facebook_story_url_supported(url, ok):
    from app.services.platform_limits import facebook_story_url_supported

    assert facebook_story_url_supported(url) is ok


@pytest.mark.parametrize(
    "refs,content,expected",
    [
        (["a"], {"caption": "", "slides": [{}]}, []),
        ([], {"caption": ""}, ["A Facebook Story needs exactly one image or one video."]),
        (["a", "b"], {"caption": ""}, ["A Facebook Story needs exactly one image or one video."]),
        (["a"], {"caption": "Hi"}, ["Facebook Stories do not show a caption. Remove the caption to publish this Story."]),
        (
            ["a"],
            {"caption": "", "slides": [{"caption": "alt"}]},
            ["Facebook Stories do not show text on the image. Remove the text on the image to publish this Story."],
        ),
    ],
)
def test_validate_facebook_story_rules(refs, content, expected):
    from app.services.pre_publish_validation import validate_post

    messages = validate_post("facebook_page", "story", content, refs)
    assert messages == expected
    for message in messages:
        assert "—" not in message and "--" not in message and "!" not in message


def test_selection_write_over_one_image_uses_exact_message():
    from app.services.pre_publish_validation import media_count_violation

    assert media_count_violation("facebook_page", "story", 2) == "A Facebook Story needs exactly one image or one video."
    assert media_count_violation("facebook_page", "story", 1) is None


async def test_media_file_violations_reports_webp_story_image():
    from app.services.pre_publish_validation import media_file_violations

    item_id = uuid.uuid4()
    pool = [_media(item_id, "https://cdn/s.webp")]
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        messages = await media_file_violations(AsyncMock(), uuid.uuid4(), "facebook_page", "story", [str(item_id)])
        assert messages == [
            "The Story image is a WEBP file. Facebook Stories accept JPG, PNG, GIF, BMP, "
            "or TIFF images, so replace it to publish on Facebook."
        ]
        # A published leg is never checked; the Facebook feed has no file rule.
        assert await media_file_violations(
            AsyncMock(), uuid.uuid4(), "facebook_page", "story", [str(item_id)], "published"
        ) == []
        assert await media_file_violations(
            AsyncMock(), uuid.uuid4(), "facebook_page", "feed", [str(item_id)]
        ) == []
    pool[0].url = "https://cdn/s.png"
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        assert await media_file_violations(
            AsyncMock(), uuid.uuid4(), "facebook_page", "story", [str(item_id)]
        ) == []


async def test_publish_gate_blocks_and_accepts_facebook_story():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_image_leg()
    bad = _story_leg([], {"caption": "Hi"})
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[bad]),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["platform"] == "facebook_page"
    assert violations[0]["post_format"] == "story"
    assert "A Facebook Story needs exactly one image or one video." in violations[0]["messages"]


def test_post_format_state_exposes_story_limits_and_text_note():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _, _ = _one_image_leg()
    state = build_post_format_state("facebook_page", available_formats("facebook_page"), leg)
    assert state.post_format == "story"
    assert state.available_formats == ["feed", "story", "reel"]
    assert "story" in state.publishable_formats
    assert (state.media_limits.min_items, state.media_limits.max_items) == (1, 1)
    assert state.media_limits.text_supported is False
    assert state.media_limits.text_note.startswith("Facebook Stories do not show a caption")
    assert state.publish_ready is True
    assert state.validation.valid is True


# ---------------------------------------------------------------------------
# Review follow-ups
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "status,code,expected_status",
    [
        (400, 190, 401),
        (400, 200, 403),
        (400, 10, 403),
        (400, 4, 429),
        (400, 32, 429),
        (429, None, 429),
        (400, 100, 400),
    ],
)
async def test_graph_error_codes_are_normalized(fake_http, status, code, expected_status):
    from app.integrations import meta

    error = {"message": "Graph says no"}
    if code is not None:
        error["code"] = code
    fake_http.response = _resp(status, {"error": error})
    with pytest.raises(PlatformError) as exc:
        await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")
    assert exc.value.status_code == expected_status


async def test_non_json_bodies_raise_platform_error(fake_http):
    from app.integrations import meta

    fake_http.response = httpx.Response(200, text="not json", request=httpx.Request("POST", "https://x"))
    with pytest.raises(PlatformError):
        await meta.upload_facebook_unpublished_photo("page-1", "tok", "https://cdn/s.jpg")
    with pytest.raises(PlatformError):
        await meta.publish_facebook_photo_story("page-1", "tok", "photo-1")
    fake_http.response = _resp(200, {"success": True})
    with pytest.raises(PlatformError):
        await meta.publish_facebook_photo_story("page-1", "tok", "photo-1")


async def test_fetch_story_url_requests_fields_and_follows_paging():
    from app.integrations import meta

    pages = [
        _resp(
            200,
            {
                "data": ["junk", {"post_id": "other", "url": "u"}],
                "paging": {"next": "https://graph.facebook.com/v25.0/page-1/stories?after=c1&access_token=tok"},
            },
        ),
        _resp(200, {"data": [{"post_id": "story-1", "url": STORY_URL}]}),
    ]
    calls = []

    class _Paged(_FakeClient):
        async def get(self, url, params=None, headers=None, **kwargs):
            calls.append((url, params, headers))
            return pages[len(calls) - 1]

    with patch("app.integrations.meta.httpx.AsyncClient", _Paged):
        assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") == STORY_URL
    assert calls[0][1] == {"fields": "post_id,url"}
    # FN-2: the token rides in the header, and is stripped from the paging URL.
    assert calls[0][2] == {"Authorization": "Bearer tok"}
    assert calls[1][0] == "https://graph.facebook.com/v25.0/page-1/stories?after=c1"
    assert calls[1][2] == {"Authorization": "Bearer tok"}


async def test_fetch_story_url_never_follows_paging_off_the_graph_host():
    from app.integrations import meta

    pages = [_resp(200, {"data": [], "paging": {"next": "https://evil.example/next"}})]
    calls = []

    class _Paged(_FakeClient):
        async def get(self, url, params=None, headers=None, **kwargs):
            calls.append(url)
            return pages[len(calls) - 1]

    with patch("app.integrations.meta.httpx.AsyncClient", _Paged):
        assert await meta.fetch_facebook_story_url("page-1", "tok", "story-1") is None
    assert len(calls) == 1


async def test_rate_limit_maps_to_plain_reason():
    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["upload_facebook_unpublished_photo"] = AsyncMock(side_effect=PlatformError("facebook_page", 429, "x"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "Facebook is limiting posts to this Page right now. Wait a few minutes, then publish again."


async def test_story_recorded_on_another_page_does_not_block_new_page():
    """After a Page reconnect, a Story on the old Page never stops the new post."""
    from app.services.publishing import build_facebook_story_step_calls

    old_calls = build_facebook_story_step_calls(
        access_token="t", page_id="old-page", image=("m-old", "https://cdn/old.jpg", None)
    )
    leg, pool, _ = _one_image_leg(
        meta={"publish_progress": [{"step": old_calls[1]["name"], "ref": "story-old", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["publish_facebook_photo_story"].assert_awaited_once()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[-1]["platform_post_id"] == "story-1"


async def test_post_format_state_shows_webp_story_message_inline():
    from app.routers.campaigns import build_post_format_state, post_format_file_messages
    from app.services.post_formats import available_formats

    leg, pool, _ = _one_image_leg(url="https://cdn/story.webp")
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        extra = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "facebook_page", leg)
    state = build_post_format_state(
        "facebook_page", available_formats("facebook_page"), leg, extra_messages=extra
    )
    assert state.validation.valid is False
    assert any("The Story image is a WEBP file." in m for m in state.validation.messages)
