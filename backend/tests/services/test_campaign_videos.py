"""Story 29.2: sign, confirm, fit, delete, retain and sweep user-provided Video Assets.

Unit tests with mocks (no live DB, no storage calls), matching
tests/services/test_media_items_manager.py. Fixture video bytes are built with
the box builders from tests/test_mp4_probe.py.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app.db.repositories.models import CampaignPostStatus, MediaItem
from app.integrations import supabase_storage
from app.services import video_assets
from app.services.video_assets import VideoUploadRefused
from app.services.video_constraints import (
    VIDEO_UPLOAD_DEFAULT_MAX_BYTES,
    largest_complete_max_bytes,
    video_metadata_from_meta,
    video_upload_max_bytes,
)
from tests.test_mp4_probe import audio_trak, ftyp, mdat_header, moov, video_trak


@pytest.fixture(autouse=True)
def _no_leg_in_flight():
    """Epic 29 retro FN-3: routes now read the legs for a publish in flight; none here by default."""
    from unittest.mock import AsyncMock as _AsyncMock, patch as _patch

    with _patch("app.db.repositories.campaign_posts.list_campaign_posts_for_campaign", _AsyncMock(return_value=[])):
        yield


@pytest.fixture(autouse=True)
def _rate_limiter_off():
    """Epic 29 retro FN-5: the sign route is rate limited; these tests call it directly."""
    from app.core.rate_limit import limiter

    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


CAMPAIGN_ID = uuid.uuid4()
CLIENT_ID = uuid.uuid4()
_ITEMS: dict = {}


@pytest.fixture(autouse=True)
def _video_rows():
    """Serve rows built by the helpers below through get_video_item; no lock needed."""
    _ITEMS.clear()

    async def get_video_item(db, campaign_id, item_id):
        return _ITEMS.get(item_id)

    with patch.object(video_assets, "get_video_item", AsyncMock(side_effect=get_video_item)), patch.object(
        video_assets, "lock_campaign_media", AsyncMock()
    ):
        yield


def _campaign(status="pending_approval"):
    return SimpleNamespace(id=CAMPAIGN_ID, client_id=CLIENT_ID, status=status, image_url=None)


def _db():
    db = MagicMock()
    db.execute = AsyncMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.rollback = AsyncMock()
    db.delete = AsyncMock()
    db.add = MagicMock()
    return db


def _pending_item(declared=None, path=None, expires_in=timedelta(hours=1), container="mp4"):
    item_id = uuid.uuid4()
    item = MediaItem(
        id=item_id,
        campaign_id=CAMPAIGN_ID,
        client_id=CLIENT_ID,
        url=f"https://proj.supabase.co/storage/v1/object/public/campaign-videos/{CAMPAIGN_ID}/{item_id}.{container}",
        media_type="video",
        meta={
            "status": "pending",
            "storage_bucket": "campaign-videos",
            "storage_path": path or f"{CAMPAIGN_ID}/{item_id}.{container}",
            "mime_type": "video/mp4",
            "declared_bytes": declared,
            "filename": "clip.mp4",
            "expires_at": (datetime.now(timezone.utc) + expires_in).isoformat(),
        },
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    _ITEMS[item_id] = item
    return item


def _reel_file(major="isom", compatible=("isom", "mp42")) -> bytes:
    return ftyp(major, compatible) + moov(video_trak(), audio_trak()) + mdat_header(2000) + b"\x00" * 2000


def _storage_reader(data: bytes, etag="abc123"):
    async def read_range(bucket, path, offset, length):
        assert bucket == "campaign-videos"
        return supabase_storage.RangeRead(data=data[offset:offset + length], total_size=len(data), etag=etag)

    return read_range


# ── Upload limits ────────────────────────────────────────────────────────────


def test_upload_cap_is_bounded_by_setting_and_largest_complete_limit():
    assert largest_complete_max_bytes() == 256_000_000_000  # YouTube Short
    assert video_upload_max_bytes(None) == VIDEO_UPLOAD_DEFAULT_MAX_BYTES
    assert video_upload_max_bytes(200_000_000) == 200_000_000
    assert video_upload_max_bytes(500_000_000_000) == 256_000_000_000


def test_upload_limits_payload_lists_only_mp4_and_mov():
    payload = video_assets.upload_limits_payload()
    assert payload["containers"] == ["mov", "mp4"]
    assert payload["container_summary"] == "MP4 or MOV"
    assert payload["mime_types"] == ["video/mp4", "video/quicktime"]
    assert payload["extensions"] == [".mov", ".mp4"]


# ── Sign ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "filename,content_type",
    [
        ("clip.webm", "video/webm"),
        ("clip.avi", "video/x-msvideo"),
        ("clip.mp4", "video/quicktime"),  # extension and type disagree
        ("clip.mp4.exe", "video/mp4"),
        ("clip", "video/mp4"),
    ],
)
@pytest.mark.asyncio
async def test_sign_refuses_other_types(filename, content_type):
    with pytest.raises(VideoUploadRefused) as exc:
        await video_assets.sign_video_upload(
            _db(), _campaign(), filename=filename, content_type=content_type, byte_size=1000
        )
    assert exc.value.code == "VIDEO_TYPE_NOT_ALLOWED"
    assert "MP4 or MOV" in exc.value.message


@pytest.mark.asyncio
async def test_sign_refuses_an_oversized_file_with_a_plain_message():
    with pytest.raises(VideoUploadRefused) as exc:
        await video_assets.sign_video_upload(
            _db(), _campaign(), filename="big.mp4", content_type="video/mp4", byte_size=1_000_000_001
        )
    assert exc.value.code == "VIDEO_TOO_LARGE"
    assert "at most 1 GB" in exc.value.message
    assert "—" not in exc.value.message and "--" not in exc.value.message


@pytest.mark.asyncio
async def test_sign_refuses_when_the_campaign_holds_the_maximum():
    ready = [MediaItem(campaign_id=CAMPAIGN_ID, client_id=CLIENT_ID, url="u", media_type="video",
                       meta={"status": "ready"}) for _ in range(5)]
    with patch.object(video_assets, "lock_campaign_media", AsyncMock()), patch.object(
        video_assets, "list_video_items", AsyncMock(return_value=ready)
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.sign_video_upload(
                _db(), _campaign(), filename="a.mp4", content_type="video/mp4", byte_size=10
            )
    assert exc.value.code == "VIDEO_LIMIT_REACHED"


@pytest.mark.asyncio
async def test_sign_creates_pending_row_and_signs_the_server_chosen_path():
    db = _db()
    ensure = AsyncMock()
    sign = AsyncMock(return_value="tok-1")
    with patch.object(video_assets, "lock_campaign_media", AsyncMock()), patch.object(
        video_assets, "list_video_items", AsyncMock(return_value=[])
    ), patch.object(supabase_storage, "ensure_public_bucket", ensure), patch.object(
        supabase_storage, "create_signed_upload", sign
    ):
        item, ticket = await video_assets.sign_video_upload(
            db, _campaign(), filename="../../etc/My Clip.MOV", content_type="video/quicktime", byte_size=12345
        )
    path = f"{CAMPAIGN_ID}/{item.id}.mov"
    sign.assert_awaited_once_with("campaign-videos", path)
    assert ensure.await_args.kwargs["file_size_limit"] == VIDEO_UPLOAD_DEFAULT_MAX_BYTES
    assert ensure.await_args.kwargs["allowed_mime_types"] == ["video/mp4", "video/quicktime"]
    assert item.media_type == "video"
    assert item.meta["status"] == "pending"
    assert item.meta["storage_path"] == path
    assert item.meta["declared_bytes"] == 12345
    assert item.meta["filename"] == "My Clip.MOV"
    assert item.url.endswith(f"/campaign-videos/{path}")
    assert ticket["object_name"] == path
    assert ticket["token"] == "tok-1"
    assert ticket["chunk_size"] == 6 * 1024 * 1024
    assert ticket["endpoint"].endswith("/storage/v1/upload/resumable/sign")
    db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_sign_reports_storage_failure_plainly():
    with patch.object(video_assets, "lock_campaign_media", AsyncMock()), patch.object(
        video_assets, "list_video_items", AsyncMock(return_value=[])
    ), patch.object(supabase_storage, "ensure_public_bucket", AsyncMock()), patch.object(
        supabase_storage, "create_signed_upload", AsyncMock(side_effect=httpx.ConnectError("x"))
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.sign_video_upload(
                _db(), _campaign(), filename="a.mp4", content_type="video/mp4", byte_size=10
            )
    assert exc.value.status == 503


# ── Confirm ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_confirm_verifies_and_registers_the_video():
    data = _reel_file()
    item = _pending_item(declared=len(data))
    db = _db()
    with patch.object(supabase_storage, "read_range", _storage_reader(data)):
        result = await video_assets.confirm_video_upload(db, _campaign(), item)
    meta = result.meta
    assert meta["status"] == "ready"
    assert meta["byte_size"] == len(data)
    assert (meta["width"], meta["height"]) == (1080, 1920)
    assert meta["container"] == "mp4"
    assert meta["major_brand"] == "isom"
    assert meta["video_codec"] == "h264" and meta["audio_codec"] == "aac"
    assert meta["has_audio"] is True
    assert meta["frame_rate"] == pytest.approx(29.97, abs=0.01)
    assert meta["etag"] == "abc123"
    assert meta["storage_bucket"] == "campaign-videos"
    assert "expires_at" not in meta and "declared_bytes" not in meta
    metadata = video_metadata_from_meta(meta)
    assert metadata is not None and metadata.byte_size == len(data)
    db.commit.assert_awaited()
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_refuses_a_mov_named_mp4_and_deletes_it():
    data = _reel_file("qt  ", ("qt  ",))
    item = _pending_item(declared=len(data))
    db = _db()
    delete = AsyncMock()
    with patch.object(supabase_storage, "read_range", _storage_reader(data)), patch.object(
        supabase_storage, "delete_file", delete
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.code == "VIDEO_EXTENSION_MISMATCH"
    assert exc.value.message == "This file is a MOV video with a .mp4 name. Rename it to .mov and upload it again."
    delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirm_registers_a_mov_named_mov():
    data = _reel_file("qt  ", ("qt  ",))
    item = _pending_item(declared=len(data), container="mov")
    with patch.object(supabase_storage, "read_range", _storage_reader(data)):
        result = await video_assets.confirm_video_upload(_db(), _campaign(), item)
    assert result.meta["container"] == "mov"


@pytest.mark.asyncio
async def test_confirm_refuses_a_non_mp4_iso_file_plainly():
    data = _reel_file("3gp4", ("3gp4", "isom"))
    item = _pending_item(declared=len(data))
    db = _db()
    delete = AsyncMock()
    with patch.object(supabase_storage, "read_range", _storage_reader(data)), patch.object(
        supabase_storage, "delete_file", delete
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.code == "VIDEO_TYPE_NOT_ALLOWED"
    assert item.meta["status"] == "cancelled"  # Epic 29 retro FN-5: kept as a tombstone
    delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirm_of_a_deleted_video_is_a_404():
    item = _pending_item(declared=10)
    _ITEMS.clear()
    with pytest.raises(VideoUploadRefused) as exc:
        await video_assets.confirm_video_upload(_db(), _campaign(), item)
    assert exc.value.status == 404


def test_ready_payload_carries_the_verified_metadata():
    from app.schemas.video_assets import VideoAsset

    payload = video_assets.video_asset_payload(_ready_item(), [("instagram", "reel")])
    asset = VideoAsset(**payload)
    assert asset.status == "ready"
    assert asset.metadata.duration_seconds == 30.0
    assert (asset.metadata.width, asset.metadata.height) == (1080, 1920)
    assert asset.metadata.video_codec == "h264" and asset.metadata.has_audio is True
    assert asset.fits[0].fits is True


def test_metadata_without_has_audio_reads_as_silent():
    meta = dict(_ready_item().meta)
    meta.pop("has_audio")
    assert video_metadata_from_meta(meta).has_audio is False


@pytest.mark.asyncio
async def test_confirm_refuses_and_deletes_an_unreadable_file():
    data = b"\x1aE\xdf\xa3" + b"\x00" * 500
    item = _pending_item(declared=len(data))
    db = _db()
    delete = AsyncMock()
    with patch.object(supabase_storage, "read_range", _storage_reader(data)), patch.object(
        supabase_storage, "delete_file", delete
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.code == "VIDEO_UNREADABLE"
    assert "MP4 or MOV" in exc.value.message
    assert item.meta["status"] == "cancelled"  # Epic 29 retro FN-5: kept as a tombstone
    delete.assert_awaited_once_with("campaign-videos", item.meta["storage_path"])


@pytest.mark.asyncio
async def test_confirm_refuses_a_size_mismatch():
    data = _reel_file()
    item = _pending_item(declared=len(data) + 1)
    db = _db()
    with patch.object(supabase_storage, "read_range", _storage_reader(data)), patch.object(
        supabase_storage, "delete_file", AsyncMock()
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.code == "VIDEO_SIZE_MISMATCH"
    assert item.meta["status"] == "cancelled"  # Epic 29 retro FN-5: kept as a tombstone


@pytest.mark.asyncio
async def test_confirm_refuses_a_missing_object():
    item = _pending_item(declared=10)
    db = _db()
    with patch.object(
        supabase_storage, "read_range", AsyncMock(side_effect=supabase_storage.StorageObjectMissing("x"))
    ), patch.object(supabase_storage, "delete_file", AsyncMock()):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.code == "VIDEO_NOT_UPLOADED"
    assert item.meta["status"] == "cancelled"  # Epic 29 retro FN-5: kept as a tombstone


@pytest.mark.asyncio
async def test_confirm_refuses_an_expired_upload_without_reading():
    item = _pending_item(declared=10, expires_in=timedelta(seconds=-1))
    reader = AsyncMock()
    with patch.object(supabase_storage, "read_range", reader), patch.object(
        supabase_storage, "delete_file", AsyncMock()
    ):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(_db(), _campaign(), item)
    assert exc.value.code == "VIDEO_UPLOAD_EXPIRED"
    reader.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_refuses_a_path_outside_the_campaign():
    item = _pending_item(declared=10, path="other-campaign/x.mp4")
    with patch.object(supabase_storage, "delete_file", AsyncMock()):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(_db(), _campaign(), item)
    assert exc.value.code == "VIDEO_NOT_FOUND"


@pytest.mark.asyncio
async def test_confirm_keeps_the_upload_on_a_storage_hiccup():
    item = _pending_item(declared=10)
    db = _db()
    with patch.object(supabase_storage, "read_range", AsyncMock(side_effect=httpx.ReadTimeout("t"))):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.confirm_video_upload(db, _campaign(), item)
    assert exc.value.status == 503
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirm_is_idempotent_for_a_ready_video():
    item = _pending_item()
    item.meta = {"status": "ready"}
    reader = AsyncMock()
    with patch.object(supabase_storage, "read_range", reader):
        assert await video_assets.confirm_video_upload(_db(), _campaign(), item) is item
    reader.assert_not_awaited()


# ── Per-format fit ───────────────────────────────────────────────────────────


def _ready_item(**overrides):
    meta = {
        "status": "ready", "duration_seconds": 30.0, "width": 1080, "height": 1920, "rotation": 0,
        "container": "mp4", "video_codec": "h264", "audio_codec": "aac", "frame_rate": 30.0,
        "byte_size": 20_000_000, "has_audio": True, "filename": "clip.mp4",
    }
    meta.update(overrides)
    item = MediaItem(id=uuid.uuid4(), campaign_id=CAMPAIGN_ID, client_id=CLIENT_ID, url="https://x/v.mp4",
                     media_type="video", meta=meta, created_at=datetime(2026, 11, 30))
    _ITEMS[item.id] = item
    return item


def test_fits_per_connected_format_with_plain_reasons_and_facebook_blocker(monkeypatch):
    keys = [("instagram", "reel"), ("instagram", "story"), ("facebook_page", "reel")]
    fits = {(f["platform"], f["post_format"]): f for f in video_assets.format_fits(_ready_item(), keys)}
    assert fits[("instagram", "reel")]["fits"] is True
    assert fits[("instagram", "reel")]["messages"] == []
    assert fits[("instagram", "story")]["fits"] is True
    # Story 29.6 completed the Facebook Reel entry (app upload cap), so it fits.
    assert fits[("facebook_page", "reel")]["fits"] is True
    assert fits[("facebook_page", "reel")]["blocker"] is None
    # An incomplete entry still reports its blocker as a reason.
    import dataclasses

    from app.services import video_constraints as vc

    incomplete = dict(vc.VIDEO_CONSTRAINTS)
    incomplete[("facebook_page", "reel")] = dataclasses.replace(
        vc.FACEBOOK_REEL, max_bytes=None, max_bytes_source=None, missing=("max_bytes",)
    )
    monkeypatch.setattr(vc, "VIDEO_CONSTRAINTS", incomplete)
    fb = video_assets.format_fits(_ready_item(), [("facebook_page", "reel")])[0]
    assert fb["fits"] is False
    assert fb["blocker"] and fb["blocker"] in fb["messages"]


def test_fit_names_the_failed_rule():
    fits = video_assets.format_fits(_ready_item(duration_seconds=200.0), [("instagram", "story")])
    assert fits[0]["fits"] is False
    assert any("1 minute" in m for m in fits[0]["messages"])


def test_pending_video_has_no_fit_and_no_metadata():
    payload = video_assets.video_asset_payload(_pending_item(declared=1), [("instagram", "reel")])
    assert payload["status"] == "pending"
    assert payload["fits"] == [] and payload["metadata"] is None
    assert payload["expires_at"] is not None


@pytest.mark.asyncio
async def test_connected_formats_follow_the_clients_connections():
    db = _db()
    conns = [SimpleNamespace(platform="instagram"), SimpleNamespace(platform=SimpleNamespace(value="x"))]
    with patch.object(video_assets, "get_connections_for_client", AsyncMock(return_value=conns)):
        keys = await video_assets.connected_video_formats(db, _campaign())
    assert set(keys) == {("instagram", "reel"), ("instagram", "story"), ("x", "video")}
    formats = video_assets.target_formats_payload(keys)
    reel = next(f for f in formats if f["post_format"] == "reel")
    assert reel["limits"]["summary"] and reel["blocker"] is None


# ── Router ───────────────────────────────────────────────────────────────────


def _user():
    return {"user_id": str(uuid.uuid4())}


@pytest.mark.asyncio
async def test_routes_404_for_another_tenant():
    from app.routers import campaign_videos

    db = _db()
    with patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=_campaign())), patch(
        "app.routers.campaign_media.get_client", AsyncMock(return_value=SimpleNamespace(user_id=uuid.uuid4()))
    ):
        for call in (
            campaign_videos.list_campaign_videos(CAMPAIGN_ID, _user(), db),
            campaign_videos.confirm_campaign_video_upload(CAMPAIGN_ID, uuid.uuid4(), _user(), db),
            campaign_videos.delete_campaign_video(CAMPAIGN_ID, uuid.uuid4(), _user(), db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404


def _owned(status="pending_approval"):
    user = _user()
    return user, patch(
        "app.routers.campaign_videos._get_owned_campaign", AsyncMock(return_value=_campaign(status))
    )


@pytest.mark.asyncio
async def test_sign_route_refuses_a_locked_campaign():
    from app.routers import campaign_videos
    from app.schemas.video_assets import VideoUploadRequest

    user, owned = _owned("scheduled")
    with owned:
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.start_campaign_video_upload(
                CAMPAIGN_ID, VideoUploadRequest(filename="a.mp4", content_type="video/mp4", byte_size=5), user, _db()
            )
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_sign_route_maps_refusals_to_422():
    from app.routers import campaign_videos
    from app.schemas.video_assets import VideoUploadRequest

    user, owned = _owned()
    with owned, patch.object(video_assets, "connected_video_formats", AsyncMock(return_value=[])):
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.start_campaign_video_upload(
                CAMPAIGN_ID, VideoUploadRequest(filename="a.webm", content_type="video/webm", byte_size=5), user, _db()
            )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "VIDEO_TYPE_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_confirm_route_404_for_a_video_of_another_campaign():
    from app.routers import campaign_videos

    user, owned = _owned()
    with owned, patch.object(video_assets, "get_video_item", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.confirm_campaign_video_upload(CAMPAIGN_ID, uuid.uuid4(), user, _db())
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_route_refuses_a_video_in_a_published_post():
    from app.db.repositories.campaign_posts import MediaInPublishedPostError
    from app.routers import campaign_videos

    user, owned = _owned()
    item = _ready_item(storage_path=f"{CAMPAIGN_ID}/x.mp4")
    with owned, patch.object(video_assets, "get_video_item", AsyncMock(return_value=item)), patch.object(
        video_assets, "lock_campaign_media", AsyncMock()
    ), patch.object(
        video_assets, "strip_media_ref_from_posts", AsyncMock(side_effect=MediaInPublishedPostError("x"))
    ):
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.delete_campaign_video(CAMPAIGN_ID, item.id, user, _db())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_delete_removes_row_then_object():
    item = _ready_item(storage_path=f"{CAMPAIGN_ID}/x.mp4")
    db = _db()
    delete = AsyncMock()
    with patch.object(video_assets, "lock_campaign_media", AsyncMock()), patch.object(
        video_assets, "strip_media_ref_from_posts", AsyncMock()
    ), patch.object(supabase_storage, "delete_file", delete):
        await video_assets.delete_video_asset(db, _campaign(), item)
    db.delete.assert_awaited_once_with(item)
    delete.assert_awaited_once_with("campaign-videos", f"{CAMPAIGN_ID}/x.mp4")


# ── Image pool exclusion ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_videos_are_not_in_the_image_pool_list_or_count():
    from app.db.repositories.media_items import count_media_items, list_media_items_for_campaign

    for fn in (count_media_items, list_media_items_for_campaign):
        db = _db()
        result = MagicMock()
        result.scalar_one_or_none.return_value = 0
        result.scalars.return_value.all.return_value = []
        db.execute.return_value = result
        await fn(db, CAMPAIGN_ID)
        sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(),
                                                       compile_kwargs={"literal_binds": True}))
        assert "'video'" in sql and "'document'" in sql and "NOT IN" in sql


# ── Retention ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_campaign_videos_are_deleted_by_prefix():
    delete_prefix = AsyncMock(side_effect=[1, RuntimeError("boom")])
    other = uuid.uuid4()
    with patch.object(supabase_storage, "delete_prefix", delete_prefix):
        await video_assets.delete_campaign_videos([CAMPAIGN_ID, other])  # never raises
    assert delete_prefix.await_args_list[0].args == ("campaign-videos", str(CAMPAIGN_ID))
    assert delete_prefix.await_args_list[1].args == ("campaign-videos", str(other))


@pytest.mark.asyncio
async def test_client_deletion_removes_campaign_videos():
    from app.routers import clients

    user_id = uuid.uuid4()
    db = _db()
    from app.services import account_service

    targets = account_service.WipeTargets(campaign_ids=[CAMPAIGN_ID])
    with patch.object(clients, "get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))), patch.object(
        clients, "delete_client", AsyncMock(return_value=[CAMPAIGN_ID])
    ), patch.object(clients, "collect_wipe_targets", AsyncMock(return_value=targets)), patch.object(
        account_service, "delete_campaign_documents", AsyncMock()
    ), patch.object(account_service, "_delete_prefix", AsyncMock()), patch.object(
        account_service, "delete_campaign_videos", AsyncMock()
    ) as videos:
        handler = next(
            r.endpoint for r in clients.router.routes
            if getattr(r, "methods", None) == {"DELETE"} and r.path.endswith("{client_id}")
        )
        await handler(uuid.uuid4(), {"user_id": str(user_id)}, db)
    videos.assert_awaited_once_with([CAMPAIGN_ID])


@pytest.mark.asyncio
async def test_account_deletion_removes_campaign_videos():
    from app.workers import cleanup

    sub = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    db = _db()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [sub]
    db.execute.return_value = result
    from app.services import account_service

    targets = account_service.WipeTargets(campaign_ids=[CAMPAIGN_ID])
    with patch.object(cleanup, "wipe_user", AsyncMock(return_value=targets)), patch.object(
        account_service, "delete_campaign_documents", AsyncMock()
    ), patch.object(account_service, "_delete_prefix", AsyncMock()), patch.object(
        account_service, "delete_campaign_videos", AsyncMock()
    ) as videos:
        await cleanup._phase2_delete(db)
    videos.assert_awaited_once_with([CAMPAIGN_ID])


@pytest.mark.asyncio
async def test_sweeper_removes_expired_pending_uploads():
    stale = _pending_item(declared=5)
    db = _db()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [stale]
    db.execute.return_value = result
    delete = AsyncMock()
    with patch.object(supabase_storage, "delete_file", delete):
        removed = await video_assets.sweep_expired_video_uploads(db)
    assert removed == 1
    delete.assert_awaited_once_with("campaign-videos", stale.meta["storage_path"])
    db.delete.assert_awaited_once_with(stale)
    db.commit.assert_awaited_once()
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(),
                                                   compile_kwargs={"literal_binds": True}))
    assert "'video'" in sql and "'pending'" in sql and "created_at <" in sql


def test_video_cleanup_job_is_scheduled_hourly():
    import importlib.util
    from pathlib import Path

    # conftest stubs app.scheduler.scheduler; load the real file under another name.
    path = Path(__file__).resolve().parents[2] / "app" / "scheduler" / "scheduler.py"
    spec = importlib.util.spec_from_file_location("_real_scheduler_29_2", path)
    module = importlib.util.module_from_spec(spec)
    fake = MagicMock()
    import sys

    import apscheduler.schedulers.asyncio as asyncio_mod

    jobstores_mod = sys.modules["apscheduler.jobstores.sqlalchemy"]  # stubbed by conftest

    # The module builds its scheduler at import, so patch the sources first.
    with patch.object(jobstores_mod, "SQLAlchemyJobStore", MagicMock(), create=True), patch.object(
        asyncio_mod, "AsyncIOScheduler", MagicMock(return_value=fake)
    ):
        spec.loader.exec_module(module)
    calls = {c.kwargs.get("id"): c for c in fake.add_job.call_args_list}
    job = calls["video_upload_cleanup"]
    assert job.args[0] is module.video_upload_cleanup
    assert job.kwargs["trigger"] == "interval" and job.kwargs["hours"] == 1


def _pending_live(n, expired=False):
    delta = timedelta(hours=-1) if expired else timedelta(hours=1)
    return [_pending_item(declared=1, expires_in=delta) for _ in range(n)]


@pytest.mark.asyncio
async def test_unexpired_pending_uploads_count_toward_the_maximum():
    with patch.object(video_assets, "list_video_items", AsyncMock(return_value=_pending_live(5))):
        with pytest.raises(VideoUploadRefused) as exc:
            await video_assets.sign_video_upload(
                _db(), _campaign(), filename="a.mp4", content_type="video/mp4", byte_size=10
            )
    assert exc.value.code == "VIDEO_LIMIT_REACHED"


@pytest.mark.asyncio
async def test_expired_pending_uploads_and_the_replaced_video_do_not_count():
    rows = _pending_live(4, expired=True) + [_ready_item() for _ in range(5)]
    with patch.object(video_assets, "list_video_items", AsyncMock(return_value=rows)), patch.object(
        supabase_storage, "ensure_public_bucket", AsyncMock()
    ), patch.object(supabase_storage, "create_signed_upload", AsyncMock(return_value="t")):
        item, _ = await video_assets.sign_video_upload(
            _db(), _campaign(), filename="a.mp4", content_type="video/mp4", byte_size=10,
            replaces_id=str(rows[-1].id),
        )
    assert item.meta["status"] == "pending"


@pytest.mark.asyncio
async def test_sign_failure_removes_the_pending_row_again():
    db = _db()
    with patch.object(video_assets, "list_video_items", AsyncMock(return_value=[])), patch.object(
        supabase_storage, "ensure_public_bucket", AsyncMock()
    ), patch.object(supabase_storage, "create_signed_upload", AsyncMock(side_effect=RuntimeError("no token"))):
        with pytest.raises(VideoUploadRefused):
            await video_assets.sign_video_upload(
                db, _campaign(), filename="a.mp4", content_type="video/mp4", byte_size=10
            )
    db.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_sweeper_cutoff_is_ttl_plus_grace():
    db = _db()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    db.execute.return_value = result
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    await video_assets.sweep_expired_video_uploads(db, now=now)
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(),
                                                   compile_kwargs={"literal_binds": True}))
    assert "2026-11-29 11:00:00" in sql  # 24 hours TTL plus 1 hour grace


@pytest.mark.asyncio
async def test_sign_route_404_for_another_tenant():
    from app.routers import campaign_videos
    from app.schemas.video_assets import VideoUploadRequest

    with patch("app.routers.campaign_media.get_campaign", AsyncMock(return_value=_campaign())), patch(
        "app.routers.campaign_media.get_client", AsyncMock(return_value=SimpleNamespace(user_id=uuid.uuid4()))
    ):
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.start_campaign_video_upload(
                CAMPAIGN_ID, VideoUploadRequest(filename="a.mp4", content_type="video/mp4", byte_size=5), _user(), _db()
            )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_pool_delete_is_a_404_for_a_video():
    from app.routers import campaign_media

    item = _ready_item()
    with patch.object(campaign_media, "_get_owned_campaign", AsyncMock(return_value=_campaign())), patch.object(
        campaign_media, "lock_campaign_media", AsyncMock()
    ), patch.object(campaign_media, "get_media_item", AsyncMock(return_value=item)), patch.object(
        campaign_media, "delete_media_item", AsyncMock()
    ) as delete:
        with pytest.raises(HTTPException) as exc:
            await campaign_media.delete_campaign_media_item(CAMPAIGN_ID, item.id, _user(), _db())
    assert exc.value.status_code == 404
    delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_of_a_pending_upload_is_allowed_on_a_locked_campaign():
    from app.routers import campaign_videos

    item = _pending_item(declared=1)
    user, owned = _owned("scheduled")
    with owned, patch.object(video_assets, "strip_media_ref_from_posts", AsyncMock()), patch.object(
        supabase_storage, "delete_file", AsyncMock()
    ):
        response = await campaign_videos.delete_campaign_video(CAMPAIGN_ID, item.id, user, _db())
    assert response.status_code == 204


@pytest.mark.asyncio
async def test_confirm_on_a_locked_campaign_drops_the_pending_upload():
    from app.routers import campaign_videos

    item = _pending_item(declared=1)
    db = _db()
    user, owned = _owned("scheduled")
    with owned, patch.object(video_assets, "strip_media_ref_from_posts", AsyncMock()), patch.object(
        supabase_storage, "delete_file", AsyncMock()
    ) as delete:
        with pytest.raises(HTTPException) as exc:
            await campaign_videos.confirm_campaign_video_upload(CAMPAIGN_ID, item.id, user, db)
    assert exc.value.status_code == 409
    assert item.meta["status"] == "cancelled"  # Epic 29 retro FN-5: kept as a tombstone
    delete.assert_awaited_once()
