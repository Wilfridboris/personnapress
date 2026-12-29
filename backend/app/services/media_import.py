"""Imports an image or a video from a public link, in the background (Story 35-3).

For agents that cannot send files. ``open_import`` makes a ``media_import``
job, and ``run_media_import`` does the work and ends the job as ``complete``
or ``failed`` with a plain reason:

1. ``media_download`` brings the file to a temporary one and checks it;
2. it is stored with the functions the web app's uploads use: a media token
   for a new Campaign, or an item in the media of a Campaign that exists.

Who owns a job is only ever read from its row, because more than one process
can work on one database (a developer's machine, a server move):

- While it works, a worker writes a sign of life on the job. A job whose sign
  is older than ``LOST_SECONDS``, and still the same one when the next run of
  ``fail_interrupted_imports`` looks, was cut off, and that run ends it.
- Where a file goes is on the job before anything is stored. It stays there
  until the file is in use, or is known to be deleted.
- Nobody deletes a file before the job is failed, and only one can make an
  open job fail. A worker that lost its job stops.
- Whoever needs the job's row and others in one transaction locks the job
  first: the delete of a Client or an account takes them in that order too.

The link can hold a secret. It lives only in the worker's call: never in the
job, a log line, an error report or a file name.
"""
from __future__ import annotations

import asyncio
import contextvars
import itertools
import logging
import uuid
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any, Awaitable, BinaryIO, Callable, Coroutine, Iterator, Optional, TypeVar

import asyncpg
import httpx
import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import exc as sa_exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sentry import agent_scope, error_place
from app.db.connection import get_session_context
from app.db.repositories.articles import waiting_articles_by_campaign
from app.db.repositories.campaigns import get_campaign
from app.db.repositories.media_items import lock_campaign_media
from app.db.repositories.models import Campaign, Job, MediaItem, utcnow
from app.integrations import supabase_storage
from app.services import media_staging, video_assets
from app.services.campaign_review import is_editable
from app.services.image_uploads import append_campaign_image, confirmed_item, has_place_for_image
from app.services.media_download import (
    Found,
    ImportFailed,
    download,
    read_image,
    temporary_file,
    too_large,
    video_container,
)
from app.services.media_staging import StagingRefused
from app.services.video_assets import VideoUploadRefused
from app.services.video_constraints import VIDEO_UPLOAD_MIME_TYPES

logger = logging.getLogger(__name__)
T = TypeVar("T")

JOB_TYPE = "media_import"
#: An uploaded image on its way into a Campaign. Nobody is told of this job: it is there for the clean-up.
UPLOAD_JOB_TYPE = "image_upload"
IMPORT_JOB_TYPES = (JOB_TYPE, UPLOAD_JOB_TYPE)
_OPEN = ("pending", "in_progress")

MAX_OPEN_PER_USER = 3
MAX_PER_DAY = 60
MAX_AT_ONCE = 2
STORE_SECONDS = 15 * 60.0
IMAGE_STORE_SECONDS = 90.0
#: Pauses before a stored video is checked again after a storage error.
_CHECK_PAUSES = (1.0, 5.0)
#: Everything one import does while it has its turn. More than the limits of its parts together.
TURN_SECONDS = 45 * 60.0

#: How long one step with the database may take, and one that asks Storage as well.
DB_SECONDS = 20.0
DB_AND_STORAGE_SECONDS = 90.0
#: How long a step that was given up may take to close its session. Then nobody waits for it any more.
LET_GO_SECONDS = 2.0
#: No new try of a step begins later than this after the first, and the pauses between them. The last one repeats.
RETRY_SECONDS = 45.0
_RETRY_PAUSES = (1.0, 2.0, 5.0)

#: How often a worker writes its sign of life, and how old one may be.
ALIVE_SECONDS = 30.0
LOST_SECONDS = 180.0
#: A file is deleted a second time this long after a failure: Storage may finish an upload we gave up on.
LATE_SECONDS = 300.0
RECOVERY_BATCH = 50
#: How long a stopping process gives its imports to end themselves.
STOP_SECONDS = 10.0

NOT_STORED = "PersonPress could not store the file. Try again in a few minutes."
REFUSED = "PersonPress storage does not take a file of this size or type. Trying again will not help."
NOT_SET_UP = "PersonPress cannot store files because of a problem on its side. Trying again soon will not help."
INTERRUPTED = "The import was interrupted. Start it again."
UNEXPECTED = "The import stopped unexpectedly. Start it again."
CAMPAIGN_DELETED = "The Campaign was deleted while the file was being imported, so nothing was added."
VIDEO_REMOVED = "The video was removed from the Campaign while it was being imported, so nothing was added."
IMAGES_FULL = "This Campaign holds as many images as it can. Remove one, then import this one again."
VIDEOS_FULL = "This Campaign holds as many videos as it can. Remove one, then import this one again."
MEDIA_FULL = "This Campaign holds as many images and videos as it can. Remove one before you import another."

#: Refusals of the upload checks, in the words of an import.
_TEXTS = {
    "CAMPAIGN_NOT_FOUND": CAMPAIGN_DELETED,
    "MEDIA_POOL_FULL": IMAGES_FULL,
    "VIDEO_LIMIT_REACHED": VIDEOS_FULL,
    "VIDEO_NOT_FOUND": VIDEO_REMOVED,
    "VIDEO_UPLOAD_CANCELLED": VIDEO_REMOVED,
}
#: Refusals whose own words fit as they are.
_PLAIN_CODES = frozenset({"CAMPAIGN_NOT_EDITABLE", "PLAN_NOT_EDITABLE"})
_NOT_CONFIGURED = (supabase_storage.StorageNotConfigured, supabase_storage.StorageNotConfiguredError)


class _JobTaken(Exception):
    """The job is not open any more: ended by somebody else, or deleted with its Client or account."""


class _AlreadyThere(Exception):
    """Another call added the same uploaded image first."""

    def __init__(self, item: MediaItem):
        super().__init__("already added")
        self.item = item


class _NoAnswer(Exception):
    """The database did not answer in time."""


@dataclass(frozen=True)
class Target:
    """Who imports, and where the file goes. For a Campaign, also how it was when the import began."""

    user_id: uuid.UUID
    client_id: uuid.UUID
    campaign_id: Optional[uuid.UUID] = None
    status: Optional[str] = None
    scheduled: bool = False

    @classmethod
    async def of_campaign(cls, db: AsyncSession, user_id: uuid.UUID, campaign: Campaign) -> "Target":
        return cls(
            user_id=user_id, client_id=campaign.client_id, campaign_id=campaign.id,
            status=_status(campaign), scheduled=await _is_scheduled(db, campaign),
        )

    async def problem(self, db: AsyncSession, campaign: Campaign) -> Optional[str]:
        """Why the file may not be added now: what the person decided meanwhile stays as they saw it.

        A Campaign that waits for review takes it, however it came there.
        """
        if not is_editable(campaign):
            return "This Campaign can no longer be changed, so nothing was added to it."
        status, happened = _status(campaign), None
        if status not in (self.status, "pending_approval"):
            happened = "was approved" if status == "approved" else "changed"
        elif not self.scheduled and await _is_scheduled(db, campaign):
            happened = "was scheduled"
        return happened and f"The Campaign {happened} while the file was being imported, so nothing was added to it."


def _status(campaign: Campaign) -> str:
    return getattr(campaign.status, "value", campaign.status)


async def _is_scheduled(db: AsyncSession, campaign: Campaign) -> bool:
    """Whether its social posts or its Blog wait for a time."""
    return campaign.scheduled_at is not None or bool(await waiting_articles_by_campaign(db, [campaign.id]))


# ── Steps with the database ──────────────────────────────────────────────────

#: Only to hold the tasks.
_steps: set[asyncio.Task] = set()


async def _in_time(work: Callable[[], Awaitable[T]], seconds: Optional[float] = None) -> T:
    """Do one step, or raise ``_NoAnswer`` after ``seconds``. ``work`` opens its own session.

    In a task of its own: when the database hangs, closing the session hangs
    as well, and a plain timeout would wait for that.
    """
    task = asyncio.ensure_future(work())
    _steps.add(task)
    task.add_done_callback(_step_done)
    try:
        done, _ = await asyncio.wait({task}, timeout=seconds or DB_SECONDS)
        if done:
            return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=LET_GO_SECONDS)
    if task.done() and not task.cancelled() and task.exception() is None:
        return task.result()  # it was ready at the last moment
    raise _NoAnswer


def _step_done(task: asyncio.Task) -> None:
    _steps.discard(task)
    if not task.cancelled():
        task.exception()  # seen, also when nobody waited for it


async def _patiently(step: Callable[[], Awaitable[T]]) -> T:
    """Do a step again while the connection to the database has trouble, for ``RETRY_SECONDS``.

    The step must be safe to repeat: the answer to a commit may be all that was lost.
    """
    clock = asyncio.get_running_loop().time
    until = clock() + RETRY_SECONDS
    for pause in itertools.chain(_RETRY_PAUSES, itertools.repeat(_RETRY_PAUSES[-1])):
        try:
            return await step()
        except Exception as exc:
            if not _may_pass(exc) or clock() + pause > until:
                raise
            logger.warning("media import: the database has trouble (%s)", type(exc).__name__)
        await asyncio.sleep(pause)


def _may_pass(exc: Exception) -> bool:
    """Whether it was the connection, or the state the database was in, and not what we asked."""
    if isinstance(exc, (_NoAnswer, OSError, asyncpg.InterfaceError, sa_exc.InterfaceError, sa_exc.TimeoutError)):
        return True
    if isinstance(exc, sa_exc.DBAPIError):
        if exc.connection_invalidated:
            return True
        exc = exc.orig
    # Connection, deadlock, no room, stopping. The pooler reports its own trouble as an internal error.
    return (getattr(exc, "sqlstate", None) or "")[:2] in ("08", "40", "53", "57", "XX")


# ── What a job's row holds ───────────────────────────────────────────────────
#
# ``result`` has what the person is told, and under names with an underscore
# what only the workers use:
#   _alive   when the worker last wrote, by the clock of the database
#   _stored  the file: bucket, path and, for a Campaign's video, item_id
#   _again   when to delete that file once more, after a failure


def public_result(result: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """A job's result without the workers' own notes."""
    return {k: v for k, v in (result or {}).items() if not k.startswith("_")} or None


async def _now(db: AsyncSession) -> float:
    """The database's clock, which every process shares."""
    return (await db.execute(sa.select(sa.func.now()))).scalar_one().timestamp()


def _noted(key: str) -> sa.ColumnElement[float]:
    return Job.result[key].as_float()


async def _change(db: AsyncSession, job_id: uuid.UUID, statuses: tuple[str, ...], *also: Any, **values: Any) -> bool:
    """Change the job if it has one of these statuses. False when nothing was changed."""
    result = await db.execute(
        sa.update(Job).where(Job.id == job_id, Job.status.in_(statuses), *also).values(**values)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def _ending(result: dict[str, Any]) -> dict[str, Any]:
    return {"status": "complete", "completed_at": utcnow(), "error_details": None, "result": result}


class _OwnJob:
    """A worker's hold on its job. Every change is made in turn, and only while the job is open."""

    def __init__(self, job_id: uuid.UUID, target: Target):
        self.id, self.target = job_id, target
        self.stored: Optional[dict[str, str]] = None
        self.taken = False
        self._done = False
        self._turn = asyncio.Lock()

    @property
    def about(self) -> dict[str, Any]:
        """The Campaign goes in the result: jobs that name one in their own column are read as its writing or publishing."""
        return {"campaign_id": str(self.target.campaign_id)} if self.target.campaign_id else {}

    def notes(self, now: float) -> dict[str, Any]:
        return {**self.about, **({"_stored": self.stored} if self.stored else {}), "_alive": now}

    async def save(self, **values: Any) -> None:
        """Write the notes with a new sign of life. Raises ``_JobTaken`` when the job is not ours any more."""
        await _patiently(partial(self._sign, values))

    async def _sign(self, values: dict[str, Any]) -> None:
        async with self._turn:
            if not self._done:
                await _in_time(partial(self._write, values))

    async def _write(self, values: dict[str, Any]) -> None:
        async with get_session_context() as db:
            if not await _change(db, self.id, _OPEN, result=self.notes(await _now(db)), **values):
                raise _JobTaken
            await db.commit()

    async def will_store(self, bucket: str, path: str, item_id: Optional[uuid.UUID] = None) -> None:
        """Note where the file goes, before it goes there: it is then found again however this process ends."""
        self.stored = {"bucket": bucket, "path": path, **({"item_id": str(item_id)} if item_id else {})}
        await self.save()

    async def complete(self, result: dict[str, Any], add: Optional[Callable[[AsyncSession], Awaitable[dict]]] = None) -> None:
        """End the job. ``add`` makes the last change to the data, which then counts only together with that end."""
        async def once() -> None:
            async with self._turn:
                await _in_time(partial(self._finish, result, add))
                self._done = True

        await _patiently(once)

    async def _finish(self, result: dict[str, Any], add: Optional[Callable[[AsyncSession], Awaitable[dict]]]) -> None:
        async with get_session_context() as db:
            if await self.hold(db) == "complete":
                return  # an earlier try did it, and only its answer was lost
            more = await add(db) if add else {}
            if not await _change(db, self.id, _OPEN, **_ending({**self.about, **result, **more})):
                raise _JobTaken
            await db.commit()

    async def hold(self, db: AsyncSession) -> str:
        """Lock the job's row until the caller commits, before any other row, and return its status.

        Raises ``_JobTaken`` when somebody else made it fail or deleted it.
        """
        row = await db.execute(sa.select(Job.status).where(Job.id == self.id).with_for_update())
        status = row.scalar_one_or_none()
        if status not in (*_OPEN, "complete"):
            raise _JobTaken
        return status

    async def stay_alive(self, work: asyncio.Task) -> None:
        """Write a sign of life now and then. Stops the work when the job was taken from it."""
        while True:
            await asyncio.sleep(ALIVE_SECONDS)
            try:
                await self._sign({})
            except _JobTaken:
                self.taken = True
                work.cancel()
                return
            except Exception as exc:
                # The database is away for a moment. If that lasts, somebody else ends the job, and the next sign tells.
                logger.warning("media import sign of life failed job=%s: %s", self.id, type(exc).__name__)


# ── Opening one ──────────────────────────────────────────────────────────────


async def open_import(db: AsyncSession, target: Target) -> uuid.UUID:
    """Make the job, unless this person has too many. Commits."""
    await db.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"{JOB_TYPE}:{target.user_id}"}
    )
    mine = sa.select(sa.func.count()).select_from(Job).where(Job.user_id == target.user_id, Job.job_type == JOB_TYPE)
    if (await db.execute(mine.where(Job.status.in_(_OPEN)))).scalar_one() >= MAX_OPEN_PER_USER:
        raise StagingRefused(
            "TOO_MANY_IMPORTS",
            f"{MAX_OPEN_PER_USER} files are already being imported. Wait until one of them is done.", 429,
        )
    # The jobs go with their Client, so deleting one gives its imports of today back. That is accepted.
    if (await db.execute(mine.where(Job.created_at > utcnow() - timedelta(days=1)))).scalar_one() >= MAX_PER_DAY:
        raise StagingRefused(
            "DAILY_IMPORT_LIMIT",
            f"{MAX_PER_DAY} files were imported in the last 24 hours, and that is the most for one day. "
            "Go on tomorrow, or upload the files yourself.", 429,
        )
    job = _OwnJob(uuid.uuid4(), target)
    await _add_row(db, job, JOB_TYPE, "pending")
    return job.id


async def _add_row(db: AsyncSession, job: _OwnJob, job_type: str, status: str) -> None:
    db.add(Job(
        id=job.id, job_type=job_type, status=status, client_id=job.target.client_id, user_id=job.target.user_id,
        result=job.notes(await _now(db)),
    ))
    await db.commit()


async def refuse_without_place(db: AsyncSession, campaign_id: uuid.UUID) -> None:
    """Refuse at once when no kind of file fits any more. Which kind it is shows only during the download."""
    if not await has_place_for_image(db, campaign_id) and not await video_assets.has_place_for_video(db, campaign_id):
        raise StagingRefused("MEDIA_FULL", MEDIA_FULL)


# ── Running and stopping ─────────────────────────────────────────────────────

_slots = asyncio.Semaphore(MAX_AT_ONCE)
#: One import at a time for each person, so nobody fills the slots alone. An entry goes when no import uses it.
_turns: "weakref.WeakValueDictionary[uuid.UUID, asyncio.Lock]" = weakref.WeakValueDictionary()
#: Only to hold the tasks and to stop them. Who owns a job is on its row.
_tasks: set[asyncio.Task] = set()


def start(work: Coroutine[Any, Any, None]) -> None:
    """Run an import, or what it leaves to do, in a task of its own.

    Not as a background task of its request: uvicorn waits for those before it
    begins to stop. In a clean context, without the request's session or trace.
    """
    task = contextvars.Context().run(asyncio.get_running_loop().create_task, work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def stop_imports() -> None:
    """Cancel the imports of this process and give them a moment to end their jobs. For the start of a shutdown."""
    tasks = set(_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=STOP_SECONDS)


async def run_media_import(job_id: uuid.UUID, link: SecretStr, target: Target) -> None:
    """Do one import. Never raises, except when the process stops."""
    try:
        with agent_scope():
            await _run(_OwnJob(job_id, target), link)
    except Exception as exc:
        # The job stays open without a sign of life, and the clean-up ends it.
        logger.error("media import could not end job=%s: %s", job_id, error_place(exc))


async def _run(job: _OwnJob, link: SecretStr) -> None:
    work = asyncio.create_task(_import(job, link))
    signs = asyncio.create_task(job.stay_alive(work))
    stopping = False
    try:
        await work
        return
    except asyncio.CancelledError:
        reason, stopping = INTERRUPTED, not job.taken
    except Exception as exc:
        reason = _reason(job.id, exc)
    finally:
        signs.cancel()
        await asyncio.gather(signs, return_exceptions=True)
    await _end(job.id, reason, job.stored)
    if stopping:
        raise asyncio.CancelledError


async def _import(job: _OwnJob, link: SecretStr) -> None:
    target = job.target
    turn = _turns.setdefault(target.user_id, asyncio.Lock())
    # The slot is held until the file is stored: that also bounds the temporary files.
    async with turn, _slots, asyncio.timeout(TURN_SECONDS):
        await job.save(status="in_progress", started_at=utcnow())
        with temporary_file() as file:
            on_type = partial(_check_place, target) if target.campaign_id else None
            found = await download(link.get_secret_value(), file, on_type)
            await (_add_image if found.ext else _add_video)(job, file, found)
    logger.info("media import complete job=%s kind=%s bytes=%d", job.id, found.kind, found.size)


async def _check_place(target: Target, image_ext: Optional[str]) -> None:
    """Whether the Campaign still takes a file of this kind, before the rest of it is downloaded."""
    async def check() -> None:
        async with get_session_context() as db:
            await _campaign(db, target)
            if image_ext and not await has_place_for_image(db, target.campaign_id):
                raise ImportFailed(IMAGES_FULL)
            if not image_ext and not await video_assets.has_place_for_video(db, target.campaign_id):
                raise ImportFailed(VIDEOS_FULL)

    await _in_time(check)


async def _campaign(db: AsyncSession, target: Target, *, keep_lock: bool = False) -> Campaign:
    """The Campaign, when a file may still be added to it.

    ``keep_lock``: a week plan cannot be approved until the caller commits.
    Otherwise nothing stays locked and no transaction stays open.
    """
    from app.routers.plan_post_guard import refuse_if_plan_post_locked

    campaign = await get_campaign(db, target.campaign_id)
    if campaign is None:
        raise ImportFailed(CAMPAIGN_DELETED)
    problem = await target.problem(db, campaign)
    if problem:
        raise ImportFailed(problem)
    await refuse_if_plan_post_locked(db, campaign)
    if not keep_lock:
        await db.commit()
    return campaign


# ── Images ───────────────────────────────────────────────────────────────────


async def _add_image(job: _OwnJob, file: BinaryIO, found: Found) -> None:
    from app.routers.images import BUCKET

    data, target = await read_image(file, found), job.target
    if target.campaign_id is not None:
        path = _image_path(target.client_id, "image", found.ext)
        await job.will_store(BUCKET, path)
        await _image_into_campaign(job, data, path, problem=target.problem)
        return
    staged_id = uuid.uuid4()
    await job.will_store(
        media_staging.IMAGE_BUCKET, media_staging.staged_image_path(target.client_id, staged_id, "image", found.ext)
    )
    staged = await media_staging.stage_image(
        client_id=target.client_id, user_id=target.user_id, filename=f"image{found.ext}", file_bytes=data,
        ext=found.ext, staged_id=staged_id,
    )
    await job.complete({
        "kind": "image", "byte_size": found.size, "media_token": staged.token,
        "expires_at": staged.expires_at.isoformat(),
    })


def _image_path(client_id: uuid.UUID, stem: str, ext: str) -> str:
    return f"{client_id}/{uuid.uuid4()}_{stem}{ext}"


async def _image_into_campaign(
    job: _OwnJob, data: bytes, path: str, *, problem: Optional[Callable] = None, upload_id: Optional[str] = None
) -> MediaItem:
    """Store an image publicly and add it to the Campaign. ``path`` is on the job already."""
    from app.routers.images import BUCKET

    async with asyncio.timeout(IMAGE_STORE_SECONDS):
        await supabase_storage.upload_file(BUCKET, path, data, public=True)
    url, added = supabase_storage.public_object_url(BUCKET, path), []

    async def add(db: AsyncSession) -> dict[str, Any]:
        item = await append_campaign_image(db, job.target.campaign_id, url, problem=problem, upload_id=upload_id)
        if item.url != url:
            raise _AlreadyThere(item)
        added.append(item)
        return {"media_id": str(item.id)}

    await job.complete({"kind": "image", "byte_size": len(data)}, add)
    return added[-1]  # of the try that counted


async def add_uploaded_image(target: Target, data: bytes, ext: str, name: str, upload_id: str) -> MediaItem:
    """Add a checked image an agent uploaded to its Campaign. The same image when that was done before.

    It has a job of its own for as long as this takes, so the public file is
    found again if the process ends in between. Raises ``StagingRefused`` or
    the route guards' ``HTTPException``.
    """
    from app.routers.images import BUCKET, _slugify_filename

    job = _OwnJob(uuid.uuid4(), target)
    path = _image_path(target.client_id, _slugify_filename(Path(name).stem), ext)
    job.stored = {"bucket": BUCKET, "path": path}

    async def open_job() -> None:
        async with get_session_context() as db:
            await _add_row(db, job, UPLOAD_JOB_TYPE, "in_progress")

    async def known() -> Optional[MediaItem]:
        async with get_session_context() as db:
            return await confirmed_item(db, target.campaign_id, upload_id)

    await _in_time(open_job)
    try:
        return await _image_into_campaign(job, data, path, upload_id=upload_id)
    except BaseException as exc:
        # The commit's answer may be all that was lost: ``_end`` reads the job again before it deletes anything.
        try:
            await _end(job.id, INTERRUPTED, job.stored)
        except Exception as trouble:
            logger.error("image upload could not end job=%s: %s", job.id, error_place(trouble))
        if isinstance(exc, _AlreadyThere):
            return exc.item
        if not isinstance(exc, Exception) or isinstance(exc, (StagingRefused, HTTPException)):
            raise
        item = await _in_time(known)
        if item is not None:
            return item
        if isinstance(exc, (httpx.HTTPError, TimeoutError, _JobTaken, _NoAnswer)):
            raise StagingRefused("STORAGE_UNAVAILABLE", _reason(job.id, exc, NOT_STORED), 503) from exc
        raise


# ── Videos ───────────────────────────────────────────────────────────────────


async def _add_video(job: _OwnJob, file: BinaryIO, found: Found) -> None:
    container, target = await video_container(file, found.size), job.target
    mime_type = next(m for m, c in VIDEO_UPLOAD_MIME_TYPES.items() if c == container)
    upload = {"filename": f"video.{container}", "byte_size": found.size, "content_type": mime_type}
    if target.campaign_id is None:
        owner = {"client_id": target.client_id, "user_id": target.user_id}
        signed = await media_staging.sign_video(**owner, **upload)
        pending = media_staging.read_token(signed.upload_token, **owner)
        await job.will_store(pending.bucket, pending.path)
        await _send(job, file, found.size, mime_type)
        video = await _checked(lambda: media_staging.confirm_video(staged=pending, staged_id=signed.staged_id))
        await job.complete({
            **_video_facts(video.facts), "media_token": video.token, "expires_at": video.expires_at.isoformat(),
        })
        return

    item_id = uuid.uuid4()
    bucket, path = video_assets.VIDEO_BUCKET, video_assets.object_path(target.campaign_id, item_id, container)
    await job.will_store(bucket, path, item_id)

    async def sign() -> MediaItem:
        async with get_session_context() as db:
            return (await video_assets.sign_video_upload(db, await _campaign(db, target), item_id=item_id, **upload))[0]

    item = await _in_time(sign, DB_AND_STORAGE_SECONDS)
    await _send(job, file, found.size, mime_type)
    facts = await _checked(lambda: video_assets.verify_stored_video(bucket, path, declared_bytes=found.size))

    async def confirm() -> MediaItem:
        async with get_session_context() as db:
            await job.hold(db)
            # Every rule once more, under the locks that also stop a change: the week plan, the media, the Campaign.
            campaign = await _campaign(db, target, keep_lock=True)
            return await video_assets.confirm_video_upload(db, campaign, item, problem=target.problem, facts=facts)

    # Safe to repeat: a video that is ready is returned as it is.
    item = await _patiently(partial(_in_time, confirm, DB_AND_STORAGE_SECONDS))
    await job.complete(_media_facts(item))


async def _send(job: _OwnJob, file: BinaryIO, size: int, mime_type: str) -> None:
    async with asyncio.timeout(STORE_SECONDS):
        await supabase_storage.upload_from_file(job.stored["bucket"], job.stored["path"], file, size, mime_type)


async def _checked(check: Callable[[], Awaitable[Any]]) -> Any:
    """The stored video's check, again after a storage error that may pass."""
    for pause in _CHECK_PAUSES:
        try:
            return await check()
        except VideoUploadRefused as exc:
            if not exc.retryable:
                raise
        await asyncio.sleep(pause)
    return await check()


def _video_facts(meta: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "video", **{k: meta.get(k) for k in ("byte_size", "duration_seconds", "width", "height")}}


def _media_facts(item: MediaItem) -> dict[str, Any]:
    return {**_video_facts(item.meta or {}), "media_id": str(item.id)}


# ── Why it failed ────────────────────────────────────────────────────────────


def _reason(job_id: uuid.UUID, exc: Exception, otherwise: Optional[str] = None) -> str:
    """The plain reason for the person. Trouble on our side is logged as what it is. Never raises."""
    try:
        text, ours = _explain(exc)
    except Exception:
        text, ours = UNEXPECTED, error_place(exc)
    if ours:
        logger.error("media import failed job=%s: %s", job_id, ours)
    return otherwise if otherwise and text in (UNEXPECTED, INTERRUPTED) else text


def _explain(exc: Exception) -> tuple[str, Optional[str]]:
    if isinstance(exc, ImportFailed):
        return str(exc), exc.alarm
    if isinstance(exc, _JobTaken):
        return INTERRUPTED, None
    code, message = None, ""
    if isinstance(exc, (VideoUploadRefused, StagingRefused)):
        code, message = exc.code, exc.message
    elif isinstance(exc, HTTPException):
        code, message = exc.detail["error"]["code"], exc.detail["error"]["message"]
    if code in _TEXTS:
        return _TEXTS[code], None
    if code in _PLAIN_CODES:
        return message, None
    if code == "VIDEO_TOO_LARGE":
        return too_large(), None
    if code is None and not isinstance(exc, (httpx.HTTPError, TimeoutError, *_NOT_CONFIGURED)):
        return UNEXPECTED, error_place(exc)
    # What is left is Storage.
    if isinstance(exc, _NOT_CONFIGURED) or not supabase_storage.storage_configured():
        return NOT_SET_UP, "Storage is not configured (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)"
    refused = supabase_storage.lasting_refusal(exc)
    if refused:
        return REFUSED, f"Storage refused the file for good with {refused}: compare its limits with ours"
    logger.warning("media import: storage trouble (%s)", code or type(exc).__name__)
    return NOT_STORED, None


# ── Ending a job, and cleaning up ────────────────────────────────────────────


async def _end(
    job_id: uuid.UUID, reason: str, stored: Optional[dict[str, str]] = None, *, lost_before: Optional[float] = None
) -> bool:
    """End a job that cannot go on, for its worker and for the clean-up. False when there was nothing to end.

    Failed, and what it stored is deleted. But complete when the video is in
    the Campaign already and only the last step was missing. ``lost_before``:
    only a job whose last sign of life is older than that. A worker tries for
    a while when the database is away, so its reason is not lost; the clean-up
    comes again anyway.
    """
    step = _in_time if lost_before is not None else lambda work: _patiently(partial(_in_time, work))

    async def look() -> tuple[Optional[Job], float]:
        async with get_session_context() as db:
            return await db.get(Job, job_id), await _now(db)

    job, now = await step(look)
    if job is None:
        # Its Client or account was deleted, so nothing can be noted any more: this process deletes both times.
        if stored:
            await _take_back(stored)
            start(_take_back_later(stored))
        return False
    if job.status in _OPEN:
        stored, about = stored or (job.result or {}).get("_stored"), public_result(job.result) or {}
        still = (sa.func.coalesce(_noted("_alive"), 0.0) < lost_before,) if lost_before is not None else ()
        video = await step(partial(_ready_video, stored))
        values = _ending({**about, **_media_facts(video)}) if video else {
            "status": "failed", "completed_at": utcnow(), "error_details": reason,
            "result": {**about, **({"_stored": stored, "_again": now + LATE_SECONDS} if stored else {})} or None,
        }

        async def claim() -> bool:
            async with get_session_context() as db:
                ended = await _change(db, job_id, _OPEN, *still, **values)
                await db.commit()
            return ended

        if not await step(claim):
            # Somebody was faster. The worker looks again at how it ended; the clean-up leaves it to them.
            return False if still else await _end(job_id, reason, stored)
        if video:
            return True
    elif job.status != "failed":
        return False
    if stored:
        await _clean(job_id, stored)
    return True


async def _clean(job_id: uuid.UUID, stored: dict[str, str], *, last: bool = False) -> None:
    """Delete what a failed job stored. ``last`` clears its note, once the file is known to be gone."""
    gone = await _take_back(stored)
    video = await _in_time(partial(_ready_video, stored))

    async def note() -> None:
        async with get_session_context() as db:
            job = await db.get(Job, job_id)
            if job is None:
                return
            result = public_result(job.result)
            if video:  # it became ready between the look and the claim
                await _change(db, job_id, ("failed",), **_ending({**(result or {}), **_media_facts(video)}))
            elif gone:
                await _change(db, job_id, ("failed",), result=result)
            else:
                again = {**job.result, "_again": await _now(db) + LATE_SECONDS}
                await _change(db, job_id, ("failed",), result=again)
            await db.commit()

    if video or last:
        await _in_time(note)


async def _ready_video(stored: Optional[dict[str, str]]) -> Optional[MediaItem]:
    """The Campaign's video, when it is already one."""
    if not stored or not stored.get("item_id"):
        return None
    async with get_session_context() as db:
        item = await db.get(MediaItem, uuid.UUID(stored["item_id"]))
    return item if item is not None and not video_assets.is_pending(item) else None


async def _take_back(stored: dict[str, str]) -> bool:
    """Remove a file, and the row of a video that is not ready. True when the file is gone.

    A video that is ready stays, file and row. No signed upload was handed
    out, so the row of one that is not need not stay.
    """
    if stored.get("item_id") and not await _in_time(partial(_drop_row, uuid.UUID(stored["item_id"]))):
        return False
    return await supabase_storage.remove_object(stored["bucket"], stored["path"])


async def _drop_row(item_id: uuid.UUID) -> bool:
    """Delete the row of a video that is not ready. False when the video is ready."""
    async with get_session_context() as db:
        item = await db.get(MediaItem, item_id)
        if item is not None:
            await lock_campaign_media(db, item.campaign_id)
            item = await db.get(MediaItem, item.id, populate_existing=True)
        if item is not None:
            if not video_assets.is_pending(item):
                return False
            await db.delete(item)
            await db.commit()
    return True


async def _take_back_later(stored: dict[str, str]) -> None:
    await asyncio.sleep(LATE_SECONDS)
    await _take_back(stored)


#: The open jobs with an old sign of life that the last run saw, and that sign.
_silent: dict[uuid.UUID, float] = {}


async def fail_interrupted_imports() -> int:
    """End the imports whose worker is gone, and delete once more what failed ones stored. Returns how many it ended.

    Only when two runs in a row saw the same old sign: after an outage, or on
    a machine that slept, this may look before the workers can sign again.
    """
    global _silent
    before, _silent = _silent, {}  # a run that fails remembers nothing

    async def look() -> tuple[float, list, list]:
        async with get_session_context() as db:
            now, sign = await _now(db), sa.func.coalesce(_noted("_alive"), 0.0)
            ours = Job.job_type.in_(IMPORT_JOB_TYPES)
            # Two lists, so files that Storage cannot delete now never keep an interrupted job open.
            silent = sa.select(Job.id, sign).where(ours, Job.status.in_(_OPEN), sign < now - LOST_SECONDS)
            left = sa.select(Job.id, Job.result).where(ours, Job.status == "failed", _noted("_again") <= now)
            return (
                now - LOST_SECONDS,
                (await db.execute(silent.order_by(Job.created_at).limit(RECOVERY_BATCH))).all(),
                (await db.execute(left.order_by(_noted("_again")).limit(RECOVERY_BATCH))).all(),
            )

    lost_before, silent, left = await _in_time(look)
    _silent = {job_id: sign for job_id, sign in silent}
    ended = 0
    for job_id, sign in silent:
        if before.get(job_id) == sign:
            with _logged(job_id):
                ended += await _end(job_id, INTERRUPTED, lost_before=lost_before)
    for job_id, result in left:
        with _logged(job_id):
            await _clean(job_id, result["_stored"], last=True)
    return ended


@contextmanager
def _logged(job_id: uuid.UUID) -> Iterator[None]:
    """One job that makes trouble does not hold back the others."""
    try:
        yield
    except Exception as exc:
        logger.error("media import clean-up failed job=%s: %s", job_id, error_place(exc))
