"""Each Post Format is asked for the numbers it has (Story 36-5b).

Every platform answer is faked. The names that are asked for are written out here
once more on purpose: a change of ``metric_table.py`` has to be made in both places.
"""
import contextlib
import json
import logging
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.integrations import linkedin_metrics, meta_metrics, metric_table
from app.services.post_formats import PUBLISHABLE_FORMATS_BY_PLATFORM

NOW = datetime.now(timezone.utc)
META_CREDS = {"page_access_token": "t", "user_access_token": "t"}
MEMBER_CREDS = {"access_token": "t", "target": "personal", "scopes": "r_member_postAnalytics"}

IG = "views,reach,likes,comments,saved,shares"
REEL = "total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time"
REACTIONS = ",".join(f"post_reactions_{kind}_total" for kind in ("like", "love", "wow", "haha", "sorry", "anger"))
FB_REEL = "blue_reels_play_count,post_video_likes_by_reaction_type,post_video_social_actions"
FB_POST_ITSELF = "comments.limit(0).summary(true),shares"
FB_REEL_ITSELF = "likes.limit(0).summary(true),comments.limit(0).summary(true)"
THREADS = "views,likes,replies,reposts,quotes"

# (platform, format, core list, optional list)
ASKED = [
    ("instagram", "feed", IG, ""),
    ("instagram", "carousel", IG, ""),
    ("instagram", "reel", IG, REEL),
    ("instagram", "story", "views,reach,replies,shares", "total_interactions"),
    ("facebook_page", "feed", REACTIONS, "post_media_view,post_total_media_view_unique"),
    ("facebook_page", "story", "post_media_view", "post_total_media_view_unique"),
    ("facebook_page", "reel", FB_REEL, "post_video_avg_time_watched"),
    ("threads", "feed", THREADS, "shares"),
    ("threads", "carousel", THREADS, "shares"),
    ("threads", "video", THREADS, "shares"),
]
WITH_OPTIONAL = [row for row in ASKED if row[3]]
# Every number has a value of its own, so that a mix-up of two of them shows.
GIVEN = {name: 1000 + 7 * i for i, name in enumerate(
    dict.fromkeys(name for *_, core, optional in ASKED for name in f"{core},{optional}".split(",") if name))}
GIVEN["ig_reels_video_view_total_time"] = GIVEN["ig_reels_avg_watch_time"] * GIVEN["views"]
VIEWS = {"facebook_page": "post_media_view"}
MEMBER = [
    "IMPRESSION", "MEMBERS_REACHED", "REACTION", "COMMENT", "RESHARE", "POST_SAVE", "LINK_CLICKS", "POST_SEND",
    "FOLLOWER_GAINED_FROM_CONTENT", "PROFILE_VIEW_FROM_CONTENT",
]


def _views(platform, post_format):
    return GIVEN["blue_reels_play_count" if (platform, post_format) == ("facebook_page", "reel")
                 else VIEWS.get(platform, "views")]


@pytest.fixture(autouse=True)
def reports(monkeypatch):
    """What Sentry is told. Every test starts as a fresh process."""
    told = []
    metric_table.forget_all()
    monkeypatch.setattr(metric_table.sentry_sdk, "capture_message", lambda message, **_kwargs: told.append(message))
    monkeypatch.setattr(meta_metrics.asyncio, "sleep", AsyncMock())
    return told


def _error(code, message="", subcode=None, status=400):
    return status, {"error": {"code": code, "message": message, "error_subcode": subcode}}


def _data(period="lifetime", **values):
    return 200, {"data": [{"name": name, "period": period, "values": [{"value": v}]} for name, v in values.items()]}


def _use(monkeypatch, get):
    """Send every request to ``get``. No real client: each one takes a second to load its certificates."""
    client = SimpleNamespace(get=get)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: contextlib.nullcontext(client))


class Meta:
    """A Meta that gives every number (``GIVEN``), except the refused and the special ones."""

    def __init__(self, refused=(), **values):
        self.refused, self.values, self.itself = set(refused), values, (200, {})
        self.always = None  # one answer to every question about insights
        self.nth: dict = {}  # the answer to the first, second... question, or an error to raise
        self.message = "(#100) metric[1] must be one of the following values"
        self.asked: list[str] = []
        self.paths: list[str] = []
        self.periods: list = []

    async def get(self, url, params=None, **_kwargs):
        self.paths.append(url.split("/", 4)[4])
        self.asked.append(params.get("metric") or params["fields"])
        self.periods.append(params.get("period"))
        special = self.nth.get(len(self.asked))
        if isinstance(special, Exception):
            raise special
        if special:
            status, body = special
        elif "fields" in params:
            status, body = self.itself
        elif self.always:
            status, body = self.always
        elif self.refused & (names := set(params["metric"].split(","))):
            status, body = _error(100, self.message)
        else:
            status, body = _data(**{name: {**GIVEN, **self.values}[name] for name in sorted(names)})
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))


CLIENT = uuid.uuid4()


def _post(platform, post_format, ref="77", client_id=CLIENT):
    return SimpleNamespace(
        id=uuid.uuid4(), client_id=client_id, platform=platform, post_format=post_format, platform_post_id=ref)


@pytest.fixture
def read(monkeypatch):
    async def run(meta, platform, post_format, post=None):
        _use(monkeypatch, meta.get)
        [snap] = await meta_metrics.fetch([post or _post(platform, post_format)], META_CREDS, platform)
        return snap
    return run


def _numbers(snap):
    return {
        column: value for column in
        ("impressions", "reach", "engagements", "likes", "comments", "shares", "avg_watch_ms")
        if (value := getattr(snap, column)) is not None
    }


# ── What is asked for ─────────────────────────────────────────────────────────


def test_every_format_we_publish_has_its_own_entry():
    # X costs money, LinkedIn has its own reader, and no numbers are read from YouTube.
    published = {
        (platform, post_format.value)
        for platform, formats in PUBLISHABLE_FORMATS_BY_PLATFORM.items() if platform not in ("x", "linkedin", "youtube")
        for post_format in formats
    }
    assert set(metric_table.METRICS) == published == {row[:2] for row in ASKED}


@pytest.mark.parametrize("platform, post_format, core, optional", ASKED)
async def test_each_format_is_asked_for_its_own_numbers(read, reports, platform, post_format, core, optional):
    meta = Meta()
    snap = await read(meta, platform, post_format)
    assert meta.asked[0] == (f"{core},{optional}" if optional else core)
    edge = "video_insights" if (platform, post_format) == ("facebook_page", "reel") else "insights"
    assert meta.paths[0] == f"77/{edge}"
    # Only a Facebook post has numbers outside its insights.
    assert meta.asked[1:] == ([FB_POST_ITSELF] if (platform, post_format) == ("facebook_page", "feed")
                              else [])
    assert snap.unavailable_reason is None and snap.impressions == _views(platform, post_format)
    # Only Facebook can answer for a day or a week as well.
    assert meta.periods[0] == ("lifetime" if platform == "facebook_page" else None)
    assert reports == [] and "_temporary" not in snap.raw


@pytest.mark.parametrize("platform, post_format, values, numbers", [
    ("instagram", "carousel", dict(views=90, reach=70, likes=5, comments=2, saved=3, shares=1),
     dict(impressions=90, reach=70, engagements=11, likes=5, comments=2, shares=1)),
    ("instagram", "reel",
     dict(views=90, reach=70, likes=5, comments=2, saved=3, shares=1, total_interactions=99,
          ig_reels_avg_watch_time=4200, ig_reels_video_view_total_time=378000),
     dict(impressions=90, reach=70, engagements=99, likes=5, comments=2, shares=1, avg_watch_ms=4200)),
    ("instagram", "story", dict(views=90, reach=70, replies=4, shares=1, total_interactions=6),
     dict(impressions=90, reach=70, engagements=6, comments=4, shares=1)),
    ("facebook_page", "story", dict(post_media_view=50, post_total_media_view_unique=40), dict(impressions=50, reach=40)),
    ("facebook_page", "reel",
     dict(blue_reels_play_count=300, post_video_avg_time_watched=99,
          post_video_likes_by_reaction_type={"REACTION_LIKE": 7, "REACTION_LOVE": 2},
          post_video_social_actions={"COMMENT": 3, "SHARE": 1}),
     dict(impressions=300, engagements=13, likes=9, comments=3, shares=1, avg_watch_ms=99)),
    ("threads", "video", dict(views=90, likes=5, replies=2, reposts=3, quotes=1, shares=4),
     dict(impressions=90, engagements=15, likes=5, comments=2, shares=7)),
])
async def test_each_number_goes_into_its_column(read, platform, post_format, values, numbers):
    snap = await read(Meta(**values), platform, post_format)
    assert _numbers(snap) == numbers


async def test_a_facebook_post_with_several_images(read):
    meta = Meta(post_media_view=50, post_total_media_view_unique=40, **{n: 2 for n in REACTIONS.split(",")})
    meta.itself = 200, {"comments": {"summary": {"total_count": 3}}, "shares": {"count": 1}}
    snap = await read(meta, "facebook_page", "feed")
    assert _numbers(snap) == dict(impressions=50, reach=40, engagements=16, likes=12, comments=3, shares=1)


# ── None, never a made-up 0 ───────────────────────────────────────────────────


async def test_a_number_that_is_not_given_is_none_and_a_given_zero_is_zero(read):
    """Meta leaves out what it does not have at the moment. A sum without it would be too low."""
    meta = Meta()
    meta.always = _data(views=0, likes=0)
    snap = await read(meta, "instagram", "feed")
    assert (_numbers(snap), snap.unavailable_reason) == (dict(impressions=0, likes=0), "no_data_yet")


@pytest.mark.parametrize("watch, total, stored", [
    (8, 8000, None), (99, 99000, None), (100, 100_000, 100), (8250, 6_000_000, 8250), (8250, 0, 8250),
    (120, 120_000_000, None),  # 120 is seconds: 1000 views took 120,000 seconds in milliseconds.
])
async def test_an_instagram_watch_time_that_may_be_seconds_is_kept_in_raw_only(read, watch, total, stored):
    meta = Meta(views=1000, ig_reels_avg_watch_time=watch, ig_reels_video_view_total_time=total)
    snap = await read(meta, "instagram", "reel")
    assert snap.avg_watch_ms == stored
    assert {"name": "ig_reels_avg_watch_time", "period": "lifetime", "values": [{"value": watch}]} in snap.raw["data"]


async def test_no_replies_to_a_story_is_not_a_zero(read):
    """Meta answers 0 for every Story made in Europe or Japan."""
    snap = await read(Meta(replies=0, shares=0), "instagram", "story")
    assert (snap.comments, snap.shares) == (None, 0)


async def test_an_empty_map_says_nothing(read):
    snap = await read(Meta(post_video_likes_by_reaction_type={}, post_video_social_actions={}), "facebook_page", "reel")
    assert (snap.likes, snap.engagements, snap.impressions) == (None, None, GIVEN["blue_reels_play_count"])


async def test_a_post_without_insights_keeps_its_comments_and_says_why(read):
    meta = Meta()
    meta.always, meta.itself = (200, {"data": []}), (200, {"comments": {"summary": {"total_count": 2}}})
    snap = await read(meta, "facebook_page", "feed")
    # Without the reactions there is no sum: 2 would replace the last full one.
    assert (_numbers(snap), snap.unavailable_reason) == (dict(comments=2), "no_data_yet")


async def test_a_facebook_story_never_has_engagements(read):
    snap = await read(Meta(post_media_view=0, post_total_media_view_unique=0), "facebook_page", "story")
    assert (_numbers(snap), snap.engagements) == (dict(impressions=0, reach=0), None)


async def test_the_reach_is_not_shown_as_views(read):
    meta = Meta()
    meta.always = _data(reach=70, likes=1, comments=1, saved=1, shares=1)
    snap = await read(meta, "instagram", "feed")
    assert (snap.impressions, snap.reach) == (None, 70)


async def test_only_the_lifetime_total_is_a_number_of_the_post(read):
    """An answer can hold several periods, one page or item for each."""
    meta = Meta()
    day, week, lifetime = (_data(period, post_media_view=v)[1]["data"] for period, v in
                           (("day", 3), ("week", 9), ("lifetime", 50)))
    meta.always = 200, {"data": [*lifetime, *day, *week]}
    assert (await read(meta, "facebook_page", "story")).impressions == 50
    meta.always = 200, {"data": [*day, *week, *lifetime]}
    assert (await read(meta, "facebook_page", "story")).impressions == 50
    meta.always = 200, {"data": [*day, *week]}
    snap = await read(meta, "facebook_page", "story")
    assert (snap.impressions, snap.unavailable_reason) == (None, "unknown")


async def test_what_people_wrote_under_a_post_is_not_stored(read):
    meta = Meta()
    meta.itself = 200, {
        "id": "77",
        "comments": {"data": [{"message": "SECRET words", "from": {"name": "SECRET Person"}}],
                     "paging": {"cursors": {"after": "SECRET"}}, "summary": {"order": "ranked", "total_count": 4}},
        "shares": {"count": 2},
    }
    snap = await read(meta, "facebook_page", "feed")
    assert (snap.comments, snap.shares) == (4, 2)
    assert snap.raw["_object"] == {"comments": {"summary": {"total_count": 4}}, "shares": {"count": 2}}
    assert "SECRET" not in json.dumps(snap.raw)


@pytest.mark.parametrize("answer", [
    (200, {"data": [{"name": "views", "values": []}]}),
    (200, {"data": [{"name": "views", "total_value": {"value": 4}}]}),
    (200, {"data": "soon"}),
    (200, {}),
    (200, ["a list"]),
])
async def test_an_answer_nobody_can_read_is_unknown_and_logged_once(read, caplog, answer):
    meta = Meta()
    meta.always = answer
    with caplog.at_level(logging.WARNING):
        snaps = [await read(meta, "threads", "feed") for _ in range(2)]
    assert [(s.unavailable_reason, _numbers(s)) for s in snaps] == [("unknown", {})] * 2
    assert caplog.text.count("answered with nothing readable about a feed post") == 1


async def test_an_answer_without_json_is_unknown(monkeypatch):
    async def get(url, **_kwargs):
        return httpx.Response(200, text="<html>", request=httpx.Request("GET", url))

    _use(monkeypatch, get)
    [snap] = await meta_metrics.fetch([_post("instagram", "feed")], META_CREDS, "instagram")
    assert snap.unavailable_reason == "unknown"


# ── A refused number ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("platform, post_format, core, optional", WITH_OPTIONAL)
async def test_the_second_call_asks_for_the_core_list_only(read, platform, post_format, core, optional):
    meta = Meta(refused=optional.split(","))
    snap = await read(meta, platform, post_format)
    assert meta.asked[:2] == [f"{core},{optional}", core]
    assert snap.unavailable_reason is None
    assert snap.impressions == (
        None if "post_media_view" in optional.split(",") else _views(platform, post_format))
    assert snap.raw["_refused"] == optional.split(",")


@pytest.mark.parametrize("platform, post_format, core, retired", [
    (platform, post_format, core, name) for platform, post_format, core, optional in WITH_OPTIONAL
    for name in optional.split(",")
])
async def test_a_retired_optional_number_costs_only_itself(read, reports, platform, post_format, core, retired):
    whole = await read(Meta(), platform, post_format)
    snap = await read(Meta(refused=[retired]), platform, post_format)
    names = lambda raw: {item["name"] for item in raw["data"]}  # noqa: E731
    assert names(whole.raw) - names(snap.raw) == {retired}
    assert reports == [f"{platform} refused a number of a {post_format} post: {retired} (code 100)"]


@pytest.mark.parametrize("platform, post_format, core, optional", ASKED)
async def test_a_retired_core_number_costs_only_itself(read, reports, platform, post_format, core, optional):
    retired = core.split(",")[-1]
    snap = await read(meta := Meta(refused=[retired]), platform, post_format)
    given = {item["name"] for item in snap.raw.get("data", [])}
    assert given == set(f"{core},{optional}".split(",")) - {retired, ""}
    assert reports == [f"{platform} refused a number of a {post_format} post: {retired} (code 100)"]
    assert len([a for a in meta.asked if "," not in a]) >= 1


async def test_a_refused_number_is_left_out_for_a_day(read, reports, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(metric_table.time, "monotonic", lambda: clock[0])
    retired = "ig_reels_video_view_total_time"
    meta = Meta(refused=[retired])
    await read(meta, "instagram", "reel")
    assert len(meta.asked) == 5
    for hours in (0, 23):
        clock[0] = 1000.0 + hours * 3600
        meta.asked.clear()
        snap = await read(meta, "instagram", "reel")
        assert meta.asked == [f"{IG},total_interactions,ig_reels_avg_watch_time"]
        assert snap.raw["_refused"] == [retired] and snap.unavailable_reason is None
    clock[0] = 1000.0 + 24 * 3600
    meta.asked.clear()
    await read(meta, "instagram", "reel")
    assert len(meta.asked) == 5 and len(reports) == 2  # Asked and reported again: it may be back.


async def test_a_post_without_any_number_does_not_close_its_format(read, reports):
    odd, meta = _post("instagram", "feed"), Meta(refused=IG.split(","))
    for calls in (7, 1):  # The search is not made again for the same post.
        meta.asked.clear()
        assert (await read(meta, "instagram", "feed", odd)).unavailable_reason == "metric_unsupported"
        assert len(meta.asked) == calls
    other = Meta()
    assert (await read(other, "instagram", "feed")).impressions == GIVEN["views"]
    assert other.asked == [IG] and reports == [
        f"instagram refused a number of a feed post: {IG} (code 100, number 2 of the list)"]


async def test_a_number_closed_like_a_permission_costs_only_itself(read):
    """Meta may answer 10 or 200 for one number, and would give the others."""
    closed = "total_interactions"
    meta = Meta()
    meta.nth = {1: _error(200), 3: _error(200)}
    snap = await read(meta, "instagram", "story")
    assert meta.asked == [f"views,reach,replies,shares,{closed}", "views,reach,replies,shares", closed]
    assert (snap.unavailable_reason, snap.raw["_refused"]) == (None, [closed])
    assert snap.engagements == GIVEN["replies"] + GIVEN["shares"]


async def test_sentry_hears_of_a_refused_number_once(read, reports):
    for _ in range(3):
        await read(Meta(refused=["shares"]), "threads", "feed")
    assert len(reports) == 1
    await read(Meta(refused=["shares"]), "threads", "video")
    assert len(reports) == 2


@pytest.mark.parametrize("platform, post_format, reason", [
    ("instagram", "feed", "metric_unsupported"),
    ("instagram", "carousel", "metric_unsupported"),
    ("instagram", "reel", "metric_unsupported"),
    ("instagram", "story", "metric_unsupported"),
    ("threads", "feed", "metric_unsupported"),
    ("facebook_page", "feed", "metric_unsupported"),
    ("facebook_page", "story", "post_stats_unsupported"),
])
async def test_a_refused_core_list_is_a_reason_and_not_no_data_yet(read, reports, platform, post_format, reason):
    [(core, optional)] = [row[2:] for row in ASKED if row[:2] == (platform, post_format)]
    meta = Meta()
    meta.always = _error(100, "(#100) The value must be a valid insights metric")
    snap = await read(meta, platform, post_format)
    whole = f"{core},{optional}" if optional else core
    # The whole list, the core list, then each number alone. Nothing is asked twice.
    single = [name for name in whole.split(",") if name != core]
    asked = [a for a in meta.asked if a != FB_POST_ITSELF]
    assert asked == ([whole, core] if optional else [core]) + single and len(set(asked)) == len(asked)
    assert (snap.unavailable_reason, _numbers(snap)) == (reason, {})
    assert reports == [f"{platform} refused a number of a {post_format} post: {whole} (code 100)"]


# ── A trouble that passes ─────────────────────────────────────────────────────


TROUBLES = [
    (_error(4, "Application request limit reached"), "rate_limited"),
    (_error(80002), "rate_limited"),
    ((429, {}), "rate_limited"),
    ((500, {}), "server_error"),
    (_error(2, "Service temporarily unavailable"), "server_error"),
    (httpx.ReadTimeout("slow"), "no_answer"),
    (httpx.ConnectError("down"), "no_answer"),
]


@pytest.mark.parametrize("trouble, mark", TROUBLES)
async def test_a_trouble_after_the_core_list_keeps_the_core_numbers(read, reports, trouble, mark):
    meta = Meta(refused=[REEL.split(",")[0]])
    meta.nth = {3: trouble}
    snap = await read(meta, "instagram", "reel")
    assert len(meta.asked) == 3 and reports == []  # It stops there and blames no number.
    # The total was not refused but lost, so its parts do not stand in for it.
    assert (snap.impressions, snap.likes, snap.engagements) == (GIVEN["views"], GIVEN["likes"], None)
    assert (snap.unavailable_reason, snap.raw["_temporary"]) == ("unknown", mark)


@pytest.mark.parametrize("trouble, mark", TROUBLES)
async def test_a_trouble_with_the_first_question_is_a_reading_to_repeat(read, trouble, mark):
    meta = Meta()
    meta.nth = {1: trouble}
    snap = await read(meta, "threads", "feed")
    assert (snap.unavailable_reason, _numbers(snap), snap.raw["_temporary"]) == ("unknown", {}, mark)


@pytest.mark.parametrize("trouble, mark", TROUBLES)
async def test_a_facebook_post_whose_second_call_fails_has_no_low_sum(read, trouble, mark):
    meta = Meta(**{name: 2 for name in REACTIONS.split(",")})
    meta.nth = {2: trouble}
    snap = await read(meta, "facebook_page", "feed")
    assert (snap.likes, snap.engagements, snap.comments, snap.shares) == (12, None, None, None)
    assert (snap.unavailable_reason, snap.raw["_temporary"]) == ("unknown", mark)


@pytest.mark.parametrize("trouble, mark", TROUBLES)
async def test_threads_shares_that_fail_once_leave_no_low_sum(read, trouble, mark):
    """The list is refused, and the call for ``shares`` alone fails: nobody knows whether they are refused."""
    meta = Meta(refused=["shares"])
    meta.nth = {3: trouble}
    snap = await read(meta, "threads", "feed")
    assert (snap.shares, snap.engagements, snap.likes) == (None, None, GIVEN["likes"])
    assert (snap.unavailable_reason, snap.raw["_temporary"]) == ("unknown", mark)
    assert ("threads", "feed", "shares") not in metric_table.refused


async def test_threads_shares_that_are_refused_are_left_out_of_the_sum(read):
    snap = await read(Meta(refused=["shares"], reposts=3, likes=5, replies=2, quotes=1), "threads", "feed")
    assert (snap.shares, snap.engagements, snap.unavailable_reason) == (3, 11, None)


@pytest.mark.parametrize("trouble, mark", TROUBLES)
async def test_only_a_rate_limit_ends_the_batch(monkeypatch, trouble, mark):
    meta = Meta()
    meta.nth = {2: trouble}
    _use(monkeypatch, meta.get)
    posts = [_post("instagram", "feed", ref=str(i)) for i in range(4)]
    snaps = await meta_metrics.fetch(posts, META_CREDS, "instagram")
    assert [s.unavailable_reason for s in snaps] == (
        [None, "unknown"] if mark == "rate_limited" else [None, "unknown", None, None])
    # Posts are read with a pause between them, also after a reconnect that makes many of them due.
    assert [call.args for call in meta_metrics.asyncio.sleep.await_args_list] == [(0.2,)] * (len(snaps) - 1)


@pytest.mark.parametrize("answer", [_error(200), _error(100, subcode=33), (500, {}), (200, {"data": []}), _error(1)])
async def test_comments_and_shares_are_read_without_insights(read, answer):
    meta = Meta()
    meta.always, meta.itself = answer, (200, {"comments": {"summary": {"total_count": 2}}, "shares": {"count": 1}})
    snap = await read(meta, "facebook_page", "feed")
    assert (snap.comments, snap.shares, snap.likes) == (2, 1, None) and snap.unavailable_reason
    # Only Pages under 100 likes never get reactions. For the others a sum of 3 would be too low.
    assert snap.engagements == (3 if snap.unavailable_reason == "page_under_100_likes" else None)


@pytest.mark.parametrize("answer", [_error(190), _error(17)])
async def test_comments_are_not_asked_for_in_vain(read, answer):
    meta = Meta()
    meta.always = answer
    await read(meta, "facebook_page", "feed")
    assert FB_POST_ITSELF not in meta.asked


# ── Small Stories ─────────────────────────────────────────────────────────────

SMALL = _error(10, "(#10) Not enough viewers for the media to show insights")


async def test_a_small_story_still_gives_its_views(read):
    """Meta refuses the call for any value below 5, so 40 people may well have seen it."""
    meta = Meta(views=60, reach=40)
    meta.nth = {1: SMALL}
    snap = await read(meta, "instagram", "story")
    assert meta.asked == ["views,reach,replies,shares,total_interactions", "views,reach"]
    assert (_numbers(snap), snap.unavailable_reason) == (dict(impressions=60, reach=40), "not_enough_viewers")


async def test_a_story_that_hardly_anybody_saw_is_asked_for_twice_at_most(read):
    meta = Meta()
    meta.always = SMALL
    snap = await read(meta, "instagram", "story")
    assert (len(meta.asked), _numbers(snap), snap.unavailable_reason) == (2, {}, "not_enough_viewers")


@pytest.mark.parametrize("post_format, parts", [
    ("story", ["replies", "shares"]), ("reel", ["likes", "comments", "saved", "shares"])])
async def test_one_rule_for_the_engagements_of_stories_and_reels(read, post_format, parts):
    assert (await read(Meta(), "instagram", post_format)).engagements == GIVEN["total_interactions"]
    snap = await read(Meta(refused=["total_interactions"]), "instagram", post_format)
    assert snap.engagements == sum(GIVEN[name] for name in parts)


# ── Other refusals ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("platform, post_format, answer, reason", [
    ("instagram", "story", _error(10, "(#10) Not enough viewers for the media to show insights"), "not_enough_viewers"),
    ("instagram", "story", _error(10, "Permission denied"), "permission_missing"),
    ("instagram", "reel", _error(200), "permission_missing"),
    ("threads", "feed", _error(283), "permission_missing"),
    ("instagram", "feed", _error(190), "token_expired"),
    ("instagram", "feed", _error(100, subcode=33), "unknown"),
    # Older than the business account: its numbers never come.
    ("instagram", "feed", _error(100, subcode=2108006), "post_stats_unsupported"),
    # Code 100 is any wrong parameter. Only a message about a metric speaks of a number.
    ("instagram", "feed", _error(100, "Invalid parameter"), "unknown"),
    ("threads", "feed", _error(100), "unknown"),
    ("facebook_page", "story", _error(100, "(#100) Tried accessing nonexisting field (insights)"),
     "post_stats_unsupported"),
    ("facebook_page", "feed", _error(100, subcode=33), "page_under_100_likes"),
    ("facebook_page", "story", _error(100, subcode=33), "post_stats_unsupported"),
    ("facebook_page", "reel", _error(190), "token_expired"),
    ("facebook_page", "reel", _error(80001), "unknown"),
    ("instagram", "feed", (500, {}), "unknown"),
    ("instagram", "feed", (502, []), "unknown"),
])
async def test_every_refusal_is_a_reason(read, platform, post_format, answer, reason):
    meta = Meta()
    meta.always = answer
    snap = await read(meta, platform, post_format)
    assert (snap.unavailable_reason, _numbers(snap)) == (reason, {})


# ── Facebook Reels ────────────────────────────────────────────────────────────


def _itself(likes, comments):
    return 200, {"id": "77", "likes": {"summary": {"total_count": likes}}, "comments": {"summary": {"total_count": comments}}}


@pytest.mark.parametrize("refusal", [
    _error(200), _error(10), _error(283), _error(100, subcode=33), _error(100, "must be a valid insights metric"),
])
async def test_a_refused_reel_is_read_from_the_video_itself(read, reports, refusal):
    meta = Meta()
    meta.always, meta.itself = refusal, _itself(8, 0)
    snap = await read(meta, "facebook_page", "reel")
    assert (meta.asked[-1], meta.paths[-1].split("/")[-1]) == (FB_REEL_ITSELF, "77")
    assert _numbers(snap) == dict(likes=8, comments=0, engagements=8)
    # The reason stands next to the numbers, so that the screen can say why there are no views.
    assert snap.unavailable_reason == "reel_stats_unsupported"
    assert snap.raw["_insights_error"]["code"] == refusal[1]["error"]["code"]
    assert len(reports) == (0 if refusal[1]["error"]["error_subcode"] else 1)


async def test_the_closed_numbers_of_reels_are_not_asked_for_again_that_day(read):
    meta = Meta()
    meta.always, meta.itself = _error(200), _itself(8, 0)
    first = await read(meta, "facebook_page", "reel")
    meta.asked.clear()
    again = await read(meta, "facebook_page", "reel")
    assert meta.asked == [FB_REEL_ITSELF]
    assert _numbers(again) == _numbers(first) and again.unavailable_reason == "reel_stats_unsupported"
    # Another connection may have the permission.
    meta.asked.clear()
    await read(meta, "facebook_page", "reel", _post("facebook_page", "reel", client_id=uuid.uuid4()))
    assert meta.asked[0].startswith(FB_REEL)


async def test_a_reel_without_insights_yet_gives_its_own_likes_and_comments(read):
    meta = Meta()
    meta.always, meta.itself = (200, {"data": []}), _itself(8, 2)
    snap = await read(meta, "facebook_page", "reel")
    # Its shares are missing, so there is no sum.
    assert (_numbers(snap), snap.unavailable_reason) == (dict(likes=8, comments=2), "no_data_yet")
    meta.itself = 200, {"id": "77"}
    snap = await read(meta, "facebook_page", "reel")
    assert (_numbers(snap), snap.unavailable_reason) == ({}, "no_data_yet")


@pytest.mark.parametrize("itself, reason", [
    (_error(200), "reel_stats_unsupported"),
    (_error(10), "reel_stats_unsupported"),
    (_error(100, subcode=33), "reel_stats_unsupported"),
    ((200, {"id": "77"}), "reel_stats_unsupported"),
    (_error(190), "token_expired"),
    ((500, {}), "unknown"),
    (_error(100, "Tried accessing nonexisting field (likes)"), "reel_stats_unsupported"),
])
async def test_a_reel_that_gives_nothing_never_asks_for_a_reconnect(read, itself, reason):
    meta = Meta()
    meta.always, meta.itself = _error(200, "Requires pages_manage_engagement"), itself
    snap = await read(meta, "facebook_page", "reel")
    assert (snap.unavailable_reason, _numbers(snap)) == (reason, {})


# ── LinkedIn videos of a member ───────────────────────────────────────────────


@pytest.fixture
def member(monkeypatch):
    async def run(post_format="video", *, enabled=True, creds=MEMBER_CREDS, **answers):
        asked = []

        async def get(url, **_kwargs):
            query = dict(part.split("=", 1) for part in urllib.parse.urlsplit(url).query.split("&"))
            asked.append((urllib.parse.urlsplit(url).path.rsplit("/", 1)[1], query["queryType"]))
            answer = answers.get(query["queryType"])
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, httpx.codes):
                return httpx.Response(answer, json={}, request=httpx.Request("GET", url))
            if isinstance(answer, dict):
                return httpx.Response(200, json=answer, request=httpx.Request("GET", url))
            elements = [] if answer is None else [{"count": answer, "metricType": query["queryType"]}]
            return httpx.Response(200, content=json.dumps({"elements": elements}), request=httpx.Request("GET", url))

        _use(monkeypatch, get)
        monkeypatch.setattr(linkedin_metrics.settings, "LINKEDIN_MEMBER_METRICS_ENABLED", enabled)
        [snap] = await linkedin_metrics.fetch([_post("linkedin", post_format, "urn:li:ugcPost:1")], creds, "linkedin")
        return snap, [name for endpoint, name in asked if endpoint == "memberCreatorVideoAnalytics"], asked
    return run


async def test_the_average_watch_time_of_a_member_video(member):
    snap, video, _ = await member(IMPRESSION=500, MEMBERS_REACHED=400, VIDEO_PLAY=30, VIDEO_WATCH_TIME=100000)
    assert video == ["VIDEO_PLAY", "VIDEO_WATCH_TIME"]
    assert (snap.avg_watch_ms, snap.impressions, snap.reach) == (3333, 500, 400)
    assert snap.raw["memberCreatorVideoAnalytics"] == {"VIDEO_PLAY": 30, "VIDEO_WATCH_TIME": 100000}


@pytest.mark.parametrize("post_format", ["feed", "multi_image", "poll", "document"])
async def test_only_a_video_is_asked_for_its_plays(member, post_format):
    snap, video, _ = await member(post_format, IMPRESSION=500, VIDEO_PLAY=30, VIDEO_WATCH_TIME=100000)
    assert (video, snap.avg_watch_ms, snap.impressions) == ([], None, 500)


@pytest.mark.parametrize("off, reason", [
    (dict(enabled=False), "member_metrics_disabled"),
    (dict(creds={**MEMBER_CREDS, "scopes": "w_member_social"}), "member_scope_missing"),
])
async def test_a_video_is_not_asked_for_when_member_numbers_are_off(member, off, reason):
    snap, _, asked = await member(VIDEO_PLAY=30, VIDEO_WATCH_TIME=1, **off)
    assert (asked, snap.unavailable_reason) == ([], reason)


@pytest.mark.parametrize("plays, watched", [
    (0, 0), (None, 900), (30, None), (httpx.codes.FORBIDDEN, 900), (httpx.codes.INTERNAL_SERVER_ERROR, 900),
    (30, httpx.codes.BAD_REQUEST), (httpx.ConnectError("down"), 900), (30, httpx.codes.TOO_MANY_REQUESTS),
    (30, {"elements": [{"count": "many"}]}),
])
async def test_without_plays_or_watch_time_the_other_numbers_stay(member, plays, watched):
    snap, _, _ = await member(IMPRESSION=500, REACTION=4, VIDEO_PLAY=plays, VIDEO_WATCH_TIME=watched)
    assert (snap.avg_watch_ms, snap.impressions, snap.likes, snap.unavailable_reason) == (None, 500, 4, None)


async def test_a_number_linkedin_refuses_is_reported_once(member, reports):
    for _ in range(2):
        await member(IMPRESSION=500, POST_SEND=httpx.codes.BAD_REQUEST, VIDEO_PLAY=httpx.codes.INTERNAL_SERVER_ERROR)
    assert reports == ["linkedin refused a number of a video post: POST_SEND (code 400)"]


# ── LinkedIn posts of a member ────────────────────────────────────────────────

SUMMED = dict(IMPRESSION=500, MEMBERS_REACHED=400, REACTION=9, COMMENT=4, RESHARE=3, POST_SAVE=2, LINK_CLICKS=1)
FAILED, LIMITED = httpx.codes.INTERNAL_SERVER_ERROR, httpx.codes.TOO_MANY_REQUESTS


async def test_a_member_post_is_asked_for_ten_numbers(member):
    snap, _, asked = await member("feed", **SUMMED)
    assert asked == [("memberCreatorPostAnalytics", name) for name in MEMBER]
    assert _numbers(snap) == dict(impressions=500, reach=400, engagements=19, likes=9, comments=4, shares=3)
    assert snap.unavailable_reason is None and snap.raw == {"memberCreatorPostAnalytics": SUMMED}


@pytest.mark.parametrize("trouble, mark, calls", [
    (LIMITED, "rate_limited", 3), (FAILED, "server_error", 10), (httpx.ReadTimeout("slow"), "no_answer", 3)])
async def test_reactions_that_fail_once_leave_no_low_sum(member, reports, trouble, mark, calls):
    snap, _, asked = await member("feed", **{**SUMMED, "REACTION": trouble})
    # What came before is kept. A server error can be about this one number, so the others are still read.
    assert len(asked) == calls and (snap.impressions, snap.reach) == (500, 400)
    assert (snap.likes, snap.engagements) == (None, None)
    assert snap.comments == (4 if calls == 10 else None)
    assert (snap.unavailable_reason, snap.raw["_temporary"]) == ("unknown", mark)
    assert reports == []


async def test_a_member_post_without_a_refused_number_is_added_up(member, reports):
    snap, _, _ = await member("feed", **{**SUMMED, "RESHARE": httpx.codes.BAD_REQUEST})
    assert (snap.engagements, snap.shares, snap.unavailable_reason) == (16, None, None)
    assert reports == ["linkedin refused a number of a feed post: RESHARE (code 400)"]
    _, _, asked = await member("feed", **SUMMED)
    assert [name for _, name in asked] == [name for name in MEMBER if name != "RESHARE"]


@pytest.mark.parametrize("status", [httpx.codes.NOT_FOUND, LIMITED, FAILED, httpx.codes.BAD_REQUEST])
async def test_a_member_post_that_only_failed_is_unknown(member, reports, status):
    snap, _, _ = await member("feed", **dict.fromkeys(MEMBER, status))
    assert (_numbers(snap), snap.unavailable_reason) == ({}, "unknown")
    # A 404 is about the post and a 429 about our calls. And a post without any number blames none.
    assert reports == []
    _, _, asked = await member("feed", **SUMMED)
    assert len(asked) == 10


async def test_a_member_post_without_activity_has_no_data_yet(member):
    snap, _, _ = await member("feed")
    assert (snap.unavailable_reason, snap.raw) == ("no_data_yet", {})


async def test_a_lost_sign_in_in_between_keeps_what_came_before(member):
    snap, _, asked = await member("feed", **{**SUMMED, "REACTION": httpx.codes.UNAUTHORIZED})
    assert len(asked) == 3
    assert (_numbers(snap), snap.unavailable_reason) == (dict(impressions=500, reach=400), "token_expired")


@pytest.mark.parametrize("answer", [{"elements": [{"count": None}]}, {"elements": "x"}, {}])
async def test_a_member_answer_nobody_can_read_is_unknown_and_logged_once(member, caplog, answer):
    with caplog.at_level(logging.WARNING):
        snap, _, _ = await member("feed", **{name: answer for name in MEMBER})
    assert snap.unavailable_reason == "unknown"
    assert caplog.text.count("linkedin answered with nothing readable") == 1


# ── LinkedIn posts of a page ──────────────────────────────────────────────────

PAGE_CREDS = {"access_token": "t", "org_id": "1", "target": "organization", "scopes": "rw_organization_admin"}


def _page(monkeypatch, answers):
    """Answers for the posts ``urn:li:share:0`` and so on: a dict of numbers, a status or an error to raise."""
    asked = []

    async def get(url, **_kwargs):
        answer = answers[len(asked)]
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, json={}, request=httpx.Request("GET", url))
        element = {"share": f"urn:li:share:{len(asked) - 1}", "totalShareStatistics": answer}
        return httpx.Response(200, json={"elements": [element]}, request=httpx.Request("GET", url))

    _use(monkeypatch, get)
    return linkedin_metrics.fetch(
        [_post("linkedin", "feed", f"urn:li:share:{i}") for i in range(len(answers))], PAGE_CREDS, "linkedin")


async def test_every_number_of_a_page_post_goes_into_its_column(monkeypatch):
    [snap] = await _page(monkeypatch, [dict(
        impressionCount=90, uniqueImpressionsCount=70, likeCount=5, commentCount=2, shareCount=1, clickCount=8)])
    assert _numbers(snap) == dict(impressions=90, reach=70, engagements=16, likes=5, comments=2, shares=1)


async def test_a_negative_like_count_is_no_number(monkeypatch):
    [snap] = await _page(monkeypatch, [dict(impressionCount=90, likeCount=-1, commentCount=2)])
    assert _numbers(snap) == dict(impressions=90, comments=2)
    assert snap.raw["elements"][0]["totalShareStatistics"]["likeCount"] == -1


@pytest.mark.parametrize("trouble, mark", [
    (429, "rate_limited"), (503, "server_error"), (httpx.ConnectError("down"), "no_answer")])
async def test_only_a_rate_limit_ends_the_batch_of_a_page(monkeypatch, reports, trouble, mark):
    fine = dict(impressionCount=1)
    snaps = await _page(monkeypatch, [fine, trouble, fine])
    assert [s.unavailable_reason for s in snaps] == [None, "unknown"] + ([] if mark == "rate_limited" else [None])
    assert snaps[1].raw["_temporary"] == mark and reports == []
    assert [call.args for call in linkedin_metrics.asyncio.sleep.await_args_list] == [(5.0,)] * (len(snaps) - 1)


# ── Stories ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("age, last_read, due", [
    (timedelta(minutes=1), None, True),
    (timedelta(hours=3), timedelta(minutes=30), True),
    (timedelta(hours=3), timedelta(minutes=12), True),  # The sweep before it read this post late.
    (timedelta(hours=3), timedelta(minutes=9), False),
    (timedelta(hours=23, minutes=49), timedelta(minutes=30), True),
    (timedelta(hours=23, minutes=51), timedelta(minutes=30), False),  # It could be over when its turn comes.
    (timedelta(hours=24), None, False),
    (timedelta(days=3), timedelta(days=2), False),
])
def test_a_story_is_read_on_every_sweep_for_a_day(age, last_read, due):
    from app.workers.analytics import is_due

    assert is_due(NOW - age, None if last_read is None else NOW - last_read, NOW, "story") is due


@pytest.mark.parametrize("age, last_whole, last_try, due", [
    # A trouble that passes: again after a pause, not after the whole interval.
    (timedelta(days=3), timedelta(hours=26), timedelta(minutes=30), False),
    (timedelta(days=3), timedelta(hours=26), timedelta(minutes=60), True),
    (timedelta(days=3), None, timedelta(minutes=60), True),
    (timedelta(days=30), timedelta(days=8), timedelta(hours=6), False),
    (timedelta(days=30), timedelta(days=8), timedelta(hours=8), True),
    (timedelta(hours=3), timedelta(hours=2), timedelta(minutes=60), True),
    # Not sooner than the interval either.
    (timedelta(days=3), timedelta(hours=20), timedelta(hours=20), False),
    (timedelta(days=91), None, timedelta(days=2), False),
])
def test_a_trouble_is_tried_again_after_a_pause(age, last_whole, last_try, due):
    from app.workers.analytics import is_due

    assert is_due(NOW - age, last_whole and NOW - last_whole, NOW, "feed", NOW - last_try) is due
