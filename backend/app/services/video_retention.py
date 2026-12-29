"""Videos are deleted 7 days after nothing needs them any more (Story 36-9).

``verdict`` is the rule. A video is *done* only when nothing speaks against it:

- it is ready, and its file is where this Campaign's videos are kept, named by
  no other row;
- a published post really sent it (``sent_media``), and every included post
  that has it chosen is published, with the time it went out (a platform taken
  out of the Campaign does not count);
- no post of the Campaign is being published or has an unknown result;
- the Campaign has no publish that runs or waits.

The first run that finds a video done notes that moment on it (``done_since``).
The file may go ``VIDEO_RETENTION_DAYS`` after the latest of that moment, the
last post and the release date. When the video stops being done, or the rule is
not active (switched off, before its start date, no storage, or a storage that
is not this database's), the next run takes the note off again.

Every active run that still finds the video done confirms the note
(``done_seen``). One that no run confirmed for ``NOTE_FRESH`` does not count:
nobody was looking in between (a server that was down, a restored backup), so
the page shows no date and the next run starts the days again. The note also
keeps the number of days that was promised (``done_days``): a lower setting
never brings a date forward. So whatever happened before, a customer sees the
date for the full 7 days (``deletion_dates``) before anything goes.

The rule is asked first in a scan of all videos, which only counts, and again
under the locks of the Campaign, which decides. Everything else keeps the
video, and the hourly log says how many were kept, why, and how much space
they take.

Deleting is two steps. First the row is marked ``removed`` and committed: from
then on no post can use the video. Then the file is deleted. ``storage_path``
stays on the row until the file is known to be gone, so a failed deletion, or
a process that stops between the two steps, is picked up by the next run.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Iterable, Optional

import sentry_sdk
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.db.repositories.campaign_posts import (
    CONFIRMED_LIVE_KEY,
    SENT_MEDIA_KEY,
    format_uses_media,
    pick_active_campaign_post,
)
from app.db.repositories.jobs import (
    get_campaign_ids_with_live_publish_job,
    get_last_publish_results_for_campaigns,
    is_reached_result,
)
from app.db.repositories.media_items import VIDEO_MEDIA_TYPE, lock_campaign_media
from app.db.repositories.models import Campaign, CampaignPost, Clip, MediaItem, PostFormat
from app.integrations import supabase_storage
from app.services import storage_project
from app.services.clipping import clip_export
from app.services.confirm_live import platforms_with_unknown_result
from app.services.post_formats import is_platform_included
from app.services.video_assets import STATUS_READY, VIDEO_BUCKET, _parse_time, object_prefix, utc_now
from app.services.video_publish import leg_publish_in_flight
from app.services.video_removed import STATUS_REMOVED, is_removed

logger = logging.getLogger(__name__)

#: Videos deleted per run, and failed file deletions tried again per run.
RETENTION_BATCH = 20
#: Videos tried per run. More than the batch, so that a few that fail do not hold up the others.
RETENTION_MAX_TRIES = 60
#: Videos per run that get the moment since when nothing needs them. The rest follow an hour later.
RETENTION_NOTES = 500
SCAN_PAGE = 200
#: How long a run waits for a Campaign somebody is changing. After that the video stays until the next run.
MEDIA_LOCK_TIMEOUT = "3s"
_LOCK_NOT_AVAILABLE = "55P03"
#: The customer is told 7 days. A lower setting must not break that promise.
MIN_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 3650
#: The day the rule was written. An earlier start date is a slip of the pen, not a release date.
RULE_WRITTEN_ON = datetime(2026, 12, 28, tzinfo=timezone.utc)
_LAST_START = datetime(2100, 1, 1, tzinfo=timezone.utc)
#: ``meta`` of a video: since when nothing needs it, when a run saw that last, and after how many days it
#: goes. Written and taken off by the hourly run only.
DONE_SINCE_KEY = "done_since"
DONE_SEEN_KEY = "done_seen"
DONE_DAYS_KEY = "done_days"
NOTE_KEYS = (DONE_SINCE_KEY, DONE_SEEN_KEY, DONE_DAYS_KEY)
#: A note that no run confirmed for this long does not count. The cleanup runs every hour.
NOTE_FRESH = timedelta(hours=3)
#: A post that went out is recorded as published within moments of its last step. Much later means that a
#: later run found the record of an earlier one, whose selection may have been another.
STAMPED_LATER = timedelta(minutes=5)
#: A marked file that is still stored after this long is reported.
FILE_OVERDUE = timedelta(days=1)

# Why a video is kept, and ``DUE`` when it is not.
DUE = "due"
WAITING = "waiting"  # Done, with the day on which it goes.
DONE = "done"  # Done, and it has no note that counts yet.
NEVER_POSTED = "never_posted"
POST_PENDING = "post_pending"
POST_FAILED = "post_failed"
NO_POST_TIME = "no_post_time"
PUBLISH_OPEN = "publish_open"
RESULT_UNKNOWN = "result_unknown"
SENT_UNCLEAR = "sent_unclear"
FILE_UNCLEAR = "file_unclear"
FILE_SHARED = "file_shared"
#: Nothing needs the video any more.
SETTLED = frozenset({DUE, WAITING, DONE})


@dataclass(frozen=True)
class Verdict:
    reason: str
    #: When the video was posted for the last time; only when it is ``SETTLED``.
    last_posted_at: Optional[datetime] = None
    #: When the file may be deleted; only for ``WAITING`` and ``DUE``.
    delete_at: Optional[datetime] = None
    #: The days it stays once nothing needs it; only when it is ``SETTLED``.
    days: Optional[int] = None

    @property
    def due(self) -> bool:
        return self.reason == DUE

    @property
    def settled(self) -> bool:
        return self.reason in SETTLED


@dataclass
class RetentionReport:
    """What one run saw and did."""

    active: bool = False
    counts: Counter = field(default_factory=Counter)
    bytes: Counter = field(default_factory=Counter)
    noted: int = 0
    removed: int = 0
    removed_bytes: int = 0
    files_deleted: int = 0
    files_left: int = 0
    busy: int = 0
    failed: int = 0

    def add(self, reason: str, size: int) -> None:
        self.counts[reason] += 1
        self.bytes[reason] += size


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def retention_days() -> int:
    return min(max(int(settings.VIDEO_RETENTION_DAYS), MIN_RETENTION_DAYS), MAX_RETENTION_DAYS)


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})", re.ASCII)


def parse_start(value: Optional[str]) -> Optional[datetime]:
    """The moment the rule begins, or None when it is not set or cannot be right.

    Only two forms are read: a date (2027-01-31), which means the end of that
    day (UTC), and a time with its zone (2027-01-31T10:00Z).
    """
    text = (value or "").strip()
    try:
        if _DATE.fullmatch(text):
            start = datetime.combine(
                datetime.strptime(text, "%Y-%m-%d").date() + timedelta(days=1), time(), tzinfo=timezone.utc
            )
        elif _MOMENT.fullmatch(text):
            start = _utc(datetime.fromisoformat(text))
        else:
            return None
    except (ValueError, OverflowError):
        return None
    return start if RULE_WRITTEN_ON <= start < _LAST_START else None


def starts_at() -> Optional[datetime]:
    return parse_start(settings.VIDEO_RETENTION_STARTS_AT)


def rule_active(now: datetime) -> bool:
    """Whether videos may be marked, noted and deleted now: the one switch in front of every deletion."""
    start = starts_at()
    return bool(
        settings.VIDEO_RETENTION_ENABLED
        and start is not None
        and now >= start
        and supabase_storage.storage_configured()
        and storage_project.same_project()
    )


# ── The rule ─────────────────────────────────────────────────────────────────


def _value(item) -> str:
    return str(getattr(item, "value", item) or "")


def _meta(row) -> dict:
    meta = getattr(row, "meta", None)
    return meta if isinstance(meta, dict) else {}


def _refs(post) -> set[str]:
    refs = getattr(post, "media_refs", None)
    return {str(ref) for ref in refs} if isinstance(refs, list) else set()


def _stamped_later(post) -> bool:
    """Whether the post went out in an earlier run than the one that recorded it as published."""
    progress = _meta(post).get("publish_progress")
    last = progress[-1] if isinstance(progress, list) and progress else None
    done_at = _parse_time(last.get("done_at")) if isinstance(last, dict) else None
    published_at = getattr(post, "published_at", None)
    return bool(done_at and published_at) and _utc(published_at) - _utc(done_at) > STAMPED_LATER


def sent_media(post) -> Optional[set[str]]:
    """The ids of the media a published post really sent; None when nobody can tell.

    Noted with every attempt since 36-9. An older post sent its selection,
    unless a person confirmed it or a later run found it posted already: the
    selection may have been changed in between.
    """
    meta = _meta(post)
    noted = meta.get(SENT_MEDIA_KEY)
    if isinstance(noted, list):
        return {str(ref) for ref in noted}
    if not format_uses_media(_value(post.post_format)):
        return set()  # a text post that kept the selection of an earlier format
    if noted is not None or meta.get(CONFIRMED_LIVE_KEY) or _stamped_later(post):
        return None
    return _refs(post)


def is_own_file(campaign_id: uuid.UUID, item_id: uuid.UUID, meta: Optional[dict]) -> bool:
    """True when the row names the one file that was stored for this video, and nothing else."""
    meta = meta if isinstance(meta, dict) else {}
    path = meta.get("storage_path")
    return (
        meta.get("storage_bucket") == VIDEO_BUCKET
        and isinstance(path, str)
        and re.fullmatch(rf"{re.escape(object_prefix(campaign_id))}/{re.escape(str(item_id))}\.[a-z0-9]+", path) is not None
    )


def _noted_since(meta: Optional[dict], now: datetime) -> Optional[datetime]:
    """The moment since when nothing needs the video, when a run confirmed it a short while ago."""
    since, seen = (_parse_time((meta or {}).get(key)) for key in (DONE_SINCE_KEY, DONE_SEEN_KEY))
    return since if seen is not None and abs(now - seen) <= NOTE_FRESH else None


def _days(meta: Optional[dict]) -> int:
    """The days that count for this video: a lower setting does not bring a promised date forward."""
    promised = (meta or {}).get(DONE_DAYS_KEY)
    return max(retention_days(), min(promised, MAX_RETENTION_DAYS) if type(promised) is int else 0)


def _reached(results: dict) -> set[str]:
    """The platforms where the last results say that the post is out."""
    return {platform for platform, result in results.items() if is_reached_result(result)}


def verdict(
    *,
    item_id: uuid.UUID,
    campaign,
    meta: Optional[dict],
    posts: Iterable,
    publish_open: bool,
    now: datetime,
    start: Optional[datetime],
    result_unknown: bool = False,
    reached: Iterable[str] = (),
    file_shared: bool = False,
) -> Verdict:
    """Whether this video may be deleted now, and if not, why it stays.

    ``posts`` are all posts of the Campaign. ``publish_open`` says that a
    publish of the Campaign runs or waits, whichever post it is for: with
    several waiting times in one Campaign, any of them keeps the video.
    ``result_unknown`` says that a publish job does not know whether a post
    went out, ``reached`` names the platforms where one did. ``start`` is None
    while the rule is not active.
    """
    posts, wanted = list(posts), str(item_id)
    if result_unknown or any(leg_publish_in_flight(post, include_attempt=True) for post in posts):
        return Verdict(RESULT_UNKNOWN)
    if publish_open or getattr(campaign, "scheduled_at", None) is not None:
        return Verdict(PUBLISH_OPEN)

    published = [(post, sent_media(post)) for post in posts if _value(post.status) == "published"]
    if any(sent is None and wanted in _refs(post) for post, sent in published):
        return Verdict(SENT_UNCLEAR)
    if not any(sent and wanted in sent for _, sent in published):
        return Verdict(NEVER_POSTED)
    by_platform = defaultdict(list)
    for post in posts:
        by_platform[post.platform].append(post)
    for platform, rows in by_platform.items():
        # An old row of a format the platform no longer has is never sent.
        post = pick_active_campaign_post(rows)
        status = _value(post.status)
        if status == "pending" and _value(post.post_format) == PostFormat.feed.value and platform in reached:
            continue  # A plain Post that went out: its row stays pending, only the publish job knows.
        # Also when it is a text post now: switched back, it has the video again.
        if status != "published" and wanted in _refs(post) and is_platform_included(campaign, platform):
            return Verdict(POST_FAILED if status == "failed" else POST_PENDING)
    times = [post.published_at for post, sent in published if wanted in _refs(post) or (sent and wanted in sent)]
    if not all(isinstance(at, datetime) for at in times):
        return Verdict(NO_POST_TIME)
    if not is_own_file(campaign.id, item_id, meta):
        return Verdict(FILE_UNCLEAR)
    if file_shared:
        return Verdict(FILE_SHARED)

    last = max(_utc(at) for at in times)
    done_since = _noted_since(meta, now)
    days = _days(meta)
    if start is None or done_since is None:
        return Verdict(DONE, last, None, days)
    delete_at = max(last, start, done_since) + timedelta(days=days)
    return Verdict(DUE if now >= delete_at else WAITING, last, delete_at, days)


def expected_delete_at(found: Verdict, now: datetime, start: datetime) -> datetime:
    """When a video that is ``DONE`` would go if the next run noted it, or the rule began at ``start``."""
    return max(found.last_posted_at, start, now) + timedelta(days=found.days)


def _size(meta: Optional[dict]) -> int:
    size = (meta or {}).get("byte_size")
    return size if isinstance(size, int) and size > 0 else 0


# ── The scan ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ScannedVideo:
    item_id: uuid.UUID
    campaign_id: uuid.UUID
    size: int
    verdict: Verdict
    #: The row carries ``done_since``.
    noted: bool = False


async def _judge(db: AsyncSession, rows, now: datetime, start: Optional[datetime]) -> list[ScannedVideo]:
    """The verdict for each of these videos (``id``, ``campaign_id``, ``meta``). Takes no lock and writes nothing."""
    campaign_ids = list({row.campaign_id for row in rows})
    campaigns = {
        row.id: row
        for row in (
            await db.execute(
                sa.select(Campaign.id, Campaign.scheduled_at, Campaign.excluded_platforms)
                .where(Campaign.id.in_(campaign_ids))
            )
        ).all()
    }
    posts = defaultdict(list)
    for post in (
        await db.execute(
            sa.select(
                CampaignPost.campaign_id, CampaignPost.platform, CampaignPost.post_format, CampaignPost.status,
                CampaignPost.media_refs, CampaignPost.meta, CampaignPost.published_at, CampaignPost.created_at,
            ).where(CampaignPost.campaign_id.in_(campaign_ids))
        )
    ).all():
        posts[post.campaign_id].append(post)
    publishing = await get_campaign_ids_with_live_publish_job(db, campaign_ids)
    results = await get_last_publish_results_for_campaigns(db, campaign_ids)
    path = MediaItem.meta["storage_path"].astext
    shared = set(
        (
            await db.execute(
                sa.select(path).where(path.in_([(row.meta or {}).get("storage_path") or "" for row in rows]))
                .group_by(path).having(sa.func.count() > 1)
            )
        ).scalars()
    )
    return [
        ScannedVideo(
            row.id, row.campaign_id, _size(row.meta),
            verdict(
                item_id=row.id, campaign=campaigns[row.campaign_id], meta=row.meta, posts=posts[row.campaign_id],
                publish_open=row.campaign_id in publishing, now=now, start=start,
                result_unknown=bool(
                    platforms_with_unknown_result(posts[row.campaign_id], results.get(row.campaign_id, {}))
                ),
                reached=_reached(results.get(row.campaign_id, {})),
                file_shared=(row.meta or {}).get("storage_path") in shared,
            ),
            noted=DONE_SINCE_KEY in (row.meta or {}),
        )
        for row in rows
        if row.campaign_id in campaigns
    ]


async def scan_videos(db: AsyncSession, now: datetime, start: Optional[datetime]):
    """Yield every ready video with its verdict, read page by page. Takes no lock and writes nothing."""
    last_id: Optional[uuid.UUID] = None
    while True:
        query = (
            sa.select(MediaItem.id, MediaItem.campaign_id, MediaItem.meta)
            .where(MediaItem.media_type == VIDEO_MEDIA_TYPE, MediaItem.meta["status"].astext == STATUS_READY)
            .order_by(MediaItem.id)
            .limit(SCAN_PAGE)
        )
        if last_id is not None:
            query = query.where(MediaItem.id > last_id)
        rows = (await db.execute(query)).all()
        if not rows:
            return
        for video in await _judge(db, rows, now, start):
            yield video
        last_id = rows[-1].id


async def deletion_dates(
    db: AsyncSession, items: Iterable[MediaItem], now: Optional[datetime] = None
) -> dict[uuid.UUID, datetime]:
    """When the file of each of these videos goes, for the ones where that is known.

    The same rule as the deletion, so a date is gone as soon as something
    needs the video again.
    """
    noted = [item for item in items if _meta(item).get("status") == STATUS_READY and DONE_SINCE_KEY in _meta(item)]
    now = now or utc_now()
    if not noted or not rule_active(now):
        return {}
    return {
        # A file whose time has come goes with the next run.
        video.item_id: max(video.verdict.delete_at, now)
        for video in await _judge(db, noted, now, starts_at())
        if video.verdict.delete_at is not None
    }


# ── Note, mark, then delete ──────────────────────────────────────────────────


async def _decide_under_locks(
    db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID, now: datetime, start: Optional[datetime]
) -> Optional[tuple[MediaItem, Verdict]]:
    """Ask the rule again with the Campaign's locks held. None when the video is not there any more.

    Lock order: the Campaign's media, the video, the Campaign, its posts, as
    ``delete_video_asset`` does. Only the first lock is waited for, and only
    for a moment. The others are taken at once or not at all: a customer's own
    request never waits in a circle with this one, and whoever changes the
    Campaign now goes first. Publishing starts under the Campaign's lock, so no
    publish can begin between the check and the commit.
    """
    await db.execute(sa.text(f"SET LOCAL lock_timeout = '{MEDIA_LOCK_TIMEOUT}'"))
    await lock_campaign_media(db, campaign_id)

    def held(query):
        return query.with_for_update(nowait=True, key_share=True).execution_options(populate_existing=True)

    item = (
        await db.execute(
            held(sa.select(MediaItem).where(
                MediaItem.id == item_id,
                MediaItem.campaign_id == campaign_id,
                MediaItem.media_type == VIDEO_MEDIA_TYPE,
            ))
        )
    ).scalar_one_or_none()
    campaign = (await db.execute(held(sa.select(Campaign).where(Campaign.id == campaign_id)))).scalar_one_or_none()
    if item is None or campaign is None or (item.meta or {}).get("status") != STATUS_READY:
        return None
    posts = (
        await db.execute(held(sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign_id)))
    ).scalars().all()
    # Read without a lock: a running publish locks its job first and the Campaign after.
    publishing = await get_campaign_ids_with_live_publish_job(db, [campaign_id])
    results = (await get_last_publish_results_for_campaigns(db, [campaign_id])).get(campaign_id, {})
    return item, verdict(
        item_id=item_id, campaign=campaign, meta=item.meta, posts=posts,
        publish_open=bool(publishing), now=now, start=start,
        result_unknown=bool(platforms_with_unknown_result(posts, results)), reached=_reached(results),
        file_shared=await _file_is_shared(db, item),
    )


async def note_done(
    db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID, now: datetime, start: Optional[datetime]
) -> bool:
    """Write on the video that nothing needs it since now. Commits. False when that is not so any more.

    Only the video's own row changes, and only the note: it is no edit of the Campaign.
    """
    found = await _decide_under_locks(db, campaign_id, item_id, now, start)
    if found is None or found[1].reason != DONE:
        await db.rollback()
        return False
    since = max(now, utc_now()).isoformat()  # never earlier than this moment
    note = {DONE_SINCE_KEY: since, DONE_SEEN_KEY: since, DONE_DAYS_KEY: found[1].days}
    await db.execute(
        sa.update(MediaItem)
        .where(MediaItem.id == item_id)
        .values(meta=MediaItem.meta.op("||")(sa.cast(note, MediaItem.meta.type)))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return True


async def confirm_done(db: AsyncSession, videos: Iterable[ScannedVideo], now: datetime) -> None:
    """Write on videos with a note that counts that this run, begun at ``now``, still found them done. Commits.

    A row somebody holds is left alone: its note only gets older, and then
    does not count any more. That is the safe direction.
    """
    by_days = defaultdict(list)
    for video in videos:
        by_days[video.verdict.days].append(video.item_id)
    for days, ids in by_days.items():
        seen = {DONE_SEEN_KEY: now.isoformat(), DONE_DAYS_KEY: days}
        for at in range(0, len(ids), SCAN_PAGE):
            free = (
                sa.select(MediaItem.id)
                .where(MediaItem.id.in_(ids[at:at + SCAN_PAGE]), MediaItem.meta.has_key(DONE_SINCE_KEY))  # noqa: W601
                .with_for_update(skip_locked=True, key_share=True)
            )
            found = (await db.execute(free)).scalars().all()
            if found:
                await db.execute(
                    sa.update(MediaItem)
                    .where(MediaItem.id.in_(found))
                    .values(meta=MediaItem.meta.op("||")(sa.cast(seen, MediaItem.meta.type)))
                    .execution_options(synchronize_session=False)
                )
            await db.commit()


async def forget_done(db: AsyncSession, item_ids: Optional[list[uuid.UUID]] = None) -> int:
    """Take the note off these videos, or off all of them. Commits.

    Always the safe direction, so nothing is asked again. A row somebody holds is left for the next run.
    """
    if item_ids is not None and not item_ids:
        return 0
    noted = sa.select(MediaItem.id).where(MediaItem.meta.has_key(DONE_SINCE_KEY))  # noqa: W601 (JSONB operator)
    if item_ids is not None:
        noted = noted.where(MediaItem.id.in_(item_ids))
    ids = (await db.execute(noted.with_for_update(skip_locked=True, key_share=True))).scalars().all()
    if ids:
        without = MediaItem.meta
        for key in NOTE_KEYS:
            without = without.op("-")(key)
        await db.execute(
            sa.update(MediaItem)
            .where(MediaItem.id.in_(ids))
            .values(meta=without)
            .execution_options(synchronize_session=False)
        )
    await db.commit()
    return len(ids)


async def mark_removed(
    db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID, now: datetime, start: Optional[datetime]
) -> Optional[int]:
    """Mark the video ``removed`` when its time has come. Commits. Returns its size, or None when it stays."""
    # By the clock of this moment: a run that stood still for hours must not act on what it saw before.
    found = await _decide_under_locks(db, campaign_id, item_id, max(now, utc_now()), start)
    if found is None or not found[1].due:
        await db.rollback()
        return None
    item = found[0]
    size = _size(item.meta)
    kept = {key: value for key, value in item.meta.items() if key not in NOTE_KEYS}
    item.meta = {**kept, "status": STATUS_REMOVED, "removed_at": now.isoformat()}
    flag_modified(item, "meta")
    item.url = ""  # the column takes no null; the API answers null
    db.add(item)
    await db.commit()
    return size


async def _file_is_shared(db: AsyncSession, item: MediaItem) -> bool:
    """True when another row names the same file. No code writes such a row, so this only guards."""
    path = item.meta.get("storage_path")
    if not path:
        return False
    other = await db.execute(
        sa.select(MediaItem.id)
        .where(MediaItem.id != item.id, MediaItem.meta["storage_path"].astext == path)
        .limit(1)
    )
    return other.first() is not None


async def delete_marked_file(db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Delete the file of a removed video, and note on the row that it is gone. True once it is gone."""
    item = (
        await db.execute(
            sa.select(MediaItem)
            .where(MediaItem.id == item_id, MediaItem.campaign_id == campaign_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if item is None or not is_removed(item) or "storage_path" not in item.meta:
        await db.rollback()
        return True
    path = item.meta["storage_path"]
    clear = is_own_file(campaign_id, item_id, item.meta) and not await _file_is_shared(db, item)
    await db.rollback()  # no transaction stays open while storage answers
    if not clear:
        logger.error("video retention: item=%s names a file that is not its own, left alone", item_id)
        return False
    if not await supabase_storage.remove_object(VIDEO_BUCKET, path):
        return False
    gone = {"file_deleted_at": utc_now().isoformat()}
    await db.execute(
        sa.update(MediaItem)
        .where(
            MediaItem.id == item_id,
            MediaItem.meta["status"].astext == STATUS_REMOVED,
            MediaItem.meta["storage_path"].astext == path,
        )
        .values(meta=MediaItem.meta.op("-")("storage_path").op("||")(sa.cast(gone, MediaItem.meta.type)))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return True


async def _files_to_delete(db: AsyncSession) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Removed videos whose file is still there. In random order, so that one that keeps failing blocks nobody."""
    rows = await db.execute(
        sa.select(MediaItem.campaign_id, MediaItem.id)
        .where(
            MediaItem.media_type == VIDEO_MEDIA_TYPE,
            MediaItem.meta["status"].astext == STATUS_REMOVED,
            MediaItem.meta.has_key("storage_path"),  # noqa: W601 (JSONB operator)
        )
        .order_by(sa.func.random())
        .limit(RETENTION_BATCH)
    )
    found = [(row.campaign_id, row.id) for row in rows.all()]
    await db.rollback()
    return found


async def release_clip_exports(db: AsyncSession, now: datetime) -> int:
    """Let go of the clip exports that removed videos were copied from. Commits.

    A video made from a clip is a copy of the clip's export. Once the copy is
    deleted, the export goes too: the record is cleared and its file is left
    to ``sweep_clip_exports``, which deletes it and tries again when that
    fails. An export made after the copy is another file and stays, and so do
    the clip itself, the recording and the recording's other clips.

    ``release_export`` decides. The query asks the same, so that exports that
    stay never fill the batch.
    """
    finished = Clip.export["finished_at"].astext
    copied = sa.func.to_char(MediaItem.created_at, 'YYYY-MM-DD"T"HH24:MI:SS.US')
    own = sa.func.concat(
        clip_export.CLIP_EXPORT_ROOT, "/", Clip.client_id, "/", Clip.recording_id, "/", Clip.id, "-export-"
    )
    rows = (
        await db.execute(
            sa.select(Clip, MediaItem.created_at)
            .join(MediaItem, MediaItem.id == Clip.video_media_item_id)
            .where(
                MediaItem.meta["status"].astext == STATUS_REMOVED,
                Clip.export_state == clip_export.STATE_EXPORTED,
                # Both are ISO times in UTC, so their order as text is their order in time.
                sa.collate(sa.func.left(finished, 26), "C") <= sa.collate(copied, "C"),
                sa.func.starts_with(Clip.export["storage_path"].astext, own),
            )
            .limit(clip_export.CLIP_EXPORT_SWEEP_BATCH)
            .with_for_update(skip_locked=True, of=Clip)
            .execution_options(populate_existing=True)
        )
    ).all()
    released = sum(clip_export.release_export(clip, copied_at=_utc(copied_at), now=now) for clip, copied_at in rows)
    if released:
        await db.commit()
    else:
        await db.rollback()
    return released


async def _report_overdue_files(db: AsyncSession, now: datetime) -> None:
    """Tell Sentry about marked files that storage has not let go of for a day."""
    overdue = (
        await db.execute(
            sa.select(sa.func.count()).where(
                MediaItem.media_type == VIDEO_MEDIA_TYPE,
                MediaItem.meta["status"].astext == STATUS_REMOVED,
                MediaItem.meta.has_key("storage_path"),  # noqa: W601 (JSONB operator)
                sa.collate(MediaItem.meta["removed_at"].astext, "C") < (now - FILE_OVERDUE).isoformat(),
            )
        )
    ).scalar_one()
    await db.rollback()
    if overdue:
        logger.error("video retention: %d deleted videos still have their file after a day", overdue)
        sentry_sdk.capture_message("Deleted videos still have their file in storage after a day.", level="error")


# ── The hourly run ───────────────────────────────────────────────────────────


def _is_busy(exc: Exception) -> bool:
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE


async def _undo(db: AsyncSession, exc: Exception, item_id: uuid.UUID, report: RetentionReport) -> None:
    """One video failed: put the session right, say so, and go on with the next one."""
    await db.rollback()
    if _is_busy(exc):
        report.busy += 1
        return
    report.failed += 1
    sentry_sdk.capture_exception(exc)
    # By type only: the text of a database error holds the values.
    logger.error("video retention: item=%s failed: %s", item_id, type(exc).__name__)


async def sweep_posted_videos(db: AsyncSession, now: Optional[datetime] = None) -> RetentionReport:
    """Count every video, note the ones nothing needs any more, and delete those whose 7 days are over.

    While the rule is not active it only counts, and takes earlier notes off.
    """
    now = now or utc_now()
    active = rule_active(now)
    start = starts_at() if active else None
    report = RetentionReport(active=active)
    due: list[ScannedVideo] = []
    noted: list[ScannedVideo] = []
    done: list[ScannedVideo] = []
    needed_again: list[uuid.UUID] = []
    async for video in scan_videos(db, now, start):
        report.add(video.verdict.reason, video.size)
        if video.verdict.delete_at is not None:
            noted.append(video)
        if video.verdict.due:
            due.append(video)
        elif video.verdict.reason == DONE:
            done.append(video)
        elif video.noted and not video.verdict.settled:
            needed_again.append(video.item_id)
    await db.rollback()  # the scan read only

    if not active:
        await forget_done(db)
        _log(report)
        return report

    await forget_done(db, needed_again)
    await confirm_done(db, noted, now)
    for campaign_id, item_id in await _files_to_delete(db):
        await _delete_file(db, campaign_id, item_id, report)
    due.sort(key=lambda video: video.verdict.delete_at)
    for video in due[:RETENTION_MAX_TRIES]:
        if report.removed >= RETENTION_BATCH:
            break
        try:
            size = await mark_removed(db, video.campaign_id, video.item_id, now, start)
        except Exception as exc:
            await _undo(db, exc, video.item_id, report)
            continue
        if size is None:
            continue
        report.removed += 1
        report.removed_bytes += size
        await _delete_file(db, video.campaign_id, video.item_id, report)
    done.sort(key=lambda video: video.verdict.last_posted_at)
    for video in done[:RETENTION_NOTES]:
        try:
            report.noted += await note_done(db, video.campaign_id, video.item_id, now, start)
        except Exception as exc:
            await _undo(db, exc, video.item_id, report)
    await release_clip_exports(db, now)
    await _report_overdue_files(db, now)
    _log(report)
    return report


async def _delete_file(db: AsyncSession, campaign_id: uuid.UUID, item_id: uuid.UUID, report: RetentionReport) -> None:
    try:
        gone = await delete_marked_file(db, campaign_id, item_id)
    except Exception as exc:
        await _undo(db, exc, item_id, report)
        gone = False
    if gone:
        report.files_deleted += 1
    else:
        report.files_left += 1


def why_inactive() -> str:
    """Why nothing is deleted now, for the log and the preview."""
    if not settings.VIDEO_RETENTION_ENABLED:
        return "switched off"
    start = starts_at()
    if start is None:
        # An address or a key typed here by mistake must not reach the log.
        return "the start date cannot be read" if settings.VIDEO_RETENTION_STARTS_AT.strip() else "no start date"
    if not supabase_storage.storage_configured():
        return "no storage"
    if not storage_project.same_project():
        return "the storage is not this database's"
    return f"starts at {start.isoformat()}"


def _log(report: RetentionReport) -> None:
    if not report.counts and not report.files_deleted and not report.files_left:
        return
    seen = ", ".join(f"{reason}={report.counts[reason]} ({report.bytes[reason]} bytes)" for reason in sorted(report.counts))
    logger.info(
        "video retention (%s): %s; noted=%d removed=%d (%d bytes) files_deleted=%d files_left=%d busy=%d failed=%d",
        "deleting" if report.active else f"counting only, {why_inactive()}", seen or "no ready videos",
        report.noted, report.removed, report.removed_bytes, report.files_deleted, report.files_left, report.busy, report.failed,
    )
