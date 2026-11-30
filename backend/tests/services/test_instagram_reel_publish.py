"""Tests for Story 29.4: publish an Instagram Reel.

Covers the thin Meta Reel container call (Bearer header, share_to_feed, plain
subcode messages), the registered ``(instagram, reel)`` step and its one-call
status action, the PULL plan (refs_from, processing_wait, non_idempotent), the
publisher end to end through the real engine (repository writers and Meta
calls mocked), dispatcher routing in both chains, the one-video and video-fit
validation at the gate and in the review state, the selection route and the
format switch. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import (
    CampaignPost,
    CampaignPostStatus,
    MediaItem,
    PostFormat,
)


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

    async def post(self, url, data=None, headers=None, **kwargs):
        _FakeClient.calls.append(("POST", url, data, headers))
        return _FakeClient.response


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.response = _resp(200, {"id": "r1"})
    with patch("app.integrations.meta.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


READY_META = {
    "status": "ready",
    "storage_bucket": "campaign-videos",
    "storage_path": "campaign-videos/c/v.mp4",
    "byte_size": 20_000_000,
    "duration_seconds": 30.0,
    "width": 1080,
    "height": 1920,
    "container": "mp4",
    "video_codec": "h264",
    "audio_codec": "aac",
    "frame_rate": 30.0,
    "has_audio": True,
}


def _video(item_id, url="https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4", meta=None, media_type="video"):
    item = MediaItem(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=0,
    )
    item.id = item_id
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _reel_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending, created_at=None):
    leg = CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="instagram",
        post_format=PostFormat.reel,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "Watch this", "share_to_feed": True}),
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


def _one_video_leg(**kwargs):
    item_id = uuid.uuid4()
    pool = [_video(item_id)]
    return _reel_leg([str(item_id)], **kwargs), pool, item_id


# ---------------------------------------------------------------------------
# Thin Meta call
# ---------------------------------------------------------------------------

async def test_create_reel_container_sends_reels_with_token_in_header(fake_http):
    from app.integrations import meta

    ref = await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "Hi", share_to_feed=False)
    assert ref == "r1"
    assert len(fake_http.calls) == 1
    method, url, data, headers = fake_http.calls[0]
    assert method == "POST" and url.endswith("/ig-1/media")
    assert data == {
        "media_type": "REELS", "video_url": "https://cdn/v.mp4", "caption": "Hi", "share_to_feed": "false",
    }
    assert headers == {"Authorization": "Bearer tok"}
    assert "tok" not in url and "access_token" not in data


async def test_create_reel_container_maps_known_subcodes_to_plain_messages(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": 352, "error_subcode": 2207026}})
    with pytest.raises(meta.InstagramMediaRefusedError) as exc:
        await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "")
    assert exc.value.subcode == 2207026
    assert "MP4 or MOV" in exc.value.message

    fake_http.response = _resp(400, {"error": {"message": "Other problem", "error_subcode": 1}})
    with pytest.raises(PlatformError) as other:
        await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "")
    assert not isinstance(other.value, meta.InstagramMediaRefusedError)
    assert other.value.message == "Other problem"

    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "")


def test_subcode_messages_are_plain():
    from app.integrations.meta import INSTAGRAM_VIDEO_SUBCODE_MESSAGES

    for message in INSTAGRAM_VIDEO_SUBCODE_MESSAGES.values():
        assert "—" not in message and "--" not in message and "!" not in message
        assert "2207" not in message


# ---------------------------------------------------------------------------
# Registered step
# ---------------------------------------------------------------------------

async def test_reel_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch as pd

    step = pd.resolve_step("instagram", PostFormat.reel)
    assert step is pd.instagram_reel_step
    assert pd.resolve_reconcile("instagram", PostFormat.reel) is not None
    with (
        patch("app.integrations.meta.create_instagram_reel_container", AsyncMock(return_value="c1")) as create,
        patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value="FINISHED")),
        patch("app.integrations.meta.publish_instagram_container", AsyncMock(return_value="m1")),
    ):
        res = await step(action="container", access_token="t", instagram_user_id="ig", video_url="u", caption="c", share_to_feed=False)
        assert res.ref == "c1"
        create.assert_awaited_once_with("ig", "t", "u", "c", False)
        ready = await step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
        assert ready.ref == "c1" and ready.extra["processing"] == "ready"
        published = await step(action="publish", access_token="t", instagram_user_id="ig", creation_id="c1")
        assert published.ref == "m1"
    with pytest.raises(ValueError):
        await step(action="bogus", access_token="t", instagram_user_id="ig")
    with pytest.raises(ValueError):
        await step(action="container", access_token="t", instagram_user_id="ig")
    with pytest.raises(ValueError):
        await step(action="status", access_token="t", instagram_user_id="ig")


@pytest.mark.parametrize("status", ["IN_PROGRESS", "", "SOMETHING_NEW"])
async def test_status_action_reports_pending(status):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value=status)) as read:
        res = await pd.instagram_reel_step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
    assert is_processing_pending(res)
    read.assert_awaited_once()


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED", "PUBLISHED"])
async def test_status_action_raises_plain_processing_failure(status):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import ProcessingFailedError

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value=status)):
        with pytest.raises(pd.InstagramVideoProcessingError) as exc:
            await pd.instagram_reel_step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
    assert isinstance(exc.value, ProcessingFailedError)
    assert exc.value.container_status == status
    assert "Reel" in exc.value.message and status not in exc.value.message


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_instagram_reel_step_calls

    kwargs = dict(
        access_token="secret-token", instagram_user_id="ig-1", media_id="m", video_url="https://cdn/v.mp4",
        caption="Hi", share_to_feed=True,
    )
    kwargs.update(overrides)
    return build_instagram_reel_step_calls(**kwargs)


def test_reel_plan_follows_the_pull_recipe():
    container, ready, publish = _plan()
    assert container["kwargs"]["action"] == "container"
    assert container["kwargs"]["video_url"] == "https://cdn/v.mp4"
    assert ready["kwargs"]["action"] == "status"
    assert ready["processing_wait"] is True
    assert ready["refs_from"] == {"creation_id": container["name"]}
    assert publish["non_idempotent"] is True
    assert publish["refs_from"] == {"creation_id": container["name"]}
    assert not publish.get("processing_wait")
    for call in (container, ready, publish):
        assert "secret-token" not in call["name"]
        assert call["name"].startswith("ig_reel_")
    assert publish["name"].startswith("ig_reel_publish_")


def test_reel_fingerprint_covers_account_video_caption_and_feed_choice():
    base = _plan()[0]["name"]
    assert _plan()[0]["name"] == base
    for change in (
        {"instagram_user_id": "ig-2"}, {"media_id": "n"}, {"video_url": "https://cdn/w.mp4"},
        {"caption": "Other"}, {"share_to_feed": False},
    ):
        assert _plan(**change)[0]["name"] != base
    assert _plan(access_token="other")[0]["name"] == base


def test_wait_policy_comes_from_the_constraint_map():
    from app.services.video_constraints import video_constraints
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("instagram", "reel")
    entry = video_constraints("instagram", "reel")
    assert policy.poll_interval_seconds == entry.poll_interval_seconds
    assert policy.max_wait_seconds == entry.max_wait_seconds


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


def _meta_mocks(container="cont-1", status="FINISHED", product_type="REELS"):
    return {
        "create_instagram_reel_container": AsyncMock(return_value=container),
        "get_instagram_container_status": AsyncMock(return_value=status),
        "publish_instagram_container": AsyncMock(return_value="media-1"),
        "fetch_instagram_media_details": AsyncMock(
            return_value={"permalink": "https://www.instagram.com/reel/abc/", "media_product_type": product_type}
        ),
        "publish_instagram_feed_post": AsyncMock(),
        "create_instagram_story_container": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None):
    from app.services.publishing import _publish_instagram_reel

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for target, mock in [
            ("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            ("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            ("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            ("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            ("app.services.publishing.clear_publish_failure", AsyncMock()),
            ("app.services.publishing.set_publish_meta", AsyncMock()),
            ("app.services.publishing.clear_publish_meta", AsyncMock()),
            ("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
        ]:
            stack.enter_context(patch(target, mock))
        for name, mock in mocks.items():
            stack.enter_context(patch(f"app.integrations.meta.{name}", mock))
        result = await _publish_instagram_reel(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


async def test_happy_path_creates_reel_container_waits_publishes_and_captures():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    mocks["create_instagram_reel_container"].assert_awaited_once_with(
        "ig-1", "secret-token", pool[0].url, "Watch this", True
    )
    mocks["get_instagram_container_status"].assert_awaited_once_with("cont-1", "secret-token")
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-1")
    mocks["fetch_instagram_media_details"].assert_awaited_once_with("media-1", "secret-token")
    mocks["publish_instagram_feed_post"].assert_not_awaited()
    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["cont-1", "cont-1", "media-1"]
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "media-1"
    assert stamp[0]["permalink"] == "https://www.instagram.com/reel/abc/"
    assert stamp[0]["post_format"] == "reel"
    assert repo.failures == []


async def test_share_to_feed_false_is_sent():
    leg, pool, _ = _one_video_leg(content={"caption": "", "share_to_feed": False})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    assert mocks["create_instagram_reel_container"].await_args.args[4] is False


async def test_unexpected_product_type_is_logged_but_still_captured(caplog):
    leg, pool, _ = _one_video_leg()
    with caplog.at_level("WARNING"):
        result, repo = await _run(leg, pool, _meta_mocks(product_type="FEED"))
    assert result == "success"
    assert any("media_product_type=FEED" in r.getMessage() for r in caplog.records)


async def test_still_processing_hands_off_to_a_continuation():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks(status="IN_PROGRESS")
    with (
        patch("app.services.video_publish.sleep", AsyncMock()),
        patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")) as halted,
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "processing"
    halted.assert_awaited_once()
    mocks["publish_instagram_container"].assert_not_awaited()
    assert repo.failures == []


async def test_container_error_reports_plain_reel_wording_and_drops_dead_container():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _meta_mocks(status="ERROR"))
    assert result.startswith("Instagram could not process the Reel video")
    assert repo.failures[-1]["reason"] == result
    assert leg.meta["publish_progress"] == []

    retry = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_instagram_reel_container"].assert_awaited_once()
    retry["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")


async def test_processing_timeout_fails_with_plain_message():
    from app.services.video_publish import ProcessingTimeoutError

    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=ProcessingTimeoutError("instagram"))
    result, repo = await _run(leg, pool, mocks)
    assert result.startswith("Instagram did not finish processing the video in time")
    mocks["publish_instagram_container"].assert_not_awaited()


async def test_refused_video_shows_plain_subcode_message():
    from app.integrations.meta import INSTAGRAM_VIDEO_SUBCODE_MESSAGES, InstagramMediaRefusedError

    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(
        side_effect=InstagramMediaRefusedError(400, INSTAGRAM_VIDEO_SUBCODE_MESSAGES[2207042], 2207042)
    )
    result, _ = await _run(leg, pool, mocks)
    assert result == INSTAGRAM_VIDEO_SUBCODE_MESSAGES[2207042]


async def test_retry_after_publish_failure_reuses_container():
    leg, pool, _ = _one_video_leg()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "instagram returned 400: temporary"
    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_instagram_reel_container"].assert_not_awaited()


async def test_recorded_publish_is_stamped_never_reposted():
    leg, pool, _ = _one_video_leg(
        meta={"publish_progress": [{"step": "ig_reel_publish_oldplan", "ref": "media-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_instagram_reel_container"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[0]["platform_post_id"] == "media-0"


async def test_stale_container_is_rebuilt():
    leg, pool, _ = _one_video_leg()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    retry["create_instagram_reel_container"].assert_awaited_once()


async def test_published_leg_is_never_revalidated_or_reposted():
    leg = _reel_leg([], status=CampaignPostStatus.published)
    mocks = _meta_mocks()
    result, repo = await _run(leg, [], mocks)
    assert result == "already_published"
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_publisher_stops_when_reel_row_is_gone():
    leg, pool, _ = _one_video_leg()
    repo = _Repo(_reel_leg([]))
    repo.leg.post_format = PostFormat.feed
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "This Instagram post is no longer a Reel. Review it and publish again."
    mocks["create_instagram_reel_container"].assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_video_count_fails_before_any_meta_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _reel_leg([str(i) for i in ids])
    mocks = _meta_mocks()
    result, repo = await _run(leg, [_video(i) for i in ids], mocks)
    assert result == "An Instagram Reel needs exactly one video."
    mocks["create_instagram_reel_container"].assert_not_awaited()


async def test_missing_image_or_unready_item_fails_plainly():
    leg, pool, _ = _one_video_leg()
    result, _ = await _run(leg, [], _meta_mocks())
    assert result.startswith("The video in this Instagram Reel is no longer available")
    pool[0].media_type = "image"
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "An Instagram Reel needs a video. Choose one of the campaign's videos."
    pool[0].media_type = "video"
    pool[0].meta = {"status": "pending"}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result.startswith("The video for this Instagram Reel is not ready yet")


async def test_caption_over_limit_blocks_publish():
    leg, pool, _ = _one_video_leg(content={"caption": "a" * 2201, "share_to_feed": True})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "The caption is over the 2200 character limit." in result
    mocks["create_instagram_reel_container"].assert_not_awaited()


async def test_publisher_does_not_revalidate_video_fit_at_fire_time():
    """AD-9: the fit is checked at approval and in the gate, never at fire time."""
    leg, pool, _ = _one_video_leg()
    pool[0].meta = {**READY_META, "duration_seconds": 2000.0}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "success"


async def test_unexpected_error_reports_plain_reason():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["create_instagram_reel_container"] = AsyncMock(side_effect=RuntimeError("internal 0x1f"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "Instagram Reel publishing failed unexpectedly. Try publishing again."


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


async def test_dispatch_publish_routes_active_reel_first():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _one_video_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_reel", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_instagram_carousel", AsyncMock()) as carousel,
        patch("app.services.publishing._publish_instagram_story", AsyncMock()) as story,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"instagram": "success"}
    assert pub.await_args.args[3] is leg
    carousel.assert_not_awaited()
    story.assert_not_awaited()
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_reel():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _one_video_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_reel", AsyncMock(return_value="processing")) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "instagram")
    assert results == {"instagram": "processing"}
    pub.assert_awaited_once()
    feed.assert_not_awaited()


# ---------------------------------------------------------------------------
# Formats, validation, selection, state
# ---------------------------------------------------------------------------

def test_reel_is_selectable_publishable_and_complete():
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM,
        format_display_name,
        is_format_publishable,
        is_single_video_format,
        selection_media_types,
        takes_video,
        unpublishable_formats,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.reel in VALID_FORMATS_BY_PLATFORM["instagram"]
    # Story 29.6 made the Facebook Reel selectable too.
    assert PostFormat.reel in VALID_FORMATS_BY_PLATFORM["facebook_page"]
    assert is_format_publishable("instagram", "reel") is True
    assert unpublishable_formats("instagram") == []
    assert video_format_blocker("instagram", "reel") is None
    assert format_display_name("reel") == "Reel"
    assert is_single_video_format("instagram", PostFormat.reel)
    assert selection_media_types("instagram", "reel") == frozenset({"video"})
    assert selection_media_types("instagram", "carousel") == frozenset({"image"})
    # Story 29.5: an Instagram Story takes an image or a video; Facebook's waits for 29.7.
    assert takes_video("instagram", "reel") and takes_video("instagram", "story")
    assert not takes_video("facebook_page", "story")


def test_reel_content_schema_defaults_share_to_feed():
    from app.schemas.content_schemas import ReelContent, parse_content, validate_content

    assert validate_content(PostFormat.reel, {"caption": "x"}) == {"caption": "x", "slides": None, "share_to_feed": True}
    parsed = parse_content(PostFormat.reel, {"caption": "", "share_to_feed": False})
    assert isinstance(parsed, ReelContent) and parsed.share_to_feed is False


def _gate_db(pool):
    return patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool))


async def test_publish_gate_accepts_a_fitting_reel_and_blocks_a_bad_one():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_video_leg()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    pool[0].meta = {**READY_META, "duration_seconds": 1000.0}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["post_format"] == "reel"
    message = " ".join(violations[0]["messages"])
    assert "Instagram Reels" in message and "15 minutes" in message
    assert "—" not in message and "--" not in message


async def test_video_selection_violations_name_the_problem():
    from app.services.pre_publish_validation import video_selection_violations

    item_id = uuid.uuid4()
    with _gate_db([]):
        assert (await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", [str(item_id)]))[0].startswith(
            "The video for this Instagram Reel is no longer available"
        )
    with _gate_db([_video(item_id, media_type="image")]):
        msgs = await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", [str(item_id)])
    assert msgs == ["This Instagram Reel needs a video. Choose one of the campaign's videos."]
    with _gate_db([_video(item_id, meta={"status": "pending"})]):
        msgs = await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", [str(item_id)])
    assert msgs[0].startswith("The video for this Instagram Reel is not ready yet")


def test_validate_post_counts_one_video():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("instagram", "reel", {"caption": ""}, []) == ["An Instagram Reel needs exactly one video."]
    assert validate_post("instagram", "reel", {"caption": ""}, ["a"]) == []


def test_post_format_state_for_reel_carries_video_limits_not_media_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _, _ = _one_video_leg()
    state = build_post_format_state("instagram", available_formats("instagram"), leg)
    assert state.post_format == "reel"
    assert state.media_limits is None
    assert state.video_limits is not None and state.video_limits.complete is True
    assert state.publish_ready is True
    assert "reel" in state.publishable_formats


# Selection route ------------------------------------------------------------

def _route_mocks(leg, found):
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
    conn = SimpleNamespace(platform="instagram")
    return campaign, [
        patch("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_connections_for_client", AsyncMock(return_value=[conn])),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.routers.campaign_media.get_media_items_by_ids", AsyncMock(return_value=found)),
        patch("app.routers.campaign_media.post_format_file_messages", AsyncMock(return_value=[])),
        patch("app.routers.campaign_media.post_format_file_warnings", AsyncMock(return_value=[])),
    ]


async def _put(leg, found, body):
    from app.routers.campaign_media import set_post_media_selection
    from app.schemas.campaign import SetMediaSelectionRequest

    campaign, patches = _route_mocks(leg, found)
    db = AsyncMock()
    db.add = MagicMock()
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        return await set_post_media_selection(
            campaign.id, "instagram", SetMediaSelectionRequest(**body), {"user_id": str(uuid.uuid4())}, db
        )


async def test_selection_put_accepts_one_ready_video_and_keeps_caption():
    from fastapi import HTTPException  # noqa: F401

    item_id = uuid.uuid4()
    leg = _reel_leg([], {"caption": "Keep me", "share_to_feed": False})
    state = await _put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}]})
    assert leg.media_refs == [str(item_id)]
    assert leg.content == {"caption": "Keep me", "slides": None, "share_to_feed": False}
    assert state.post_format == "reel"

    await _put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}], "share_to_feed": True, "caption": "New"})
    assert leg.content["share_to_feed"] is True and leg.content["caption"] == "New"


@pytest.mark.parametrize(
    "items_kind, code",
    [("image", "MEDIA_NOT_VIDEO"), ("pending", "MEDIA_VIDEO_NOT_READY"), ("two", "MEDIA_COUNT_EXCEEDED")],
)
async def test_selection_put_refuses_images_pending_or_two_videos(items_kind, code):
    from fastapi import HTTPException

    a, b = uuid.uuid4(), uuid.uuid4()
    leg = _reel_leg([])
    if items_kind == "image":
        found, ids = [_video(a, media_type="image")], [a]
    elif items_kind == "pending":
        found, ids = [_video(a, meta={"status": "pending"})], [a]
    else:
        found, ids = [_video(a), _video(b)], [a, b]
    with pytest.raises(HTTPException) as exc:
        await _put(leg, found, {"items": [{"media_item_id": str(i)} for i in ids]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == code


async def test_carousel_selection_still_refuses_a_video():
    from fastapi import HTTPException

    a = uuid.uuid4()
    leg = _reel_leg([])
    leg.post_format = PostFormat.carousel
    leg.content = {"caption": "", "slides": []}
    with pytest.raises(HTTPException) as exc:
        await _put(leg, [_video(a)], {"items": [{"media_item_id": str(a)}]})
    assert exc.value.detail["error"]["code"] == "MEDIA_NOT_IMAGE"


async def test_refs_for_format_drops_refused_types_and_keeps_unknown():
    from app.routers.campaigns import _refs_for_format

    video, image, unknown = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    found = [_video(video), _video(image, media_type="image")]
    with patch("app.routers.campaigns.get_media_items_by_ids", AsyncMock(return_value=found)):
        refs = [str(video), str(image), str(unknown)]
        assert await _refs_for_format(AsyncMock(), uuid.uuid4(), "instagram", "reel", refs) == [str(video), str(unknown)]
        assert await _refs_for_format(AsyncMock(), uuid.uuid4(), "instagram", "carousel", refs) == [str(image), str(unknown)]


async def test_switch_feed_to_reel_seeds_the_instagram_caption_and_drops_images():
    """A Reel reuses the Client-voice Instagram caption; no drafting job runs."""
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest
    from tests.services.test_media_items_manager import _campaign as _mm_campaign, _cp, _owner

    user_id = uuid.uuid4()
    campaign = _mm_campaign()
    image_id = uuid.uuid4()
    row = _cp("instagram", "reel", [str(image_id)], {})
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
        patch("app.routers.campaigns.get_media_items_by_ids", AsyncMock(return_value=[_video(image_id, media_type="image")])),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="instagram",
            body=SetPostFormatRequest(post_format="reel"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.media_refs == []
    assert row.content["share_to_feed"] is True
    assert row.content["caption"] == (campaign.instagram_caption or "")
    assert resp.post_format == "reel"
    assert resp.validation.messages == ["An Instagram Reel needs exactly one video."]
    cj.assert_not_awaited()


# ---------------------------------------------------------------------------
# Review follow-ups
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("error", [PlatformError("instagram", 503, "down"), PlatformError("instagram", 429, "slow"), httpx.ReadTimeout("t")])
async def test_temporary_status_read_failure_keeps_waiting(error):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(side_effect=error)):
        res = await pd.instagram_reel_step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
    assert is_processing_pending(res)


async def test_clear_status_read_refusal_fails():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(side_effect=PlatformError("instagram", 400, "gone"))):
        with pytest.raises(PlatformError):
            await pd.instagram_reel_step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")


async def test_publish_call_maps_daily_limit_to_plain_message(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": 9, "error_subcode": 2207042}})
    with pytest.raises(meta.InstagramMediaRefusedError) as exc:
        await meta.publish_instagram_container("ig-1", "tok", "c1")
    assert exc.value.status_code == 400
    assert "daily publishing limit" in exc.value.message


async def test_non_json_success_body_raises_platform_error(fake_http):
    from app.integrations import meta

    fake_http.response = httpx.Response(200, content=b"<html>", request=httpx.Request("POST", "https://x"))
    with pytest.raises(PlatformError):
        await meta.create_instagram_reel_container("ig-1", "tok", "https://cdn/v.mp4", "")


async def test_missing_connection_details_fail_plainly_before_any_call():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    from app.services.publishing import _publish_instagram_reel

    repo = _Repo(leg)
    with ExitStack() as stack:
        stack.enter_context(patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)))
        stack.enter_context(patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)))
        for name, mock in mocks.items():
            stack.enter_context(patch(f"app.integrations.meta.{name}", mock))
        result = await _publish_instagram_reel(AsyncMock(), _campaign(), {"page_access_token": "t"}, leg)
    assert result.startswith("The Instagram connection is missing details")
    mocks["create_instagram_reel_container"].assert_not_awaited()


def test_reel_caption_tag_limits():
    from app.services.pre_publish_validation import validate_post

    tags = " ".join(f"#t{i}" for i in range(31))
    mentions = " ".join(f"@u{i}" for i in range(21))
    msgs = validate_post("instagram", "reel", {"caption": f"{tags} {mentions}"}, ["a"])
    assert "The caption has 31 hashtags. Instagram allows at most 30." in msgs
    assert "The caption tags 21 accounts with @. Instagram allows at most 20." in msgs
    assert validate_post("instagram", "reel", {"caption": "#one @two mail@x.com"}, ["a"]) == []


async def test_two_refs_report_the_count_once():
    from app.services.pre_publish_validation import video_selection_violations

    with _gate_db([]) as lookup:
        assert await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", ["a", "b"]) == []
    lookup.assert_not_awaited()


async def test_review_state_shows_a_misfit_video():
    """Validation at approval: the review state carries the fit messages."""
    from app.routers.campaigns import post_format_file_messages

    leg, pool, _ = _one_video_leg()
    pool[0].meta = {**READY_META, "duration_seconds": 1000.0}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "instagram", leg)
    assert messages and "15 minutes" in " ".join(messages)


async def test_selection_put_is_refused_while_the_reel_is_processing():
    from fastapi import HTTPException

    item_id = uuid.uuid4()
    leg = _reel_leg([str(item_id)], meta={"publish_continuation": {"kind": "processing", "next_run_at": 4102444800.0}})
    with pytest.raises(HTTPException) as exc:
        await _put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}], "caption": "Edit"})
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"
