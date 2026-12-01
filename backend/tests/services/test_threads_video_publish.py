"""Tests for Story 29.10 (part 1): publish a Threads Video post.

Covers the thin Threads calls (token in the form body for POSTs, never the
URL; plain error mapping), the registered ``(threads, video)`` step and its
one-call status action, the PULL plan, the publisher end to end through the
real engine (repository writers and Threads calls mocked), routing in both
dispatcher chains, formats, validation at the gate and the format switch seed.
No live API calls.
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


def _resp(status=200, body=None, method="POST"):
    return httpx.Response(
        status, json=body if body is not None else {}, request=httpx.Request(method, "https://graph.threads.com")
    )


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
        _FakeClient.calls.append(("POST", url, data, kwargs.get("params")))
        return _FakeClient.response

    async def get(self, url, params=None, headers=None, **kwargs):
        _FakeClient.calls.append(("GET", url, None, params))
        return _FakeClient.response


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.response = _resp(200, {"id": "c1"})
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
VIDEO_URL = "https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4"


def _video(item_id, meta=None, media_type="video"):
    item = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=VIDEO_URL, media_type=media_type, position=0)
    item.id = item_id
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="threads",
        post_format=PostFormat.video,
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
    c.threads_post = "Threads text"
    c.x_post = "X text"
    return c


CREDS = {"threads_user_id": "th-1", "user_access_token": "secret-token"}


def _one_video_leg(**kwargs):
    item_id = uuid.uuid4()
    return _leg([str(item_id)], **kwargs), [_video(item_id)], item_id


# ---------------------------------------------------------------------------
# Thin Threads calls
# ---------------------------------------------------------------------------

async def test_create_video_container_sends_video_with_token_in_body_not_url(fake_http):
    from app.integrations import meta

    ref = await meta.create_threads_video_container("th-1", "tok", "https://cdn/v.mp4", "Hi")
    assert ref == "c1"
    method, url, data, params = fake_http.calls[0]
    assert method == "POST" and url.endswith("/th-1/threads")
    assert url.startswith("https://graph.threads.com/")
    assert data == {"media_type": "VIDEO", "video_url": "https://cdn/v.mp4", "text": "Hi", "access_token": "tok"}
    assert "tok" not in url and params is None

    await meta.create_threads_video_container("th-1", "tok", "https://cdn/v.mp4", "")
    assert "text" not in fake_http.calls[-1][2]


async def test_carousel_calls_build_items_and_parent(fake_http):
    from app.integrations import meta

    await meta.create_threads_carousel_item("th-1", "tok", media_type="VIDEO", media_url="https://cdn/v.mp4")
    assert fake_http.calls[-1][2] == {
        "media_type": "VIDEO", "is_carousel_item": "true", "video_url": "https://cdn/v.mp4", "access_token": "tok",
    }
    await meta.create_threads_carousel_item("th-1", "tok", media_type="IMAGE", media_url="https://cdn/i.png")
    assert fake_http.calls[-1][2]["image_url"] == "https://cdn/i.png"
    await meta.create_threads_carousel_container("th-1", "tok", ["a", "b"], "Hi")
    assert fake_http.calls[-1][2] == {"media_type": "CAROUSEL", "children": "a,b", "text": "Hi", "access_token": "tok"}
    with pytest.raises(ValueError):
        await meta.create_threads_carousel_item("th-1", "tok", media_type="TEXT", media_url="x")


async def test_status_and_publish_calls(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"status": "ERROR", "error_message": "bad codec"}, "GET")
    assert await meta.get_threads_container_status("c1", "tok") == ("ERROR", "bad codec")
    method, url, _, params = fake_http.calls[-1]
    assert method == "GET" and url.endswith("/c1") and params["fields"] == "status,error_message"

    fake_http.response = _resp(200, {"id": "m1"})
    assert await meta.publish_threads_container("th-1", "tok", "c1") == "m1"
    method, url, data, _ = fake_http.calls[-1]
    assert url.endswith("/th-1/threads_publish") and data == {"creation_id": "c1", "access_token": "tok"}

    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.publish_threads_container("th-1", "tok", "c1")


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (401, {"error": {"message": "x", "code": 190}}, "THREADS_EXPIRED_MESSAGE"),
        (400, {"error": {"message": "x", "code": 190}}, "THREADS_EXPIRED_MESSAGE"),
        (429, {"error": {"message": "x"}}, "THREADS_RATE_LIMIT_MESSAGE"),
        (400, {"error": {"message": "x", "code": 4}}, "THREADS_RATE_LIMIT_MESSAGE"),
        (403, {"error": {"message": "x", "code": 10}}, "THREADS_REFUSED_MESSAGE"),
        (400, {"error": {"message": "The video format is not supported"}}, "THREADS_UNSUPPORTED_MEDIA_MESSAGE"),
    ],
)
async def test_errors_map_to_plain_messages(fake_http, status, body, expected):
    from app.integrations import meta

    fake_http.response = _resp(status, body)
    with pytest.raises(meta.ThreadsRefusedError) as exc:
        await meta.create_threads_video_container("th-1", "tok", "https://cdn/v.mp4", "")
    assert exc.value.message == getattr(meta, expected)
    assert "tok" not in exc.value.message


async def test_other_errors_keep_threads_message(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "Something else"}})
    with pytest.raises(PlatformError) as exc:
        await meta.create_threads_video_container("th-1", "tok", "https://cdn/v.mp4", "")
    assert not isinstance(exc.value, meta.ThreadsRefusedError)
    assert exc.value.message == "Something else"


def test_threads_messages_are_plain():
    from app.integrations import meta
    from app.services.publish_dispatch import _THREADS_FAILED_STATUS_MESSAGES

    for message in [
        meta.THREADS_EXPIRED_MESSAGE, meta.THREADS_REFUSED_MESSAGE, meta.THREADS_RATE_LIMIT_MESSAGE,
        meta.THREADS_UNSUPPORTED_MEDIA_MESSAGE, *_THREADS_FAILED_STATUS_MESSAGES.values(),
    ]:
        assert "—" not in message and "--" not in message and "!" not in message


# ---------------------------------------------------------------------------
# Registered step
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch as pd

    step = pd.resolve_step("threads", PostFormat.video)
    assert step is pd.threads_video_step
    assert pd.resolve_reconcile("threads", PostFormat.video) is not None
    with (
        patch("app.integrations.meta.create_threads_video_container", AsyncMock(return_value="c1")) as create,
        patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("FINISHED", ""))),
        patch("app.integrations.meta.publish_threads_container", AsyncMock(return_value="m1")),
    ):
        res = await step(action="container", access_token="t", threads_user_id="th", video_url="u", text="c")
        assert res.ref == "c1"
        create.assert_awaited_once_with("th", "t", "u", "c")
        ready = await step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
        assert ready.extra["processing"] == "ready"
        assert (await step(action="publish", access_token="t", threads_user_id="th", creation_id="c1")).ref == "m1"
    for kwargs in ({"action": "bogus"}, {"action": "container"}, {"action": "status"}, {"action": "publish"}):
        with pytest.raises(ValueError):
            await step(access_token="t", threads_user_id="th", **kwargs)


@pytest.mark.parametrize("status", ["IN_PROGRESS", "", "NEW_STATE"])
async def test_status_pending(status):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=(status, ""))):
        res = await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert is_processing_pending(res)


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED", "PUBLISHED"])
async def test_status_failure_is_plain(status):
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=(status, ""))):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert exc.value.container_status == status
    assert "Threads" in exc.value.message and status not in exc.value.message


async def test_error_detail_is_appended_only_when_clean():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("ERROR", "Video is too long."))):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert exc.value.message.endswith("Threads said: Video is too long.")
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("ERROR", "see https://x"))):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert "http" not in exc.value.message


@pytest.mark.parametrize(
    "error", [PlatformError("threads", 503, "down"), PlatformError("threads", 429, "slow"), httpx.ReadTimeout("t")]
)
async def test_temporary_status_read_failure_keeps_waiting(error):
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(side_effect=error)):
        res = await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert is_processing_pending(res)


async def test_reconcile_settles_only_on_finished():
    from app.services import publish_dispatch as pd

    reconcile = pd.resolve_reconcile("threads", PostFormat.video)
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("FINISHED", ""))):
        assert await reconcile(action="publish", access_token="t", creation_id="c1") is not None
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("PUBLISHED", ""))):
        assert await reconcile(action="publish", access_token="t", creation_id="c1") is None
    assert await reconcile(action="container", access_token="t") is None


# ---------------------------------------------------------------------------
# Plan and policy
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_threads_video_step_calls

    kwargs = dict(access_token="secret-token", threads_user_id="th-1", media_id="m", video_url="https://cdn/v.mp4", text="Hi")
    kwargs.update(overrides)
    return build_threads_video_step_calls(**kwargs)


def test_plan_follows_the_pull_recipe():
    container, ready, publish = _plan()
    assert container["kwargs"]["action"] == "container" and container["kwargs"]["text"] == "Hi"
    assert ready["processing_wait"] is True and ready["refs_from"] == {"creation_id": container["name"]}
    assert publish["non_idempotent"] is True and not publish.get("processing_wait")
    assert publish["name"].startswith("th_video_publish_")
    for call in (container, ready, publish):
        assert "secret-token" not in call["name"]


def test_fingerprint_covers_account_video_and_text():
    base = _plan()[0]["name"]
    for change in ({"threads_user_id": "th-2"}, {"media_id": "n"}, {"video_url": "https://cdn/w.mp4"}, {"text": "Other"}):
        assert _plan(**change)[0]["name"] != base
    assert _plan(access_token="other")[0]["name"] == base


def test_wait_policy_comes_from_the_constraint_map_with_a_30_second_first_check():
    from app.services.video_constraints import video_constraints
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("threads", "video")
    entry = video_constraints("threads", "video")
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
        return self.leg if (platform, post_format) == ("threads", fmt) else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _mocks(container="cont-1", status="FINISHED"):
    return {
        "create_threads_video_container": AsyncMock(return_value=container),
        "get_threads_container_status": AsyncMock(return_value=(status, "")),
        "publish_threads_container": AsyncMock(return_value="media-1"),
        "fetch_threads_permalink": AsyncMock(return_value="https://www.threads.com/@acme/post/abc"),
        "publish_threads_post": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, *, first_check_now=True):
    """Run the publisher. By default the 30 s first-check delay is zeroed so the
    whole plan runs in one call; ``first_check_now=False`` keeps the real policy."""
    from app.services import video_publish
    from app.services.publishing import _publish_threads_video

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        if first_check_now:
            stack.enter_context(
                patch.dict(video_publish._PLATFORM_WAIT_OVERRIDES, {"threads": {"initial_delay_seconds": 0}})
            )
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
        result = await _publish_threads_video(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


async def test_happy_path_creates_container_waits_publishes_and_captures(caplog):
    leg, pool, _ = _one_video_leg()
    mocks = _mocks()
    with caplog.at_level("DEBUG"):
        result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["create_threads_video_container"].assert_awaited_once_with("th-1", "secret-token", VIDEO_URL, "Watch this")
    mocks["get_threads_container_status"].assert_awaited_once_with("cont-1", "secret-token")
    mocks["publish_threads_container"].assert_awaited_once_with("th-1", "secret-token", "cont-1")
    mocks["publish_threads_post"].assert_not_awaited()
    assert [r["ref"] for r in repo.progress_writes[-1]] == ["cont-1", "cont-1", "media-1"]
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "media-1"
    assert stamp[0]["permalink"] == "https://www.threads.com/@acme/post/abc"
    assert stamp[0]["post_format"] == "video"
    assert repo.failures == []
    assert all("secret-token" not in r.getMessage() for r in caplog.records)


async def test_first_run_creates_the_container_and_waits_30_seconds_before_checking():
    leg, pool, _ = _one_video_leg()
    mocks = _mocks()
    with patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")) as halted:
        result, repo = await _run(leg, pool, mocks, first_check_now=False)
    assert result == "processing"
    halted.assert_awaited_once()
    mocks["create_threads_video_container"].assert_awaited_once()
    mocks["get_threads_container_status"].assert_not_awaited()
    mocks["publish_threads_container"].assert_not_awaited()
    assert repo.failures == []


async def test_still_processing_hands_off_to_a_continuation():
    leg, pool, _ = _one_video_leg()
    mocks = _mocks(status="IN_PROGRESS")
    with (
        patch("app.services.video_publish.sleep", AsyncMock()),
        patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")) as halted,
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "processing"
    halted.assert_awaited_once()
    mocks["publish_threads_container"].assert_not_awaited()
    assert repo.failures == []


async def test_container_error_drops_dead_container_and_retry_rebuilds():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _mocks(status="ERROR"))
    assert result.startswith("Threads could not process the video")
    assert repo.failures[-1]["reason"] == result
    assert leg.meta["publish_progress"] == []
    retry = _mocks(container="cont-2")
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["publish_threads_container"].assert_awaited_once_with("th-1", "secret-token", "cont-2")


async def test_processing_timeout_fails_plainly():
    from app.services.video_publish import ProcessingTimeoutError

    leg, pool, _ = _one_video_leg()
    mocks = _mocks()
    mocks["get_threads_container_status"] = AsyncMock(side_effect=ProcessingTimeoutError("threads"))
    result, _ = await _run(leg, pool, mocks)
    assert "did not finish processing the video in time" in result
    mocks["publish_threads_container"].assert_not_awaited()


@pytest.mark.parametrize(
    "error, expected",
    [
        ("expired", "THREADS_EXPIRED_MESSAGE"),
        (PlatformError("threads", 401, "Invalid OAuth"), "THREADS_EXPIRED_MESSAGE"),
        (PlatformError("threads", 403, "nope"), "THREADS_REFUSED_MESSAGE"),
        (PlatformError("threads", 429, "slow"), "THREADS_RATE_LIMIT_MESSAGE"),
    ],
)
async def test_platform_errors_are_plain(error, expected):
    from app.integrations import meta

    if error == "expired":
        error = meta.ThreadsRefusedError(401, meta.THREADS_EXPIRED_MESSAGE)
    leg, pool, _ = _one_video_leg()
    mocks = _mocks()
    mocks["create_threads_video_container"] = AsyncMock(side_effect=error)
    result, _ = await _run(leg, pool, mocks)
    assert result == getattr(meta, expected)


async def test_server_error_transport_and_unexpected_are_plain():
    leg, pool, _ = _one_video_leg()
    mocks = _mocks()
    mocks["create_threads_video_container"] = AsyncMock(side_effect=PlatformError("threads", 500, "boom"))
    assert (await _run(leg, pool, mocks))[0] == "Threads could not take this post right now. Try publishing again."
    mocks["create_threads_video_container"] = AsyncMock(side_effect=httpx.ConnectError("x"))
    assert (await _run(leg, pool, mocks))[0] == "PersonnaPress could not reach Threads. Try publishing again."
    mocks["create_threads_video_container"] = AsyncMock(side_effect=RuntimeError("internal secret-token"))
    assert (await _run(leg, pool, mocks))[0] == "Threads video publishing failed unexpectedly. Try publishing again."


async def test_retry_after_publish_failure_reuses_container():
    leg, pool, _ = _one_video_leg()
    failing = _mocks()
    failing["publish_threads_container"] = AsyncMock(side_effect=PlatformError("threads", 400, "temporary"))
    result, repo = await _run(leg, pool, failing)
    assert result == "Threads returned 400: temporary"
    retry = _mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_threads_video_container"].assert_not_awaited()


async def test_recorded_publish_is_stamped_never_reposted():
    leg, pool, _ = _one_video_leg(
        meta={"publish_progress": [{"step": "th_video_publish_oldplan", "ref": "media-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_threads_video_container"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "media-0"


async def test_stale_container_is_rebuilt():
    leg, pool, _ = _one_video_leg()
    failing = _mocks()
    failing["publish_threads_container"] = AsyncMock(side_effect=PlatformError("threads", 400, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _mocks(container="cont-2")
    assert (await _run(leg, pool, retry))[0] == "success"
    retry["create_threads_video_container"].assert_awaited_once()


async def test_published_leg_and_gone_row():
    leg = _leg([], status=CampaignPostStatus.published)
    mocks = _mocks()
    assert (await _run(leg, [], mocks))[0] == "already_published"
    leg2, pool, _ = _one_video_leg()
    repo = _Repo(_leg([]))
    repo.leg.post_format = PostFormat.feed
    result, _ = await _run(leg2, pool, mocks, repo=repo)
    assert result == "This Threads post is no longer a Video post. Review it and publish again."
    for mock in mocks.values():
        mock.assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_video_count_fails_before_any_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    mocks = _mocks()
    result, _ = await _run(_leg([str(i) for i in ids]), [_video(i) for i in ids], mocks)
    assert result == "A Threads Video post needs exactly one video."
    mocks["create_threads_video_container"].assert_not_awaited()


async def test_missing_image_or_unready_item_fails_plainly():
    leg, pool, _ = _one_video_leg()
    assert (await _run(leg, [], _mocks()))[0].startswith("The video in this Threads post is no longer available")
    pool[0].media_type = "image"
    assert (await _run(leg, pool, _mocks()))[0] == "A Threads Video post needs a video. Choose one of the campaign's videos."
    pool[0].media_type = "video"
    pool[0].meta = {"status": "pending"}
    assert (await _run(leg, pool, _mocks()))[0].startswith("The video for this Threads post is not ready yet")


async def test_text_over_limit_blocks_publish():
    leg, pool, _ = _one_video_leg(content={"caption": "a" * 501, "share_to_feed": True})
    mocks = _mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "over the 500 character limit" in result
    mocks["create_threads_video_container"].assert_not_awaited()


async def test_missing_connection_details_fail_before_any_call():
    from app.services.publishing import _publish_threads_video

    leg, pool, _ = _one_video_leg()
    repo = _Repo(leg)
    with ExitStack() as stack:
        stack.enter_context(patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)))
        stack.enter_context(patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)))
        stack.enter_context(patch("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)))
        create = stack.enter_context(patch("app.integrations.meta.create_threads_video_container", AsyncMock()))
        result = await _publish_threads_video(AsyncMock(), _campaign(), {"user_access_token": "t"}, leg)
    assert result.startswith("The Threads connection is missing details")
    create.assert_not_awaited()


async def test_publisher_does_not_revalidate_video_fit_at_fire_time():
    leg, pool, _ = _one_video_leg()
    pool[0].meta = {**READY_META, "duration_seconds": 2000.0}
    assert (await _run(leg, pool, _mocks()))[0] == "success"


# ---------------------------------------------------------------------------
# Dispatcher routing
# ---------------------------------------------------------------------------

def _conn():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "threads"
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


async def test_dispatch_publish_routes_active_threads_video_first():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _one_video_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_threads_video", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock()) as text_post,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"threads": "success"}
    assert pub.await_args.args[3] is leg
    text_post.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_threads_video():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _one_video_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_threads_video", AsyncMock(return_value="processing")) as pub,
        patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock()) as text_post,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "threads")
    assert results == {"threads": "processing"}
    pub.assert_awaited_once()
    text_post.assert_not_awaited()


async def test_feed_leg_still_posts_text():
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _campaign()
    feed = CampaignPost(campaign_id=campaign.id, client_id=campaign.client_id, platform="threads", post_format=PostFormat.feed)
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([feed]))),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_threads_video", AsyncMock()) as pub,
        patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock(return_value="p1")) as text_post,
        patch("app.services.publishing._capture_meta_post", AsyncMock()),
    ):
        await dispatch_publish_for_platform(AsyncMock(), campaign.id, "threads")
    pub.assert_not_awaited()
    text_post.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, validation, state, format switch
# ---------------------------------------------------------------------------

def test_threads_video_is_selectable_publishable_and_complete():
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM,
        is_format_publishable,
        is_single_video_format,
        media_post_subject,
        selection_media_types,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.video in VALID_FORMATS_BY_PLATFORM["threads"]
    assert is_format_publishable("threads", "video") is True
    assert video_format_blocker("threads", "video") is None
    assert is_single_video_format("threads", "video")
    assert selection_media_types("threads", "video") == frozenset({"video"})
    assert media_post_subject("threads", "video") == "A Threads Video post"


def _gate_db(pool):
    return patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool))


async def test_publish_gate_accepts_a_fitting_video_and_blocks_a_bad_one():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    good, pool, _ = _one_video_leg()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    pool[0].meta = {**READY_META, "duration_seconds": 400.0}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[good])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["post_format"] == "video"
    message = " ".join(violations[0]["messages"])
    assert "Threads" in message and "5 minutes" in message
    assert "—" not in message and "--" not in message


def test_validate_post_counts_one_video_and_the_text_limit():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("threads", "video", {"caption": ""}, []) == ["A Threads Video post needs exactly one video."]
    assert validate_post("threads", "video", {"caption": "ok"}, ["a"]) == []
    assert validate_post("threads", "video", {"caption": "a" * 501}, ["a"]) == ["The caption is over the 500 character limit."]


def test_post_format_state_carries_video_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _, _ = _one_video_leg()
    state = build_post_format_state("threads", available_formats("threads"), leg)
    assert state.post_format == "video"
    assert state.media_limits is None
    assert state.video_limits is not None and state.video_limits.complete is True
    assert "video" in state.publishable_formats


async def test_switch_feed_to_video_seeds_the_threads_post():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest
    from tests.services.test_media_items_manager import _campaign as _mm_campaign, _cp, _owner

    user_id = uuid.uuid4()
    campaign = _mm_campaign()
    campaign.threads_post = "Threads voice"
    row = _cp("threads", "video", [], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="threads")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="threads", body=SetPostFormatRequest(post_format="video"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.content["caption"] == "Threads voice"
    assert resp.post_format == "video"
    assert resp.validation.messages == ["A Threads Video post needs exactly one video."]
    cj.assert_not_awaited()


# ---------------------------------------------------------------------------
# Review follow-ups (Story 29.10)
# ---------------------------------------------------------------------------

async def test_parameter_errors_are_not_reported_as_unsupported_media(fake_http):
    from app.integrations import meta

    for text in ("Invalid parameter url", "Invalid media id / creation_id", "The format of the request is wrong"):
        fake_http.response = _resp(400, {"error": {"message": text}})
        with pytest.raises(PlatformError) as exc:
            await meta.publish_threads_container("th-1", "tok", "c1")
        assert not isinstance(exc.value, meta.ThreadsRefusedError), text
        assert exc.value.message == text


async def test_unreadable_or_linked_error_bodies_are_replaced(fake_http):
    from app.integrations import meta

    fake_http.response = httpx.Response(502, text="<html>Bad gateway</html>", request=httpx.Request("POST", "https://g"))
    with pytest.raises(PlatformError) as exc:
        await meta.publish_threads_container("th-1", "tok", "c1")
    assert exc.value.message == meta.THREADS_GENERIC_ERROR_MESSAGE
    fake_http.response = _resp(400, {"error": {"message": "See https://developers.facebook.com/x"}})
    with pytest.raises(PlatformError) as exc:
        await meta.publish_threads_container("th-1", "tok", "c1")
    assert "http" not in exc.value.message


async def test_throttle_codes_keep_their_http_status(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "x", "code": 4}})
    with pytest.raises(meta.ThreadsRefusedError) as exc:
        await meta.publish_threads_container("th-1", "tok", "c1")
    assert exc.value.status_code == 400
    assert exc.value.message == meta.THREADS_RATE_LIMIT_MESSAGE


@pytest.mark.parametrize("status_code", [400, 404, 410])
async def test_a_gone_container_fails_instead_of_waiting(status_code):
    from app.services import publish_dispatch as pd

    error = PlatformError("threads", status_code, "x")
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(side_effect=error)):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")
    assert exc.value.container_status == "GONE"


async def test_an_expired_token_on_the_status_read_is_not_a_wait():
    from app.integrations import meta
    from app.services import publish_dispatch as pd

    error = meta.ThreadsRefusedError(401, meta.THREADS_EXPIRED_MESSAGE)
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(side_effect=error)):
        with pytest.raises(meta.ThreadsRefusedError):
            await pd.threads_video_step(action="status", access_token="t", threads_user_id="th", creation_id="c1")


async def test_published_status_fails_plainly_and_drops_the_container():
    leg, pool, _ = _one_video_leg()
    result, repo = await _run(leg, pool, _mocks(status="PUBLISHED"))
    assert result.startswith("This Threads post was already published")
    assert leg.meta["publish_progress"] == []


async def test_reconcile_read_failure_logs_no_url_or_token(caplog):
    from app.services import publish_dispatch as pd

    reconcile = pd.resolve_reconcile("threads", PostFormat.video)
    boom = httpx.ConnectError("failed https://graph.threads.com/c1?access_token=secret-token")
    with caplog.at_level("DEBUG"), patch("app.integrations.meta.get_threads_container_status", AsyncMock(side_effect=boom)):
        assert await reconcile(action="publish", access_token="secret-token", creation_id="c1") is None
    for record in caplog.records:
        assert "secret-token" not in record.getMessage() and record.exc_info is None
