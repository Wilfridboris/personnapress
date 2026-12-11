"""The Content list and Calendar reads behind GET /campaigns (Story 34-25).

Two halves:

- Filters (``list_filter_conditions``): SQL conditions on ``Campaign`` for the
  display status keys, platform, post format, source, text search and a
  published-or-scheduled date range. Every condition is correlated to the
  Campaign row, so the caller keeps its owner and Client scoping.
- Row details (``load_list_details``): per Campaign the first publish time,
  one entry per post, and a thumbnail, read in bulk (a fixed number of
  queries whatever the page size).

The SQL and the Python side share each rule, so a filter keeps exactly the
rows that show what was filtered for:

- One post per platform: a published row wins, else the oldest
  (``active_post_condition`` / ``_active_rows``).
- Which posts a row shows (``visible_post_condition`` / ``_post_is_visible``):
  a published or failed post always; a pending post while the Campaign has
  no publish result yet, unless its platform was removed from the Campaign;
  once it has one, a pending post only when that publish tried its platform.
  So a published row lists where it actually went, never the connections.
- A Campaign published before ``campaign_posts`` existed (no rows at all)
  gets its social posts from the publish job results (``_legacy_posts`` /
  ``_legacy_feed_condition``).
- The first publish time is the earliest published post; without one, when
  the first successful publish job finished (blog-only and legacy Campaigns).
- A scheduled time counts unless the Campaign will not go out, or it is
  Approved and the time has passed.

Publish results live in ``jobs.error_details`` as ``json.dumps`` text; SQL
reads them through a guarded cast to jsonb (``_job_results``), so a job with
plain text there is skipped, never an error.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import Text, and_, case, cast, exists, func, literal_column, not_, or_, select, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.repositories.dashboard import (
    NOT_GOING_OUT_STATUSES,
    WRITING_JOB_STATUSES,
    scheduled_jobs_by_campaign,
    stored_job_platforms,
)
from app.db.repositories.jobs import SCHEDULED_PLATFORMS_KEY
from app.db.repositories.models import (
    Campaign,
    CampaignPost,
    CampaignPostStatus,
    CampaignStatus,
    Job,
    MediaItem,
    Platform,
    PlatformConnection,
    PostFormat,
)
from app.services.clipping.clip_campaign import CLIP_COPY_JOB_TYPE
from app.services.clipping.clip_copy import STALE_COPY_JOB
from app.services.post_formats import excluded_platforms

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

#: Display status keys the Content list filters by (kit 2.2), plus ``writing``.
DISPLAY_STATUS_KEYS = (
    "needs_review",
    "approved",
    "scheduled",
    "published",
    "partially_published",
    "failed",
    "rejected",
    "writing",
)

#: Stored statuses, still accepted for older callers (the Calendar sent these).
STORED_STATUSES = tuple(s.value for s in CampaignStatus)

#: Where a Campaign came from. ``media`` is reserved for s29.
SOURCE_KEYS = ("clip", "plan", "media", "notes")

PLATFORM_KEYS = tuple(p.value for p in Platform)
POST_FORMAT_KEYS = tuple(f.value for f in PostFormat)

#: Platforms whose legacy publish results become feed posts on a row.
SOCIAL_PLATFORMS = ("x", "linkedin", "instagram", "facebook_page", "threads")

#: Campaign statuses that mean a publish has run and has a result.
PUBLISHED_RESULT_STATUSES = (
    CampaignStatus.published.value,
    CampaignStatus.partially_published.value,
    CampaignStatus.failed.value,
)

#: Job types whose ``error_details`` hold a per-platform publish result.
PUBLISH_JOB_TYPES = ("publish", "scheduled_publish")

#: Finished publish jobs (a partly published run ends ``failed``).
FINISHED_PUBLISH_JOB_STATUSES = ("complete", "failed")

#: Per-platform results that mean the post went out.
SUCCESS_RESULTS = ("success", "already_published", "success_text_only")

#: A per-platform result that means the platform was not a destination.
SKIPPED_RESULT = "skipped"

_LIKE_ESCAPE = "\\"

# Constant jsonpath expressions (no user input reaches them).
_SUCCESS_PATH = literal_column(
    "'$.* ? (" + " || ".join(f'@ == "{r}"' for r in SUCCESS_RESULTS) + ")'::jsonpath"
)
_LEGACY_SOCIAL_PATH = literal_column(
    "'$.keyvalue() ? (("
    + " || ".join(f'@.key == "{p}"' for p in SOCIAL_PLATFORMS)
    + f') && @.value != "{SKIPPED_RESULT}")\'::jsonpath'
)
_STRING_VALUES_PATH = literal_column("'strict $.** ? (@.type() == \"string\")'::jsonpath")


class ListFilterError(ValueError):
    """A filter value the list does not know; the route answers 422."""


def escape_like(text: str) -> str:
    """``text`` for a LIKE pattern, with ``\\``, ``%`` and ``_`` matched literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def split_values(raw: Optional[str]) -> list[str]:
    """A comma list as trimmed, non-empty, unique values (order kept)."""
    if not raw:
        return []
    seen: list[str] = []
    for part in raw.split(","):
        value = part.strip()
        if value and value not in seen:
            seen.append(value)
    return seen


def to_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """A request time as the naive UTC the TIMESTAMP columns hold."""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# SQL building blocks (all correlated to Campaign)
# ---------------------------------------------------------------------------


def _latest_generation_status():
    """The status of the Campaign's newest generation job (the Dashboard's rule)."""
    return (
        select(Job.status)
        .where(Job.campaign_id == Campaign.id, Job.job_type == "generation")
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
        .correlate(Campaign)
        .scalar_subquery()
    )


def active_copy_job_condition(now: datetime):
    """A clip-copy job is drafting this Campaign's text (pending or running, not stale)."""
    return (
        exists()
        .where(
            Job.campaign_id == Campaign.id,
            Job.job_type == CLIP_COPY_JOB_TYPE,
            Job.status.in_(WRITING_JOB_STATUSES),
            func.coalesce(Job.started_at, Job.created_at) > now - STALE_COPY_JOB,
        )
        .correlate(Campaign)
    )


def writing_condition(now: datetime):
    """Still being written: the newest generation job or a clip-copy job is open.

    Never NULL: a Campaign without a generation job (a clip, a Plan My Week
    post) is not being written, so ``not_(writing_condition())`` keeps it.
    """
    latest = func.coalesce(_latest_generation_status(), "")
    return or_(latest.in_(WRITING_JOB_STATUSES), active_copy_job_condition(now))


def source_expression():
    """``clip``, ``plan``, ``media`` or ``notes``, first match wins (mirrors ``campaign_source``)."""
    origin_type = Campaign.origin["type"].astext
    return case(
        (origin_type == "clip", "clip"),
        (Campaign.roadmap_id.is_not(None), "plan"),
        (origin_type == "media", "media"),
        else_="notes",
    )


def _job_results():
    """``jobs.error_details`` as jsonb when it holds a JSON object, else NULL (never an error)."""
    looks_like_object = Job.error_details.op("~")(r"^\s*\{.*\}\s*$")
    return type_coerce(case((looks_like_object, cast(Job.error_details, JSONB)), else_=None), JSONB)


def _finished_publish_job(*conditions, correlate=(Campaign,)):
    return (
        exists()
        .where(
            Job.campaign_id == Campaign.id,
            Job.job_type.in_(PUBLISH_JOB_TYPES),
            Job.status.in_(FINISHED_PUBLISH_JOB_STATUSES),
            *conditions,
        )
        .correlate(*correlate)
    )


def successful_publish_job_condition():
    """This job sent at least one post (mirrors ``_job_succeeded``).

    A retry that succeeds stores no results, so a complete job without any
    counts as a success.
    """
    return or_(
        and_(Job.status == "complete", or_(Job.error_details.is_(None), Job.error_details == "")),
        func.coalesce(func.jsonb_path_exists(_job_results(), _SUCCESS_PATH), False),
    )


def active_post_condition():
    """The ``CampaignPost`` row is its platform's active one (mirrors ``_active_rows``).

    A published row wins; otherwise, or between two published rows, the
    oldest (``created_at``, then ``id``).
    """
    other = aliased(CampaignPost)
    row_published = CampaignPost.status == CampaignPostStatus.published.value
    other_published = other.status == CampaignPostStatus.published.value
    earlier = or_(
        other.created_at < CampaignPost.created_at,
        and_(other.created_at == CampaignPost.created_at, other.id < CampaignPost.id),
    )
    beats = or_(
        and_(other_published, not_(row_published)),
        and_(other_published, row_published, earlier),
        and_(not_(other_published), not_(row_published), earlier),
    )
    return not_(
        exists()
        .where(
            other.campaign_id == CampaignPost.campaign_id,
            other.platform == CampaignPost.platform,
            other.id != CampaignPost.id,
            beats,
        )
        .correlate(CampaignPost)
    )


def visible_post_condition():
    """The ``CampaignPost`` row is one the list shows (see the module doc)."""
    return or_(
        CampaignPost.status.in_((CampaignPostStatus.published.value, CampaignPostStatus.failed.value)),
        and_(
            Campaign.status.not_in(PUBLISHED_RESULT_STATUSES),
            not_(Campaign.excluded_platforms.has_key(CampaignPost.platform)),
        ),
        and_(
            Campaign.status.in_(PUBLISHED_RESULT_STATUSES),
            _finished_publish_job(
                _job_results().has_key(CampaignPost.platform), correlate=(Campaign, CampaignPost)
            ),
        ),
    )


def _shown_post(*conditions):
    """The Campaign has an active, visible post matching ``conditions``."""
    return (
        exists()
        .where(
            CampaignPost.campaign_id == Campaign.id,
            *conditions,
            active_post_condition(),
            visible_post_condition(),
        )
        .correlate(Campaign)
    )


def _no_post_rows():
    return not_(exists().where(CampaignPost.campaign_id == Campaign.id).correlate(Campaign))


def _legacy_feed_condition():
    """A Campaign without post rows that has social publish results (its posts are feed posts)."""
    return and_(
        _no_post_rows(),
        Campaign.status.in_(PUBLISHED_RESULT_STATUSES),
        _finished_publish_job(func.coalesce(func.jsonb_path_exists(_job_results(), _LEGACY_SOCIAL_PATH), False)),
    )


def scheduled_time_counts(now: datetime):
    """The Campaign's ``scheduled_at`` is a time it will still go out (mirrors ``_scheduled_for``)."""
    return and_(
        Campaign.scheduled_at.is_not(None),
        Campaign.status.not_in(NOT_GOING_OUT_STATUSES),
        not_(and_(Campaign.status == CampaignStatus.approved.value, Campaign.scheduled_at <= now)),
    )


def _status_condition(key: str, now: datetime):
    """One status key; every key but ``writing`` leaves out Campaigns being written (the badge rule)."""
    if key == "writing":
        return writing_condition(now)
    if key == "needs_review":
        condition = Campaign.status == CampaignStatus.pending_approval.value
    elif key == "approved":
        condition = and_(
            Campaign.status == CampaignStatus.approved.value,
            or_(Campaign.scheduled_at.is_(None), Campaign.scheduled_at <= now),
        )
    elif key == "scheduled":
        condition = and_(Campaign.status == CampaignStatus.approved.value, Campaign.scheduled_at > now)
    elif key in STORED_STATUSES:
        # Display keys published, partially_published, failed and rejected are
        # stored statuses too; pending_approval is the older callers' key.
        condition = Campaign.status == key
    else:
        raise ListFilterError(f"Unknown status filter: {key}.")
    return and_(condition, not_(writing_condition(now)))


def _platform_condition(platform: str, now: datetime):
    """A shown post, a publish result, or the scheduled run on ``platform``."""
    stored = type_coerce(Job.result.op("->")(SCHEDULED_PLATFORMS_KEY), JSONB)
    every_connection = and_(
        stored == literal_column("'[]'::jsonb"),
        exists()
        .where(
            PlatformConnection.client_id == Campaign.client_id,
            cast(PlatformConnection.platform, Text) == platform,
        )
        .correlate(Campaign),
    )
    in_run = and_(
        scheduled_time_counts(now),
        not_(Campaign.excluded_platforms.has_key(platform)),
        exists()
        .where(
            Job.campaign_id == Campaign.id,
            Job.job_type == "scheduled_publish",
            Job.status == "scheduled",
            or_(type_coerce(stored, JSONB).has_key(platform), every_connection),
        )
        .correlate(Campaign),
    )
    return or_(
        _shown_post(CampaignPost.platform == platform),
        _finished_publish_job(_job_results().has_key(platform)),
        in_run,
    )


def _post_format_condition(post_formats: list[str]):
    condition = _shown_post(CampaignPost.post_format.in_(post_formats))
    if PostFormat.feed.value in post_formats:
        condition = or_(condition, _legacy_feed_condition())
    return condition


def _search_condition(q: str):
    """``q`` in the blog text (tags stripped), the notes, the clip title or any post text."""
    pattern = f"%{escape_like(q)}%"

    def matches(expr):
        return expr.ilike(pattern, escape=_LIKE_ESCAPE)

    columns = (
        Campaign.brain_dump,
        Campaign.x_post,
        Campaign.linkedin_post,
        Campaign.instagram_caption,
        Campaign.facebook_post,
        Campaign.threads_post,
    )
    blog_text = func.regexp_replace(Campaign.blog_html, "<[^>]*>", " ", "g")
    clip_title = and_(Campaign.origin["type"].astext == "clip", matches(Campaign.origin["title"].astext))
    # Only the string values of a post's content, never its keys or JSON escapes.
    value = func.jsonb_array_elements_text(
        func.jsonb_path_query_array(CampaignPost.content, _STRING_VALUES_PATH)
    ).column_valued("post_text")
    in_posts = (
        exists()
        .where(
            CampaignPost.campaign_id == Campaign.id,
            exists().where(matches(value)).correlate(CampaignPost),
        )
        .correlate(Campaign)
    )
    return or_(matches(blog_text), *(matches(column) for column in columns), clip_title, in_posts)


def _in_range(column, start: Optional[datetime], end: Optional[datetime]):
    parts = [column.is_not(None)]
    if start is not None:
        parts.append(column >= start)
    if end is not None:
        parts.append(column < end)
    return and_(*parts)


def _range_condition(start: Optional[datetime], end: Optional[datetime], now: datetime):
    """A post published, or the Campaign scheduled, in ``[start, end)``.

    Without a published post time, the Campaign counts by when its first
    successful publish job finished: the same fallback as ``published_at``.
    """
    published_row = and_(
        CampaignPost.campaign_id == Campaign.id,
        CampaignPost.status == CampaignPostStatus.published.value,
    )
    post_published = (
        exists().where(published_row, _in_range(CampaignPost.published_at, start, end)).correlate(Campaign)
    )
    scheduled = and_(scheduled_time_counts(now), _in_range(Campaign.scheduled_at, start, end))
    has_post_time = exists().where(published_row, CampaignPost.published_at.is_not(None)).correlate(Campaign)
    fallback = and_(
        not_(has_post_time),
        Campaign.status.in_(PUBLISHED_RESULT_STATUSES),
        _finished_publish_job(successful_publish_job_condition(), _in_range(Job.completed_at, start, end)),
    )
    return or_(post_published, scheduled, fallback)


def list_filter_conditions(
    *,
    status: Optional[str] = None,
    platform: Optional[str] = None,
    post_format: Optional[str] = None,
    source: Optional[str] = None,
    q: Optional[str] = None,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    now: Optional[datetime] = None,
) -> list:
    """SQL conditions for the given filters, to AND onto the owner-scoped query.

    Each comma list is ORed within itself. Raises ``ListFilterError`` for a
    value the list does not know.
    """
    now = now or _now()
    conditions: list = []

    statuses = split_values(status)
    if statuses:
        conditions.append(or_(*(_status_condition(key, now) for key in statuses)))

    platforms = split_values(platform)
    if platforms:
        unknown = [p for p in platforms if p not in PLATFORM_KEYS]
        if unknown:
            raise ListFilterError(f"Unknown platform filter: {unknown[0]}.")
        conditions.append(or_(*(_platform_condition(p, now) for p in platforms)))

    formats = split_values(post_format)
    if formats:
        unknown = [f for f in formats if f not in POST_FORMAT_KEYS]
        if unknown:
            raise ListFilterError(f"Unknown format filter: {unknown[0]}.")
        conditions.append(_post_format_condition(formats))

    sources = split_values(source)
    if sources:
        unknown = [s for s in sources if s not in SOURCE_KEYS]
        if unknown:
            raise ListFilterError(f"Unknown source filter: {unknown[0]}.")
        conditions.append(source_expression().in_(sources))

    text = (q or "").strip()
    if text:
        conditions.append(_search_condition(text))

    start, end = to_naive_utc(start), to_naive_utc(end)
    if start is not None and end is not None and end <= start:
        raise ListFilterError("The end of the date range must be after its start.")
    if start is not None or end is not None:
        conditions.append(_range_condition(start, end, now))

    return conditions


# ---------------------------------------------------------------------------
# Row details
# ---------------------------------------------------------------------------


def _value(status: Any) -> str:
    return status.value if hasattr(status, "value") else str(status)


def campaign_source(campaign: Any) -> str:
    """``clip``, ``plan``, ``media`` or ``notes`` (mirrors ``source_expression``)."""
    origin = getattr(campaign, "origin", None)
    origin_type = origin.get("type") if isinstance(origin, dict) else None
    if origin_type == "clip":
        return "clip"
    if isinstance(getattr(campaign, "roadmap_id", None), uuid.UUID):
        return "plan"
    if origin_type == "media":
        return "media"
    return "notes"


@dataclass
class PublishResults:
    """What the finished publish jobs of one Campaign say.

    ``attempted``: every platform a job has a result for. ``first_success_at``:
    when the first job that sent something finished. ``platforms``: per
    platform, ``(status, published_at)`` for the legacy posts, where status is
    ``published`` once any job sent it, else ``failed`` (``skipped`` left out).
    """

    attempted: set[str] = field(default_factory=set)
    first_success_at: Optional[datetime] = None
    platforms: dict[str, tuple[str, Optional[datetime]]] = field(default_factory=dict)


@dataclass
class CampaignListDetails:
    published_at: Optional[datetime] = None
    posts: list[dict] = field(default_factory=list)
    thumbnail: Optional[dict] = None
    copy_job_status: Optional[str] = None


def _parse_results(raw: Optional[str]) -> dict[str, str]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in PLATFORM_KEYS and isinstance(v, str)}


def _job_succeeded(status: str, raw: Optional[str], results: dict[str, str]) -> bool:
    """At least one post went out (a successful retry stores no results)."""
    if status == "complete" and not raw:
        return True
    return any(v in SUCCESS_RESULTS for v in results.values())


async def _load_posts(db: AsyncSession, campaign_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[CampaignPost]]:
    result = await db.execute(
        select(CampaignPost)
        .where(CampaignPost.campaign_id.in_(campaign_ids))
        .order_by(CampaignPost.campaign_id, CampaignPost.created_at.asc(), CampaignPost.id.asc())
    )
    by_campaign: dict[uuid.UUID, list[CampaignPost]] = {}
    for post in result.scalars().all():
        by_campaign.setdefault(post.campaign_id, []).append(post)
    return by_campaign


async def _load_media(db: AsyncSession, campaign_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Any]]:
    result = await db.execute(
        select(
            MediaItem.campaign_id,
            MediaItem.url,
            MediaItem.alt,
            MediaItem.media_type,
            MediaItem.meta,
        )
        .where(MediaItem.campaign_id.in_(campaign_ids), MediaItem.media_type.in_(("image", "video")))
        .order_by(MediaItem.campaign_id, MediaItem.position.asc(), MediaItem.created_at.asc())
    )
    by_campaign: dict[uuid.UUID, list[Any]] = {}
    for row in result.all():
        by_campaign.setdefault(row.campaign_id, []).append(row)
    return by_campaign


async def _load_publish_results(db: AsyncSession, campaign_ids: list[uuid.UUID]) -> dict[uuid.UUID, PublishResults]:
    result = await db.execute(
        select(Job.campaign_id, Job.status, Job.completed_at, Job.error_details)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type.in_(PUBLISH_JOB_TYPES),
            Job.status.in_(FINISHED_PUBLISH_JOB_STATUSES),
        )
        .order_by(Job.completed_at.asc().nulls_last(), Job.created_at.asc(), Job.id.asc())
    )
    by_campaign: dict[uuid.UUID, PublishResults] = {}
    for row in result.all():
        entry = by_campaign.setdefault(row.campaign_id, PublishResults())
        results = _parse_results(row.error_details)
        entry.attempted.update(results)
        if _job_succeeded(row.status, row.error_details, results) and row.completed_at is not None:
            if entry.first_success_at is None or row.completed_at < entry.first_success_at:
                entry.first_success_at = row.completed_at
        for platform, outcome in results.items():
            if outcome == SKIPPED_RESULT:
                continue
            current = entry.platforms.get(platform)
            if current is not None and current[0] == "published":
                continue  # the first time it went out stays
            if outcome in SUCCESS_RESULTS:
                entry.platforms[platform] = ("published", row.completed_at)
            else:
                entry.platforms[platform] = ("failed", None)
    return by_campaign


async def _load_copy_jobs(db: AsyncSession, campaign_ids: list[uuid.UUID], now: datetime) -> dict[uuid.UUID, str]:
    result = await db.execute(
        select(Job.campaign_id, Job.status)
        .where(
            Job.campaign_id.in_(campaign_ids),
            Job.job_type == CLIP_COPY_JOB_TYPE,
            Job.status.in_(WRITING_JOB_STATUSES),
            func.coalesce(Job.started_at, Job.created_at) > now - STALE_COPY_JOB,
        )
        .order_by(Job.created_at.asc(), Job.id.asc())
    )
    return {row.campaign_id: row.status for row in result.all()}


def _active_rows(rows: list[CampaignPost]) -> list[CampaignPost]:
    """One row per platform: a published row wins, else the oldest (``active_post_condition``).

    ``rows`` come oldest first (``created_at``, then ``id``).
    """
    by_platform: dict[str, CampaignPost] = {}
    for row in rows:
        current = by_platform.get(row.platform)
        if current is None:
            by_platform[row.platform] = row
        elif _value(row.status) == "published" and _value(current.status) != "published":
            by_platform[row.platform] = row
    return list(by_platform.values())


def _post_is_visible(campaign: Any, post: CampaignPost, results: Optional[PublishResults]) -> bool:
    status = _value(post.status)
    if status in ("published", "failed"):
        return True
    if _value(campaign.status) in PUBLISHED_RESULT_STATUSES:
        return results is not None and post.platform in results.attempted
    return post.platform not in excluded_platforms(campaign)


def _scheduled_for(
    campaign: Any, scheduled_job: Optional[Job], now: datetime
) -> tuple[Optional[datetime], Optional[set[str]]]:
    """The Campaign's scheduled time and the platforms in that run (None means every post).

    No time when the Campaign will not go out, or it is Approved and the time
    has passed (``scheduled_time_counts``).
    """
    at = getattr(campaign, "scheduled_at", None)
    status = _value(campaign.status)
    if not isinstance(at, datetime) or status in NOT_GOING_OUT_STATUSES:
        return None, None
    if status == CampaignStatus.approved.value and at <= now:
        return None, None
    platforms = stored_job_platforms(scheduled_job) if scheduled_job is not None else None
    return at, (set(platforms) if platforms else None)


def _thumbnail(campaign: Any, media: list[Any]) -> Optional[dict]:
    image_url = getattr(campaign, "image_url", None)
    if isinstance(image_url, str) and image_url:
        alt = getattr(campaign, "image_alt", None)
        return {"kind": "image", "url": image_url, "alt": alt if isinstance(alt, str) else None, "duration_seconds": None}
    for row in media:
        if row.media_type == "image" and row.url:
            return {"kind": "image", "url": row.url, "alt": row.alt, "duration_seconds": None}
    for row in media:
        if row.media_type == "video":
            meta = row.meta if isinstance(row.meta, dict) else {}
            duration = meta.get("duration_seconds")
            return {
                "kind": "video",
                "url": None,
                "alt": row.alt,
                "duration_seconds": float(duration) if isinstance(duration, (int, float)) else None,
            }
    return None


def _legacy_posts(results: Optional[PublishResults]) -> list[dict]:
    """Feed posts from the publish results of a Campaign without post rows."""
    if results is None:
        return []
    return [
        {
            "platform": platform,
            "post_format": PostFormat.feed.value,
            "status": status,
            "permalink": None,
            "published_at": published_at if status == "published" else None,
            "scheduled_at": None,
        }
        for platform, (status, published_at) in results.platforms.items()
        if platform in SOCIAL_PLATFORMS
    ]


def _post_entries(
    campaign: Any,
    rows: list[CampaignPost],
    results: Optional[PublishResults],
    scheduled_job: Optional[Job],
    now: datetime,
) -> list[dict]:
    if not rows and _value(campaign.status) in PUBLISHED_RESULT_STATUSES:
        entries = _legacy_posts(results)
    else:
        at, run_platforms = _scheduled_for(campaign, scheduled_job, now)
        entries = []
        for post in _active_rows(rows):
            if not _post_is_visible(campaign, post, results):
                continue
            status = _value(post.status)
            in_run = at is not None and status == "pending" and (
                run_platforms is None or post.platform in run_platforms
            )
            entries.append(
                {
                    "platform": post.platform,
                    "post_format": _value(post.post_format),
                    "status": status,
                    "permalink": post.permalink if status == "published" else None,
                    "published_at": post.published_at if status == "published" else None,
                    "scheduled_at": at if in_run else None,
                }
            )
    entries.sort(key=lambda e: e["platform"])
    return entries


def _first_published_at(entries: list[dict], results: Optional[PublishResults]) -> Optional[datetime]:
    """The earliest published post time, else when the first successful publish job finished."""
    times = [e["published_at"] for e in entries if e["status"] == "published" and e["published_at"] is not None]
    if times:
        return min(times)
    return results.first_success_at if results is not None else None


async def load_list_details(
    db: AsyncSession,
    campaigns: Iterable[Any],
    *,
    now: Optional[datetime] = None,
) -> dict[uuid.UUID, CampaignListDetails]:
    """First publish time, posts, thumbnail and an open clip-copy job per Campaign.

    At most five queries, in this order, each only when a Campaign needs it:
    posts; media (Campaigns without a featured image); publish results
    (Campaigns with a publish result); scheduled jobs (Campaigns with a
    time); clip-copy jobs (Campaigns made from a clip).
    """
    campaigns = list(campaigns)
    if not campaigns:
        return {}
    now = now or _now()
    ids = [c.id for c in campaigns]

    posts = await _load_posts(db, ids)

    without_image = [c.id for c in campaigns if not (isinstance(getattr(c, "image_url", None), str) and c.image_url)]
    media = await _load_media(db, without_image) if without_image else {}

    with_results = [c.id for c in campaigns if _value(c.status) in PUBLISHED_RESULT_STATUSES]
    results = await _load_publish_results(db, with_results) if with_results else {}

    with_time = [
        c.id
        for c in campaigns
        if isinstance(getattr(c, "scheduled_at", None), datetime) and _value(c.status) not in NOT_GOING_OUT_STATUSES
    ]
    scheduled_jobs = await scheduled_jobs_by_campaign(db, with_time) if with_time else {}

    from_clip = [c.id for c in campaigns if campaign_source(c) in ("clip", "media")]
    copy_jobs = await _load_copy_jobs(db, from_clip, now) if from_clip else {}

    details: dict[uuid.UUID, CampaignListDetails] = {}
    for campaign in campaigns:
        campaign_results = results.get(campaign.id)
        entries = _post_entries(
            campaign, posts.get(campaign.id, []), campaign_results, scheduled_jobs.get(campaign.id), now
        )
        details[campaign.id] = CampaignListDetails(
            published_at=_first_published_at(entries, campaign_results),
            posts=entries,
            thumbnail=_thumbnail(campaign, media.get(campaign.id, [])),
            copy_job_status=copy_jobs.get(campaign.id),
        )
    return details
