"""Tests for Story 29.5: publish an Instagram video Story.

Covers the thin Meta video Story container call (``media_type=STORIES`` with
``video_url``, no caption, Bearer header, plain subcode messages), the shared
``(instagram, story)`` step's ``video_url`` container and ``status`` actions,
the PULL plan, the publisher branch on the selected item's media type through
the real engine (repository writers and Meta calls mocked), the gate and the
review state with a video that does not fit the Story rules, and the selection
route (one image OR one video). The image Story (28.6) keeps its own tests in
``test_instagram_story_publish.py``. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat
from tests.services.test_instagram_reel_publish import (
    CREDS,
    READY_META,
    _campaign,
    _gate_db,
    _put,
    _resp,
    _video,
    fake_http,  # noqa: F401  (fixture)
)


def _story_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="instagram",
        post_format=PostFormat.story,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "", "slides": [{}]}),
        status=status,
        meta=dict(meta or {}),
    )


def _one_video_story(**kwargs):
    item_id = uuid.uuid4()
    pool = [_video(item_id)]
    return _story_leg([str(item_id)], **kwargs), pool, item_id


# ---------------------------------------------------------------------------
# Thin Meta call
# ---------------------------------------------------------------------------

async def test_create_video_story_container_sends_stories_video_without_caption(fake_http):  # noqa: F811
    from app.integrations import meta

    ref = await meta.create_instagram_video_story_container("ig-1", "tok", "https://cdn/v.mp4")
    assert ref == "r1"
    assert len(fake_http.calls) == 1
    method, url, data, headers = fake_http.calls[0]
    assert method == "POST" and url.endswith("/ig-1/media")
    assert data == {"media_type": "STORIES", "video_url": "https://cdn/v.mp4"}
    assert "caption" not in data and "access_token" not in data
    assert headers == {"Authorization": "Bearer tok"}


async def test_create_video_story_container_maps_subcodes_and_empty_bodies(fake_http):  # noqa: F811
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "error_subcode": 2207026}})
    with pytest.raises(meta.InstagramMediaRefusedError) as exc:
        await meta.create_instagram_video_story_container("ig-1", "tok", "https://cdn/v.mp4")
    assert exc.value.subcode == 2207026
    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.create_instagram_video_story_container("ig-1", "tok", "https://cdn/v.mp4")


# ---------------------------------------------------------------------------
# Shared (instagram, story) step
# ---------------------------------------------------------------------------

async def test_story_step_creates_a_video_container_and_reads_status():
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    step = pd.resolve_step("instagram", PostFormat.story)
    assert step is pd.instagram_story_step
    with (
        patch("app.integrations.meta.create_instagram_video_story_container", AsyncMock(return_value="c1")) as video,
        patch("app.integrations.meta.create_instagram_story_container", AsyncMock()) as image,
        patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value="IN_PROGRESS")),
    ):
        res = await step(action="container", access_token="t", instagram_user_id="ig", video_url="u")
        assert res.ref == "c1"
        video.assert_awaited_once_with("ig", "t", "u")
        image.assert_not_awaited()
        pending = await step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
        assert is_processing_pending(pending)
    with pytest.raises(ValueError):
        await step(action="container", access_token="t", instagram_user_id="ig", video_url="u", image_url="i")
    with pytest.raises(ValueError):
        await step(action="status", access_token="t", instagram_user_id="ig")


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED", "PUBLISHED"])
async def test_story_status_failure_is_worded_for_a_story(status):
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_instagram_container_status", AsyncMock(return_value=status)):
        with pytest.raises(pd.InstagramVideoProcessingError) as exc:
            await pd.instagram_story_step(action="status", access_token="t", instagram_user_id="ig", creation_id="c1")
    assert "Story" in exc.value.message and "Reel" not in exc.value.message
    assert exc.value.container_status == status


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_instagram_video_story_step_calls

    kwargs = dict(access_token="secret-token", instagram_user_id="ig-1", media_id="m", video_url="https://cdn/v.mp4")
    kwargs.update(overrides)
    return build_instagram_video_story_step_calls(**kwargs)


def test_video_story_plan_follows_the_pull_recipe_with_story_prefixes():
    from app.services.publishing import build_instagram_story_step_calls

    container, ready, publish = _plan()
    assert container["kwargs"] == {
        "access_token": "secret-token", "instagram_user_id": "ig-1", "action": "container",
        "video_url": "https://cdn/v.mp4",
    }
    assert ready["kwargs"]["action"] == "status" and ready["processing_wait"] is True
    assert ready["refs_from"] == publish["refs_from"] == {"creation_id": container["name"]}
    assert publish["non_idempotent"] is True and not publish.get("processing_wait")
    assert publish["name"].startswith("ig_story_publish_")
    for call in (container, ready, publish):
        assert "secret-token" not in call["name"] and call["name"].startswith("ig_story_")
    # A video plan never resumes onto an image plan for the same item and URL.
    image_names = {c["name"] for c in build_instagram_story_step_calls(
        access_token="secret-token", instagram_user_id="ig-1", image=("m", "https://cdn/v.mp4", None)
    )}
    assert not image_names & {c["name"] for c in (container, ready, publish)}
    for change in ({"instagram_user_id": "ig-2"}, {"media_id": "n"}, {"video_url": "https://cdn/w.mp4"}):
        assert _plan(**change)[0]["name"] != container["name"]


def test_video_story_wait_policy_comes_from_the_constraint_map():
    from app.services.video_constraints import video_constraints
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("instagram", "story")
    entry = video_constraints("instagram", "story")
    assert (policy.poll_interval_seconds, policy.max_wait_seconds) == (entry.poll_interval_seconds, entry.max_wait_seconds)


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
        return self.leg if (platform, post_format) == ("instagram", "story") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _meta_mocks(container="cont-1", status="FINISHED", product_type="STORY"):
    return {
        "create_instagram_video_story_container": AsyncMock(return_value=container),
        "create_instagram_story_container": AsyncMock(),
        "get_instagram_container_status": AsyncMock(return_value=status),
        "publish_instagram_container": AsyncMock(return_value="media-1"),
        "fetch_instagram_media_details": AsyncMock(
            return_value={"permalink": "https://www.instagram.com/stories/acct/1/", "media_product_type": product_type}
        ),
        "publish_instagram_feed_post": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, creds=None):
    from app.services.publishing import _publish_instagram_story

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
        result = await _publish_instagram_story(AsyncMock(), _campaign(), dict(creds or CREDS), leg)
    return result, repo


async def test_happy_path_creates_video_story_container_waits_publishes_and_captures():
    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    mocks["create_instagram_video_story_container"].assert_awaited_once_with("ig-1", "secret-token", pool[0].url)
    mocks["create_instagram_story_container"].assert_not_awaited()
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
    assert stamp[0]["permalink"] == "https://www.instagram.com/stories/acct/1/"
    assert stamp[0]["post_format"] == "story"
    assert repo.failures == []


async def test_image_story_keeps_the_28_6_path():
    from tests.services.test_instagram_story_publish import _one_image_leg

    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["create_instagram_story_container"] = AsyncMock(return_value="img-cont")
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["create_instagram_story_container"].assert_awaited_once()
    mocks["create_instagram_video_story_container"].assert_not_awaited()


async def test_unexpected_product_type_is_logged_but_still_captured(caplog):
    leg, pool, _ = _one_video_story()
    with caplog.at_level("WARNING"):
        result, _ = await _run(leg, pool, _meta_mocks(product_type="REELS"))
    assert result == "success"
    assert any("Story read back with media_product_type=REELS" in r.getMessage() for r in caplog.records)


async def test_still_processing_hands_off_to_a_continuation():
    leg, pool, _ = _one_video_story()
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


async def test_container_error_reports_story_wording_and_drops_dead_container():
    leg, pool, _ = _one_video_story()
    result, repo = await _run(leg, pool, _meta_mocks(status="ERROR"))
    assert result.startswith("Instagram could not process the Story video")
    assert repo.failures[-1]["reason"] == result
    assert leg.meta["publish_progress"] == []

    retry = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "cont-2")


async def test_processing_timeout_and_refused_video_fail_plainly():
    from app.integrations.meta import INSTAGRAM_VIDEO_SUBCODE_MESSAGES, InstagramMediaRefusedError
    from app.services.video_publish import ProcessingTimeoutError

    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    mocks["get_instagram_container_status"] = AsyncMock(side_effect=ProcessingTimeoutError("instagram"))
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("Instagram did not finish processing the video in time")

    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    mocks["create_instagram_video_story_container"] = AsyncMock(
        side_effect=InstagramMediaRefusedError(400, INSTAGRAM_VIDEO_SUBCODE_MESSAGES[2207042], 2207042)
    )
    result, _ = await _run(leg, pool, mocks)
    assert result == INSTAGRAM_VIDEO_SUBCODE_MESSAGES[2207042]


async def test_retry_after_publish_failure_reuses_container_and_stale_is_rebuilt():
    leg, pool, _ = _one_video_story()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "instagram returned 400: temporary"
    retry = _meta_mocks()
    retry["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 400, "again"))
    await _run(leg, pool, retry, repo=repo)
    retry["create_instagram_video_story_container"].assert_not_awaited()

    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    fresh = _meta_mocks(container="cont-2")
    result, _ = await _run(leg, pool, fresh)
    assert result == "success"
    fresh["create_instagram_video_story_container"].assert_awaited_once()


@pytest.mark.parametrize("prefix", ["ig_story_publish_imageplan", "ig_story_publish_videoplan"])
async def test_recorded_story_publish_is_stamped_never_reposted(prefix):
    leg, pool, _ = _one_video_story(
        meta={"publish_progress": [{"step": prefix, "ref": "media-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_instagram_video_story_container"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "media-0"


async def test_caption_on_a_video_story_blocks_before_any_meta_call():
    leg, pool, _ = _one_video_story(content={"caption": "Hello", "slides": [{}]})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "Instagram Stories do not show a caption." in result
    mocks["create_instagram_video_story_container"].assert_not_awaited()


async def test_unready_video_and_missing_connection_fail_plainly():
    leg, pool, _ = _one_video_story()
    pool[0].meta = {"status": "pending"}
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("The video for this Instagram Story is not ready yet")
    mocks["create_instagram_video_story_container"].assert_not_awaited()

    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, creds={"page_access_token": "secret-token"})
    assert result.startswith("The Instagram connection is missing details")
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_publisher_does_not_revalidate_video_fit_at_fire_time():
    leg, pool, _ = _one_video_story()
    pool[0].meta = {**READY_META, "duration_seconds": 600.0}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "success"


# ---------------------------------------------------------------------------
# Gate, review state, validation, selection
# ---------------------------------------------------------------------------

async def test_publish_gate_blocks_a_video_over_the_story_rules_with_a_plain_message():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_video_story()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    pool[0].meta = {**READY_META, "duration_seconds": 200.0, "byte_size": 150_000_000}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["post_format"] == "story"
    message = " ".join(violations[0]["messages"])
    assert "Instagram video Stories" in message and "1 minute" in message and "100 MB" in message
    assert "—" not in message and "--" not in message


async def test_review_state_reports_a_misfit_video_story():
    from app.routers.campaigns import post_format_file_messages

    leg, pool, _ = _one_video_story()
    pool[0].meta = {**READY_META, "duration_seconds": 2.0}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "instagram", leg)
    assert any("Instagram video Stories" in m for m in messages)


async def test_video_selection_check_skips_images_and_missing_items_on_a_story():
    from app.services.pre_publish_validation import video_selection_violations

    image_id = uuid.uuid4()
    with _gate_db([_video(image_id, media_type="image")]):
        assert await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "story", [str(image_id)]) == []
    with _gate_db([]):
        assert await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "story", [str(image_id)]) == []
    with _gate_db([_video(image_id, meta={"status": "pending"})]):
        msgs = await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "story", [str(image_id)])
    assert msgs[0].startswith("The video for this Instagram Story is not ready yet")


def test_story_count_message_names_image_or_video_on_both_platforms():
    from app.services.pre_publish_validation import media_count_violation, validate_post

    assert validate_post("instagram", "story", {"caption": ""}, []) == [
        "An Instagram Story needs exactly one image or one video."
    ]
    assert media_count_violation("instagram", "story", 2) == "An Instagram Story needs exactly one image or one video."
    assert media_count_violation("facebook_page", "story", 2) == "A Facebook Story needs exactly one image or one video."


def test_story_takes_image_or_video_and_state_carries_both_rule_sets():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats, is_video_or_image_format, selection_media_types

    assert selection_media_types("instagram", "story") == frozenset({"image", "video"})
    assert is_video_or_image_format("instagram", PostFormat.story)
    assert is_video_or_image_format("facebook_page", "story")  # Story 29.7
    leg, _, _ = _one_video_story()
    state = build_post_format_state("instagram", available_formats("instagram"), leg)
    assert state.media_limits is not None and state.media_limits.max_items == 1
    assert state.media_limits.text_supported is False
    assert "image or video" in state.media_limits.text_note
    assert state.video_limits is not None and state.video_limits.complete is True


async def test_selection_put_accepts_one_ready_video_on_a_story():
    item_id = uuid.uuid4()
    leg = _story_leg([], {"caption": "", "slides": []})
    state = await _put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}], "caption": ""})
    assert leg.media_refs == [str(item_id)]
    assert leg.content["caption"] == ""
    assert state.post_format == "story"


@pytest.mark.parametrize("kind, code", [("pending", "MEDIA_VIDEO_NOT_READY"), ("two", "MEDIA_COUNT_EXCEEDED")])
async def test_selection_put_refuses_a_pending_video_or_two_items_on_a_story(kind, code):
    from fastapi import HTTPException

    a, b = uuid.uuid4(), uuid.uuid4()
    leg = _story_leg([], {"caption": "", "slides": []})
    if kind == "pending":
        found, ids = [_video(a, meta={"status": "pending"})], [a]
    else:
        found, ids = [_video(a), _video(b, media_type="image")], [a, b]
    with pytest.raises(HTTPException) as exc:
        await _put(leg, found, {"items": [{"media_item_id": str(i)} for i in ids]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == code
    if kind == "two":
        assert exc.value.detail["error"]["message"] == "An Instagram Story needs exactly one image or one video."


async def test_media_lookup_failure_fails_the_story_plainly():
    leg, pool, _ = _one_video_story()
    repo = _Repo(leg)
    with patch(
        "app.services.publishing._selected_item_is_video", AsyncMock(side_effect=RuntimeError("db down"))
    ):
        result, repo = await _run(leg, pool, _meta_mocks(), repo=repo)
    assert result == "Instagram Story publishing failed unexpectedly. Try publishing again."
    assert repo.failures[-1]["reason"] == result


async def test_recorded_video_story_is_stamped_even_after_swapping_to_an_image():
    from tests.services.test_instagram_story_publish import _one_image_leg

    leg, pool, _ = _one_image_leg(content={"caption": "now invalid", "slides": [{}]})
    leg.meta = {"publish_progress": [{"step": "ig_story_publish_videoplan", "ref": "media-9", "done_at": "2026-11-29T00:00:00"}]}
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    assert repo.failures == []
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "media-9"


async def test_blank_url_video_and_two_items_on_a_story_at_the_gate():
    from app.services.pre_publish_validation import video_selection_violations

    item_id = uuid.uuid4()
    with _gate_db([_video(item_id, url="")]):
        msgs = await video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "story", [str(item_id)])
    assert msgs == ["The video for this Instagram Story is no longer available. Choose a video again."]
    with _gate_db([_video(item_id, meta={"status": "pending"}), _video(uuid.uuid4())]):
        assert await video_selection_violations(
            AsyncMock(), uuid.uuid4(), "instagram", "story", [str(item_id), str(uuid.uuid4())]
        ) == []


def test_publish_activity_never_calls_an_image_story_a_video():
    from datetime import timezone

    from app.services.video_publish import publish_activity
    from tests.services.test_instagram_story_publish import _one_image_leg

    leg, _, _ = _one_image_leg()
    leg.status = CampaignPostStatus.published
    leg.published_at = datetime.now(timezone.utc)
    assert publish_activity(leg) is None
    leg.status = CampaignPostStatus.failed
    assert publish_activity(leg) is None
