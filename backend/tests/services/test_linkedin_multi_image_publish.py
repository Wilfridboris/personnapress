"""Tests for Story 28.5: publish a LinkedIn Multi-image post.

Covers the thin MultiImage post call, the existing image upload's content
type, the registered ``(linkedin, multi_image)`` step (storage read with format
and pixel checks, upload, and the single post), the step plan and its two
fingerprints, progress pruning, the publisher end to end through the real
engine (only the repository writers and the LinkedIn HTTP calls are mocked)
for member and organization authors, dispatcher routing in both chains, the
publish gate (count range and WEBP), and the per-image text entries. No live
API calls.
"""
import json
import struct
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.integrations.linkedin_version import LINKEDIN_API_VERSION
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
        platform="linkedin",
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
    c.linkedin_post = "Legacy LinkedIn text"
    c.blog_html = ""
    return c


MEMBER_CREDS = {"access_token": "secret-token", "target": "personal"}
ORG_CREDS = {"access_token": "secret-token", "target": "organization", "org_id": "9001", "org_name": "Press"}


class _Repo:
    """In-memory stand-in for the campaign_posts writers the engine uses."""

    def __init__(self, leg):
        self.leg = leg
        self.progress_writes = []
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        return self.leg if (platform, post_format) == ("linkedin", "multi_image") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _li_mocks(upload_refs=("urn:li:image:1", "urn:li:image:2", "urn:li:image:3"), post="urn:li:share:77"):
    return {
        "load": AsyncMock(side_effect=lambda url, number=None: (f"bytes:{url}".encode(), "image/png")),
        "upload_image": AsyncMock(side_effect=list(upload_refs)),
        "create_multi_image_post": AsyncMock(return_value=post),
        "author": AsyncMock(return_value="person-42"),
        "create_ugc_post": AsyncMock(),
        "create_post_with_image": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None, creds=None):
    from contextlib import ExitStack

    from app.services.publishing import _publish_linkedin_multi_image

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            patch("app.services.publishing.clear_publish_failure", AsyncMock()),
            patch("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
            patch("app.services.publish_dispatch._load_linkedin_image", mocks["load"]),
            patch("app.integrations.linkedin._get_linkedin_author_urn", mocks["author"]),
            # The member lookup opens a client; no real one is needed here.
            patch("app.services.publishing.httpx.AsyncClient", MagicMock()),
        ):
            stack.enter_context(p)
        for name in ("upload_image", "create_multi_image_post", "create_ugc_post", "create_post_with_image"):
            stack.enter_context(patch(f"app.integrations.linkedin.{name}", mocks[name]))
        result = await _publish_linkedin_multi_image(AsyncMock(), _campaign(), dict(creds or MEMBER_CREDS), leg)
    return result, repo


def _three_image_leg(**kwargs):
    ids = [uuid.uuid4() for _ in range(3)]
    pool = [_media(i, f"https://cdn/{n}.png") for n, i in enumerate(ids)]
    refs = [str(ids[2]), str(ids[0]), str(ids[1])]
    content = {
        "caption": "Three photos from the launch",
        "slides": [{"caption": "Stage at dusk"}, {"caption": None}, {"caption": "Crowd"}],
    }
    return _leg(refs, content, **kwargs), pool, ids


# ---------------------------------------------------------------------------
# Thin integration calls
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

    async def post(self, url, headers=None, json=None, **kwargs):
        _FakeClient.calls.append((url, headers, json))
        return _FakeClient.response


async def test_create_multi_image_post_sends_ordered_images_with_alt_text_in_one_call():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.response = httpx.Response(
        201, headers={"x-restli-id": "urn:li:share:5"}, request=httpx.Request("POST", "https://li")
    )
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        urn = await linkedin.create_multi_image_post(
            "tok", "urn:li:organization:9", "Hello", [("urn:li:image:b", "Alt B"), ("urn:li:image:a", None)]
        )
    assert urn == "urn:li:share:5"
    assert len(_FakeClient.calls) == 1
    url, headers, body = _FakeClient.calls[0]
    assert url == "https://api.linkedin.com/rest/posts"
    assert headers["LinkedIn-Version"] == LINKEDIN_API_VERSION
    assert body["author"] == "urn:li:organization:9"
    assert body["commentary"] == "Hello"
    assert body["lifecycleState"] == "PUBLISHED"
    assert body["content"] == {
        "multiImage": {"images": [{"id": "urn:li:image:b", "altText": "Alt B"}, {"id": "urn:li:image:a"}]}
    }


@pytest.mark.parametrize(
    "status,body,expected_message",
    [
        (401, {}, "Reconnect your LinkedIn account"),
        (403, {"message": "Not enough permissions"}, "Not enough permissions"),
        (422, {"message": "  "}, "multi-image post creation failed"),
        (500, None, "multi-image post creation failed"),
    ],
)
async def test_create_multi_image_post_errors_raise_platform_error(status, body, expected_message):
    from app.integrations import linkedin

    _FakeClient.calls = []
    request = httpx.Request("POST", "https://li")
    _FakeClient.response = (
        httpx.Response(status, content=b"<html>", request=request)
        if body is None
        else httpx.Response(status, json=body, request=request)
    )
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        with pytest.raises(PlatformError) as exc:
            await linkedin.create_multi_image_post("tok", "urn:li:person:1", "Hi", [("urn:li:image:1", None)])
    assert exc.value.platform == "LinkedIn"
    assert exc.value.status_code == status
    assert expected_message in exc.value.message


async def test_upload_image_sends_given_content_type_and_defaults_to_png():
    from app.integrations import linkedin

    puts = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            return httpx.Response(
                200,
                json={"value": {"uploadUrl": "https://up", "image": "urn:li:image:9"}},
                request=httpx.Request("POST", url),
            )

        async def put(self, url, content=None, headers=None):
            puts.append(headers["Content-Type"])
            return httpx.Response(201, request=httpx.Request("PUT", url))

    with patch("app.integrations.linkedin.httpx.AsyncClient", _Client):
        assert await linkedin.upload_image("tok", "p1", b"x", org_id="5", content_type="image/jpeg") == "urn:li:image:9"
        assert await linkedin.upload_image("tok", "p1", b"x") == "urn:li:image:9"
    assert puts == ["image/jpeg", "image/png"]


# ---------------------------------------------------------------------------
# Registered step and image loader
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch
    from app.services.publish_dispatch import resolve_step

    step = resolve_step("linkedin", PostFormat.multi_image)
    with (
        patch.object(publish_dispatch, "_load_linkedin_image", AsyncMock(return_value=(b"img", "image/jpeg"))) as load,
        patch.object(publish_dispatch.linkedin_integration, "upload_image", AsyncMock(return_value="urn:li:image:1")) as up,
        patch.object(
            publish_dispatch.linkedin_integration, "create_multi_image_post", AsyncMock(return_value="urn:li:share:1")
        ) as post,
    ):
        assert await step(
            action="upload", access_token="tok", person_id="p1", org_id=None, image_url="https://cdn/a.jpg"
        ) == PublishStepResult(ref="urn:li:image:1", extra={"media_type": "image/jpeg"})
        result = await step(
            action="post", access_token="tok", person_id="p1", org_id=None, author="urn:li:person:p1",
            text="Hi", alt_texts=["A", None], image_urns=["urn:li:image:1", "urn:li:image:2"],
        )
    assert result.ref == "urn:li:share:1"
    load.assert_awaited_once_with("https://cdn/a.jpg", None)
    up.assert_awaited_once_with("tok", "p1", b"img", org_id=None, content_type="image/jpeg")
    post.assert_awaited_once_with(
        "tok", "urn:li:person:p1", "Hi", [("urn:li:image:1", "A"), ("urn:li:image:2", None)]
    )


async def test_step_rejects_unknown_action_and_missing_inputs():
    from app.services.publish_dispatch import linkedin_multi_image_step

    for kwargs in (
        {"action": "bogus"},
        {"action": "upload"},
        {"action": "post", "author": "urn:li:person:1", "image_urns": []},
        {"action": "post", "image_urns": ["urn:li:image:1"], "alt_texts": [None]},
        {"action": "post", "author": "urn:li:person:1", "image_urns": ["urn:li:image:1"], "alt_texts": []},
    ):
        with pytest.raises(ValueError):
            await linkedin_multi_image_step(access_token="tok", **kwargs)


def _png(width, height):
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


def _gif(width, height):
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00"


def _jpeg(width, height):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHH", 11, 8, height, width) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8


@pytest.mark.parametrize(
    "data,expected",
    [(_png(2, 3), "png"), (_jpeg(4, 5), "jpg"), (_gif(6, 7), "gif"), (WEBP, "webp"), (b"<html>", "")],
)
def test_sniff_image_format(data, expected):
    from app.services.publish_dispatch import _sniff_image_format

    assert _sniff_image_format(data) == expected


@pytest.mark.parametrize(
    "data,fmt,expected",
    [(_png(2, 3), "png", (2, 3)), (_jpeg(640, 480), "jpg", (640, 480)), (_gif(6, 7), "gif", (6, 7)), (b"\xff\xd8\xff", "jpg", None)],
)
def test_image_dimensions(data, fmt, expected):
    from app.services.publish_dispatch import _image_dimensions

    assert _image_dimensions(data, fmt) == expected


def _storage_client(response_factory, seen=None):
    """A stand-in for ``fetch_media`` built from an httpx response factory."""
    from app.core.safe_fetch import FAILED, FetchedMedia, MediaFetchError

    async def fake(url, *, max_bytes, timeout=15.0):
        if seen is not None:
            seen.update({"url": url, "max_bytes": max_bytes})
        resp = response_factory(url)
        if not resp.is_success:
            raise MediaFetchError(FAILED)
        return FetchedMedia(data=resp.content, content_type=resp.headers.get("content-type", ""))

    return fake


async def test_load_image_detects_type_from_bytes_through_safe_fetch():
    from app.services import publish_dispatch

    seen: dict = {}
    body = _jpeg(100, 100)
    client = _storage_client(
        lambda url: httpx.Response(
            200, content=body, headers={"content-type": "application/octet-stream"}, request=httpx.Request("GET", url)
        ),
        seen,
    )
    with patch.object(publish_dispatch, "fetch_media", client):
        assert await publish_dispatch._load_linkedin_image("https://cdn/photo.png") == (body, "image/jpeg")
    assert seen["max_bytes"] == publish_dispatch.MEDIA_FETCH_MAX_IMAGE_BYTES


@pytest.mark.parametrize(
    "status,content,expected",
    [
        (404, b"", "LINKEDIN_MULTI_IMAGE_LOAD_FAILED"),
        (200, b"", "LINKEDIN_MULTI_IMAGE_LOAD_FAILED"),
        (200, WEBP, "LINKEDIN_MULTI_IMAGE_UNSUPPORTED"),
        (200, b"<html>error</html>", "LINKEDIN_MULTI_IMAGE_UNSUPPORTED"),
        # 36,152,320 pixels exactly is refused (strict bound); one less passes.
        (200, _png(7061, 5120), "LINKEDIN_MULTI_IMAGE_TOO_LARGE"),
    ],
    ids=["http-error", "empty", "webp", "html", "at-pixel-limit"],
)
async def test_load_image_refusals_are_plain_errors(status, content, expected):
    from app.services import publish_dispatch

    client = _storage_client(
        lambda url: httpx.Response(status, content=content, request=httpx.Request("GET", url))
    )
    with patch.object(publish_dispatch, "fetch_media", client):
        with pytest.raises(publish_dispatch.LinkedInMultiImageError) as exc:
            await publish_dispatch._load_linkedin_image("https://cdn/a.png")
    assert exc.value.message == getattr(publish_dispatch, expected)
    assert "https://" not in exc.value.message


async def test_load_image_just_under_pixel_limit_passes():
    from app.services import publish_dispatch
    from app.services.platform_limits import LINKEDIN_MULTI_IMAGE_MAX_PIXELS

    assert 7061 * 5120 == LINKEDIN_MULTI_IMAGE_MAX_PIXELS
    body = _gif(7061, 5119)
    client = _storage_client(lambda url: httpx.Response(200, content=body, request=httpx.Request("GET", url)))
    with patch.object(publish_dispatch, "fetch_media", client):
        assert await publish_dispatch._load_linkedin_image("https://cdn/a.gif") == (body, "image/gif")


async def test_load_image_malformed_url_is_plain_error():
    from app.services import publish_dispatch

    with pytest.raises(publish_dispatch.LinkedInMultiImageError) as exc:
        await publish_dispatch._load_linkedin_image("http://[invalid")
    assert exc.value.message == publish_dispatch.linkedin_image_message("not_stored")


@pytest.mark.parametrize(
    "kind,message_kind",
    [("not_allowed", "not_stored"), ("blocked_address", "not_stored"), ("too_large", "too_many_bytes"), ("failed", "load")],
)
async def test_load_image_safe_fetch_refusals_are_plain_errors(kind, message_kind):
    """FN-1: a refused or oversize fetch becomes a plain message naming the image."""
    from app.core.safe_fetch import MediaFetchError
    from app.services import publish_dispatch

    async def refuse(url, *, max_bytes, timeout=15.0):
        raise MediaFetchError(kind)

    with patch.object(publish_dispatch, "fetch_media", refuse):
        with pytest.raises(publish_dispatch.LinkedInMultiImageError) as exc:
            await publish_dispatch._load_linkedin_image("https://cdn/a.png", 3)
    assert exc.value.message == publish_dispatch.linkedin_image_message(message_kind, 3)
    assert "https://" not in exc.value.message


# ---------------------------------------------------------------------------
# Step plan, fingerprints, pruning
# ---------------------------------------------------------------------------

IMAGES = [("id-a", "https://cdn/a.png", None), ("id-b", "https://cdn/b.png", "alt b")]


def _plan(**overrides):
    from app.services.publishing import build_linkedin_multi_image_step_calls

    kwargs = {
        "access_token": "secret-token", "author": "urn:li:person:p1", "person_id": "p1",
        "org_id": None, "images": IMAGES, "caption": "Cap",
    }
    kwargs.update(overrides)
    return build_linkedin_multi_image_step_calls(**kwargs)


def test_step_plan_order_refs_alt_texts_and_no_token_in_names():
    calls = _plan()
    assert [c["kwargs"]["action"] for c in calls] == ["upload", "upload", "post"]
    assert [c["kwargs"].get("image_url") for c in calls[:2]] == ["https://cdn/a.png", "https://cdn/b.png"]
    assert calls[-1]["refs_from"] == {"image_urns": [calls[0]["name"], calls[1]["name"]]}
    assert calls[-1]["kwargs"]["alt_texts"] == [None, "alt b"]
    assert calls[-1]["kwargs"]["author"] == "urn:li:person:p1"
    assert calls[-1]["kwargs"]["text"] == "Cap"
    assert all("secret-token" not in c["name"] for c in calls)
    assert calls[-1]["name"].startswith("li_multi_image_post_")


@pytest.mark.parametrize(
    "overrides",
    [
        {"images": list(reversed(IMAGES))},
        {"images": IMAGES[:1]},
        {"author": "urn:li:organization:9", "person_id": "", "org_id": "9"},
        {"author": "urn:li:person:other"},
    ],
)
def test_image_or_author_change_renames_every_step(overrides):
    base = {c["name"] for c in _plan()}
    other = {c["name"] for c in _plan(**overrides)}
    assert base.isdisjoint(other)


def test_alt_text_or_caption_edit_keeps_uploads_but_renames_the_post():
    base = [c["name"] for c in _plan()]
    for overrides in ({"caption": "New"}, {"images": [(i, u, "edited") for i, u, _ in IMAGES]}):
        other = [c["name"] for c in _plan(**overrides)]
        assert other[:2] == base[:2]
        assert other[2] != base[2]
    assert [c["name"] for c in _plan(access_token="t2")] == base


def _rec(step, age_hours, now):
    from datetime import timedelta

    return {"step": step, "ref": "r", "done_at": (now - timedelta(hours=age_hours)).isoformat()}


def test_prune_rules():
    from app.services.publishing import prune_linkedin_multi_image_progress

    now = utcnow()
    plan = {"li_multi_image_upload_0_f", "li_multi_image_post_f"}
    fresh = [_rec("li_multi_image_upload_0_f", 1, now), _rec("li_multi_image_upload_0_old", 1, now)]
    assert prune_linkedin_multi_image_progress(fresh, plan, now) == fresh[:1]
    stale = [_rec("li_multi_image_upload_0_f", 24, now)]
    assert prune_linkedin_multi_image_progress(stale, plan, now) == []
    posted = [_rec("li_multi_image_upload_0_f", 48, now), _rec("li_multi_image_post_f", 47, now)]
    assert prune_linkedin_multi_image_progress(posted, plan, now) == posted


# ---------------------------------------------------------------------------
# Publisher through the real engine and registered step
# ---------------------------------------------------------------------------

async def test_member_happy_path_uploads_in_order_and_stamps_published():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)

    assert result == "success"
    assert [c.args[0] for c in mocks["load"].await_args_list] == [
        "https://cdn/2.png", "https://cdn/0.png", "https://cdn/1.png"
    ]
    assert [c.args[:3] for c in mocks["upload_image"].await_args_list] == [
        ("secret-token", "person-42", b"bytes:https://cdn/2.png"),
        ("secret-token", "person-42", b"bytes:https://cdn/0.png"),
        ("secret-token", "person-42", b"bytes:https://cdn/1.png"),
    ]
    assert all(c.kwargs == {"org_id": None, "content_type": "image/png"} for c in mocks["upload_image"].await_args_list)
    mocks["author"].assert_awaited_once()
    mocks["create_multi_image_post"].assert_awaited_once_with(
        "secret-token",
        "urn:li:person:person-42",
        "Three photos from the launch",
        [("urn:li:image:1", "Stage at dusk"), ("urn:li:image:2", None), ("urn:li:image:3", "Crowd")],
    )
    mocks["create_ugc_post"].assert_not_awaited()
    mocks["create_post_with_image"].assert_not_awaited()

    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["urn:li:image:1", "urn:li:image:2", "urn:li:image:3", "urn:li:share:77"]
    assert all(set(r) - {"posted"} == {"step", "ref", "done_at"} for r in final)
    assert "secret-token" not in json.dumps(repo.progress_writes)

    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "urn:li:share:77"
    assert stamp[0]["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:77"
    assert stamp[0]["post_format"] == "multi_image"
    assert stamp[0]["platform"] == "linkedin"
    assert repo.failures == []


async def test_organization_author_owns_uploads_and_post():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks, creds=ORG_CREDS)
    assert result == "success"
    mocks["author"].assert_not_awaited()
    assert all(c.kwargs["org_id"] == "9001" for c in mocks["upload_image"].await_args_list)
    assert mocks["create_multi_image_post"].await_args.args[1] == "urn:li:organization:9001"


async def test_org_id_ignored_when_target_is_personal():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks, creds={**ORG_CREDS, "target": "personal"})
    assert result == "success"
    assert mocks["create_multi_image_post"].await_args.args[1] == "urn:li:person:person-42"


async def test_organization_forbidden_shows_plain_message_with_personal_fallback():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks(upload_refs=(PlatformError("LinkedIn", 403, "image initializeUpload failed: ACCESS_DENIED"),))
    result, repo = await _run(leg, pool, mocks, creds=ORG_CREDS)
    assert result.startswith("LinkedIn did not allow posting to this organization page.")
    assert "personal profile" in result and "Connections" in result
    assert "403" not in result and "ACCESS_DENIED" not in result
    assert "—" not in result and "--" not in result and "!" not in result
    assert repo.failures[-1]["reason"] == result
    mocks["create_multi_image_post"].assert_not_awaited()


async def test_member_forbidden_keeps_platform_reason():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    mocks["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 403, "Not enough permissions"))
    result, _ = await _run(leg, pool, mocks)
    assert result == "LinkedIn returned 403: Not enough permissions"


async def test_upload_failure_midway_keeps_progress_and_retry_skips_recorded():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks(upload_refs=("urn:li:image:1", PlatformError("LinkedIn", 503, "image initializeUpload failed: busy")))
    result, repo = await _run(leg, pool, failing)
    assert result == "LinkedIn returned 503: image initializeUpload failed: busy"
    assert repo.failures[-1]["post_format"] == "multi_image"
    assert "secret-token" not in repo.failures[-1]["reason"]
    assert [r["ref"] for r in leg.meta["publish_progress"]] == ["urn:li:image:1"]

    retry = _li_mocks(upload_refs=("urn:li:image:2", "urn:li:image:3"))
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["upload_image"].await_count == 2
    assert [urn for urn, _ in retry["create_multi_image_post"].await_args.args[3]] == [
        "urn:li:image:1", "urn:li:image:2", "urn:li:image:3"
    ]


async def test_post_failure_then_retry_posts_once_without_reupload():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 400, "down"))
    result, repo = await _run(leg, pool, failing)
    assert result == "LinkedIn returned 400: down"

    retry = _li_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["upload_image"].assert_not_awaited()
    retry["create_multi_image_post"].assert_awaited_once()

    again = _li_mocks()
    result, _ = await _run(leg, pool, again, repo=repo)
    # FN-10: the recorded post is stamped from the locked row, before any work.
    assert result == "already_published"
    again["upload_image"].assert_not_awaited()
    again["create_multi_image_post"].assert_not_awaited()


async def test_post_5xx_is_an_unknown_outcome():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 500, "down"))
    result, repo = await _run(leg, pool, failing)
    assert result == "outcome_unknown"
    assert "may already be live" in repo.failures[-1]["reason"]


async def test_alt_text_edit_after_failed_post_reuses_uploads():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 500, "down"))
    _, repo = await _run(leg, pool, failing)

    leg.content = {**leg.content, "slides": [{"caption": "Edited"}, {"caption": None}, {"caption": None}]}
    retry = _li_mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["upload_image"].assert_not_awaited()
    assert retry["create_multi_image_post"].await_args.args[3][0] == ("urn:li:image:1", "Edited")


async def test_reordered_selection_before_retry_reuploads():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 500, "down"))
    _, repo = await _run(leg, pool, failing)

    leg.media_refs = list(reversed(leg.media_refs))
    retry = _li_mocks(upload_refs=("urn:li:image:n1", "urn:li:image:n2", "urn:li:image:n3"))
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["upload_image"].await_count == 3
    assert all("urn:li:image:n" in r["ref"] or r["ref"].startswith("urn:li:share") for r in leg.meta["publish_progress"])


async def test_stale_uploads_are_rebuilt():
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 500, "down"))
    await _run(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}

    retry = _li_mocks()
    result, _ = await _run(leg, pool, retry)
    assert result == "success"
    assert retry["upload_image"].await_count == 3


async def test_post_recorded_for_older_plan_returns_already_published_and_stamps_leg():
    leg, pool, _ = _three_image_leg(
        meta={"publish_progress": [{"step": "li_multi_image_post_oldplan", "ref": "urn:li:share:1", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["upload_image"].assert_not_awaited()
    mocks["create_multi_image_post"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "urn:li:share:1"
    assert stamp[0]["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:1"


async def test_earlier_plan_post_without_urn_still_counts_as_posted():
    # LinkedIn answered 201 without x-restli-id: the post exists, so a retry
    # after an edit must not create a second one.
    leg, pool, _ = _three_image_leg(
        meta={"publish_progress": [{"step": "li_multi_image_post_oldplan", "ref": "", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_multi_image_post"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "" and stamp["permalink"] is None


async def test_leg_published_after_snapshot_is_not_reposted():
    leg, pool, _ = _three_image_leg()
    locked = _leg(leg.media_refs, leg.content, status=CampaignPostStatus.published)
    repo = _Repo(leg)

    async def _locked_read(db, campaign_id, platform, post_format, for_update=False):
        return locked if for_update else leg

    repo.get_campaign_post = _locked_read
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks, repo=repo)
    assert result == "already_published"
    mocks["author"].assert_not_awaited()
    mocks["upload_image"].assert_not_awaited()
    mocks["create_multi_image_post"].assert_not_awaited()


async def test_published_leg_is_never_revalidated_or_reposted():
    leg = _leg([], {"caption": "c"}, status=CampaignPostStatus.published)
    mocks = _li_mocks()
    result, repo = await _run(leg, [], mocks)
    assert result == "already_published"
    assert repo.failures == [] and repo.upserts == []
    for mock in mocks.values():
        mock.assert_not_awaited()


@pytest.mark.parametrize(
    "count,expected",
    [(1, "A LinkedIn Multi-image post needs between 2 and 20 images."),
     (21, "A LinkedIn Multi-image post can have at most 20 images.")],
)
async def test_out_of_range_count_fails_before_any_linkedin_call(count, expected):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _leg([str(i) for i in ids], {"caption": "c"})
    mocks = _li_mocks()
    result, repo = await _run(leg, [_media(i, "https://cdn/x.png") for i in ids], mocks)
    assert result == expected
    mocks["upload_image"].assert_not_awaited()
    mocks["author"].assert_not_awaited()
    assert repo.failures[-1]["platform"] == "linkedin"


async def test_alt_text_over_limit_fails_before_any_call():
    leg, pool, _ = _three_image_leg()
    leg.content = {**leg.content, "slides": [{"caption": "a" * 4087}, {"caption": None}, {"caption": None}]}
    mocks = _li_mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "The caption for image 1 is over the 4086 character limit."
    mocks["upload_image"].assert_not_awaited()


async def test_webp_image_is_blocked_before_any_linkedin_call():
    leg, pool, _ = _three_image_leg()
    pool[0].url = "https://cdn/0.WEBP?v=1"
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks)
    # pool[0] is the second image in media_refs order.
    assert result == (
        "Image 2 is a WEBP file. LinkedIn Multi-image posts accept JPG, PNG, or GIF images, "
        "so replace it to publish on LinkedIn."
    )
    assert repo.failures[-1]["reason"] == result
    mocks["load"].assert_not_awaited()
    mocks["upload_image"].assert_not_awaited()
    mocks["author"].assert_not_awaited()


async def test_image_load_refusal_reports_plain_reason():
    from app.services.publish_dispatch import LINKEDIN_MULTI_IMAGE_UNSUPPORTED, LinkedInMultiImageError

    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    mocks["load"] = AsyncMock(side_effect=LinkedInMultiImageError(LINKEDIN_MULTI_IMAGE_UNSUPPORTED))
    result, repo = await _run(leg, pool, mocks)
    assert result == LINKEDIN_MULTI_IMAGE_UNSUPPORTED
    assert repo.failures[-1]["reason"] == result
    mocks["upload_image"].assert_not_awaited()


async def test_missing_or_non_image_pool_item_fails_with_plain_reason():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    result, _ = await _run(leg, pool[:2], mocks)
    assert result == "An image in this LinkedIn Multi-image post is no longer available."

    pool[0].media_type = "video"
    result, _ = await _run(leg, pool, mocks)
    assert result == "A LinkedIn Multi-image post can only include images."
    mocks["upload_image"].assert_not_awaited()


async def test_author_lookup_failure_reports_platform_reason():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    mocks["author"] = AsyncMock(side_effect=PlatformError("LinkedIn", 401, "LinkedIn connection expired"))
    result, _ = await _run(leg, pool, mocks)
    assert result == (
        "Your LinkedIn connection has expired. Reconnect your LinkedIn account in Connections, "
        "then publish again."
    )
    assert "401" not in result
    mocks["upload_image"].assert_not_awaited()


async def test_unexpected_error_reports_plain_reason_without_internals():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    mocks["upload_image"] = AsyncMock(side_effect=RuntimeError("pool exhausted at 0x1f"))
    result, repo = await _run(leg, pool, mocks)
    assert result == "LinkedIn Multi-image publishing failed unexpectedly. Try publishing again."
    assert repo.failures[-1]["reason"] == result


async def test_an_unexpected_error_while_posting_is_an_unknown_result():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    mocks["create_multi_image_post"] = AsyncMock(side_effect=RuntimeError("pool exhausted at 0x1f"))
    result, repo = await _run(leg, pool, mocks)
    assert result == "outcome_unknown"
    assert "may already be live" in repo.failures[-1]["reason"] and "0x1f" not in repo.failures[-1]["reason"]


async def test_empty_post_urn_is_stamped_without_permalink():
    leg, pool, _ = _three_image_leg()
    result, repo = await _run(leg, pool, _li_mocks(post=""))
    assert result == "success"
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "" and stamp["permalink"] is None


# ---------------------------------------------------------------------------
# Dispatcher routing
# ---------------------------------------------------------------------------

def _conn(creds=None):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "linkedin"
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds or ORG_CREDS))
    return conn


def _rows_getter(rows):
    async def _get(db, campaign_id, platform, post_format, for_update=False):
        for row in rows:
            fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            if (row.platform, fmt) == (platform, post_format):
                return row
        return None
    return _get


async def test_dispatch_publish_routes_active_multi_image_even_without_linkedin_post():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    campaign.linkedin_post = None
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_multi_image", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
        patch("app.services.publishing.linkedin_integration.upload_image", AsyncMock()) as upload,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"linkedin": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    assert pub.await_args.args[2]["org_id"] == "9001"
    ugc.assert_not_awaited()
    upload.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_multi_image():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_multi_image", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")
    assert results == {"linkedin": "success"}
    pub.assert_awaited_once()
    ugc.assert_not_awaited()


async def test_stray_multi_image_row_next_to_active_feed_row_keeps_feed_path():
    from app.services.publishing import dispatch_publish

    feed_row = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="linkedin",
        post_format=PostFormat.feed, content={"text": "LI text"}, status=CampaignPostStatus.pending,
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
        patch("app.services.publishing._publish_linkedin_multi_image", AsyncMock()) as pub,
        patch("app.services.publishing._capture_linkedin_post", AsyncMock()),
        patch(
            "app.services.publishing.linkedin_integration.create_ugc_post",
            AsyncMock(return_value="urn:li:ugcPost:1"),
        ) as ugc,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"linkedin": "success"}
    pub.assert_not_awaited()
    ugc.assert_awaited_once()


# ---------------------------------------------------------------------------
# Publish gate and per-image text entries
# ---------------------------------------------------------------------------

async def test_publish_gate_accepts_valid_and_blocks_range_and_webp():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, pool, _ = _three_image_leg()
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    pool[2].url = "https://cdn/2.webp"
    one = _leg([leg.media_refs[0]], {"caption": "c"})
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[one])),
        patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
    ):
        problems = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert problems == [
        {
            "platform": "linkedin",
            "post_format": "multi_image",
            "messages": [
                "A LinkedIn Multi-image post needs between 2 and 20 images.",
                "Image 1 is a WEBP file. LinkedIn Multi-image posts accept JPG, PNG, or GIF images, "
                "so replace it to publish on LinkedIn.",
            ],
        }
    ]


async def test_publish_gate_skips_file_check_for_published_leg():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, _, _ = _three_image_leg(status=CampaignPostStatus.published)
    lookup = AsyncMock(return_value=[])
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.services.pre_publish_validation.get_media_items_by_ids", lookup),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []
    lookup.assert_not_awaited()


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://cdn/a.png", True), ("https://cdn/a.JPEG?x=1", True), ("https://cdn/a.gif#f", True),
        ("https://cdn/no-extension", True), ("https://cdn/a.webp", False), ("https://cdn/a.bmp", False),
    ],
)
def test_url_format_check(url, ok):
    from app.services.platform_limits import linkedin_multi_image_url_supported

    assert linkedin_multi_image_url_supported(url) is ok


def test_linkedin_slide_caption_entries_and_publishable():
    from app.services.platform_limits import (
        LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS,
        LINKEDIN_MULTI_IMAGE_RANGE,
        slide_caption_hint,
        slide_caption_limit,
    )
    from app.services.post_formats import is_format_publishable, unpublishable_formats

    assert (LINKEDIN_MULTI_IMAGE_RANGE.min_items, LINKEDIN_MULTI_IMAGE_RANGE.max_items) == (2, 20)
    assert slide_caption_limit("linkedin", PostFormat.multi_image) == LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS == 4086
    hint = slide_caption_hint("linkedin", "multi_image")
    assert "alt text" in hint and "JPG, PNG, or GIF" in hint
    assert "—" not in hint and "--" not in hint and "!" not in hint
    assert is_format_publishable("linkedin", "multi_image") is True
    assert unpublishable_formats("linkedin") == []  # Story 28.10 made LinkedIn Document publishable


# ---------------------------------------------------------------------------
# Review follow-ups
# ---------------------------------------------------------------------------

def _gif_frames(count):
    header = b"GIF89a" + struct.pack("<HH", 1, 1) + b"\x00\x00\x00"
    frame = b"\x21\xf9\x04\x00\x00\x00\x00\x00" + b"\x2c" + struct.pack("<HHHH", 0, 0, 1, 1) + b"\x00" + b"\x02\x02\x44\x01\x00"
    return header + frame * count + b"\x3b"


def test_gif_frame_count():
    from app.services.publish_dispatch import _gif_frame_count

    assert _gif_frame_count(_gif_frames(3)) == 3
    assert _gif_frame_count(b"GIF89a\x01\x00") is None


@pytest.mark.parametrize("frames,ok", [(250, True), (251, False)])
async def test_load_image_enforces_gif_frame_limit_naming_the_image(frames, ok):
    from app.services import publish_dispatch

    body = _gif_frames(frames)
    client = _storage_client(lambda url: httpx.Response(200, content=body, request=httpx.Request("GET", url)))
    with patch.object(publish_dispatch, "fetch_media", client):
        if ok:
            assert await publish_dispatch._load_linkedin_image("https://cdn/a.gif", 4) == (body, "image/gif")
        else:
            with pytest.raises(publish_dispatch.LinkedInMultiImageError) as exc:
                await publish_dispatch._load_linkedin_image("https://cdn/a.gif", 4)
            assert exc.value.message.startswith("Image 4 in this LinkedIn Multi-image post has more than 250")


async def test_upload_refusal_names_the_image_position():
    from app.services import publish_dispatch

    client = _storage_client(lambda url: httpx.Response(200, content=WEBP, request=httpx.Request("GET", url)))
    with patch.object(publish_dispatch, "fetch_media", client):
        with pytest.raises(publish_dispatch.LinkedInMultiImageError) as exc:
            await publish_dispatch.linkedin_multi_image_step(
                action="upload", access_token="t", image_url="https://cdn/x", image_number=2
            )
    assert exc.value.message == (
        "Image 2 in this LinkedIn Multi-image post is not a JPG, PNG, or GIF file. "
        "Replace it to publish on LinkedIn."
    )


def test_plan_passes_image_positions_to_uploads():
    assert [c["kwargs"].get("image_number") for c in _plan()] == [1, 2, None]


def test_progressive_jpeg_and_unreadable_header():
    from app.services.publish_dispatch import _image_dimensions

    progressive = _jpeg(800, 600).replace(b"\xff\xc0", b"\xff\xc2")
    assert _image_dimensions(progressive, "jpg") == (800, 600)
    assert _image_dimensions(b"\xff\xd8\xff\xe0\x00\x10" + b"\x00" * 14, "jpg") is None


async def test_unreadable_dimensions_pass_to_linkedin():
    from app.services import publish_dispatch

    body = b"\xff\xd8\xff\xe0\x00\x10" + b"\x00" * 14
    client = _storage_client(lambda url: httpx.Response(200, content=body, request=httpx.Request("GET", url)))
    with patch.object(publish_dispatch, "fetch_media", client):
        assert await publish_dispatch._load_linkedin_image("https://cdn/a.jpg") == (body, "image/jpeg")


async def test_organization_target_without_org_id_fails_plainly():
    leg, pool, _ = _three_image_leg()
    mocks = _li_mocks()
    result, repo = await _run(leg, pool, mocks, creds={"access_token": "secret-token", "target": "organization"})
    assert result.startswith("This LinkedIn connection is set to post to an organization page")
    assert repo.failures[-1]["reason"] == result
    mocks["author"].assert_not_awaited()
    mocks["upload_image"].assert_not_awaited()


async def test_whitespace_alt_text_is_not_sent():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.response = httpx.Response(
        201, headers={"x-restli-id": "urn:li:share:5"}, request=httpx.Request("POST", "https://li")
    )
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        await linkedin.create_multi_image_post("tok", "urn:li:person:1", "Hi", [("urn:li:image:1", "   ")])
    assert _FakeClient.calls[0][2]["content"]["multiImage"]["images"] == [{"id": "urn:li:image:1"}]


@pytest.mark.parametrize(
    "url,ok",
    [("https://cdn.example.com?x=1", True), ("https://cdn/a.jfif", True), ("https://cdn/a.jpe", True)],
)
def test_url_format_check_edge_cases(url, ok):
    from app.services.platform_limits import linkedin_multi_image_url_supported

    assert linkedin_multi_image_url_supported(url) is ok


async def test_gate_skips_bad_refs_and_non_images_and_names_other_types():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    ids = [uuid.uuid4() for _ in range(3)]
    pool = [
        _media(ids[0], "https://cdn/a.bmp"),
        _media(ids[1], "https://cdn/b.mp4", media_type="video"),
        _media(ids[2], "https://cdn/c.webp"),
    ]
    leg = _leg(["not-a-uuid", str(ids[0]), str(ids[1]), str(ids[2])], {"caption": "c"})
    with (
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
    ):
        problems = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert problems[0]["messages"] == [
        "Image 2 is not a JPG, PNG, or GIF file. LinkedIn Multi-image posts accept JPG, PNG, "
        "or GIF images, so replace it to publish on LinkedIn.",
        "Image 4 is a WEBP file. LinkedIn Multi-image posts accept JPG, PNG, or GIF images, "
        "so replace it to publish on LinkedIn.",
    ]


async def test_composer_state_shows_webp_inline_and_survives_lookup_failure():
    from app.routers.campaigns import build_post_format_state, post_format_file_messages
    from app.services.post_formats import available_formats

    leg, pool, _ = _three_image_leg()
    pool[1].url = "https://cdn/1.webp"
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        extra = await post_format_file_messages(AsyncMock(), uuid.uuid4(), "linkedin", leg)
    state = build_post_format_state("linkedin", available_formats("linkedin"), leg, extra_messages=extra)
    assert state.validation.valid is False
    assert state.validation.messages == [
        "Image 3 is a WEBP file. LinkedIn Multi-image posts accept JPG, PNG, or GIF images, "
        "so replace it to publish on LinkedIn."
    ]
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(side_effect=RuntimeError("db"))):
        assert await post_format_file_messages(AsyncMock(), uuid.uuid4(), "linkedin", leg) == []
    assert await post_format_file_messages(AsyncMock(), uuid.uuid4(), "x", leg) == []


async def test_recorded_post_is_stamped_before_validation_even_after_an_edit():
    """FN-10: a live post is never marked failed because the selection changed since."""
    leg, pool, _ = _three_image_leg()
    failing = _li_mocks()
    failing["create_multi_image_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 400, "down"))
    _, repo = await _run(leg, pool, failing)
    progress = list(leg.meta["publish_progress"])
    leg.meta = {"publish_progress": progress + [
        {"step": "li_multi_image_post_old", "ref": "urn:li:share:9", "done_at": progress[0]["done_at"]}
    ]}
    leg.media_refs = [str(uuid.uuid4())]  # now invalid: one image, not in the pool

    later = _li_mocks()
    result, repo = await _run(leg, [], later, repo=repo)
    assert result == "already_published"
    for mock in later.values():
        mock.assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp and stamp[-1]["platform_post_id"] == "urn:li:share:9"
