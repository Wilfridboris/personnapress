"""Tests for Story 28.3: publish an Instagram Carousel.

Covers the thin Meta integration calls, the registered ``(instagram, carousel)``
step and its bounded readiness poll, the engine's generic ``refs_from`` ref
injection, the carousel step plan and progress pruning, the carousel publisher
end to end through the real engine (only the repository writers and the Meta
HTTP calls are mocked), dispatcher routing in both chains, and the per-image
alt text limit. No live API calls.
"""
import json
import uuid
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
from app.services.publish_dispatch import PublishStepResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resp(status=200, body=None):
    return httpx.Response(status, json=body if body is not None else {}, request=httpx.Request("POST", "https://x"))


class _FakeClient:
    """Minimal httpx.AsyncClient stand-in recording the single call made."""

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
    _FakeClient.response = _resp(200, {"id": "c1"})
    with patch("app.integrations.meta.httpx.AsyncClient", _FakeClient):
        yield _FakeClient


def _media(item_id, url, media_type="image"):
    item = MediaItem(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=url, media_type=media_type, position=0,
    )
    item.id = item_id
    return item


def _carousel_leg(refs, content, *, meta=None, status=CampaignPostStatus.pending, created_at=None):
    leg = CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform="instagram",
        post_format=PostFormat.carousel,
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
    c.instagram_caption = "IG text"
    c.linkedin_post = "LI text"
    return c


CREDS = {"instagram_user_id": "ig-1", "page_access_token": "secret-token"}


# ---------------------------------------------------------------------------
# Thin Meta integration calls (one external call each)
# ---------------------------------------------------------------------------

async def test_create_carousel_item_posts_is_carousel_item_and_alt_text(fake_http):
    from app.integrations import meta

    ref = await meta.create_instagram_carousel_item("ig-1", "tok", "https://cdn/a.jpg", "A cat")
    assert ref == "c1"
    assert len(fake_http.calls) == 1
    method, url, data = fake_http.calls[0]
    assert method == "POST" and url.endswith("/ig-1/media")
    assert data["is_carousel_item"] == "true"
    assert data["image_url"] == "https://cdn/a.jpg"
    assert data["alt_text"] == "A cat"
    assert "caption" not in data


async def test_create_carousel_item_omits_blank_alt_text(fake_http):
    from app.integrations import meta

    await meta.create_instagram_carousel_item("ig-1", "tok", "https://cdn/a.jpg", "  ")
    assert "alt_text" not in fake_http.calls[0][2]


async def test_create_carousel_container_joins_children_in_order(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"id": "parent"})
    ref = await meta.create_instagram_carousel_container("ig-1", "tok", ["c2", "c1", "c3"], "Hello")
    assert ref == "parent"
    data = fake_http.calls[0][2]
    assert data["media_type"] == "CAROUSEL"
    assert data["children"] == "c2,c1,c3"
    assert data["caption"] == "Hello"


async def test_container_status_and_publish(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(200, {"status_code": "IN_PROGRESS"})
    assert await meta.get_instagram_container_status("parent", "tok") == "IN_PROGRESS"
    assert fake_http.calls[0][2]["fields"] == "status_code"

    fake_http.response = _resp(200, {"id": "media-9"})
    assert await meta.publish_instagram_container("ig-1", "tok", "parent") == "media-9"
    assert fake_http.calls[1][2]["creation_id"] == "parent"


async def test_integration_errors_raise_platform_error(fake_http):
    from app.integrations import meta

    fake_http.response = _resp(400, {"error": {"message": "Bad image"}})
    with pytest.raises(PlatformError) as exc:
        await meta.create_instagram_carousel_item("ig-1", "tok", "https://cdn/a.png")
    assert exc.value.message == "Bad image"

    fake_http.response = _resp(200, {})
    with pytest.raises(PlatformError):
        await meta.publish_instagram_container("ig-1", "tok", "parent")


# ---------------------------------------------------------------------------
# Registered step and bounded readiness poll
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_dispatches_each_action():
    from app.services import publish_dispatch
    from app.services.publish_dispatch import resolve_step

    step = resolve_step("instagram", PostFormat.carousel)
    base = {"access_token": "tok", "instagram_user_id": "ig-1"}
    with (
        patch.object(publish_dispatch.meta_integration, "create_instagram_carousel_item", AsyncMock(return_value="c1")) as item,
        patch.object(publish_dispatch.meta_integration, "create_instagram_carousel_container", AsyncMock(return_value="p1")) as parent,
        patch.object(publish_dispatch.meta_integration, "get_instagram_container_status", AsyncMock(return_value="FINISHED")),
        patch.object(publish_dispatch.meta_integration, "publish_instagram_container", AsyncMock(return_value="m1")) as pub,
    ):
        assert await step(action="item", image_url="https://cdn/a.jpg", alt_text="Alt", **base) == PublishStepResult(ref="c1")
        result = await step(action="container", children=["c1", "c2"], caption="Cap", **base)
        assert result.ref == "p1" and result.extra == {"children": ["c1", "c2"]}
        ready = await step(action="await_ready", creation_id="p1", **base)
        assert ready.ref == "p1" and ready.extra == {"status_code": "FINISHED"}
        assert (await step(action="publish", creation_id="p1", **base)).ref == "m1"
    item.assert_awaited_once_with("ig-1", "tok", "https://cdn/a.jpg", "Alt")
    parent.assert_awaited_once_with("ig-1", "tok", ["c1", "c2"], "Cap")
    pub.assert_awaited_once_with("ig-1", "tok", "p1")


async def test_step_rejects_unknown_action_and_missing_inputs():
    from app.services.publish_dispatch import instagram_carousel_step

    base = {"access_token": "tok", "instagram_user_id": "ig-1"}
    for kwargs in (
        {"action": "bogus"},
        {"action": "item"},
        {"action": "container", "children": []},
        {"action": "await_ready"},
        {"action": "publish"},
    ):
        with pytest.raises(ValueError):
            await instagram_carousel_step(**base, **kwargs)


async def test_await_ready_polls_until_finished_with_bounded_sleeps():
    from app.services import publish_dispatch

    status = AsyncMock(side_effect=["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
    sleep = AsyncMock()
    with (
        patch.object(publish_dispatch.meta_integration, "get_instagram_container_status", status),
        patch.object(publish_dispatch.asyncio, "sleep", sleep),
    ):
        assert await publish_dispatch._await_instagram_container_ready("p1", "tok") == "FINISHED"
    assert status.await_count == 3
    # First check is immediate; later checks wait the named interval.
    assert sleep.await_count == 2
    sleep.assert_awaited_with(publish_dispatch.INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS)


@pytest.mark.parametrize("terminal", ["ERROR", "EXPIRED", "PUBLISHED"])
async def test_await_ready_raises_plain_error_on_terminal_status(terminal):
    from app.services import publish_dispatch

    with (
        patch.object(publish_dispatch.meta_integration, "get_instagram_container_status", AsyncMock(return_value=terminal)),
        patch.object(publish_dispatch.asyncio, "sleep", AsyncMock()),
    ):
        with pytest.raises(PlatformError) as exc:
            await publish_dispatch._await_instagram_container_ready("p1", "tok")
    assert exc.value.platform == "instagram"
    assert "Instagram" in exc.value.message
    assert "—" not in exc.value.message and "--" not in exc.value.message


async def test_await_ready_times_out_after_max_checks():
    from app.services import publish_dispatch

    status = AsyncMock(return_value="IN_PROGRESS")
    with (
        patch.object(publish_dispatch.meta_integration, "get_instagram_container_status", status),
        patch.object(publish_dispatch.asyncio, "sleep", AsyncMock()),
    ):
        with pytest.raises(PlatformError) as exc:
            await publish_dispatch._await_instagram_container_ready("p1", "tok")
    assert isinstance(exc.value, publish_dispatch.InstagramCarouselError)
    assert exc.value.message == "The Instagram carousel did not finish processing in time. Try publishing again."
    assert status.await_count == publish_dispatch.INSTAGRAM_CONTAINER_POLL_MAX_CHECKS
    # Meta: check about once per minute for no more than 5 minutes.
    assert publish_dispatch.INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS == 60
    assert (publish_dispatch.INSTAGRAM_CONTAINER_POLL_MAX_CHECKS - 1) * 60 <= 300


# ---------------------------------------------------------------------------
# Engine: generic refs_from injection
# ---------------------------------------------------------------------------

def _engine_patches(step, existing=None, progress_sink=None):
    async def _capture(session, **kwargs):
        if progress_sink is not None:
            progress_sink.append([dict(r) for r in kwargs["progress"]])

    return (
        patch("app.services.publishing.resolve_step", return_value=step),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock()),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=existing)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=_capture)),
        patch("app.services.publishing.clear_publish_failure", AsyncMock()),
    )


async def test_refs_from_injects_single_and_list_refs_in_order():
    from app.services import publishing

    step = AsyncMock(side_effect=[
        PublishStepResult(ref="a"), PublishStepResult(ref="b"), PublishStepResult(ref="p"), PublishStepResult(ref="m"),
    ])
    calls = [
        {"name": "i0", "kwargs": {"n": 0}},
        {"name": "i1", "kwargs": {"n": 1}},
        {"name": "parent", "kwargs": {}, "refs_from": {"children": ["i1", "i0"]}},
        {"name": "pub", "kwargs": {}, "refs_from": {"creation_id": "parent"}},
    ]
    p = _engine_patches(step)
    with p[0], p[1], p[2], p[3], p[4]:
        await publishing.run_resumable_publish(
            AsyncMock(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram",
            post_format=PostFormat.carousel, content={"caption": ""}, step_calls=calls,
        )
    assert step.await_args_list[2].kwargs == {"children": ["b", "a"]}
    assert step.await_args_list[3].kwargs == {"creation_id": "p"}


async def test_refs_from_uses_recorded_refs_on_resume():
    from app.services import publishing

    existing = MagicMock()
    existing.meta = {"publish_progress": [
        {"step": "i0", "ref": "a", "done_at": "2026-11-30T00:00:00"},
        {"step": "parent", "ref": "p", "done_at": "2026-11-30T00:00:01"},
    ]}
    existing.status = "pending"
    step = AsyncMock(return_value=PublishStepResult(ref="m"))
    calls = [
        {"name": "i0", "kwargs": {}},
        {"name": "parent", "kwargs": {}, "refs_from": {"children": ["i0"]}},
        {"name": "pub", "kwargs": {"x": 1}, "refs_from": {"creation_id": "parent"}},
    ]
    p = _engine_patches(step, existing=existing)
    with p[0], p[1], p[2], p[3], p[4]:
        await publishing.run_resumable_publish(
            AsyncMock(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram",
            post_format=PostFormat.carousel, content={"caption": ""}, step_calls=calls,
        )
    step.assert_awaited_once_with(x=1, creation_id="p")


@pytest.mark.parametrize(
    "refs_from",
    [
        {"children": ["later"]},
        {"creation_id": "self"},
        {"children": []},
        {"children": "missing"},
        # An injected kwarg must not silently overwrite a static kwarg.
        {"static": "first"},
    ],
)
async def test_refs_from_must_name_earlier_steps_before_any_write(refs_from):
    from app.services import publishing

    upsert = AsyncMock()
    calls = [
        {"name": "first", "kwargs": {}},
        {"name": "self", "kwargs": {"static": 1}, "refs_from": refs_from},
        {"name": "later", "kwargs": {}},
    ]
    with patch("app.services.publishing.upsert_campaign_post", upsert):
        with pytest.raises(ValueError):
            await publishing.run_resumable_publish(
                AsyncMock(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram",
                post_format=PostFormat.carousel, content={"caption": ""}, step_calls=calls,
            )
    upsert.assert_not_awaited()


# ---------------------------------------------------------------------------
# Plan building and progress pruning
# ---------------------------------------------------------------------------

IMAGES = [("m1", "https://cdn/1.jpg", "First"), ("m2", "https://cdn/2.jpg", None)]


def test_step_plan_order_refs_and_no_token_in_names():
    from app.services.publishing import build_instagram_carousel_step_calls

    calls = build_instagram_carousel_step_calls(
        access_token="secret-token", instagram_user_id="ig-1", images=IMAGES, caption="Cap",
    )
    actions = [c["kwargs"]["action"] for c in calls]
    assert actions == ["item", "item", "container", "await_ready", "publish"]
    assert calls[0]["kwargs"]["image_url"] == "https://cdn/1.jpg"
    assert calls[0]["kwargs"]["alt_text"] == "First"
    assert calls[1]["kwargs"]["alt_text"] is None
    assert calls[2]["refs_from"] == {"children": [calls[0]["name"], calls[1]["name"]]}
    assert calls[2]["kwargs"]["caption"] == "Cap"
    assert calls[3]["refs_from"] == {"creation_id": calls[2]["name"]}
    assert calls[4]["refs_from"] == {"creation_id": calls[2]["name"]}
    assert calls[4]["name"].startswith("ig_carousel_publish_")
    assert all("secret-token" not in c["name"] for c in calls)
    assert len({c["name"] for c in calls}) == len(calls)


@pytest.mark.parametrize(
    "images, caption",
    [
        (list(reversed(IMAGES)), "Cap"),
        ([IMAGES[0], ("m2", "https://cdn/2.jpg", "New alt")], "Cap"),
        (IMAGES, "Other caption"),
    ],
)
def test_any_edit_changes_every_step_name(images, caption):
    from app.services.publishing import build_instagram_carousel_step_calls

    base = build_instagram_carousel_step_calls(access_token="t", instagram_user_id="ig", images=IMAGES, caption="Cap")
    edited = build_instagram_carousel_step_calls(access_token="t", instagram_user_id="ig", images=images, caption=caption)
    assert not ({c["name"] for c in base} & {c["name"] for c in edited})


def test_reconnected_account_changes_every_step_name():
    from app.services.publishing import build_instagram_carousel_step_calls

    a = build_instagram_carousel_step_calls(access_token="t", instagram_user_id="ig-1", images=IMAGES, caption="Cap")
    b = build_instagram_carousel_step_calls(access_token="t", instagram_user_id="ig-2", images=IMAGES, caption="Cap")
    assert not ({c["name"] for c in a} & {c["name"] for c in b})


def test_same_plan_is_stable_and_token_independent():
    from app.services.publishing import build_instagram_carousel_step_calls

    a = build_instagram_carousel_step_calls(access_token="t1", instagram_user_id="ig", images=IMAGES, caption="Cap")
    b = build_instagram_carousel_step_calls(access_token="t2", instagram_user_id="ig", images=IMAGES, caption="Cap")
    assert [c["name"] for c in a] == [c["name"] for c in b]


def _rec(step, age_hours=0.0, now=None):
    now = now or utcnow()
    return {"step": step, "ref": f"ref-{step}", "done_at": (now - timedelta(hours=age_hours)).isoformat()}


def test_prune_drops_out_of_plan_records_and_keeps_fresh_ones():
    from app.services.publishing import prune_instagram_carousel_progress

    now = utcnow()
    progress = [_rec("ig_carousel_item_0_old", 1, now), _rec("ig_carousel_item_0_new", 1, now)]
    assert prune_instagram_carousel_progress(progress, {"ig_carousel_item_0_new"}, now) == [progress[1]]


def test_prune_rebuilds_whole_plan_when_any_record_is_stale_or_unreadable():
    from app.services.publishing import prune_instagram_carousel_progress

    now = utcnow()
    plan = {"ig_carousel_item_0_x", "ig_carousel_container_x"}
    stale = [_rec("ig_carousel_item_0_x", 23.5, now), _rec("ig_carousel_container_x", 1, now)]
    assert prune_instagram_carousel_progress(stale, plan, now) == []
    unreadable = [{"step": "ig_carousel_item_0_x", "ref": "r", "done_at": "not a time"}]
    assert prune_instagram_carousel_progress(unreadable, plan, now) == []
    aware = [{"step": "ig_carousel_item_0_x", "ref": "r", "done_at": (datetime.now().astimezone()).isoformat()}]
    assert prune_instagram_carousel_progress(aware, plan, now) == aware


def test_prune_never_drops_a_recorded_publish_by_age():
    from app.services.publishing import prune_instagram_carousel_progress

    now = utcnow()
    plan = {"ig_carousel_container_x", "ig_carousel_publish_x"}
    progress = [_rec("ig_carousel_container_x", 48, now), _rec("ig_carousel_publish_x", 47, now)]
    assert prune_instagram_carousel_progress(progress, plan, now) == progress


# ---------------------------------------------------------------------------
# Carousel publisher through the real engine and registered step
# ---------------------------------------------------------------------------

class _Repo:
    """In-memory stand-in for the campaign_posts writers the engine uses."""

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


def _publisher_patches(repo, pool, meta_mocks):
    patches = [
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
        patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
        patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
        patch("app.services.publishing.clear_publish_failure", AsyncMock()),
        patch("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=pool)),
        patch("app.services.publish_dispatch.asyncio.sleep", AsyncMock()),
    ]
    for name, mock in meta_mocks.items():
        patches.append(patch(f"app.integrations.meta.{name}", mock))
    return patches


def _meta_mocks(item_refs=("c1", "c2", "c3"), status="FINISHED"):
    return {
        "create_instagram_carousel_item": AsyncMock(side_effect=list(item_refs)),
        "create_instagram_carousel_container": AsyncMock(return_value="parent-1"),
        "get_instagram_container_status": AsyncMock(return_value=status),
        "publish_instagram_container": AsyncMock(return_value="media-1"),
        "fetch_instagram_permalink": AsyncMock(return_value="https://www.instagram.com/p/abc/"),
        "publish_instagram_feed_post": AsyncMock(),
    }


async def _run_publisher(leg, pool, meta_mocks, repo=None):
    from contextlib import ExitStack

    from app.services.publishing import _publish_instagram_carousel

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        for p in _publisher_patches(repo, pool, meta_mocks):
            stack.enter_context(p)
        result = await _publish_instagram_carousel(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


def _three_image_leg(**kwargs):
    ids = [uuid.uuid4() for _ in range(3)]
    pool = [_media(i, f"https://cdn/{n}.jpg") for n, i in enumerate(ids)]
    refs = [str(ids[2]), str(ids[0]), str(ids[1])]
    content = {
        "caption": "Swipe through",
        "slides": [{"caption": "Third image first"}, {"caption": None}, {"caption": "  "}],
    }
    return _carousel_leg(refs, content, **kwargs), pool, ids


async def test_happy_path_publishes_in_media_refs_order_and_stamps_published():
    leg, pool, ids = _three_image_leg()
    mocks = _meta_mocks()
    result, repo = await _run_publisher(leg, pool, mocks)

    assert result == "success"
    items = mocks["create_instagram_carousel_item"].await_args_list
    assert [c.args[2] for c in items] == ["https://cdn/2.jpg", "https://cdn/0.jpg", "https://cdn/1.jpg"]
    # Slide captions become alt text; blank ones are omitted.
    assert [c.args[3] for c in items] == ["Third image first", None, None]
    mocks["create_instagram_carousel_container"].assert_awaited_once_with(
        "ig-1", "secret-token", ["c1", "c2", "c3"], "Swipe through"
    )
    mocks["get_instagram_container_status"].assert_awaited_once_with("parent-1", "secret-token")
    mocks["publish_instagram_container"].assert_awaited_once_with("ig-1", "secret-token", "parent-1")
    mocks["publish_instagram_feed_post"].assert_not_awaited()

    final = repo.progress_writes[-1]
    assert [r["ref"] for r in final] == ["c1", "c2", "c3", "parent-1", "parent-1", "media-1"]
    assert all(set(r) - {"posted"} == {"step", "ref", "done_at"} for r in final)
    assert "secret-token" not in json.dumps(repo.progress_writes)

    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "media-1"
    assert stamp[0]["permalink"] == "https://www.instagram.com/p/abc/"
    assert stamp[0]["post_format"] == "carousel"
    assert repo.failures == []


async def test_retry_after_parent_failure_does_not_recreate_children():
    leg, pool, _ = _three_image_leg()
    failing = _meta_mocks()
    failing["create_instagram_carousel_container"] = AsyncMock(
        side_effect=PlatformError("instagram", 500, "temporary")
    )
    result, repo = await _run_publisher(leg, pool, failing)
    assert result == "instagram returned 500: temporary"
    assert repo.failures and repo.failures[-1]["post_format"] == "carousel"
    assert "secret-token" not in repo.failures[-1]["reason"]
    assert len(leg.meta["publish_progress"]) == 3

    retry = _meta_mocks()
    result, repo = await _run_publisher(leg, pool, retry, repo=repo)
    assert result == "success"
    retry["create_instagram_carousel_item"].assert_not_awaited()
    retry["create_instagram_carousel_container"].assert_awaited_once_with(
        "ig-1", "secret-token", ["c1", "c2", "c3"], "Swipe through"
    )
    retry["publish_instagram_container"].assert_awaited_once()


async def test_retry_after_recorded_publish_never_publishes_twice():
    leg, pool, _ = _three_image_leg()
    first = _meta_mocks()
    await _run_publisher(leg, pool, first)

    again = _meta_mocks()
    result, _ = await _run_publisher(leg, pool, again)
    # FN-10: the recorded publish is stamped from the locked row, before any work.
    assert result == "already_published"
    for mock in again.values():
        if mock is not again["fetch_instagram_permalink"]:
            mock.assert_not_awaited()


async def test_edited_selection_before_retry_rebuilds_containers():
    leg, pool, _ = _three_image_leg()
    failing = _meta_mocks()
    failing["get_instagram_container_status"] = AsyncMock(return_value="ERROR")
    result, repo = await _run_publisher(leg, pool, failing)
    # Container states are reported in plain language, without a status code.
    assert result == "Instagram could not process the carousel images."

    leg.media_refs = list(reversed(leg.media_refs))
    leg.content = {"caption": "Swipe through", "slides": [{"caption": None}] * 3}
    retry = _meta_mocks(item_refs=("d1", "d2", "d3"))
    result, repo = await _run_publisher(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["create_instagram_carousel_item"].await_count == 3
    retry["create_instagram_carousel_container"].assert_awaited_once_with(
        "ig-1", "secret-token", ["d1", "d2", "d3"], "Swipe through"
    )
    # The pruned write happened before the engine ran: old records are gone.
    assert all(r["ref"] not in {"c1", "c2", "c3"} for r in leg.meta["publish_progress"])


@pytest.mark.parametrize("dead", ["ERROR", "EXPIRED"])
async def test_retry_after_dead_container_with_unchanged_selection_rebuilds_containers(dead):
    """FN-3: an ERROR or EXPIRED parent is never polled again on retry."""
    leg, pool, _ = _three_image_leg()
    failing = _meta_mocks()
    failing["get_instagram_container_status"] = AsyncMock(return_value=dead)
    result, repo = await _run_publisher(leg, pool, failing)
    assert result in {
        "Instagram could not process the carousel images.",
        "The Instagram carousel expired before it was published.",
    }
    # The dead containers were dropped before the failure was recorded.
    assert leg.meta["publish_progress"] == []

    retry = _meta_mocks(item_refs=("d1", "d2", "d3"))
    retry["create_instagram_carousel_container"] = AsyncMock(return_value="parent-2")
    result, _ = await _run_publisher(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["create_instagram_carousel_item"].await_count == 3
    retry["get_instagram_container_status"].assert_awaited_once_with("parent-2", "secret-token")


async def test_timeout_keeps_recorded_containers_for_the_next_check():
    leg, pool, _ = _three_image_leg()
    slow = _meta_mocks(status="IN_PROGRESS")
    await _run_publisher(leg, pool, slow)
    assert [r["ref"] for r in leg.meta["publish_progress"]] == ["c1", "c2", "c3", "parent-1"]


async def test_stale_unpublished_containers_are_rebuilt():
    leg, pool, _ = _three_image_leg()
    failing = _meta_mocks()
    failing["publish_instagram_container"] = AsyncMock(side_effect=PlatformError("instagram", 500, "down"))
    await _run_publisher(leg, pool, failing)
    old = datetime(2026, 1, 1).isoformat()
    leg.meta = {"publish_progress": [{**r, "done_at": old} for r in leg.meta["publish_progress"]]}

    retry = _meta_mocks(item_refs=("n1", "n2", "n3"))
    result, _ = await _run_publisher(leg, pool, retry)
    assert result == "success"
    assert retry["create_instagram_carousel_item"].await_count == 3
    retry["get_instagram_container_status"].assert_awaited_once()


async def test_publish_recorded_for_older_plan_returns_already_published_and_stamps_leg():
    leg, pool, _ = _three_image_leg(
        meta={"publish_progress": [{"step": "ig_carousel_publish_oldplan", "ref": "media-0", "done_at": "2026-11-29T00:00:00"}]}
    )
    mocks = _meta_mocks()
    result, repo = await _run_publisher(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_instagram_carousel_item"].assert_not_awaited()
    mocks["publish_instagram_container"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "media-0"
    assert stamp[0]["permalink"] == "https://www.instagram.com/p/abc/"
    assert repo.failures == []


async def test_published_leg_is_never_revalidated_or_reposted():
    # Media edited after publishing would otherwise fail validation and flip a
    # live leg to failed.
    ids = [uuid.uuid4()]
    leg = _carousel_leg([str(ids[0])], {"caption": "c"}, status=CampaignPostStatus.published)
    mocks = _meta_mocks()
    result, repo = await _run_publisher(leg, [], mocks)
    assert result == "already_published"
    assert repo.failures == []
    assert repo.upserts == []
    for mock in mocks.values():
        mock.assert_not_awaited()


async def test_unexpected_error_reports_plain_reason_without_internals():
    leg, pool, _ = _three_image_leg()
    mocks = _meta_mocks()
    mocks["create_instagram_carousel_container"] = AsyncMock(side_effect=RuntimeError("db pool exhausted at 0x1f"))
    result, repo = await _run_publisher(leg, pool, mocks)
    assert result == "Instagram Carousel publishing failed unexpectedly. Try publishing again."
    assert repo.failures[-1]["reason"] == result


@pytest.mark.parametrize("count", [1, 11, 21])
async def test_out_of_range_count_fails_before_any_meta_call(count):
    ids = [uuid.uuid4() for _ in range(count)]
    leg = _carousel_leg([str(i) for i in ids], {"caption": "c"})
    mocks = _meta_mocks()
    result, repo = await _run_publisher(leg, [_media(i, "https://cdn/x.jpg") for i in ids], mocks)
    assert "between 2 and 10" in result or "at most 10" in result
    mocks["create_instagram_carousel_item"].assert_not_awaited()
    assert repo.failures[-1]["platform"] == "instagram"


async def test_alt_text_over_limit_fails_before_any_meta_call():
    leg, pool, _ = _three_image_leg()
    leg.content = {"caption": "c", "slides": [{"caption": "a" * 1001}, {"caption": None}, {"caption": None}]}
    mocks = _meta_mocks()
    result, _ = await _run_publisher(leg, pool, mocks)
    assert result == "The caption for image 1 is over the 1000 character limit."
    mocks["create_instagram_carousel_item"].assert_not_awaited()


async def test_missing_pool_item_fails_with_plain_reason():
    leg, pool, _ = _three_image_leg()
    mocks = _meta_mocks()
    result, repo = await _run_publisher(leg, pool[:2], mocks)
    assert result == "An image in this Instagram Carousel is no longer available."
    assert repo.failures[-1]["reason"] == result
    mocks["create_instagram_carousel_item"].assert_not_awaited()


async def test_non_image_pool_item_fails_with_plain_reason():
    leg, pool, _ = _three_image_leg()
    pool[0].media_type = "video"
    mocks = _meta_mocks()
    result, _ = await _run_publisher(leg, pool, mocks)
    assert result == "An Instagram Carousel can only include images."
    mocks["create_instagram_carousel_item"].assert_not_awaited()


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


async def test_dispatch_publish_routes_active_carousel_and_skips_feed():
    from app.services.publishing import dispatch_publish

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_carousel", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"instagram": "success"}
    pub.assert_awaited_once()
    assert pub.await_args.args[3] is leg
    assert pub.await_args.args[2]["instagram_user_id"] == "ig-1"
    feed.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_carousel():
    from app.services.publishing import dispatch_publish_for_platform

    leg, _, _ = _three_image_leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_instagram_carousel", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock()) as feed,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "instagram")
    assert results == {"instagram": "success"}
    pub.assert_awaited_once()
    feed.assert_not_awaited()


async def test_stray_carousel_row_next_to_active_feed_row_keeps_feed_path():
    from app.services.publishing import dispatch_publish

    feed_row = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram",
        post_format=PostFormat.feed, content={"text": "IG text"}, status=CampaignPostStatus.pending,
    )
    feed_row.created_at = datetime(2026, 1, 1)
    stray, _, _ = _three_image_leg(created_at=datetime(2026, 2, 1))
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([feed_row, stray]))),
        patch("app.services.publishing._publish_instagram_carousel", AsyncMock()) as pub,
        patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock(return_value="m")) as feed,
        patch("app.services.publishing._capture_meta_post", AsyncMock()),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"instagram": "success"}
    pub.assert_not_awaited()
    feed.assert_awaited_once()


async def test_publish_gate_accepts_valid_carousel():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    leg, _, _ = _three_image_leg()
    with patch(
        "app.services.pre_publish_validation.list_campaign_posts_for_campaign",
        AsyncMock(return_value=[leg]),
    ):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []


# ---------------------------------------------------------------------------
# Per-image alt text limit
# ---------------------------------------------------------------------------

def test_slide_caption_limits_and_hints():
    from app.services.platform_limits import (
        INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS,
        slide_caption_hint,
        slide_caption_limit,
    )

    assert INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS == 1000
    assert slide_caption_limit("instagram", PostFormat.carousel) == 1000
    assert slide_caption_limit("x", "multi_image") == 280
    # Story 28.5: LinkedIn per-image text is the image altText (4,086).
    assert slide_caption_limit("linkedin", "multi_image") == 4086
    assert slide_caption_limit("linkedin", "feed") == 3000
    hint = slide_caption_hint("instagram", "carousel")
    assert "alt text" in hint
    assert "—" not in hint and "--" not in hint and "!" not in hint
    # Story 28.4: X Multi-image has its own entry (per-image text is not published).
    assert slide_caption_hint("x", "multi_image") is not None


def test_validate_instagram_alt_text_boundary():
    from app.services.pre_publish_validation import validate_post

    refs = ["a", "b"]
    ok = {"caption": "c", "slides": [{"caption": "a" * 1000}, {"caption": None}]}
    assert validate_post("instagram", "carousel", ok, refs) == []
    over = {"caption": "c", "slides": [{"caption": None}, {"caption": "a" * 1001}]}
    assert validate_post("instagram", "carousel", over, refs) == [
        "The caption for image 2 is over the 1000 character limit."
    ]


async def test_resume_at_the_ready_step_commits_before_the_wait():
    """FN-5: a retry that resumes at the readiness wait holds no row lock through it.

    The publisher and engine read the leg FOR UPDATE; the engine's claim
    renewal commits right before each step, so the transaction holding that
    lock ends before the (possibly minutes long) status polling starts.
    """
    from contextlib import ExitStack

    from app.services.publishing import _publish_instagram_carousel

    leg, pool, _ = _three_image_leg()
    failing = _meta_mocks()
    failing["get_instagram_container_status"] = AsyncMock(return_value="IN_PROGRESS")
    await _run_publisher(leg, pool, failing)
    assert len(leg.meta["publish_progress"]) == 4  # items and parent recorded, wait timed out

    events: list[str] = []
    db = AsyncMock()
    db.commit = AsyncMock(side_effect=lambda: events.append("commit"))

    async def status(*args, **kwargs):
        events.append("status")
        return "FINISHED"

    retry = _meta_mocks()
    retry["get_instagram_container_status"] = AsyncMock(side_effect=status)
    repo = _Repo(leg)
    with ExitStack() as stack:
        for p in _publisher_patches(repo, pool, retry):
            stack.enter_context(p)
        result = await _publish_instagram_carousel(db, _campaign(), dict(CREDS), leg)
    assert result == "success"
    assert "status" in events
    assert "commit" in events[: events.index("status")]


async def test_recorded_publish_is_stamped_before_validation_even_after_an_edit():
    """FN-10: a live carousel is never marked failed because its selection changed since."""
    leg, pool, _ = _three_image_leg()
    await _run_publisher(leg, pool, _meta_mocks())
    leg.media_refs = [str(uuid.uuid4())]  # one image (out of range) and not in the pool

    later = _meta_mocks()
    repo = _Repo(leg)
    result, repo = await _run_publisher(leg, [], later, repo=repo)
    assert result == "already_published"
    assert repo.failures == []
    for name, mock in later.items():
        if name != "fetch_instagram_permalink":
            mock.assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert stamp and stamp[-1]["platform_post_id"] == "media-1"
