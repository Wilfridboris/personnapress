"""Clip export routes (Epic 31, Story 31.9): start, confirm, fail, cancel, 404s, 409s, stale on edit, storage paths."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.clip import (
    ClipExportFailRequest,
    ClipExportRef,
    ClipExportStartRequest,
    ClipResponse,
)
from app.services.clipping import clip_export
from app.services.video_assets import VideoUploadRefused
from app.services.video_constraints import VIDEO_CONSTRAINTS
from tests.routers.test_clips_router import C, R, _clip, _recording, _user, db, owner  # noqa: F401

S = "app.services.clipping.clip_export"

KEY = next(iter(VIDEO_CONSTRAINTS))

FACTS = {
    "status": "ready", "byte_size": 5000, "duration_seconds": 30.0, "width": 1080, "height": 1920,
    "coded_width": 1080, "coded_height": 1920, "rotation": 0, "container": "mp4", "major_brand": "isom",
    "declared_container": "mp4", "video_codec": "h264", "audio_codec": "aac", "video_codec_tag": "avc1",
    "audio_codec_tag": "mp4a", "frame_rate": 30.0, "has_audio": True, "moov_at_end": False, "etag": "e1",
    "probe_bytes_read": 9000, "verified_at": "2026-11-30T12:00:00+00:00",
}


def _start_body(**kw):
    base = {"target": "local", "quality": "1080p", "byte_size": 5000, "encoder": "hardware",
            "duration_seconds": 30.0, "width": 1080, "height": 1920, "elapsed_seconds": 14.0, "realtime_factor": 2.1}
    base.update(kw)
    return ClipExportStartRequest.model_validate(base)


def _patches(client, rec, clip):
    return (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
    )


def _setup(owner, status="accepted"):
    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status=status)
    return user_id, client, rec, clip


def _storage():
    return (
        patch(f"{S}.supabase_storage.storage_configured", return_value=True),
        patch(f"{S}.supabase_storage.list_files", AsyncMock(return_value=[])),
        patch(f"{S}.supabase_storage.ensure_public_bucket", AsyncMock()),
        patch(f"{S}.supabase_storage.create_signed_upload", AsyncMock(return_value="tok")),
        patch(f"{S}.supabase_storage.delete_file", AsyncMock()),
    )


async def _start(client, rec, clip, user_id, db, **kw):
    from app.routers.clips import start_clip_export

    p = _patches(client, rec, clip)
    s = _storage()
    with p[0], p[1], p[2], s[0], s[1], s[2], s[3], s[4]:
        return await start_clip_export(client.id, rec.id, clip.id, _start_body(**kw), _user(user_id), db)


# ── Start ────────────────────────────────────────────────────────────────────


async def test_start_sets_exporting_and_returns_a_signed_upload_for_a_server_path(owner, db):
    user_id, client, rec, clip = _setup(owner)
    clip.export_stale = True
    res = await _start(client, rec, clip, user_id, db)
    assert clip.export_state == "exporting" and clip.export_stale is False
    path = clip.export["storage_path"]
    assert path == f"clip-exports/{client.id}/{rec.id}/{clip.id}-export-{res.export_id}.mp4"
    assert res.upload.object_name == path and res.upload.bucket == "campaign-videos"
    assert res.upload.token == "tok" and res.upload.content_type == "video/mp4"
    assert res.upload.endpoint.endswith("/storage/v1/upload/resumable/sign")
    assert clip.export["declared_bytes"] == 5000 and clip.export["fingerprint"].startswith("v1:")
    assert clip.export["render"]["encoder"] == "hardware" and clip.export["quality"] == "1080p"
    # Storage paths never reach the browser.
    dumped = res.clip.model_dump_json()
    assert "clip-exports" not in dumped and "declared_bytes" not in dumped
    db.commit.assert_awaited()


async def test_suggested_clip_can_be_exported(owner, db):
    user_id, client, rec, clip = _setup(owner, status="suggested")
    await _start(client, rec, clip, user_id, db)
    assert clip.export_state == "exporting" and clip.status == "suggested"


async def test_discarded_clip_is_409(owner, db):
    user_id, client, rec, clip = _setup(owner, status="discarded")
    with pytest.raises(HTTPException) as exc:
        await _start(client, rec, clip, user_id, db)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"


async def test_second_start_while_in_flight_is_409_until_it_expires(owner, db):
    user_id, client, rec, clip = _setup(owner)
    await _start(client, rec, clip, user_id, db)
    first = clip.export["id"]
    with pytest.raises(HTTPException) as exc:
        await _start(client, rec, clip, user_id, db)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "EXPORT_IN_PROGRESS"
    # Past the expiry the old export is superseded.
    clip.export["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    res = await _start(client, rec, clip, user_id, db)
    assert str(res.export_id) != first and clip.export_state == "exporting"


async def test_start_refuses_an_oversized_file(owner, db):
    user_id, client, rec, clip = _setup(owner)
    with pytest.raises(HTTPException) as exc:
        await _start(client, rec, clip, user_id, db, byte_size=10 * 1024 * 1024 * 1024)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "VIDEO_TOO_LARGE"
    assert clip.export_state is None


def test_start_body_is_validated():
    for bad in ({"byte_size": 0}, {"quality": "4k"}, {"target": "cloud"}, {"extra": 1}, {"realtime_factor": float("nan")}):
        with pytest.raises(ValidationError):
            _start_body(**bad)


async def test_re_export_keeps_the_old_file_until_the_new_one_is_confirmed(owner, db):
    from app.routers.clips import confirm_clip_export

    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)  # start deletes nothing (no delete_file awaited there)
    new_name = clip.export["storage_path"].rsplit("/", 1)[1]
    other = uuid.uuid4()
    listing = [
        {"name": f"{clip.id}-export-old.mp4", "id": "1"},
        {"name": new_name, "id": "3"},
        {"name": f"{other}-export-x.mp4", "id": "2"},
        {"name": "folder", "id": None},
    ]
    p = _patches(client, rec, clip)
    with p[0], p[1], p[2], patch(f"{C}.clip_export.verify_export", AsyncMock(return_value=dict(FACTS))), patch(
        f"{S}.connected_video_formats_for_client", AsyncMock(return_value=[])
    ), patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.list_files", AsyncMock(return_value=listing)
    ) as listed, patch(f"{S}.supabase_storage.delete_file", AsyncMock()) as deleted:
        await confirm_clip_export(client.id, rec.id, clip.id, ClipExportRef(export_id=res.export_id), _user(user_id), db)
    deleted.assert_awaited_once_with("campaign-videos", f"clip-exports/{client.id}/{rec.id}/{clip.id}-export-old.mp4")
    assert listed.await_args.kwargs["search"] == f"{clip.id}-export-"


async def test_start_does_not_delete_the_previous_export(owner, db):
    user_id, client, rec, clip = _setup(owner)
    clip.export_state = "exported"
    clip.export = {"id": "old", "storage_path": f"clip-exports/{client.id}/{rec.id}/{clip.id}-export-old.mp4"}
    from app.routers.clips import start_clip_export

    p = _patches(client, rec, clip)
    s = _storage()
    with p[0], p[1], p[2], s[0], s[1], s[2], s[3], patch(f"{S}.supabase_storage.delete_file", AsyncMock()) as deleted:
        await start_clip_export(client.id, rec.id, clip.id, _start_body(), _user(user_id), db)
    deleted.assert_not_awaited()


async def test_an_edit_during_the_render_is_stale_from_the_start(owner, db):
    user_id, client, rec, clip = _setup(owner)
    rendered = {"start_seconds": clip.start_seconds, "end_seconds": clip.end_seconds, "keep_segments": None,
                "crop": None, "captions": None}
    clip.captions = {"v": 1, "enabled": True}  # edited after the browser rendered
    res = await _start(client, rec, clip, user_id, db, rendered_edit=rendered)
    assert clip.export_stale is True
    await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert clip.export_state == "exported" and clip.export_stale is True


async def test_rendered_edit_matching_the_clip_is_not_stale(owner, db):
    user_id, client, rec, clip = _setup(owner)
    rendered = {"start_seconds": clip.start_seconds, "end_seconds": clip.end_seconds, "keep_segments": None,
                "crop": None, "captions": None}
    res = await _start(client, rec, clip, user_id, db, rendered_edit=rendered)
    await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert clip.export_stale is False


async def test_confirm_refuses_a_file_that_does_not_match_the_render(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    wrong = dict(FACTS, width=720, height=1280)
    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=AsyncMock(return_value=wrong))
    assert exc.value.detail["error"]["code"] == "EXPORT_MISMATCH" and clip.export_state == "failed"
    long = dict(FACTS, duration_seconds=45.0)
    res = await _start(client, rec, clip, user_id, db)
    with pytest.raises(HTTPException):
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=AsyncMock(return_value=long))


async def test_confirm_after_a_503_can_be_retried(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    outage = AsyncMock(side_effect=VideoUploadRefused("STORAGE_UNAVAILABLE", "Try again.", 503, retryable=True))
    with pytest.raises(HTTPException):
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=outage)
    await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert clip.export_state == "exported"


async def test_sign_failure_fails_the_export_and_returns_503(owner, db):
    from app.routers.clips import start_clip_export

    user_id, client, rec, clip = _setup(owner)
    p = _patches(client, rec, clip)
    s = _storage()
    import httpx

    with p[0], p[1], p[2], s[0], s[1], s[2], s[4], patch(
        f"{S}.supabase_storage.create_signed_upload", AsyncMock(side_effect=httpx.ConnectError("down"))
    ):
        with pytest.raises(HTTPException) as exc:
            await start_clip_export(client.id, rec.id, clip.id, _start_body(), _user(user_id), db)
    assert exc.value.status_code == 503 and exc.value.detail["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert clip.export_state == "failed" and clip.export["error_code"] == "upload_failed"


# ── Confirm ──────────────────────────────────────────────────────────────────


async def _confirm(client, rec, clip, user_id, db, export_id, *, verify=None, fits=None):
    from app.routers.clips import confirm_clip_export

    p = _patches(client, rec, clip)
    verify = verify or AsyncMock(return_value=dict(FACTS))
    with p[0], p[1], p[2], patch(f"{C}.clip_export.verify_export", verify), patch(
        f"{S}.connected_video_formats_for_client", AsyncMock(return_value=fits or [KEY])
    ), patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock()
    ) as deleted:
        try:
            return await confirm_clip_export(client.id, rec.id, clip.id, ClipExportRef(export_id=export_id), _user(user_id), db), deleted
        except HTTPException as exc:
            exc.deleted = deleted
            raise


async def test_confirm_stores_facts_url_and_returns_fits(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    path = clip.export["storage_path"]
    verify = AsyncMock(return_value=dict(FACTS))
    out, deleted = await _confirm(client, rec, clip, user_id, db, res.export_id, verify=verify)
    verify.assert_awaited_once_with(path, 5000)
    assert clip.export_state == "exported" and clip.export_stale is False
    assert clip.export["url"].endswith(f"/storage/v1/object/public/campaign-videos/{clip.export['storage_path']}")
    assert clip.export["video"]["width"] == 1080 and clip.export["video"]["status"] == "ready"
    assert "expires_at" not in clip.export and "declared_bytes" not in clip.export
    assert out.clip.export["url"] == clip.export["url"]
    assert [f.platform for f in out.fits] == [KEY[0]] and isinstance(out.fits[0].fits, bool)
    deleted.assert_not_awaited()
    source = clip_export.export_source(clip)
    assert source["path"] == clip.export["storage_path"] and source["bucket"] == "campaign-videos"


async def test_an_edit_during_the_export_marks_it_stale_at_confirm(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    clip.captions = {"v": 1, "enabled": True, "style": "bold", "corrections": {}}
    await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert clip.export_state == "exported" and clip.export_stale is True


async def test_a_float_round_trip_does_not_mark_stale(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    clip.start_seconds = clip.start_seconds + 1e-9
    await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert clip.export_stale is False


async def test_confirm_refusal_fails_and_deletes_the_object(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    path = clip.export["storage_path"]
    verify = AsyncMock(side_effect=VideoUploadRefused("VIDEO_SIZE_MISMATCH", "The upload did not finish."))
    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=verify)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "VIDEO_SIZE_MISMATCH"
    assert clip.export_state == "failed" and clip.export["error_code"] == "check_failed"
    exc.value.deleted.assert_awaited_once_with("campaign-videos", path)


async def test_confirm_storage_outage_keeps_the_export_in_flight(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    verify = AsyncMock(side_effect=VideoUploadRefused("STORAGE_UNAVAILABLE", "Try again.", 503, retryable=True))
    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=verify)
    assert exc.value.status_code == 503 and clip.export_state == "exporting"
    exc.value.deleted.assert_not_awaited()


async def test_confirm_of_an_expired_export_fails_it(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    clip.export["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, res.export_id)
    assert exc.value.detail["error"]["code"] == "EXPORT_EXPIRED" and clip.export_state == "failed"
    exc.value.deleted.assert_awaited_once()


async def test_confirm_of_an_unknown_export_is_409(owner, db):
    user_id, client, rec, clip = _setup(owner)
    await _start(client, rec, clip, user_id, db)
    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, uuid.uuid4())
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "EXPORT_NOT_IN_PROGRESS"
    assert clip.export_state == "exporting"


async def test_confirm_after_a_cancel_during_verification_is_409(owner, db):
    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)

    async def cancel_meanwhile(path, declared):
        clip_export.cancel_export(clip, res.export_id)
        return dict(FACTS)

    with pytest.raises(HTTPException) as exc:
        await _confirm(client, rec, clip, user_id, db, res.export_id, verify=AsyncMock(side_effect=cancel_meanwhile))
    assert exc.value.status_code == 409 and clip.export_state is None


# ── Fail and cancel ──────────────────────────────────────────────────────────


async def _finish_call(route, client, rec, clip, user_id, db, body):
    p = _patches(client, rec, clip)
    with p[0], p[1], p[2], patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock()
    ) as deleted:
        res = await route(client.id, rec.id, clip.id, body, _user(user_id), db)
    return res, deleted


async def test_fail_stores_a_plain_reason_and_deletes_the_object(owner, db):
    from app.routers.clips import fail_clip_export

    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    path = clip.export["storage_path"]
    body = ClipExportFailRequest(export_id=res.export_id, code="encoder_lost", reason="The video encoder stopped.\x00" + "x" * 400)
    out, deleted = await _finish_call(fail_clip_export, client, rec, clip, user_id, db, body)
    assert out.export_state == "failed" and out.export["error_code"] == "encoder_lost"
    assert out.export["error_message"].startswith("The video encoder stopped.") and len(out.export["error_message"]) <= 300
    assert "\x00" not in out.export["error_message"]
    deleted.assert_awaited_once_with("campaign-videos", path)
    # The object is gone, so nothing is left for the sweep; bookkeeping never shown.
    assert "pending_delete_path" not in clip.export and "pending_delete_path" not in out.export


async def test_a_failed_delete_is_left_for_the_sweep(owner, db):
    import httpx

    from app.routers.clips import cancel_clip_export

    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    path = clip.export["storage_path"]
    p = _patches(client, rec, clip)
    with p[0], p[1], p[2], patch(f"{S}.supabase_storage.storage_configured", return_value=True), patch(
        f"{S}.supabase_storage.delete_file", AsyncMock(side_effect=httpx.ConnectError("down"))
    ):
        out = await cancel_clip_export(client.id, rec.id, clip.id, ClipExportRef(export_id=res.export_id), _user(user_id), db)
    assert out.export_state is None and clip.export["pending_delete_path"] == path


async def test_fail_with_a_stale_id_changes_nothing(owner, db):
    from app.routers.clips import fail_clip_export

    user_id, client, rec, clip = _setup(owner)
    await _start(client, rec, clip, user_id, db)
    db.commit.reset_mock()
    out, deleted = await _finish_call(
        fail_clip_export, client, rec, clip, user_id, db, ClipExportFailRequest(export_id=uuid.uuid4())
    )
    assert out.export_state == "exporting"
    deleted.assert_not_awaited()
    db.commit.assert_not_awaited()


async def test_cancel_clears_the_record_and_deletes_the_object(owner, db):
    from app.routers.clips import cancel_clip_export

    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    path = clip.export["storage_path"]
    out, deleted = await _finish_call(cancel_clip_export, client, rec, clip, user_id, db, ClipExportRef(export_id=res.export_id))
    assert out.export_state is None and "cancelled_at" in out.export
    deleted.assert_awaited_once_with("campaign-videos", path)
    assert "pending_delete_path" not in clip.export
    # Cancelled twice: nothing more happens.
    out, deleted = await _finish_call(cancel_clip_export, client, rec, clip, user_id, db, ClipExportRef(export_id=res.export_id))
    deleted.assert_not_awaited()


async def test_cancel_works_on_a_clip_discarded_mid_export(owner, db):
    from app.routers.clips import cancel_clip_export

    user_id, client, rec, clip = _setup(owner)
    res = await _start(client, rec, clip, user_id, db)
    clip.status = "discarded"
    out, _ = await _finish_call(cancel_clip_export, client, rec, clip, user_id, db, ClipExportRef(export_id=res.export_id))
    assert out.export_state is None


# ── Ownership and read ───────────────────────────────────────────────────────


async def test_foreign_tenant_gets_404_on_every_export_route(owner, db):
    from app.routers.clips import (
        cancel_clip_export,
        confirm_clip_export,
        fail_clip_export,
        get_clip_export,
        start_clip_export,
    )

    _, client = owner
    stranger = _user(uuid.uuid4())
    ref = ClipExportRef(export_id=uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            get_clip_export(client.id, uuid.uuid4(), uuid.uuid4(), stranger, db),
            start_clip_export(client.id, uuid.uuid4(), uuid.uuid4(), _start_body(), stranger, db),
            confirm_clip_export(client.id, uuid.uuid4(), uuid.uuid4(), ref, stranger, db),
            fail_clip_export(client.id, uuid.uuid4(), uuid.uuid4(), ClipExportFailRequest(export_id=uuid.uuid4()), stranger, db),
            cancel_clip_export(client.id, uuid.uuid4(), uuid.uuid4(), ref, stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404


def test_internal_export_keys_match_the_service():
    from app.schemas.clip import _INTERNAL_EXPORT_KEYS

    assert _INTERNAL_EXPORT_KEYS == clip_export.INTERNAL_EXPORT_KEYS


async def test_unknown_clip_is_404(owner, db):
    from app.routers.clips import start_clip_export

    user_id, client, rec, _ = _setup(owner)
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{C}.get_clip", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await start_clip_export(client.id, rec.id, uuid.uuid4(), _start_body(), _user(user_id), db)
    assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"


async def test_get_export_returns_fits_only_when_exported(owner, db):
    from app.routers.clips import get_clip_export

    user_id, client, rec, clip = _setup(owner)
    p = _patches(client, rec, clip)
    with p[0], p[1], p[2], patch(f"{S}.connected_video_formats_for_client", AsyncMock(return_value=[KEY])):
        out = await get_clip_export(client.id, rec.id, clip.id, _user(user_id), db)
        assert out.fits == []
        clip.export_state = "exported"
        clip.export = {"id": "x", "video": dict(FACTS), "url": "https://x/y.mp4"}
        out = await get_clip_export(client.id, rec.id, clip.id, _user(user_id), db)
    assert len(out.fits) == 1


def test_clip_response_hides_internal_export_keys():
    data = {
        "id": uuid.uuid4(), "recording_id": uuid.uuid4(), "status": "accepted", "origin": "manual",
        "start_seconds": 0.0, "end_seconds": 20.0, "title": "t", "created_at": datetime.now(), "updated_at": datetime.now(),
        "export": {"id": "1", "storage_path": "clip-exports/a", "storage_bucket": "b", "pending_delete_path": "p",
                   "declared_bytes": 4, "url": "u"},
    }
    out = ClipResponse.model_validate(data)
    assert out.export == {"id": "1", "url": "u"}
