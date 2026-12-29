"""Which posted videos would be deleted, when, and how much space that frees (Story 36-9).

Reads only. Every database transaction of this script is read only, so the
database itself refuses a write. Storage is asked for lists of files, for the
count of leftovers at the end, and for nothing else. Run from the backend/
directory:

    python -m scripts.video_retention_preview                       # with the settings of this server
    python -m scripts.video_retention_preview --release 2027-01-31  # as if the rule began on that day
    python -m scripts.video_retention_preview --release 2027-01-31 --list 50

While the rule is off it says so, and counts as if the next run noted every
video that nothing needs any more.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import get_session_context
from app.db.repositories.models import Campaign, Client, Clip, MediaItem
from app.services import video_leftovers
from app.services import video_retention as retention
from app.services.clipping import clip_export
from app.services.video_assets import utc_now

#: What the reasons of ``video_retention`` mean, for the person who reads this.
WHY_KEPT = {
    retention.NEVER_POSTED: "never posted",
    retention.POST_PENDING: "a post with it is not out yet",
    retention.POST_FAILED: "a post with it failed",
    retention.NO_POST_TIME: "the time of a post is not known",
    retention.PUBLISH_OPEN: "a publish of the Campaign runs or waits",
    retention.RESULT_UNKNOWN: "the result of a publish is not known",
    retention.SENT_UNCLEAR: "it is not certain that this video was the one that was sent",
    retention.FILE_UNCLEAR: "the file is not where a Campaign video is kept",
    retention.FILE_SHARED: "another video uses the same file",
}
PAGE = 200
#: The preview looks into every folder, where a run takes a part of them.
ALL_FOLDERS = 100_000


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:,.1f} MB"


def plain(text) -> str:
    """A name on one line of the console, whatever a customer typed."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(text))


def _read_only(session, transaction, connection) -> None:
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")


async def preview(db: AsyncSession, now: datetime, release: Optional[datetime] = None, show: int = 20) -> list[str]:
    """The report, line by line. ``release``: count as if the rule began then."""
    await db.rollback()
    sa.event.listen(db.sync_session, "after_begin", _read_only)
    try:
        return [*await _videos(db, now, release, show), *await _leftovers(db, now)]
    finally:
        await db.rollback()
        sa.event.remove(db.sync_session, "after_begin", _read_only)


async def _videos(db: AsyncSession, now: datetime, release: Optional[datetime], show: int) -> list[str]:
    active = retention.rule_active(now)
    real = active and release is None
    start = release or retention.starts_at() or now
    going: list[tuple[datetime, retention.ScannedVideo]] = []
    kept, kept_bytes = Counter(), Counter()
    async for video in retention.scan_videos(db, now, start if real else None):
        found = video.verdict
        if found.settled:
            going.append((found.delete_at or retention.expected_delete_at(found, now, start), video))
        else:
            kept[found.reason] += 1
            kept_bytes[found.reason] += video.size
    going.sort(key=lambda pair: (pair[0], pair[1].verdict.last_posted_at))

    names, exports, exports_bytes = {}, 0, 0
    for at in range(0, len(going), PAGE):
        ids = [video.item_id for _, video in going[at:at + PAGE]]
        for item_id, meta, client in (await db.execute(
            sa.select(MediaItem.id, MediaItem.meta, Client.name)
            .join(Campaign, Campaign.id == MediaItem.campaign_id).join(Client, Client.id == Campaign.client_id)
            .where(MediaItem.id.in_(ids))
        )).all():
            names[item_id] = (plain(client), plain((meta or {}).get("filename") or "no file name"))
        for export in (await db.execute(
            sa.select(Clip.export)
            .where(Clip.video_media_item_id.in_(ids), Clip.export_state == clip_export.STATE_EXPORTED)
        )).scalars():
            size = (export or {}).get("declared_bytes")
            exports += 1
            exports_bytes += size if isinstance(size, int) and size > 0 else 0

    lines = []
    if active:
        lines.append(f"The rule is ON. It began at {retention.starts_at():%Y-%m-%d %H:%M} UTC.")
    else:
        lines.append(f"The rule is OFF now ({retention.why_inactive()}): nothing is deleted.")
    if not real:
        lines.append(f"This is how it would count from {max(start, now):%Y-%m-%d %H:%M} UTC.")
    days = retention.retention_days()
    waiting = sum(video.verdict.delete_at is not None for _, video in going)
    lines += [
        f"A video goes {days} days after nothing needs it any more.",
        f"Would be deleted: {len(going)} videos, {megabytes(sum(video.size for _, video in going))}.",
        f"With up to {exports} clip exports they were copied from, {megabytes(exports_bytes)}.",
    ]
    if real:
        lines.append(f"{waiting} of them have their date already, {len(going) - waiting} get it with the next run.")
    for day, count in sorted(Counter(at.date() for at, _ in going).items())[:14]:
        lines.append(f"  from {day}: {count}")
    for at, video in going[:max(show, 0)]:
        client, name = names.get(video.item_id, ("", ""))
        lines.append(
            f"  {at:%Y-%m-%d %H:%M}  last posted {video.verdict.last_posted_at:%Y-%m-%d}  "
            f"{megabytes(video.size)}  {client}: {name}  campaign={video.campaign_id} video={video.item_id}"
        )
    if len(going) > max(show, 0):
        lines.append(f"  and {len(going) - max(show, 0)} more. Use --list to see more of them.")
    lines.append(f"Would stay: {sum(kept.values())} videos, {megabytes(sum(kept_bytes.values()))}.")
    lines += [f"  {WHY_KEPT.get(reason, reason)}: {count}, {megabytes(kept_bytes[reason])}" for reason, count in kept.most_common()]
    return lines


async def _leftovers(db: AsyncSession, now: datetime) -> list[str]:
    found = await video_leftovers.find_leftovers(db, now, max_folders=ALL_FOLDERS)
    if found.held_back:
        return [f"Files in storage that no video names: not counted, and none is deleted ({found.held_back})."]
    return [
        f"Files in storage that no video names, older than {video_leftovers.MIN_AGE.days} days: "
        f"{len(found.files)}, {megabytes(found.size)}, in {found.looked_into} of {found.folders} Campaign folders. "
        f"While the rule is on, up to {video_leftovers.MAX_DELETED} of them go per run."
    ]


async def run(release: Optional[str], show: int) -> None:
    now = utc_now()
    start = retention.parse_start(release) if release else None
    if release and start is None:
        raise SystemExit("The release date cannot be read, or is too early. Use a date such as 2027-01-31.")
    async with get_session_context() as db:
        for line in await preview(db, now, start, show):
            print(line)


if __name__ == "__main__":
    # A console that cannot show a character gets its code instead of an error.
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--release", metavar="YYYY-MM-DD", help="count as if the rule began on this day (UTC)")
    parser.add_argument("--list", type=int, default=20, metavar="N", help="how many videos to list (20)")
    options = parser.parse_args()
    asyncio.run(run(options.release, options.list))
