"""metrics_poll — scheduled sweep that collects Meta post engagement snapshots.

Architecture position: write side of the CQRS-lite split (AD-A1, AD-A10).
  scheduler -> workers/analytics.py -> integrations/meta_metrics.py -> repositories/post_metrics.py

Fault-isolation (AD-A10): one post/platform failure is caught per item, logged to
  Sentry, and skipped. The sweep always marks the job complete regardless of individual
  fetch outcomes; failed items are retried on the next cadence firing.

Concurrency (AD-A2): I/O-bound await httpx only; holds one batch of ids + JSON in
  memory at a time; no dataframe stack; co-exists with generation on 1 vCPU / 1 GB.

Credentials: only this worker calls decrypt_credential() for analytics reads. Decrypted
  creds are never logged and go out of scope after the per-client batch completes. An
  exception can hold them, so only its type and place are logged (``error_place``).
"""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import case, func, select

from app.core.config import settings
from app.core.security import decrypt_credential
from app.core.sentry import error_place
from app.db.connection import async_session_factory
from app.db.repositories.jobs import create_job, update_job
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PlatformConnection, PostMetric, utcnow
from app.db.repositories.platform_connections import get_connection_for_platform
from app.db.repositories.post_metrics import (
    FIXED_BY_RECONNECT, NOT_CONNECTED, READING_WINDOW, STORY_READING_WINDOW, adopt_old_readings, bulk_insert_snapshots,
)
from app.integrations import linkedin_metrics, meta_metrics
from app.integrations.metric_table import TEMPORARY

logger = logging.getLogger(__name__)

# ── Decaying cadence (AD-A6) ──────────────────────────────────────────────────
# For reads (free-tier APIs), the cadence bounds DB growth rather than cost.
# Format: (max_age, poll_interval) — a post is "due" if it falls in this age bucket
# and its last snapshot is older than the interval.
# Tune this constant; it is the single knob for polling frequency.
CADENCE: list[tuple[timedelta, timedelta]] = [
    (timedelta(hours=24), timedelta(hours=1)),   # first 24 h: poll every hour
    (timedelta(days=7),   timedelta(days=1)),    # day 1-7:   poll daily
    (READING_WINDOW,      timedelta(weeks=1)),   # day 7-90:  poll weekly
    # beyond 90 days: no longer polled (post not returned by _select_due_posts)
]
# A Post Format with a cadence of its own. The sweep stops reading a post after
# the last bucket, so a format whose numbers end early ends its list there.
CADENCE_BY_FORMAT: dict[str, list[tuple[timedelta, timedelta]]] = {
    # Every sweep. They are 30 minutes apart, and a slow one reads late, so the interval is much shorter.
    "story": [(STORY_READING_WINDOW, timedelta(minutes=10))],
}


def _retry_pause(interval: timedelta) -> timedelta:
    """How long a post rests after a passing trouble: never longer than its interval, about
    an hour in the first week and seven hours later, so that a lasting trouble costs little."""
    return min(interval, max(timedelta(minutes=50), interval / 24))

# All metrics-capable platforms handled by this worker, in every Post Format.
# Renamed from _META_PLATFORMS (was Meta-only) to _METRICS_PLATFORMS to reflect
# that LinkedIn company-page posts are now collected alongside Meta (Story 25.1).
_METRICS_PLATFORMS = ("facebook_page", "instagram", "threads", "linkedin")


def is_due(
    published_at: datetime,
    last_captured_at: Optional[datetime],
    now: datetime,
    post_format: str = "feed",
    last_tried_at: Optional[datetime] = None,
) -> bool:
    """Return True if a post should be polled in this sweep.

    A post is due when:
    - Its age falls within a bucket of its format's cadence, AND
    - Either it has never been polled (last_captured_at is None), OR
      last_captured_at + bucket_interval <= now, AND
    - The last try, which can have ended in a passing trouble, was a pause ago.
    """
    age = now - published_at
    for max_age, interval in CADENCE_BY_FORMAT.get(post_format, CADENCE):
        if age < max_age:
            if last_tried_at is not None and last_tried_at + _retry_pause(interval) > now:
                return False
            return last_captured_at is None or last_captured_at + interval <= now
    return False  # beyond the last bucket


# ── Entry point ───────────────────────────────────────────────────────────────

async def metrics_poll() -> None:
    """APScheduler entry point. Writes a jobs row then runs the sweep."""
    if not settings.ANALYTICS_ENABLED:
        return
    async with async_session_factory() as db:
        job = await create_job(db, job_type="metrics_poll", status="in_progress")
        job_id = job.id  # A rollback expires ``job``.
        await db.commit()

        try:
            await _run_sweep(db)
            await update_job(db, job_id, status="complete", completed_at=utcnow())
            await db.commit()
        except Exception as exc:
            logger.error("metrics_poll sweep failed: %s", error_place(exc))
            await db.rollback()
            await update_job(db, job_id, status="failed", completed_at=utcnow())
            await db.commit()


async def _run_sweep(db) -> None:
    """Select due metrics posts, resolve creds per client, fetch, and bulk-insert snapshots."""
    now = datetime.now(timezone.utc)

    try:
        adopted = await adopt_old_readings(db)
        await db.commit()
        if adopted.joined:
            logger.info("metrics_poll: %d reading(s) of the old release joined to their post", adopted.joined)
        if adopted.left:
            logger.warning("metrics_poll: %d reading(s) of the old release have no feed row to join", adopted.left)
    except Exception as exc:
        logger.error("metrics_poll could not join the readings of the old release: %s", error_place(exc))
        await db.rollback()

    due_posts = await _select_due_posts(db, now)
    if not due_posts:
        logger.info("metrics_poll: no due posts")
        return

    logger.info("metrics_poll: %d posts due", len(due_posts))

    # Group by (client_id, platform) to minimise connection lookups
    by_client_platform: dict[tuple[uuid.UUID, str], list] = {}
    for post in due_posts:
        key = (post.client_id, post.platform)
        by_client_platform.setdefault(key, []).append(post)

    for (client_id, platform), posts in by_client_platform.items():
        try:
            await _process_batch(db, client_id, platform, posts)
        except Exception as exc:
            logger.error(
                "metrics_poll batch error client=%s platform=%s formats=%s: %s",
                client_id, platform, ",".join(sorted({post.post_format for post in posts})), error_place(exc),
            )
            await db.rollback()  # A failed statement ends the transaction for every later batch.


@dataclass(frozen=True)
class DuePost:
    """What the integrations need to know about one post they read."""
    id: uuid.UUID  # of the campaign_posts row
    client_id: uuid.UUID
    platform: str
    post_format: str
    platform_post_id: str
    published_at: datetime


async def _select_due_posts(db, now: datetime) -> list[DuePost]:
    """Return the published posts of every format, within the reading window, that are due for a poll.

    Covers all platforms in _METRICS_PLATFORMS. Not X: a read costs money.
    ``campaign_posts`` is the source, with one row per Post Format, so a feed post
    and a Reel of one Campaign are two posts.

    A reading that a passing trouble cut short (``metric_table.TEMPORARY``) does not
    count for the cadence. Nor does one that failed because of the connection, once
    the account was connected again after it.
    """
    # ``->>`` and a comparison with NULL mean the same in SQLite, which the tests use.
    whole = PostMetric.raw.op("->>")(TEMPORARY).is_(None)
    result = await db.execute(
        select(
            CampaignPost.id,
            CampaignPost.client_id,
            CampaignPost.platform,
            CampaignPost.post_format,
            CampaignPost.platform_post_id,
            CampaignPost.published_at,
            func.max(PostMetric.captured_at).label("last_tried_at"),
            func.max(case((whole, PostMetric.captured_at))).label("last_captured_at"),
            func.max(case((whole & PostMetric.unavailable_reason.in_(FIXED_BY_RECONNECT), PostMetric.captured_at)))
            .label("last_locked_out_at"),
        )
        .outerjoin(PostMetric, PostMetric.campaign_post_id == CampaignPost.id)
        .where(
            CampaignPost.status == CampaignPostStatus.published,
            CampaignPost.platform.in_(_METRICS_PLATFORMS),
            CampaignPost.platform_post_id != "",  # and not NULL
            CampaignPost.published_at >= (now - READING_WINDOW).replace(tzinfo=None),
        )
        .group_by(CampaignPost.id)
    )

    rows = result.all()
    connected_at = await _connected_at(db, {row.client_id for row in rows})

    due: list[DuePost] = []
    for row in rows:
        published_at = _utc(row.published_at)
        # Published again since: those readings were of the earlier post.
        last, tried = (
            _utc(moment) if moment is not None and _utc(moment) >= published_at else None
            for moment in (row.last_captured_at, row.last_tried_at)
        )
        renewed = connected_at.get((row.client_id, row.platform))
        if last is not None and renewed is not None and row.last_locked_out_at == row.last_captured_at and renewed > last:
            tried = None if tried == last else tried
            last = None
        post_format = getattr(row.post_format, "value", row.post_format)
        if is_due(published_at, last, now, post_format, tried):
            due.append(DuePost(
                id=row.id,
                client_id=row.client_id,
                platform=row.platform,
                post_format=post_format,
                platform_post_id=row.platform_post_id,
                published_at=published_at,
            ))
    return due


def _utc(moment: datetime) -> datetime:
    """``campaign_posts`` and ``platform_connections`` keep UTC without a zone, and SQLite every time."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


async def _connected_at(db, client_ids: Iterable[uuid.UUID]) -> dict[tuple[uuid.UUID, str], datetime]:
    """When each connection was last made or renewed: ``updated_at`` changes only with its credentials."""
    rows = await db.execute(
        select(PlatformConnection.client_id, PlatformConnection.platform, PlatformConnection.updated_at)
        .where(PlatformConnection.client_id.in_(client_ids), PlatformConnection.platform.in_(_METRICS_PLATFORMS))
    )
    return {(row.client_id, getattr(row.platform, "value", row.platform)): _utc(row.updated_at) for row in rows}


# Without these a connection cannot be read, whatever the platform would answer.
_NEEDED = {"linkedin": "access_token", "threads": "user_access_token"}


def _usable_credentials(platform: str, encrypted: str) -> Optional[dict]:
    """The decrypted connection, or None when nothing can be read with it. Never raises."""
    try:
        creds = json.loads(decrypt_credential(encrypted))
        usable = bool(creds[_NEEDED.get(platform, "page_access_token")])
        # A LinkedIn page is asked for by its id.
        if platform == "linkedin" and creds.get("target") == "organization" and not creds.get("org_id"):
            usable = False
    except Exception as exc:
        logger.error("metrics_poll cannot read a %s connection: %s", platform, error_place(exc))
        return None
    return creds if usable else None


async def _process_batch(
    db,
    client_id: uuid.UUID,
    platform: str,
    posts: list[DuePost],
) -> None:
    """Resolve credentials for a client+platform pair and fetch+insert snapshots."""
    conn = await get_connection_for_platform(db, client_id, platform)
    if not conn:
        logger.warning(
            "metrics_poll: no %s connection for client=%s — skipping %d post(s)",
            platform, client_id, len(posts),
        )
        return

    creds = _usable_credentials(platform, conn.encrypted_credentials)
    await db.commit()  # No transaction, and so no lock, stays open while the platform answers.

    # linkedin_metrics reads posts of company pages and of personal profiles;
    # meta_metrics reads Facebook, Instagram and Threads.
    if creds is None:
        now = datetime.now(timezone.utc)
        snapshots = [
            meta_metrics.MetricSnapshot(
                campaign_post_id=post.id, client_id=client_id, platform=platform, captured_at=now,
                unavailable_reason=NOT_CONNECTED,
            )
            for post in posts
        ]
    elif platform == "linkedin":
        snapshots = await linkedin_metrics.fetch(posts, creds, platform)
    else:
        snapshots = await meta_metrics.fetch(posts, creds, platform)

    inserted = 0
    if snapshots:
        inserted = await bulk_insert_snapshots(db, snapshots)
        await db.commit()

    logger.info(
        "metrics_poll: %d snapshot(s) inserted client=%s platform=%s",
        inserted, client_id, platform,
    )

    # Small stagger between per-client batches; per-item staggering is handled inside each fetch().
    await asyncio.sleep(0.5)
