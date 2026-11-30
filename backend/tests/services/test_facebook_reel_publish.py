"""Tests for Story 29.6: publish a Facebook Page Reel.

Covers the thin Meta calls of the Reels upload session (start, hosted
``file_url`` upload on rupload with the OAuth header, status read, finish with
``video_state=PUBLISHED``), the registered ``(facebook_page, reel)`` step and
its status classification, the plan (order, page tag, fingerprint, flags), the
publisher end to end through the real engine (repository writers and Meta calls
mocked), dispatcher routing in both chains, the selection route, the format
switch seed, and the video-fit validation at the gate. No live API calls.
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
from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat

VIDEO_URL = "https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4"
CREDS = {"page_id": "page-1", "page_access_token": "secret-token"}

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

DONE = {"status": "complete"}
READY_STATUS = {"video_status": "ready", "uploading_phase": DONE, "processing_phase": DONE}


def _resp(status=200, body=None, method="POST"):
    return httpx.Response(status, json=body if body is not None else {}, request=httpx.Request(method, "https://x"))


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
        _FakeClient.calls.append(("POST", url, data, headers, kwargs.get("params")))
        return _FakeClient.response

    async def get(self, url, params=None, headers=None, **kwargs):
        _FakeClient.calls.append(("GET", url, None, headers, params))
        return _FakeClient.response


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.response = _resp(200, {"video_id": "v1"})
    with patch("app.integrations.meta.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


def _video(item_id, url=VIDEO_URL, meta=None, media_type="video"):
    item = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=0)
    item.id = item_id
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _reel_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="facebook_page",
        post_format=PostFormat.reel,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "Watch this", "share_to_feed": True}),
        status=status,
        meta=dict(meta or {}),
    )


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.image_url = None
    c.facebook_post = "FB text"
    c.linkedin_post = "LI text"
    return c


def _one_video_leg(**kwargs):
    item_id = uuid.uuid4()
    pool = [_video(item_id)]
    return _reel_leg([str(item_id)], **kwargs), pool, item_id


def _page_tag(page_id="page-1"):
    from app.services.publishing import _facebook_page_tag

    return _facebook_page_tag(page_id)


# ---------------------------------------------------------------------------
# Thin Meta calls
# ---------------------------------------------------------------------------

async def test_start_opens_a_session_with_token_in_header(fake_http):
    from app.integrations import meta

    assert await meta.start_facebook_reel_upload("page-1", "tok") == "v1"
    method, url, data, headers, _ = fake_http.calls[0]
    assert method == "POST" and url == f"{meta.META_GRAPH_BASE}/page-1/video_reels"
    assert data == {"upload_phase": "start"}
    assert headers == {"Authorization": "Bearer tok"}
    assert "tok" not in url


async def test_start_without_video_id_raises(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"upload_url": "https://rupload.facebook.com/x"})
    with pytest.raises(PlatformError):
        await meta.start_facebook_reel_upload("page-1", "tok")


async def test_hosted_upload_sends_file_url_and_oauth_header_to_rupload(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": True})
    await meta.upload_facebook_reel_hosted_file("v1", "tok", VIDEO_URL)
    method, url, data, headers, _ = fake_http.calls[0]
    assert method == "POST"
    assert url == f"https://rupload.facebook.com/video-upload/{meta.META_API_VERSION}/v1"
    assert headers == {"Authorization": "OAuth tok", "file_url": VIDEO_URL}
    assert data is None and "tok" not in url


async def test_hosted_upload_not_accepted_raises(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": False})
    with pytest.raises(PlatformError):
        await meta.upload_facebook_reel_hosted_file("v1", "tok", VIDEO_URL)


async def test_status_read_returns_the_status_object(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"status": READY_STATUS, "id": "v1"}, method="GET")
    assert await meta.get_facebook_video_status("v1", "tok") == READY_STATUS
    method, url, _, headers, params = fake_http.calls[0]
    assert method == "GET" and url.endswith("/v1") and params == {"fields": "status"}
    assert headers == {"Authorization": "Bearer tok"}


async def test_finish_publishes_never_scheduled(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": True, "post_id": "p9"})
    body = await meta.finish_facebook_reel("page-1", "tok", "v1", "Hello")
    assert body["post_id"] == "p9"
    _, url, data, headers, _ = fake_http.calls[0]
    assert url.endswith("/page-1/video_reels")
    assert data == {"upload_phase": "finish", "video_id": "v1", "video_state": "PUBLISHED", "description": "Hello"}
    assert "scheduled_publish_time" not in data
    assert headers == {"Authorization": "Bearer tok"}


async def test_finish_not_successful_raises(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"success": False})
    with pytest.raises(PlatformError):
        await meta.finish_facebook_reel("page-1", "tok", "v1", "")


@pytest.mark.parametrize("code", [1363040, 1363127, 1363128, 1363129])
async def test_known_video_refusal_codes_read_plainly(fake_http, code):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": code}})
    with pytest.raises(meta.FacebookVideoRefusedError) as exc:
        await meta.finish_facebook_reel("page-1", "tok", "v1", "")
    assert exc.value.message == meta.FACEBOOK_REEL_REFUSAL_MESSAGES[code]
    assert "1363" not in exc.value.message


@pytest.mark.parametrize("code", [1363040, 1363127, 1363128, 1363129])
async def test_known_video_refusal_subcodes_read_plainly(fake_http, code):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": 6000, "error_subcode": code}})
    with pytest.raises(meta.FacebookVideoRefusedError) as exc:
        await meta.start_facebook_reel_upload("page-1", "tok")
    assert exc.value.message == meta.FACEBOOK_REEL_REFUSAL_MESSAGES[code]
    assert exc.value.graph_code == code


@pytest.mark.parametrize("code, status", [(190, 401), (200, 403), (32, 429)])
async def test_graph_codes_are_normalized(fake_http, code, status):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": code}})
    with pytest.raises(PlatformError) as exc:
        await meta.start_facebook_reel_upload("page-1", "tok")
    assert exc.value.status_code == status


# ---------------------------------------------------------------------------
# Registered step and status classification
# ---------------------------------------------------------------------------

def test_step_is_registered():
    from app.services.publish_dispatch import facebook_reel_step, resolve_step

    assert resolve_step("facebook_page", PostFormat.reel) is facebook_reel_step


@pytest.mark.parametrize(
    "status",
    [
        READY_STATUS,
        {"video_status": "upload_complete", "uploading_phase": DONE, "processing_phase": {"status": "not_started"}},
        {"video_status": "processing", "uploading_phase": {"status": "completed"}, "processing_phase": {"status": "completed"}},
        {"video_status": "upload_complete"},
        {"video_status": "processing", "uploading_phase": DONE, "processing_phase": {"status": "not_started"}},
    ],
)
def test_ready_when_uploaded_and_not_processing(status):
    from app.services.publish_dispatch import classify_facebook_reel_status
    from app.services.video_publish import is_processing_pending

    result = classify_facebook_reel_status("v1", status)
    assert result.ref == "v1" and not is_processing_pending(result)


@pytest.mark.parametrize(
    "status",
    [
        {},
        {"video_status": "uploading", "uploading_phase": {"status": "in_progress"}},
        {"video_status": "processing", "uploading_phase": DONE, "processing_phase": {"status": "in_progress"}},
        {"video_status": "something_new"},
        {"video_status": "processing", "uploading_phase": DONE},
        {"video_status": "processing"},
    ],
)
def test_pending_while_uploading_or_processing(status):
    from app.services.publish_dispatch import classify_facebook_reel_status
    from app.services.video_publish import is_processing_pending

    assert is_processing_pending(classify_facebook_reel_status("v1", status))


@pytest.mark.parametrize(
    "status, start",
    [
        ({"video_status": "expired"}, "The Facebook upload of this Reel expired"),
        ({"video_status": "upload_failed"}, "Facebook could not fetch the video"),
        ({"video_status": "uploading", "uploading_phase": {"status": "error"}}, "Facebook could not fetch the video"),
        ({"video_status": "error"}, "Facebook could not process the video"),
    ],
)
def test_dead_sessions_fail_plainly(status, start):
    from app.services.publish_dispatch import FacebookVideoProcessingError, classify_facebook_reel_status
    from app.services.video_publish import ProcessingFailedError

    with pytest.raises(FacebookVideoProcessingError) as exc:
        classify_facebook_reel_status("v1", status)
    assert isinstance(exc.value, ProcessingFailedError)
    assert exc.value.message.startswith(start)
    assert exc.value.session_dead is True


def test_processing_error_quotes_meta_reason():
    from app.services.publish_dispatch import FacebookVideoProcessingError, classify_facebook_reel_status

    status = {
        "video_status": "processing",
        "uploading_phase": DONE,
        "processing_phase": {"status": "not_started", "error": {"message": "Resolution too low."}},
        "publishing_phase": {"status": "error"},
    }
    with pytest.raises(FacebookVideoProcessingError) as exc:
        classify_facebook_reel_status("v1", status)
    assert exc.value.message.endswith("Facebook said: Resolution too low.")


def test_upload_error_quotes_meta_reason():
    from app.services.publish_dispatch import FacebookVideoProcessingError, classify_facebook_reel_status

    status = {"video_status": "uploading", "uploading_phase": {"status": "error", "errors": [{"message": "Could not fetch file."}]}}
    with pytest.raises(FacebookVideoProcessingError) as exc:
        classify_facebook_reel_status("v1", status)
    assert exc.value.message.startswith("Facebook could not fetch the video")
    assert exc.value.message.endswith("Facebook said: Could not fetch file.")


async def test_status_read_404_is_a_dead_session():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(side_effect=PlatformError("facebook_page", 404, "gone"))):
        with pytest.raises(pd.FacebookVideoProcessingError) as exc:
            await pd.facebook_reel_step(action="status", access_token="t", page_id="p", video_id="v1")
    assert exc.value.session_dead is True


@pytest.mark.parametrize(
    "status, found",
    [
        ({"publishing_phase": {"status": "complete", "publish_status": "published"}}, True),
        ({"publishing_phase": {"status": "in_progress", "publish_status": "published"}}, True),
        ({"publishing_phase": {"status": "not_started"}}, False),
        ({}, False),
    ],
)
async def test_reconcile_finds_a_live_reel_only_on_a_positive_answer(status, found):
    from app.services import publish_dispatch as pd

    reconcile = pd.resolve_reconcile("facebook_page", PostFormat.reel)
    assert reconcile is not None
    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(return_value=status)):
        result = await reconcile(action="publish", access_token="t", page_id="p", video_id="v1", description="")
    if found:
        assert result.posted and result.ref == "v1"
    else:
        assert result is None
    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(side_effect=RuntimeError("x"))):
        assert await reconcile(action="publish", access_token="t", video_id="v1") is None
    assert await reconcile(action="status", access_token="t", video_id="v1") is None


@pytest.mark.parametrize("error", [PlatformError("facebook_page", 503, "down"), PlatformError("facebook_page", 429, "slow"), httpx.ReadTimeout("t")])
async def test_temporary_status_read_failure_keeps_waiting(error):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(side_effect=error)):
        res = await pd.facebook_reel_step(action="status", access_token="t", page_id="p", video_id="v1")
    assert is_processing_pending(res)


async def test_clear_status_read_refusal_fails():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_facebook_video_status", AsyncMock(side_effect=PlatformError("facebook_page", 400, "gone"))):
        with pytest.raises(PlatformError):
            await pd.facebook_reel_step(action="status", access_token="t", page_id="p", video_id="v1")


async def test_step_actions_need_their_inputs():
    from app.services import publish_dispatch as pd

    with pytest.raises(ValueError):
        await pd.facebook_reel_step(action="upload", access_token="t", page_id="p")
    with pytest.raises(ValueError):
        await pd.facebook_reel_step(action="upload", access_token="t", page_id="p", video_id="v1")
    with pytest.raises(ValueError):
        await pd.facebook_reel_step(action="bogus", access_token="t", page_id="p", video_id="v1")


async def test_publish_action_keeps_the_video_id_as_ref_and_post_id_in_extra():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.finish_facebook_reel", AsyncMock(return_value={"success": True, "post_id": "p9"})):
        res = await pd.facebook_reel_step(action="publish", access_token="t", page_id="p", video_id="v1", description="d")
    assert res.ref == "v1" and res.extra == {"post_id": "p9"}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_facebook_reel_step_calls

    kwargs = dict(access_token="secret-token", page_id="page-1", media_id="m", video_url=VIDEO_URL, description="Hi")
    kwargs.update(overrides)
    return build_facebook_reel_step_calls(**kwargs)


def test_plan_order_and_flags():
    start, upload, ready, publish = _plan()
    assert [c["kwargs"]["action"] for c in (start, upload, ready, publish)] == ["start", "upload", "status", "publish"]
    assert upload["kwargs"]["video_url"] == VIDEO_URL
    for call in (upload, ready, publish):
        assert call["refs_from"] == {"video_id": start["name"]}
    assert ready["processing_wait"] is True and not ready.get("non_idempotent")
    assert publish["non_idempotent"] is True and not publish.get("processing_wait")
    assert publish["kwargs"]["description"] == "Hi"
    assert not any(c.get("non_idempotent") for c in (start, upload, ready))
    tag = _page_tag()
    for call in (start, upload, ready, publish):
        assert call["name"].startswith("fb_reel_") and f"_{tag}_" in call["name"]
        assert "secret-token" not in call["name"] and "page-1" not in call["name"]
    assert publish["name"].startswith(f"fb_reel_publish_{tag}_")


def test_fingerprint_covers_page_video_and_description():
    base = _plan()[3]["name"]
    assert _plan()[3]["name"] == base
    for change in ({"page_id": "page-2"}, {"media_id": "n"}, {"video_url": VIDEO_URL + "?x"}, {"description": "Other"}):
        assert _plan(**change)[3]["name"] != base
    assert _plan(access_token="other")[3]["name"] == base


def test_engine_accepts_the_plan_flags():
    """The engine refuses non_idempotent waits or uploads; this plan has none."""
    for call in _plan():
        assert not (call.get("non_idempotent") and (call.get("processing_wait") or call.get("chunked_upload")))


def test_wait_policy_is_the_facebook_override():
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("facebook_page", "reel")
    assert policy.poll_interval_seconds == 30
    assert policy.max_wait_seconds == 15 * 60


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


def _meta_mocks(status=None, permalink="https://www.facebook.com/reel/v1"):
    return {
        "start_facebook_reel_upload": AsyncMock(return_value="v1"),
        "upload_facebook_reel_hosted_file": AsyncMock(return_value=None),
        "get_facebook_video_status": AsyncMock(return_value=status if status is not None else READY_STATUS),
        "finish_facebook_reel": AsyncMock(return_value={"success": True}),
        "fetch_facebook_permalink": AsyncMock(return_value=permalink),
        "publish_facebook_page_post": AsyncMock(),
        "upload_facebook_unpublished_photo": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, creds=None):
    from app.services.publishing import _publish_facebook_reel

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
        result = await _publish_facebook_reel(AsyncMock(), _campaign(), dict(creds or CREDS), leg)
    return result, repo


async def test_happy_path_runs_the_session_in_order_and_captures():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    order = []
    for name in ("start_facebook_reel_upload", "upload_facebook_reel_hosted_file", "get_facebook_video_status", "finish_facebook_reel"):
        mocks[name].side_effect = (lambda n, r: (lambda *a, **k: order.append(n) or r))(name, mocks[name].return_value)
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    assert order == [
        "start_facebook_reel_upload", "upload_facebook_reel_hosted_file", "get_facebook_video_status", "finish_facebook_reel",
    ]
    mocks["start_facebook_reel_upload"].assert_awaited_once_with("page-1", "secret-token")
    mocks["upload_facebook_reel_hosted_file"].assert_awaited_once_with("v1", "secret-token", VIDEO_URL)
    mocks["finish_facebook_reel"].assert_awaited_once_with("page-1", "secret-token", "v1", "Watch this")
    mocks["fetch_facebook_permalink"].assert_awaited_once_with("v1", "secret-token")
    mocks["publish_facebook_page_post"].assert_not_awaited()
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "v1"
    assert stamp[0]["permalink"] == "https://www.facebook.com/reel/v1"
    assert stamp[0]["post_format"] == "reel"
    assert repo.failures == []


async def test_missing_permalink_falls_back_to_the_public_reel_link():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _meta_mocks(permalink=None))
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["permalink"] == "https://www.facebook.com/reel/v1"


async def test_relative_permalink_is_made_absolute():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _meta_mocks(permalink="/reel/v1/"))
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["permalink"] == "https://www.facebook.com/reel/v1/"


async def test_still_processing_hands_off_to_a_continuation():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks(status={"video_status": "processing", "uploading_phase": DONE, "processing_phase": {"status": "in_progress"}})
    with (
        patch("app.services.video_publish.sleep", AsyncMock()),
        patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")) as halted,
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "processing"
    halted.assert_awaited_once()
    mocks["finish_facebook_reel"].assert_not_awaited()
    assert repo.failures == []


async def test_dead_session_fails_plainly_and_is_rebuilt_on_retry():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _meta_mocks(status={"video_status": "expired"}))
    assert result.startswith("The Facebook upload of this Reel expired")
    assert repo.failures[-1]["reason"] == result
    assert leg.meta["publish_progress"] == []

    retry = _meta_mocks()
    retry["start_facebook_reel_upload"] = AsyncMock(return_value="v2")
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["finish_facebook_reel"].assert_awaited_once_with("page-1", "secret-token", "v2", "Watch this")


async def test_processing_timeout_fails_with_plain_message():
    from app.services.video_publish import ProcessingTimeoutError

    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["get_facebook_video_status"] = AsyncMock(side_effect=ProcessingTimeoutError("facebook_page"))
    result, _ = await _run(leg, pool, mocks)
    assert "did not finish processing the video in time" in result
    mocks["finish_facebook_reel"].assert_not_awaited()


async def test_refused_video_shows_plain_message():
    from app.integrations.meta import FACEBOOK_REEL_REFUSAL_MESSAGES, FacebookVideoRefusedError

    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["finish_facebook_reel"] = AsyncMock(side_effect=FacebookVideoRefusedError(400, FACEBOOK_REEL_REFUSAL_MESSAGES[1363128], 1363128))
    result, _ = await _run(leg, pool, mocks)
    assert result == FACEBOOK_REEL_REFUSAL_MESSAGES[1363128]


@pytest.mark.parametrize(
    "status, start",
    [(401, "Facebook Page connection expired"), (403, "Facebook refused this Reel"), (429, "Facebook is limiting Reels"), (400, "Facebook returned 400")],
)
async def test_platform_errors_read_plainly(status, start):
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["start_facebook_reel_upload"] = AsyncMock(side_effect=PlatformError("facebook_page", status, "x"))
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith(start)


async def test_retry_after_finish_refusal_reuses_the_session():
    leg, pool, _ = _one_video_leg()
    failing = _meta_mocks()
    failing["finish_facebook_reel"] = AsyncMock(side_effect=PlatformError("facebook_page", 400, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "Facebook returned 400: temporary"
    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["start_facebook_reel_upload"].assert_not_awaited()
    retry["upload_facebook_reel_hosted_file"].assert_not_awaited()


async def test_stale_session_is_rebuilt():
    leg, pool, _ = _one_video_leg()
    failing = _meta_mocks()
    failing["finish_facebook_reel"] = AsyncMock(side_effect=PlatformError("facebook_page", 400, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _meta_mocks()
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    retry["start_facebook_reel_upload"].assert_awaited_once()


async def test_reel_recorded_on_this_page_is_stamped_never_reposted():
    leg, pool, _ = _one_video_leg(
        meta={"publish_progress": [{"step": f"fb_reel_publish_{_page_tag()}_old", "ref": "v0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["start_facebook_reel_upload"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "v0"


async def test_reel_recorded_on_an_old_page_does_not_block_the_new_page():
    leg, pool, _ = _one_video_leg(
        meta={"publish_progress": [{"step": f"fb_reel_publish_{_page_tag('page-old')}_old", "ref": "v0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["finish_facebook_reel"].assert_awaited_once()


async def test_published_leg_is_never_revalidated_or_reposted():
    leg = _reel_leg([], status=CampaignPostStatus.published)
    mocks = _meta_mocks()
    result, _ = await _run(leg, [], mocks)
    assert result == "already_published"
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_publisher_stops_when_reel_row_is_gone():
    leg, pool, _ = _one_video_leg()
    repo = _Repo(_reel_leg([]))
    repo.leg.post_format = PostFormat.feed
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "This Facebook post is no longer a Reel. Review it and publish again."
    mocks["start_facebook_reel_upload"].assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_video_count_fails_before_any_meta_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _reel_leg([str(i) for i in ids])
    mocks = _meta_mocks()
    result, _ = await _run(leg, [_video(i) for i in ids], mocks)
    assert result == "A Facebook Reel needs exactly one video."
    mocks["start_facebook_reel_upload"].assert_not_awaited()


async def test_missing_or_unready_video_fails_plainly():
    leg, pool, _ = _one_video_leg()
    result, _ = await _run(leg, [], _meta_mocks())
    assert result.startswith("The video in this Facebook Reel is no longer available")
    pool[0].media_type = "image"
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "A Facebook Reel needs a video. Choose one of the campaign's videos."
    pool[0].media_type = "video"
    pool[0].meta = {"status": "pending"}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result.startswith("The video for this Facebook Reel is not ready yet")


async def test_missing_connection_details_fail_before_any_call():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks, creds={"page_access_token": "t"})
    assert result.startswith("The Facebook Page connection is missing details")
    mocks["start_facebook_reel_upload"].assert_not_awaited()


async def test_description_over_limit_blocks_publish():
    from app.services.platform_limits import HARD_LIMITS

    limit = HARD_LIMITS["facebook_page"]
    leg, pool, _ = _one_video_leg(content={"caption": "a" * (limit + 1)})
    mocks = _meta_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert f"The caption is over the {limit} character limit." in result
    mocks["start_facebook_reel_upload"].assert_not_awaited()


async def test_publisher_does_not_revalidate_video_fit_at_fire_time():
    """AD-9: the fit is checked at approval and in the gate, never at fire time."""
    leg, pool, _ = _one_video_leg()
    pool[0].meta = {**READY_META, "duration_seconds": 500.0}
    result, _ = await _run(leg, pool, _meta_mocks())
    assert result == "success"


async def test_unreachable_meta_reports_plain_reason():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["upload_facebook_reel_hosted_file"] = AsyncMock(side_effect=httpx.ConnectError("no route"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "PersonnaPress could not reach Facebook to publish this Reel. Try publishing again."
    mocks["finish_facebook_reel"].assert_not_awaited()


async def test_lost_finish_answer_is_settled_by_the_status_read():
    """An unknown finish outcome is reconciled from the publishing phase, never reposted."""
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["finish_facebook_reel"] = AsyncMock(side_effect=httpx.ReadTimeout("lost"))
    mocks["get_facebook_video_status"] = AsyncMock(
        side_effect=[READY_STATUS, {"publishing_phase": {"status": "complete", "publish_status": "published"}}]
    )
    with (
        patch("app.services.publishing.set_publish_attempt", AsyncMock()),
        patch("app.services.publishing.clear_publish_attempt", AsyncMock()),
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp and stamp[0]["platform_post_id"] == "v1"


async def test_unexpected_error_reports_plain_reason():
    leg, pool, _ = _one_video_leg()
    mocks = _meta_mocks()
    mocks["start_facebook_reel_upload"] = AsyncMock(side_effect=RuntimeError("internal 0x1f"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "Facebook Reel publishing failed unexpectedly. Try publishing again."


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


async def test_dispatch_publish_routes_active_reel_and_skips_feed_and_story():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _one_video_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_facebook_reel", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_facebook_story", AsyncMock()) as story,
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"facebook_page": "success"}
    assert pub.await_args.args[3] is leg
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
        patch("app.services.publishing._publish_facebook_reel", AsyncMock(return_value="processing")) as pub,
        patch("app.services.publishing._publish_facebook_story", AsyncMock()) as story,
        patch("app.services.publishing.meta_integration.publish_facebook_page_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "facebook_page")
    assert results == {"facebook_page": "processing"}
    pub.assert_awaited_once()
    story.assert_not_awaited()
    feed.assert_not_awaited()


async def test_an_active_story_still_routes_to_the_story_publisher():
    from app.services.publishing import dispatch_publish_for_platform

    story_leg = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="facebook_page", post_format=PostFormat.story,
        media_refs=[str(uuid.uuid4())], content={"caption": "", "slides": [{}]}, status=CampaignPostStatus.pending,
    )
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([story_leg]))),
        patch("app.services.publishing._publish_facebook_reel", AsyncMock()) as reel,
        patch("app.services.publishing._publish_facebook_story", AsyncMock(return_value="success")) as story,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "facebook_page")
    assert results == {"facebook_page": "success"}
    reel.assert_not_awaited()
    story.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, validation, selection, state
# ---------------------------------------------------------------------------

def test_reel_is_selectable_publishable_and_complete_video_story_is_not():
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM,
        is_format_publishable,
        is_single_video_format,
        media_post_subject,
        selection_media_types,
        takes_video,
        unpublishable_formats,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.reel in VALID_FORMATS_BY_PLATFORM["facebook_page"]
    assert is_format_publishable("facebook_page", "reel") is True
    assert unpublishable_formats("facebook_page") == []
    assert video_format_blocker("facebook_page", "reel") is None
    assert is_single_video_format("facebook_page", "reel")
    assert selection_media_types("facebook_page", "reel") == frozenset({"video"})
    assert media_post_subject("facebook_page", "reel") == "A Facebook Reel"
    # Story 29.7 owns the Facebook video Story: its entry is complete but a
    # Facebook Story still takes an image only.
    assert video_format_blocker("facebook_page", "story") is None
    assert not takes_video("facebook_page", "story")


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

    pool[0].meta = {**READY_META, "duration_seconds": 120.0, "width": 1920, "height": 1080}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["platform"] == "facebook_page" and violations[0]["post_format"] == "reel"
    message = " ".join(violations[0]["messages"])
    assert "Facebook Reels" in message and "1 minute 30 seconds" in message
    assert "9:16" in message
    assert "—" not in message and "--" not in message


async def test_review_state_shows_a_misfit_video():
    from app.routers.campaigns import post_format_file_messages

    leg, pool, _ = _one_video_leg()
    pool[0].meta = {**READY_META, "container": "mov"}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "facebook_page", leg)
    assert messages and "MP4" in " ".join(messages)


def test_validate_post_counts_one_video():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("facebook_page", "reel", {"caption": ""}, []) == ["A Facebook Reel needs exactly one video."]
    assert validate_post("facebook_page", "reel", {"caption": "#a " * 40}, ["a"]) == []


def test_post_format_state_for_reel_carries_video_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _, _ = _one_video_leg()
    state = build_post_format_state("facebook_page", available_formats("facebook_page"), leg)
    assert state.post_format == "reel"
    assert state.media_limits is None
    assert state.video_limits is not None and state.video_limits.complete is True
    assert state.video_limits.label == "Facebook Reels"
    assert "Up to 1 GB (the PersonnaPress limit)" in state.video_limits.summary
    assert "reel" in state.publishable_formats


def _route_mocks(leg, found):
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
    conn = SimpleNamespace(platform="facebook_page")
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
            campaign.id, "facebook_page", SetMediaSelectionRequest(**body), {"user_id": str(uuid.uuid4())}, db
        )


async def test_selection_put_accepts_one_ready_video_and_ignores_a_feed_choice():
    item_id = uuid.uuid4()
    leg = _reel_leg([], {"caption": "Keep me", "share_to_feed": True})
    state = await _put(leg, [_video(item_id)], {"items": [{"media_item_id": str(item_id)}], "share_to_feed": False})
    assert leg.media_refs == [str(item_id)]
    assert leg.content["caption"] == "Keep me"
    assert leg.content["share_to_feed"] is True
    assert state.post_format == "reel"


@pytest.mark.parametrize("kind, code", [("image", "MEDIA_NOT_VIDEO"), ("pending", "MEDIA_VIDEO_NOT_READY"), ("two", "MEDIA_COUNT_EXCEEDED")])
async def test_selection_put_refuses_images_pending_or_two_videos(kind, code):
    from fastapi import HTTPException

    a, b = uuid.uuid4(), uuid.uuid4()
    leg = _reel_leg([])
    if kind == "image":
        found, ids = [_video(a, media_type="image")], [a]
    elif kind == "pending":
        found, ids = [_video(a, meta={"status": "pending"})], [a]
    else:
        found, ids = [_video(a), _video(b)], [a, b]
    with pytest.raises(HTTPException) as exc:
        await _put(leg, found, {"items": [{"media_item_id": str(i)} for i in ids]})
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == code
    if kind == "two":
        assert exc.value.detail["error"]["message"] == "A Facebook Reel needs exactly one video."


async def test_switch_feed_to_reel_seeds_the_facebook_post_without_a_drafting_job():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest
    from tests.services.test_media_items_manager import _campaign as _mm_campaign, _cp, _owner

    user_id = uuid.uuid4()
    campaign = _mm_campaign()
    campaign.facebook_post = "Facebook voice text"
    image_id = uuid.uuid4()
    row = _cp("facebook_page", "reel", [str(image_id)], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch(
            "app.routers.campaigns.get_connections_for_client",
            AsyncMock(return_value=[SimpleNamespace(platform="facebook_page")]),
        ),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.get_media_items_by_ids", AsyncMock(return_value=[_video(image_id, media_type="image")])),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="facebook_page",
            body=SetPostFormatRequest(post_format="reel"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.media_refs == []
    assert row.content["caption"] == "Facebook voice text"
    assert resp.post_format == "reel"
    assert resp.validation.messages == ["A Facebook Reel needs exactly one video."]
    cj.assert_not_awaited()
