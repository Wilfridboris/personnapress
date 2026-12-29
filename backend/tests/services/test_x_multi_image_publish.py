"""Tests for Story 28.4: publish an X Multi-image post.

Covers the thin multi-id tweet call, the registered ``(x, multi_image)`` step
(storage read plus chunked upload, and the single post), the step plan and its
fingerprint, progress pruning, the publisher end to end through the real
engine (only the repository writers and the X HTTP calls are mocked),
dispatcher routing in both chains, the publish gate, and the per-image text
entries. No live API calls.
"""
import json
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.core import safe_fetch
from app.core.safe_fetch import FetchedMedia, MediaFetchError
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import (
    CampaignPost,
    CampaignPostStatus,
    MediaItem,
    PostFormat,
    utcnow,
)
from app.services.publish_dispatch import PublishStepResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _media(item_id, url, media_type="image"):
    item = MediaItem(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=0,
    )
    item.id = item_id
    return item


def _leg(refs, content, *, meta=None, status=CampaignPostStatus.pending, created_at=None):
    leg = CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="x",
        post_format=PostFormat.multi_image,
        media_refs=list(refs),
        content=dict(content),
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
    c.x_post = "Legacy X text"
    return c


CREDS = {"access_token": "secret-token", "handle": "pressdesk"}


class _Repo:
    """In-memory stand-in for the campaign_posts writers the engine uses."""

    def __init__(self, leg):
        self.leg = leg
        self.progress_writes = []
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        return self.leg if (platform, post_format) == ("x", "multi_image") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _x_mocks(upload_refs=("m1", "m2", "m3"), tweet="tweet-1"):
    return {
        "load": AsyncMock(side_effect=lambda url: (f"bytes:{url}".encode(), "image/png")),
        "upload_media": AsyncMock(side_effect=list(upload_refs)),
        "create_tweet_with_media_ids": AsyncMock(return_value=tweet),
        "create_tweet": AsyncMock(),
        "create_tweet_with_media": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, creds=None):
    from contextlib import ExitStack

    from app.services.publishing import _publish_x_multi_image

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            patch("app.services.publishing.clear_publish_failure", AsyncMock()),
            patch("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
            patch("app.services.publish_dispatch._load_x_image", mocks["load"]),
        ):
            stack.enter_context(p)
        for name in ("upload_media", "create_tweet_with_media_ids", "create_tweet", "create_tweet_with_media"):
            stack.enter_context(patch(f"app.integrations.twitter.{name}", mocks[name]))
        result = await _publish_x_multi_image(AsyncMock(), _campaign(), dict(creds or CREDS), leg)
    return result, repo


def _three_image_leg(**kwargs):
    ids = [uuid.uuid4() for _ in range(3)]
    pool = [_media(i, f"https://cdn/{n}.png") for n, i in enumerate(ids)]
    refs = [str(ids[2]), str(ids[0]), str(ids[1])]
    content = {
        "caption": "Three photos from the launch",
        "slides": [{"caption": "Never sent to X"}, {"caption": None}, {"caption": None}],
    }
    return _leg(refs, content, **kwargs), pool, ids


# ---------------------------------------------------------------------------
# Thin integration call
# ---------------------------------------------------------------------------

class _FakeClient:
    calls: list = []
    response: httpx.Response = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, **kwargs):
        _FakeClient.calls.append((url, json))
        return _FakeClient.response


def _resp(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://x"))


async def test_create_tweet_with_media_ids_sends_ordered_ids_in_one_call():
    from app.integrations import twitter

    _FakeClient.calls = []
    _FakeClient.response = _resp(201, {"data": {"id": "t9", "text": "Hi"}})
    with patch("app.integrations.twitter.httpx.AsyncClient", _FakeClient):
        assert await twitter.create_tweet_with_media_ids("tok", "Hi", ["3", "1", "2"]) == "t9"
    assert len(_FakeClient.calls) == 1
    url, body = _FakeClient.calls[0]
    assert url.endswith("/2/tweets")
    assert body == {"text": "Hi", "media": {"media_ids": ["3", "1", "2"]}}


@pytest.mark.parametrize(
    "status,body,expected_status,expected_message",
    [
        (429, {}, 429, "rate limit exceeded"),
        (401, {}, 401, "reconnect your X account"),
        (400, {"detail": "Your media IDs are invalid."}, 400, "Your media IDs are invalid."),
        (403, {"title": "Forbidden"}, 403, "Forbidden"),
        (400, {"errors": [{"message": "Duplicate content"}]}, 400, "Duplicate content"),
        (400, ["not", "a", "dict"], 400, "multi-image post creation failed"),
        (201, {"data": {}}, 201, "missing data.id"),
        (201, {"data": None}, 201, "missing data.id"),
    ],
)
async def test_create_tweet_with_media_ids_errors_raise_platform_error(
    status, body, expected_status, expected_message
):
    from app.integrations import twitter

    _FakeClient.calls = []
    _FakeClient.response = _resp(status, body)
    with patch("app.integrations.twitter.httpx.AsyncClient", _FakeClient):
        with pytest.raises(PlatformError) as exc:
            await twitter.create_tweet_with_media_ids("tok", "Hi", ["1"])
    assert exc.value.platform == "X"
    assert exc.value.status_code == expected_status
    assert expected_message in exc.value.message


# ---------------------------------------------------------------------------
# Registered step
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch
    from app.services.publish_dispatch import resolve_step

    step = resolve_step("x", PostFormat.multi_image)
    with (
        patch.object(publish_dispatch, "_load_x_image", AsyncMock(return_value=(b"img", "image/webp"))) as load,
        patch.object(publish_dispatch.twitter_integration, "upload_media", AsyncMock(return_value="m1")) as up,
        patch.object(publish_dispatch.twitter_integration, "create_tweet_with_media_ids", AsyncMock(return_value="t1")) as post,
    ):
        assert await step(action="upload", access_token="tok", image_url="https://cdn/a.webp") == PublishStepResult(
            ref="m1", extra={"media_type": "image/webp"}
        )
        result = await step(action="post", access_token="tok", text="Hi", media_ids=["m1", "m2"])
    assert result.ref == "t1" and result.extra == {"media_ids": ["m1", "m2"]}
    load.assert_awaited_once_with("https://cdn/a.webp")
    up.assert_awaited_once_with("tok", b"img", "image/webp")
    post.assert_awaited_once_with("tok", "Hi", ["m1", "m2"])


async def test_step_rejects_unknown_action_and_missing_inputs():
    from app.services.publish_dispatch import x_multi_image_step

    for kwargs in ({"action": "bogus"}, {"action": "upload"}, {"action": "post", "media_ids": []}):
        with pytest.raises(ValueError):
            await x_multi_image_step(access_token="tok", **kwargs)


@pytest.mark.parametrize(
    "content_type,url,expected",
    [
        ("image/png", "https://cdn/a.bin", "image/png"),
        ("image/webp; charset=binary", "https://cdn/a", "image/webp"),
        ("application/octet-stream", "https://cdn/a.JPG?v=2", "image/jpeg"),
        ("", "https://cdn/a.png#x", "image/png"),
        ("", "https://cdn/a", "image/jpeg"),
    ],
)
def test_image_mime_prefers_storage_header_then_extension(content_type, url, expected):
    from app.services.publish_dispatch import _x_image_mime

    assert _x_image_mime(content_type, url) == expected


def _fetch_returning(data, content_type, seen=None):
    async def fake(url, *, max_bytes, timeout=15.0):
        if seen is not None:
            seen.update({"url": url, "max_bytes": max_bytes})
        return FetchedMedia(data=data, content_type=content_type)

    return fake


def _fetch_raising(kind):
    async def fake(url, *, max_bytes, timeout=15.0):
        raise MediaFetchError(kind)

    return fake


@pytest.mark.parametrize(
    "kind,expected",
    [
        (safe_fetch.FAILED, "X_MULTI_IMAGE_LOAD_FAILED"),
        (safe_fetch.TOO_LARGE, "X_MULTI_IMAGE_UNSUPPORTED"),
        (safe_fetch.NOT_ALLOWED, "X_MULTI_IMAGE_NOT_STORED"),
        (safe_fetch.BLOCKED_ADDRESS, "X_MULTI_IMAGE_NOT_STORED"),
    ],
)
async def test_load_image_failure_is_plain_x_multi_image_error(kind, expected):
    from app.services import publish_dispatch

    with patch.object(publish_dispatch, "fetch_media", _fetch_raising(kind)):
        with pytest.raises(publish_dispatch.XMultiImageError) as exc:
            await publish_dispatch._load_x_image("https://cdn/gone.png")
    assert exc.value.message == getattr(publish_dispatch, expected)
    assert "https://" not in exc.value.message


async def test_load_image_success_uses_safe_fetch_with_the_x_cap():
    from app.services import publish_dispatch

    seen: dict = {}
    with patch.object(publish_dispatch, "fetch_media", _fetch_returning(b"webp-bytes", "image/webp", seen)):
        assert await publish_dispatch._load_x_image("https://cdn/no-extension") == (b"webp-bytes", "image/webp")
    assert seen == {"url": "https://cdn/no-extension", "max_bytes": publish_dispatch.X_IMAGE_MAX_BYTES}


@pytest.mark.parametrize(
    "content,content_type,expected",
    [
        (b"", "image/png", "X_MULTI_IMAGE_LOAD_FAILED"),
        (b"<html>", "text/html", "X_MULTI_IMAGE_UNSUPPORTED"),
        (b"gif", "image/gif", "X_MULTI_IMAGE_UNSUPPORTED"),
    ],
    ids=["empty", "html", "gif"],
)
async def test_load_image_rejects_empty_and_non_image_bodies(content, content_type, expected):
    from app.services import publish_dispatch

    with patch.object(publish_dispatch, "fetch_media", _fetch_returning(content, content_type)):
        with pytest.raises(publish_dispatch.XMultiImageError) as exc:
            await publish_dispatch._load_x_image("https://cdn/a.png")
    assert exc.value.message == getattr(publish_dispatch, expected)


async def test_load_image_malformed_url_is_plain_error():
    from app.services import publish_dispatch

    with pytest.raises(publish_dispatch.XMultiImageError) as exc:
        await publish_dispatch._load_x_image("http://[invalid")
    assert exc.value.message == publish_dispatch.X_MULTI_IMAGE_NOT_STORED


async def test_existing_upload_media_matches_documented_chunked_flow():
    """The reused upload follows docs.x.com (checked 2026-11-30): JSON
    initialize, multipart append with segment_index, then finalize."""
    from app.integrations import twitter

    calls = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None, data=None, files=None):
            calls.append((url, json, data, files))
            if url.endswith("/initialize"):
                return httpx.Response(200, json={"data": {"id": "77"}}, request=httpx.Request("POST", url))
            return httpx.Response(200, json={"data": {"id": "77"}}, request=httpx.Request("POST", url))

    with patch("app.integrations.twitter.httpx.AsyncClient", _Client):
        assert await twitter.upload_media("tok", b"x" * 10, "image/png") == "77"
    assert calls[0][0] == "https://api.x.com/2/media/upload/initialize"
    assert calls[0][1] == {"media_type": "image/png", "total_bytes": 10, "media_category": "tweet_image"}
    assert calls[1][0] == "https://api.x.com/2/media/upload/77/append"
    assert calls[1][2] == {"segment_index": 0} and "media" in calls[1][3]
    assert calls[2][0] == "https://api.x.com/2/media/upload/77/finalize"


# ---------------------------------------------------------------------------
# Step plan, fingerprint, pruning
# ---------------------------------------------------------------------------

IMAGES = [("id-a", "https://cdn/a.png", None), ("id-b", "https://cdn/b.png", "note")]


def test_step_plan_order_refs_and_no_token_in_names():
    from app.services.publishing import build_x_multi_image_step_calls

    calls = build_x_multi_image_step_calls(
        access_token="secret-token", account="pressdesk", images=IMAGES, caption="Cap"
    )
    assert [c["kwargs"]["action"] for c in calls] == ["upload", "upload", "post"]
    assert [c["kwargs"].get("image_url") for c in calls[:2]] == ["https://cdn/a.png", "https://cdn/b.png"]
    assert calls[-1]["refs_from"] == {"media_ids": [calls[0]["name"], calls[1]["name"]]}
    assert calls[-1]["kwargs"]["text"] == "Cap"
    assert all("secret-token" not in c["name"] for c in calls)
    assert calls[-1]["name"].startswith("x_multi_image_post_")


@pytest.mark.parametrize(
    "images,caption,account",
    [
        (list(reversed(IMAGES)), "Cap", "pressdesk"),
        (IMAGES[:1], "Cap", "pressdesk"),
        (IMAGES, "Other", "pressdesk"),
        (IMAGES, "Cap", "otherhandle"),
    ],
)
def test_any_edit_or_new_account_changes_every_step_name(images, caption, account):
    from app.services.publishing import build_x_multi_image_step_calls

    base = {c["name"] for c in build_x_multi_image_step_calls(access_token="t", account="pressdesk", images=IMAGES, caption="Cap")}
    other = {c["name"] for c in build_x_multi_image_step_calls(access_token="t", account=account, images=images, caption=caption)}
    assert base.isdisjoint(other)


def test_per_image_text_and_token_do_not_change_the_plan():
    from app.services.publishing import build_x_multi_image_step_calls

    renamed = [(i, u, "edited note") for i, u, _ in IMAGES]
    a = [c["name"] for c in build_x_multi_image_step_calls(access_token="t1", account="h", images=IMAGES, caption="C")]
    b = [c["name"] for c in build_x_multi_image_step_calls(access_token="t2", account="h", images=renamed, caption="C")]
    assert a == b


def _rec(step, age_hours, now):
    from datetime import timedelta

    return {"step": step, "ref": "r", "done_at": (now - timedelta(hours=age_hours)).isoformat()}


def test_prune_rules():
    from app.services.publishing import prune_x_multi_image_progress

    now = utcnow()
    plan = {"x_multi_image_upload_0_f", "x_multi_image_post_f"}
    fresh = [_rec("x_multi_image_upload_0_f", 1, now), _rec("x_multi_image_upload_0_old", 1, now)]
    assert prune_x_multi_image_progress(fresh, plan, now) == fresh[:1]
    stale = [_rec("x_multi_image_upload_0_f", 24, now)]
    assert prune_x_multi_image_progress(stale, plan, now) == []
    posted = [_rec("x_multi_image_upload_0_f", 48, now), _rec("x_multi_image_post_f", 47, now)]
    assert prune_x_multi_image_progress(posted, plan, now) == posted


# ---------------------------------------------------------------------------
# Publisher through the real engine and registered step
# ---------------------------------------------------------------------------

async def test_happy_path_uploads_in_media_refs_order_and_stamps_published():
    leg, pool, _ = _three_image_leg()
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    assert [c.args[0] for c in mocks["load"].await_args_list] == [
        "https://cdn/2.png", "https://cdn/0.png", "https://cdn/1.png"
    ]
    assert [c.args[1] for c in mocks["upload_media"].await_args_list] == [
        b"bytes:https://cdn/2.png", b"bytes:https://cdn/0.png", b"bytes:https://cdn/1.png"
    ]
    mocks["create_tweet_with_media_ids"].assert_awaited_once_with(
        "secret-token", "Three photos from the launch", ["m1", "m2", "m3"]
    )
    # Per-image text never reaches X; the legacy feed calls never run.
    assert "Never sent to X" not in json.dumps([str(c) for c in mocks["create_tweet_with_media_ids"].await_args_list])
    mocks["create_tweet"].assert_not_awaited()
    mocks["create_tweet_with_media"].assert_not_awaited()

    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["m1", "m2", "m3", "tweet-1"]
    assert all(set(r) - {"posted"} == {"step", "ref", "done_at"} for r in final)
    assert "secret-token" not in json.dumps(repo.progress_writes)

    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "tweet-1"
    assert stamp[0]["permalink"] == "https://x.com/pressdesk/status/tweet-1"
    assert stamp[0]["post_format"] == "multi_image"
    assert repo.failures == []


async def test_single_image_is_valid():
    ids = [uuid.uuid4()]
    leg = _leg([str(ids[0])], {"caption": "One"})
    mocks = _x_mocks(upload_refs=("m1",))
    result, _ = await _run(leg, [_media(ids[0], "https://cdn/a.png")], mocks)
    assert result == "success"
    mocks["create_tweet_with_media_ids"].assert_awaited_once_with("secret-token", "One", ["m1"])


async def test_unknown_handle_leaves_permalink_unset():
    leg, pool, _ = _three_image_leg()
    with patch("app.integrations.twitter.get_user_handle", AsyncMock(return_value="unknown")):
        result, repo = await _run(leg, pool, _x_mocks(), creds={"access_token": "secret-token"})
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["permalink"] is None and stamp["platform_post_id"] == "tweet-1"


async def test_upload_failure_midway_keeps_progress_and_retry_skips_recorded():
    leg, pool, _ = _three_image_leg()
    failing = _x_mocks(upload_refs=("m1", PlatformError("X", 503, "media upload INIT failed: busy")))
    result, repo = await _run(leg, pool, failing)
    assert result == "X returned 503: media upload INIT failed: busy"
    assert repo.failures[-1]["post_format"] == "multi_image"
    assert "secret-token" not in repo.failures[-1]["reason"]
    assert [r["ref"] for r in leg.meta["publish_progress"]] == ["m1"]

    retry = _x_mocks(upload_refs=("m2", "m3"))
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["upload_media"].await_count == 2
    retry["create_tweet_with_media_ids"].assert_awaited_once_with(
        "secret-token", "Three photos from the launch", ["m1", "m2", "m3"]
    )


async def test_post_failure_then_retry_posts_once_without_reupload():
    leg, pool, _ = _three_image_leg()
    failing = _x_mocks()
    failing["create_tweet_with_media_ids"] = AsyncMock(side_effect=PlatformError("X", 400, "bad media"))
    result, repo = await _run(leg, pool, failing)
    assert result == "X returned 400: bad media"

    retry = _x_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["upload_media"].assert_not_awaited()
    retry["create_tweet_with_media_ids"].assert_awaited_once()

    again = _x_mocks()
    result, _ = await _run(leg, pool, again, repo=repo)
    assert result == "success"
    again["upload_media"].assert_not_awaited()
    again["create_tweet_with_media_ids"].assert_not_awaited()


async def test_edited_selection_before_retry_reuploads():
    leg, pool, _ = _three_image_leg()
    failing = _x_mocks()
    failing["create_tweet_with_media_ids"] = AsyncMock(side_effect=PlatformError("X", 500, "down"))
    _, repo = await _run(leg, pool, failing)

    leg.media_refs = list(reversed(leg.media_refs))
    retry = _x_mocks(upload_refs=("n1", "n2", "n3"))
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["upload_media"].await_count == 3
    retry["create_tweet_with_media_ids"].assert_awaited_once_with(
        "secret-token", "Three photos from the launch", ["n1", "n2", "n3"]
    )
    assert all(r["ref"] not in {"m1", "m2", "m3"} for r in leg.meta["publish_progress"])


async def test_stale_uploads_are_rebuilt():
    leg, pool, _ = _three_image_leg()
    failing = _x_mocks()
    failing["create_tweet_with_media_ids"] = AsyncMock(side_effect=PlatformError("X", 500, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}

    retry = _x_mocks(upload_refs=("n1", "n2", "n3"))
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    assert retry["upload_media"].await_count == 3


async def test_post_recorded_for_older_plan_returns_already_published_and_stamps_leg():
    leg, pool, _ = _three_image_leg(
        meta={"publish_progress": [{"step": "x_multi_image_post_oldplan", "ref": "tweet-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["upload_media"].assert_not_awaited()
    mocks["create_tweet_with_media_ids"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "tweet-0"
    assert stamp[0]["permalink"] == "https://x.com/pressdesk/status/tweet-0"


async def test_earlier_plan_record_without_ref_is_ignored():
    leg, pool, _ = _three_image_leg(
        meta={"publish_progress": [{"step": "x_multi_image_post_oldplan", "ref": None, "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _x_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp[0]["platform_post_id"] == "tweet-1"


async def test_leg_published_after_snapshot_is_not_reposted():
    leg, pool, _ = _three_image_leg()
    locked = _leg(leg.media_refs, leg.content, status=CampaignPostStatus.published)
    repo = _Repo(leg)

    async def _locked_read(db, campaign_id, platform, post_format, for_update=False):
        return locked if for_update else leg

    repo.get_campaign_post = _locked_read
    mocks = _x_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "already_published"
    mocks["upload_media"].assert_not_awaited()
    mocks["create_tweet_with_media_ids"].assert_not_awaited()


async def test_missing_handle_is_looked_up_for_the_fingerprint():
    leg, pool, _ = _three_image_leg()
    lookup = AsyncMock(return_value="otheraccount")
    with patch("app.integrations.twitter.get_user_handle", lookup):
        result, repo = await _run(leg, pool, _x_mocks(), creds={"access_token": "secret-token"})
    assert result == "success"
    lookup.assert_awaited_once_with("secret-token")
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["permalink"] == "https://x.com/otheraccount/status/tweet-1"


async def test_published_leg_is_never_revalidated_or_reposted():
    leg = _leg([], {"caption": "c"}, status=CampaignPostStatus.published)
    mocks = _x_mocks()
    result, repo = await _run(leg, [], mocks)
    assert result == "already_published"
    assert repo.failures == [] and repo.upserts == []
    for mock in mocks.values():
        mock.assert_not_awaited()


@pytest.mark.parametrize("count,expected", [(0, "needs between 1 and 4 images"), (5, "at most 4 images")])
async def test_out_of_range_count_fails_before_any_x_call(count, expected):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _leg([str(i) for i in ids], {"caption": "c"})
    mocks = _x_mocks()
    result, repo = await _run(leg, [_media(i, "https://cdn/x.png") for i in ids], mocks)
    assert expected in result
    if count == 5:
        assert result == "An X Multi-image post can have at most 4 images."
    mocks["upload_media"].assert_not_awaited()
    assert repo.failures[-1]["platform"] == "x"


async def test_image_load_failure_reports_plain_reason():
    from app.services.publish_dispatch import X_MULTI_IMAGE_LOAD_FAILED, XMultiImageError

    leg, pool, _ = _three_image_leg()
    mocks = _x_mocks()
    mocks["load"] = AsyncMock(side_effect=XMultiImageError(X_MULTI_IMAGE_LOAD_FAILED))
    result, repo = await _run(leg, pool, mocks)
    assert result == X_MULTI_IMAGE_LOAD_FAILED
    assert repo.failures[-1]["reason"] == result
    mocks["upload_media"].assert_not_awaited()


async def test_missing_or_non_image_pool_item_fails_with_plain_reason():
    leg, pool, _ = _three_image_leg()
    mocks = _x_mocks()
    result, _ = await _run(leg, pool[:2], mocks)
    assert result == "An image in this X Multi-image post is no longer available."

    pool[0].media_type = "video"
    result, _ = await _run(leg, pool, mocks)
    assert result == "An X Multi-image post can only include images."
    mocks["upload_media"].assert_not_awaited()


async def test_unexpected_error_reports_plain_reason_without_internals():
    leg, pool, _ = _three_image_leg()
    mocks = _x_mocks()
    mocks["upload_media"] = AsyncMock(side_effect=RuntimeError("pool exhausted at 0x1f"))
    result, repo = await _run(leg, pool, mocks)
    assert result == "X Multi-image publishing failed unexpectedly. Try publishing again."
    assert repo.failures[-1]["reason"] == result


async def test_an_unexpected_error_while_posting_is_an_unknown_result():
    leg, pool, _ = _three_image_leg()
    mocks = _x_mocks()
    mocks["create_tweet_with_media_ids"] = AsyncMock(side_effect=RuntimeError("pool exhausted at 0x1f"))
    result, repo = await _run(leg, pool, mocks)
    assert result == "outcome_unknown"
    assert "may already be live" in repo.failures[-1]["reason"] and "0x1f" not in repo.failures[-1]["reason"]


# ---------------------------------------------------------------------------
# Dispatcher routing
# ---------------------------------------------------------------------------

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


async def test_dispatch_publish_routes_active_multi_image_and_skips_feed():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_x_multi_image", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as tweet,
        patch("app.services.publishing.twitter_integration.upload_media", AsyncMock()) as upload,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"x": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    assert pub.await_args.args[2]["handle"] == "pressdesk"
    tweet.assert_not_awaited()
    upload.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_multi_image():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_x_multi_image", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock()) as tweet,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "x")
    assert results == {"x": "success"}
    pub.assert_awaited_once()
    tweet.assert_not_awaited()


async def test_stray_multi_image_row_next_to_active_feed_row_keeps_feed_path():
    from app.services.publishing import dispatch_publish

    feed_row = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="x",
        post_format=PostFormat.feed, content={"text": "X text"}, status=CampaignPostStatus.pending,
    )
    feed_row.created_at = datetime(2026, 1, 1)
    stray, _, _ = _three_image_leg(created_at=datetime(2026, 2, 1))
    campaign = _campaign()
    campaign.image_url = None
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([feed_row, stray]))),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
        patch("app.services.publishing._publish_x_multi_image", AsyncMock()) as pub,
        patch("app.services.publishing.twitter_integration.create_tweet", AsyncMock(return_value="t")) as tweet,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"x": "success"}
    pub.assert_not_awaited()
    tweet.assert_awaited_once()


async def test_publish_gate_accepts_valid_and_blocks_five_images():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, _, _ = _three_image_leg()
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[leg]),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    five = _leg([str(uuid.uuid4()) for _ in range(5)], {"caption": "c"})
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[five]),
    ):
        problems = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert "An X Multi-image post can have at most 4 images." in json.dumps(problems)
    assert "not available yet" not in json.dumps(problems)


# ---------------------------------------------------------------------------
# Per-image text entries
# ---------------------------------------------------------------------------

def test_x_slide_caption_entries():
    from app.services.platform_limits import (
        X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS,
        X_MULTI_IMAGE_RANGE,
        slide_caption_hint,
        slide_caption_limit,
    )

    assert (X_MULTI_IMAGE_RANGE.min_items, X_MULTI_IMAGE_RANGE.max_items) == (1, 4)
    assert slide_caption_limit("x", PostFormat.multi_image) == X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS == 280
    hint = slide_caption_hint("x", "multi_image")
    assert "Only the post text is published on X" in hint
    assert "—" not in hint and "--" not in hint and "!" not in hint
