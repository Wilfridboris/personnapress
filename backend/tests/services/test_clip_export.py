"""Clip export service (Story 31.9): fingerprint, sweep, retention hooks."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.db.repositories.models import Clip, utcnow
from app.services.clipping import clip_export

S = "app.services.clipping.clip_export"


def _clip(**kw):
    now = utcnow()
    base = dict(
        id=uuid.uuid4(), recording_id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(), status="accepted",
        origin="manual", start_seconds=10.0, end_seconds=40.0, title="t", created_at=now, updated_at=now,
    )
    base.update(kw)
    return Clip(**base)


def test_fingerprint_covers_range_keep_segments_crop_and_captions_only():
    a = _clip()
    fp = clip_export.output_fingerprint(a)
    assert fp == clip_export.output_fingerprint(_clip(id=a.id, title="other", hook="h"))
    for change in (
        {"start_seconds": 11.0},
        {"end_seconds": 39.0},
        {"keep_segments": [[10.0, 20.0], [25.0, 40.0]]},
        {"crop": {"aspect": "9:16", "mode": "manual", "manual_x": 0.3}},
        {"captions": {"v": 1, "enabled": True, "style": "bold"}},
    ):
        assert clip_export.output_fingerprint(_clip(**change)) != fp, change


def test_start_export_and_in_flight():
    c = _clip()
    with patch(f"{S}.max_upload_bytes", return_value=10_000):
        export_id = clip_export.start_export(c, byte_size=100, quality="720p", target="local")
    assert clip_export.is_in_flight(c) and clip_export.is_current(c, export_id)
    assert c.export["expires_at"] > c.export["started_at"]


def _result(rows):
    res = MagicMock()
    res.scalars.return_value.all.return_value = rows
    return res


async def test_sweep_fails_expired_exports_and_cleans_their_objects():
    c = _clip()
    with patch(f"{S}.max_upload_bytes", return_value=10_000):
        clip_export.start_export(c, byte_size=100, quality="1080p", target="local")
    path = c.export["storage_path"]
    c.export["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(side_effect=[_result([c]), _result([c])])
    with patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock()
    ) as deleted:
        failed, cleaned = await clip_export.sweep_clip_exports(db)
    assert (failed, cleaned) == (1, 1)
    assert c.export_state == "failed" and c.export["error_code"] == "expired"
    assert "pending_delete_path" not in c.export
    deleted.assert_awaited_once_with("campaign-videos", path)
    assert db.commit.await_count == 2


async def test_sweep_keeps_the_pending_path_when_delete_fails():
    c = _clip(export_state="failed")
    path = clip_export.export_object_path(c, uuid.uuid4())
    c.export = {"id": "x", "pending_delete_path": path}
    db = AsyncMock()
    db.add = MagicMock()
    db.execute = AsyncMock(side_effect=[_result([]), _result([c])])
    with patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock(side_effect=httpx.ConnectError("down"))
    ):
        failed, cleaned = await clip_export.sweep_clip_exports(db)
    assert (failed, cleaned) == (0, 0) and c.export["pending_delete_path"] == path
    db.rollback.assert_awaited()


async def test_missing_object_counts_as_deleted():
    req = httpx.Request("DELETE", "https://x")
    err = httpx.HTTPStatusError("gone", request=req, response=httpx.Response(404, request=req))
    with patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock(side_effect=err)
    ):
        assert await clip_export.delete_export_object("clip-exports/a/b/c-export-d.mp4") is True


async def test_sweep_query_targets_expired_exporting_rows():
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_result([]), _result([])])
    await clip_export.sweep_clip_exports(db)
    from sqlalchemy.dialects import postgresql

    sql = str(db.execute.await_args_list[0].args[0].compile(dialect=postgresql.dialect()))
    assert "clips.export_state =" in sql and "clips.export ->>" in sql and "FOR UPDATE SKIP LOCKED" in sql
    second = str(db.execute.await_args_list[1].args[0].compile(dialect=postgresql.dialect()))
    assert "clips.export ? " in second and "FOR UPDATE SKIP LOCKED" in second


async def test_delete_recording_exports_deletes_the_recording_prefix():
    cid, rid = uuid.uuid4(), uuid.uuid4()
    with patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_prefix", AsyncMock(return_value=2)
    ) as prefix:
        await clip_export.delete_recording_exports(cid, rid)
    prefix.assert_awaited_once_with("campaign-videos", f"clip-exports/{cid}/{rid}")


async def test_delete_recording_exports_is_best_effort():
    with patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_prefix", AsyncMock(side_effect=RuntimeError("x"))
    ):
        await clip_export.delete_recording_exports(uuid.uuid4(), uuid.uuid4())


async def test_recording_delete_removes_clip_exports_after_commit():
    from app.routers.recordings import delete_recording
    from tests.routers.test_clips_router import _client, _recording, _user

    user_id = uuid.uuid4()
    client = _client(user_id)
    rec = _recording(client.id, user_id)
    db = AsyncMock()
    order = []
    db.commit = AsyncMock(side_effect=lambda: order.append("commit"))
    with patch("app.routers.recordings.get_client", AsyncMock(return_value=client)), patch(
        "app.routers.recordings.get_recording", AsyncMock(return_value=rec)
    ), patch("app.routers.recordings.delete_audio_objects", AsyncMock(return_value=True)), patch(
        "app.routers.recordings.delete_recording_exports", AsyncMock(side_effect=lambda *a: order.append("exports"))
    ) as exports:
        await delete_recording(client.id, rec.id, _user(user_id), db)
    exports.assert_awaited_once_with(client.id, rec.id)
    assert order == ["commit", "exports"]


async def test_account_deletion_removes_clip_exports_after_commit():
    from app.workers import cleanup

    sub = MagicMock()
    sub.user_id = uuid.uuid4()
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(**{"scalars.return_value.all.return_value": [sub]}))
    order = []
    db.commit = AsyncMock(side_effect=lambda: order.append("commit"))
    cid, rid = uuid.uuid4(), uuid.uuid4()
    from app.services import account_service

    targets = account_service.WipeTargets(recording_keys=[(cid, rid)])
    with patch.object(cleanup, "wipe_user", AsyncMock(return_value=targets)), \
         patch.object(account_service, "delete_campaign_documents", AsyncMock()), \
         patch.object(account_service, "_delete_prefix", AsyncMock()), \
         patch.object(account_service, "delete_audio_objects", AsyncMock()), \
         patch.object(account_service, "delete_recording_exports", AsyncMock(side_effect=lambda *a: order.append("exports"))) as ex, \
         patch.object(cleanup, "sentry_sdk"):
        await cleanup._phase2_delete(db)
    ex.assert_awaited_once_with(cid, rid)
    assert order == ["commit", "exports"]


async def test_hourly_sweep_runs_clip_exports_after_video_uploads():
    from app.workers import cleanup

    session = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    with patch.object(cleanup, "async_session_factory", factory), \
         patch.object(cleanup, "sweep_expired_video_uploads", AsyncMock(side_effect=RuntimeError("x"))), \
         patch.object(cleanup, "sweep_clip_exports", AsyncMock(return_value=(1, 0))) as sweep, \
         patch.object(cleanup, "sweep_media_staging", AsyncMock(return_value=0)), \
         patch.object(cleanup, "sweep_image_uploads", AsyncMock(return_value=0)), \
         patch.object(cleanup, "sentry_sdk"):
        await cleanup.video_upload_cleanup()
    sweep.assert_awaited_once_with(session)


async def test_verify_export_reads_the_export_bucket_with_the_declared_size():
    with patch(f"{S}.verify_stored_video", AsyncMock(return_value={"status": "ready"})) as verify:
        await clip_export.verify_export("clip-exports/a/b/c-export-d.mp4", 1234)
    verify.assert_awaited_once_with("campaign-videos", "clip-exports/a/b/c-export-d.mp4", declared_bytes=1234)


def test_check_against_render_allows_a_small_duration_difference():
    clip_export.check_against_render({"width": 1080, "height": 1920, "duration_seconds": 30.0},
                                     {"width": 1080, "height": 1920, "duration_seconds": 30.4})
    clip_export.check_against_render({}, {"width": 1, "height": 1, "duration_seconds": 1.0})


async def test_client_delete_removes_clip_exports_after_commit():
    from app.routers.clients import delete_client_detail

    user_id = uuid.uuid4()
    client = MagicMock()
    client.id, client.user_id = uuid.uuid4(), user_id
    rec_a, rec_b = uuid.uuid4(), uuid.uuid4()
    db = AsyncMock()
    order = []
    db.commit = AsyncMock(side_effect=lambda: order.append("commit"))
    from app.services.account_service import WipeTargets

    targets = WipeTargets(client_ids=[client.id], recording_keys=[(client.id, rec_a), (client.id, rec_b)])
    with patch("app.routers.clients.get_client", AsyncMock(return_value=client)), patch(
        "app.routers.clients.collect_wipe_targets", AsyncMock(return_value=targets)
    ), patch("app.routers.clients.delete_client", AsyncMock(return_value=[])), patch(
        "app.services.account_service.delete_campaign_documents", AsyncMock()
    ), patch("app.services.account_service.delete_audio_objects", AsyncMock()), patch(
        "app.services.account_service.delete_campaign_videos", AsyncMock()
    ), patch("app.services.account_service._delete_prefix", AsyncMock()), patch(
        "app.services.account_service.delete_recording_exports", AsyncMock(side_effect=lambda *a: order.append("exports"))
    ) as exports:
        await delete_client_detail(client.id, {"user_id": str(user_id)}, db)
    assert [c.args for c in exports.await_args_list] == [(client.id, rec_a), (client.id, rec_b)]
    assert order == ["commit", "exports", "exports"]
