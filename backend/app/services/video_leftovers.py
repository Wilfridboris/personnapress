"""Stored videos that no row knows any more (Epic 29 retro FN-5, Story 36-9).

A cancelled upload can still land after its row is gone. Such a file would
stay for ever, so an hourly run looks for it. A run that is wrong about this
deletes videos customers need, so it holds back unless everything is clear:

- it deletes only while the 7-day rule is on (``video_retention.rule_active``,
  which also asks that database and storage are one project);
- at least half of the Campaign folders in storage must be Campaigns of this
  database (``MIN_KNOWN_SHARE``): otherwise this is another or an old database;
- a file must be older than ``MIN_AGE``: after a restored backup, which does
  not know the newest videos, there is time to notice;
- a file that any row names, or whose name is the id of a row that is not a
  deleted video, stays;
- at most ``MAX_DELETED`` files go per run.

``find_leftovers`` only reads. ``sweep_orphan_video_objects`` deletes.
"""

from __future__ import annotations

import logging
import random
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import sentry_sdk
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import Campaign, MediaItem
from app.integrations import supabase_storage
from app.services import storage_project, video_retention
from app.services.video_assets import VIDEO_BUCKET, _parse_time, utc_now
from app.services.video_removed import is_removed_meta

logger = logging.getLogger(__name__)

MIN_AGE = timedelta(days=7)
MAX_DELETED = 20
MIN_KNOWN_SHARE = 0.5
#: Campaign folders looked into per run, picked at random: each gets its turn, however many there are.
MAX_FOLDERS = 200
PAGE_SIZE = 100
#: Most pages read of the list of folders, and of one folder.
MAX_PAGES = 500
MAX_PAGES_PER_FOLDER = 10
_ID_CHUNK = 1000

NOT_SAME_PROJECT = "another project"
NOT_CONFIGURED = "no storage"
NOT_LISTED = "storage could not be listed"
UNKNOWN_FOLDERS = "most Campaign folders are not in this database"

_VIDEO_NAME = re.compile(r"([0-9a-f-]{36})\.[a-z0-9]+")
_reported_unknown_folders = False


@dataclass
class Leftovers:
    """What one look at the storage found."""

    #: Why nothing may be deleted, whatever was found. None when nothing speaks against it.
    held_back: Optional[str] = None
    folders: int = 0
    known_folders: int = 0
    looked_into: int = 0
    #: Path and size of every file nobody needs.
    files: list[tuple[str, int]] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(size for _, size in self.files)


def _as_id(text) -> Optional[uuid.UUID]:
    try:
        found = uuid.UUID(str(text))
    except ValueError:
        return None
    return found if str(found) == text else None


async def _pages(prefix: str, most: int):
    for page in range(most):
        entries = await supabase_storage.list_objects_page(
            VIDEO_BUCKET, prefix, limit=PAGE_SIZE, offset=page * PAGE_SIZE
        )
        for entry in entries:
            if isinstance(entry, dict) and entry.get("name"):
                yield entry
        if len(entries) < PAGE_SIZE:
            return
    logger.warning("leftover videos: a list in storage has more than %d pages", most)


async def _campaign_folders() -> list[uuid.UUID]:
    """The Campaign folders of the bucket. Clip exports and staged media have folders and sweeps of their own."""
    found = {_as_id(entry["name"]) async for entry in _pages("", MAX_PAGES) if entry.get("id") is None}
    return sorted(found - {None})


async def _count_known(db: AsyncSession, folders: list[uuid.UUID]) -> int:
    known = 0
    for at in range(0, len(folders), _ID_CHUNK):
        known += (
            await db.execute(sa.select(sa.func.count()).where(Campaign.id.in_(folders[at:at + _ID_CHUNK])))
        ).scalar_one()
    await db.rollback()
    return known


async def _old_files(folder: uuid.UUID, now: datetime) -> list[tuple[str, int]]:
    """The videos in one folder that are older than ``MIN_AGE``, with their sizes."""
    files = []
    async for entry in _pages(str(folder), MAX_PAGES_PER_FOLDER):
        name, stored_at = entry["name"], _parse_time(entry.get("created_at"))
        changed_at = _parse_time(entry.get("updated_at")) or stored_at
        # Every video we store is named by an id: anything else was not put there by this code.
        named = _VIDEO_NAME.fullmatch(name)
        if entry.get("id") is None or named is None or _as_id(named[1]) is None:
            continue
        if stored_at is None or max(stored_at, changed_at) > now - MIN_AGE:
            continue
        size = (entry.get("metadata") or {}).get("size")
        files.append((f"{folder}/{name}", size if isinstance(size, int) and size > 0 else 0))
    return files


async def _nobody_needs(db: AsyncSession, folder: uuid.UUID, files: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """The files among these that no row names. Ends its transaction."""
    if not files:
        return []
    paths = [path for path, _ in files]
    ids = {path: _as_id(_VIDEO_NAME.fullmatch(path.split("/", 1)[1])[1]) for path in paths}
    rows = (
        await db.execute(
            sa.select(MediaItem.id, MediaItem.url, MediaItem.meta).where(
                sa.or_(
                    MediaItem.campaign_id == folder,
                    MediaItem.id.in_(list(ids.values())),
                    MediaItem.meta["storage_path"].astext.in_(paths),
                )
            )
        )
    ).all()
    await db.rollback()
    named = {(row.meta or {}).get("storage_path") for row in rows}
    in_use = {row.id for row in rows if not is_removed_meta(row.meta)}
    addresses = [row.url or "" for row in rows]
    return [
        (path, size) for path, size in files
        if path not in named and ids[path] not in in_use and not any(path in address for address in addresses)
    ]


async def find_leftovers(db: AsyncSession, now: Optional[datetime] = None, *, max_folders: int = MAX_FOLDERS) -> Leftovers:
    """Look for videos that no row knows. Reads only, and holds no transaction while storage answers."""
    now = now or utc_now()
    found = Leftovers()
    if not supabase_storage.storage_configured():
        found.held_back = NOT_CONFIGURED
        return found
    if not storage_project.same_project():
        found.held_back = NOT_SAME_PROJECT
        return found
    await db.rollback()
    try:
        folders = await _campaign_folders()
    except Exception as exc:
        logger.warning("leftover videos: could not list the folders: %s", type(exc).__name__)
        found.held_back = NOT_LISTED
        return found
    found.folders = len(folders)
    if not folders:
        return found
    found.known_folders = await _count_known(db, folders)
    if found.known_folders < 1 or found.known_folders < found.folders * MIN_KNOWN_SHARE:
        found.held_back = UNKNOWN_FOLDERS
        return found
    for folder in random.sample(folders, min(max_folders, len(folders))):
        try:
            files = await _old_files(folder, now)
        except Exception as exc:
            logger.warning("leftover videos: could not list a folder: %s", type(exc).__name__)
            continue
        found.looked_into += 1
        found.files += await _nobody_needs(db, folder, files)
    return found


async def sweep_orphan_video_objects(
    db: AsyncSession, now: Optional[datetime] = None, *, max_folders: int = MAX_FOLDERS
) -> int:
    """Delete videos that no row knows, ``MAX_DELETED`` at most. Returns how many went.

    While the 7-day rule is off, or something is not plausible, it only counts.
    """
    now = now or utc_now()
    found = await find_leftovers(db, now, max_folders=max_folders)
    if found.held_back == UNKNOWN_FOLDERS:
        _report_unknown_folders(found)
    deletes = found.held_back is None and video_retention.rule_active(now)
    removed = removed_bytes = 0
    for path, size in found.files[:MAX_DELETED] if deletes else ():
        # Asked again right before: the list may be minutes old.
        if not await _nobody_needs(db, uuid.UUID(path.split("/", 1)[0]), [(path, size)]):
            continue
        if await supabase_storage.remove_object(VIDEO_BUCKET, path):
            removed += 1
            removed_bytes += size
    if found.files:
        logger.info(
            "leftover videos (%s): found=%d (%d bytes) in %d of %d folders; removed=%d (%d bytes)",
            "deleting" if deletes else "counting only", len(found.files), found.size, found.looked_into, found.folders,
            removed, removed_bytes,
        )
    return removed


def _report_unknown_folders(found: Leftovers) -> None:
    global _reported_unknown_folders
    logger.error(
        "leftover videos: only %d of %d Campaign folders are in this database, nothing is deleted",
        found.known_folders, found.folders,
    )
    if not _reported_unknown_folders:
        _reported_unknown_folders = True
        sentry_sdk.capture_message(
            "Leftover videos: most Campaign folders in storage are not in this database. Nothing was deleted.",
            level="error",
        )
