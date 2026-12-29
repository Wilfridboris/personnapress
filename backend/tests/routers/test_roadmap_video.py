"""Batch 13 s40: format and video of week plan posts.

Covers the review fields of ``GET /roadmaps/{id}`` (``platform``,
``post_format``, ``video``, ``fit``, ``video_formats``), approve leaving a post
with a missing, unready or unfit video unscheduled with the backend's reason
while the rest of the week is scheduled, the plan-state guard on the shipped
Campaign routes (format switch, video upload, media selection), the week plan
format allow-list, and a scheduled week plan Video post publishing as a video.
"""
import uuid
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.db.repositories.models import CampaignPost, CampaignPostStatus, MediaItem, PostFormat, RoadmapStatus
from tests.routers.test_roadmap_approve import _ALL, _approve, _campaign, _get, _roadmap

READY_META = {
    "status": "ready",
    "storage_bucket": "campaign-videos",
    "storage_path": "campaign-videos/c/v.mp4",
    "byte_size": 20_000_000,
    "duration_seconds": 30.0,
    "width": 1280,
    "height": 720,
    "container": "mp4",
    "video_codec": "h264",
    "audio_codec": "aac",
    "frame_rate": 30.0,
    "has_audio": True,
    "filename": "launch.mp4",
}
VIDEO_URL = "https://store.example.supabase.co/storage/v1/object/public/campaign-videos/c/v.mp4"
NOW = datetime(2026, 12, 1, 12, 0)


def _video(campaign_id, meta=None, media_type="video", item_id=None):
    item = MediaItem(campaign_id=campaign_id, client_id=uuid.uuid4(), url=VIDEO_URL, media_type=media_type, position=0)
    item.id = item_id or uuid.uuid4()
    item.meta = dict(READY_META if meta is None else meta)
    return item


def _leg(campaign_id, platform, post_format, refs=(), status=CampaignPostStatus.pending):
    return CampaignPost(
        campaign_id=campaign_id, client_id=uuid.uuid4(), platform=platform, post_format=post_format,
        media_refs=[str(r) for r in refs], content={"caption": "Watch this", "share_to_feed": True},
        status=status, meta={},
    )


def _result(items):
    r = MagicMock()
    r.scalars.return_value.all.return_value = list(items)
    return r


def _states_db(legs, items=None):
    db = AsyncMock()
    results = [_result(legs)]
    if items is not None:
        results.append(_result(items))
    db.execute = AsyncMock(side_effect=results)
    return db


# ── Lane formats ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "platform, formats",
    [
        ("instagram", ["feed", "reel"]),
        ("facebook_page", ["feed", "reel"]),
        ("x", ["feed", "video"]),
        ("linkedin", ["feed", "video"]),
        ("blog", ["feed"]),
    ],
)
def test_lane_formats_offer_post_plus_one_video_format(platform, formats):
    from app.services.roadmap_video import lane_formats

    assert lane_formats(platform) == formats


@pytest.mark.parametrize(
    "kind, platform",
    [("blog", "blog"), ("linkedin", "linkedin"), ("x", "x"), ("instagram", "instagram"), ("facebook", "facebook_page")],
)
def test_lane_platform_names_the_publish_platform(kind, platform):
    from app.services.roadmap_video import lane_platform

    assert lane_platform(_campaign(kind)) == platform


# ── Review fields ─────────────────────────────────────────────────────────────

async def test_states_default_to_feed_without_a_leg_and_blog_is_feed_only():
    from app.services.roadmap_video import load_post_video_states

    li, blog = _campaign("linkedin"), _campaign("blog")
    states = await load_post_video_states(_states_db([]), [li, blog])
    assert (states[li.id].platform, states[li.id].post_format, states[li.id].video_formats) == (
        "linkedin", "feed", ["feed", "video"],
    )
    assert states[li.id].video is None and states[li.id].fit is None
    assert (states[blog.id].platform, states[blog.id].video_formats) == ("blog", ["feed"])


async def test_linkedin_video_leg_reports_its_video_and_fit():
    from app.services.roadmap_video import load_post_video_states

    li = _campaign("linkedin")
    item = _video(li.id)
    states = await load_post_video_states(_states_db([_leg(li.id, "linkedin", PostFormat.video, [item.id])], [item]), [li])
    state = states[li.id]
    assert state.post_format == "video"
    assert state.video == {
        "id": str(item.id), "url": VIDEO_URL, "thumbnail_url": None, "status": "ready",
        "duration_seconds": 30.0, "width": 1280, "height": 720,
    }
    assert state.fit == {"fits": True, "messages": [], "blocker": None}


async def test_unfit_facebook_reel_carries_the_backend_reason():
    from app.services.roadmap_video import load_post_video_states

    fb = _campaign("facebook")
    item = _video(fb.id)  # landscape 16:9
    states = await load_post_video_states(_states_db([_leg(fb.id, "facebook_page", PostFormat.reel, [item.id])], [item]), [fb])
    fit = states[fb.id].fit
    assert fit["fits"] is False
    assert any("Facebook Reels need a vertical 9:16 video." in m for m in fit["messages"])


async def test_pending_video_has_no_fit_and_a_foreign_item_is_ignored():
    from app.services.roadmap_video import load_post_video_states

    ig, li = _campaign("instagram"), _campaign("linkedin")
    pending = _video(ig.id, meta={"status": "pending", "filename": "a.mp4"})
    foreign = _video(uuid.uuid4())  # another Campaign's video named by this leg
    legs = [
        _leg(ig.id, "instagram", PostFormat.reel, [pending.id]),
        _leg(li.id, "linkedin", PostFormat.video, [foreign.id]),
    ]
    states = await load_post_video_states(_states_db(legs, [pending, foreign]), [ig, li])
    assert states[ig.id].video["status"] == "pending" and states[ig.id].fit is None
    assert states[li.id].video is None and states[li.id].fit is None
    assert states[li.id].takes_video


async def test_another_platform_leg_does_not_change_the_post_format():
    from app.services.roadmap_video import load_post_video_states

    li = _campaign("linkedin")
    states = await load_post_video_states(_states_db([_leg(li.id, "instagram", PostFormat.reel)]), [li])
    assert states[li.id].post_format == "feed" and not states[li.id].takes_video


async def test_get_returns_platform_format_video_fit_and_formats():
    from app.services.roadmap_video import PostVideoState

    li, x = _campaign("linkedin"), _campaign("x")
    video = {"id": "v1", "url": VIDEO_URL, "thumbnail_url": None, "status": "ready",
             "duration_seconds": 30.0, "width": 1280, "height": 720}
    states = {
        li.id: PostVideoState(platform="linkedin", post_format="video", video_formats=["feed", "video"],
                              video=video, fit={"fits": True, "messages": [], "blocker": None}, media_refs=["v1"]),
    }
    response, _ = await _get(_roadmap(), [li, x], NOW, video_states=states)
    by_id = {c.id: c.model_dump() for c in response.campaigns}
    assert by_id[li.id]["platform"] == "linkedin"
    assert by_id[li.id]["post_format"] == "video"
    assert by_id[li.id]["video"] == video
    assert by_id[li.id]["fit"] == {"fits": True, "messages": [], "blocker": None}
    assert by_id[li.id]["video_formats"] == ["feed", "video"]
    # A post with no state still names its lane and formats.
    assert (by_id[x.id]["platform"], by_id[x.id]["post_format"], by_id[x.id]["video"], by_id[x.id]["fit"]) == (
        "x", "feed", None, None,
    )
    assert by_id[x.id]["video_formats"] == ["feed", "video"]


# ── Approve ───────────────────────────────────────────────────────────────────

REEL_REASON = "This video is 1,280 by 720 pixels, a landscape 16:9 shape. Facebook Reels need a vertical 9:16 video."


async def test_approve_leaves_an_unfit_video_post_unscheduled_and_schedules_the_rest():
    reel, video_ok, feed = _campaign("facebook"), _campaign("linkedin"), _campaign("x")
    response, jobs, _, _ = await _approve(
        _roadmap(), [reel, video_ok, feed], connected=_ALL, video_reasons={reel.id: REEL_REASON},
    )
    assert response.scheduled_count == 2
    assert [(u.campaign_id, u.reason) for u in response.unscheduled] == [(reel.id, REEL_REASON)]
    assert response.unscheduled_count == 0
    assert {job.campaign_id for job in jobs} == {video_ok.id, feed.id}
    assert reel.status == "pending_approval" and reel.scheduled_at is None
    assert video_ok.status == "approved" and video_ok.scheduled_at is not None
    assert feed.status == "approved"


async def test_approve_returns_an_approved_waiting_video_post_to_needs_review():
    reel = _campaign("instagram", status="approved")
    response, jobs, _, _ = await _approve(
        _roadmap(), [reel], connected=_ALL, video_reasons={reel.id: "An Instagram Reel needs exactly one video."},
    )
    assert jobs == [] and response.scheduled_count == 0
    assert reel.status == "pending_approval"
    assert response.unscheduled[0].reason == "An Instagram Reel needs exactly one video."


async def test_approve_checks_the_video_of_a_post_with_no_connection_and_never_approves_it():
    reel, li = _campaign("instagram"), _campaign("linkedin")
    response, jobs, _, _ = await _approve(
        _roadmap(), [reel, li], connected=(), video_reasons={reel.id: "An Instagram Reel needs exactly one video."},
    )
    assert jobs == []
    assert [u.campaign_id for u in response.unscheduled] == [reel.id]
    assert reel.status == "pending_approval"
    # The two lists never overlap: only the LinkedIn post has no connection.
    assert response.unscheduled_count == 1
    assert li.status == "approved"


async def test_approve_composes_with_the_real_loader_on_mocked_queries():
    """The loader's two queries (legs, then media items) feed the reasons;
    nothing else queries per post."""
    reel, video_ok, feed = _campaign("facebook", created_offset=0), _campaign("linkedin", created_offset=1), _campaign("x", created_offset=2)
    unfit, fits = _video(reel.id), _video(video_ok.id)
    legs = [
        _leg(reel.id, "facebook_page", PostFormat.reel, [unfit.id]),
        _leg(video_ok.id, "linkedin", PostFormat.video, [fits.id]),
        _leg(feed.id, "x", PostFormat.feed),
    ]
    response, jobs, _, db = await _approve(
        _roadmap(), [reel, video_ok, feed], connected=_ALL, video_results=[_result(legs), _result([unfit, fits])],
    )
    assert db.execute.await_count == 5  # plan, claim, campaigns, legs, media items
    assert [u.campaign_id for u in response.unscheduled] == [reel.id]
    assert "Facebook Reels need a vertical 9:16 video." in response.unscheduled[0].reason
    assert {job.campaign_id for job in jobs} == {video_ok.id, feed.id}
    assert reel.status == "pending_approval"


def test_approval_reason_uses_the_shipped_selection_validation():
    from app.services.roadmap_video import PostVideoState, approval_video_reason, approval_video_reasons

    campaign_id = uuid.uuid4()
    assert approval_video_reason(PostVideoState(platform="x")) is None
    empty = PostVideoState(platform="instagram", post_format="reel", media_refs=[])
    assert approval_video_reason(empty) == "An Instagram Reel needs exactly one video."

    unfit = _video(campaign_id)
    state = PostVideoState(platform="facebook_page", post_format="reel", media_refs=[str(unfit.id)], items={unfit.id: unfit})
    assert "Facebook Reels need a vertical 9:16 video." in approval_video_reason(state)

    pending = _video(campaign_id, meta={"status": "pending"})
    state = PostVideoState(platform="linkedin", post_format="video", media_refs=[str(pending.id)], items={pending.id: pending})
    assert "not ready yet" in approval_video_reason(state)

    gone = PostVideoState(platform="linkedin", post_format="video", media_refs=[str(uuid.uuid4())])
    assert "no longer available" in approval_video_reason(gone)

    image = _video(campaign_id, media_type="image")
    state = PostVideoState(platform="x", post_format="video", media_refs=[str(image.id)], items={image.id: image})
    assert "needs a video" in approval_video_reason(state)

    fits = _video(campaign_id)
    ok = PostVideoState(platform="linkedin", post_format="video", media_refs=[str(fits.id)], items={fits.id: fits})
    assert approval_video_reason(ok) is None
    assert approval_video_reasons({"a": ok, "b": empty}) == {"b": "An Instagram Reel needs exactly one video."}


def test_unknown_lane_offers_post_only_and_warns(caplog):
    from app.services.roadmap_video import lane_formats, lane_platform

    nothing = _campaign("none")
    with caplog.at_level("WARNING"):
        assert lane_platform(nothing) is None
    assert "no known lane" in caplog.text
    assert lane_formats(None) == ["feed"]


async def test_get_names_no_platform_for_an_unknown_lane():
    response, _ = await _get(_roadmap(), [_campaign("none")], NOW)
    summary = response.campaigns[0]
    assert summary.platform is None and summary.video_formats == ["feed"] and summary.post_format == "feed"


# ── Plan-state guard on the Campaign routes ───────────────────────────────────

def _plan_campaign(kind="linkedin", status="pending_approval", scheduled_at=None):
    campaign = _campaign(kind, status=status)
    campaign.roadmap_id = uuid.uuid4()
    campaign.client_id = uuid.uuid4()
    campaign.scheduled_at = scheduled_at
    return campaign


def _plan_db(roadmap_status, on_refresh=None):
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.first.return_value = SimpleNamespace(status=roadmap_status)
    db.execute = AsyncMock(return_value=result)
    db.add = MagicMock()
    if on_refresh is not None:
        db.refresh = AsyncMock(side_effect=on_refresh)
    return db


async def _guard(campaign, roadmap_status, live=(), on_refresh=None):
    from app.routers.plan_post_guard import refuse_if_plan_post_locked

    db = _plan_db(roadmap_status, on_refresh)
    with patch(
        "app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set(live))
    ):
        await refuse_if_plan_post_locked(db, campaign)
    return db


async def test_guard_refuses_an_approved_post_whose_blog_has_a_time():
    campaign = _plan_campaign(status="approved")
    waiting = {campaign.id: (campaign.id, uuid.uuid4(), datetime(2026, 12, 8, 9))}
    with patch("app.routers.plan_post_guard.waiting_articles_by_campaign", AsyncMock(return_value=waiting)) as read:
        with pytest.raises(HTTPException) as exc:
            await _guard(campaign, RoadmapStatus.approved)
    assert read.await_args.args[1] == [campaign.id]
    _refused(exc, "This post is already scheduled with its week plan.")


def _refused(exc_info, message):
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["error"]["code"] == "PLAN_NOT_EDITABLE"
    assert exc_info.value.detail["error"]["message"] == message


async def test_guard_allows_every_post_while_the_plan_is_in_review():
    campaign = _plan_campaign()
    db = await _guard(campaign, RoadmapStatus.ready)
    db.refresh.assert_awaited_once_with(campaign, ["status", "scheduled_at"])


async def test_guard_allows_an_unscheduled_post_of_an_approved_plan():
    await _guard(_plan_campaign(), RoadmapStatus.approved)
    await _guard(_plan_campaign(status="approved"), RoadmapStatus.approved)


async def test_guard_reads_the_post_again_under_the_plan_lock():
    """A concurrent approve scheduled the post after the route loaded it."""
    campaign = _plan_campaign()

    async def _approved_meanwhile(obj, attrs):
        obj.status = "approved"
        obj.scheduled_at = datetime(2026, 12, 8, 9)

    with pytest.raises(HTTPException) as exc:
        await _guard(campaign, RoadmapStatus.approved, on_refresh=_approved_meanwhile)
    _refused(exc, "This post is already scheduled with its week plan.")


@pytest.mark.parametrize(
    "campaign_kwargs, live",
    [
        ({"status": "approved", "scheduled_at": datetime(2026, 12, 8, 9)}, False),
        ({"status": "published"}, False),
        ({"status": "failed"}, False),
        ({}, True),
    ],
)
async def test_guard_refuses_a_scheduled_or_finished_post_of_an_approved_plan(campaign_kwargs, live):
    campaign = _plan_campaign(**campaign_kwargs)
    with pytest.raises(HTTPException) as exc:
        await _guard(campaign, RoadmapStatus.approved, live={campaign.id} if live else set())
    _refused(exc, "This post is already scheduled with its week plan.")


@pytest.mark.parametrize("roadmap_status", [RoadmapStatus.ready, RoadmapStatus.approved])
async def test_guard_refuses_a_removed_post(roadmap_status):
    with pytest.raises(HTTPException) as exc:
        await _guard(_plan_campaign(status="rejected"), roadmap_status)
    _refused(exc, "This post was removed from its week plan.")


@pytest.mark.parametrize(
    "status, message",
    [
        (RoadmapStatus.pending, "This week plan is not ready yet."),
        (RoadmapStatus.generating, "This week plan is not ready yet."),
        (RoadmapStatus.failed, "This week plan did not finish."),
    ],
)
async def test_guard_refuses_while_the_plan_is_not_ready(status, message):
    with pytest.raises(HTTPException) as exc:
        await _guard(_plan_campaign(), status)
    _refused(exc, message)
    assert exc.value.detail["error"]["detail"] == {"plan_status": status.value}


async def test_guard_ignores_a_campaign_outside_a_week_plan():
    from app.routers.plan_post_guard import plan_post_decision, refuse_if_plan_post_locked

    db = AsyncMock()
    await refuse_if_plan_post_locked(db, SimpleNamespace(id=uuid.uuid4(), roadmap_id=None, status="approved"))
    await refuse_if_plan_post_locked(db, MagicMock())  # a test double's attribute is not a plan id
    await plan_post_decision(db, SimpleNamespace(id=uuid.uuid4(), roadmap_id=None, status="approved"))
    db.execute.assert_not_awaited()
    db.commit.assert_not_awaited()


async def test_decision_releases_the_plan_lock_before_storage():
    from app.routers.plan_post_guard import plan_post_decision

    db = _plan_db(RoadmapStatus.ready)
    with patch("app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set())):
        await plan_post_decision(db, _plan_campaign())
    db.commit.assert_awaited_once()


@pytest.mark.parametrize(
    "kind, platform, fmt, allowed",
    [
        ("instagram", "instagram", "reel", True),
        ("instagram", "instagram", "carousel", False),
        ("instagram", "instagram", "story", False),
        ("facebook", "facebook_page", "story", False),
        ("linkedin", "linkedin", "video", True),
        ("linkedin", "linkedin", "document", False),
        ("linkedin", "linkedin", "poll", False),
        ("x", "x", "thread", False),
        ("x", "x", "feed", True),
        ("linkedin", "instagram", "carousel", True),  # not the post's own platform
    ],
)
def test_week_plan_post_formats_are_post_reel_or_video(kind, platform, fmt, allowed):
    from app.routers.plan_post_guard import refuse_if_format_outside_plan

    campaign = _plan_campaign(kind)
    if allowed:
        refuse_if_format_outside_plan(campaign, platform, fmt)
        return
    with pytest.raises(HTTPException) as exc:
        refuse_if_format_outside_plan(campaign, platform, fmt)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "POST_FORMAT_NOT_AVAILABLE"


async def _patch_format(campaign, fmt, roadmap_status, platform="linkedin"):
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    client = SimpleNamespace(user_id=uuid.uuid4())
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform=platform)])),
        patch("app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set())),
    ):
        return await set_campaign_post_format(
            campaign.id, platform, SetPostFormatRequest(post_format=fmt), MagicMock(),
            {"user_id": str(client.user_id)}, _plan_db(roadmap_status),
        )


async def test_format_switch_refuses_a_scheduled_week_plan_post():
    campaign = _plan_campaign(status="approved", scheduled_at=datetime(2026, 12, 8, 9))
    with pytest.raises(HTTPException) as exc:
        await _patch_format(campaign, "video", RoadmapStatus.approved)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "PLAN_NOT_EDITABLE"


async def test_format_switch_refuses_a_format_outside_the_week_plan():
    with pytest.raises(HTTPException) as exc:
        await _patch_format(_plan_campaign(), "document", RoadmapStatus.ready)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "POST_FORMAT_NOT_AVAILABLE"


@pytest.fixture
def _rate_limiter_off():
    from app.core.rate_limit import limiter

    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


async def _sign(campaign, roadmap_status):
    from app.routers import campaign_videos
    from app.schemas.video_assets import VideoUploadRequest
    from app.services import video_assets

    # The signing itself is covered elsewhere: here it stops with a plain
    # refusal once the plan guard has let the upload through.
    sign = AsyncMock(side_effect=video_assets.VideoUploadRefused("VIDEO_EMPTY", "This file is empty."))
    with (
        patch("app.routers.campaign_videos._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set())),
        patch.object(video_assets, "connected_video_formats", AsyncMock(return_value=[])),
        patch.object(video_assets, "sign_video_upload", sign),
    ):
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.start_campaign_video_upload(
                campaign.id, VideoUploadRequest(filename="a.mp4", content_type="video/mp4", byte_size=5),
                {"user_id": str(uuid.uuid4())}, _plan_db(roadmap_status),
            )
    if exc.value.detail["error"]["code"] != "VIDEO_EMPTY":
        raise exc.value
    return sign


async def test_video_upload_accepts_a_post_of_a_plan_in_review(_rate_limiter_off):
    sign = await _sign(_plan_campaign(), RoadmapStatus.ready)
    sign.assert_awaited_once()


async def test_video_upload_accepts_an_unscheduled_post_of_an_approved_plan(_rate_limiter_off):
    sign = await _sign(_plan_campaign(), RoadmapStatus.approved)
    sign.assert_awaited_once()


async def test_video_upload_refuses_a_scheduled_week_plan_post(_rate_limiter_off):
    campaign = _plan_campaign(status="approved", scheduled_at=datetime(2026, 12, 8, 9))
    with pytest.raises(HTTPException) as exc:
        await _sign(campaign, RoadmapStatus.approved)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "PLAN_NOT_EDITABLE"


async def _put_video(campaign, leg, item, roadmap_status):
    from app.routers.campaign_media import set_post_media_selection
    from app.schemas.campaign import SetMediaSelectionRequest

    platform = leg.platform
    with ExitStack() as stack:
        for target, mock in [
            ("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
            ("app.routers.campaign_media.get_connections_for_client", AsyncMock(return_value=[SimpleNamespace(platform=platform)])),
            ("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
            ("app.routers.campaign_media.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
            ("app.routers.campaign_media.get_media_items_by_ids", AsyncMock(return_value=[item])),
            ("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=[item])),
            ("app.routers.campaign_media.post_format_file_messages", AsyncMock(return_value=[])),
            ("app.routers.campaign_media.post_format_file_warnings", AsyncMock(return_value=[])),
            ("app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set())),
        ]:
            stack.enter_context(patch(target, mock))
        return await set_post_media_selection(
            campaign.id, platform, SetMediaSelectionRequest(items=[{"media_item_id": str(item.id)}]),
            {"user_id": str(uuid.uuid4())}, _plan_db(roadmap_status),
        )


async def test_media_selection_refuses_an_unfit_video_for_a_week_plan_post():
    campaign = _plan_campaign("facebook")
    item = _video(campaign.id)  # landscape: not a Facebook Reel
    leg = _leg(campaign.id, "facebook_page", PostFormat.reel)
    with pytest.raises(HTTPException) as exc:
        await _put_video(campaign, leg, item, RoadmapStatus.ready)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "VIDEO_DOES_NOT_FIT"
    assert "Facebook Reels need a vertical 9:16 video." in exc.value.detail["error"]["message"]
    assert leg.media_refs == []


async def test_media_selection_accepts_a_fitting_video_for_a_week_plan_post():
    campaign = _plan_campaign("linkedin")
    item = _video(campaign.id)
    leg = _leg(campaign.id, "linkedin", PostFormat.video)
    state = await _put_video(campaign, leg, item, RoadmapStatus.ready)
    assert leg.media_refs == [str(item.id)]
    assert state.post_format == "video"


async def test_media_selection_refuses_a_scheduled_week_plan_post():
    campaign = _plan_campaign("linkedin", status="approved", scheduled_at=datetime(2026, 12, 8, 9))
    item = _video(campaign.id)
    leg = _leg(campaign.id, "linkedin", PostFormat.video)
    with pytest.raises(HTTPException) as exc:
        await _put_video(campaign, leg, item, RoadmapStatus.approved)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "PLAN_NOT_EDITABLE"
    assert leg.media_refs == []


# ── Video confirm and delete, pool upload and delete ──────────────────────────

_SCHEDULED = {"status": "approved", "scheduled_at": datetime(2026, 12, 8, 9)}


def _outside_plan(kind="linkedin"):
    campaign = _plan_campaign(kind)
    campaign.roadmap_id = None
    return campaign


def _no_live_jobs():
    return patch("app.routers.plan_post_guard.get_campaign_ids_with_live_publish_job", AsyncMock(return_value=set()))


async def _confirm(campaign, item, roadmap_status):
    from app.routers import campaign_videos
    from app.services import video_assets

    confirm = AsyncMock(side_effect=video_assets.VideoUploadRefused("VIDEO_SIZE_MISMATCH", "The upload did not finish."))
    delete = AsyncMock()
    db = _plan_db(roadmap_status)
    with (
        patch("app.routers.campaign_videos._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=item)),
        patch.object(video_assets, "confirm_video_upload", confirm),
        patch.object(video_assets, "delete_video_asset", delete),
        _no_live_jobs(),
        pytest.raises(HTTPException) as exc,
    ):
        await campaign_videos.confirm_campaign_video_upload(campaign.id, item.id, {"user_id": str(uuid.uuid4())}, db)
    return exc.value, confirm, delete, db


async def test_confirm_of_a_scheduled_week_plan_post_drops_the_upload_and_refuses():
    campaign = _plan_campaign(**_SCHEDULED)
    item = _video(campaign.id, meta={"status": "pending"})
    error, confirm, delete, _ = await _confirm(campaign, item, RoadmapStatus.approved)
    assert error.status_code == 409 and error.detail["error"]["code"] == "PLAN_NOT_EDITABLE"
    confirm.assert_not_awaited()
    delete.assert_awaited_once()


@pytest.mark.parametrize("plan", ["in_review", "outside"])
async def test_confirm_proceeds_in_review_and_outside_a_week_plan(plan):
    campaign = _plan_campaign() if plan == "in_review" else _outside_plan()
    item = _video(campaign.id, meta={"status": "pending"})
    error, confirm, delete, db = await _confirm(campaign, item, RoadmapStatus.ready)
    assert error.detail["error"]["code"] == "VIDEO_SIZE_MISMATCH"
    confirm.assert_awaited_once()
    delete.assert_not_awaited()
    # In review: decided under the plan lock, released before the Storage probe.
    assert db.commit.await_count == (1 if plan == "in_review" else 0)


async def _delete_video(campaign, item, roadmap_status):
    from app.routers import campaign_videos
    from app.services import video_assets

    delete = AsyncMock()
    with (
        patch("app.routers.campaign_videos._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=item)),
        patch.object(video_assets, "delete_video_asset", delete),
        _no_live_jobs(),
    ):
        await campaign_videos.delete_campaign_video(campaign.id, item.id, {"user_id": str(uuid.uuid4())}, _plan_db(roadmap_status))
    return delete


async def test_delete_video_of_a_scheduled_week_plan_post_is_refused():
    campaign = _plan_campaign(**_SCHEDULED)
    with pytest.raises(HTTPException) as exc:
        await _delete_video(campaign, _video(campaign.id), RoadmapStatus.approved)
    _refused(exc, "This post is already scheduled with its week plan.")


async def test_cancelling_a_pending_upload_is_always_allowed():
    campaign = _plan_campaign(**_SCHEDULED)
    delete = await _delete_video(campaign, _video(campaign.id, meta={"status": "pending"}), RoadmapStatus.approved)
    delete.assert_awaited_once()


@pytest.mark.parametrize("plan", ["in_review", "outside"])
async def test_delete_video_proceeds_in_review_and_outside_a_week_plan(plan):
    campaign = _plan_campaign() if plan == "in_review" else _outside_plan()
    delete = await _delete_video(campaign, _video(campaign.id), RoadmapStatus.ready)
    delete.assert_awaited_once()


async def _pool_upload(campaign, db, store):
    from app.routers.campaign_media import upload_campaign_media_item

    with (
        patch("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.count_media_items", AsyncMock(return_value=0)),
        patch("app.routers.campaign_media.read_validated_image", AsyncMock(return_value=(b"png", "png"))),
        patch("app.routers.campaign_media.store_validated_image", store),
        _no_live_jobs(),
    ):
        await upload_campaign_media_item(campaign.id, MagicMock(filename="a.png"), None, {"user_id": str(uuid.uuid4())}, db)


async def test_pool_upload_for_a_scheduled_week_plan_post_is_refused_before_storage():
    campaign = _plan_campaign(**_SCHEDULED)
    store = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _pool_upload(campaign, _plan_db(RoadmapStatus.approved), store)
    _refused(exc, "This post is already scheduled with its week plan.")
    store.assert_not_awaited()


@pytest.mark.parametrize("plan", ["in_review", "outside"])
async def test_pool_upload_proceeds_in_review_and_outside_a_week_plan(plan):
    campaign = _plan_campaign() if plan == "in_review" else _outside_plan()
    db = _plan_db(RoadmapStatus.ready)
    commits_before_storage = []

    async def _store(*args):
        commits_before_storage.append(db.commit.await_count)
        raise RuntimeError("storage reached")

    with pytest.raises(RuntimeError, match="storage reached"):
        await _pool_upload(campaign, db, AsyncMock(side_effect=_store))
    # In review: the plan lock is released before the Storage upload.
    assert commits_before_storage == [1 if plan == "in_review" else 0]


async def _pool_delete(campaign, roadmap_status):
    from app.routers.campaign_media import delete_campaign_media_item

    lock = AsyncMock()
    with (
        patch("app.routers.campaign_media._get_owned_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.lock_campaign_media", lock),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=None)),
        _no_live_jobs(),
        pytest.raises(HTTPException) as exc,
    ):
        await delete_campaign_media_item(campaign.id, uuid.uuid4(), {"user_id": str(uuid.uuid4())}, _plan_db(roadmap_status))
    return exc.value, lock


async def test_pool_delete_for_a_scheduled_week_plan_post_is_refused():
    error, lock = await _pool_delete(_plan_campaign(**_SCHEDULED), RoadmapStatus.approved)
    assert error.status_code == 409 and error.detail["error"]["code"] == "PLAN_NOT_EDITABLE"
    lock.assert_not_awaited()


@pytest.mark.parametrize("plan", ["in_review", "outside"])
async def test_pool_delete_proceeds_in_review_and_outside_a_week_plan(plan):
    campaign = _plan_campaign() if plan == "in_review" else _outside_plan()
    error, lock = await _pool_delete(campaign, RoadmapStatus.ready)
    assert error.status_code == 404  # reached the item lookup
    lock.assert_awaited_once()


async def test_format_switch_and_selection_outside_a_week_plan_skip_the_plan_guard():
    from app.routers.plan_post_guard import refuse_if_format_outside_plan

    campaign = _outside_plan("instagram")
    refuse_if_format_outside_plan(campaign, "instagram", "carousel")
    item = _video(campaign.id)
    leg = _leg(campaign.id, "facebook_page", PostFormat.reel)
    # An unfit video is kept for a Campaign outside a week plan (shipped behaviour).
    state = await _put_video(campaign, leg, item, RoadmapStatus.ready)
    assert leg.media_refs == [str(item.id)] and state.post_format == "reel"


# ── Scheduled publish of a week plan Video post ───────────────────────────────

async def test_scheduled_week_plan_video_post_passes_the_fire_time_gate_and_publishes_as_a_video():
    """A week plan LinkedIn post switched to Video (caption seeded as the
    format switch writes it) with a ready video selected (as the media
    selection writes it), fired with the approve job's targets: the real
    fire-time gate passes and the LinkedIn video publisher posts the video
    (LinkedIn calls mocked)."""
    from app.db.repositories.models import Campaign
    from app.schemas.content_schemas import validate_content
    from app.services.publishing import dispatch_publish, resolve_platform_text
    from tests.services.test_linkedin_video_publish import CREDS, READY_META as LI_READY, _conn, _li_mocks, _rows_getter, _run

    campaign = Campaign(
        client_id=uuid.uuid4(), brain_dump="A week about the spring launch.", linkedin_post="Our spring launch is here.",
        status="approved", roadmap_id=uuid.uuid4(), title="Spring launch",
    )
    item = _video(campaign.id, meta=LI_READY)
    leg = _leg(campaign.id, "linkedin", PostFormat.video, [item.id])
    # The format switch seeds the caption from the feed text; the selection keeps it.
    leg.content = validate_content(
        PostFormat.video, {"caption": resolve_platform_text(campaign, "linkedin"), "share_to_feed": True}
    )
    assert leg.content["caption"] == "Our spring launch is here."

    real_publisher_result = {}

    async def _real_video_publisher(db, campaign_arg, creds, leg_arg):
        # ``_run`` drives the real publisher; lift the routing spy around it.
        spy.stop()
        try:
            mocks = _li_mocks()
            result, repo = await _run(leg_arg, [item], mocks, campaign=campaign_arg, creds=CREDS)
        finally:
            spy.start()
        real_publisher_result.update(result=result, mocks=mocks, repo=repo)
        return result

    spy = patch("app.services.publishing._publish_linkedin_video", AsyncMock(side_effect=_real_video_publisher))

    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.db.repositories.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])) as gate_legs,
        patch("app.services.pre_publish_validation.get_media_items_by_ids", AsyncMock(return_value=[item])),
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as feed,
    ):
        video = spy.start()
        try:
            results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4(), ["linkedin"], fire_time_gate=True)
        finally:
            spy.stop()

    assert results == {"linkedin": "success"}
    gate_legs.assert_awaited()  # the real fire-time gate ran and found nothing to block
    assert video.await_args.args[3] is leg
    feed.assert_not_awaited()
    mocks = real_publisher_result["mocks"]
    mocks["create_video_post"].assert_awaited_once()
    assert mocks["create_video_post"].await_args.args[3:] == ("urn:li:video:V1", "Our spring launch is here.")
    published = [u for u in real_publisher_result["repo"].upserts if u["status"] == "published"]
    assert published[0]["post_format"] == "video"
