import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Mapping, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.post_metrics import FIXED_BY_RECONNECT, NOT_CONNECTED, READING_WINDOW, STORY_WINDOW
from app.schemas.analytics import (
    BestPost,
    ClientPostMetricsResponse,
    ClientSummaryResponse,
    PostMetricItem,
    SeriesPoint,
)
from app.services.campaign_title import POST_FIELDS, campaign_list_title
from app.services.post_formats import takes_trial

# All metrics-capable platforms (Meta + LinkedIn company pages, Story 25.1).
_METRICS_PLATFORMS = ("facebook_page", "instagram", "threads", "linkedin")

# A post is one published ``campaign_posts`` row (Story 36-5a), so a feed post and
# a Reel of one Campaign are two posts. The API keeps the name ``published_post_id``
# for its id.
#
# A reading counts from the current publish on: publishing again keeps the row, and
# the readings before it are about the earlier post. A good reading has a number.
# Each number is the newest one of its kind, so neither a later reading without
# numbers (an expired token, say) nor one with only some of them hides the others.
# The reason is the newest reading's, next to them.
_COLUMNS = ("impressions", "engagements", "likes", "comments", "shares", "reach", "avg_watch_ms")
_IS_CURRENT = "pm.campaign_post_id = cp.id AND pm.captured_at >= cp.published_at AT TIME ZONE 'UTC'"
_HAS_NUMBERS = f"COALESCE({', '.join(f'pm.{column}' for column in _COLUMNS)}) IS NOT NULL"

# One row for each post ``cp``: at most a few hundred readings, through ix_post_metrics_campaign_post_captured.
_NEWEST = ", ".join(
    f"(ARRAY_AGG(pm.{column} ORDER BY pm.captured_at DESC) FILTER (WHERE pm.{column} IS NOT NULL))[1] AS {column}"
    for column in _COLUMNS
)
_LATEST = f"""
    CROSS JOIN LATERAL (
        SELECT {_NEWEST},
               MAX(pm.captured_at) FILTER (WHERE {_HAS_NUMBERS}) AS captured_at,
               MAX(pm.captured_at) AS last_checked_at,
               (ARRAY_AGG(pm.unavailable_reason ORDER BY pm.captured_at DESC))[1] AS unavailable_reason
        FROM post_metrics pm
        WHERE {_IS_CURRENT}
    ) latest
"""

# What ``_title`` and ``_trial`` need of a post ``cp`` and its Campaign ``c``. Of an article only the part
# with its H1 is read.
_NAMED = f"""
    c.id AS campaign_id,
    LEFT(SUBSTRING(c.blog_html FROM '(?i)<h1.*'), 5000) AS blog_html,
    c.origin ->> 'type' AS origin_type,
    c.origin ->> 'title' AS origin_title,
    {', '.join(f'c.{column}' for column in POST_FIELDS)},
    cp.content ->> 'trial' AS trial
"""
# How many points the small chart of a post gets.
_SERIES_POINTS = 10


def _title(row: Mapping) -> str:
    """The Campaign's name, the same as in every other list."""
    return campaign_list_title(SimpleNamespace(
        blog_html=row["blog_html"],
        origin={"type": row["origin_type"], "title": row["origin_title"]},
        **{column: row[column] for column in POST_FIELDS},
    ))


def _trial(row: Mapping) -> Optional[str]:
    """How the post was shared as an Instagram Trial Reel (Story 36-8a), or None."""
    trial = row["trial"] if takes_trial(row["platform"], row["post_format"]) else None
    return trial if trial in ("manual", "auto") else None


async def get_client_summary(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> ClientSummaryResponse:
    """
    Compute client-level rollup from post_metrics via SQL only (AD-A2).
    Latest value per post and number = the newest one since its publish (AD-A3).
    A post counts as tracked from its first reading on, with numbers or without.
    ``freshest_captured_at`` = the newest reading with numbers; ``last_checked_at`` = the newest of all.
    Never 500s on missing data (AD-A10).
    engagement_rate = SUM(engagements) / SUM(impressions) over the posts that have both, NULL-safe: a
    Facebook Story has views and never engagements, and must not lower it.
    """
    result = await session.execute(
        text(f"""
            WITH posts AS (
                SELECT cp.id, cp.published_at, latest.*
                FROM campaign_posts cp
                {_LATEST}
                WHERE cp.client_id = :client_id
                  AND cp.status = 'published'
                  AND cp.platform = ANY(:platforms)
            )
            SELECT
                COUNT(last_checked_at) AS posts_tracked,
                COUNT(*) AS posts_total,
                COUNT(impressions) AS posts_with_impressions,
                SUM(impressions) AS total_impressions,
                SUM(engagements) AS total_engagements,
                SUM(likes) AS total_likes,
                SUM(comments) AS total_comments,
                SUM(shares) AS total_shares,
                SUM(engagements) FILTER (WHERE impressions IS NOT NULL)::float
                    / NULLIF(SUM(impressions) FILTER (WHERE engagements IS NOT NULL), 0)::float AS engagement_rate,
                MAX(captured_at) AS freshest_captured_at,
                MAX(last_checked_at) AS last_checked_at,
                (
                    SELECT id::text
                    FROM posts
                    WHERE engagements > 0
                    ORDER BY engagements DESC, published_at DESC, id
                    LIMIT 1
                ) AS best_post_id
            FROM posts
        """),
        {"client_id": str(client_id), "platforms": list(_METRICS_PLATFORMS)},
    )
    row = result.mappings().first()

    if not row or row["posts_tracked"] == 0:
        return ClientSummaryResponse(
            client_id=client_id,
            total_impressions=None,
            total_engagements=None,
            total_likes=None,
            total_comments=None,
            total_shares=None,
            engagement_rate=None,
            posts_tracked=0,
            posts_total=int(row["posts_total"]) if row else 0,
            best_post=None,
            freshest_captured_at=None,
        )

    best_post: Optional[BestPost] = None
    best_post_id_str = row["best_post_id"]

    if best_post_id_str:
        bp_result = await session.execute(
            text(f"""
                SELECT
                    cp.id AS published_post_id,
                    cp.platform,
                    cp.post_format::text AS post_format,
                    cp.permalink,
                    cp.published_at,
                    {_NAMED},
                    latest.engagements
                FROM campaign_posts cp
                JOIN campaigns c ON c.id = cp.campaign_id
                {_LATEST}
                WHERE cp.id = :ppid
            """),
            {"ppid": best_post_id_str},
        )
        bp_row = bp_result.mappings().first()
        if bp_row:
            best_post = BestPost(
                published_post_id=uuid.UUID(str(bp_row["published_post_id"])),
                campaign_id=bp_row["campaign_id"],
                platform=bp_row["platform"],
                post_format=bp_row["post_format"],
                trial=_trial(bp_row),
                published_at=_with_zone(bp_row["published_at"]),
                campaign_title=_title(bp_row),
                engagements=bp_row["engagements"],
                permalink=bp_row["permalink"],
            )

    return ClientSummaryResponse(
        client_id=client_id,
        total_impressions=int(row["total_impressions"]) if row["total_impressions"] is not None else None,
        total_engagements=int(row["total_engagements"]) if row["total_engagements"] is not None else None,
        total_likes=int(row["total_likes"]) if row["total_likes"] is not None else None,
        total_comments=int(row["total_comments"]) if row["total_comments"] is not None else None,
        total_shares=int(row["total_shares"]) if row["total_shares"] is not None else None,
        engagement_rate=float(row["engagement_rate"]) if row["engagement_rate"] is not None else None,
        posts_tracked=int(row["posts_tracked"]),
        posts_total=int(row["posts_total"]),
        posts_with_impressions=int(row["posts_with_impressions"]),
        best_post=best_post,
        freshest_captured_at=row["freshest_captured_at"],
        last_checked_at=row["last_checked_at"],
    )


async def get_client_post_metrics(
    session: AsyncSession,
    client_id: uuid.UUID,
) -> ClientPostMetricsResponse:
    """
    Return per-post metrics for all published posts of a client, in every Post Format.
    Each number = its newest value since the publish; ``captured_at`` = the newest reading with numbers;
    the reason and ``last_checked_at`` = the newest reading's (AD-A3). What the reason means for the
    reader, also without a reading: ``_reason`` (AD-A5).
    engagement_rate per post = engagements / impressions, NULL-safe (NULLIF).
    Never 500s (AD-A10).
    """
    # All published posts of this client, with their newest numbers
    posts_result = await session.execute(
        text(f"""
            SELECT
                cp.id AS published_post_id,
                cp.platform,
                cp.post_format::text AS post_format,
                cp.published_at,
                cp.permalink,
                NULLIF(cp.platform_post_id, '') IS NOT NULL AS has_post_id,
                {_NAMED},
                c.excerpt AS campaign_excerpt,
                (
                    SELECT MAX(pc.updated_at) FROM platform_connections pc
                    WHERE pc.client_id = cp.client_id AND pc.platform::text = cp.platform
                ) AS connected_at,
                latest.*,
                latest.engagements::float / NULLIF(latest.impressions, 0)::float AS engagement_rate,
                MAX(latest.captured_at) OVER () AS freshest_captured_at,
                MAX(latest.last_checked_at) OVER () AS client_checked_at
            FROM campaign_posts cp
            JOIN campaigns c ON c.id = cp.campaign_id
            {_LATEST}
            WHERE cp.client_id = :client_id
              AND cp.status = 'published'
              AND cp.platform = ANY(:platforms)
            ORDER BY COALESCE(cp.published_at, cp.created_at) DESC, cp.id
        """),
        {"client_id": str(client_id), "platforms": list(_METRICS_PLATFORMS)},
    )
    posts = posts_result.mappings().all()

    if not posts:
        return ClientPostMetricsResponse(
            client_id=client_id,
            items=[],
            freshest_captured_at=None,
        )

    post_ids = [str(p["published_post_id"]) for p in posts]

    # Series for all posts, asc order: the last good readings, and for a Story, which is read twice
    # an hour, points from its whole day.
    series_result = await session.execute(
        text(f"""
            SELECT published_post_id, impressions, engagements, captured_at
            FROM (
                SELECT cp.id AS published_post_id, reading.*
                FROM campaign_posts cp
                CROSS JOIN LATERAL (
                    SELECT pm.impressions, pm.engagements, pm.captured_at
                    FROM post_metrics pm
                    WHERE {_IS_CURRENT} AND {_HAS_NUMBERS}
                    ORDER BY pm.captured_at DESC
                    LIMIT CASE WHEN cp.post_format = 'story' THEN 100 ELSE {_SERIES_POINTS} END
                ) reading
                WHERE cp.id = ANY(:ids)
            ) readings
            ORDER BY published_post_id, captured_at ASC
        """),
        {"ids": post_ids},
    )
    series_map: dict[str, list[SeriesPoint]] = {}
    for r in series_result.mappings().all():
        pid = str(r["published_post_id"])
        series_map.setdefault(pid, []).append(
            SeriesPoint(
                captured_at=r["captured_at"],
                impressions=r["impressions"],
                engagements=r["engagements"],
            )
        )

    items: list[PostMetricItem] = []

    for post in posts:
        pid = str(post["published_post_id"])

        def number(column: str) -> Optional[int]:
            return int(post[column]) if post[column] is not None else None

        reason = _reason(post)
        items.append(
            PostMetricItem(
                published_post_id=uuid.UUID(pid),
                campaign_id=post["campaign_id"],
                platform=post["platform"],
                post_format=post["post_format"],
                trial=_trial(post),
                published_at=_with_zone(post["published_at"]),
                campaign_title=_title(post),
                campaign_excerpt=post["campaign_excerpt"],
                latest_impressions=number("impressions"),
                latest_engagements=number("engagements"),
                latest_likes=number("likes"),
                latest_comments=number("comments"),
                latest_shares=number("shares"),
                latest_reach=number("reach"),
                latest_avg_watch_ms=number("avg_watch_ms"),
                engagement_rate=float(post["engagement_rate"]) if post["engagement_rate"] is not None else None,
                permalink=post["permalink"],
                captured_at=post["captured_at"],
                last_checked_at=post["last_checked_at"],
                series=_spread(series_map.get(pid, [])),
                unavailable_reason=reason,
                last_reason=post["unavailable_reason"] if reason == "story_ended" and not _is_fixed(post) else None,
            )
        )

    return ClientPostMetricsResponse(
        client_id=client_id,
        items=items,
        freshest_captured_at=posts[0]["freshest_captured_at"],
        last_checked_at=posts[0]["client_checked_at"],
    )


def _with_zone(moment: Optional[datetime]) -> Optional[datetime]:
    """``campaign_posts`` and ``platform_connections`` keep UTC without a zone. The readings have one."""
    return moment and moment.replace(tzinfo=timezone.utc)


def _spread(points: list[SeriesPoint]) -> list[SeriesPoint]:
    """At most ``_SERIES_POINTS`` of them, evenly over the whole time, the first and the last included."""
    if len(points) <= _SERIES_POINTS:
        return points
    return [points[round(i * (len(points) - 1) / (_SERIES_POINTS - 1))] for i in range(_SERIES_POINTS)]


# Reasons that pass by themselves, as long as the post is still read.
_WAITING = ("no_data_yet", "unknown")


def _is_fixed(post: Mapping) -> bool:
    """The last reading failed because of the connection, and the account was connected again since."""
    connected_at, checked_at = _with_zone(post["connected_at"]), post["last_checked_at"]
    renewed = connected_at is not None and checked_at is not None and connected_at > checked_at
    return renewed and post["unavailable_reason"] in FIXED_BY_RECONNECT


def _reason(post: Mapping) -> Optional[str]:
    """Why numbers of a published post are missing, old or incomplete. None when there is nothing to say."""
    now = datetime.now(timezone.utc)
    published_at, stored = _with_zone(post["published_at"]), post["unavailable_reason"]
    checked_at, has_numbers = post["last_checked_at"], post["captured_at"] is not None
    if checked_at is None and (not post["has_post_id"] or published_at is None):
        return "post_unknown"  # We never learnt which post it is, or when it went out.
    story_over = post["post_format"] == "story" and published_at is not None and published_at <= now - STORY_WINDOW
    too_old = published_at is not None and published_at < now - READING_WINDOW
    if story_over and not has_numbers:
        return "story_ended"  # Whatever the last reading said: there will be no numbers any more.

    if story_over or too_old:
        # It is not read any more, so nothing can be waited for, and a new connection changes nothing.
        if stored in _WAITING or _is_fixed(post):
            stored = None
        return stored or (None if has_numbers else "too_old")
    if post["connected_at"] is None:
        return NOT_CONNECTED
    if checked_at is None:
        return "no_snapshot"
    return stored or (None if has_numbers else "no_data_yet")
