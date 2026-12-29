"""Story 36-9 on a real Postgres database (opt-in, see ``test_campaign_posts_postgres``).

The sweep that deletes posted videos, and what happens when a customer changes
the Campaign at the same moment. The requests are the real routes, each with
its own session. Storage is a set of names in memory; nothing is ever sent.
"""
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.security import encrypt_credential
from app.db.connection import get_session
from app.db.repositories.campaigns import delete_campaign_children
from app.db.repositories.clients import delete_client_rows
from app.db.repositories.models import (
    Campaign, CampaignPost, Client, Clip, Job, MediaItem, PlatformConnection, SourceRecording, Subscription, User,
    utcnow,
)
from app.db.repositories import campaign_posts as leg_repo
from app.services import publishing as publish_service, video_assets, video_leftovers, video_retention as retention
from app.services.account_export import export_account
from app.services.clipping import clip_export
from app.services.video_removed import MEDIA_VIDEO_REMOVED, VIDEO_REMOVED_MESSAGE
from tests.db.account_seed import _postgres_engine
from tests.db.test_campaign_posts_postgres import needs_postgres
from tests.mcp.real_app import router

pytestmark = needs_postgres

DAY = timedelta(days=1)
#: Long ago a run noted that nothing needs the video. Most tests are about videos whose time has come.
LONG_DONE = "2026-01-02T00:00:00+00:00"
META = {
    "status": "ready", "storage_bucket": "campaign-videos", "byte_size": 1000, "duration_seconds": 12.0,
    "width": 1080, "height": 1920, "container": "mp4", "video_codec": "h264", "audio_codec": "aac",
    "frame_rate": 30.0, "rotation": 0, "has_audio": True, "filename": "launch.mp4", "mime_type": "video/mp4",
}


class Storage:
    """The names of the files that are stored."""

    def __init__(self):
        self.files, self.refuse, self.on_remove = set(), set(), None

    async def remove(self, bucket, path):
        assert bucket == "campaign-videos"
        if self.on_remove:
            self.on_remove()
        if path in self.refuse:
            return False
        self.files.discard(path)
        return True

    async def delete_file(self, bucket, path):
        assert await self.remove(bucket, path), "storage refused"


@pytest_asyncio.fixture
async def world(monkeypatch):
    engine = _postgres_engine()
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"retention-{uuid.uuid4()}@example.com")
    brand = Client(user_id=user.id, name="Retention test")
    user_id, client_id, now, storage = user.id, brand.id, utcnow(), Storage()

    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", True)
    monkeypatch.setattr(settings, "VIDEO_RETENTION_DAYS", 7)
    monkeypatch.setattr(retention, "starts_at", lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(retention.supabase_storage, "storage_configured", lambda: True)
    monkeypatch.setattr(retention.supabase_storage, "remove_object", storage.remove)
    monkeypatch.setattr(clip_export.supabase_storage, "delete_file", storage.delete_file)
    monkeypatch.setattr(retention.storage_project, "same_project", lambda: True)
    errors, sentry = [], MagicMock()
    sentry.capture_exception = errors.append
    monkeypatch.setattr(retention, "sentry_sdk", sentry)

    # The sweep sees only the rows of this test.
    scan, files_to_delete = retention.scan_videos, retention._files_to_delete
    mine = set()

    async def _scan(*args):
        async for video in scan(*args):
            if video.campaign_id in mine:
                yield video

    async def _files(db):
        return [pair for pair in await files_to_delete(db) if pair[0] in mine]

    monkeypatch.setattr(retention, "scan_videos", _scan)
    monkeypatch.setattr(retention, "_files_to_delete", _files)

    async def add(row):
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def campaign(**fields):
        made = await add(Campaign(client_id=client_id, **{"brain_dump": "notes", "status": "published", **fields}))
        mine.add(made)
        return made

    async def video(campaign_id, **meta):
        item_id = uuid.uuid4()
        path = f"{campaign_id}/{item_id}.mp4"
        storage.files.add(path)
        return await add(MediaItem(
            id=item_id, campaign_id=campaign_id, client_id=client_id, media_type="video", position=0,
            url=f"https://store.example.com/{path}",
            meta={k: v for k, v in {
                **META, "storage_path": path, "done_since": LONG_DONE,
                "done_seen": datetime.now(timezone.utc).isoformat() if meta.get("done_since", LONG_DONE) else None, **meta,
            }.items() if v is not None},
        ))

    async def post(campaign_id, platform, videos, days=None, **fields):
        fields.setdefault("status", "pending" if days is None else "published")
        fields.setdefault("post_format", "reel" if platform == "instagram" else "video")
        return await add(CampaignPost(
            campaign_id=campaign_id, client_id=client_id, platform=platform, media_refs=[str(v) for v in videos],
            published_at=None if days is None else now - timedelta(days=days), **fields,
        ))

    async def posted(days=(8, 8), done_since=LONG_DONE, **fields):
        """A Campaign whose video went to Instagram and LinkedIn that many days ago."""
        made = await campaign(**fields)
        item = await video(made, done_since=done_since)
        for platform, age in zip(("instagram", "linkedin"), days):
            await post(made, platform, [item], age)
        return made, item

    async def get(model, row_id):
        async with sessions() as s:
            return (await s.execute(sa.select(model).where(model.id == row_id))).scalar_one_or_none()

    async def change(model, row_id, **values):
        async with sessions() as s:
            await s.execute(sa.update(model).where(model.id == row_id).values(**values))
            await s.commit()

    async def recording():
        return await add(SourceRecording(
            client_id=client_id, user_id=user_id, file_name="talk.mp4", byte_size=5000,
            duration_seconds=60, width=1920, height=1080, container="mp4", has_audio=True, fingerprint="f", status="ready",
        ))

    async def clip(recording_id, campaign_id, video_id, finished_at):
        """A clip with a finished export. Returns its id and the path of the export."""
        row = Clip(
            recording_id=recording_id, client_id=client_id, user_id=user_id, start_seconds=1, end_seconds=9,
            title="Clip", export_state="exported", video_media_item_id=video_id, campaign_id=campaign_id if video_id else None,
        )
        path = clip_export.export_object_path(row, uuid.uuid4())
        row.export = {"id": "e", "storage_path": path, "url": "https://x/y", "finished_at": finished_at.isoformat()}
        storage.files.add(path)
        return await add(row), path

    async def sweep(at=None, hourly=True):
        """One run. ``hourly``: the run an hour before it saw the notes that are there, too."""
        async with sessions() as s:
            if hourly:
                seen = {"done_seen": ((at or datetime.now(timezone.utc)) - timedelta(hours=1)).isoformat()}
                free = sa.select(MediaItem.id).where(MediaItem.campaign_id.in_(mine), MediaItem.meta.has_key("done_since"))
                await s.execute(
                    sa.update(MediaItem)
                    .where(MediaItem.id.in_(free.with_for_update(skip_locked=True, key_share=True)))
                    .values(meta=MediaItem.meta.op("||")(sa.cast(seen, MediaItem.meta.type)))
                    .execution_options(synchronize_session=False))
                await s.commit()
            return await retention.sweep_posted_videos(s, at)

    async def state(item):
        """``ready`` or ``removed``, and whether the file is still stored."""
        row = await get(MediaItem, item)
        return row.meta["status"], any(str(item) in path for path in storage.files)

    try:
        async with sessions() as s:
            s.add(user)
            await s.flush()
            s.add(brand)
            s.add(Subscription(
                user_id=user_id, plan_tier="growth", status="active",
                billing_cycle_start=now - 10 * DAY, billing_cycle_end=now + 20 * DAY,
            ))
            await s.flush()
            for platform in ("instagram", "linkedin", "x"):
                s.add(PlatformConnection(client_id=client_id, platform=platform, encrypted_credentials=encrypt_credential("{}")))
            await s.commit()
        yield SimpleNamespace(
            sessions=sessions, storage=storage, user_id=user_id, client_id=client_id, now=now, errors=errors, add=add,
            campaign=campaign, video=video, post=post, posted=posted, get=get, change=change, sweep=sweep, state=state,
            sentry=sentry, recording=recording, clip=clip, at=now.replace(tzinfo=timezone.utc),
        )
    finally:
        try:
            async with sessions() as s:
                await delete_client_rows(s, [client_id])
                for model in (Job, Subscription):
                    await s.execute(sa.delete(model).where(model.user_id == user_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


KEPT, DELETED = ("ready", True), ("removed", False)


# ── The sweep ────────────────────────────────────────────────────────────────


async def test_posted_everywhere_the_video_is_marked_and_its_file_deleted(world):
    _, item = await world.posted(days=(12, 8))
    report = await world.sweep()
    assert (report.removed, report.removed_bytes, report.files_deleted, report.failed) == (1, 1000, 1, 0)
    assert await world.state(item) == DELETED
    row = await world.get(MediaItem, item)
    assert row.url == "" and row.meta["removed_at"] and row.meta["file_deleted_at"]
    assert not {"storage_path", "done_since", "done_seen", "done_days"} & set(row.meta)
    assert (row.meta["width"], row.meta["filename"]) == (1080, "launch.mp4")
    # The next run finds nothing left to do.
    report = await world.sweep()
    assert (report.removed, report.files_deleted, dict(report.counts)) == (0, 0, {})


async def test_posted_eight_and_three_days_ago_stays_four_more_days(world):
    _, item = await world.posted(days=(8, 3))
    now = world.now.replace(tzinfo=timezone.utc)
    await world.sweep(now + timedelta(days=3, hours=23))
    assert await world.state(item) == KEPT
    await world.sweep(now + timedelta(days=4, minutes=1))
    assert await world.state(item) == DELETED


async def test_what_keeps_a_video_is_counted_with_its_size(world):
    made, item = await world.posted(days=(30, 30))
    waiting = await world.post(made, "x", [item])
    failed, _ = await world.posted(days=(30,))
    await world.post(failed, "x", [], status="failed")  # holds no video, so it does not count
    timeless, _ = await world.posted(days=(30, 30))
    async with world.sessions() as s:
        await s.execute(sa.update(CampaignPost).where(
            CampaignPost.campaign_id.in_([timeless]), CampaignPost.platform == "linkedin").values(published_at=None))
        await s.commit()
    unused = await world.video(await world.campaign(status="approved"))
    report = await world.sweep()
    assert dict(report.counts) == {"post_pending": 1, "due": 1, "no_post_time": 1, "never_posted": 1}
    assert report.bytes["post_pending"] == 1000 and report.removed == 1
    assert await world.state(item) == KEPT and await world.state(unused) == KEPT
    # A failed post keeps it too. A platform taken out of the Campaign does not.
    await world.change(CampaignPost, waiting, status="failed")
    assert (await world.sweep()).counts["post_failed"] == 1
    await world.change(Campaign, made, excluded_platforms=["x"])
    assert (await world.sweep()).counts["done"] == 1  # its 7 days begin now
    await world.sweep(world.at + 8 * DAY)
    assert await world.state(item) == DELETED


@pytest.mark.parametrize("job_type, status, kept", [
    ("publish", "pending", True), ("publish", "in_progress", True), ("scheduled_publish", "scheduled", True),
    ("publish", "complete", False), ("scheduled_publish", "failed", False), ("generation", "in_progress", False),
])
async def test_an_open_or_waiting_publish_keeps_the_video(world, job_type, status, kept):
    made, item = await world.posted()
    # Several runs of one Campaign (Story 36-6): the last one is done, another one still waits.
    await world.add(Job(job_type="scheduled_publish", status="complete", campaign_id=made))
    await world.add(Job(job_type=job_type, status=status, campaign_id=made))
    await world.sweep()
    assert await world.state(item) == (KEPT if kept else DELETED)


async def test_only_counts_when_switched_off_or_before_the_release_or_without_storage(world, monkeypatch, caplog):
    _, item = await world.posted(days=(300, 300))
    caplog.set_level("INFO", logger=retention.__name__)

    async def only_counts(says):
        caplog.clear()
        report = await world.sweep()
        assert (report.active, report.removed, sum(report.counts.values()), sum(report.bytes.values())) == (False, 0, 1, 1000)
        assert await world.state(item) == KEPT
        assert "counting only" in caplog.text and says in caplog.text and "(1000 bytes)" in caplog.text

    with monkeypatch.context() as m:
        m.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
        await only_counts("switched off")
    with monkeypatch.context() as m:
        m.setattr(retention, "starts_at", lambda: None)
        await only_counts("no start date")
    with monkeypatch.context() as m:
        m.setattr(retention.supabase_storage, "storage_configured", lambda: False)
        await only_counts("no storage")
    with monkeypatch.context() as m:
        m.setattr(retention.storage_project, "same_project", lambda: False)
        await only_counts("the storage is not this database's")


async def test_nothing_is_deleted_in_the_seven_days_after_the_release(world, monkeypatch):
    _, item = await world.posted(days=(300, 300))
    start = retention.parse_start("2027-01-31")
    monkeypatch.setattr(retention, "starts_at", lambda: start)
    report = await world.sweep(start + timedelta(days=6, hours=23))
    assert report.active and dict(report.counts) == {"waiting": 1} and report.bytes["waiting"] == 1000
    assert await world.state(item) == KEPT
    await world.sweep(start + timedelta(days=7))
    assert await world.state(item) == DELETED


async def test_a_file_that_storage_does_not_delete_is_tried_again(world):
    made, item = await world.posted()
    path = f"{made}/{item}.mp4"
    world.storage.refuse.add(path)
    for _ in range(2):
        report = await world.sweep()
        assert report.files_left == 1
        assert await world.state(item) == ("removed", True)
        assert (await world.get(MediaItem, item)).meta["storage_path"] == path
    world.storage.refuse.clear()
    assert (await world.sweep()).files_deleted == 1
    assert await world.state(item) == DELETED


@pytest.mark.parametrize("moment", ["before the file is deleted", "after the file is deleted"])
async def test_a_process_that_stops_between_marking_and_deleting_is_picked_up(world, monkeypatch, moment):
    _, item = await world.posted()

    def stop():
        raise asyncio.CancelledError

    if moment.startswith("before"):
        world.storage.on_remove = stop
    else:
        remove = world.storage.remove

        async def removed_then_stopped(bucket, path):
            await remove(bucket, path)
            stop()
        monkeypatch.setattr(retention.supabase_storage, "remove_object", removed_then_stopped)
    with pytest.raises(asyncio.CancelledError):
        await world.sweep()
    # Marked for good: no post can use it, and the row still says which file to delete.
    row = await world.get(MediaItem, item)
    assert row.meta["status"] == "removed" and row.meta["storage_path"] and row.url == ""
    world.storage.on_remove = None
    monkeypatch.setattr(retention.supabase_storage, "remove_object", world.storage.remove)
    await world.sweep()
    assert await world.state(item) == DELETED
    assert "storage_path" not in (await world.get(MediaItem, item)).meta


async def test_twenty_videos_a_run_the_oldest_first_and_one_failure_does_not_stop_the_others(world, monkeypatch):
    items = [(await world.posted(days=(60 - n, 60 - n)))[1] for n in range(23)]
    mark = retention.mark_removed

    async def fails_for_the_first(db, campaign_id, item_id, *args):
        if item_id == items[0]:
            await db.execute(sa.text("SELECT broken"))
        return await mark(db, campaign_id, item_id, *args)

    monkeypatch.setattr(retention, "mark_removed", fails_for_the_first)
    report = await world.sweep()
    assert (report.removed, report.files_deleted, report.failed, len(world.errors)) == (20, 20, 1, 1)
    assert [await world.state(i) for i in items] == [KEPT] + [DELETED] * 20 + [KEPT] * 2
    assert (await world.sweep()).removed == 2


async def test_a_file_that_two_rows_name_is_kept(world):
    made, item = await world.posted()
    await world.video(made, storage_path=f"{made}/{item}.mp4", status="pending")
    report = await world.sweep()
    assert (report.removed, dict(report.counts)) == (0, {"file_shared": 1})  # a reason of its own, no try used up
    assert await world.state(item) == KEPT


async def test_images_and_covers_are_never_touched(world):
    made, item = await world.posted()
    cover = await world.add(MediaItem(
        campaign_id=made, client_id=world.client_id, media_type="image", position=1, url="https://store.example.com/c.jpg",
        meta={"status": "ready", "storage_path": "images/c.jpg"},
    ))
    await world.sweep()
    assert await world.state(item) == DELETED
    assert (await world.get(MediaItem, cover)).url == "https://store.example.com/c.jpg"


# ── The clip it was made from ────────────────────────────────────────────────


async def test_the_clip_export_goes_with_the_video_and_the_other_clips_stay(world):
    made, item = await world.posted()
    recording = await world.recording()
    copied = (await world.get(MediaItem, item)).created_at.replace(tzinfo=timezone.utc)
    source, source_path = await world.clip(recording, made, item, copied - timedelta(minutes=1))
    newer, newer_path = await world.clip(recording, made, item, copied + timedelta(minutes=1))
    other, other_path = await world.clip(recording, made, None, copied - timedelta(minutes=1))

    world.storage.refuse.add(source_path)
    for tries in range(2):
        await world.sweep()
        async with world.sessions() as s:
            await clip_export.sweep_clip_exports(s)
        row = await world.get(Clip, source)
        assert row.export_state is None and "url" not in row.export
        assert (source_path in world.storage.files) is (tries == 0)
        world.storage.refuse.clear()
    assert (await world.get(Clip, source)).campaign_id == made
    assert {newer_path, other_path} <= world.storage.files
    assert [(await world.get(Clip, c)).export_state for c in (newer, other)] == ["exported", "exported"]
    assert (await world.get(SourceRecording, recording)).status == "ready"


# ── At the same moment ───────────────────────────────────────────────────────


class Gate:
    """Stops whoever arrives until the test opens it. At the end it opens by itself: a race that fails never hangs."""

    def __init__(self):
        self.arrived, self.open, self.tasks = asyncio.Event(), asyncio.Event(), []

    async def wait(self):
        self.arrived.set()
        await self.open.wait()

    def start(self, coroutine):
        self.tasks.append(asyncio.create_task(coroutine))
        return self.tasks[-1]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.open.set()
        if self.tasks:
            _, stuck = await asyncio.wait(self.tasks, timeout=15)
            for task in stuck:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)


@pytest_asyncio.fixture
async def http(world, monkeypatch):
    """The real routes. ``http.gate``, when set, stops a request right before its first commit, with its locks held."""
    publishing = router("publishing")
    monkeypatch.setattr(publishing, "run_publish", AsyncMock())
    state = SimpleNamespace(gate=None)

    async def _session():
        async with world.sessions() as s:
            if state.gate:
                gate, commit = state.gate, s.commit

                async def stopped_commit():
                    await s.flush()
                    await gate.wait()
                    await commit()
                s.commit = stopped_commit
            yield s

    app = FastAPI()
    for name in ("campaigns", "campaign_media", "campaign_destinations", "publishing"):
        app.include_router(router(name).router)
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(world.user_id)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, state=state)


def _choose(made, item):
    return "PUT", f"/campaigns/{made}/post-formats/linkedin/media", {"items": [{"media_item_id": str(item)}]}


def _take(included):
    return lambda made, item: ("PUT", f"/campaigns/{made}/post-formats/linkedin/inclusion", {"included": included})


def _switch(made, item):
    return "PATCH", f"/campaigns/{made}/post-formats/linkedin", {"post_format": "video"}


def _publish(made, item):
    return "POST", f"/campaigns/{made}/publish", {"platforms": ["x"], "with_blog": False}


#: The request, the state of the LinkedIn post before it, and the platforms that are out.
REQUESTS = {
    "choosing the video for a new post": (_choose, {"videos": False}, []),
    "switching the format to a video": (_switch, {"post_format": "feed"}, []),
    "taking a platform in": (_take(True), {}, ["linkedin"]),
    "publishing another post": (_publish, {"status": "published"}, []),
}


async def _at_stake(world, request):
    """A Campaign posted to Instagram 30 days ago, with a LinkedIn post as the request needs it."""
    _, linkedin, excluded = REQUESTS[request]
    publishing = linkedin.get("status") == "published"
    made = await world.campaign(status="published" if publishing else "partially_published", excluded_platforms=excluded, x_post="Hello")
    item = await world.video(made)
    await world.post(made, "instagram", [item], 30)
    uses = linkedin.get("videos", True)
    fields = {k: v for k, v in linkedin.items() if k != "videos"}
    await world.post(made, "linkedin", [item] if uses else [], 30 if publishing else None, **fields)
    if publishing:
        await world.post(made, "x", [], post_format="feed", content={"text": "Hello"})
    return made, item


async def _send(http, request, made, item):
    method, path, body = REQUESTS[request][0](made, item)
    return await http.client.request(method, path, json=body)


@pytest.mark.parametrize("request_name", list(REQUESTS))
async def test_the_request_comes_first_so_the_video_stays(world, http, request_name, monkeypatch):
    made, item = await _at_stake(world, request_name)
    # The sweep looked just before the request changed anything, and found the video due.
    async def due(*_):
        yield retention.ScannedVideo(item, made, 1000, retention.Verdict(retention.DUE, datetime.now(timezone.utc)))
    monkeypatch.setattr(retention, "scan_videos", due)
    async with Gate() as gate:
        http.state.gate = gate
        asked = gate.start(_send(http, request_name, made, item))
        await asyncio.wait_for(gate.arrived.wait(), 10)
        swept = gate.start(world.sweep())
        await asyncio.sleep(0.3)
        assert await world.state(item) == KEPT
    answer, report = asked.result(), swept.result()
    assert answer.status_code < 300, answer.text
    assert (report.removed, report.failed) == (0, 0)
    assert await world.state(item) == KEPT
    # And the next run, which sees the change, keeps it as well.
    http.state.gate = None
    assert (await world.sweep()).removed == 0
    assert await world.state(item) == KEPT


def _stop_the_sweep_with_its_locks(gate, monkeypatch):
    shared = retention._file_is_shared

    async def stopped(db, row):
        if not gate.open.is_set():
            await gate.wait()
        return await shared(db, row)

    monkeypatch.setattr(retention, "_file_is_shared", stopped)


@pytest.mark.parametrize("request_name", list(REQUESTS))
async def test_the_sweep_comes_first_so_the_request_waits_and_no_post_gets_the_video(world, http, request_name, monkeypatch):
    made, item = await _at_stake(world, request_name)
    if request_name == "switching the format to a video":
        # As a text post it still holds the video back; only taken out it does not.
        await world.change(Campaign, made, excluded_platforms=["linkedin"])
    async with Gate() as gate:
        _stop_the_sweep_with_its_locks(gate, monkeypatch)
        swept = gate.start(world.sweep())
        await asyncio.wait_for(gate.arrived.wait(), 10)
        asked = gate.start(_send(http, request_name, made, item))
        await asyncio.sleep(0.5)
        assert not asked.done(), "the request did not wait for the sweep"
    answer, report = asked.result(), swept.result()
    assert report.removed == 1 and await world.state(item) == DELETED
    if request_name == "choosing the video for a new post":
        assert answer.status_code == 422
        assert answer.json()["detail"]["error"] == {
            "code": MEDIA_VIDEO_REMOVED, "message": VIDEO_REMOVED_MESSAGE, "detail": {}}
        return
    assert answer.status_code < 300, answer.text
    if request_name != "publishing another post":
        # The post is back and still points at the deleted video: it cannot be published.
        await world.change(Campaign, made, excluded_platforms=[], status="approved")
        refused = await http.client.post(f"/campaigns/{made}/publish", json={"platforms": ["linkedin"]})
        assert refused.status_code == 422
        assert refused.json()["detail"]["error"]["code"] == MEDIA_VIDEO_REMOVED
        assert refused.json()["detail"]["error"]["message"] == VIDEO_REMOVED_MESSAGE


async def test_taking_out_the_last_platform_that_waits_lets_the_next_run_delete(world, http):
    made, item = await _at_stake(world, "switching the format to a video")
    method, path, body = _take(False)(made, item)
    async with Gate() as gate:
        http.state.gate = gate
        asked = gate.start(http.client.request(method, path, json=body))
        await asyncio.wait_for(gate.arrived.wait(), 10)
        assert (await world.sweep()).removed == 0  # not committed yet, so the post still counts
    assert asked.result().status_code == 200
    report = await world.sweep()
    assert (report.removed, report.noted) == (0, 1)  # its 7 days begin now, however old the post is
    assert (await world.sweep(world.at + 8 * DAY)).removed == 1


async def test_two_runs_at_once_delete_each_video_once(world):
    items = [(await world.posted())[1] for _ in range(6)]
    reports = await asyncio.wait_for(asyncio.gather(world.sweep(), world.sweep()), 30)
    assert sum(r.failed for r in reports) == 0
    assert sum(r.removed + r.busy for r in reports) >= 6 and sum(r.removed for r in reports) <= 6
    await world.sweep()
    assert [await world.state(i) for i in items] == [DELETED] * 6


async def test_a_campaign_somebody_holds_is_left_for_the_next_run(world, monkeypatch):
    held, item = await world.posted(days=(20, 20))
    _, free = await world.posted(days=(10, 10))
    monkeypatch.setattr(retention, "MEDIA_LOCK_TIMEOUT", "200ms")
    async with world.sessions() as s:
        await video_assets.lock_campaign_media(s, held)
        report = await world.sweep()
        assert (report.removed, report.busy, report.failed, world.errors) == (1, 1, 0, [])
    assert await world.state(item) == KEPT and await world.state(free) == DELETED
    assert (await world.sweep()).removed == 1


@pytest.mark.parametrize("model", [CampaignPost, Campaign, MediaItem], ids=["a post", "the Campaign", "the video"])
async def test_a_row_somebody_holds_makes_the_sweep_leave_the_video(world, model):
    """Also when that code does not take the lock on the Campaign's media."""
    made, item = await world.posted()
    mine = {CampaignPost: CampaignPost.campaign_id == made, Campaign: Campaign.id == made, MediaItem: MediaItem.id == item}
    async with world.sessions() as s:
        await s.execute(sa.select(model).where(mine[model]).with_for_update())
        report = await asyncio.wait_for(world.sweep(), 20)
        assert (report.removed, report.busy, report.failed) == (0, 1, 0)
    assert await world.state(item) == KEPT


@pytest.mark.parametrize("request_name", ["choosing the video for a new post", "switching the format to a video"])
async def test_every_change_of_a_posts_media_waits_for_the_lock_the_sweep_takes(world, http, request_name):
    made, item = await _at_stake(world, request_name)
    async with Gate() as gate:
        async with world.sessions() as s:
            await video_assets.lock_campaign_media(s, made)
            asked = gate.start(_send(http, request_name, made, item))
            await asyncio.sleep(0.5)
            assert not asked.done(), "the request did not wait"
    assert asked.result().status_code < 300, asked.result().text


@pytest.mark.parametrize("moment", ["before the mark", "before the file"])
async def test_a_campaign_deleted_meanwhile_is_no_trouble(world, monkeypatch, moment):
    made, item = await world.posted()
    _, other = await world.posted()
    name = "mark_removed" if moment == "before the mark" else "delete_marked_file"
    then, deleted = getattr(retention, name), []

    async def the_campaign_goes_first(db, campaign_id, item_id, *args):
        if item_id == item and not deleted:
            async with world.sessions() as s:
                await delete_campaign_children(s, [made])
                await s.execute(sa.delete(Campaign).where(Campaign.id == made))
                await s.commit()
            deleted.append(made)
        return await then(db, campaign_id, item_id, *args)

    monkeypatch.setattr(retention, name, the_campaign_goes_first)
    report = await world.sweep()
    assert deleted == [made] and await world.get(Campaign, made) is None and await world.get(MediaItem, item) is None
    assert (report.failed, world.errors) == (0, [])
    assert await world.state(other) == DELETED


# ── After the deletion ───────────────────────────────────────────────────────


async def test_a_retry_of_a_post_whose_video_is_gone_is_refused_before_anything_changes(world, http):
    made, item = await _at_stake(world, "taking a platform in")
    await world.sweep()
    job = await world.add(Job(job_type="publish", status="failed", campaign_id=made, error_details='{"linkedin": "it failed"}'))
    await world.change(Campaign, made, excluded_platforms=[])
    for again in (False, True):
        answer = await http.client.post(
            f"/campaigns/{made}/publish/retry", json={"platform": "linkedin", "post_again_anyway": again})
        assert answer.status_code == 422, answer.text
        assert answer.json()["detail"]["error"]["code"] == MEDIA_VIDEO_REMOVED
    row = await world.get(Job, job)
    assert (row.status, row.attempt_count or 0) == ("failed", 0)


async def test_the_export_and_the_list_show_the_deleted_video_without_an_address(world):
    made, item = await world.posted()
    await world.sweep()
    async with world.sessions() as s:
        export = await export_account(s, world.user_id)
        (row,) = await video_assets.list_video_items(s, made)
    text = str(export)
    (listed,) = [m for c in export["clients"] for g in c["campaigns"] for m in g["media_items"]]
    assert (listed["id"], listed["status"], listed["url"]) == (str(item), "removed", None)
    assert listed["removed_at"] and "store.example.com" not in text
    assert video_assets.video_asset_payload(row, [])["url"] is None


async def test_the_other_sweeps_leave_the_row_of_a_deleted_video(world):
    _, item = await world.posted()
    await world.sweep()
    await world.change(MediaItem, item, created_at=datetime(2020, 1, 1))
    async with world.sessions() as s:
        await video_assets.sweep_expired_video_uploads(s)
    assert (await world.get(MediaItem, item)).meta["status"] == "removed"


async def test_the_seven_day_scan_reads_every_page(world, monkeypatch):
    monkeypatch.setattr(retention, "SCAN_PAGE", 2)
    made = await world.campaign()
    for _ in range(5):
        await world.video(made)
    assert (await world.sweep()).counts["never_posted"] == 5


# ── The preview for the release ──────────────────────────────────────────────


async def test_the_preview_says_what_would_go_and_changes_nothing(world, monkeypatch):
    from scripts import video_retention_preview as script

    made, item = await world.posted(days=(300, 299), done_since=None)
    await world.video(await world.campaign(status="approved"))
    now, refused = world.at, []

    async def leftovers(db, *_, **__):
        # Storage is asked between two transactions. The second one cannot write either.
        await db.rollback()
        with pytest.raises(sa.exc.DBAPIError, match="read-only transaction") as error:
            await db.execute(sa.delete(MediaItem).where(MediaItem.id == item))
        refused.append(error)
        await db.rollback()
        return video_leftovers.Leftovers(folders=4, known_folders=4, looked_into=4, files=[("a/b.mp4", 2_000_000)])

    monkeypatch.setattr(script.video_leftovers, "find_leftovers", leftovers)
    async with world.sessions() as s:
        text = "\n".join(await script.preview(s, now, now + timedelta(days=1), show=5))
        real = "\n".join(await script.preview(s, now))
        monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
        monkeypatch.setattr(settings, "VIDEO_RETENTION_DAYS", 30)
        off = "\n".join(await script.preview(s, now))
        # Afterwards the session is as it was.
        await s.execute(sa.update(MediaItem).where(MediaItem.id == item).values(position=0))
        await s.rollback()
    assert len(refused) == 3
    assert "The rule is ON" in text and "The rule is OFF now (switched off): nothing is deleted." in off
    assert "A video goes 7 days after" in text and "A video goes 30 days after" in off
    assert "0 of them have their date already, 1 get it with the next run." in real
    assert "no video names, older than 7 days: 1, 2.0 MB, in 4 of 4 Campaign folders" in text
    assert "Would be deleted: 1 videos, 0.0 MB." in text
    assert f"campaign={made} video={item}" in text and "Retention test: launch.mp4" in text
    assert f"{(now + timedelta(days=8)):%Y-%m-%d %H:%M}  last posted {(now - timedelta(days=299)):%Y-%m-%d}" in text
    assert "Would stay: 1 videos" in text and "never posted: 1" in text
    assert await world.state(item) == KEPT


# ── When the 7 days start ────────────────────────────────────────────────────


async def _done_since(world, item):
    return (await world.get(MediaItem, item)).meta.get("done_since")


async def test_an_old_post_still_gets_seven_full_days_from_the_first_run_that_sees_it(world):
    made, item = await world.posted(days=(300, 300), done_since=None)
    before, row = datetime.now(timezone.utc), await world.get(Campaign, made)
    report = await world.sweep()
    assert (report.noted, report.removed, dict(report.counts)) == (1, 0, {"done": 1})
    since = datetime.fromisoformat(await _done_since(world, item))
    assert before <= since <= datetime.now(timezone.utc)
    assert (await world.sweep(since + 7 * DAY - timedelta(minutes=1))).counts["waiting"] == 1
    assert await world.state(item) == KEPT
    # The note is no edit of the Campaign.
    after = await world.get(Campaign, made)
    assert (after.updated_at, after.status) == (row.updated_at, row.status)
    await world.sweep(since + 7 * DAY)
    assert await world.state(item) == DELETED


async def test_a_run_whose_clock_is_behind_never_notes_a_moment_that_has_passed(world):
    _, item = await world.posted(done_since=None)
    before = datetime.now(timezone.utc)
    await world.sweep(world.at - timedelta(hours=1))
    assert datetime.fromisoformat(await _done_since(world, item)) >= before


async def test_a_platform_taken_out_for_a_moment_starts_the_days_again(world):
    made, item = await world.posted(days=(30, 30))
    waiting = await world.post(made, "x", [item])
    assert (await world.sweep()).counts["post_pending"] == 1
    assert await _done_since(world, item) is None  # needed again, so the old note is gone
    await world.change(Campaign, made, excluded_platforms=["x"])
    await world.sweep()
    first = await _done_since(world, item)
    await world.change(Campaign, made, excluded_platforms=[])
    await world.sweep(world.at + 8 * DAY)
    assert await world.state(item) == KEPT and await _done_since(world, item) is None
    await world.change(CampaignPost, waiting, status="published", published_at=world.now - 30 * DAY)
    await world.sweep()
    assert await _done_since(world, item) > first


async def test_switched_off_and_on_again_starts_the_days_again(world, monkeypatch):
    _, item = await world.posted(days=(300, 300))
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
    report = await world.sweep()
    assert (report.active, report.noted) == (False, 0) and await _done_since(world, item) is None
    assert (await world.sweep()).noted == 0 and await _done_since(world, item) is None
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", True)
    await world.sweep()
    assert await world.state(item) == KEPT and await _done_since(world, item)


async def _date(world, made, item, at):
    """The date the page shows at this moment."""
    async with world.sessions() as s:
        return (await retention.deletion_dates(s, await video_assets.list_video_items(s, made), at)).get(item)


async def test_a_need_that_no_run_saw_starts_the_days_again(world):
    """The server was down for nine days. In that time a post had the video, and let it go again."""
    now = datetime.now(timezone.utc)
    made, item = await world.posted(days=(12, 12), done_since=None)
    await world.sweep(now, hourly=False)
    first = await _done_since(world, item)
    assert await _date(world, made, item, now + timedelta(hours=1)) == datetime.fromisoformat(first) + 7 * DAY
    await world.post(made, "x", [item])
    assert await _date(world, made, item, now + 4 * DAY) is None
    await world.change(Campaign, made, excluded_platforms=["x"])
    # Nobody confirmed the old note, so the page does not promise its date, and the next run does not act on it.
    assert await _date(world, made, item, now + 9 * DAY) is None
    back = now + 9 * DAY + timedelta(hours=1)
    report = await world.sweep(back, hourly=False)
    assert (report.removed, report.noted, dict(report.counts)) == (0, 1, {"done": 1})
    assert await world.state(item) == KEPT and await _done_since(world, item) > first
    assert await _date(world, made, item, back) == back + 7 * DAY


async def test_every_run_confirms_the_note_so_the_date_stays_and_the_video_goes(world):
    now = datetime.now(timezone.utc)
    since = (now - 7 * DAY + timedelta(hours=7)).isoformat()
    made, item = await world.posted(days=(30, 30), done_since=since)
    row = await world.get(Campaign, made)
    for hours in (2, 4, 6):
        at = now + timedelta(hours=hours)
        await world.sweep(at, hourly=False)
        assert await world.state(item) == KEPT and await _done_since(world, item) == since
        assert await _date(world, made, item, at) == now + timedelta(hours=7)
    assert (await world.get(Campaign, made)).updated_at == row.updated_at
    await world.sweep(now + timedelta(hours=8), hourly=False)
    assert await world.state(item) == DELETED


async def test_a_video_whose_turn_has_not_come_yet_keeps_its_note(world, monkeypatch):
    """More videos are due than one run deletes, for longer than a note stays fresh."""
    monkeypatch.setattr(retention, "RETENTION_BATCH", 1)
    now = datetime.now(timezone.utc)
    items = [(await world.posted(days=(40 - n, 40 - n)))[1] for n in range(4)]
    for run in range(4):
        assert (await world.sweep(now + run * timedelta(hours=2), hourly=False)).removed == 1
    assert [await world.state(item) for item in items] == [DELETED] * 4


async def test_a_note_that_cannot_be_confirmed_only_gets_older(world):
    now = datetime.now(timezone.utc)
    made, item = await world.posted(days=(30, 30), done_since=(now - 5 * DAY).isoformat())
    before = (await world.get(MediaItem, item)).meta
    async with world.sessions() as s:
        await s.execute(sa.select(MediaItem).where(MediaItem.id == item).with_for_update())
        report = await asyncio.wait_for(world.sweep(now + timedelta(hours=2), hourly=False), 20)
        assert report.failed == 0 and (await world.get(MediaItem, item)).meta == before
        await s.rollback()
    report = await world.sweep(now + timedelta(hours=4), hourly=False)
    assert dict(report.counts) == {"done": 1} and await _done_since(world, item) > before["done_since"]


async def test_a_lower_setting_does_not_bring_a_promised_date_forward(world, monkeypatch):
    now = datetime.now(timezone.utc)
    made, item = await world.posted(days=(40, 40), done_since=None)
    await world.sweep(now)
    since = datetime.fromisoformat(await _done_since(world, item))
    monkeypatch.setattr(settings, "VIDEO_RETENTION_DAYS", 30)  # raised later, so the page shows a later date
    await world.sweep(now + DAY)
    monkeypatch.setattr(settings, "VIDEO_RETENTION_DAYS", 7)
    await world.sweep(now + 10 * DAY)
    assert await world.state(item) == KEPT
    assert await _date(world, made, item, now + 10 * DAY) == since + 30 * DAY
    # Also when the days begin again after an outage.
    report = await world.sweep(now + 12 * DAY, hourly=False)
    assert report.noted == 1 and await _date(world, made, item, now + 12 * DAY) == now + 42 * DAY
    await world.sweep(now + 42 * DAY)
    assert await world.state(item) == DELETED


async def test_an_x_video_that_was_posted_as_text_does_not_stay_for_ever(world):
    made, item = await world.posted(days=(30, 30))
    leg = await world.post(made, "x", [item])
    async with world.sessions() as s:
        await leg_repo.set_post_format(s, campaign_id=made, client_id=world.client_id, platform="x", post_format="feed")
    assert (await world.sweep()).counts["post_pending"] == 1  # not out yet: switched back, it needs the video
    async with world.sessions() as s:
        await leg_repo.open_feed_publish(s, campaign_id=made, client_id=world.client_id, platform="x")
        await leg_repo.close_feed_publish(s, campaign_id=made, platform="x")
    job = await world.add(Job(
        job_type="publish", status="failed", campaign_id=made, completed_at=world.now, error_details=json.dumps({"x": "it failed"})))
    assert (await world.sweep()).counts["post_pending"] == 1
    await world.change(Job, job, status="complete", error_details=json.dumps({"x": "success"}))
    assert (await world.get(CampaignPost, leg)).status == "pending"
    assert (await world.sweep()).noted == 1
    await world.sweep(world.at + 8 * DAY)
    assert await world.state(item) == DELETED


async def test_the_note_leaves_a_change_of_the_video_at_the_same_moment_alone(world, monkeypatch):
    """A row somebody holds is left alone, and only the one key is written."""
    made, item = await world.posted(done_since=None)
    async with world.sessions() as s:
        row = (await s.execute(sa.select(MediaItem).where(MediaItem.id == item).with_for_update())).scalar_one()
        row.meta = {**row.meta, "filename": "renamed.mp4"}
        report = await asyncio.wait_for(world.sweep(), 20)
        assert (report.noted, report.busy, report.failed) == (0, 1, 0)
        await s.commit()
    await world.sweep()
    meta = (await world.get(MediaItem, item)).meta
    assert meta["filename"] == "renamed.mp4" and meta["done_since"]


@pytest.mark.parametrize("since, start, gone", [
    (None, 30, False), (6, 30, False), (8, 6, False), (8, None, False), (8, 8, True),
], ids=["no note", "a young note", "a young start date", "no start date", "both old enough"])
async def test_the_mark_asks_for_the_note_and_the_start_date_again_under_the_locks(world, since, start, gone):
    now = datetime.now(timezone.utc)
    made, item = await world.posted(days=(30, 30), done_since=since and (now - since * DAY).isoformat())
    async with world.sessions() as s:
        size = await retention.mark_removed(s, made, item, now, start and now - start * DAY)
    assert (size is not None) is gone
    assert (await world.state(item))[0] == ("removed" if gone else "ready")


@pytest.mark.parametrize("seen, gone", [(2, True), (4, False), (None, False)], ids=["2 hours ago", "4 hours ago", "never"])
async def test_the_mark_asks_under_the_locks_when_a_run_saw_the_note_last(world, seen, gone):
    now = datetime.now(timezone.utc)
    made, item = await world.posted(days=(30, 30))
    row = await world.get(MediaItem, item)
    await world.change(MediaItem, item, meta={
        **row.meta, "done_seen": seen and (now - timedelta(hours=seen)).isoformat()})
    async with world.sessions() as s:
        # By the clock, also in a run that began four hours ago and stood still.
        size = await retention.mark_removed(s, made, item, now - timedelta(hours=4), now - 30 * DAY)
    assert (size is not None) is gone
    assert (await world.state(item))[0] == ("removed" if gone else "ready")


async def test_the_list_gives_the_date_and_takes_it_back_when_a_post_needs_the_video(world, monkeypatch):
    since = datetime.now(timezone.utc) - DAY
    made, item = await world.posted(days=(3, 2), done_since=since.isoformat())
    fresh = await world.video(made, done_since=None)

    async def dates():
        async with world.sessions() as s:
            items = await video_assets.list_video_items(s, made)
            found = await retention.deletion_dates(s, items)
        assert fresh not in found
        return found.get(item)

    assert await dates() == since + 7 * DAY
    waiting = await world.post(made, "x", [item])
    assert await dates() is None
    await world.change(CampaignPost, waiting, status="published", published_at=world.now)
    assert await dates() == world.at + 7 * DAY  # the last post counts when it is later
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
    assert await dates() is None


async def test_the_api_lists_the_date(world):
    from app.schemas.video_assets import VideoAsset

    since = datetime.now(timezone.utc) - DAY
    made, item = await world.posted(days=(3, 2), done_since=since.isoformat())
    app = FastAPI()
    app.include_router(router("campaign_videos").router)

    async def _session():
        async with world.sessions() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(world.user_id)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        answer = await client.get(f"/campaigns/{made}/videos")
    (listed,) = answer.json()["items"]
    assert VideoAsset(**listed).deletes_at == since + 7 * DAY


# ── Only the video that was really sent ──────────────────────────────────────


async def _unknown_result(world, days=10, **meta):
    """A LinkedIn post whose video was sent, and nobody knows whether it went out."""
    made = await world.campaign(status="failed")
    item = await world.video(made)
    at = world.now - days * DAY
    leg = await world.post(
        made, "linkedin", [item], status="failed", content={"caption": "hi"},
        meta={"publish_attempt": {"step": "li_video_post_x", "started_at": at.replace(tzinfo=timezone.utc).isoformat()}, **meta},
    )
    await world.add(Job(
        job_type="publish", status="failed", campaign_id=made, started_at=at, completed_at=at,
        error_details=json.dumps({"linkedin": "outcome_unknown"}),
    ))
    return made, item, leg


async def test_the_video_cannot_be_swapped_or_removed_while_the_result_is_unknown(world, http):
    made, sent, leg = await _unknown_result(world)
    other = await world.video(made)
    answer = await http.client.put(
        f"/campaigns/{made}/post-formats/linkedin/media", json={"items": [{"media_item_id": str(other)}]})
    assert answer.status_code == 409
    message = answer.json()["detail"]["error"]["message"]
    assert "It is live" in message and "Post again anyway" in message
    async with world.sessions() as s:
        campaign, item = await s.get(Campaign, made), await s.get(MediaItem, sent)
        with pytest.raises(video_assets.VideoUploadRefused) as refused:
            await video_assets.delete_video_asset(s, campaign, item)
    assert refused.value.status == 409
    assert "It is live" in refused.value.message and "Post again anyway" in refused.value.message
    assert (await world.get(CampaignPost, leg)).media_refs == [str(sent)]
    assert await world.state(sent) == KEPT


async def test_a_replacing_upload_leaves_the_post_with_an_unknown_result_alone(world, monkeypatch):
    made, sent, leg = await _unknown_result(world)
    new = await world.video(
        made, status="pending", replaces_id=str(sent), declared_bytes=1000,
        expires_at=(datetime.now(timezone.utc) + DAY).isoformat())
    monkeypatch.setattr(video_assets, "delete_video_object", removed := AsyncMock())
    async with world.sessions() as s:
        await video_assets.confirm_video_upload(s, await s.get(Campaign, made), await s.get(MediaItem, new), facts={**META})
    removed.assert_not_awaited()
    assert (await world.get(CampaignPost, leg)).media_refs == [str(sent)]
    assert await world.state(sent) == KEPT


async def test_a_replacing_upload_takes_over_the_posts_of_a_deleted_video(world):
    made, gone = await world.posted()
    await world.sweep()
    waiting = await world.post(made, "x", [gone], content={"caption": "hi"})
    await world.change(Campaign, made, status="approved")
    async with world.sessions() as s:
        new = await world.video(
            made, status="pending", replaces_id=str(gone), declared_bytes=1000,
            expires_at=(datetime.now(timezone.utc) + DAY).isoformat())
        await video_assets.confirm_video_upload(s, await s.get(Campaign, made), await s.get(MediaItem, new), facts={**META})
    assert (await world.get(CampaignPost, waiting)).media_refs == [str(new)]
    assert (await world.state(gone))[0] == "removed"  # the published posts still show what they were
    assert (await world.get(Campaign, made)).status == "pending_approval"


@pytest.mark.parametrize("record", [True, False], ids=["noted what was sent", "from before the note"])
async def test_a_post_confirmed_by_a_person_only_proves_the_video_that_was_noted(world, http, record):
    made, item, leg = await _unknown_result(world, days=30)
    if record:
        row = await world.get(CampaignPost, leg)
        await world.change(CampaignPost, leg, meta={**row.meta, "sent_media": [str(item)]})
    assert (await world.sweep()).counts["result_unknown"] == 1
    answer = await http.client.post(f"/campaigns/{made}/publish/confirm-live", json={"platform": "linkedin"})
    assert answer.status_code == 200, answer.text
    report = await world.sweep()
    assert dict(report.counts) == ({"done": 1} if record else {"sent_unclear": 1})
    await world.sweep(world.at + 30 * DAY)
    assert await world.state(item) == (DELETED if record else KEPT)


async def test_a_video_chosen_after_the_post_went_out_is_never_deleted(world):
    """The post sent A, B was chosen later, and a person said "It is live"."""
    made = await world.campaign()
    sent, chosen = await world.video(made), await world.video(made)
    await world.post(made, "linkedin", [chosen], 30, meta={"sent_media": [str(sent)], "confirmed_live": {"at": "x"}})
    assert dict((await world.sweep()).counts) == {"due": 1, "never_posted": 1}
    assert (await world.state(sent), await world.state(chosen)) == (DELETED, KEPT)


async def test_the_result_only_the_job_knows_keeps_the_video_also_on_a_platform_taken_out(world):
    made, item = await world.posted(days=(30,), excluded_platforms=["linkedin"])
    await world.post(made, "linkedin", [], status="failed")
    await world.add(Job(
        job_type="publish", status="failed", campaign_id=made, started_at=world.now, completed_at=world.now,
        error_details=json.dumps({"linkedin": "outcome_unknown"}),
    ))
    assert dict((await world.sweep()).counts) == {"result_unknown": 1}
    assert await world.state(item) == KEPT


async def test_the_engine_notes_what_it_sends_with_the_attempt(world):
    made = await world.campaign()
    first, second = await world.video(made), await world.video(made)
    leg = await world.post(made, "linkedin", [first])
    where = {"campaign_id": made, "platform": "linkedin", "post_format": "video"}

    async def note():
        return (await world.get(CampaignPost, leg)).meta.get("sent_media")

    async with world.sessions() as s:
        await leg_repo.set_publish_attempt(s, **where, step="post", media_refs=[str(first)])
        assert await note() == [str(first)]
        await leg_repo.clear_publish_attempt(s, **where)
        assert await note() == [str(first)]
        await leg_repo.set_publish_attempt(s, **where, step="post", media_refs=[str(second)])
        assert await note() == [str(second)]
        await leg_repo.set_publish_attempt(s, **where, step="post")
        assert await note() is None
        await leg_repo.note_sent_media(s, **where, media_refs=[first])
        assert await note() == [str(first)]
        await leg_repo.note_sent_media(s, **where, media_refs=None)
        assert await note() == {"unknown": True}
        await leg_repo.set_publish_attempt(s, **where, step="post", media_refs=[str(second)])
        await leg_repo.clear_publish_attempt(s, **where, nothing_sent=True)
        assert await note() is None


async def test_a_post_stamped_from_an_earlier_plan_does_not_prove_the_video_chosen_now(world):
    made = await world.campaign(status="failed")
    earlier, chosen = await world.video(made), await world.video(made)
    leg = await world.post(
        made, "linkedin", [chosen], status="failed", content={"caption": "hi"},
        meta={"publish_progress": [{"step": publish_service._LI_VIDEO_POST_PREFIX + "abc", "ref": "urn:li:share:1"}]})
    async with world.sessions() as s:
        assert await publish_service._stamp_if_already_posted(
            s, await s.get(Campaign, made), await s.get(CampaignPost, leg), platform="linkedin", fmt="video",
            post_prefix=publish_service._LI_VIDEO_POST_PREFIX, require_ref=False,
            permalink_resolver=AsyncMock(return_value="https://x/y"),
        )
        await s.commit()
    assert (await world.get(CampaignPost, leg)).status == "published"
    await world.sweep(world.at + 30 * DAY)
    assert (await world.state(earlier), await world.state(chosen)) == (KEPT, KEPT)


async def test_after_a_change_of_page_the_video_on_record_counts_and_not_the_last_try(world):
    made = await world.campaign(status="failed")
    sent, refused = await world.video(made, done_since=None), await world.video(made, done_since=None)
    prefix = f"{publish_service._FB_REEL_PUBLISH_PREFIX}{publish_service._facebook_page_tag('1')}_"
    leg = await world.post(
        made, "facebook_page", [refused], status="failed", post_format="reel", content={"caption": "hi"},
        meta={"sent_media": [str(refused)], "publish_progress": [
            {"step": prefix + "x", "ref": "111", "posted": True, "media": [str(sent)], "done_at": world.at.isoformat()}]})
    async with world.sessions() as s:
        assert await publish_service._stamp_if_already_posted(
            s, await s.get(Campaign, made), await s.get(CampaignPost, leg), platform="facebook_page", fmt="reel",
            post_prefix=prefix, require_ref=True, permalink_resolver=AsyncMock(return_value="https://x/y"))
        await s.commit()
    await world.sweep()
    assert await _done_since(world, sent) and not await _done_since(world, refused)


async def test_a_waiting_row_of_a_format_the_platform_left_does_not_keep_the_video(world):
    made, item = await world.posted(days=(30, 30))
    await world.post(made, "instagram", [item], post_format="story", created_at=world.now - 90 * DAY)
    await world.sweep()
    assert await world.state(item) == DELETED


# ── Files and marks ──────────────────────────────────────────────────────────


async def test_a_marked_row_with_the_path_of_another_file_deletes_nothing(world):
    made = await world.campaign()
    other = await world.video(made)
    await world.video(made, status="removed", storage_path=f"{made}/{other}.mp4")
    await world.change(MediaItem, other, meta={**META, "storage_path": "elsewhere.mp4"})
    before = set(world.storage.files)
    report = await world.sweep()
    assert world.storage.files == before and report.files_left == 1


async def test_a_marked_row_whose_file_another_row_names_deletes_nothing(world):
    made = await world.campaign()
    item = await world.video(made, status="removed")
    await world.video(made, storage_path=f"{made}/{item}.mp4")
    await world.sweep()
    assert f"{made}/{item}.mp4" in world.storage.files


async def test_the_file_of_a_video_that_is_not_marked_is_never_deleted(world):
    made = await world.campaign()
    item = await world.video(made)
    async with world.sessions() as s:
        await retention.delete_marked_file(s, made, item)
    assert await world.state(item) == KEPT


async def test_the_mark_is_committed_before_the_file_goes(world, monkeypatch):
    _, item = await world.posted()
    seen, remove = [], world.storage.remove

    async def look(bucket, path):
        seen.append((await world.get(MediaItem, item)).meta["status"])
        return await remove(bucket, path)

    monkeypatch.setattr(retention.supabase_storage, "remove_object", look)
    await world.sweep()
    assert seen == ["removed"]


async def test_switched_off_leaves_marked_files_and_exports_and_on_again_finishes_them(world, monkeypatch):
    made, item = await world.posted()
    copied = (await world.get(MediaItem, item)).created_at.replace(tzinfo=timezone.utc)
    world.storage.refuse.add(f"{made}/{item}.mp4")
    await world.sweep()
    world.storage.refuse.clear()
    clip, _ = await world.clip(await world.recording(), made, item, copied - DAY)
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
    await world.sweep()
    assert await world.state(item) == ("removed", True)
    assert (await world.get(Clip, clip)).export_state == "exported"
    monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", True)
    await world.sweep()
    assert await world.state(item) == DELETED
    assert (await world.get(Clip, clip)).export_state is None


async def test_a_marked_file_that_is_still_there_after_a_day_is_reported(world):
    made, item = await world.posted()
    world.storage.refuse.add(f"{made}/{item}.mp4")
    await world.sweep()
    world.sentry.capture_message.assert_not_called()
    await world.sweep(world.at + 2 * DAY)
    world.sentry.capture_message.assert_called_once()
    assert str(item) not in str(world.sentry.capture_message.call_args)


async def test_the_export_of_a_video_that_stays_is_kept(world):
    made, item = await world.posted(days=(1, 1))
    clip, path = await world.clip(await world.recording(), made, item, datetime(2026, 1, 1, tzinfo=timezone.utc))
    await world.sweep()
    assert (await world.get(Clip, clip)).export_state == "exported" and path in world.storage.files


async def test_exports_that_stay_do_not_hold_up_the_ones_that_go(world, monkeypatch):
    monkeypatch.setattr(clip_export, "CLIP_EXPORT_SWEEP_BATCH", 2)
    made, item = await world.posted()
    copied = (await world.get(MediaItem, item)).created_at.replace(tzinfo=timezone.utc)
    recording = await world.recording()
    for _ in range(4):
        await world.clip(recording, made, item, copied + DAY)
    last, _ = await world.clip(recording, made, item, copied - DAY)
    await world.sweep()
    assert (await world.get(Clip, last)).export_state is None


# ── Files without a row ──────────────────────────────────────────────────────


OLD = (datetime.now(timezone.utc) - 8 * DAY).isoformat()


@pytest.fixture
def bucket(world, monkeypatch):
    """Storage with these files (path to the moment it was stored). ``bucket.deleted`` fills up."""
    state = SimpleNamespace(files={}, deleted=[])

    async def page(name, prefix, *, limit=100, offset=0, **_):
        assert name == "campaign-videos"
        if prefix == "":
            rows = [{"name": folder, "id": None} for folder in sorted({path.split("/")[0] for path in state.files})]
        else:
            rows = [
                {"name": path.split("/", 1)[1], "id": "1", "created_at": at, "metadata": {"size": 500}}
                for path, at in sorted(state.files.items()) if path.startswith(f"{prefix}/")
            ]
        return rows[offset:offset + limit]

    async def remove(name, path):
        state.deleted.append(path)
        del state.files[path]
        return True

    async def run(**kw):
        async with world.sessions() as s:
            return await video_leftovers.sweep_orphan_video_objects(s, **kw)

    monkeypatch.setattr(video_leftovers.supabase_storage, "list_objects_page", page)
    monkeypatch.setattr(video_leftovers.supabase_storage, "remove_object", remove)
    monkeypatch.setattr(video_leftovers, "sentry_sdk", MagicMock())
    monkeypatch.setattr(video_leftovers, "_reported_unknown_folders", False)
    state.run = run
    return state


async def _with_leftovers(world, bucket, count, at=OLD):
    """A Campaign with one video that is in use, and files that no row knows. Returns their paths."""
    made = await world.campaign()
    bucket.files[f"{made}/{await world.video(made)}.mp4"] = OLD
    left = [f"{made}/{uuid.uuid4()}.mp4" for _ in range(count)]
    bucket.files.update(dict.fromkeys(left, at))
    return left


async def test_an_old_file_no_row_knows_is_deleted_twenty_at_most_and_logged(world, bucket, caplog):
    caplog.set_level("INFO", logger=video_leftovers.__name__)
    left = await _with_leftovers(world, bucket, 23)
    assert await bucket.run() == 20
    assert "found=23 (11500 bytes)" in caplog.text and "removed=20 (10000 bytes)" in caplog.text
    assert await bucket.run() == 3
    assert set(bucket.deleted) == set(left) and len(bucket.files) == 1


async def test_a_young_file_stays_so_a_restored_backup_leaves_time(world, bucket):
    await _with_leftovers(world, bucket, 2, at=(datetime.now(timezone.utc) - 6 * DAY).isoformat())
    assert await bucket.run() == 0
    assert await bucket.run(now=datetime.now(timezone.utc) + 2 * DAY) == 2


async def test_another_database_with_these_keys_deletes_nothing(world, bucket, caplog):
    """200 live files went in one run with an empty database before this brake."""
    bucket.files.update({f"{uuid.uuid4()}/{uuid.uuid4()}.mp4": OLD for _ in range(230)})
    assert await bucket.run() == 0
    assert "only 0 of 230 Campaign folders" in caplog.text
    # One known Campaign among many unknown ones changes nothing.
    await _with_leftovers(world, bucket, 1)
    assert await bucket.run() == 0
    assert bucket.deleted == []
    video_leftovers.sentry_sdk.capture_message.assert_called_once()


async def test_half_of_the_folders_known_is_enough(world, bucket):
    left = await _with_leftovers(world, bucket, 1)
    stranger = f"{uuid.uuid4()}/{uuid.uuid4()}.mp4"
    bucket.files[stranger] = OLD
    assert await bucket.run() == 2
    assert set(bucket.deleted) == {*left, stranger}


@pytest.mark.parametrize("why", ["switched off", "no start date", "another project"])
async def test_leftovers_are_only_counted_while_the_rule_is_off(world, bucket, monkeypatch, caplog, why):
    caplog.set_level("INFO", logger=video_leftovers.__name__)
    await _with_leftovers(world, bucket, 1)
    if why == "switched off":
        monkeypatch.setattr(settings, "VIDEO_RETENTION_ENABLED", False)
    elif why == "no start date":
        monkeypatch.setattr(retention, "starts_at", lambda: None)
    else:
        monkeypatch.setattr(retention.storage_project, "same_project", lambda: False)
    assert await bucket.run() == 0 and bucket.deleted == []
    assert ("counting only" in caplog.text) is (why != "another project")


async def test_a_file_named_by_a_row_that_is_not_removed_stays_whatever_the_row_says(world, bucket):
    made, elsewhere = await world.campaign(), await world.campaign()
    kept = [
        await world.video(made, storage_path=None),
        await world.video(made, storage_path="other.mp4", status="pending"),
        await world.video(elsewhere),
        await world.add(MediaItem(campaign_id=made, client_id=world.client_id, media_type="image", position=0, url="https://x/y.jpg", meta={})),
    ]
    marked = await world.video(made, status="removed")  # its own path still names the file
    gone = await world.video(made, status="removed", storage_path=None)
    await world.change(MediaItem, gone, url="")
    bucket.files.update({f"{made}/{item}.mp4": OLD for item in (*kept, marked, gone)})
    assert await bucket.run() == 1
    assert bucket.deleted == [f"{made}/{gone}.mp4"]


async def test_a_file_whose_row_appears_after_the_list_stays(world, bucket, monkeypatch):
    (path,) = await _with_leftovers(world, bucket, 1)
    find = video_leftovers.find_leftovers

    async def then_a_row(*args, **kw):
        found = await find(*args, **kw)
        made, name = path.split("/")
        await world.add(MediaItem(
            id=uuid.UUID(name[:36]), campaign_id=uuid.UUID(made), client_id=world.client_id, media_type="video",
            position=0, url="", meta={**META, "storage_path": path}))
        return found

    monkeypatch.setattr(video_leftovers, "find_leftovers", then_a_row)
    assert await bucket.run() == 0 and path in bucket.files


async def test_no_transaction_is_open_while_storage_answers_and_every_folder_gets_its_turn(world, bucket, monkeypatch):
    for _ in range(6):
        await _with_leftovers(world, bucket, 1)
    ask, open_, looked = video_leftovers.supabase_storage.list_objects_page, [], set()
    remove = video_leftovers.supabase_storage.remove_object
    async with world.sessions() as s:
        async def page(name, prefix, **kw):
            open_.append(s.in_transaction())
            looked.add(prefix)
            return await ask(name, prefix, **kw)

        async def gone(*args):
            open_.append(s.in_transaction())
            return await remove(*args)

        monkeypatch.setattr(video_leftovers.supabase_storage, "list_objects_page", page)
        monkeypatch.setattr(video_leftovers.supabase_storage, "remove_object", gone)
        for _ in range(60):
            await video_leftovers.sweep_orphan_video_objects(s, max_folders=2)
    assert not any(open_)
    assert len(looked - {""}) == 6 and len(bucket.deleted) == 6
