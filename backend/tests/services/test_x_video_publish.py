"""Tests for Story 29.8: publish an X Video (the first PUSH format).

Covers the thin X v2 media calls for video (initialize, append one segment,
finalize, STATUS) against a fake HTTP client, the processing classification,
the registered ``(x, video)`` step, the plan, the full plan through the real
engine on the 29.3 fake clock and in-memory leg (interrupted and resumed
upload, the upload time budget, finalize with and without processing_info,
rescheduled polls honouring check_after_secs, processing failure, timeout,
definite and unknown post outcomes, missing scope, expired media rebuild), the
publisher, routing in both dispatcher chains, selection, the format switch
seed and the video fit gate. No live API calls.
"""
import json
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat
from tests.services.fake_video_platform import FakeClock, FakeFile, LegStore, publish_once

TOKEN = "SECRET-X-TOKEN-123"
VIDEO_URL = "https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4"
CREDS = {"access_token": TOKEN, "handle": "brand"}

READY_META = {
    "status": "ready",
    "storage_bucket": "campaign-videos",
    "storage_path": "campaign-videos/c/v.mp4",
    "byte_size": 10,
    "duration_seconds": 30.0,
    "width": 1280,
    "height": 720,
    "container": "mp4",
    "video_codec": "h264",
    "audio_codec": "aac",
    "frame_rate": 30.0,
    "has_audio": True,
}


# ---------------------------------------------------------------------------
# Thin X calls against a fake HTTP client
# ---------------------------------------------------------------------------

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

    async def post(self, url, headers=None, json=None, data=None, files=None, **kwargs):
        _FakeClient.calls.append({"method": "POST", "url": url, "headers": headers, "json": json, "data": data, "files": files})
        return _FakeClient.response

    async def get(self, url, headers=None, params=None, **kwargs):
        _FakeClient.calls.append({"method": "GET", "url": url, "headers": headers, "params": params})
        return _FakeClient.response


@pytest.fixture
def fake_http():
    _FakeClient.calls = []
    _FakeClient.response = _resp(200, {"data": {"id": "m1"}})
    with patch("app.integrations.twitter.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


async def test_initialize_requests_a_tweet_video_upload(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(200, {"data": {"id": "123", "media_key": "7_123", "expires_after_secs": 86400}})
    out = await twitter.initialize_video_upload(TOKEN, 10_000, "video/mp4")
    assert out == {"media_id": "123", "expires_after_secs": 86400}
    call = fake_http.calls[0]
    assert call["url"] == "https://api.x.com/2/media/upload/initialize"
    assert call["json"] == {"media_type": "video/mp4", "total_bytes": 10_000, "media_category": "tweet_video"}
    assert call["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert TOKEN not in call["url"]


async def test_initialize_without_id_raises(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(200, {"data": {}})
    with pytest.raises(PlatformError):
        await twitter.initialize_video_upload(TOKEN, 10, "video/mp4")


async def test_append_sends_one_indexed_multipart_segment(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(200, {"data": {"expires_at": 1}})
    await twitter.append_video_segment(TOKEN, "123", 4, b"abcd")
    call = fake_http.calls[0]
    assert call["url"] == "https://api.x.com/2/media/upload/123/append"
    assert call["data"] == {"segment_index": "4"}
    assert call["files"]["media"][1] == b"abcd"
    assert call["headers"] == {"Authorization": f"Bearer {TOKEN}"}


async def test_append_refusal_raises_with_x_detail(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(400, {"title": "Invalid Request", "detail": "segment too large"})
    with pytest.raises(PlatformError) as exc:
        await twitter.append_video_segment(TOKEN, "123", 0, b"a")
    assert exc.value.status_code == 400 and exc.value.message == "segment too large"


async def test_finalize_returns_processing_info_or_none(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(200, {"data": {"id": "123", "processing_info": {"state": "pending", "check_after_secs": 5}}})
    out = await twitter.finalize_video_upload(TOKEN, "123")
    assert out == {"media_id": "123", "processing_info": {"state": "pending", "check_after_secs": 5}}
    assert fake_http.calls[0]["url"] == "https://api.x.com/2/media/upload/123/finalize"

    fake_http.response = _resp(200, {"data": {"id": "123", "size": 10}})
    assert (await twitter.finalize_video_upload(TOKEN, "123"))["processing_info"] is None


async def test_status_reads_processing_info_with_the_status_command(fake_http):
    from app.integrations import twitter

    info = {"state": "in_progress", "check_after_secs": 10, "progress_percent": 40}
    fake_http.response = _resp(200, {"data": {"id": "123", "processing_info": info}}, method="GET")
    assert await twitter.get_video_upload_status(TOKEN, "123") == info
    call = fake_http.calls[0]
    assert call["method"] == "GET" and call["url"] == "https://api.x.com/2/media/upload"
    assert call["params"] == {"command": "STATUS", "media_id": "123"}


@pytest.mark.parametrize("call", ["initialize", "append", "finalize", "status"])
async def test_media_403_is_the_plain_reconnect_message(fake_http, call):
    from app.integrations import twitter

    fake_http.response = _resp(403, {"title": "Forbidden", "detail": "missing scope media.write"})
    with pytest.raises(twitter.XMediaScopeError) as exc:
        if call == "initialize":
            await twitter.initialize_video_upload(TOKEN, 10, "video/mp4")
        elif call == "append":
            await twitter.append_video_segment(TOKEN, "1", 0, b"a")
        elif call == "finalize":
            await twitter.finalize_video_upload(TOKEN, "1")
        else:
            await twitter.get_video_upload_status(TOKEN, "1")
    assert exc.value.status_code == 403
    assert exc.value.message == twitter.X_MEDIA_SCOPE_MESSAGE
    assert "Reconnect X" in exc.value.message
    assert "media.write" in exc.value.detail


async def test_image_upload_contract_is_unchanged(fake_http):
    """28.4's image flow keeps its own category and 1 MB segments."""
    from app.integrations import twitter

    await twitter.upload_media(TOKEN, b"x" * 10, "image/png")
    assert fake_http.calls[0]["json"]["media_category"] == "tweet_image"
    assert [c["url"].rsplit("/", 1)[-1] for c in fake_http.calls] == ["initialize", "append", "finalize"]


# ---------------------------------------------------------------------------
# Classification and status
# ---------------------------------------------------------------------------

def test_classification_maps_x_states():
    from app.services import video_publish as vp
    from app.services.publish_dispatch import XVideoProcessingError, classify_x_video_processing

    assert not vp.is_processing_pending(classify_x_video_processing("m", None))
    assert not vp.is_processing_pending(classify_x_video_processing("m", {"state": "succeeded"}))
    pending = classify_x_video_processing("m", {"state": "in_progress", "check_after_secs": 12, "progress_percent": 55})
    assert vp.is_processing_pending(pending)
    assert pending.extra["retry_after_seconds"] == 12.0 and pending.extra["percent"] == 55
    with pytest.raises(XVideoProcessingError) as exc:
        classify_x_video_processing("m", {"state": "failed", "error": {"code": 1, "name": "InvalidMedia", "message": "Unsupported codec"}})
    assert "X could not process this video" in exc.value.message and "Unsupported codec" in exc.value.message
    assert exc.value.media_dead is True


@pytest.mark.parametrize("error", [PlatformError("X", 503, "busy"), PlatformError("X", 429, "slow"), httpx.ReadTimeout("t")])
async def test_temporary_status_failure_keeps_waiting(error):
    from app.services import video_publish as vp
    from app.services.publish_dispatch import x_video_status

    with patch("app.integrations.twitter.get_video_upload_status", AsyncMock(side_effect=error)):
        assert vp.is_processing_pending(await x_video_status("m", TOKEN))


async def test_status_404_means_the_media_expired():
    from app.services.publish_dispatch import X_VIDEO_MEDIA_EXPIRED, XVideoProcessingError, x_video_status

    with patch("app.integrations.twitter.get_video_upload_status", AsyncMock(side_effect=PlatformError("X", 404, "Not Found"))):
        with pytest.raises(XVideoProcessingError) as exc:
            await x_video_status("m", TOKEN)
    assert exc.value.message == X_VIDEO_MEDIA_EXPIRED


def test_step_is_registered():
    from app.services.publish_dispatch import resolve_step, x_video_step

    assert resolve_step("x", PostFormat.video) is x_video_step


async def test_ready_without_processing_mark_makes_no_call():
    from app.services import video_publish as vp
    from app.services.publish_dispatch import x_video_step

    status = AsyncMock()
    with patch("app.integrations.twitter.get_video_upload_status", status):
        result = await x_video_step(action="status", access_token=TOKEN, media_id="m", finalized="m")
    assert not vp.is_processing_pending(result)
    status.assert_not_awaited()


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_x_video_step_calls

    kwargs = dict(
        access_token=TOKEN, account="brand", media_item_id="item-1", bucket="campaign-videos",
        path="campaign-videos/c/v.mp4", total_bytes=10, media_type="video/mp4", text="Watch this",
    )
    kwargs.update(overrides)
    return build_x_video_step_calls(**kwargs)


def test_plan_follows_the_push_recipe():
    from app.services.video_constraints import X_VIDEO_SEGMENT_BYTES

    plan = _plan()
    actions = [p["kwargs"]["action"] for p in plan]
    assert actions == ["init", "upload", "finalize", "status", "post"]
    names = [p["name"] for p in plan]
    assert all(n.startswith("x_video_") for n in names) and names[-1].startswith("x_video_post_")
    upload = plan[1]
    assert upload["chunked_upload"] is True and upload["refs_from"] == {"media_id": names[0]}
    assert upload["kwargs"]["chunk_size"] == X_VIDEO_SEGMENT_BYTES
    assert plan[3]["processing_wait"] is True and plan[3]["refs_from"] == {"media_id": names[0], "finalized": names[2]}
    assert plan[4]["non_idempotent"] is True and plan[4]["kwargs"]["text"] == "Watch this"
    assert sum(1 for p in plan if p.get("non_idempotent")) == 1
    assert TOKEN not in json.dumps(names)


def test_segment_size_is_within_x_documented_maximum():
    from app.services.video_constraints import X_VIDEO_SEGMENT_BYTES

    assert 0 < X_VIDEO_SEGMENT_BYTES <= 5_000_000


def test_fingerprint_covers_account_video_and_text():
    base = _plan()[-1]["name"]
    assert _plan()[-1]["name"] == base
    for change in ({"account": "other"}, {"media_item_id": "item-2"}, {"path": "p2"}, {"total_bytes": 11}, {"text": "New"}):
        assert _plan(**change)[-1]["name"] != base


def test_a_text_edit_keeps_the_upload_steps():
    """Editing the post text after a failed post must not upload the video again."""
    before, after = _plan(), _plan(text="Fixed typo")
    assert [p["name"] for p in before[:4]] == [p["name"] for p in after[:4]]
    assert before[-1]["name"] != after[-1]["name"]


def test_wait_policy_is_the_x_override():
    from app.services.video_publish import processing_wait_policy

    policy = processing_wait_policy("x", "video")
    assert policy.poll_interval_seconds == 10 and policy.max_wait_seconds == 30 * 60


def test_stale_upload_is_rebuilt_but_a_post_is_kept():
    from app.services.publishing import prune_x_video_progress

    plan = _plan()
    names = {p["name"] for p in plan}
    now = datetime(2026, 11, 30, 12, 0)
    fresh = [{"step": plan[0]["name"], "ref": "m1", "done_at": (now - timedelta(hours=1)).isoformat()}]
    assert prune_x_video_progress(fresh, names, now) == fresh
    old = [{"step": plan[0]["name"], "ref": "m1", "done_at": (now - timedelta(hours=23, minutes=1)).isoformat()}]
    assert prune_x_video_progress(old, names, now) == []
    posted = old + [{"step": plan[-1]["name"], "ref": "t1", "done_at": old[0]["done_at"]}]
    assert prune_x_video_progress(posted, names, now) == posted


# ---------------------------------------------------------------------------
# Full plan through the real engine (29.3 fake clock and in-memory leg)
# ---------------------------------------------------------------------------

class FakeX:
    """X's side of the upload: segments received, STATUS answers, posts."""

    def __init__(self, clock, *, finalize_info=None, statuses=None, append_fail_at=None, append_seconds=0.0,
                 post_errors=None, init_error=None):
        self.clock = clock
        self.finalize_info = finalize_info
        self.statuses = list(statuses or [])
        self.append_fail_at = append_fail_at
        self.append_seconds = append_seconds
        self.post_errors = list(post_errors or [])
        self.init_error = init_error
        self.inits = 0
        self.appends: list[tuple[str, int, bytes]] = []
        self.status_times: list[float] = []
        self.posts: list[tuple[str, list]] = []

    async def initialize(self, token, total_bytes, media_type):
        assert token == TOKEN
        if self.init_error is not None:
            raise self.init_error
        self.inits += 1
        return {"media_id": f"m{self.inits}", "expires_after_secs": 86400}

    async def append(self, token, media_id, index, data):
        if self.append_fail_at == index:
            self.append_fail_at = None
            raise httpx.ConnectError("dropped")
        self.clock.advance(self.append_seconds)
        self.appends.append((media_id, index, bytes(data)))

    async def finalize(self, token, media_id):
        return {"media_id": media_id, "processing_info": self.finalize_info}

    async def status(self, token, media_id):
        self.status_times.append(self.clock.now)
        if len(self.statuses) > 1:
            return self.statuses.pop(0)
        return self.statuses[0]

    async def post(self, token, text, media_ids):
        if self.post_errors:
            raise self.post_errors.pop(0)
        self.posts.append((text, list(media_ids)))
        return f"t{len(self.posts)}"

    def patches(self, file):
        t = "app.integrations.twitter"
        return [
            patch(f"{t}.initialize_video_upload", AsyncMock(side_effect=self.initialize)),
            patch(f"{t}.append_video_segment", AsyncMock(side_effect=self.append)),
            patch(f"{t}.finalize_video_upload", AsyncMock(side_effect=self.finalize)),
            patch(f"{t}.get_video_upload_status", AsyncMock(side_effect=self.status)),
            patch(f"{t}.create_tweet_with_media_ids", AsyncMock(side_effect=self.post)),
            patch("app.services.video_publish._default_read_range", lambda: file.read_range),
            patch("app.services.video_constraints.X_VIDEO_SEGMENT_BYTES", 4),
        ]


class Engine:
    def __init__(self, **x):
        self.clock = FakeClock()
        self.store = LegStore(self.clock, "x")
        self.file = FakeFile(size=10)
        self.x = FakeX(self.clock, **x)
        self._stack = ExitStack()

    def __enter__(self):
        for p in self.clock.patches() + self.store.patches() + self.x.patches(self.file):
            self._stack.enter_context(p)
        self.plan = _plan()
        return self

    def __exit__(self, *exc):
        self._stack.close()
        return False

    async def run(self):
        return await publish_once(self.store, self.plan)

    async def run_until_settled(self, max_runs=200):
        results = []
        for _ in range(max_runs):
            result = await self.run()
            results.append(result)
            if result != "processing":
                return results
            cont = self.store.meta["publish_continuation"]
            self.clock.advance(max(0.0, cont["next_run_at"] - self.clock.now))
        raise AssertionError("did not settle")

    def segments(self):
        return [index for _, index, _ in self.x.appends]


async def test_engine_happy_path_without_processing_info_posts_once():
    with Engine() as e:
        assert await e.run() == "success"
    assert e.x.inits == 1
    assert e.segments() == [0, 1, 2]
    assert b"".join(data for _, _, data in e.x.appends) == e.file.data()
    assert e.x.status_times == []  # finalize gave no processing_info: no STATUS call
    assert e.x.posts == [("Watch this", ["m1"])]
    assert e.store.leg["status"] == "published" and e.store.leg["platform_post_id"] == "t1"
    assert "publish_checkpoint" not in e.store.meta and "publish_continuation" not in e.store.meta
    # The worker held at most one segment per read.
    assert all(length <= 4 for _, length in e.file.reads)
    assert TOKEN not in json.dumps(e.store.meta)


async def test_interrupted_upload_resumes_from_the_checkpoint_without_resending():
    with Engine(append_fail_at=1) as e:
        first = await e.run()
        assert first != "success" and e.store.leg["status"] == "failed"
        checkpoint = e.store.meta["publish_checkpoint"]
        assert checkpoint["next_index"] == 1 and checkpoint["upload_ref"] == "m1"
        assert e.segments() == [0]
        assert await e.run() == "success"
    assert e.x.inits == 1  # the same media id: the init record is reused
    assert e.segments() == [0, 1, 2]  # segment 0 was never sent again
    assert e.x.posts == [("Watch this", ["m1"])]


async def test_upload_past_the_time_budget_continues_in_a_later_run():
    from app.services import video_publish as vp

    with Engine(append_seconds=vp.UPLOAD_STEP_BUDGET_SECONDS / 2 + 1) as e:
        first = await e.run()
        assert first == "processing"
        assert e.store.meta["publish_continuation"]["kind"] == "uploading"
        assert e.segments() == [0, 1]
        results = await e.run_until_settled()
    assert results[-1] == "success"
    assert e.segments() == [0, 1, 2]
    assert len(e.x.posts) == 1


async def test_processing_succeeds_after_rescheduled_polls_honouring_check_after_secs():
    pending = {"state": "in_progress", "check_after_secs": 45, "progress_percent": 20}
    statuses = [pending, {**pending, "progress_percent": 50}, {**pending, "progress_percent": 80}, {"state": "succeeded"}]
    with Engine(finalize_info={"state": "pending", "check_after_secs": 5}, statuses=statuses) as e:
        first = await e.run()
        assert first == "processing"
        cont = e.store.meta["publish_continuation"]
        assert cont["kind"] == "processing" and cont["percent"] == 20
        results = await e.run_until_settled()
    assert results[-1] == "success"
    assert len(e.x.status_times) == 4
    gaps = [b - a for a, b in zip(e.x.status_times, e.x.status_times[1:])]
    assert all(gap >= 45 for gap in gaps)  # check_after_secs wins over the 10 s cadence
    assert e.x.posts == [("Watch this", ["m1"])]


async def test_finalize_already_succeeded_needs_no_status_call():
    with Engine(finalize_info={"state": "succeeded"}) as e:
        assert await e.run() == "success"
    assert e.x.status_times == []


async def test_processing_failure_shows_x_reason_plainly():
    failed = {"state": "failed", "error": {"code": 3, "name": "InvalidMedia", "message": "Unsupported audio"}}
    with Engine(finalize_info={"state": "pending"}, statuses=[failed]) as e:
        result = await e.run()
    assert result.startswith("X could not process this video, so it was not posted.")
    assert "Unsupported audio" in result
    assert e.store.leg["status"] == "failed" and e.x.posts == []
    assert "publish_continuation" not in e.store.meta


async def test_finalize_failed_state_fails_at_once():
    with Engine(finalize_info={"state": "failed"}) as e:
        result = await e.run()
    assert result.startswith("X could not process this video")
    assert e.x.status_times == [] and e.x.posts == []


async def test_processing_that_never_ends_times_out_plainly():
    with Engine(finalize_info={"state": "pending"}, statuses=[{"state": "in_progress", "check_after_secs": 30}]) as e:
        results = await e.run_until_settled()
    assert results[-1] == "X did not finish processing the video in time, so it was not posted. Try publishing again."
    assert e.store.meta.get("publish_timeout")
    assert e.x.posts == []


async def test_definite_post_failure_retries_the_post_only():
    with Engine(post_errors=[PlatformError("X", 400, "duplicate content")]) as e:
        assert await e.run() == "duplicate content"
        assert "publish_attempt" not in e.store.meta
        assert await e.run() == "success"
    assert e.x.inits == 1 and e.segments() == [0, 1, 2]
    assert len(e.x.posts) == 1


async def test_unknown_post_outcome_is_never_posted_again():
    with Engine(post_errors=[PlatformError("X", 503, "upstream timeout")]) as e:
        assert await e.run() == "outcome_unknown"
        assert e.store.meta["publish_attempt"]["step"].startswith("x_video_post_")
        assert await e.run() == "outcome_unknown"
    assert e.x.posts == []


async def test_missing_scope_on_upload_fails_with_reconnect_message():
    from app.integrations.twitter import X_MEDIA_SCOPE_MESSAGE, XMediaScopeError

    with Engine(init_error=XMediaScopeError("missing media.write")) as e:
        result = await e.run()
    assert result == X_MEDIA_SCOPE_MESSAGE
    assert e.x.appends == [] and e.x.posts == []


async def test_new_media_id_restarts_the_checkpoint_from_zero():
    """A rebuilt upload (stale or dead media id) never resumes onto the old segments."""
    with Engine(append_fail_at=2) as e:
        await e.run()
        assert e.store.meta["publish_checkpoint"]["next_index"] == 2
        e.store.leg["meta"]["publish_progress"] = []  # what the 23 hour prune does
        assert await e.run() == "success"
    assert e.x.inits == 2
    assert [(m, i) for m, i, _ in e.x.appends] == [("m1", 0), ("m1", 1), ("m2", 0), ("m2", 1), ("m2", 2)]
    assert e.x.posts == [("Watch this", ["m2"])]


async def test_engine_logs_never_carry_the_token(caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    with Engine(finalize_info={"state": "pending"}, statuses=[{"state": "succeeded"}]) as e:
        assert await e.run() == "success"
    assert TOKEN not in caplog.text


# ---------------------------------------------------------------------------
# Publisher (repository writers mocked)
# ---------------------------------------------------------------------------

def _video(item_id, meta=None, media_type="video"):
    item = MediaItem(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=VIDEO_URL, media_type=media_type, position=0)
    item.id = item_id
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _video_leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="x", post_format=PostFormat.video,
        media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "Watch this", "share_to_feed": True}),
        status=status, meta=dict(meta or {}),
    )


def _one(**kwargs):
    item_id = uuid.uuid4()
    return _video_leg([str(item_id)], **kwargs), [_video(item_id)]


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.x_post = "X text"
    c.image_url = None
    return c


class _Repo:
    def __init__(self, leg):
        self.leg = leg
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        fmt = self.leg.post_format.value if hasattr(self.leg.post_format, "value") else self.leg.post_format
        return self.leg if (platform, post_format) == ("x", fmt) else None

    async def set_publish_progress(self, db, **kwargs):
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _x_mocks(**over):
    mocks = {
        "initialize_video_upload": AsyncMock(return_value={"media_id": "m1", "expires_after_secs": 86400}),
        "append_video_segment": AsyncMock(return_value=None),
        "finalize_video_upload": AsyncMock(return_value={"media_id": "m1", "processing_info": None}),
        "get_video_upload_status": AsyncMock(return_value={"state": "succeeded"}),
        "create_tweet_with_media_ids": AsyncMock(return_value="t1"),
        "get_user_handle": AsyncMock(return_value="brand"),
    }
    mocks.update(over)
    return mocks


async def _run(leg, pool, mocks, repo=None, creds=None):
    from app.services.publishing import _publish_x_video

    repo = repo or _Repo(leg)
    file = FakeFile(size=10)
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
            ("app.services.video_publish._default_read_range", lambda: file.read_range),
            ("app.services.video_constraints.X_VIDEO_SEGMENT_BYTES", 4),
        ]:
            stack.enter_context(patch(target, mock))
        for name, mock in mocks.items():
            stack.enter_context(patch(f"app.integrations.twitter.{name}", mock))
        result = await _publish_x_video(AsyncMock(), _campaign(), dict(creds or CREDS), leg)
    return result, repo


async def test_publisher_happy_path_captures_tweet_and_permalink():
    leg, pool = _one()
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    mocks["initialize_video_upload"].assert_awaited_once_with(TOKEN, 10, "video/mp4")
    assert [c.args[2] for c in mocks["append_video_segment"].await_args_list] == [0, 1, 2]
    mocks["create_tweet_with_media_ids"].assert_awaited_once_with(TOKEN, "Watch this", ["m1"])
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[0]["platform_post_id"] == "t1"
    assert stamp[0]["permalink"] == "https://x.com/brand/status/t1"
    assert stamp[0]["post_format"] == "video"
    assert TOKEN not in json.dumps(leg.meta)


async def test_publisher_sends_mov_as_quicktime():
    leg, pool = _one()
    pool[0].meta = {**READY_META, "container": "mov"}
    mocks = _x_mocks()
    assert (await _run(leg, pool, mocks))[0] == "success"
    assert mocks["initialize_video_upload"].await_args.args[2] == "video/quicktime"


async def test_publisher_looks_up_the_handle_when_creds_lack_it():
    leg, pool = _one()
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks, creds={"access_token": TOKEN})
    assert result == "success"
    assert [u for u in repo.upserts if u["status"] == "published"][0]["permalink"] == "https://x.com/brand/status/t1"


async def test_missing_scope_reads_as_reconnect():
    from app.integrations.twitter import X_MEDIA_SCOPE_MESSAGE, XMediaScopeError

    leg, pool = _one()
    result, repo = await _run(leg, pool, _x_mocks(initialize_video_upload=AsyncMock(side_effect=XMediaScopeError("scope"))))
    assert result == X_MEDIA_SCOPE_MESSAGE
    assert repo.failures[-1]["reason"] == X_MEDIA_SCOPE_MESSAGE


@pytest.mark.parametrize(
    "status, detail, start",
    [
        (401, "Unauthorized", "X connection expired"),
        (403, "You are not allowed to post a video longer than 20 minutes", "X did not allow a video this long"),
        (403, "Forbidden", "X refused this video post"),
        (403, "Missing required scope tweet.write", "X did not allow PersonnaPress"),
        (429, "Too Many Requests", "X is limiting uploads or posts"),
        (400, "Something else", "X returned 400: Something else"),
    ],
)
async def test_post_errors_read_plainly(status, detail, start):
    leg, pool = _one()
    result, _ = await _run(leg, pool, _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", status, detail))))
    assert result.startswith(start)
    assert "—" not in result and "--" not in result


async def test_expired_media_on_post_drops_the_upload_and_retry_uploads_again():
    from app.services.publish_dispatch import X_VIDEO_MEDIA_EXPIRED

    leg, pool = _one()
    failing = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "Invalid media id: media expired")))
    result, repo = await _run(leg, pool, failing)
    assert result == X_VIDEO_MEDIA_EXPIRED
    assert leg.meta["publish_progress"] == []
    retry = _x_mocks(initialize_video_upload=AsyncMock(return_value={"media_id": "m2"}))
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_tweet_with_media_ids"].assert_awaited_once_with(TOKEN, "Watch this", ["m2"])


async def test_expired_media_on_status_drops_the_upload():
    leg, pool = _one()
    mocks = _x_mocks(
        finalize_video_upload=AsyncMock(return_value={"media_id": "m1", "processing_info": {"state": "pending"}}),
        get_video_upload_status=AsyncMock(side_effect=PlatformError("X", 404, "Not Found")),
    )
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("X no longer has the uploaded video")
    assert leg.meta["publish_progress"] == []


async def test_stale_upload_is_rebuilt_on_retry():
    leg, pool = _one()
    failing = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "duplicate")))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}
    retry = _x_mocks(initialize_video_upload=AsyncMock(return_value={"media_id": "m2"}))
    assert (await _run(leg, pool, retry))[0] == "success"
    retry["initialize_video_upload"].assert_awaited_once()


async def test_recorded_post_is_stamped_never_reposted():
    leg, pool = _one(meta={"publish_progress": [{"step": "x_video_post_old", "ref": "t0", "done_at": "2026-11-29T00:00:00"}]})
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["initialize_video_upload"].assert_not_awaited()
    assert [u for u in repo.upserts if u["status"] == "published"][0]["platform_post_id"] == "t0"


async def test_published_leg_is_never_reposted():
    leg = _video_leg([], status=CampaignPostStatus.published)
    mocks = _x_mocks()
    assert (await _run(leg, [], mocks))[0] == "already_published"
    for mock in mocks.values():
        mock.assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_wrong_video_count_fails_before_any_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    mocks = _x_mocks()
    result, _ = await _run(_video_leg([str(i) for i in ids]), [_video(i) for i in ids], mocks)
    assert result == "An X Video post needs exactly one video."
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_text_over_the_x_limit_blocks_publish():
    leg, pool = _one(content={"caption": "a" * 281})
    mocks = _x_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert "280" in result
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_missing_stored_file_details_fail_plainly():
    leg, pool = _one()
    pool[0].meta = {**READY_META, "storage_path": None}
    mocks = _x_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("The video for this X Video post is missing its stored file details")
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_missing_or_unready_video_fails_plainly():
    leg, pool = _one()
    assert (await _run(leg, [], _x_mocks()))[0].startswith("The video in this X Video post is no longer available")
    pool[0].meta = {"status": "pending"}
    assert (await _run(leg, pool, _x_mocks()))[0].startswith("The video for this X Video post is not ready yet")


async def test_unreachable_x_reports_plain_reason():
    leg, pool = _one()
    result, _ = await _run(leg, pool, _x_mocks(append_video_segment=AsyncMock(side_effect=httpx.ConnectError("no route"))))
    assert result == "PersonnaPress could not reach X to publish this video. Try publishing again."


async def test_fit_is_not_rechecked_at_fire_time():
    leg, pool = _one()
    pool[0].meta = {**READY_META, "duration_seconds": 3000.0}
    assert (await _run(leg, pool, _x_mocks()))[0] == "success"


async def test_unexpected_error_reports_plain_reason():
    leg, pool = _one()
    result, _ = await _run(leg, pool, _x_mocks(initialize_video_upload=AsyncMock(side_effect=RuntimeError("boom"))))
    assert result == "X Video publishing failed unexpectedly. Try publishing again."


# ---------------------------------------------------------------------------
# Dispatcher routing (both chains)
# ---------------------------------------------------------------------------

REFRESHED = {"access_token": "refreshed-token", "handle": "brand"}


def _conn():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "x"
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


async def test_dispatch_publish_routes_active_video_first():
    from app.services.publishing import dispatch_publish

    leg, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(return_value=REFRESHED)) as refresh,
        patch("app.services.publishing._publish_x_video", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_x_multi_image", AsyncMock()) as multi,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"x": "success"}
    assert pub.await_args.args[3] is leg
    refresh.assert_awaited_once()
    assert pub.await_args.args[2] is REFRESHED
    multi.assert_not_awaited()
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_video():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(return_value=REFRESHED)) as refresh,
        patch("app.services.publishing._publish_x_video", AsyncMock(return_value="processing")) as pub,
        patch("app.services.publishing._publish_x_poll", AsyncMock()) as poll,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "x")
    assert results == {"x": "processing"}
    pub.assert_awaited_once()
    refresh.assert_awaited_once()
    assert pub.await_args.args[2] is REFRESHED
    poll.assert_not_awaited()
    feed.assert_not_awaited()


async def test_a_stray_video_row_never_hijacks_an_active_poll():
    from app.services.publishing import dispatch_publish_for_platform

    poll_leg = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="x", post_format=PostFormat.poll,
        content={"question": "Q", "options": ["a", "b"], "duration_minutes": 60}, status=CampaignPostStatus.pending,
    )
    stray, _ = _one()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([poll_leg, stray]))),
        patch("app.services.publishing.pick_active_campaign_post", side_effect=lambda rows: poll_leg if rows else None),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_x_video", AsyncMock()) as video,
        patch("app.services.publishing._publish_x_poll", AsyncMock(return_value="success")) as poll,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "x")
    assert results == {"x": "success"}
    video.assert_not_awaited()
    poll.assert_awaited_once()


# ---------------------------------------------------------------------------
# Formats, validation, selection, state, format switch
# ---------------------------------------------------------------------------

def test_x_video_is_selectable_publishable_and_complete():
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM, format_display_name, is_format_publishable, is_single_video_format,
        media_post_subject, selection_media_types, unpublishable_formats,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.video in VALID_FORMATS_BY_PLATFORM["x"]
    assert is_format_publishable("x", "video") and unpublishable_formats("x") == []
    assert video_format_blocker("x", "video") is None
    assert is_single_video_format("x", "video")
    assert selection_media_types("x", "video") == frozenset({"video"})
    assert media_post_subject("x", "video") == "An X Video post"
    assert format_display_name("video") == "Video"
    # LinkedIn video shipped with Story 29.9.
    assert PostFormat.video in VALID_FORMATS_BY_PLATFORM["linkedin"]


def _gate_db(pool):
    return patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool))


async def test_publish_gate_accepts_a_fitting_video_and_blocks_a_long_one():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, pool = _one()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        _gate_db(pool),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    pool[0].meta = {**READY_META, "duration_seconds": 21 * 60.0}
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        _gate_db(pool),
    ):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["platform"] == "x" and violations[0]["post_format"] == "video"
    message = " ".join(violations[0]["messages"])
    assert "X videos" in message and "20 minutes" in message
    assert "—" not in message and "--" not in message


async def test_review_state_shows_a_misfit_video():
    from app.routers.campaigns import post_format_file_messages

    leg, pool = _one()
    pool[0].meta = {**READY_META, "video_codec": "hevc"}
    with _gate_db(pool):
        messages = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "x", leg)
    assert messages and "H.264" in " ".join(messages)


def test_validate_post_counts_one_video_and_the_x_limit():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("x", "video", {"caption": ""}, []) == ["An X Video post needs exactly one video."]
    assert validate_post("x", "video", {"caption": "hi"}, ["a"]) == []
    assert validate_post("x", "video", {"caption": "a" * 281}, ["a"])


def test_post_format_state_for_x_video_carries_video_limits():
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    leg, _ = _one()
    state = build_post_format_state("x", available_formats("x"), leg)
    assert state.post_format == "video"
    assert state.media_limits is None
    assert state.video_limits is not None and state.video_limits.label == "X videos"
    assert "video" in state.publishable_formats


async def test_selection_put_accepts_one_ready_video_and_keeps_the_text():
    from app.routers.campaign_media import set_post_media_selection
    from app.schemas.campaign import SetMediaSelectionRequest

    item_id = uuid.uuid4()
    leg = _video_leg([], {"caption": "Keep me", "share_to_feed": True})
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
    db = AsyncMock()
    db.add = MagicMock()
    with ExitStack() as stack:
        for p in [
            patch("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
            patch("app.routers.campaign_media.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="x")])),
            patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
            patch("app.routers.campaign_media.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
            patch("app.routers.campaign_media.get_media_items_by_ids", AsyncMock(return_value=[_video(item_id)])),
            patch("app.routers.campaign_media.post_format_file_messages", AsyncMock(return_value=[])),
            patch("app.routers.campaign_media.post_format_file_warnings", AsyncMock(return_value=[])),
        ]:
            stack.enter_context(p)
        state = await set_post_media_selection(
            campaign.id, "x",
            SetMediaSelectionRequest(items=[{"media_item_id": str(item_id)}], share_to_feed=False),
            {"user_id": str(uuid.uuid4())}, db,
        )
    assert leg.media_refs == [str(item_id)]
    assert leg.content == {"caption": "Keep me", "slides": None, "share_to_feed": True}
    assert state.post_format == "video"


async def test_switch_feed_to_video_seeds_the_x_post_text():
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest
    from tests.services.test_media_items_manager import _campaign as _mm_campaign, _cp, _owner

    user_id = uuid.uuid4()
    campaign = _mm_campaign()
    image_id = uuid.uuid4()
    row = _cp("x", "video", [str(image_id)], {})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=_owner(user_id))),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="x")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=row)),
        patch("app.routers.campaigns.get_media_items_by_ids", AsyncMock(return_value=[_video(image_id, media_type="image")])),
        patch("app.routers.campaigns.create_job", AsyncMock()) as cj,
    ):
        resp = await set_campaign_post_format(
            campaign_id=campaign.id, platform="x", body=SetPostFormatRequest(post_format="video"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    assert row.media_refs == []  # an image never lands in a video selection
    assert row.content["caption"] == "X text"
    assert resp.post_format == "video"
    assert resp.validation.messages == ["An X Video post needs exactly one video."]
    cj.assert_not_awaited()


def test_status_line_reads_upload_percent_and_x_processing_percent():
    from app.services.video_publish import publish_activity

    row = SimpleNamespace(
        platform="x", post_format="video", status="pending", published_at=None,
        meta={
            "publish_continuation": {"kind": "uploading", "next_run_at": time.time() + 60},
            "publish_checkpoint": {"total_bytes": 10, "next_offset": 4},
        },
    )
    assert publish_activity(row)["percent"] == 40
    row.meta = {"publish_continuation": {"kind": "processing", "next_run_at": time.time() + 60, "percent": 65}}
    activity = publish_activity(row)
    assert activity["phase"] == "processing" and activity["percent"] == 65


# ---------------------------------------------------------------------------
# Review fixes (Story 29.8 review pass)
# ---------------------------------------------------------------------------

async def test_media_403_without_a_scope_reason_is_not_a_reconnect(fake_http):
    from app.integrations import twitter

    fake_http.response = _resp(403, {"title": "Forbidden", "detail": "This account cannot upload video right now"})
    with pytest.raises(PlatformError) as exc:
        await twitter.initialize_video_upload(TOKEN, 10, "video/mp4")
    assert not isinstance(exc.value, twitter.XMediaScopeError)
    assert exc.value.status_code == 403


def test_unknown_and_odd_processing_answers_are_bounded():
    from app.services import video_publish as vp
    from app.services.publish_dispatch import X_STATUS_CHECK_AFTER_CAP, classify_x_video_processing

    unknown = classify_x_video_processing("m", {"state": "queued"})
    assert vp.is_processing_pending(unknown)
    odd = classify_x_video_processing("m", {"state": "pending", "check_after_secs": True, "progress_percent": float("nan")})
    assert "retry_after_seconds" not in odd.extra and "percent" not in odd.extra
    big = classify_x_video_processing("m", {"state": "pending", "check_after_secs": 99999, "progress_percent": 140})
    assert big.extra["retry_after_seconds"] == X_STATUS_CHECK_AFTER_CAP
    assert big.extra["percent"] == 100


async def test_status_400_is_expired_only_when_x_says_so():
    from app.services.publish_dispatch import X_VIDEO_MEDIA_EXPIRED, XVideoProcessingError, x_video_status

    with patch("app.integrations.twitter.get_video_upload_status", AsyncMock(side_effect=PlatformError("X", 400, "media expired"))):
        with pytest.raises(XVideoProcessingError) as exc:
            await x_video_status("m", TOKEN)
    assert exc.value.message == X_VIDEO_MEDIA_EXPIRED
    with patch("app.integrations.twitter.get_video_upload_status", AsyncMock(side_effect=PlatformError("X", 400, "bad request"))):
        with pytest.raises(PlatformError) as exc:
            await x_video_status("m", TOKEN)
    assert not isinstance(exc.value, XVideoProcessingError)


async def test_status_401_reads_as_connection_expired():
    leg, pool = _one()
    mocks = _x_mocks(
        finalize_video_upload=AsyncMock(return_value={"media_id": "m1", "processing_info": {"state": "pending"}}),
        get_video_upload_status=AsyncMock(side_effect=PlatformError("X", 401, "Unauthorized")),
    )
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("X connection expired")


async def test_invalid_media_type_refusal_keeps_the_upload():
    leg, pool = _one()
    failing = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "Invalid media type")))
    result, _ = await _run(leg, pool, failing)
    assert result == "X returned 400: Invalid media type"
    assert any(r["step"].startswith("x_video_init_") for r in leg.meta["publish_progress"])


async def test_a_text_edit_after_a_failed_post_reuses_the_upload():
    leg, pool = _one()
    failing = _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 400, "duplicate")))
    _, repo = await _run(leg, pool, failing)
    leg.content = {"caption": "Fixed text", "share_to_feed": True}
    retry = _x_mocks()
    assert (await _run(leg, pool, retry, repo=repo))[0] == "success"
    retry["initialize_video_upload"].assert_not_awaited()
    retry["append_video_segment"].assert_not_awaited()
    retry["create_tweet_with_media_ids"].assert_awaited_once_with(TOKEN, "Fixed text", ["m1"])


async def test_a_container_x_does_not_take_fails_plainly():
    leg, pool = _one()
    pool[0].meta = {**READY_META, "container": "webm"}
    mocks = _x_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "X Video posts take an MP4 or MOV file. Choose another video, then publish again."
    mocks["initialize_video_upload"].assert_not_awaited()


async def test_a_failed_handle_lookup_does_not_fail_the_publish():
    leg, pool = _one()
    mocks = _x_mocks(get_user_handle=AsyncMock(side_effect=httpx.ConnectError("down")))
    result, repo = await _run(leg, pool, mocks, creds={"access_token": TOKEN})
    assert result == "success"
    assert [u for u in repo.upserts if u["status"] == "published"][0]["permalink"] is None


async def test_scope_refusal_partway_through_the_upload_keeps_the_checkpoint():
    from app.integrations.twitter import X_MEDIA_SCOPE_MESSAGE, XMediaScopeError

    calls = {"n": 0}

    with Engine() as e:
        original = e.x.append

        async def append(token, media_id, index, data):
            calls["n"] += 1
            if index == 1 and calls["n"] == 2:
                raise XMediaScopeError("scope")
            await original(token, media_id, index, data)

        with patch("app.integrations.twitter.append_video_segment", AsyncMock(side_effect=append)):
            assert await e.run() == X_MEDIA_SCOPE_MESSAGE
            assert e.store.meta["publish_checkpoint"]["next_index"] == 1
            assert await e.run() == "success"
    assert e.segments() == [0, 1, 2]


async def test_error_paths_never_log_the_token(caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    leg, pool = _one()
    await _run(leg, pool, _x_mocks(create_tweet_with_media_ids=AsyncMock(side_effect=PlatformError("X", 503, "busy"))))
    await _run(leg, pool, _x_mocks(initialize_video_upload=AsyncMock(side_effect=RuntimeError("boom"))))
    assert TOKEN not in caplog.text
