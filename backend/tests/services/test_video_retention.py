"""Story 36-9: which videos are deleted 7 days after they were posted, and what a deleted one is to the rest.

The sweep, its locks and its races are in ``tests/db/test_video_retention_postgres.py``.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.db.repositories.models import Clip, MediaItem, utcnow
from app.integrations import supabase_storage
from app.services import (
    pre_publish_validation, publishing, storage_project, video_assets, video_leftovers, video_retention as retention,
)
from app.services.clipping import clip_export
from app.services.video_removed import (
    MEDIA_VIDEO_REMOVED,
    VIDEO_REMOVED_MESSAGE,
    is_removed,
)

NOW = datetime(2027, 3, 20, 12, tzinfo=timezone.utc)
START = datetime(2027, 2, 1, tzinfo=timezone.utc)
CAMPAIGN = uuid.uuid4()
VIDEO = uuid.uuid4()
META = {
    "status": "ready", "storage_bucket": "campaign-videos", "storage_path": f"{CAMPAIGN}/{VIDEO}.mp4",
    "byte_size": 10_000_000, "duration_seconds": 12.0, "width": 1080, "height": 1920, "container": "mp4",
    "video_codec": "h264", "audio_codec": "aac", "frame_rate": 30.0, "has_audio": True, "filename": "launch.mp4",
    # Nothing has needed the video since long ago: most tests are about the other conditions.
    "done_since": "2027-02-01T00:00:00+00:00", "done_seen": NOW.isoformat(), "done_days": 7,
}


def _post(platform="instagram", days=8.0, **fields):
    published_at = (NOW - timedelta(days=days)).replace(tzinfo=None) if days is not None else None
    return SimpleNamespace(**{
        "platform": platform, "post_format": {"instagram": "reel", "facebook_page": "reel"}.get(platform, "video"),
        "status": "published", "media_refs": [str(VIDEO)], "meta": {}, "published_at": published_at,
        "created_at": datetime(2027, 1, 1), **fields,
    })


def _waiting(platform="linkedin", status="pending", **fields):
    return _post(platform, None, status=status, **fields)


def _verdict(*posts, excluded=(), scheduled_at=None, meta=META, publish_open=False, now=NOW, start=START, **known):
    campaign = SimpleNamespace(id=CAMPAIGN, excluded_platforms=list(excluded), scheduled_at=scheduled_at)
    if meta is META:
        meta = {**META, "done_seen": now.isoformat()}  # the run of this hour saw it too
    return retention.verdict(
        item_id=VIDEO, campaign=campaign, meta=meta, posts=posts, publish_open=publish_open, now=now, start=start,
        **known,
    )


def _removed_item(**meta):
    facts = {"rotation": 0, "has_audio": True, **{k: v for k, v in META.items() if k != "storage_path"}}
    return MediaItem(
        id=VIDEO, campaign_id=CAMPAIGN, client_id=uuid.uuid4(), url="", media_type="video", position=0,
        created_at=utcnow(), meta={**facts, "status": "removed", "removed_at": "2027-03-20T12:00:00+00:00", **meta},
    )


# ── The rule ─────────────────────────────────────────────────────────────────


def test_posted_everywhere_and_the_last_post_is_seven_days_old():
    assert _verdict(_post(days=9), _post("linkedin", 7)).due
    assert _verdict(_post(days=9), _post("linkedin", 6.99)).reason == retention.WAITING


def test_posted_eight_and_three_days_ago_is_kept_four_more_days():
    posts = _post(days=8), _post("linkedin", 3)
    found = _verdict(*posts)
    assert found.reason == retention.WAITING
    assert found.delete_at == NOW + timedelta(days=4)
    assert not _verdict(*posts, now=NOW + timedelta(days=3, hours=23)).due
    assert _verdict(*posts, now=NOW + timedelta(days=4)).due


@pytest.mark.parametrize("status, reason", [("pending", retention.POST_PENDING), ("failed", retention.POST_FAILED)])
def test_one_post_pending_or_failed_keeps_the_video(status, reason):
    assert _verdict(_post(days=30), _waiting(status=status)).reason == reason


@pytest.mark.parametrize("status", ["pending", "failed"])
def test_a_platform_taken_out_does_not_hold_the_video_back_and_taken_in_again_it_does(status):
    posts = _post(days=30), _waiting(status=status)
    assert _verdict(*posts, excluded=["linkedin"]).due
    assert not _verdict(*posts).due


@pytest.mark.parametrize("posts", [
    (),
    (_waiting(),),
    (_waiting(status="failed"),),
    (_post(media_refs=[str(uuid.uuid4())]),),
    # Switched from a Reel to a text post, which kept the earlier selection.
    (_post(post_format="feed"),),
], ids=["no post", "pending", "failed", "another video", "posted as text"])
def test_a_video_that_was_never_posted_is_kept(posts):
    assert _verdict(*posts).reason == retention.NEVER_POSTED


def test_a_text_post_that_still_holds_the_video_keeps_it():
    """Switched back to a video, it needs the file again."""
    assert _verdict(_post(days=30), _waiting(post_format="feed")).reason == retention.POST_PENDING


def test_a_recent_post_on_a_platform_taken_out_still_counts():
    found = _verdict(_post(days=30), _post("linkedin", 1), excluded=["linkedin"])
    assert (found.reason, found.delete_at) == (retention.WAITING, NOW + timedelta(days=6))


def test_only_the_active_post_of_a_platform_holds_the_video_back():
    """An old row of a format the platform left is never sent."""
    old = _waiting("instagram", post_format="story", created_at=datetime(2026, 1, 1))
    assert _verdict(_post(days=30), old).due


# ── What was really sent ─────────────────────────────────────────────────────

OTHER = str(uuid.uuid4())


@pytest.mark.parametrize("fields, reason", [
    ({"meta": {"sent_media": [str(VIDEO)]}}, retention.DUE),
    ({"meta": {"sent_media": [str(VIDEO)]}, "media_refs": [OTHER]}, retention.DUE),
    ({"meta": {"sent_media": [str(VIDEO)], "confirmed_live": {"at": "x"}}}, retention.DUE),
    ({"meta": {"sent_media": [OTHER]}}, retention.NEVER_POSTED),
    ({"meta": {"sent_media": {"unknown": True}}}, retention.SENT_UNCLEAR),
    ({"meta": {"confirmed_live": {"at": "x"}}}, retention.SENT_UNCLEAR),
    ({"meta": {"confirmed_live": {"at": "x"}}, "media_refs": [OTHER]}, retention.NEVER_POSTED),
    ({"meta": {"publish_progress": [{"step": "p", "done_at": "2027-02-18T11:59:00+00:00"}]}}, retention.DUE),
    ({"meta": {"publish_progress": [{"step": "p", "done_at": "2027-02-10T12:00:00+00:00"}]}}, retention.SENT_UNCLEAR),
], ids=["noted", "noted, another chosen since", "noted and confirmed", "noted another", "noted as unknown",
        "confirmed by a person", "confirmed, with another chosen", "recorded at once", "stamped by a later run"])
def test_only_the_video_that_was_sent_counts_as_posted(fields, reason):
    assert _verdict(_post(days=30, **fields)).reason == reason


def test_a_result_only_the_job_knows_and_a_shared_file_keep_the_video():
    assert _verdict(_post(days=30), result_unknown=True).reason == retention.RESULT_UNKNOWN
    assert _verdict(_post(days=30), file_shared=True).reason == retention.FILE_SHARED


def test_a_post_without_its_time_keeps_the_video():
    assert _verdict(_post(days=30), _post("linkedin", None)).reason == retention.NO_POST_TIME


@pytest.mark.parametrize("meta", [
    {"publish_continuation": {"step": "wait"}},
    {"publish_claim": {"token": "x", "expires_at": 4102444800.0}},
    {"publish_attempt": {"step": "publish"}},
])
def test_a_post_in_flight_or_with_an_unknown_result_keeps_every_video_of_the_campaign(meta):
    other = _waiting(media_refs=[], meta=meta)
    assert _verdict(_post(days=30), other).reason == retention.RESULT_UNKNOWN
    assert _verdict(_post(days=30), other, excluded=["linkedin"]).reason == retention.RESULT_UNKNOWN


def test_an_open_or_waiting_publish_of_any_post_keeps_the_video():
    assert _verdict(_post(days=30), publish_open=True).reason == retention.PUBLISH_OPEN
    later = (NOW + timedelta(days=1)).replace(tzinfo=None)
    assert _verdict(_post(days=30), scheduled_at=later).reason == retention.PUBLISH_OPEN


@pytest.mark.parametrize("change", [
    {"storage_path": None},
    {"storage_path": f"{CAMPAIGN}/{uuid.uuid4()}.mp4"},
    {"storage_path": f"{CAMPAIGN}/../{VIDEO}.mp4"},
    {"storage_path": f"{CAMPAIGN}/{VIDEO}.mp4/more"},
    {"storage_bucket": "images"},
])
def test_a_file_that_is_not_clearly_the_videos_own_is_kept(change):
    assert _verdict(_post(days=30), meta={**META, **change}).reason == retention.FILE_UNCLEAR


# ── The release date ─────────────────────────────────────────────────────────


def test_nothing_is_due_for_seven_days_after_the_release():
    start = retention.parse_start("2027-03-20")
    assert start == datetime(2027, 3, 21, tzinfo=timezone.utc)
    old = _post(days=300)
    assert _verdict(old, start=start, now=start).delete_at == datetime(2027, 3, 28, tzinfo=timezone.utc)
    assert not _verdict(old, start=start, now=datetime(2027, 3, 27, 23, 59, tzinfo=timezone.utc)).due
    assert _verdict(old, start=start, now=datetime(2027, 3, 28, tzinfo=timezone.utc)).due


def test_without_a_release_date_nothing_is_ever_due():
    found = _verdict(_post(days=300), start=None)
    assert (found.reason, found.delete_at) == (retention.DONE, None)


def test_the_days_count_from_the_moment_nothing_needed_the_video():
    noted = {**META, "done_since": (NOW - timedelta(days=2)).isoformat()}
    found = _verdict(_post(days=300), meta=noted)
    assert (found.reason, found.delete_at) == (retention.WAITING, NOW + timedelta(days=5))
    without = {key: value for key, value in META.items() if key != "done_since"}
    for meta in (without, {**META, "done_since": "yesterday"}, {**META, "done_since": None}):
        found = _verdict(_post(days=300), meta=meta)
        assert (found.reason, found.delete_at) == (retention.DONE, None)
        assert retention.expected_delete_at(found, NOW, START) == NOW + timedelta(days=7)


@pytest.mark.parametrize("seen, counts", [
    (timedelta(0), True), (timedelta(hours=1), True), (timedelta(hours=3), True), (timedelta(hours=3, seconds=1), False),
    (timedelta(days=9), False), (timedelta(hours=-1), True), (timedelta(hours=-4), False), (None, False),
])
def test_a_note_that_no_run_confirmed_lately_does_not_count(seen, counts):
    meta = {**META, "done_seen": seen if seen is None else (NOW - seen).isoformat()}
    assert _verdict(_post(days=30), meta=meta).reason == (retention.DUE if counts else retention.DONE)


@pytest.mark.parametrize("setting, promised, days", [
    (7, 30, 30), (30, 7, 30), (7, 7, 7), (7, None, 7), (7, "30", 7), (7, True, 7), (7, -5, 7), (7, 10**9, 3650), (3, 1, 7),
])
def test_the_larger_of_the_promised_days_and_the_setting_counts(monkeypatch, setting, promised, days):
    monkeypatch.setattr(settings, "VIDEO_RETENTION_DAYS", setting)
    since = NOW - timedelta(days=5)
    found = _verdict(_post(days=30), meta={
        **META, "done_since": since.isoformat(), "done_days": promised, "done_seen": NOW.isoformat()})
    assert (found.days, found.delete_at) == (days, since + timedelta(days=days))
    stale = _verdict(_post(days=30), meta={**META, "done_days": promised, "done_seen": None})
    assert retention.expected_delete_at(stale, NOW, START) == NOW + timedelta(days=days)


@pytest.mark.parametrize("fmt, status, reached, kept", [
    ("feed", "pending", {"x"}, False), ("feed", "pending", {"linkedin"}, True), ("feed", "pending", (), True),
    ("feed", "failed", {"x"}, True), ("video", "pending", {"x"}, True),
])
def test_a_plain_post_that_went_out_does_not_hold_the_video_of_an_earlier_format(fmt, status, reached, kept):
    found = _verdict(_post(days=30), _waiting("x", status, post_format=fmt), reached=reached)
    assert found.reason == ((retention.POST_FAILED if status == "failed" else retention.POST_PENDING) if kept else retention.DUE)


@pytest.mark.parametrize("query, together", [
    ("", True), ("?ssl=require", True), ("?host=127.0.0.1", False), ("?ssl=require&host=db.example.com", False),
    ("?host=a:1&host=b:2", False), ("?hostaddr=127.0.0.1", False), ("?user=postgres.other", False),
    ("?dsn=postgres://elsewhere/x", False),
])
def test_an_address_that_names_another_place_in_its_query_is_not_this_project(query, together):
    database = f"postgresql+asyncpg://postgres.{REF}:x@aws-0-eu.pooler.supabase.com:6543/postgres{query}"
    assert storage_project._belong_together(STORAGE, database) is together


@pytest.mark.parametrize("value, start", [
    ("", None), ("soon", None), ("2027-03-20", datetime(2027, 3, 21, tzinfo=timezone.utc)),
])
def test_the_sweep_takes_its_start_from_the_setting(value, start):
    with patch.object(settings, "VIDEO_RETENTION_STARTS_AT", value):
        assert retention.starts_at() == start


@pytest.mark.parametrize("value", [None, "", "  ", "soon", "31-01-2027", "2027-13-01", "2026-01-31", "0207-01-31", "9999-12-31",
                                   "20270131", "2027-W05-1", "2027-1-31", "2027-02-30", '"2027-01-31"', "2027-01-31 # release",
                                   "2027-01-31T00:00", "2027-01-31 10:00:00", "2027-01-31T25:00Z", "２０２７-01-31"])
def test_a_release_date_that_cannot_be_right_is_no_release_date(value):
    assert retention.parse_start(value) is None


def test_a_release_moment_with_its_hour_is_taken_as_it_is():
    assert retention.parse_start("2027-01-31T10:00:00+02:00") == datetime(2027, 1, 31, 8, tzinfo=timezone.utc)
    assert retention.parse_start("2027-01-31T10:00Z") == datetime(2027, 1, 31, 10, tzinfo=timezone.utc)


@pytest.mark.parametrize("days, used", [(7, 7), (30, 30), (1, 7), (0, 7), (-5, 7)])
def test_nobody_gets_fewer_than_the_seven_days_they_were_told(days, used):
    with patch.object(settings, "VIDEO_RETENTION_DAYS", days):
        assert retention.retention_days() == used


def test_the_settings_are_safe_when_nobody_sets_them():
    fields = type(settings).model_fields
    assert fields["VIDEO_RETENTION_ENABLED"].default is True
    assert fields["VIDEO_RETENTION_DAYS"].default == 7
    assert retention.parse_start(fields["VIDEO_RETENTION_STARTS_AT"].default) is None


# ── What a removed video is to the rest ──────────────────────────────────────


def test_a_removed_video_is_no_upload_that_waits_and_takes_no_place():
    item = _removed_item(expires_at="2999-01-01T00:00:00+00:00")
    assert is_removed(item)
    assert not video_assets.is_pending(item) and not video_assets.is_tombstone(item)
    assert not video_assets._takes_a_place(item)


@pytest.mark.asyncio
async def test_five_removed_videos_leave_room_for_five_new_ones():
    with patch.object(video_assets, "list_video_items", AsyncMock(return_value=[_removed_item() for _ in range(5)])):
        assert await video_assets.has_place_for_video(AsyncMock(), CAMPAIGN)


def test_the_api_lists_a_removed_video_with_its_date_and_without_an_address():
    from app.schemas.video_assets import VideoAsset

    payload = VideoAsset(**video_assets.video_asset_payload(_removed_item(), [("instagram", "reel")]))
    assert (payload.status, payload.url, payload.fits, payload.expires_at) == ("removed", None, [], None)
    assert payload.removed_at == NOW
    assert payload.metadata.width == 1080  # the preview keeps the shape of the video


def test_an_agent_sees_that_the_video_is_gone():
    from app.mcp.tools.media import _video_view

    data = video_assets.video_asset_payload(_removed_item(), [])
    view = _video_view({**data, "removed_at": data["removed_at"].isoformat()})
    assert view["status"] == "removed" and "url" not in view and view["removed_at"].startswith("2027-03-20")


@pytest.mark.asyncio
async def test_confirming_a_removed_video_again_says_why_it_cannot_come_back():
    item = _removed_item()
    with (
        patch.object(video_assets, "lock_campaign_media", AsyncMock()),
        patch.object(video_assets, "get_video_item", AsyncMock(return_value=item)),
        pytest.raises(video_assets.VideoUploadRefused) as refused,
    ):
        await video_assets.confirm_video_upload(AsyncMock(), SimpleNamespace(id=CAMPAIGN), item)
    assert (refused.value.code, refused.value.status) == (MEDIA_VIDEO_REMOVED, 422)
    assert item.meta["status"] == "removed"


@pytest.mark.parametrize("fire_time", [False, True])
def test_the_publish_check_names_a_removed_video(fire_time):
    by_id = {VIDEO: _removed_item()}

    def check(platform, post_format, refs):
        return pre_publish_validation.video_item_violations(platform, post_format, refs, by_id, fire_time=fire_time)

    assert check("instagram", "reel", [str(VIDEO)]) == [VIDEO_REMOVED_MESSAGE]
    assert check("instagram", "story", [str(VIDEO)]) == [VIDEO_REMOVED_MESSAGE]
    assert f"Item 1: {VIDEO_REMOVED_MESSAGE}" in check("threads", "carousel", [str(VIDEO), str(uuid.uuid4())])


@pytest.mark.asyncio
async def test_the_publishers_stop_at_a_removed_video():
    campaign = SimpleNamespace(id=CAMPAIGN)
    with patch.object(publishing, "get_media_items_by_ids", AsyncMock(return_value=[_removed_item()])):
        item, reason = await publishing._resolve_selected_video(
            AsyncMock(), campaign, [str(VIDEO)], missing_reason="gone", not_video_reason="no video",
            not_ready_reason="not ready", count_reason="count",
        )
        assert (item, reason) == (None, VIDEO_REMOVED_MESSAGE)
        assert await publishing._resolve_threads_carousel_items(AsyncMock(), campaign, [str(VIDEO)]) == (
            [], f"Item 1: {VIDEO_REMOVED_MESSAGE}",
        )


def test_publish_and_schedule_answer_with_the_code_of_a_removed_video():
    from app.routers.publishing import _raise_format_validation_failed

    def refusal(*violations):
        with pytest.raises(HTTPException) as refused:
            _raise_format_validation_failed([{"platform": "x", "post_format": "video", **v} for v in violations])
        assert refused.value.status_code == 422
        return refused.value.detail["error"]

    # The code says it, not the words of the message.
    gone = {"messages": [f"Item 2: {VIDEO_REMOVED_MESSAGE}"], "code": MEDIA_VIDEO_REMOVED}
    assert refusal(gone)["code"] == MEDIA_VIDEO_REMOVED
    assert refusal({"messages": [VIDEO_REMOVED_MESSAGE]})["code"] == "FORMAT_VALIDATION_FAILED"
    assert refusal(gone, {"messages": ["Add a caption."]})["code"] == "FORMAT_VALIDATION_FAILED"
    # Two posts with the same problem say it once.
    same = {"messages": [VIDEO_REMOVED_MESSAGE], "code": MEDIA_VIDEO_REMOVED}
    assert VIDEO_REMOVED_MESSAGE in refusal(same, same)["message"]
    assert refusal(same, same)["message"].count(VIDEO_REMOVED_MESSAGE) == 1


@pytest.mark.asyncio
async def test_a_retry_looks_only_at_a_post_that_still_has_to_send_the_video():
    with patch.object(pre_publish_validation, "get_media_items_by_ids", AsyncMock(return_value=[_removed_item()])):
        async def check(post):
            return await pre_publish_validation.uses_removed_video(AsyncMock(), CAMPAIGN, [post])

        assert await check(_waiting(status="failed"))
        assert not await check(_post())
        assert not await check(_waiting(status="failed", post_format="feed"))
        assert not await check(_waiting(status="failed", media_refs=[]))


# ── The clip a video was made from ───────────────────────────────────────────


def _clip(**export):
    now = utcnow()
    clip = Clip(
        id=uuid.uuid4(), recording_id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(), status="accepted",
        origin="manual", start_seconds=1.0, end_seconds=9.0, title="t", created_at=now, updated_at=now,
        export_state="exported",
    )
    clip.export = {
        "id": "e", "storage_path": clip_export.export_object_path(clip, uuid.uuid4()),
        "finished_at": "2027-03-01T10:00:00+00:00", **export,
    }
    return clip


def test_the_export_a_removed_video_was_copied_from_goes_too():
    clip = _clip()
    path = clip.export["storage_path"]
    assert clip_export.release_export(clip, copied_at=datetime(2027, 3, 1, 11, tzinfo=timezone.utc), now=NOW)
    assert clip.export_state is None
    assert clip.export == {"removed_at": NOW.isoformat(), "pending_delete_path": path}


@pytest.mark.parametrize("export", [
    {"finished_at": "2027-03-05T10:00:00+00:00"}, {"finished_at": None}, {"storage_path": "clip-exports/other.mp4"},
], ids=["exported again since", "no time", "not its own file"])
def test_any_other_export_stays(export):
    clip = _clip(**export)
    before = dict(clip.export)
    assert not clip_export.release_export(clip, copied_at=datetime(2027, 3, 1, 11, tzinfo=timezone.utc), now=NOW)
    assert (clip.export_state, clip.export) == ("exported", before)


# ── The hourly job, and the files without a row ──────────────────────────────


@pytest.mark.asyncio
async def test_a_failing_sweep_is_reported_and_does_not_stop_the_other_sweeps():
    from app.workers import cleanup

    db, after = AsyncMock(), AsyncMock(return_value=(0, 0))
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=db)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(cleanup, "async_session_factory", factory),
        patch.object(cleanup, "sweep_image_uploads", AsyncMock(return_value=0)),
        patch.object(cleanup, "sweep_expired_video_uploads", AsyncMock(return_value=0)),
        patch.object(cleanup, "sweep_orphan_video_objects", AsyncMock(return_value=0)),
        patch.object(cleanup, "sweep_posted_videos", AsyncMock(side_effect=RuntimeError("boom"))),
        patch.object(cleanup, "sweep_clip_exports", after),
        patch.object(cleanup, "sweep_media_staging", AsyncMock(return_value=0)),
        patch.object(cleanup.sentry_sdk, "capture_exception") as captured,
    ):
        await cleanup.video_upload_cleanup()
    db.rollback.assert_awaited_once()
    captured.assert_called_once()
    after.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("known, active, gone", [(1, True, 1), (0, True, 0), (1, False, 0)],
                         ids=["our own database", "another database", "the rule is off"])
async def test_only_an_old_video_that_no_row_names_is_a_leftover(monkeypatch, known, active, gone):
    """The brakes and the races are in ``tests/db/test_video_retention_postgres.py``."""
    folder, old, young = str(uuid.uuid4()), "2027-01-01T00:00:00+00:00", "2027-03-14T00:00:00+00:00"
    tracked, orphan, fresh = (f"{uuid.uuid4()}.mp4" for _ in range(3))
    pages = {
        "": [{"name": n, "id": None} for n in (folder, "clip-exports", "media-staging")] + [{"name": "stray.mp4", "id": "1", "created_at": old}],
        folder: [{"name": n, "id": "2", "created_at": at} for n, at in (
            (tracked, old), (orphan, old), (fresh, young), ("notes.mp4", old), (f"{uuid.uuid4()}.mp4", None))],
    }

    async def page(bucket, prefix, *, limit=100, offset=0):
        return pages[prefix][offset:offset + limit]

    row = SimpleNamespace(id=uuid.uuid4(), url="", meta={"status": "ready", "storage_path": f"{folder}/{tracked}"})
    result = MagicMock()
    result.scalar_one.return_value = known
    result.all.return_value = [row]
    db, remove = AsyncMock(), AsyncMock(return_value=True)
    db.execute.return_value = result
    monkeypatch.setattr(retention, "rule_active", lambda now: active)
    monkeypatch.setattr(storage_project, "same_project", lambda: True)
    monkeypatch.setattr(video_leftovers, "sentry_sdk", MagicMock())
    monkeypatch.setattr(video_leftovers.supabase_storage, "storage_configured", lambda: True)
    monkeypatch.setattr(video_leftovers.supabase_storage, "list_objects_page", page)
    monkeypatch.setattr(video_leftovers.supabase_storage, "remove_object", remove)
    assert await video_leftovers.sweep_orphan_video_objects(db, NOW) == gone
    assert [call.args for call in remove.await_args_list] == [("campaign-videos", f"{folder}/{orphan}")] * gone


# ── Which project a server belongs to ────────────────────────────────────────

REF = "abcdefghijklmnopqrst"
STORAGE = f"https://{REF}.supabase.co"


@pytest.mark.parametrize("storage, database, together", [
    (STORAGE, f"postgresql+asyncpg://postgres.{REF}:p%40ss@aws-0-eu-west-1.pooler.supabase.com:6543/postgres", True),
    (STORAGE, f"postgresql+asyncpg://postgres:secret@db.{REF}.supabase.co:5432/postgres", True),
    ("http://127.0.0.1:54321", "postgresql+asyncpg://postgres@localhost:54999/x", True),
    (STORAGE, "postgresql+asyncpg://postgres.zyxwvutsrqponmlkjihg:secret@aws-0-eu-west-1.pooler.supabase.com/postgres", False),
    (STORAGE, "postgresql+asyncpg://postgres@127.0.0.1:54999/retention", False),
    (STORAGE, f"postgresql+asyncpg://postgres:{REF}@127.0.0.1/{REF}", False),
    ("http://127.0.0.1:54321", f"postgresql+asyncpg://postgres.{REF}:x@aws.pooler.supabase.com/postgres", False),
    ("https://files.example.com", f"postgresql+asyncpg://postgres.{REF}:x@aws.pooler.supabase.com/postgres", False),
    ("", "", False), (None, None, False), (STORAGE, "not an address", False),
], ids=["pooler", "direct", "both local", "two projects", "local database", "only in the password and the name",
        "local storage", "own domain", "empty", "none", "unreadable"])
def test_nothing_is_deleted_unless_storage_and_database_are_one_project(storage, database, together):
    assert storage_project._belong_together(storage, database) is together


def test_another_project_is_logged_once_and_without_an_address(caplog, monkeypatch):
    monkeypatch.setattr(storage_project, "_reported", False)
    monkeypatch.setattr(settings, "SUPABASE_URL", STORAGE)
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://someone:secret@db.example.com/postgres")
    assert not storage_project.same_project() and not storage_project.same_project()
    (record,) = [r for r in caplog.records if r.name == storage_project.__name__]
    assert record.levelname == "ERROR"
    assert not any(word in caplog.text for word in (REF, "secret", "someone", "example.com"))


@pytest.mark.parametrize("change", [None, "switch", "date", "too early", "storage", "project"])
def test_every_brake_alone_stops_the_rule(monkeypatch, change):
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", change != "switch")
    monkeypatch.setattr(settings, "VIDEO_RETENTION_STARTS_AT", "" if change == "date" else "2027-01-31")
    monkeypatch.setattr(retention.supabase_storage, "storage_configured", lambda: change != "storage")
    monkeypatch.setattr(retention.storage_project, "same_project", lambda: change != "project")
    now = datetime(2027, 1, 31, 23, 59, tzinfo=timezone.utc) if change == "too early" else NOW
    assert retention.rule_active(now) is (change is None)


@pytest.mark.asyncio
async def test_a_file_that_is_missing_already_counts_as_deleted(monkeypatch):
    """Otherwise a video marked by a run that stopped would be tried again for ever."""
    answers = iter([404, 400, 500])

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def request(self, *_, **__):
            status = next(answers)
            body = {"statusCode": "404", "error": "not_found", "message": "Object not found"} if status == 400 else {}
            return httpx.Response(status, json=body, request=httpx.Request("DELETE", STORAGE))

        delete = request

    monkeypatch.setattr(settings, "SUPABASE_URL", STORAGE)
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "not-a-key")
    monkeypatch.setattr(supabase_storage.httpx, "AsyncClient", lambda *_, **__: _Client())
    assert await supabase_storage.remove_object("campaign-videos", "a/b.mp4") is True
    assert await supabase_storage.remove_object("campaign-videos", "a/b.mp4") is True
    assert await supabase_storage.remove_object("campaign-videos", "a/b.mp4") is False


# ── The preview script ───────────────────────────────────────────────────────


def test_a_name_with_control_characters_stays_on_its_line():
    from scripts.video_retention_preview import WHY_KEPT, plain

    assert plain("a\x1b[2Jb\r\nc.mp4") == "a?[2Jb??c.mp4"
    assert plain("Café 映画.mp4") == "Café 映画.mp4"
    kept = {getattr(retention, name) for name in dir(retention) if name.isupper() and isinstance(getattr(retention, name), str)}
    reasons = kept & {"never_posted", "post_pending", "post_failed", "no_post_time", "publish_open", "result_unknown",
                      "sent_unclear", "file_unclear", "file_shared"}
    assert reasons == set(WHY_KEPT)
