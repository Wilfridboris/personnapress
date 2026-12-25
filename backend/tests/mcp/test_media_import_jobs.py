"""Who owns a media import, and what is deleted when (Story 35-3): signs of life, cut-off jobs, failed deletes, shutdown.

A second process on the same database is played by ``fail_interrupted_imports``
or by a change of the job's row, and once by a real process that is killed.
Trouble with the database itself is in ``test_media_import_database``.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError

from app.db.repositories.models import Campaign, Job, MediaItem
from app.integrations import supabase_storage
from app.services import media_import, video_assets
from app.services.media_import import INTERRUPTED, LOST_SECONDS, NOT_STORED, Target
from app.workers import cleanup
from tests.mcp.import_bench import bench, until  # noqa: F401  (bench is a fixture)
from tests.mcp.media_world import PNG, reply, video

BACKEND = Path(__file__).resolve().parents[2]
FILES = {"video": video(), "image": PNG}
KINDS = pytest.mark.parametrize("kind", ["video", "image"])
PLACES = pytest.mark.parametrize("where", ["client", "campaign"])


async def _target(bench, where) -> dict:
    return {"campaign_id": await bench.campaign()} if where == "campaign" else {"client_id": bench.client_id}


async def _media(bench, target) -> list[MediaItem]:
    return await bench.media(target["campaign_id"]) if "campaign_id" in target else []


async def _blocked(bench, target, kind="image") -> str:
    """An import whose server stops halfway through the file."""
    data = FILES[kind]
    link = bench.web.put("/half", [reply(data)[0], data[:2000], None, data[2000:]])
    job_id = await bench.start(link, **target)
    await bench.web.waiting.wait()
    return job_id


async def _again_now(bench, job_id) -> None:
    await bench.change_job(job_id, {"_again": 0.0})


def _no_task() -> bool:
    return not media_import._tasks


# ── The sign of life ─────────────────────────────────────────────────────────


async def test_running_and_waiting_imports_write_signs_of_life(bench, monkeypatch):
    monkeypatch.setattr(media_import, "ALIVE_SECONDS", 0.05)
    running = await _blocked(bench, {"client_id": bench.client_id})
    waiting = await bench.start(bench.web.link("/half"))
    for job_id in (running, waiting):
        await bench.change_job(job_id, {"_alive": 0.0})
    async with asyncio.timeout(10):
        for job_id in (running, waiting):
            while not (await bench.job(job_id)).result["_alive"]:
                await asyncio.sleep(0.05)
    assert [(await bench.job(j)).status for j in (running, waiting)] == ["in_progress", "pending"]
    assert await bench.now() - (await bench.job(waiting)).result["_alive"] < 5
    assert await bench.recover() == 0
    bench.web.go_on.set()
    for job_id in (running, waiting):
        assert (await bench.closed(job_id)).status == "complete"


async def test_only_jobs_without_a_sign_for_three_minutes_are_ended(bench):
    """No task in this process has any of these jobs, and that means nothing."""
    assert (media_import.ALIVE_SECONDS, LOST_SECONDS) == (30.0, 180.0)
    now = await bench.now()
    ages = {"fresh": 5, "slow": LOST_SECONDS - 20, "lost": LOST_SECONDS + 20, "old": None}
    jobs = {}
    for status in ("pending", "in_progress"):
        for name, age in ages.items():
            row = await bench.world.add(Job(
                user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status=status,
                result=None if age is None else {"_alive": now - age},
            ))
            jobs[status, name] = row.id
    other = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="campaign_generation", status="in_progress",
    ))
    assert await bench.recover() == 4
    for (status, name), job_id in jobs.items():
        job = await bench.job(job_id)
        ended = name in ("lost", "old")
        assert (job.status, job.error_details) == (("failed", INTERRUPTED) if ended else (status, None)), name
        assert bool(job.completed_at) == ended
    assert (await bench.job(other.id)).status == "in_progress"
    assert await bench.recover() == 0


@pytest.mark.parametrize("how", ["ended", "deleted"])
async def test_a_worker_whose_job_was_taken_stops_at_once(bench, monkeypatch, how):
    monkeypatch.setattr(media_import, "ALIVE_SECONDS", 0.05)
    job_id = await _blocked(bench, {"client_id": bench.client_id}, "video")
    if how == "ended":
        await bench.change_job(job_id, status="failed", error_details="ended elsewhere")
    else:
        async with bench.world.sessions() as s:
            await s.execute(delete(Job).where(Job.id == uuid.UUID(job_id)))
            await s.commit()
    began = time.monotonic()
    await until(_no_task, 10)
    assert time.monotonic() - began < 8 and not bench.web.go_on.is_set()
    await bench.nothing_is_left()
    if how == "ended":  # with the words of whoever ended it
        assert (await bench.job(job_id)).error_details == "ended elsewhere"


@KINDS
async def test_a_client_that_was_deleted_leaves_no_file(bench, monkeypatch, kind):
    """The job went with it, so only this process still knows of the file, and deletes it both times."""
    monkeypatch.setattr(media_import, "LATE_SECONDS", 0.3)
    stored = []

    async def deleted(bucket, path):
        stored.append((bucket, path))
        async with bench.world.sessions() as s:
            await s.execute(delete(Job).where(Job.user_id == bench.user_id))
            await s.commit()

    bench.store.on_store = deleted
    job_id = await bench.start(bench.web.put("/f", reply(FILES[kind])))
    await until(lambda: stored and stored[0] not in bench.store.files)
    assert await bench.job(job_id) is None
    bench.store.files[stored[0]] = b"finished late"
    await until(_no_task, 10)
    assert bench.store.files == {} and bench.store.deleted.count(stored[0]) == 2


# ── Claim before deleting ────────────────────────────────────────────────────


@pytest.mark.parametrize("meanwhile", ["alive again", "complete", "failed"])
async def test_the_clean_up_deletes_nothing_when_somebody_was_faster(bench, monkeypatch, meanwhile):
    path = f"media-staging/{bench.client_id}/a.png"
    stored = {"bucket": "article-images", "path": path}
    bench.store.files["article-images", path] = PNG
    job = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="in_progress",
        result={"_alive": await bench.now() - LOST_SECONDS - 60, "_stored": stored},
    ))
    real, looks = media_import._ready_video, []

    async def look(stored_):
        if not looks:  # between the look at the job and the claim
            if meanwhile == "alive again":
                await bench.change_job(job.id, {"_alive": await bench.now()})
            else:
                await bench.change_job(job.id, status=meanwhile)
        looks.append(stored_)
        return await real(stored_)

    monkeypatch.setattr(media_import, "_ready_video", look)
    assert await bench.recover() == 0
    assert looks and bench.store.deleted == [] and list(bench.store.files) == [("article-images", path)]
    assert (await bench.job(job.id)).status == ("in_progress" if meanwhile == "alive again" else meanwhile)


@KINDS
@PLACES
@pytest.mark.parametrize("when", ["downloading", "stored"])
async def test_a_worker_whose_job_was_claimed_adds_nothing(bench, kind, where, when):
    target = await _target(bench, where)

    async def claimed(*_):
        await bench.silent(job_id)
        assert await bench.recover() == 1

    job_id = await _blocked(bench, target, kind)
    if when == "stored":
        bench.store.on_store = claimed
    else:
        await claimed()
    bench.web.go_on.set()
    await until(_no_task)
    job = await bench.job(job_id)
    assert (job.status, job.error_details) == ("failed", INTERRUPTED)
    assert not {"media_token", "media_id"} & set(job.result or {})
    assert bench.store.files == {} and await _media(bench, target) == []


async def test_a_claim_just_before_the_last_step_wins(bench, monkeypatch):
    """The new image and the end of the job are one change: without the job there is no image."""
    target = await _target(bench, "campaign")
    real = media_import._OwnJob.complete

    async def claimed_first(self, *args):
        await bench.change_job(self.id, status="failed", error_details=INTERRUPTED)
        await real(self, *args)

    monkeypatch.setattr(media_import._OwnJob, "complete", claimed_first)
    job = await bench.bring(bench.web.put("/f", reply(PNG)), **target)
    await until(_no_task)
    assert (job["status"], job["failure"]) == ("failed", INTERRUPTED)
    assert await _media(bench, target) == [] and bench.store.files == {}


async def _jobs(bench) -> list[Job]:
    async with bench.world.sessions() as s:
        return list((await s.execute(select(Job).where(Job.user_id == bench.user_id))).scalars())


# ── A video that is ready ────────────────────────────────────────────────────


@pytest.mark.parametrize("trouble", ["error", "process ends"])
async def test_a_video_that_is_ready_is_never_taken_back(bench, monkeypatch, trouble):
    target = await _target(bench, "campaign")
    calls = []

    async def broken(self, *args):
        calls.append(self.id)
        if trouble == "error":
            raise DBAPIError("COMMIT", None, Exception("connection lost"))
        # Nothing more of this process: also not the end of the job.
        monkeypatch.setattr(media_import, "_end", _nothing)
        raise asyncio.CancelledError

    async def _nothing(*_args, **_kwargs):
        return False

    end = media_import._end
    monkeypatch.setattr(media_import._OwnJob, "complete", broken)
    job_id = await bench.start(bench.web.put("/f", reply(video())), **target)
    if trouble == "process ends":
        await until(lambda: calls and _no_task())
        monkeypatch.setattr(media_import, "_end", end)
        assert (await bench.job(job_id)).status == "in_progress"
        await bench.silent(job_id)
        assert await bench.recover() == 1
    job = await bench.ended(job_id)
    [item] = await _media(bench, target)
    assert (job["status"], job["media_id"], job["kind"]) == ("complete", str(item.id), "video") and calls
    assert job["byte_size"] == len(video()) and job["duration_seconds"] == pytest.approx(30.03)
    assert item.meta["status"] == "ready" and bench.store.deleted == []
    assert list(bench.store.files) == [("campaign-videos", item.meta["storage_path"])]


async def test_a_claim_just_before_a_video_is_ready_wins(bench, monkeypatch):
    target = await _target(bench, "campaign")
    real = video_assets.verify_stored_video

    async def claimed(*args, **kwargs):
        facts = await real(*args, **kwargs)
        [job] = await _jobs(bench)
        await bench.change_job(job.id, status="failed", error_details=INTERRUPTED)
        return facts

    monkeypatch.setattr(video_assets, "verify_stored_video", claimed)
    job = await bench.bring(bench.web.put("/f", reply(video())), **target)
    await until(_no_task)
    assert (job["status"], job["failure"]) == ("failed", INTERRUPTED)
    assert await _media(bench, target) == [] and bench.store.files == {}


async def test_a_video_that_becomes_ready_during_the_clean_up_stays(bench, monkeypatch):
    """The clean-up looked, the worker made the video ready, and the clean-up ended the job."""
    target = await _target(bench, "campaign")
    real, looks = media_import._ready_video, []

    async def too_early(stored):
        looks.append(stored)
        return None if len(looks) == 1 else await real(stored)

    async def _nothing(*_args, **_kwargs):
        return False

    async def killed(self, *args):
        monkeypatch.setattr(media_import, "_end", _nothing)
        raise asyncio.CancelledError

    end = media_import._end
    monkeypatch.setattr(media_import._OwnJob, "complete", killed)
    job_id = await bench.start(bench.web.put("/f", reply(video())), **target)
    await until(_no_task)
    monkeypatch.setattr(media_import, "_end", end)
    monkeypatch.setattr(media_import, "_ready_video", too_early)
    await bench.silent(job_id)
    assert await bench.recover() == 1 and len(looks) == 2
    job = await bench.ended(job_id)
    [item] = await _media(bench, target)
    assert (job["status"], job["media_id"]) == ("complete", str(item.id))
    assert "failure" not in job and len(bench.store.files) == 1


# ── The note of a file stays until the file is gone ──────────────────────────


async def test_a_file_that_could_not_be_deleted_is_deleted_later(bench, monkeypatch):
    target = await _target(bench, "campaign")
    delete_file = supabase_storage.delete_file

    async def broken(*_):
        raise httpx.ConnectError("away")

    async def published(*_):
        monkeypatch.setattr(supabase_storage, "delete_file", broken)
        await bench.change(target["campaign_id"], status="published")

    bench.store.on_store = published
    job_id = await bench.start(bench.web.put("/f", reply(PNG)), **target)
    await until(_no_task)
    job = await bench.job(job_id)
    [(bucket, path)] = bench.store.files
    assert job.status == "failed" and job.result["_stored"] == {"bucket": bucket, "path": path}
    wait = job.result["_again"] - await bench.now()
    assert media_import.LATE_SECONDS - 60 < wait <= media_import.LATE_SECONDS

    # Not before its time.
    monkeypatch.setattr(supabase_storage, "delete_file", delete_file)
    assert await bench.recover() == 0
    assert len(bench.store.files) == 1

    # Storage still has trouble: the note stays for another time.
    monkeypatch.setattr(supabase_storage, "delete_file", broken)
    await _again_now(bench, job_id)
    await bench.recover()
    job = await bench.job(job_id)
    assert job.result["_stored"] and job.result["_again"] > await bench.now()

    monkeypatch.setattr(supabase_storage, "delete_file", delete_file)
    await _again_now(bench, job_id)
    await bench.recover()
    job = await bench.job(job_id)
    assert bench.store.files == {} and job.status == "failed" and "can no longer be changed" in job.error_details
    assert job.result == {"campaign_id": str(target["campaign_id"])}


@KINDS
@PLACES
async def test_an_upload_storage_finishes_after_our_timeout(bench, monkeypatch, kind, where):
    target = await _target(bench, where)
    late = []

    async def slow(bucket, path, data, *_args, **_kwargs):
        late.append(((bucket, path), data if kind == "image" else video()))
        raise TimeoutError

    monkeypatch.setattr(supabase_storage, "upload_file" if kind == "image" else "upload_from_file", slow)
    job = await bench.bring(bench.web.put("/f", reply(FILES[kind])), **target)
    assert (job["status"], job["failure"]) == ("failed", NOT_STORED)
    await until(_no_task)
    bench.store.files.update(late)
    job_id = (await _jobs(bench))[0].id
    await _again_now(bench, job_id)
    await bench.recover()
    assert bench.store.files == {} and await _media(bench, target) == []
    # Not found counts as deleted, so nothing is left to do.
    assert "_stored" not in ((await bench.job(job_id)).result or {})


# ── The commit's answer is lost ──────────────────────────────────────────────


def _lose_the_answer(monkeypatch, how):
    """The last step is done, and this process does not hear of it."""
    real = media_import._OwnJob.complete

    async def done(self, *args):
        await real(self, *args)
        raise asyncio.CancelledError if how == "cancelled" else DBAPIError("COMMIT", None, Exception("lost"))

    monkeypatch.setattr(media_import._OwnJob, "complete", done)


@KINDS
@PLACES
@pytest.mark.parametrize("how", ["lost", "cancelled"])
async def test_a_file_in_use_is_not_deleted_when_the_answer_is_lost(bench, monkeypatch, kind, where, how):
    target = await _target(bench, where)
    _lose_the_answer(monkeypatch, how)
    job_id = await bench.start(bench.web.put("/f", reply(FILES[kind])), **target)
    await until(_no_task)
    job = await bench.ended(job_id)
    assert job["status"] == "complete" and ("media_id" in job) == (where == "campaign")
    assert list(bench.store.files.values()) == [FILES[kind]] and bench.store.deleted == []
    assert len(await _media(bench, target)) == (where == "campaign")


async def _uploaded(bench, campaign_id, data=PNG):
    """An image an agent sent for this Campaign, and the call that confirms it."""
    upload_id = str(uuid.uuid4())
    target = Target(user_id=bench.user_id, client_id=bench.client_id, campaign_id=campaign_id)
    return lambda: media_import.add_uploaded_image(target, data, ".png", "oven.png", upload_id)


@pytest.mark.parametrize("how", ["lost", "cancelled"])
async def test_an_uploaded_image_whose_commit_answer_is_lost(bench, monkeypatch, how):
    campaign_id = await bench.campaign()
    confirm = await _uploaded(bench, campaign_id)
    _lose_the_answer(monkeypatch, how)
    if how == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await confirm()
    else:
        assert (await confirm()).campaign_id == campaign_id
    [item] = await bench.media(campaign_id)
    [(bucket, path)] = bench.store.files
    assert item.url.endswith(f"{bucket}/{path}") and bench.store.deleted == []


@pytest.mark.parametrize("trouble", ["commit", "storage", "cancelled", "process ends"])
async def test_an_uploaded_image_that_was_not_added_leaves_no_public_file(bench, monkeypatch, trouble):
    campaign_id = await bench.campaign()
    confirm = await _uploaded(bench, campaign_id)
    noted = []

    async def stored(bucket, path):
        [job] = await _jobs(bench)
        noted.append((job.job_type, job.status, job.result["_stored"]["path"] == path))
        if trouble == "storage":
            raise httpx.ReadTimeout("no answer")
        if trouble == "cancelled":
            raise asyncio.CancelledError
        if trouble == "process ends":
            monkeypatch.setattr(media_import, "_end", _nothing)
            raise asyncio.CancelledError

    async def _nothing(*_args, **_kwargs):
        return False

    async def no_commit(*_args, **_kwargs):
        raise DBAPIError("INSERT", None, Exception("broken"))

    end = media_import._end
    bench.store.on_store = stored
    if trouble == "commit":
        monkeypatch.setattr(media_import, "append_campaign_image", no_commit)
    with pytest.raises(BaseException) as raised:
        await confirm()
    assert noted == [("image_upload", "in_progress", True)]  # known before it was stored
    if trouble == "storage":
        assert raised.value.code == "STORAGE_UNAVAILABLE" and raised.value.status == 503
    if trouble == "process ends":
        assert len(bench.store.files) == 1
        monkeypatch.setattr(media_import, "_end", end)
        await bench.silent((await _jobs(bench))[0].id)
        assert await bench.recover() == 1
    assert bench.store.files == {} and await bench.media(campaign_id) == []
    assert (await _jobs(bench))[0].status == "failed"


async def test_two_confirms_at_the_same_moment_add_one_image(bench):
    if not bench.world.is_postgres:
        pytest.skip("SQLite has no advisory lock: set TEST_POSTGRES_URL")
    campaign_id = await bench.campaign()
    confirm = await _uploaded(bench, campaign_id)
    both = asyncio.Barrier(2)

    async def together(*_):
        await both.wait()

    bench.store.on_store = together  # both have stored their file before either adds it
    first, second = await asyncio.gather(confirm(), confirm())
    [item] = await bench.media(campaign_id)
    assert first.id == second.id == item.id
    [(bucket, path)] = bench.store.files
    assert item.url.endswith(f"{bucket}/{path}")
    assert sorted(j.status for j in await _jobs(bench)) == ["complete", "failed"]


async def test_an_uploaded_image_is_no_import(bench):
    """Its job counts for no limit of imports."""
    campaign_id = await bench.campaign()
    for _ in range(4):
        await (await _uploaded(bench, campaign_id))()
    async with bench.world.sessions() as s:
        assert (await s.execute(select(func.count()).select_from(Job).where(Job.user_id == bench.user_id))).scalar_one() == 4
        for _ in range(3):
            await media_import.open_import(s, Target(user_id=bench.user_id, client_id=bench.client_id))


# ── The process ends ─────────────────────────────────────────────────────────


@KINDS
async def test_a_job_that_was_cut_off_is_ended_with_all_it_left(bench, kind):
    """The real scheduler job, on what a killed process leaves behind."""
    campaign_id = await bench.campaign()
    item_id = uuid.uuid4()
    if kind == "video":
        bucket, path = "campaign-videos", video_assets.object_path(campaign_id, item_id, "mp4")
        async with bench.world.sessions() as s:
            await video_assets.sign_video_upload(
                s, await s.get(Campaign, campaign_id), item_id=item_id, filename="video.mp4", byte_size=5000,
                content_type="video/mp4",
            )
        assert len(await bench.media(campaign_id)) == 1
    else:
        bucket, path = "article-images", f"{bench.client_id}/a_image.png"
    bench.store.files.update({(bucket, path): b"cut off", (bucket, "another/file"): b"stays"})
    stored = {"bucket": bucket, "path": path, **({"item_id": str(item_id)} if kind == "video" else {})}
    job = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="in_progress",
        result={"campaign_id": str(campaign_id), "_alive": await bench.now(), "_stored": stored},
    ))
    await cleanup.media_import_recovery()
    assert (await bench.job(job.id)).status == "in_progress"
    await bench.silent(job.id)
    await cleanup.media_import_recovery()
    assert (await bench.job(job.id)).status == "in_progress"
    await cleanup.media_import_recovery()
    seen = (await bench.world.call("get_job", bench.token, job_id=job.id)).data
    assert (seen["status"], seen["failure"]) == ("failed", INTERRUPTED)
    assert list(bench.store.files) == [(bucket, "another/file")] and await bench.media(campaign_id) == []


async def test_one_job_that_cannot_be_ended_does_not_hold_back_the_others(bench, monkeypatch, caplog):
    jobs = [(await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="media_import", status="in_progress",
    ))).id for _ in range(3)]
    real = media_import._end

    async def end(job_id, *args, **kwargs):
        if job_id == jobs[0]:
            raise RuntimeError("no")
        return await real(job_id, *args, **kwargs)

    monkeypatch.setattr(media_import, "_end", end)
    assert await bench.recover() == 2
    assert [(await bench.job(j)).status for j in jobs] == ["in_progress", "failed", "failed"]
    assert f"clean-up failed job={jobs[0]}" in caplog.text


@KINDS
@PLACES
@pytest.mark.parametrize("when", ["waiting", "downloading", "storing"])
async def test_a_stop_ends_the_imports_at_once(bench, kind, where, when):
    target = await _target(bench, where)
    hanging = asyncio.Event()

    async def hang(*_):
        hanging.set()
        await asyncio.Event().wait()

    jobs = [await _blocked(bench, target, kind)]
    if when == "waiting":
        jobs.append(await bench.start(bench.web.link("/half"), **target))
        await asyncio.sleep(0.1)
    if when == "storing":
        bench.store.on_store = hang
        bench.web.go_on.set()
        await hanging.wait()
    began = time.monotonic()
    await media_import.stop_imports()
    assert time.monotonic() - began < 5 and _no_task()
    for job_id in jobs:
        job = await bench.job(job_id)
        assert (job.status, job.error_details) == ("failed", INTERRUPTED)
    assert bench.store.files == {} and await _media(bench, target) == [] and not any(bench.folder.iterdir())


@pytest.mark.parametrize("ends", ["stopped", "killed"])
async def test_a_stop_while_the_upload_is_signed_leaves_no_pending_video(bench, monkeypatch, ends):
    target = await _target(bench, "campaign")
    signing = asyncio.Event()

    async def hang(*_):
        signing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(supabase_storage, "create_signed_upload", hang)
    job_id = await bench.start(bench.web.put("/f", reply(video())), **target)
    await signing.wait()
    # The row is there or not; the job names it in both cases.
    assert (await bench.job(job_id)).result["_stored"]["item_id"]
    if ends == "killed":
        async def _nothing(*_args, **_kwargs):
            return False

        end = media_import._end
        monkeypatch.setattr(media_import, "_end", _nothing)
        await media_import.stop_imports()
        monkeypatch.setattr(media_import, "_end", end)
        await bench.silent(job_id)
        assert await bench.recover() == 1
    else:
        await media_import.stop_imports()
    assert (await bench.job(job_id)).status == "failed"
    assert await _media(bench, target) == []


_WORKER = """
import asyncio, sys, uuid
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from pydantic import SecretStr
import tests.db.account_seed  # JSONB on SQLite
from app.core import public_fetch
from app.core.config import settings
from app.db import connection
from app.services import media_import

url, link, folder, port, job, user, client = sys.argv[1:]
connection.AsyncSessionLocal = async_sessionmaker(
    create_async_engine(url, poolclass=NullPool), expire_on_commit=False, class_=AsyncSession)
settings.MEDIA_IMPORT_DIR = folder
public_fetch._is_public = lambda address: address == "127.0.0.1"
public_fetch.ALLOWED_PORTS = frozenset({int(port)})

async def main():
    target = media_import.Target(user_id=uuid.UUID(user), client_id=uuid.UUID(client))
    media_import.start(media_import.run_media_import(uuid.UUID(job), SecretStr(link), target))
    await asyncio.sleep(100)

asyncio.run(main())
"""


async def test_a_process_that_is_killed_during_a_download(bench):
    """Its temporary file goes with it, and its job is ended once it has been silent for three minutes."""
    async with bench.world.sessions() as s:
        job_id = await media_import.open_import(s, Target(user_id=bench.user_id, client_id=bench.client_id))
        url = s.get_bind().url.render_as_string(hide_password=False)
    data = video(3_000_000)
    bench.web.put("/f", [reply(data)[0], data[:2_500_000], None, data[2_500_000:]])
    link = f"http://127.0.0.1:{bench.web.port}/f"
    process = subprocess.Popen(
        [sys.executable, "-c", _WORKER, url, link, str(bench.folder), str(bench.web.port), str(job_id),
         str(bench.user_id), str(bench.client_id)],
        cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://nobody:none@127.0.0.1:9/none", "SENTRY_DSN": "",
             "GEMINI_API_KEY": "none"},
    )
    try:
        async with asyncio.timeout(100):
            while not bench.web.waiting.is_set():
                assert process.poll() is None, process.stdout.read()[-3000:]
                await asyncio.sleep(0.1)
        await asyncio.sleep(0.3)
        assert (await bench.job(job_id)).status == "in_progress"
    finally:
        process.kill()  # no handler of ours runs
        await asyncio.to_thread(process.communicate)
    assert not any(bench.folder.iterdir())
    # It may still be alive for all this process knows.
    assert await bench.recover() == 0
    await bench.silent(job_id)
    assert await bench.recover() == 1
    assert (await bench.job(job_id)).error_details == INTERRUPTED


# ── What a person sees ───────────────────────────────────────────────────────


async def test_the_workers_notes_are_in_no_answer(bench, monkeypatch):
    target = await _target(bench, "campaign")
    session = await bench.world.session(bench.user_id)

    async def seen(job_id) -> dict:
        row = await bench.job(job_id)
        assert any(key.startswith("_") for key in row.result)
        answer = (await bench.world.http.get(f"/api/v1/jobs/{job_id}", headers=session)).json()
        tool = (await bench.world.call("get_job", bench.token, job_id=job_id)).data
        for internal in ("_alive", "_stored", "_again", "bucket", "article-images"):
            assert internal not in json.dumps(answer) and internal not in json.dumps(tool)
        assert answer["result"] == {"campaign_id": str(target["campaign_id"])}
        return answer

    job_id = await _blocked(bench, target)
    assert (await seen(job_id))["status"] == "in_progress"

    async def published(*_):
        await bench.change(target["campaign_id"], status="published")

    bench.store.on_store = published
    bench.web.go_on.set()
    await until(_no_task)
    assert (await seen(job_id))["status"] == "failed"

    # A job of another kind is shown as it is.
    other = await bench.world.add(Job(
        user_id=bench.user_id, client_id=bench.client_id, job_type="transcription", status="complete", result={"_x": 1},
    ))
    assert (await bench.world.http.get(f"/api/v1/jobs/{other.id}", headers=session)).json()["result"] == {"_x": 1}


