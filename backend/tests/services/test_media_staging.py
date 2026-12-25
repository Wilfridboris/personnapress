"""Post my media staging (batch 10): signed tokens, scoping, expiry, caps, image and video staging, sweep.

Storage is always mocked; nothing here reaches a real bucket.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from jose import jwt

from app.core.config import settings
from app.core.security import create_session_token
from app.services import media_staging as ms
from app.services.video_assets import VideoUploadRefused

S = "app.services.media_staging"
CLIENT = uuid.uuid4()
USER = uuid.uuid4()

FACTS = {
    "status": "ready", "byte_size": 5_000_000, "duration_seconds": 20.0, "width": 1080, "height": 1920,
    "coded_width": 1080, "coded_height": 1920, "rotation": 0, "container": "mp4", "major_brand": "isom",
    "declared_container": "mp4", "video_codec": "h264", "audio_codec": "aac", "video_codec_tag": "avc1",
    "audio_codec_tag": "mp4a", "frame_rate": 30.0, "has_audio": True, "moov_at_end": False, "etag": "e1",
    "probe_bytes_read": 9000, "verified_at": "2026-12-11T12:00:00+00:00",
}


def image_token(client_id=CLIENT, user_id=USER, *, expires_in=timedelta(hours=1), ext=".jpg", staged_id=None):
    sid = staged_id or uuid.uuid4()
    path = ms.staged_image_path(client_id, sid, "photo", ext)
    return ms.sign_token(
        staged_id=sid, client_id=client_id, user_id=user_id, kind="image", state="ready",
        bucket=ms.IMAGE_BUCKET, path=path, name=f"photo{ext}", expires_at=datetime.now(timezone.utc) + expires_in,
        url=f"https://cdn/article-images/{path}",
    )


def video_token(client_id=CLIENT, user_id=USER, *, facts=None, state="ready", expires_in=timedelta(hours=1)):
    sid = uuid.uuid4()
    path = ms.staged_video_path(client_id, sid, "mp4")
    return ms.sign_token(
        staged_id=sid, client_id=client_id, user_id=user_id, kind="video", state=state,
        bucket=ms.VIDEO_BUCKET, path=path, name="clip.mp4", expires_at=datetime.now(timezone.utc) + expires_in,
        video=dict(facts or FACTS) if state == "ready" else None,
        declared_bytes=5000 if state == "pending" else None,
    )


# ── Tokens ───────────────────────────────────────────────────────────────────


def test_a_token_round_trips_with_its_claims():
    token = video_token()
    staged = ms.read_token(token, client_id=CLIENT, user_id=USER)
    assert staged.is_video and staged.state == "ready" and staged.client_id == CLIENT
    assert staged.path.startswith(f"media-staging/{CLIENT}/") and staged.video["width"] == 1080
    assert staged.expires_at > datetime.now(timezone.utc)


def test_a_staging_token_is_never_a_session_and_a_session_is_never_a_staging_token():
    claims = jwt.get_unverified_claims(image_token())
    assert "user_id" not in claims and claims["typ"] == "media_staging"
    session = create_session_token(USER, "a@b.c", "trial", True, credential=None)
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(session, client_id=CLIENT, user_id=USER)
    assert exc.value.code == "STAGED_FILE_INVALID" and exc.value.status == 422


@pytest.mark.parametrize("who", ["client", "user"])
def test_another_clients_or_users_token_is_refused_with_403(who):
    other = uuid.uuid4()
    token = image_token(client_id=other) if who == "client" else image_token(user_id=other)
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(token, client_id=CLIENT, user_id=USER)
    assert exc.value.status == 403 and exc.value.code == "STAGED_FILE_FORBIDDEN"


def test_an_expired_token_is_410_unless_a_delete_allows_it():
    token = image_token(expires_in=-timedelta(minutes=1))
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(token, client_id=CLIENT, user_id=USER)
    assert exc.value.status == 410 and exc.value.message == "This file expired. Add it again."
    assert ms.read_token(token, client_id=CLIENT, user_id=USER, allow_expired=True).is_image


def test_expired_refusals_name_the_exact_tokens():
    old = image_token(expires_in=-timedelta(minutes=1))
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(old, client_id=CLIENT, user_id=USER)
    assert exc.value.tokens == [old]
    older = video_token(expires_in=-timedelta(hours=1))
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([image_token(), old, older], client_id=CLIENT, user_id=USER)
    assert exc.value.status == 410 and exc.value.tokens == [old, older]
    # Another Client's token still wins over expiry: nothing is named.
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([old, image_token(client_id=uuid.uuid4())], client_id=CLIENT, user_id=USER)
    assert exc.value.status == 403 and exc.value.tokens == []


def test_an_over_long_token_is_invalid():
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token("a" * (ms.TOKEN_MAX_CHARS + 1), client_id=CLIENT, user_id=USER)
    assert exc.value.code == "STAGED_FILE_INVALID"


def test_an_expired_token_of_another_client_is_still_403():
    token = image_token(client_id=uuid.uuid4(), expires_in=-timedelta(minutes=1))
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(token, client_id=CLIENT, user_id=USER, allow_expired=True)
    assert exc.value.status == 403


def test_tampered_or_foreign_signed_tokens_are_invalid():
    token = image_token()
    with pytest.raises(ms.StagingRefused):
        ms.read_token(token[:-3] + "abc", client_id=CLIENT, user_id=USER)
    forged = jwt.encode(jwt.get_unverified_claims(token), "not-the-secret", algorithm="HS256")
    with pytest.raises(ms.StagingRefused):
        ms.read_token(forged, client_id=CLIENT, user_id=USER)
    with pytest.raises(ms.StagingRefused):
        ms.read_token("", client_id=CLIENT, user_id=USER)


def test_a_signed_token_pointing_outside_the_clients_staging_folder_is_invalid():
    claims = jwt.get_unverified_claims(image_token())
    claims["path"] = f"{CLIENT}/other/x.jpg"
    bad = jwt.encode(claims, settings.JWT_SECRET, algorithm="HS256")
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_token(bad, client_id=CLIENT, user_id=USER)
    assert exc.value.code == "STAGED_FILE_INVALID"


def test_batch_rules_order_duplicates_pending_and_caps():
    a, b = image_token(), video_token()
    files = ms.read_ready_tokens([b, a], client_id=CLIENT, user_id=USER)
    assert [f.kind for f in files] == ["video", "image"]
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([a, a], client_id=CLIENT, user_id=USER)
    assert exc.value.code == "MEDIA_DUPLICATE"
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([video_token(state="pending")], client_id=CLIENT, user_id=USER)
    assert exc.value.status == 409
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([image_token() for _ in range(21)], client_id=CLIENT, user_id=USER)
    assert exc.value.code == "MEDIA_TOO_MANY" and "20 images" in exc.value.message
    with pytest.raises(ms.StagingRefused) as exc:
        ms.read_ready_tokens([video_token() for _ in range(6)], client_id=CLIENT, user_id=USER)
    assert "5 videos" in exc.value.message
    assert len(ms.read_ready_tokens([image_token() for _ in range(20)], client_id=CLIENT, user_id=USER)) == 20
    with pytest.raises(ms.StagingRefused):
        ms.read_ready_tokens([], client_id=CLIENT, user_id=USER)


# ── Images ───────────────────────────────────────────────────────────────────


async def test_stage_image_stores_under_the_clients_staging_folder_and_signs_a_token():
    upload = AsyncMock()
    with patch(f"{S}.supabase_storage.upload_file", upload):
        staged = await ms.stage_image(
            client_id=CLIENT, user_id=USER, filename="My Photo.JPG", file_bytes=b"\xff\xd8\xffdata", ext=".jpg"
        )
    bucket, path = upload.await_args.args[0], upload.await_args.args[1]
    assert bucket == "article-images" and path.startswith(f"{CLIENT}/media-staging/") and path.endswith("_my-photo.jpg")
    assert upload.await_args.kwargs["public"] is True
    claims = ms.read_token(staged.token, client_id=CLIENT, user_id=USER)
    assert claims.path == path and claims.url == staged.url and staged.name == "My Photo.JPG"
    assert timedelta(hours=23) < staged.expires_at - datetime.now(timezone.utc) <= timedelta(hours=24)


async def test_stage_image_storage_failure_is_a_503_like_the_rest():
    with patch(f"{S}.supabase_storage.upload_file", AsyncMock(side_effect=RuntimeError("down"))):
        with pytest.raises(ms.StagingRefused) as exc:
            await ms.stage_image(client_id=CLIENT, user_id=USER, filename="a.png", file_bytes=b"x", ext=".png")
    assert exc.value.status == 503 and exc.value.code == "STORAGE_UNAVAILABLE"


# ── Videos ───────────────────────────────────────────────────────────────────


async def test_sign_video_signs_the_server_chosen_staging_path():
    with patch(f"{S}.supabase_storage.ensure_public_bucket", AsyncMock()), patch(
        f"{S}.supabase_storage.create_signed_upload", AsyncMock(return_value="tus-token")
    ) as sign, patch(f"{S}.supabase_storage.resumable_upload_endpoint", MagicMock(return_value="https://tus")):
        signed = await ms.sign_video(
            client_id=CLIENT, user_id=USER, filename="clip.mov", content_type="video/quicktime", byte_size=1234
        )
    path = sign.await_args.args[1]
    assert sign.await_args.args[0] == "campaign-videos" and path == f"media-staging/{CLIENT}/{signed.staged_id}.mov"
    assert signed.ticket["object_name"] == path and signed.ticket["token"] == "tus-token"
    pending = ms.read_token(signed.upload_token, client_id=CLIENT, user_id=USER)
    assert pending.state == "pending" and pending.declared_bytes == 1234 and pending.path == path


@pytest.mark.parametrize(
    "kw, code",
    [
        ({"filename": "a.avi", "content_type": "video/x-msvideo", "byte_size": 10}, "VIDEO_TYPE_NOT_ALLOWED"),
        ({"filename": "a.mp4", "content_type": "video/mp4", "byte_size": 10**13}, "VIDEO_TOO_LARGE"),
    ],
)
async def test_sign_video_refuses_type_and_size_before_any_storage_call(kw, code):
    sign = AsyncMock()
    with patch(f"{S}.supabase_storage.create_signed_upload", sign):
        with pytest.raises(VideoUploadRefused) as exc:
            await ms.sign_video(client_id=CLIENT, user_id=USER, **kw)
    assert exc.value.code == code
    sign.assert_not_awaited()


async def test_confirm_puts_the_verified_facts_in_a_ready_token_capped_at_the_pending_expiry():
    pending = ms.read_token(video_token(state="pending", expires_in=timedelta(hours=2)), client_id=CLIENT, user_id=USER)
    with patch(f"{S}.video_assets.verify_stored_video", AsyncMock(return_value=dict(FACTS))) as verify:
        video = await ms.confirm_video(staged=pending, staged_id=pending.staged_id)
    verify.assert_awaited_once_with("campaign-videos", pending.path, declared_bytes=5000)
    ready = ms.read_token(video.token, client_id=CLIENT, user_id=USER)
    assert ready.state == "ready" and ready.video["duration_seconds"] == 20.0 and "etag" not in ready.video
    assert ready.expires_at <= pending.expires_at


async def test_confirm_refusal_deletes_the_file_but_a_storage_hiccup_keeps_it():
    pending = ms.read_token(video_token(state="pending"), client_id=CLIENT, user_id=USER)
    delete = AsyncMock()
    refused = VideoUploadRefused("VIDEO_UNREADABLE", "We could not read this video.")
    with patch(f"{S}.video_assets.verify_stored_video", AsyncMock(side_effect=refused)), patch(
        f"{S}.supabase_storage.delete_file", delete
    ):
        with pytest.raises(VideoUploadRefused):
            await ms.confirm_video(staged=pending, staged_id=pending.staged_id)
    delete.assert_awaited_once_with("campaign-videos", pending.path)
    delete.reset_mock()
    hiccup = VideoUploadRefused("STORAGE_UNAVAILABLE", "Try again.", 503, retryable=True)
    with patch(f"{S}.video_assets.verify_stored_video", AsyncMock(side_effect=hiccup)), patch(
        f"{S}.supabase_storage.delete_file", delete
    ):
        with pytest.raises(VideoUploadRefused):
            await ms.confirm_video(staged=pending, staged_id=pending.staged_id)
    delete.assert_not_awaited()


async def test_confirm_refuses_a_ready_token_or_another_staged_id():
    ready = ms.read_token(video_token(), client_id=CLIENT, user_id=USER)
    with pytest.raises(ms.StagingRefused):
        await ms.confirm_video(staged=ready, staged_id=ready.staged_id)
    pending = ms.read_token(video_token(state="pending"), client_id=CLIENT, user_id=USER)
    with pytest.raises(ms.StagingRefused):
        await ms.confirm_video(staged=pending, staged_id=str(uuid.uuid4()))


# ── Sweep ────────────────────────────────────────────────────────────────────


def _entry(name, age):
    created = (datetime(2026, 12, 11, 12, tzinfo=timezone.utc) - age).isoformat()
    return {"name": name, "id": "obj", "created_at": created}


async def test_sweep_deletes_staged_files_older_than_25_hours_only():
    now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    other_client = uuid.uuid4()
    pages = {
        ("campaign-videos", "media-staging"): [{"name": str(other_client), "id": None}],
        ("campaign-videos", f"media-staging/{other_client}"): [
            _entry("old.mp4", timedelta(hours=26)), _entry("new.mp4", timedelta(hours=24, minutes=30)),
        ],
        ("article-images", f"{CLIENT}/media-staging"): [
            _entry("a_old.jpg", timedelta(hours=25, minutes=5)), _entry("b_new.jpg", timedelta(hours=2)),
            {"name": "folder", "id": None},
        ],
    }

    async def list_page(bucket, prefix, **kw):
        return pages.get((bucket, prefix), [])

    count = MagicMock()
    count.scalar_one_or_none.return_value = 1
    ids = MagicMock()
    ids.scalars.return_value.all.return_value = [CLIENT]
    db = SimpleNamespace(execute=AsyncMock(side_effect=[count, ids]))
    delete = AsyncMock()
    with patch(f"{S}.supabase_storage.list_objects_page", AsyncMock(side_effect=list_page)), patch(
        f"{S}.supabase_storage.delete_file", delete
    ):
        removed = await ms.sweep_media_staging(db, now)
    deleted = sorted(c.args for c in delete.await_args_list)
    assert removed == 2
    assert deleted == sorted([
        ("campaign-videos", f"media-staging/{other_client}/old.mp4"),
        ("article-images", f"{CLIENT}/media-staging/a_old.jpg"),
    ])


async def test_sweep_pages_through_a_folder_and_rotates_over_video_folders(monkeypatch):
    monkeypatch.setattr(ms, "SWEEP_FOLDER_CAP", 2)
    page = ms.supabase_storage.LIST_PAGE_MAX
    folder_names = [f"c{i}" for i in range(5)]
    old = timedelta(hours=30)
    big = [_entry(f"f{i}.mp4", old) for i in range(page + 3)]  # more than one page
    calls = []

    async def list_page(bucket, prefix, *, limit=100, offset=0):
        calls.append((bucket, prefix, offset))
        if prefix == "media-staging":
            entries = [{"name": n, "id": None} for n in folder_names]
            return entries[offset:offset + limit]
        if bucket == "campaign-videos":
            return big[offset:offset + limit]
        return []

    count = MagicMock()
    count.scalar_one_or_none.return_value = 0
    delete = AsyncMock()
    # An hour whose slice starts at (hour * 2) % 5 = 1: folders c1 and c2.
    now = datetime(2026, 12, 11, 12, 5, tzinfo=timezone.utc)
    while int(now.timestamp() // 3600) % 5 != 3:
        now += timedelta(hours=1)
    with patch(f"{S}.supabase_storage.list_objects_page", AsyncMock(side_effect=list_page)), patch(
        f"{S}.supabase_storage.delete_file", delete
    ):
        removed = await ms.sweep_media_staging(SimpleNamespace(execute=AsyncMock(return_value=count)), now)
    swept = {c.args[1].rsplit("/", 1)[0] for c in delete.await_args_list}
    assert swept == {"media-staging/c1", "media-staging/c2"}
    assert removed == 2 * (page + 3)
    assert ("campaign-videos", "media-staging/c1", page) in calls  # the second page was read
    # The window wraps around the end of the listing.
    assert ms._rotating_offset(datetime.fromtimestamp(2 * 3600, tz=timezone.utc), 5, 2) == 4
    assert ms._rotating_offset(now, 2, 2) == 0


async def test_sweep_survives_a_listing_failure():
    count = MagicMock()
    count.scalar_one_or_none.return_value = 0
    db = SimpleNamespace(execute=AsyncMock(return_value=count))
    with patch(f"{S}.supabase_storage.list_objects_page", AsyncMock(side_effect=RuntimeError("down"))):
        assert await ms.sweep_media_staging(db) == 0


async def test_hourly_cleanup_runs_the_media_staging_sweep():
    from app.workers import cleanup

    session = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    with patch.object(cleanup, "async_session_factory", factory), \
         patch.object(cleanup, "sweep_expired_video_uploads", AsyncMock(return_value=0)), \
         patch.object(cleanup, "sweep_orphan_video_objects", AsyncMock(return_value=0)), \
         patch.object(cleanup, "sweep_clip_exports", AsyncMock(side_effect=RuntimeError("x"))), \
         patch.object(cleanup, "sweep_media_staging", AsyncMock(return_value=3)) as sweep, \
         patch.object(cleanup, "sweep_image_uploads", AsyncMock(return_value=0)), \
         patch.object(cleanup, "sentry_sdk"):
        await cleanup.video_upload_cleanup()
    sweep.assert_awaited_once_with(session)
