"""Tests for Story 29.7: publish a Facebook Page video Story.

Covers the thin Page Stories calls (``/video_stories`` start and finish, the
shared rupload hosted-file upload and status read worded for a Story), the
shared ``(facebook_page, story)`` step's video actions and its video-only
reconcile, the plan (status wait before finish, finish the only
``non_idempotent`` step), the publisher branch on the selected item's media
type through the real engine (repository writers and Meta calls mocked), the
link read-back by ``media_id``, the gate and review state with a video that
does not fit the Story rules, the selection route, and the status line decided
per selected item. The photo Story (28.7) keeps its own tests in
``test_facebook_story_publish.py``. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat
from tests.services.test_facebook_reel_publish import (
    CREDS,
    READY_META,
    READY_STATUS,
    VIDEO_URL,
    _campaign,
    _put as _fb_put,
    _resp,
    _video,
    fake_http,  # noqa: F401  (fixture)
)

STORY_URL = "https://www.facebook.com/stories/page-1/v1/"


def _story_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="facebook_page",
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


def _page_tag(page_id="page-1"):
    from app.services.publishing import _facebook_page_tag

    return _facebook_page_tag(page_id)


# ---------------------------------------------------------------------------
# Thin Meta calls
# ---------------------------------------------------------------------------

async def test_start_opens_a_video_stories_session_with_token_in_header(fake_http):  # noqa: F811
    from app.integrations import meta

    fake_http.response = _resp(200, {"video_id": "v1", "upload_url": "https://rupload.facebook.com/x"})
    assert await meta.start_facebook_video_story_upload("page-1", "tok") == "v1"
    method, url, data, headers, _ = fake_http.calls[0]
    assert method == "POST" and url.endswith("/page-1/video_stories")
    assert data == {"upload_phase": "start"}
    assert headers == {"Authorization": "Bearer tok"}

    fake_http.response = _resp(200, {"upload_url": "https://rupload.facebook.com/x"})
    with pytest.raises(PlatformError):
        await meta.start_facebook_video_story_upload("page-1", "tok")


async def test_finish_sends_video_id_without_text_and_returns_post_id(fake_http):  # noqa: F811
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": True, "post_id": "p9"})
    body = await meta.finish_facebook_video_story("page-1", "tok", "v1")
    assert body["post_id"] == "p9"
    _, url, data, headers, _ = fake_http.calls[0]
    assert url.endswith("/page-1/video_stories")
    assert data == {"upload_phase": "finish", "video_id": "v1"}
    assert "access_token" not in data and headers == {"Authorization": "Bearer tok"}

    fake_http.response = _resp(200, {"success": False})
    with pytest.raises(PlatformError):
        await meta.finish_facebook_video_story("page-1", "tok", "v1")


async def test_story_refusals_are_worded_for_a_story(fake_http):  # noqa: F811
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": 1363128}})
    with pytest.raises(meta.FacebookVideoRefusedError) as exc:
        await meta.finish_facebook_video_story("page-1", "tok", "v1")
    assert "for a Story" in exc.value.message and "Reel" not in exc.value.message
    with pytest.raises(meta.FacebookVideoRefusedError) as exc:
        await meta.upload_facebook_reel_hosted_file("v1", "tok", VIDEO_URL, kind="story")
    assert "Reel" not in exc.value.message
    for message in meta.FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES.values():
        assert "—" not in message and "--" not in message and "!" not in message


async def test_story_link_read_back_matches_media_id_when_asked(fake_http):  # noqa: F811
    from app.integrations import meta

    fake_http.response = _resp(200, {"data": [
        {"post_id": "other", "media_id": "v0", "url": "https://www.facebook.com/stories/other/"},
        {"post_id": "page-1_77", "media_id": "v1", "url": STORY_URL, "media_type": "video"},
    ]}, method="GET")
    assert await meta.fetch_facebook_story_url("page-1", "tok", "v1") is None
    assert await meta.fetch_facebook_story_url("page-1", "tok", "v1", match_media_id=True) == STORY_URL
    _, _, _, _, params = fake_http.calls[-1]
    assert params == {"fields": "post_id,url,media_id"}


# ---------------------------------------------------------------------------
# Shared (facebook_page, story) step and reconcile
# ---------------------------------------------------------------------------

async def test_story_step_runs_each_video_action_with_one_call():
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    step = pd.resolve_step("facebook_page", PostFormat.story)
    assert step is pd.facebook_story_step
    with (
        patch("app.integrations.meta.start_facebook_video_story_upload", AsyncMock(return_value="v1")) as start,
        patch("app.integrations.meta.upload_facebook_reel_hosted_file", AsyncMock()) as upload,
        patch("app.integrations.meta.get_facebook_video_status", AsyncMock(return_value={"video_status": "processing"})) as status,
        patch("app.integrations.meta.finish_facebook_video_story", AsyncMock(return_value={"success": True, "post_id": "p9"})) as finish,
        patch("app.integrations.meta.upload_facebook_unpublished_photo", AsyncMock()) as photo,
    ):
        assert (await step(action="video_start", access_token="t", page_id="p")).ref == "v1"
        assert (await step(action="video_upload", access_token="t", page_id="p", video_id="v1", video_url="u")).ref == "v1"
        assert is_processing_pending(await step(action="video_status", access_token="t", page_id="p", video_id="v1"))
        done = await step(action="video_publish", access_token="t", page_id="p", video_id="v1")
    assert done.ref == "p9" and done.extra == {"video_id": "v1"}
    start.assert_awaited_once_with("p", "t")
    upload.assert_awaited_once_with("v1", "t", "u", kind="story")
    status.assert_awaited_once_with("v1", "t", kind="story")
    finish.assert_awaited_once_with("p", "t", "v1")
    photo.assert_not_awaited()


async def test_finish_without_post_id_keeps_the_video_id_and_inputs_are_required():
    from app.services.publish_dispatch import facebook_story_step

    with patch("app.integrations.meta.finish_facebook_video_story", AsyncMock(return_value={"success": True})):
        done = await facebook_story_step(action="video_publish", access_token="t", page_id="p", video_id="v1")
    assert done.ref == "v1"
    for kwargs in ({"action": "video_upload", "video_id": "v1"}, {"action": "video_status"}, {"action": "video_nope", "video_id": "v1"}):
        with pytest.raises(ValueError):
            await facebook_story_step(access_token="t", page_id="p", **kwargs)


@pytest.mark.parametrize("status, start", [
    ({"video_status": "error", "processing_phase": {"status": "error", "error": {"message": "Resolution too low."}}},
     "Facebook could not process the video for this Story"),
    ({"video_status": "expired"}, "The Facebook upload of this Story video expired"),
    ({"video_status": "upload_failed"}, "Facebook could not fetch the video for this Story"),
])
async def test_dead_story_sessions_fail_with_story_wording(status, start):
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(return_value=status)):
        with pytest.raises(pd.FacebookVideoProcessingError) as exc:
            await pd.facebook_story_step(action="video_status", access_token="t", page_id="p", video_id="v1")
    assert exc.value.message.startswith(start) and "Reel" not in exc.value.message
    assert exc.value.session_dead is True
    if "error" in status.get("processing_phase", {}):
        assert exc.value.message.endswith("Facebook said: Resolution too low.")


async def test_story_reconcile_settles_only_a_video_finish_on_a_positive_answer():
    from app.services.publish_dispatch import ReconcileResult, resolve_reconcile

    reconcile = resolve_reconcile("facebook_page", PostFormat.story)
    published = {"publishing_phase": {"status": "complete", "publish_status": "published"}}
    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(return_value=published)) as read:
        assert await reconcile(action="video_publish", access_token="t", video_id="v1") == ReconcileResult.found("v1")
        assert await reconcile(action="publish", access_token="t", photo_id="p1") is None
    assert read.await_count == 1
    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(return_value={"publishing_phase": {"status": "not_started"}})):
        assert await reconcile(action="video_publish", access_token="t", video_id="v1") is None
    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(side_effect=PlatformError("facebook_page", 500, "x"))):
        assert await reconcile(action="video_publish", access_token="t", video_id="v1") is None


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_facebook_video_story_step_calls

    kwargs = dict(access_token="secret-token", page_id="page-1", media_id="m", video_url=VIDEO_URL)
    kwargs.update(overrides)
    return build_facebook_video_story_step_calls(**kwargs)


def test_plan_waits_before_finish_and_finish_is_the_only_terminal_post():
    from app.services.publishing import build_facebook_story_step_calls

    start, upload, ready, publish = _plan()
    assert [c["kwargs"]["action"] for c in (start, upload, ready, publish)] == [
        "video_start", "video_upload", "video_status", "video_publish",
    ]
    assert upload["kwargs"]["video_url"] == VIDEO_URL
    assert upload["refs_from"] == ready["refs_from"] == publish["refs_from"] == {"video_id": start["name"]}
    assert ready["processing_wait"] is True and not ready.get("non_idempotent")
    assert publish["non_idempotent"] is True and not publish.get("processing_wait")
    assert [c.get("non_idempotent") for c in (start, upload, ready)] == [None, None, None]
    assert publish["name"].startswith(f"fb_story_publish_{_page_tag()}_")
    for call in (start, upload, ready):
        assert call["name"].startswith("fb_story_video_")
    names = [c["name"] for c in (start, upload, ready, publish)]
    assert "secret-token" not in json.dumps(names)
    assert all("caption" not in c["kwargs"] and "description" not in c["kwargs"] for c in (start, upload, ready, publish))
    image_names = {c["name"] for c in build_facebook_story_step_calls(
        access_token="secret-token", page_id="page-1", image=("m", VIDEO_URL, None)
    )}
    assert not image_names & set(names)
    for change in ({"page_id": "page-2"}, {"media_id": "n"}, {"video_url": "https://cdn/w.mp4"}):
        assert _plan(**change)[3]["name"] != publish["name"]


def test_wait_policy_is_the_facebook_override():
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("facebook_page", "story")
    assert (policy.poll_interval_seconds, policy.max_wait_seconds) == (30, 900)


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
        return self.leg if (platform, post_format) == ("facebook_page", "story") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _meta_mocks(status=None, finish=None, url=STORY_URL):
    return {
        "start_facebook_video_story_upload": AsyncMock(return_value="v1"),
        "upload_facebook_reel_hosted_file": AsyncMock(return_value=None),
        "get_facebook_video_status": AsyncMock(return_value=status if status is not None else READY_STATUS),
        "finish_facebook_video_story": AsyncMock(return_value=finish or {"success": True, "post_id": "page-1_77"}),
        "fetch_facebook_story_url": AsyncMock(return_value=url),
        "upload_facebook_unpublished_photo": AsyncMock(),
        "publish_facebook_photo_story": AsyncMock(),
        "start_facebook_reel_upload": AsyncMock(),
        "publish_facebook_page_post": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, creds=None):
    from app.services.publishing import _publish_facebook_story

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
        result = await _publish_facebook_story(AsyncMock(), _campaign(), dict(creds or CREDS), leg)
    return result, repo


async def test_happy_path_runs_the_session_in_order_and_captures_post_id_and_link():
    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    mocks["start_facebook_video_story_upload"].assert_awaited_once_with("page-1", "secret-token")
    mocks["upload_facebook_reel_hosted_file"].assert_awaited_once_with("v1", "secret-token", VIDEO_URL, kind="story")
    mocks["get_facebook_video_status"].assert_awaited_once_with("v1", "secret-token", kind="story")
    mocks["finish_facebook_video_story"].assert_awaited_once_with("page-1", "secret-token", "v1")
    mocks["fetch_facebook_story_url"].assert_awaited_once_with("page-1", "secret-token", "page-1_77", match_media_id=True)
    for name in ("upload_facebook_unpublished_photo", "publish_facebook_photo_story", "start_facebook_reel_upload", "publish_facebook_page_post"):
        mocks[name].assert_not_awaited()
    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["v1", "v1", "v1", "page-1_77"]
    assert "secret-token" not in json.dumps(repo.progress_writes)
    assert VIDEO_URL not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert (stamp[0]["platform"], stamp[0]["post_format"]) == ("facebook_page", "story")
    assert stamp[0]["platform_post_id"] == "page-1_77"
    assert stamp[0]["permalink"] == STORY_URL
    assert repo.failures == []


async def test_finish_without_post_id_records_the_video_id_and_still_finds_the_link():
    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks(finish={"success": True})
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "v1" and stamp["permalink"] == STORY_URL
    mocks["fetch_facebook_story_url"].assert_awaited_once_with("page-1", "secret-token", "v1", match_media_id=True)


async def test_still_processing_hands_off_to_a_continuation_before_finish():
    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks(status={"video_status": "processing", "processing_phase": {"status": "in_progress"}})
    with (
        patch("app.services.video_publish.sleep", AsyncMock()),
        patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")) as halted,
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "processing"
    halted.assert_awaited_once()
    mocks["finish_facebook_video_story"].assert_not_awaited()
    assert repo.failures == []


async def test_dead_session_fails_plainly_is_dropped_and_retry_opens_a_new_one():
    leg, pool, _ = _one_video_story()
    result, repo = await _run(leg, pool, _meta_mocks(status={"video_status": "expired"}))
    assert result.startswith("The Facebook upload of this Story video expired")
    assert repo.failures[-1]["reason"] == result
    assert not any(r["step"].startswith("fb_story_video_") for r in leg.meta["publish_progress"])

    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["start_facebook_video_story_upload"].assert_awaited_once()


async def test_retry_after_a_refused_finish_reuses_the_session():
    leg, pool, _ = _one_video_story()
    failing = _meta_mocks()
    failing["finish_facebook_video_story"] = AsyncMock(side_effect=PlatformError("facebook_page", 403, "no task"))
    result, repo = await _run(leg, pool, failing)
    assert result.startswith("Facebook refused this Story.")
    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["start_facebook_video_story_upload"].assert_not_awaited()
    retry["upload_facebook_reel_hosted_file"].assert_not_awaited()
    retry["finish_facebook_video_story"].assert_awaited_once_with("page-1", "secret-token", "v1")


async def test_lost_finish_answer_is_reconciled_from_the_status_read():
    leg, pool, _ = _one_video_story()
    failing = _meta_mocks()
    failing["finish_facebook_video_story"] = AsyncMock(side_effect=httpx.ReadTimeout("lost"))
    result, repo = await _run(leg, pool, failing)
    assert result == "outcome_unknown"

    published = {**READY_STATUS, "publishing_phase": {"status": "complete", "publish_status": "published"}}
    retry = _meta_mocks(status=published)
    # The engine's attempt marker on finish (its writer is a mocked repository call here).
    leg.meta = {**leg.meta, "publish_attempt": {"step": _plan(media_id=str(pool[0].id))[3]["name"]}}
    result, repo = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["finish_facebook_video_story"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"][-1]
    assert stamp["platform_post_id"] == "v1"


@pytest.mark.parametrize("status", [400, 404])
async def test_a_definite_4xx_on_upload_drops_the_session_so_a_retry_starts_again(status):
    leg, pool, _ = _one_video_story()
    failing = _meta_mocks()
    failing["upload_facebook_reel_hosted_file"] = AsyncMock(side_effect=PlatformError("facebook_page", status, "bad session"))
    result, repo = await _run(leg, pool, failing)
    assert result == f"Facebook returned {status}: bad session"
    assert not any(r["step"].startswith("fb_story_video_") for r in leg.meta["publish_progress"])
    retry = _meta_mocks()
    assert (await _run(leg, pool, retry, repo=repo))[0] == "success"
    retry["start_facebook_video_story_upload"].assert_awaited_once()


async def test_without_a_page_id_a_recorded_story_is_never_stamped():
    leg, pool, _ = _one_video_story(
        meta={"publish_progress": [{"step": f"fb_story_publish_{_page_tag('old-page')}_x", "ref": "old_1", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks, creds={"page_access_token": "secret-token"})
    assert result.startswith("The Facebook Page connection is missing details")
    assert [u for u in repo.upserts if u["status"] == "published"] == []
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_post_format_route_shows_the_status_line_for_a_published_video_story_only():
    from types import SimpleNamespace

    from app.routers.campaigns import get_campaign_post_formats
    from tests.services.test_facebook_story_publish import _one_image_leg

    async def _states(leg, pool):
        campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
        user_id = uuid.uuid4()
        with ExitStack() as stack:
            for target, value in [
                ("get_campaign", AsyncMock(return_value=campaign)),
                ("get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
                ("get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="facebook_page")])),
                ("list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
                ("get_active_format_generation_job", AsyncMock(return_value=None)),
                ("post_format_file_messages", AsyncMock(return_value=[])),
                ("post_format_file_warnings", AsyncMock(return_value=[])),
            ]:
                stack.enter_context(patch(f"app.routers.campaigns.{target}", value))
            stack.enter_context(_gate_db(pool))
            response = await get_campaign_post_formats(campaign.id, {"user_id": str(user_id)}, AsyncMock())
        return {state.platform: state for state in response.posts}["facebook_page"]

    for make, phase in ((_one_video_story, "published"), (_one_image_leg, None)):
        leg, pool, _ = make()
        leg.status = CampaignPostStatus.published
        leg.published_at = datetime.now(timezone.utc)
        state = await _states(leg, pool)
        activity = state.publish_activity
        assert (activity.phase if activity is not None else None) == phase


@pytest.mark.parametrize("error, start", [
    (PlatformError("facebook_page", 401, "x"), "Facebook Page connection expired."),
    (PlatformError("facebook_page", 429, "x"), "Facebook is limiting posts to this Page"),
    (httpx.ConnectError("down"), "PersonnaPress could not reach Facebook to publish this Story."),
])
async def test_start_failures_map_to_plain_reasons(error, start):
    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    mocks["start_facebook_video_story_upload"] = AsyncMock(side_effect=error)
    result, repo = await _run(leg, pool, mocks)
    assert result.startswith(start)
    assert "secret-token" not in result


async def test_refused_video_and_timeout_fail_plainly():
    from app.integrations.meta import FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES, FacebookVideoRefusedError
    from app.services.video_publish import ProcessingTimeoutError

    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    mocks["finish_facebook_video_story"] = AsyncMock(
        side_effect=FacebookVideoRefusedError(400, FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES[1363040], 1363040)
    )
    result, _ = await _run(leg, pool, mocks)
    assert result == FACEBOOK_VIDEO_STORY_REFUSAL_MESSAGES[1363040]

    leg, pool, _ = _one_video_story()
    mocks = _meta_mocks()
    mocks["get_facebook_video_status"] = AsyncMock(side_effect=ProcessingTimeoutError("facebook_page"))
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("Facebook did not finish processing the video in time")


@pytest.mark.parametrize("step", ["fb_story_publish_{tag}_imageplan", "fb_story_publish_{tag}_videoplan"])
async def test_recorded_story_on_this_page_is_stamped_never_reposted(step):
    leg, pool, _ = _one_video_story(
        meta={"publish_progress": [{"step": step.format(tag=_page_tag()), "ref": "page-1_5", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["start_facebook_video_story_upload"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "page-1_5"


async def test_recorded_video_story_is_stamped_even_after_swapping_to_an_image():
    from tests.services.test_facebook_story_publish import _one_image_leg

    leg, pool, _ = _one_image_leg(content={"caption": "now invalid", "slides": [{}]})
    leg.meta = {"publish_progress": [{"step": f"fb_story_publish_{_page_tag()}_videoplan", "ref": "page-1_9", "done_at": "2026-11-29T00:00:00"}]}
    result, repo = await _run(leg, pool, _meta_mocks())
    assert result == "already_published"
    assert repo.failures == []


async def test_story_on_another_page_does_not_block_the_new_page():
    leg, pool, _ = _one_video_story(
        meta={"publish_progress": [{"step": f"fb_story_publish_{_page_tag('old-page')}_x", "ref": "old_1", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["finish_facebook_video_story"].assert_awaited_once()


async def test_image_story_keeps_the_28_7_photo_path():
    from tests.services.test_facebook_story_publish import _one_image_leg

    leg, pool, _ = _one_image_leg()
    mocks = _meta_mocks()
    mocks["upload_facebook_unpublished_photo"] = AsyncMock(return_value="photo-1")
    mocks["publish_facebook_photo_story"] = AsyncMock(return_value="story-1")
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["publish_facebook_photo_story"].assert_awaited_once_with("page-1", "secret-token", "photo-1")
    mocks["start_facebook_video_story_upload"].assert_not_awaited()
    mocks["fetch_facebook_story_url"].assert_awaited_once_with("page-1", "secret-token", "story-1")


async def test_caption_unready_video_and_missing_connection_block_before_any_meta_call():
    leg, pool, _ = _one_video_story(content={"caption": "Hello", "slides": [{}]})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "Facebook Stories do not show a caption." in result
    mocks["start_facebook_video_story_upload"].assert_not_awaited()

    leg, pool, _ = _one_video_story()
    pool[0].meta = {"status": "pending"}
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("The video for this Facebook Story is not ready yet")

    leg, pool, _ = _one_video_story()
    result, _ = await _run(leg, pool, mocks, creds={"page_access_token": "secret-token"})
    assert result.startswith("The Facebook Page connection is missing details")
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_publisher_does_not_revalidate_video_fit_at_fire_time():
    leg, pool, _ = _one_video_story()
    pool[0].meta = {**READY_META, "duration_seconds": 600.0}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "success"


async def test_media_lookup_failure_fails_the_story_plainly():
    leg, pool, _ = _one_video_story()
    with patch("app.services.publishing._selected_item_is_video", AsyncMock(side_effect=RuntimeError("db down"))):
        result, repo = await _run(leg, pool, _meta_mocks())
    assert result == "Facebook Story publishing failed unexpectedly. Try publishing again."
    assert repo.failures[-1]["reason"] == result


# ---------------------------------------------------------------------------
# Gate, review state, validation, selection, status line
# ---------------------------------------------------------------------------

def _gate_db(pool):
    return patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool))


async def test_publish_gate_blocks_a_video_over_the_story_rules_with_a_plain_message():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_video_story()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    pool[0].meta = {**READY_META, "duration_seconds": 120.0, "width": 1920, "height": 1080}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["platform"] == "facebook_page" and violations[0]["post_format"] == "story"
    message = " ".join(violations[0]["messages"])
    assert "Facebook video Stories" in message and "1 minute" in message and "9:16" in message
    assert "—" not in message and "--" not in message


async def test_review_state_reports_a_misfit_video_story():
    from app.routers.campaigns import post_format_file_messages

    leg, pool, _ = _one_video_story()
    pool[0].meta = {**READY_META, "frame_rate": 15.0}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "facebook_page", leg)
    assert any("Facebook video Stories" in m for m in messages)


def test_story_takes_image_or_video_with_both_rule_sets_and_new_wording():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats, is_format_publishable, selection_media_types
    from app.services.pre_publish_validation import media_count_violation, validate_post
    from app.services.video_constraints import video_format_blocker

    assert selection_media_types("facebook_page", "story") == frozenset({"image", "video"})
    assert is_format_publishable("facebook_page", "story") and video_format_blocker("facebook_page", "story") is None
    assert validate_post("facebook_page", "story", {"caption": ""}, []) == [
        "A Facebook Story needs exactly one image or one video."
    ]
    assert media_count_violation("facebook_page", "story", 2) == "A Facebook Story needs exactly one image or one video."
    leg, _, _ = _one_video_story()
    state = build_post_format_state("facebook_page", available_formats("facebook_page"), leg)
    assert state.media_limits is not None and state.media_limits.max_items == 1
    assert state.media_limits.text_note == (
        "Facebook Stories do not show a caption or text. The Story publishes the image or video only."
    )
    assert state.video_limits is not None and state.video_limits.complete is True
    assert any("PersonnaPress" in line for line in state.video_limits.summary)


def _story_put_leg():
    return _story_leg([], {"caption": "", "slides": []})


async def test_selection_put_accepts_one_ready_video_on_a_facebook_story():
    item_id = uuid.uuid4()
    leg = _story_put_leg()
    state = await _fb_put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}], "caption": ""})
    assert leg.media_refs == [str(item_id)]
    assert leg.content["caption"] == ""
    assert state.post_format == "story"


@pytest.mark.parametrize("kind, code", [("pending", "MEDIA_VIDEO_NOT_READY"), ("two", "MEDIA_COUNT_EXCEEDED")])
async def test_selection_put_refuses_a_pending_video_or_two_items(kind, code):
    from fastapi import HTTPException

    a, b = uuid.uuid4(), uuid.uuid4()
    if kind == "pending":
        found, ids = [_video(a, meta={"status": "pending"})], [a]
    else:
        found, ids = [_video(a), _video(b, media_type="image")], [a, b]
    with pytest.raises(HTTPException) as exc:
        await _fb_put(_story_put_leg(), found, {"items": [{"media_item_id": str(i)} for i in ids]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == code
    if kind == "two":
        assert exc.value.detail["error"]["message"] == "A Facebook Story needs exactly one image or one video."


async def test_status_line_is_decided_per_selected_item():
    from app.services.pre_publish_validation import selected_item_is_video
    from app.services.video_publish import publish_activity
    from tests.services.test_facebook_story_publish import _one_image_leg
    from tests.services.test_instagram_video_story_publish import _one_video_story as _ig_video_story

    for leg, pool, _ in (_one_video_story(), _ig_video_story()):
        leg.status = CampaignPostStatus.published
        leg.published_at = datetime.now(timezone.utc)
        with _gate_db(pool):
            is_video = await selected_item_is_video(AsyncMock(), uuid.uuid4(), leg)
        assert is_video is True
        assert publish_activity(leg) is None
        assert publish_activity(leg, selected_is_video=True)["phase"] == "published"
        leg.status = CampaignPostStatus.failed
        leg.meta = {"publish_failure": {"reason": "Facebook could not process the video."}}
        assert publish_activity(leg, selected_is_video=True)["phase"] == "failed"

    image, image_pool, _ = _one_image_leg()
    image.status = CampaignPostStatus.published
    image.published_at = datetime.now(timezone.utc)
    with _gate_db(image_pool):
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), image) is False
    # A pending leg is never looked up; a lookup failure reads as an image.
    pending, pool, _ = _one_video_story()
    with _gate_db(pool) as lookup:
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), pending) is False
    lookup.assert_not_awaited()
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(side_effect=RuntimeError("x"))):
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), image) is False
    # The selected-video flag never turns a feed or image-only leg into a video publish.
    feed = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="facebook_page", post_format=PostFormat.feed,
        content={"text": "x"}, status=CampaignPostStatus.published, meta={},
    )
    feed.published_at = datetime.now(timezone.utc)
    assert publish_activity(feed, selected_is_video=True) is None
