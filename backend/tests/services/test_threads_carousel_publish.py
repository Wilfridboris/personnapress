"""Tests for Story 29.10 (part 2): publish a Threads Carousel of images and videos.

Covers the registered ``(threads, carousel)`` step (items, the single
readiness check over every item, the parent, its status, publish), the plan,
the publisher end to end through the real engine with Threads calls mocked,
routing in both dispatcher chains, the mixed selection model (selection PUT,
count range), per-item validation (video fit and image type), and the status
line decision. No live API calls.
"""
import json
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat
from tests.services.test_threads_video_publish import READY_META, CREDS, _conn, _rows_getter


def _item(item_id, media_type="image", url=None, meta=None):
    ext = "png" if media_type == "image" else "mp4"
    item = MediaItem(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(),
        url=url or f"https://store.example.supabase.co/storage/v1/object/public/m/{item_id}.{ext}",
        media_type=media_type, position=0,
    )
    item.id = item_id
    item.meta = dict(READY_META if (meta is None and media_type == "video") else (meta or {}))
    return item


def _leg(refs, content=None, *, meta=None, status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="threads",
        post_format=PostFormat.carousel, media_refs=list(refs),
        content=dict(content if content is not None else {"caption": "Look", "slides": [{} for _ in refs]}),
        status=status, meta=dict(meta or {}),
    )


def _mixed_leg(**kwargs):
    image_id, video_id = uuid.uuid4(), uuid.uuid4()
    pool = [_item(image_id), _item(video_id, "video")]
    return _leg([str(image_id), str(video_id)], **kwargs), pool


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.threads_post = "Threads text"
    c.x_post = None
    return c


# ---------------------------------------------------------------------------
# Step
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_runs_each_action():
    from app.services import publish_dispatch as pd

    step = pd.resolve_step("threads", PostFormat.carousel)
    assert step is pd.threads_carousel_step
    assert pd.resolve_reconcile("threads", PostFormat.carousel) is not None
    with (
        patch("app.integrations.meta.create_threads_carousel_item", AsyncMock(return_value="i1")) as item,
        patch("app.integrations.meta.create_threads_carousel_container", AsyncMock(return_value="p1")) as parent,
        patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("FINISHED", ""))),
        patch("app.integrations.meta.publish_threads_container", AsyncMock(return_value="m1")),
    ):
        base = {"access_token": "t", "threads_user_id": "th"}
        assert (await step(action="item", media_type="VIDEO", media_url="u", **base)).ref == "i1"
        item.assert_awaited_once_with("th", "t", media_type="VIDEO", media_url="u")
        ready = await step(action="items_status", children=["i1", "i2"], **base)
        assert ready.extra["processing"] == "ready"
        assert (await step(action="container", children=["i1", "i2"], text="Hi", **base)).ref == "p1"
        parent.assert_awaited_once_with("th", "t", ["i1", "i2"], "Hi")
        assert (await step(action="status", creation_id="p1", **base)).extra["processing"] == "ready"
        assert (await step(action="publish", creation_id="p1", **base)).ref == "m1"
    for kwargs in (
        {"action": "bogus"}, {"action": "item", "media_type": "TEXT", "media_url": "u"},
        {"action": "items_status"}, {"action": "container"}, {"action": "status"}, {"action": "publish"},
    ):
        with pytest.raises(ValueError):
            await step(access_token="t", threads_user_id="th", **kwargs)


async def test_items_readiness_reports_the_slowest_item():
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    statuses = {"i1": ("FINISHED", ""), "i2": ("IN_PROGRESS", "")}
    read = AsyncMock(side_effect=lambda cid, tok: statuses[cid])
    with patch("app.integrations.meta.get_threads_container_status", read):
        res = await pd.threads_carousel_items_status(["i1", "i2"], "t")
    assert is_processing_pending(res)
    assert read.await_count == 2


async def test_items_readiness_keeps_waiting_on_temporary_read_failures():
    from app.services import publish_dispatch as pd
    from app.services.video_publish import is_processing_pending

    read = AsyncMock(side_effect=[("FINISHED", ""), PlatformError("threads", 503, "down")])
    with patch("app.integrations.meta.get_threads_container_status", read):
        assert is_processing_pending(await pd.threads_carousel_items_status(["i1", "i2"], "t"))
    read = AsyncMock(side_effect=[("FINISHED", ""), httpx.ReadTimeout("t")])
    with patch("app.integrations.meta.get_threads_container_status", read):
        assert is_processing_pending(await pd.threads_carousel_items_status(["i1", "i2"], "t"))
    read = AsyncMock(side_effect=PlatformError("threads", 400, "gone"))
    with patch("app.integrations.meta.get_threads_container_status", read):
        with pytest.raises(PlatformError):
            await pd.threads_carousel_items_status(["i1"], "t")


async def test_failed_item_names_its_position():
    from app.services import publish_dispatch as pd

    statuses = {"i1": ("FINISHED", ""), "i2": ("ERROR", "Unsupported codec")}
    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(side_effect=lambda c, t: statuses[c])):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_carousel_items_status(["i1", "i2"], "t")
    assert exc.value.container_status == "ERROR"
    assert "item 2 of the carousel" in exc.value.message
    assert exc.value.message.endswith("Threads said: Unsupported codec.")


async def test_failed_parent_uses_carousel_wording():
    from app.services import publish_dispatch as pd

    with patch("app.integrations.meta.get_threads_container_status", AsyncMock(return_value=("EXPIRED", ""))):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_carousel_step(action="status", access_token="t", threads_user_id="th", creation_id="p1")
    assert exc.value.message == "The Threads carousel expired before it was published. Publish it again."


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def _plan(**overrides):
    from app.services.publishing import build_threads_carousel_step_calls

    kwargs = dict(
        access_token="secret-token", threads_user_id="th-1",
        items=[("a", "IMAGE", "https://cdn/a.png"), ("b", "VIDEO", "https://cdn/b.mp4")], text="Hi",
    )
    kwargs.update(overrides)
    return build_threads_carousel_step_calls(**kwargs)


def test_plan_items_then_one_readiness_wait_then_parent_wait_publish():
    item_a, item_b, items_ready, container, ready, publish = _plan()
    assert item_a["kwargs"]["media_type"] == "IMAGE" and item_b["kwargs"]["media_type"] == "VIDEO"
    assert items_ready["processing_wait"] is True
    assert items_ready["refs_from"] == {"children": [item_a["name"], item_b["name"]]}
    assert container["refs_from"] == {"children": [item_a["name"], item_b["name"]]}
    assert not container.get("processing_wait") and not container.get("non_idempotent")
    assert ready["processing_wait"] is True and ready["refs_from"] == {"creation_id": container["name"]}
    assert publish["non_idempotent"] is True and publish["name"].startswith("th_carousel_publish_")
    assert all("secret-token" not in call["name"] for call in _plan())


def test_fingerprint_covers_order_items_account_and_text():
    base = _plan()[0]["name"]
    reordered = [("b", "VIDEO", "https://cdn/b.mp4"), ("a", "IMAGE", "https://cdn/a.png")]
    for change in ({"items": reordered}, {"threads_user_id": "th-2"}, {"text": "Other"}):
        assert _plan(**change)[0]["name"] != base
    assert _plan(access_token="x")[0]["name"] == base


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


def _mocks(item_status="FINISHED", parent_status="FINISHED"):
    counter = iter(range(1, 100))

    async def _status(container_id, token):
        return (parent_status, "") if container_id == "parent-1" else (item_status, "")

    return {
        "create_threads_carousel_item": AsyncMock(side_effect=lambda *a, **k: f"item-{next(counter)}"),
        "create_threads_carousel_container": AsyncMock(return_value="parent-1"),
        "get_threads_container_status": AsyncMock(side_effect=_status),
        "publish_threads_container": AsyncMock(return_value="media-1"),
        "fetch_threads_permalink": AsyncMock(return_value="https://www.threads.com/@acme/post/xyz"),
        "publish_threads_post": AsyncMock(),
    }


async def _run(leg, pool, mocks, repo=None):
    from app.services import video_publish
    from app.services.publishing import _publish_threads_carousel

    repo = repo or _Repo(leg)
    with ExitStack() as stack:
        stack.enter_context(patch.dict(video_publish._PLATFORM_WAIT_OVERRIDES, {"threads": {"initial_delay_seconds": 0}}))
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
        result = await _publish_threads_carousel(AsyncMock(), _campaign(), dict(CREDS), leg)
    return result, repo


async def test_happy_path_items_wait_parent_publish_and_capture():
    leg, pool = _mixed_leg()
    mocks = _mocks()
    result, repo = await _run(leg, pool, mocks)
    assert result == "success"
    calls = mocks["create_threads_carousel_item"].await_args_list
    assert [c.kwargs["media_type"] for c in calls] == ["IMAGE", "VIDEO"]
    assert [c.kwargs["media_url"] for c in calls] == [pool[0].url, pool[1].url]
    mocks["create_threads_carousel_container"].assert_awaited_once_with("th-1", "secret-token", ["item-1", "item-2"], "Look")
    mocks["publish_threads_container"].assert_awaited_once_with("th-1", "secret-token", "parent-1")
    mocks["publish_threads_post"].assert_not_awaited()
    assert "secret-token" not in json.dumps(repo.progress_writes)
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1 and stamp[0]["platform_post_id"] == "media-1"
    assert stamp[0]["permalink"] == "https://www.threads.com/@acme/post/xyz"
    assert stamp[0]["post_format"] == "carousel"


async def test_items_still_processing_hands_off_before_the_parent_exists():
    leg, pool = _mixed_leg()
    mocks = _mocks(item_status="IN_PROGRESS")
    with (
        patch("app.services.video_publish.sleep", AsyncMock()),
        patch("app.services.publishing._publish_halted", AsyncMock(return_value="processing")),
    ):
        result, repo = await _run(leg, pool, mocks)
    assert result == "processing"
    mocks["create_threads_carousel_container"].assert_not_awaited()
    mocks["publish_threads_container"].assert_not_awaited()


async def test_failed_item_drops_dead_containers_and_retry_rebuilds():
    leg, pool = _mixed_leg()
    result, repo = await _run(leg, pool, _mocks(item_status="ERROR"))
    assert result.startswith("Threads could not process item 1 of the carousel")
    assert leg.meta["publish_progress"] == []
    retry = _mocks()
    result, _ = await _run(leg, pool, retry, repo=repo)
    assert result == "success"
    assert retry["create_threads_carousel_item"].await_count == 2


async def test_unready_or_missing_item_fails_plainly_before_any_call():
    leg, pool = _mixed_leg()
    pool[1].meta = {"status": "pending"}
    mocks = _mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result.startswith("The video in item 2 of this Threads Carousel is not ready yet")
    result, _ = await _run(leg, pool[:1], mocks)
    assert result.startswith("Item 2 of this Threads Carousel is no longer available")
    mocks["create_threads_carousel_item"].assert_not_awaited()


async def test_count_and_text_rules_block_before_any_call():
    one = uuid.uuid4()
    mocks = _mocks()
    result, _ = await _run(_leg([str(one)]), [_item(one)], mocks)
    assert result == "A Threads Carousel needs between 2 and 20 items."
    leg, pool = _mixed_leg(content={"caption": "a" * 501, "slides": [{}, {}]})
    result, _ = await _run(leg, pool, mocks)
    assert "over the 500 character limit" in result
    mocks["create_threads_carousel_item"].assert_not_awaited()


async def test_item_notes_are_never_sent_and_never_block():
    leg, pool = _mixed_leg(content={"caption": "Look", "slides": [{"caption": "x" * 400}, {}]})
    mocks = _mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "success"
    for call in mocks["create_threads_carousel_item"].await_args_list:
        assert "x" * 400 not in json.dumps(call.kwargs)


async def test_rate_limit_is_plain():
    from app.integrations import meta

    leg, pool = _mixed_leg()
    mocks = _mocks()
    mocks["publish_threads_container"] = AsyncMock(side_effect=meta.ThreadsRefusedError(429, meta.THREADS_RATE_LIMIT_MESSAGE))
    result, _ = await _run(leg, pool, mocks)
    assert result == meta.THREADS_RATE_LIMIT_MESSAGE


async def test_recorded_publish_is_stamped():
    leg, pool = _mixed_leg(meta={"publish_progress": [{"step": "th_carousel_publish_old", "ref": "m0", "done_at": "2026-11-29T00:00:00"}]})
    mocks = _mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "already_published"
    mocks["create_threads_carousel_item"].assert_not_awaited()


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

async def test_both_dispatchers_route_the_active_carousel():
    from app.services.publishing import dispatch_publish, dispatch_publish_for_platform

    leg, _ = _mixed_leg()
    campaign = _campaign()
    common = [
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._refresh_threads_token_if_needed", AsyncMock(side_effect=lambda c, *a: c)),
    ]
    with ExitStack() as stack:
        for p in common:
            stack.enter_context(p)
        stack.enter_context(patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])))
        stack.enter_context(patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())))
        stack.enter_context(patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())))
        pub = stack.enter_context(patch("app.services.publishing._publish_threads_carousel", AsyncMock(return_value="success")))
        video = stack.enter_context(patch("app.services.publishing._publish_threads_video", AsyncMock()))
        text_post = stack.enter_context(patch("app.services.publishing.meta_integration.publish_threads_post", AsyncMock()))
        assert await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4()) == {"threads": "success"}
        assert await dispatch_publish_for_platform(AsyncMock(), campaign.id, "threads") == {"threads": "success"}
    assert pub.await_count == 2
    video.assert_not_awaited()
    text_post.assert_not_awaited()


# ---------------------------------------------------------------------------
# Formats, selection model, validation, status line
# ---------------------------------------------------------------------------

def test_carousel_is_selectable_publishable_mixed_and_complete():
    from app.services.platform_limits import THREADS_CAROUSEL_RANGE, media_count_range
    from app.services.post_formats import (
        VALID_FORMATS_BY_PLATFORM, is_format_publishable, is_mixed_media_format, is_single_video_format,
        selection_media_types, takes_video,
    )
    from app.services.video_constraints import video_format_blocker

    assert PostFormat.carousel in VALID_FORMATS_BY_PLATFORM["threads"]
    assert is_format_publishable("threads", "carousel")
    assert video_format_blocker("threads", "carousel") is None
    assert selection_media_types("threads", "carousel") == frozenset({"image", "video"})
    assert is_mixed_media_format("threads", "carousel") and takes_video("threads", "carousel")
    assert not is_single_video_format("threads", "carousel")
    assert media_count_range("threads", "carousel") is THREADS_CAROUSEL_RANGE
    # The Instagram Carousel stays images only.
    assert selection_media_types("instagram", "carousel") == frozenset({"image"})


def _gate(leg, pool):
    from app.services.pre_publish_validation import validate_campaign_for_publish

    async def _run_gate():
        with (
            patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
            patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)),
        ):
            return await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    return _run_gate()


async def test_gate_checks_each_video_and_each_image_by_position():
    leg, pool = _mixed_leg()
    assert await _gate(leg, pool) == []
    pool[1].meta = {**READY_META, "duration_seconds": 400.0}
    pool[0].url = "https://store.example/m/photo.webp"
    violations = await _gate(leg, pool)
    messages = violations[0]["messages"]
    assert any(m.startswith("Item 2: ") and "5 minutes" in m for m in messages)
    assert any(m.startswith("Item 1 is a WEBP file. Threads accepts JPG or PNG images") for m in messages)
    for m in messages:
        assert "—" not in m and "--" not in m


def test_validate_post_counts_items_and_ignores_item_notes():
    from app.services.pre_publish_validation import media_count_violation, validate_post

    assert validate_post("threads", "carousel", {"caption": "", "slides": [{}]}, ["a"]) == [
        "A Threads Carousel needs between 2 and 20 items."
    ]
    assert validate_post("threads", "carousel", {"caption": "", "slides": [{"caption": "y" * 900}, {}]}, ["a", "b"]) == []
    assert media_count_violation("threads", "carousel", 21) == "A Threads Carousel can have at most 20 items."
    assert media_count_violation("instagram", "carousel", 11) == "An Instagram Carousel can have at most 10 images."


def test_slide_hint_and_limit_come_from_the_maps():
    from app.services.platform_limits import SLIDE_CAPTION_HINTS, slide_caption_limit

    assert "Threads does not show a caption on each item" in SLIDE_CAPTION_HINTS[("threads", "carousel")]
    assert slide_caption_limit("threads", "carousel") == 500


async def test_selection_put_accepts_an_ordered_mix_and_refuses_unready_videos():
    from fastapi import HTTPException
    from app.routers.campaign_media import set_post_media_selection
    from app.schemas.campaign import SetMediaSelectionRequest

    leg, pool = _mixed_leg(content={"caption": "Keep", "slides": [{}, {}]})
    leg.media_refs = []
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")

    async def _put(found, ids):
        db = AsyncMock()
        db.add = MagicMock()
        with ExitStack() as stack:
            for target, mock in [
                ("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
                ("app.routers.campaign_media.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform="threads")])),
                ("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
                ("app.routers.campaign_media.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
                ("app.routers.campaign_media.get_media_items_by_ids", AsyncMock(return_value=found)),
                ("app.routers.campaign_media.post_format_file_messages", AsyncMock(return_value=[])),
                ("app.routers.campaign_media.post_format_file_warnings", AsyncMock(return_value=[])),
                ("app.routers.campaign_media.selected_item_is_video", AsyncMock(return_value=False)),
            ]:
                stack.enter_context(patch(target, mock))
            return await set_post_media_selection(
                campaign.id, "threads",
                SetMediaSelectionRequest(items=[{"media_item_id": str(i)} for i in ids]),
                {"user_id": str(uuid.uuid4())}, db,
            )

    ids = [pool[1].id, pool[0].id]
    state = await _put(pool, ids)
    assert leg.media_refs == [str(i) for i in ids]
    assert leg.content["caption"] == "Keep"
    assert state.post_format == "carousel"
    pool[1].meta = {"status": "pending"}
    with pytest.raises(HTTPException) as exc:
        await _put(pool, ids)
    assert exc.value.detail["error"]["code"] == "MEDIA_VIDEO_NOT_READY"


async def test_status_line_reads_as_video_only_when_a_video_is_selected():
    from app.services.pre_publish_validation import selected_item_is_video

    leg, pool = _mixed_leg(status=CampaignPostStatus.published)
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), leg) is True
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool[:1])):
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), leg) is False
    pending, _ = _mixed_leg()
    assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), pending) is False


# ---------------------------------------------------------------------------
# Review follow-ups (Story 29.10)
# ---------------------------------------------------------------------------

def test_threads_image_rule_accepts_jpeg_aliases_and_unnamed_urls():
    from app.services.platform_limits import threads_image_url_supported

    for url in ("https://x/a.jpg", "https://x/a.JPEG", "https://x/a.png", "https://x/a.jfif", "https://x/noext"):
        assert threads_image_url_supported(url), url
    for url in ("https://x/a.webp", "https://x/a.gif"):
        assert not threads_image_url_supported(url), url


async def test_gate_blocks_missing_unready_blank_and_unknown_items():
    leg, pool = _mixed_leg()
    # A video with stored facts but no longer ready (the publisher's own rule).
    pool[1].meta = {**READY_META, "status": "pending"}
    messages = (await _gate(leg, pool))[0]["messages"]
    assert "Item 2: This video is not ready yet. Wait until the upload is checked, then publish." in messages

    leg, pool = _mixed_leg()
    pool[1].url = ""
    assert "Item 2: This item is no longer available. Remove it or choose it again." in (await _gate(leg, pool))[0]["messages"]

    leg, pool = _mixed_leg()
    messages = (await _gate(leg, pool[1:]))[0]["messages"]
    assert "Item 1: This item is no longer available. Remove it or choose it again." in messages

    leg, pool = _mixed_leg()
    pool[0].media_type = "document"
    assert "Item 1: This item is not an image or a video. Remove it to publish." in (await _gate(leg, pool))[0]["messages"]


async def test_unknown_media_type_and_too_many_items_fail_in_the_publisher():
    leg, pool = _mixed_leg()
    pool[0].media_type = "document"
    mocks = _mocks()
    result, _ = await _run(leg, pool, mocks)
    assert result == "Item 1 of this Threads Carousel is not an image or a video. Remove it to publish."
    ids = [uuid.uuid4() for _ in range(21)]
    result, _ = await _run(_leg([str(i) for i in ids]), [_item(i) for i in ids], mocks)
    assert result == "A Threads Carousel can have at most 20 items."
    mocks["create_threads_carousel_item"].assert_not_awaited()


async def test_parent_error_keeps_threads_reason_and_published_status_is_dropped():
    leg, pool = _mixed_leg()
    mocks = _mocks()

    async def _status(container_id, token):
        return ("ERROR", "Bad carousel") if container_id == "parent-1" else ("FINISHED", "")

    mocks["get_threads_container_status"] = AsyncMock(side_effect=_status)
    result, repo = await _run(leg, pool, mocks)
    assert result == (
        "Threads could not process the carousel, so it was not posted. Check that every item fits "
        "the Threads rules and publish again. Threads said: Bad carousel."
    )
    assert leg.meta["publish_progress"] == []

    leg, pool = _mixed_leg()
    result, repo = await _run(leg, pool, _mocks(parent_status="PUBLISHED"))
    assert result.startswith("This Threads post was already published")
    assert leg.meta["publish_progress"] == []


async def test_discard_keeps_a_recorded_publish():
    from app.services.publish_dispatch import ThreadsContainerError
    from app.services.publishing import _discard_dead_threads_containers

    leg, _ = _mixed_leg(meta={"publish_progress": [
        {"step": "th_carousel_item_0_abc", "ref": "i1"},
        {"step": "th_carousel_publish_abc", "ref": "m1"},
    ]})
    repo = _Repo(leg)
    with (
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
        patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
    ):
        await _discard_dead_threads_containers(
            AsyncMock(), _campaign(), ThreadsContainerError("x", container_status="ERROR"),
            fmt="carousel", step_prefix="th_carousel_", publish_prefix="th_carousel_publish_",
        )
    assert leg.meta["publish_progress"] == [{"step": "th_carousel_publish_abc", "ref": "m1"}]


async def test_an_item_that_can_no_longer_be_read_fails_and_is_dropped():
    from app.services import publish_dispatch as pd

    read = AsyncMock(side_effect=[("FINISHED", ""), PlatformError("threads", 404, "not found")])
    with patch("app.integrations.meta.get_threads_container_status", read):
        with pytest.raises(pd.ThreadsContainerError) as exc:
            await pd.threads_carousel_items_status(["i1", "i2"], "t")
    assert exc.value.container_status == "GONE"
    assert "item 2 of the carousel" in exc.value.message


async def test_status_line_skips_a_malformed_ref():
    from app.services.pre_publish_validation import selected_item_is_video

    leg, pool = _mixed_leg(status=CampaignPostStatus.failed)
    leg.media_refs = ["not-a-uuid", *leg.media_refs]
    with patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=pool)):
        assert await selected_item_is_video(AsyncMock(), uuid.uuid4(), leg) is True
