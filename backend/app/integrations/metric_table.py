"""Which numbers each platform is asked for, per Post Format, and where they are stored (Story 36-5b).

A platform refuses the whole call when a format does not have one of the numbers.
So each format has its own ``core`` list, and an ``optional`` list that a call can
do without. To add or drop a number, change this table and nothing else.

Documentation read on 2026-12-28:
  Instagram  developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights
  Facebook   developers.facebook.com/docs/graph-api/reference/insights
             developers.facebook.com/docs/graph-api/reference/video/video_insights
  Threads    developers.facebook.com/docs/threads/insights
  LinkedIn   learn.microsoft.com, Community Management, version 202611: organization share
             statistics, member post statistics, member video statistics
Left out on purpose: ``post_impressions_unique`` on Reels (retired in June 2026) and
``navigation`` on Stories (needs a breakdown).
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Collection, Hashable, Mapping, Optional

import sentry_sdk

logger = logging.getLogger(__name__)

INSTAGRAM, FACEBOOK, THREADS = "instagram", "facebook_page", "threads"

# A reading that lost something to a passing trouble says so in ``raw`` under this key. The sweep
# does not count it as a reading when it decides what is due (``workers/analytics.py``).
TEMPORARY = "_temporary"
RATE_LIMITED, SERVER_ERROR, NO_ANSWER = "rate_limited", "server_error", "no_answer"

# What a column is made of: the first of these groups that was given, added up.
Groups = tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class MetricSet:
    endpoint: str
    core: tuple[str, ...]
    columns: Mapping[str, Groups]  # column of ``post_metrics`` -> names of numbers
    optional: tuple[str, ...] = ()
    # Sent with every question about insights.
    params: Mapping[str, str] = field(default_factory=dict)
    # Read from the post itself, not from its insights.
    object_fields: str = ""
    # True: read them only when the insights gave nothing.
    object_instead: bool = False
    # Numbers that the post itself gives as well as the insights.
    also_on_object: frozenset[str] = frozenset()
    # Asked for alone when the platform holds numbers back because they are small.
    when_small: tuple[str, ...] = ()
    # The reason when the platform refuses every number.
    refused_reason: str = "metric_unsupported"
    # A value below this says nothing about the post: it stays in ``raw`` and is not stored as a number.
    doubtful_below: Mapping[str, int] = field(default_factory=dict)
    # (average, total, count). An average that is far from total / count is in another unit: doubtful too.
    average_of: Optional[tuple[str, str, str]] = None

    @property
    def names(self) -> tuple[str, ...]:
        return self.core + self.optional

    def read(
        self, values: Mapping[str, Optional[int]], missing: Collection[str] = (),
    ) -> dict[str, Optional[int]]:
        """The columns for ``values``. A column without a given number is None, never 0.

        ``missing`` names numbers that did not come this time but may come the next. A
        sum without one of them would be too low and would replace the last good one, so
        that column is None. A number that the platform does not give is just left out.
        """
        doubtful = {name for name, value in values.items() if self._is_doubtful(name, value, values)}
        return {column: self._read_one(groups, values, missing, doubtful) for column, groups in self.columns.items()}

    @staticmethod
    def _read_one(
        groups: Groups, values: Mapping[str, Optional[int]], missing: Collection[str], doubtful: set[str],
    ) -> Optional[int]:
        for names in groups:
            # A doubtful 0 adds nothing to a sum, any other doubtful value makes it wrong.
            if any(name in missing or (name in doubtful and values[name]) for name in names):
                return None
            given = [values[name] for name in names if values.get(name) is not None and name not in doubtful]
            if given:
                return sum(given)
        return None

    def _is_doubtful(self, name: str, value: Optional[int], values: Mapping[str, Optional[int]]) -> bool:
        if value is None:
            return False
        if value < self.doubtful_below.get(name, value):
            return True
        if self.average_of is None or name != self.average_of[0]:
            return False
        total, count = (values.get(other) for other in self.average_of[1:])
        return bool(total and count) and not 0.1 <= value * count / total <= 10


def _sum(*names: str) -> Groups:
    return (names,)


_IG_CORE = ("views", "reach", "likes", "comments", "saved", "shares")
_IG_COLUMNS = {
    "impressions": _sum("views"),
    "reach": _sum("reach"),
    "engagements": _sum("likes", "comments", "saved", "shares"),
    "likes": _sum("likes"),
    "comments": _sum("comments"),
    "shares": _sum("shares"),
}
_IG_POST = MetricSet("insights", _IG_CORE, _IG_COLUMNS)

# Every Facebook number below has this period. Without it Facebook may answer for a day as well.
_LIFETIME = {"period": "lifetime"}
# "like" includes "care". If Meta adds a reaction, add its counter here.
FB_REACTIONS = tuple(f"post_reactions_{kind}_total" for kind in ("like", "love", "wow", "haha", "sorry", "anger"))
# ``object_*`` come from ``object_fields``, ``social_*`` out of the map ``post_video_social_actions``.
_FB_COLUMNS = {
    "impressions": _sum("post_media_view"),
    "reach": _sum("post_total_media_view_unique"),
    "engagements": _sum(*FB_REACTIONS, "object_comments", "object_shares"),
    "likes": _sum(*FB_REACTIONS),
    "comments": _sum("object_comments"),
    "shares": _sum("object_shares"),
}

_THREADS_POST = MetricSet(
    "insights",
    ("views", "likes", "replies", "reposts", "quotes"),
    {
        "impressions": _sum("views"),
        "engagements": _sum("likes", "replies", "reposts", "quotes", "shares"),
        "likes": _sum("likes"),
        "comments": _sum("replies"),
        "shares": _sum("reposts", "shares"),
    },
    optional=("shares",),
)

METRICS: dict[tuple[str, str], MetricSet] = {
    (INSTAGRAM, "feed"): _IG_POST,
    (INSTAGRAM, "carousel"): _IG_POST,
    (INSTAGRAM, "reel"): MetricSet(
        "insights",
        _IG_CORE,
        {
            **_IG_COLUMNS,
            # Like a Story: Instagram's own total, else its parts.
            "engagements": (("total_interactions",), *_IG_COLUMNS["engagements"]),
            "avg_watch_ms": _sum("ig_reels_avg_watch_time"),
        },
        optional=("total_interactions", "ig_reels_avg_watch_time", "ig_reels_video_view_total_time"),
        # Meta does not state the unit. Below 100 it can only be seconds. The total time has no
        # column: it is asked for to notice an average in another unit.
        doubtful_below={"ig_reels_avg_watch_time": 100},
        average_of=("ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "views"),
    ),
    (INSTAGRAM, "story"): MetricSet(
        "insights",
        ("views", "reach", "replies", "shares"),
        {
            "impressions": _sum("views"),
            "reach": _sum("reach"),
            "engagements": (("total_interactions",), ("replies", "shares")),
            "comments": _sum("replies"),
            "shares": _sum("shares"),
        },
        optional=("total_interactions",),
        # Meta refuses the whole call when any of the values is below 5, not only the viewers.
        when_small=("views", "reach"),
        # Meta answers 0 replies for every Story made in Europe or Japan, whatever the real count.
        doubtful_below={"replies": 1},
    ),
    (FACEBOOK, "feed"): MetricSet(
        "insights",
        FB_REACTIONS,
        _FB_COLUMNS,
        optional=("post_media_view", "post_total_media_view_unique"),
        params=_LIFETIME,
        # ``limit(0)``: the count, never what other people wrote.
        object_fields="comments.limit(0).summary(true),shares",
    ),
    # Best effort: Meta documents ``post_media_view`` for Stories too, but not which other numbers
    # they have. So a Facebook Story never has engagements.
    (FACEBOOK, "story"): MetricSet(
        "insights",
        ("post_media_view",),
        {column: _FB_COLUMNS[column] for column in ("impressions", "reach")},
        optional=("post_total_media_view_unique",),
        params=_LIFETIME,
        refused_reason="post_stats_unsupported",
    ),
    # Meta lists ``pages_manage_engagement`` for this edge, and the app does not ask for it. When
    # Meta refuses, the likes and comments of the video itself are read (``pages_read_engagement``).
    # Its documentation lists no field with the views.
    (FACEBOOK, "reel"): MetricSet(
        "video_insights",
        ("blue_reels_play_count", "post_video_likes_by_reaction_type", "post_video_social_actions"),
        {
            "impressions": _sum("blue_reels_play_count"),
            "engagements": (
                ("post_video_likes_by_reaction_type", "post_video_social_actions"), ("object_likes", "object_comments")),
            "likes": (("post_video_likes_by_reaction_type",), ("object_likes",)),
            "comments": (("social_comments",), ("object_comments",)),
            "shares": _sum("social_shares"),
            "avg_watch_ms": _sum("post_video_avg_time_watched"),  # documented in milliseconds
        },
        optional=("post_video_avg_time_watched",),
        params=_LIFETIME,
        object_fields="likes.limit(0).summary(true),comments.limit(0).summary(true)",
        object_instead=True,
        also_on_object=frozenset({"post_video_likes_by_reaction_type"}),
        refused_reason="reel_stats_unsupported",
    ),
    (THREADS, "feed"): _THREADS_POST,
    (THREADS, "carousel"): _THREADS_POST,
    (THREADS, "video"): _THREADS_POST,
}

# LinkedIn has the same numbers for every format; what differs is who posted.
# A company page answers with all of them at once.
LINKEDIN_PAGE = MetricSet(
    "organizationalEntityShareStatistics",
    ("impressionCount", "uniqueImpressionsCount", "likeCount", "commentCount", "shareCount", "clickCount"),
    {
        "impressions": _sum("impressionCount"),
        "reach": _sum("uniqueImpressionsCount"),
        "engagements": _sum("likeCount", "commentCount", "shareCount", "clickCount"),
        "likes": _sum("likeCount"),
        "comments": _sum("commentCount"),
        "shares": _sum("shareCount"),
    },
    # LinkedIn documents that this one can be negative.
    doubtful_below={"likeCount": 0},
)
# A member post is asked for one number per call. The last three are kept in ``raw`` only.
LINKEDIN_MEMBER = MetricSet(
    "memberCreatorPostAnalytics",
    (
        "IMPRESSION", "MEMBERS_REACHED", "REACTION", "COMMENT", "RESHARE", "POST_SAVE", "LINK_CLICKS",
        "POST_SEND", "FOLLOWER_GAINED_FROM_CONTENT", "PROFILE_VIEW_FROM_CONTENT",
    ),
    {
        "impressions": _sum("IMPRESSION"),
        "reach": _sum("MEMBERS_REACHED"),
        "engagements": _sum("REACTION", "COMMENT", "RESHARE", "POST_SAVE", "LINK_CLICKS"),
        "likes": _sum("REACTION"),
        "comments": _sum("COMMENT"),
        "shares": _sum("RESHARE"),
    },
)
# Asked on top of ``LINKEDIN_MEMBER``, for videos only. The average is the watch time (in
# milliseconds) divided by the plays, so no number goes into a column as it is.
LINKEDIN_MEMBER_VIDEO = MetricSet("memberCreatorVideoAnalytics", ("VIDEO_PLAY", "VIDEO_WATCH_TIME"), {})


def format_of(post) -> str:
    post_format = getattr(post, "post_format", None)
    return getattr(post_format, "value", post_format) or "feed"


def metrics_for(platform: str, post_format: str) -> MetricSet:
    """What a Meta platform is asked for. A format without an entry is asked for like a feed post."""
    return METRICS.get((platform, post_format)) or METRICS[(platform, "feed")]


# ── Remembered for a day, in this process ─────────────────────────────────────

class DayMemory:
    """Things that were found out, each for 24 hours. A new start of the backend forgets them."""

    def __init__(self) -> None:
        self._until: dict[Hashable, float] = {}

    def add(self, key: Hashable) -> None:
        now = time.monotonic()
        self._until = {old: until for old, until in self._until.items() if until > now}
        self._until[key] = now + 24 * 60 * 60

    def __contains__(self, key: Hashable) -> bool:
        until = self._until.get(key)
        return until is not None and until > time.monotonic()

    def clear(self) -> None:
        self._until.clear()


# What a platform refused, so that it is not asked again in every sweep: (platform, format, number),
# ("post", id) for a post without a single number, ("edge", client) for the numbers of Facebook Reels.
refused = DayMemory()
_reported = DayMemory()


def forget_all() -> None:
    refused.clear()
    _reported.clear()


def report_refused(
    platform: str, post_format: str, number: str, code: object = None, position: Optional[int] = None,
) -> None:
    """Tell Sentry, once a day per platform, format and number, that a platform refused it.

    Only names of ours, the platform's code and the position it named go out: its message can quote the post.
    """
    kind = (platform, post_format, number)
    if kind in _reported:
        return
    _reported.add(kind)
    at = "" if position is None else f", number {position + 1} of the list"
    sentry_sdk.capture_message(
        f"{platform} refused a number of a {post_format} post: {number} (code {code}{at})", level="warning")


def log_unreadable(platform: str, post_format: str) -> None:
    """Once a day per platform and format: the platform answered, but with nothing we can read."""
    kind = ("unreadable", platform, post_format)
    if kind not in _reported:
        _reported.add(kind)
        logger.warning("metrics: %s answered with nothing readable about a %s post", platform, post_format)
