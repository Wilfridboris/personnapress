"""Epic 29 retrospective FIX-NOW items (2026-11-30).

Each test here was written to reproduce the defect the retro found by reading
code (FN-1, FN-2) before the fix landed. They drive the real routes and
workers over mocked repositories and the fake video platform; nothing here
runs against Postgres, APScheduler or a platform API.
"""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services import video_publish as vp
from tests.services.fake_video_platform import PULL, FakeServer, Harness, publish_once, pull_plan


def _session_ctx(db):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=db)
    ctx.__aexit__ = AsyncMock(return_value=False)
    return ctx


def _job_obj(details, status="in_progress", attempt_count=0):
    return SimpleNamespace(id=uuid.uuid4(), status=status, error_details=json.dumps(details),
                           attempt_count=attempt_count)


def _leg(job_id, platform="instagram", post_format="reel", next_run_at=0.0, record_format="reel",
         status="pending", extra=None):
    record = {"next_run_at": next_run_at, "job_id": str(job_id), "kind": "processing", "step": "ready"}
    if record_format is not None:
        record["platform"] = platform
        record["post_format"] = record_format
    meta = {"publish_continuation": record}
    meta.update(extra or {})
    return SimpleNamespace(platform=platform, status=status, post_format=post_format,
                           campaign_id=uuid.uuid4(), meta=meta)


async def _continue(job, legs, dispatch_result=None, dispatch_error=None, now=1_800_000_000.0,
                    campaign_status="approved"):
    from app.workers import publish_continuation as cont

    schedule, finalize, update, clear, fail = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    dispatch = AsyncMock(return_value=dispatch_result, side_effect=dispatch_error)
    campaign = None if campaign_status is None else SimpleNamespace(status=campaign_status)
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "get_job", AsyncMock(return_value=job)),
        patch.object(cont, "get_campaign", AsyncMock(return_value=campaign)),
        patch.object(cont, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
        patch.object(cont, "update_job", update),
        patch.object(cont, "update_campaign_status", AsyncMock()),
        patch.object(cont, "clear_publish_meta", clear),
        patch.object(cont, "set_publish_failure", fail),
        patch.object(cont, "schedule_publish_continuation", schedule),
        patch.object(vp, "wall_now", lambda: now),
        patch("app.services.publishing.dispatch_publish_for_platform", dispatch),
        patch("app.workers.publish.finalize_publish_results", finalize),
    ):
        await cont.run_publish_continuation(str(job.id), str(uuid.uuid4()))
    return SimpleNamespace(schedule=schedule, finalize=finalize, update=update, clear=clear,
                           dispatch=dispatch, fail=fail)


# --- FN-2: format switch while a leg is in flight ------------------------------


async def _switch(leg, new_format="feed", set_post_format=None):
    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved",
                               scheduled_at=None, instagram_caption="hi")
    db = AsyncMock()
    db.add = MagicMock()
    spf = set_post_format or AsyncMock(return_value=leg)
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.campaigns.get_connections_for_client",
              AsyncMock(return_value=[SimpleNamespace(platform="instagram")])),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
        patch("app.routers.campaigns.set_post_format", spf),
    ):
        await set_campaign_post_format(
            campaign_id=campaign.id, platform="instagram",
            body=SetPostFormatRequest(post_format=new_format),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    return spf


@pytest.mark.asyncio
async def test_fn2_format_switch_is_refused_while_the_leg_is_processing():
    spf = AsyncMock()
    leg = _leg(uuid.uuid4(), next_run_at=vp.wall_now() + 60)
    with pytest.raises(HTTPException) as exc:
        await _switch(leg, set_post_format=spf)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"
    spf.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("meta", [
    {"publish_claim": {"token": "t", "expires_at": 9_999_999_999}},
    {"publish_attempt": {"step": "publish", "started_at": "x"}},
])
async def test_fn2_format_switch_is_refused_while_a_claim_or_attempt_marker_is_held(meta):
    spf = AsyncMock()
    leg = SimpleNamespace(platform="instagram", status="pending", post_format="reel", meta=meta)
    with pytest.raises(HTTPException) as exc:
        await _switch(leg, set_post_format=spf)
    assert exc.value.status_code == 409
    spf.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn2_set_post_format_drops_the_durable_publish_meta_on_a_real_change():
    from app.db.repositories.campaign_posts import set_post_format
    from app.db.repositories.models import CampaignPostStatus

    row = SimpleNamespace(
        status=CampaignPostStatus.pending, post_format="reel", content={"caption": "c"},
        meta={
            "publish_continuation": {"job_id": "j"}, "publish_checkpoint": {"step": "u"},
            "publish_claim": {"token": "t"}, "publish_attempt": {"step": "p"}, "publish_timeout": {"x": 1},
            "publish_progress": [
                {"step": "ig_container_abc", "ref": "c1"},
                {"step": "ig_publish_abc", "ref": "m1", "posted": True},
            ],
            "publish_failure": {"reason": "kept"},
        },
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [row]
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    await set_post_format(session, campaign_id=uuid.uuid4(), client_id=uuid.uuid4(),
                          platform="instagram", post_format="feed", commit=False)
    for key in ("publish_continuation", "publish_checkpoint", "publish_claim", "publish_attempt", "publish_timeout"):
        assert key not in row.meta
    # A recorded post is kept (it may be live); a recorded container is not.
    assert row.meta["publish_progress"] == [{"step": "ig_publish_abc", "ref": "m1", "posted": True}]
    assert row.meta["publish_failure"] == {"reason": "kept"}


@pytest.mark.asyncio
async def test_fn2_set_post_format_keeps_meta_when_the_format_is_unchanged():
    from app.db.repositories.campaign_posts import set_post_format
    from app.db.repositories.models import CampaignPostStatus

    meta = {"publish_continuation": {"job_id": "j"}}
    row = SimpleNamespace(status=CampaignPostStatus.pending, post_format="reel", content={}, meta=dict(meta))
    result = MagicMock()
    result.scalars.return_value.all.return_value = [row]
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)
    session.add = MagicMock()
    await set_post_format(session, campaign_id=uuid.uuid4(), client_id=uuid.uuid4(),
                          platform="instagram", post_format="reel", commit=False)
    assert row.meta == meta


@pytest.mark.asyncio
async def test_fn2_engine_records_the_platform_and_format_in_the_continuation():
    with Harness(PULL, server=FakeServer(processing_polls=10)) as h:
        with vp.publish_job_context("job-1"):
            assert await publish_once(h.store, pull_plan()) == "processing"
        cont = h.store.meta["publish_continuation"]
        assert cont["platform"] == PULL
        assert cont["post_format"] == "video"


@pytest.mark.asyncio
async def test_fn2_continuation_skips_and_clears_a_leg_whose_format_changed():
    job = _job_obj({"instagram": "processing", "x": "success"})
    leg = _leg(job.id, post_format="feed", record_format="reel")
    out = await _continue(job, [leg], {"instagram": "success"})
    out.dispatch.assert_not_awaited()
    out.clear.assert_awaited()
    # The leg is no longer part of this job; its result never stays "processing".
    assert out.finalize.await_args.args[3]["instagram"] != "processing"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending_approval", "rejected", None])
async def test_fn2_continuation_dispatches_nothing_when_the_campaign_is_not_publishable(status):
    job = _job_obj({"instagram": "processing"})
    out = await _continue(job, [_leg(job.id)], {"instagram": "success"}, campaign_status=status)
    out.dispatch.assert_not_awaited()
    out.schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn2_continuation_still_dispatches_for_a_failed_campaign_retry():
    job = _job_obj({"instagram": "processing"})
    out = await _continue(job, [_leg(job.id)], {"instagram": "success"}, campaign_status="failed")
    out.dispatch.assert_awaited_once()


# --- FN-1: retry while another leg of the job is processing ---------------------


async def _retry(job, legs, platform="x"):
    from app.routers.publishing import RetryRequest, retry_platform_publish

    user_id = uuid.uuid4()
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="failed")
    db = AsyncMock()
    db.add = MagicMock()
    bg = MagicMock()
    with (
        patch("app.routers.publishing.check_trial_not_expired", AsyncMock()),
        patch("app.routers.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.publishing.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.publishing.get_publish_job_for_campaign", AsyncMock(return_value=job)),
        patch("app.routers.publishing.list_campaign_posts_for_campaign", AsyncMock(return_value=legs)),
    ):
        await retry_platform_publish(
            campaign_id=campaign.id, body=RetryRequest(platform=platform), background_tasks=bg,
            current_user={"user_id": str(user_id)}, db=db,
        )
    return bg


@pytest.mark.asyncio
async def test_fn1_retry_is_refused_while_another_leg_of_the_job_is_processing():
    job = _job_obj({"instagram": "processing", "x": "X returned 500"})
    with pytest.raises(HTTPException) as exc:
        await _retry(job, [_leg(job.id, next_run_at=vp.wall_now() + 60)])
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "PUBLISH_IN_PROGRESS"
    assert "still being processed" in exc.value.detail["error"]["message"]


@pytest.mark.asyncio
async def test_fn1_retry_is_refused_when_only_the_leg_shows_the_continuation():
    job = _job_obj({"instagram": "boom", "x": "X returned 500"}, status="failed")
    with pytest.raises(HTTPException) as exc:
        await _retry(job, [_leg(job.id, next_run_at=vp.wall_now() + 60)])
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_fn1_retry_is_allowed_when_nothing_is_in_flight():
    job = _job_obj({"instagram": "boom", "x": "X returned 500"}, status="failed")
    leg = SimpleNamespace(platform="instagram", status="failed", post_format="reel", meta={})
    bg = await _retry(job, [leg])
    bg.add_task.assert_called_once()


@pytest.mark.asyncio
async def test_fn1_retry_worker_holds_the_job_while_another_leg_still_processes():
    from app.workers import publish_retry as retry

    hold, status, update = AsyncMock(), AsyncMock(), AsyncMock()
    with (
        patch.object(retry, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(retry, "update_job", update),
        patch.object(retry, "get_job",
                     AsyncMock(return_value=_job_obj({"instagram": "processing", "x": "retrying"}))),
        patch.object(retry, "dispatch_publish_for_platform", AsyncMock(return_value={"x": "success"})),
        patch.object(retry, "hold_publish_for_continuation", hold),
        patch.object(retry, "update_campaign_status", status),
    ):
        await retry.run_publish_retry(uuid.uuid4(), uuid.uuid4(), "x")
    status.assert_not_awaited()
    hold.assert_awaited_once()
    assert hold.await_args.args[3] == {"instagram": "processing", "x": "success"}
    assert all(c.kwargs.get("status") != "complete" for c in update.await_args_list)


@pytest.mark.asyncio
async def test_fn1_continuation_of_a_pending_job_keeps_and_dispatches_its_legs():
    job = _job_obj({"instagram": "processing", "x": "retrying"}, status="pending")
    out = await _continue(job, [_leg(job.id)], {"instagram": "processing"})
    out.dispatch.assert_awaited_once()
    out.clear.assert_not_awaited()
    out.schedule.assert_awaited_once()


@pytest.mark.asyncio
async def test_fn1_continuation_of_a_closed_job_fails_its_stranded_leg_plainly():
    from app.workers import publish_continuation as cont

    job = _job_obj({"x": "success"}, status="complete")
    out = await _continue(job, [_leg(job.id)], {"instagram": "success"})
    out.dispatch.assert_not_awaited()
    out.fail.assert_awaited_once()
    assert out.fail.await_args.kwargs["reason"] == cont.CONTINUATION_STRANDED
    out.clear.assert_awaited()
    details = json.loads(out.update.await_args.kwargs["error_details"])
    assert details == {"x": "success", "instagram": cont.CONTINUATION_STRANDED}


@pytest.mark.asyncio
async def test_fn1_recovery_sweep_fails_a_leg_stranded_without_a_continuation():
    from app.workers import publish_continuation as cont

    campaign_id = uuid.uuid4()
    stranded = SimpleNamespace(platform="instagram", status="pending", post_format="reel", campaign_id=campaign_id,
                               meta={"publish_progress": [{"step": "ig_container_x", "ref": "c"}]})
    job = _job_obj({"x": "success", "instagram": "processing"}, status="complete")
    fail, update, status = AsyncMock(), AsyncMock(), AsyncMock()
    scheduler = MagicMock()
    scheduler.get_job.return_value = None
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "list_legs_with_continuation", AsyncMock(return_value=[])),
        patch.object(cont, "list_stranded_publish_legs", AsyncMock(return_value=[stranded])),
        patch.object(cont, "get_publish_job_for_campaign", AsyncMock(return_value=job)),
        patch.object(cont, "set_publish_failure", fail),
        patch.object(cont, "update_job", update),
        patch.object(cont, "update_campaign_status", status),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        await cont.recover_publish_continuations()
    fail.assert_awaited_once()
    assert fail.await_args.kwargs["reason"] == cont.CONTINUATION_STRANDED
    details = json.loads(update.await_args.kwargs["error_details"])
    assert details["instagram"] == cont.CONTINUATION_STRANDED
    assert status.await_args.args[2] == "partially_published"


@pytest.mark.asyncio
async def test_fn1_recovery_sweep_leaves_a_leg_of_a_job_still_in_progress():
    from app.workers import publish_continuation as cont

    stranded = SimpleNamespace(platform="instagram", status="pending", post_format="reel", campaign_id=uuid.uuid4(),
                               meta={"publish_progress": [{"step": "ig_container_x", "ref": "c"}]})
    fail = AsyncMock()
    scheduler = MagicMock()
    scheduler.get_job.return_value = None
    with (
        patch.object(cont, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(cont, "list_legs_with_continuation", AsyncMock(return_value=[])),
        patch.object(cont, "list_stranded_publish_legs", AsyncMock(return_value=[stranded])),
        patch.object(cont, "get_publish_job_for_campaign",
                     AsyncMock(return_value=_job_obj({"instagram": "processing"}))),
        patch.object(cont, "set_publish_failure", fail),
        patch("app.scheduler.scheduler.scheduler", scheduler),
    ):
        await cont.recover_publish_continuations()
    fail.assert_not_awaited()


# --- FN-3: one in-flight guard on every route that changes a leg or its media ---


def _ready_video(item_id, status="ready"):
    return SimpleNamespace(id=item_id, media_type="video", meta={"status": status, "storage_path": "c/v.mp4"})


def _using_leg(media_id, platform="x", post_format="video"):
    return SimpleNamespace(platform=platform, status="pending", post_format=post_format,
                           media_refs=[str(media_id)],
                           meta={"publish_continuation": {"job_id": "j", "kind": "uploading",
                                                          "next_run_at": vp.wall_now() + 5}})


@pytest.mark.asyncio
async def test_fn3_video_delete_is_refused_while_a_leg_using_it_uploads():
    from app.services import video_assets
    from app.services.video_assets import VideoUploadRefused

    item = _ready_video(uuid.uuid4())
    db = AsyncMock()
    strip = AsyncMock()
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "strip_media_ref_from_posts", strip),
        patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
              AsyncMock(return_value=[_using_leg(item.id)])),
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.delete_video_asset(db, SimpleNamespace(id=uuid.uuid4(), status="approved"), item)
    assert exc.value.status == 409 and exc.value.code == "MEDIA_PUBLISH_IN_PROGRESS"
    strip.assert_not_awaited()
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn3_video_delete_rechecks_ready_after_the_lock():
    """SEC6: the route saw a pending upload; a confirm made it ready before the lock."""
    from app.services import video_assets
    from app.services.video_assets import VideoUploadRefused

    item = _ready_video(uuid.uuid4(), status="pending")

    async def _confirmed(obj, **_kwargs):
        if obj is item:
            obj.meta = {**obj.meta, "status": "ready"}

    db = AsyncMock()
    db.refresh = AsyncMock(side_effect=_confirmed)
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "strip_media_ref_from_posts", AsyncMock()),
        patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.delete_video_asset(db, SimpleNamespace(id=uuid.uuid4(), status="published"), item)
        assert exc.value.code == "CAMPAIGN_NOT_EDITABLE"
        # The confirm route only drops an upload that is still pending.
        await video_assets.delete_video_asset(
            db, SimpleNamespace(id=uuid.uuid4(), status="published"), item, pending_only=True
        )
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn3_cancelling_a_pending_upload_is_always_allowed():
    from app.services import video_assets

    item = _media_video("pending")
    db = AsyncMock()
    db.add = MagicMock()
    remove_object = AsyncMock()
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "strip_media_ref_from_posts", AsyncMock()),
        patch.object(video_assets, "delete_video_object", remove_object),
    ):
        await video_assets.delete_video_asset(db, SimpleNamespace(id=uuid.uuid4(), status="published"), item)
    # FN-5: the cancel is honoured as a tombstone; the object is deleted now.
    assert item.meta["status"] == "cancelled"
    remove_object.assert_awaited_once_with("c/v.mp4")
    db.delete.assert_not_awaited()


def _media_video(status, campaign_id=None, expires_in_hours=2):
    from datetime import datetime, timedelta, timezone

    from app.db.repositories.models import MediaItem

    return MediaItem(
        id=uuid.uuid4(), campaign_id=campaign_id or uuid.uuid4(), client_id=uuid.uuid4(), url="https://s/v.mp4",
        media_type="video",
        meta={"status": status, "storage_path": "c/v.mp4", "declared_bytes": 1,
              "expires_at": (datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)).isoformat()},
    )


# --- FN-5, FN-8, FN-11: tombstones, orphan sweep, replace -----------------------


@pytest.mark.asyncio
async def test_fn5_confirm_refuses_a_tombstoned_upload():
    from app.services import video_assets
    from app.services.video_assets import VideoUploadRefused

    item = _media_video("cancelled")
    read = AsyncMock()
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=item)),
        patch.object(video_assets.supabase_storage, "read_range", read),
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(AsyncMock(), SimpleNamespace(id=item.campaign_id), item)
    assert exc.value.code == "VIDEO_UPLOAD_CANCELLED" and exc.value.status == 409
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn5_a_tombstone_keeps_its_slot_under_the_cap_until_its_link_expires():
    from app.services import video_assets
    from app.services.video_assets import VideoUploadRefused

    items = [_media_video("ready") for _ in range(4)] + [_media_video("cancelled")]
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "list_video_items", AsyncMock(return_value=items)),
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.sign_video_upload(AsyncMock(), SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4()),
                                                 filename="a.mp4", content_type="video/mp4", byte_size=10)
    assert exc.value.code == "VIDEO_LIMIT_REACHED"
    assert "cancelled upload keeps its place" in exc.value.message


@pytest.mark.asyncio
async def test_fn11_replaces_id_frees_a_slot_only_for_a_ready_video_of_the_campaign():
    from app.services import video_assets
    from app.services.video_assets import VideoUploadRefused

    items = [_media_video("ready") for _ in range(4)] + [_media_video("pending")]
    for replaces in (str(uuid.uuid4()), str(items[-1].id)):
        with (
            patch.object(video_assets, "lock_campaign_media", AsyncMock()),
            patch.object(video_assets, "list_video_items", AsyncMock(return_value=items)),
        ):
            with pytest.raises(VideoUploadRefused):
                await video_assets.sign_video_upload(
                    AsyncMock(), SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4()),
                    filename="a.mp4", content_type="video/mp4", byte_size=10, replaces_id=replaces,
                )


@pytest.mark.asyncio
async def test_fn5_the_expired_sweep_also_removes_tombstones():
    from app.services import video_assets

    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=result)
    await video_assets.sweep_expired_video_uploads(db)
    sql = str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "cancelled" in sql and "pending" in sql


@pytest.mark.asyncio
async def test_fn5_orphan_sweep_deletes_only_old_untracked_objects():
    from app.services import video_assets

    old, new = "2026-01-01T00:00:00+00:00", "2999-01-01T00:00:00+00:00"
    pages = {
        "": [{"name": "camp-a", "id": None}, {"name": "stray.mp4", "id": "1", "created_at": old}],
        "camp-a": [
            {"name": "tracked.mp4", "id": "2", "created_at": old},
            {"name": "orphan.mp4", "id": "3", "created_at": old},
            {"name": "fresh.mp4", "id": "4", "created_at": new},
        ],
    }

    async def _page(bucket, prefix, *, limit=100, offset=0):
        assert limit <= 100
        return pages.get(prefix, [])

    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["camp-a/tracked.mp4"]
    db.execute = AsyncMock(return_value=result)
    remove = AsyncMock()
    with (
        patch.object(video_assets.supabase_storage, "list_objects_page", _page),
        patch.object(video_assets, "delete_video_object", remove),
    ):
        removed = await video_assets.sweep_orphan_video_objects(db)
    assert removed == 1
    remove.assert_awaited_once_with("camp-a/orphan.mp4")


@pytest.mark.asyncio
async def test_fn5_list_objects_page_is_bounded_and_tolerates_a_missing_prefix():
    import httpx

    from app.integrations import supabase_storage

    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(404 if seen.get("second") else 200, json=[{"name": "a", "id": None}, "junk"])

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    with (
        patch.object(supabase_storage.settings, "SUPABASE_URL", "https://proj.supabase.co"),
        patch.object(supabase_storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service"),
        patch.object(supabase_storage.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw)),
    ):
        entries = await supabase_storage.list_objects_page("campaign-videos", "x", limit=5000)
        assert entries == [{"name": "a", "id": None}]
        assert seen["body"]["limit"] == supabase_storage.LIST_PAGE_MAX
        seen["second"] = True
        assert await supabase_storage.list_objects_page("campaign-videos", "missing") == []


def test_fn5_sign_route_is_rate_limited_per_session():
    from app.routers import campaign_videos

    request = SimpleNamespace(headers={"authorization": "Bearer abc"}, client=SimpleNamespace(host="1.2.3.4"))
    key = campaign_videos._session_key(request)
    assert key.startswith("session:") and "abc" not in key
    assert campaign_videos.SIGN_RATE_LIMIT == "20/minute"


@pytest.mark.asyncio
async def test_fn8_confirm_of_a_replacement_moves_unpublished_legs_and_removes_the_old_video():
    from app.services import video_assets

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
    old = _media_video("ready", campaign.id)
    new = _media_video("pending", campaign.id)
    leg = SimpleNamespace(platform="instagram", status="pending", post_format="reel",
                          media_refs=[str(old.id)], meta={})
    published = SimpleNamespace(platform="x", status="published", post_format="video",
                                media_refs=[str(uuid.uuid4())], meta={})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=old)),
        patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
              AsyncMock(return_value=[leg, published])),
    ):
        path = await video_assets._swap_replaced_video(db, campaign, str(old.id), new)
    assert leg.media_refs == [str(new.id)]
    assert path == "c/v.mp4"
    db.delete.assert_awaited_once_with(old)


@pytest.mark.asyncio
async def test_fn8_replace_keeps_the_old_video_when_a_published_or_in_flight_leg_uses_it():
    from app.services import video_assets

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="pending_approval")
    old = _media_video("ready", campaign.id)
    new = _media_video("pending", campaign.id)
    published = SimpleNamespace(platform="x", status="published", post_format="video",
                                media_refs=[str(old.id)], meta={})
    other = SimpleNamespace(platform="instagram", status="pending", post_format="reel",
                            media_refs=[str(old.id)], meta={})
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=old)),
        patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign",
              AsyncMock(return_value=[published, other])),
    ):
        path = await video_assets._swap_replaced_video(db, campaign, str(old.id), new)
    assert path is None
    assert published.media_refs == [str(old.id)]
    assert other.media_refs == [str(new.id)]
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn3_pool_image_delete_is_refused_while_a_carousel_using_it_publishes():
    from app.routers.campaign_media import delete_campaign_media_item

    user_id = uuid.uuid4()
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved", image_url=None)
    item = SimpleNamespace(id=uuid.uuid4(), media_type="image", url="https://x/y.png")
    strip = AsyncMock()
    with (
        patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaign_media.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.campaign_media.lock_campaign_media", AsyncMock()),
        patch("app.routers.campaign_media.get_media_item", AsyncMock(return_value=item)),
        patch("app.routers.campaign_media.list_campaign_posts_for_campaign",
              AsyncMock(return_value=[_using_leg(item.id, platform="threads", post_format="carousel")])),
        patch("app.routers.campaign_media.strip_media_ref_from_posts", strip),
    ):
        with pytest.raises(HTTPException) as exc:
            await delete_campaign_media_item(campaign_id=campaign.id, media_item_id=item.id,
                                             current_user={"user_id": str(user_id)}, db=AsyncMock())
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"
    strip.assert_not_awaited()


@pytest.mark.asyncio
async def test_fn3_post_text_edit_is_refused_while_that_leg_publishes():
    from app.routers.campaigns import patch_campaign
    from app.schemas.campaign import CampaignPatch

    user_id = uuid.uuid4()
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved")
    leg = _using_leg(uuid.uuid4(), platform="x")
    db = AsyncMock()
    db.add = MagicMock()
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[leg])),
    ):
        with pytest.raises(HTTPException) as exc:
            await patch_campaign(campaign_id=campaign.id, body=CampaignPatch(x_post="new"),
                                 current_user={"user_id": str(user_id)}, db=db)
    assert exc.value.status_code == 409
    db.commit.assert_not_awaited()


def test_fn3_in_flight_predicate():
    now = 1_800_000_000.0
    pending = lambda meta, status="pending": SimpleNamespace(  # noqa: E731
        status=status, platform="x", post_format="video", meta=meta)
    assert vp.leg_publish_in_flight(pending({"publish_claim": {"expires_at": now + 10}}), now_epoch=now)
    assert not vp.leg_publish_in_flight(pending({"publish_claim": {"expires_at": now - 10}}), now_epoch=now)
    assert vp.leg_publish_in_flight(pending({"publish_continuation": {"kind": "processing", "next_run_at": 0}}),
                                    now_epoch=now)
    assert not vp.leg_publish_in_flight(pending({"publish_attempt": {"step": "p"}}), now_epoch=now)
    assert vp.leg_publish_in_flight(pending({"publish_attempt": {"step": "p"}}), include_attempt=True, now_epoch=now)
    assert not vp.leg_publish_in_flight(pending({}, status="failed"), now_epoch=now)


# --- FN-6: reschedule gate, fire-time gate, scheduled edits ----------------------


async def _reschedule(violations, platforms=None, existing_platforms=("x",)):
    from datetime import datetime, timedelta, timezone

    from app.routers import publishing as pub

    user_id = uuid.uuid4()
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved",
                               scheduled_at=datetime(2030, 1, 1))
    job = SimpleNamespace(id=uuid.uuid4(), scheduled_at=None)
    sched = MagicMock()
    sched.get_job.return_value = SimpleNamespace(args=[str(job.id), str(campaign.id), list(existing_platforms)])
    validate = AsyncMock(return_value=violations)
    with (
        patch.object(pub, "get_campaign", AsyncMock(return_value=campaign)),
        patch.object(pub, "get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch.object(pub, "get_scheduled_job", AsyncMock(return_value=job)),
        patch.object(pub, "update_campaign_scheduled_at", AsyncMock()),
        patch.object(pub, "validate_campaign_for_publish", validate),
        patch.object(pub, "scheduler", sched),
    ):
        when = datetime.now(timezone.utc) + timedelta(days=1)
        await pub.reschedule_campaign_publish(
            campaign_id=campaign.id, body=pub.ScheduleRequest(scheduled_at=when, platforms=platforms),
            current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    return sched, validate, job, campaign


@pytest.mark.asyncio
async def test_fn6_reschedule_runs_the_gate_for_the_new_platforms():
    violations = [{"platform": "instagram", "post_format": "reel", "messages": ["An Instagram Reel needs exactly one video."]}]
    with pytest.raises(HTTPException) as exc:
        await _reschedule(violations, platforms=["instagram"])
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "FORMAT_VALIDATION_FAILED"
    assert exc.value.detail["error"]["message"] == "An Instagram Reel needs exactly one video."


@pytest.mark.asyncio
async def test_fn6_reschedule_updates_the_job_args_with_the_platforms():
    sched, validate, job, campaign = await _reschedule([], platforms=["instagram"])
    assert validate.await_args.kwargs["platforms"] == ["instagram"]
    assert sched.modify_job.call_args.kwargs["args"] == [str(job.id), str(campaign.id), ["instagram"]]


@pytest.mark.asyncio
async def test_fn6_reschedule_keeps_and_gates_the_existing_platforms():
    sched, validate, job, campaign = await _reschedule([], platforms=None, existing_platforms=("x",))
    assert validate.await_args.kwargs["platforms"] == ["x"]


@pytest.mark.asyncio
async def test_fn6_run_publish_dispatches_with_the_fire_time_gate():
    from app.workers import publish as worker

    dispatch = AsyncMock(return_value={"x": "success"})
    with (
        patch.object(worker, "get_session_context", return_value=_session_ctx(AsyncMock())),
        patch.object(worker, "dispatch_publish", dispatch),
        patch.object(worker, "finalize_publish_results", AsyncMock()),
        patch.object(worker, "update_job", AsyncMock()),
    ):
        await worker.run_publish(uuid.uuid4(), uuid.uuid4(), ["x"])
    assert dispatch.await_args.kwargs["fire_time_gate"] is True


@pytest.mark.asyncio
async def test_fn6_fire_time_gate_fails_the_leg_plainly_and_never_posts():
    from app.services import publishing as pub

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved")
    conn = SimpleNamespace(platform="instagram", encrypted_credentials="enc")
    violations = [{"platform": "instagram", "post_format": "reel",
                   "messages": ["The video for this Instagram Reel is no longer available. Choose a video again."]}]
    fail, decrypt = AsyncMock(), MagicMock()
    with (
        patch.object(pub, "get_campaign", AsyncMock(return_value=campaign)),
        patch.object(pub, "get_connections_for_client", AsyncMock(return_value=[conn])),
        patch("app.services.pre_publish_validation.validate_campaign_for_publish",
              AsyncMock(return_value=violations)) as validate,
        patch.object(pub, "set_publish_failure", fail),
        patch.object(pub, "decrypt_credential", decrypt),
    ):
        results = await pub.dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4(), [], fire_time_gate=True)
    assert results == {"instagram": violations[0]["messages"][0]}
    assert validate.await_args.kwargs["fire_time"] is True
    fail.assert_awaited_once()
    decrypt.assert_not_called()


@pytest.mark.asyncio
async def test_fn6_fire_time_validation_skips_only_the_video_fit_check():
    from app.services import pre_publish_validation as ppv

    item_id = uuid.uuid4()
    item = SimpleNamespace(id=item_id, media_type="video", url="https://s/v.mp4",
                           meta={"status": "ready", "duration_seconds": 1200})
    with (
        patch.object(ppv, "get_media_items_by_ids", AsyncMock(return_value=[item])),
        patch.object(ppv, "video_metadata_from_meta", MagicMock(return_value=object())),
        patch.object(ppv, "validate_video", MagicMock(return_value=["Too long."])),
    ):
        gate = await ppv.video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", [str(item_id)])
        fire = await ppv.video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel", [str(item_id)],
                                                    fire_time=True)
    assert gate == ["Too long."]
    assert fire == []
    # A missing video is still caught at fire time.
    with patch.object(ppv, "get_media_items_by_ids", AsyncMock(return_value=[])):
        missing = await ppv.video_selection_violations(AsyncMock(), uuid.uuid4(), "instagram", "reel",
                                                       [str(item_id)], fire_time=True)
    assert missing and "no longer available" in missing[0]
