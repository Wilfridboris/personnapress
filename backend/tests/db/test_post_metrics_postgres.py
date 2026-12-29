"""Post numbers of every Post Format on a real Postgres database (Story 36-5a).

The Analytics queries and the migrations are written for Postgres alone, and the
mocked tests cannot see what they return. Runs when ``TEST_POSTGRES_URL`` is set
(a local database with the migrations applied, see ``test_campaign_posts_postgres.py``).

The Analytics tests make their own user and Clients and remove exactly what is
under them. The migration tests build the tables of the release before 36-5a in a
schema of their own, so later changes to the real tables do not reach them.
"""
import asyncio
import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.util import await_only

from app.db.repositories.campaign_posts import set_post_format
from app.db.repositories.campaigns import delete_campaign_children
from app.db.repositories.clients import delete_client_rows
from app.db.repositories.models import (
    Campaign, CampaignPost, Client, PlatformConnection, PostFormat, PostMetric, PublishedPost, User,
)
from app.db.repositories.post_metrics import FIXED_BY_RECONNECT, adopt_old_readings, bulk_insert_snapshots
from app.integrations.meta_metrics import MetricSnapshot
from app.integrations.metric_table import TEMPORARY
from app.services.analytics import get_client_post_metrics, get_client_summary
from app.workers import analytics as worker
from tests.db.account_seed import _postgres_engine
from tests.db.test_campaign_posts_postgres import needs_postgres

pytestmark = needs_postgres

NOW = datetime.now(timezone.utc).replace(microsecond=0)
UGC, SHARE = "urn:li:ugcPost:1", "urn:li:share:1"
TOTALS = {"totalShareStatistics": {"impressionCount": 9000, "likeCount": 900}}
PAGE_TOTAL = {"elements": [{"organizationalEntity": "urn:li:organization:1", **TOTALS}]}


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


def naive(moment: datetime) -> datetime:
    return moment.replace(tzinfo=None)


@pytest_asyncio.fixture
async def pg():
    engine = _postgres_engine()
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"metrics-{uuid.uuid4()}@example.com")
    client, other = Client(user_id=user.id, name="Metrics test"), Client(user_id=user.id, name="Another Client")
    campaign = Campaign(
        client_id=client.id, brain_dump="Notes", blog_html="<p>x</p><h1>Spring launch</h1>", status="published")
    other_campaign = Campaign(client_id=other.id, brain_dump="Not yours", status="published")

    async def add(row):
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def post(platform="instagram", post_format="feed", *, status="published", at=ago(hours=5), ref="1", on=campaign, **content):
        return await add(CampaignPost(
            campaign_id=on.id, client_id=on.client_id, platform=platform, post_format=post_format, status=status,
            content={"text": "x", **content}, platform_post_id=ref, permalink=f"https://example.com/{ref}",
            published_at=naive(at) if at else None,
        ))

    async def old_post(platform, ref="1"):
        return await add(PublishedPost(
            campaign_id=campaign.id, client_id=client.id, platform=platform, platform_post_id=ref,
            published_at=naive(ago(hours=5)),
        ))

    async def reading(post_id, at, platform="instagram", client_id=client.id, **values):
        return await add(PostMetric(
            campaign_post_id=post_id, client_id=client_id, platform=platform, captured_at=at, **values,
        ))

    async def connect(platform, at):
        """Connected (again) at ``at``. None: not connected any more."""
        async with sessions() as s:
            await s.execute(sa.delete(PlatformConnection).where(
                PlatformConnection.client_id == client.id, PlatformConnection.platform == platform))
            if at:
                s.add(PlatformConnection(
                    client_id=client.id, platform=platform, encrypted_credentials="x", updated_at=naive(at)))
            await s.commit()

    async def read(function, *args):
        async with sessions() as s:
            await s.execute(sa.text("SET LOCAL TIME ZONE 'America/New_York'"))
            return await function(s, *args)

    async def metrics():
        async with sessions() as s:
            rows = await s.execute(sa.select(PostMetric).where(PostMetric.client_id == client.id))
            return list(rows.scalars().all())

    try:
        for row in (user, client, other, campaign, other_campaign):
            await add(row)
        for platform in ("instagram", "facebook_page", "threads", "linkedin"):
            await connect(platform, ago(days=200))
        yield SimpleNamespace(
            connect=connect,
            engine=engine, sessions=sessions, add=add, post=post, old_post=old_post, reading=reading, metrics=metrics,
            client_id=client.id, campaign_id=campaign.id, other_campaign=other_campaign,
            posts=lambda: read(get_client_post_metrics, client.id), summary=lambda: read(get_client_summary, client.id),
        )
    finally:
        try:
            async with sessions() as s:
                await delete_client_rows(s, [client.id, other.id])
                await s.execute(sa.delete(User).where(User.id == user.id))
                await s.commit()
        finally:
            await engine.dispose()


# ── What Analytics shows ──────────────────────────────────────────────────────


async def test_two_formats_on_one_platform_are_two_posts(pg):
    feed = await pg.post(ref="feed", at=ago(hours=9))
    reel = await pg.post(post_format="reel", ref="reel", at=ago(hours=5))
    await pg.reading(feed, ago(hours=2), impressions=100, engagements=5, likes=5)
    await pg.reading(reel, ago(hours=1), impressions=400, engagements=40, likes=30, reach=350, avg_watch_ms=4200)

    first, second = (await pg.posts()).items
    assert (first.published_post_id, first.post_format, first.permalink) == (reel, "reel", "https://example.com/reel")
    assert (first.latest_impressions, first.latest_reach, first.latest_avg_watch_ms) == (400, 350, 4200)
    assert first.engagement_rate == pytest.approx(0.1)
    assert first.published_at == ago(hours=5) and first.campaign_title == "Spring launch"
    assert (second.published_post_id, second.post_format) == (feed, "feed")
    assert (second.latest_impressions, second.latest_reach, second.latest_avg_watch_ms) == (100, None, None)

    summary = await pg.summary()
    assert (summary.posts_tracked, summary.total_impressions, summary.total_engagements) == (2, 500, 45)
    assert summary.engagement_rate == pytest.approx(0.09)
    assert summary.best_post.published_post_id == reel
    assert (summary.best_post.post_format, summary.best_post.engagements) == ("reel", 40)


async def test_the_posts_of_another_client_are_nowhere(pg):
    mine = await pg.post()
    await pg.reading(mine, ago(hours=2), impressions=10, engagements=1)
    theirs = await pg.post(ref="theirs", on=pg.other_campaign)
    await pg.reading(theirs, ago(hours=1), client_id=pg.other_campaign.client_id, impressions=9000, engagements=900)

    data, summary = await pg.posts(), await pg.summary()
    assert [item.published_post_id for item in data.items] == [mine]
    assert [point.impressions for point in data.items[0].series] == [10]
    assert (summary.posts_tracked, summary.total_impressions, summary.total_engagements) == (1, 10, 1)
    assert summary.best_post.published_post_id == mine
    for answer in (data, summary):
        assert answer.freshest_captured_at == answer.last_checked_at == ago(hours=2)


async def test_a_later_failed_reading_keeps_the_numbers_and_gives_its_reason(pg):
    post = await pg.post(at=ago(hours=70))
    await pg.reading(post, ago(hours=60), impressions=50, engagements=2, likes=2)
    await pg.reading(post, ago(hours=48), impressions=80, engagements=4, likes=4)
    for hours in range(12, 0, -1):
        await pg.reading(post, ago(hours=hours), unavailable_reason="permission_missing")
    await pg.reading(post, NOW, unavailable_reason="token_expired")

    data = await pg.posts()
    [item] = data.items
    assert (item.latest_impressions, item.latest_engagements, item.latest_likes) == (80, 4, 4)
    assert item.engagement_rate == pytest.approx(0.05)
    assert (item.captured_at, item.last_checked_at, item.unavailable_reason) == (ago(hours=48), NOW, "token_expired")
    assert [p.impressions for p in item.series] == [50, 80]
    assert (data.freshest_captured_at, data.last_checked_at) == (ago(hours=48), NOW)

    summary = await pg.summary()
    assert (summary.posts_tracked, summary.total_impressions) == (1, 80)
    assert (summary.freshest_captured_at, summary.last_checked_at) == (ago(hours=48), NOW)
    assert summary.best_post.engagements == 4


async def test_a_reading_with_only_some_numbers_does_not_hide_the_others(pg):
    post = await pg.post()
    await pg.reading(post, ago(hours=3), impressions=200, engagements=10, likes=8, reach=150)
    await pg.reading(post, ago(hours=2), engagements=20, likes=0)
    await pg.reading(post, ago(hours=1))  # Written before 36-5a: no number and no reason.
    [item] = (await pg.posts()).items
    assert (item.latest_impressions, item.latest_reach, item.latest_comments) == (200, 150, None)
    assert (item.latest_engagements, item.latest_likes) == (20, 0)
    assert item.engagement_rate == pytest.approx(0.1)
    assert (item.captured_at, item.last_checked_at, item.unavailable_reason) == (ago(hours=2), ago(hours=1), None)
    assert [(p.impressions, p.engagements) for p in item.series] == [(200, 10), (None, 20)]
    summary = await pg.summary()
    assert (summary.total_impressions, summary.total_engagements, summary.total_likes) == (200, 20, 0)
    assert summary.best_post.engagements == 20


async def test_the_series_is_the_last_ten_good_readings(pg):
    post = await pg.post(at=ago(hours=20))
    for hours in range(12, 0, -1):
        await pg.reading(post, ago(hours=hours), impressions=100 - hours)
    [item] = (await pg.posts()).items
    assert [p.impressions for p in item.series] == list(range(90, 100))


async def test_a_post_that_went_out_again_starts_without_numbers(pg):
    post = await pg.post(at=ago(hours=2))
    await pg.reading(post, ago(hours=3), impressions=5000, engagements=500)
    data, summary = await pg.posts(), await pg.summary()
    [item] = data.items
    assert (item.latest_impressions, item.series, item.unavailable_reason) == (None, [], "no_snapshot")
    assert (item.captured_at, item.last_checked_at, data.freshest_captured_at) == (None, None, None)
    assert (summary.posts_tracked, summary.total_impressions, summary.best_post) == (0, None, None)

    await pg.reading(post, ago(hours=1), impressions=7, engagements=1)
    [item] = (await pg.posts()).items
    assert (item.latest_impressions, [p.impressions for p in item.series]) == (7, [7])
    summary = await pg.summary()
    assert (summary.posts_tracked, summary.total_impressions, summary.best_post.engagements) == (1, 7, 1)


async def test_a_reason_is_gone_after_a_good_reading(pg):
    post = await pg.post()
    await pg.reading(post, ago(hours=2), unavailable_reason="token_expired")
    await pg.reading(post, ago(hours=1), reach=9)
    [item] = (await pg.posts()).items
    assert (item.latest_reach, item.latest_impressions, item.unavailable_reason) == (9, None, None)


async def test_a_post_that_never_had_numbers(pg):
    unread = await pg.post(at=ago(hours=1), ref="unread")
    refused = await pg.post(post_format="story", at=ago(hours=2), ref="refused")
    await pg.reading(refused, ago(hours=1), unavailable_reason="no_data_yet")
    first, second = (await pg.posts()).items
    assert (first.published_post_id, first.unavailable_reason, first.captured_at) == (unread, "no_snapshot", None)
    assert (second.published_post_id, second.unavailable_reason) == (refused, "no_data_yet")
    assert (second.captured_at, second.last_checked_at, second.latest_impressions) == (None, ago(hours=1), None)
    summary = await pg.summary()
    assert (summary.posts_tracked, summary.total_impressions, summary.best_post) == (1, None, None)
    assert (summary.freshest_captured_at, summary.last_checked_at) == (None, ago(hours=1))


async def test_a_post_that_is_never_read_says_why(pg):
    expected = {
        await pg.post("linkedin", ref=None): "post_unknown",
        await pg.post("threads", ref=""): "post_unknown",
        await pg.post("instagram", at=None): "post_unknown",
        await pg.post("facebook_page", at=ago(days=91)): "too_old",
    }
    old = await pg.post(post_format="reel", at=ago(days=100))
    await pg.reading(old, ago(days=20), impressions=3)
    assert {i.published_post_id: i.unavailable_reason for i in (await pg.posts()).items} == {**expected, old: None}


async def test_a_story_that_is_over_keeps_its_numbers_or_says_it_ended(pg):
    refused, read = [await pg.post(on, "story", at=ago(hours=30)) for on in ("instagram", "facebook_page")]
    await pg.reading(refused, ago(hours=7), unavailable_reason="not_enough_viewers")
    await pg.reading(read, ago(hours=8), platform="facebook_page", impressions=12, comments=1)
    await pg.reading(read, ago(hours=7), platform="facebook_page", impressions=15)
    items = {item.published_post_id: item for item in (await pg.posts()).items}
    assert [items[post].unavailable_reason for post in (refused, read)] == ["story_ended", None]
    assert [items[post].last_reason for post in (refused, read)] == ["not_enough_viewers", None]
    assert items[read].latest_engagements is None  # Never 0: a Facebook Story is not asked for them.
    assert (items[read].latest_impressions, items[read].latest_comments) == (15, 1)


async def test_only_published_posts_of_platforms_with_numbers_are_listed(pg):
    for platform, status in (("instagram", "failed"), ("threads", "pending"), ("x", "published")):
        post = await pg.post(platform, status=status)
        await pg.reading(post, ago(hours=1), platform=platform, impressions=5)
    assert (await pg.posts()).items == []
    assert (await pg.summary()).posts_tracked == 0


async def test_a_story_shows_its_whole_day_in_the_small_chart(pg):
    post = await pg.post(post_format="story", at=ago(hours=22))
    for half_hours in range(40, 0, -1):
        await pg.reading(post, ago(minutes=30 * half_hours), impressions=100 - half_hours)
    [item] = (await pg.posts()).items
    points = [p.impressions for p in item.series]
    assert (len(points), points[0], points[-1]) == (10, 60, 99) and points == sorted(set(points))


async def test_the_engagement_rate_counts_only_posts_with_both_numbers(pg):
    feed, story, reel, unread = (
        await pg.post("facebook_page"), await pg.post("facebook_page", "story"), await pg.post("facebook_page", "reel"),
        await pg.post("threads"))
    await pg.reading(feed, ago(hours=1), platform="facebook_page", impressions=100, engagements=10)
    await pg.reading(story, ago(hours=1), platform="facebook_page", impressions=900)
    await pg.reading(reel, ago(hours=1), platform="facebook_page", engagements=70, unavailable_reason="reel_stats_unsupported")
    summary = await pg.summary()
    assert summary.engagement_rate == pytest.approx(0.1)
    assert (summary.total_impressions, summary.total_engagements) == (1000, 80)
    assert (summary.posts_total, summary.posts_tracked, summary.posts_with_impressions) == (4, 3, 2)
    items = {item.published_post_id: item for item in (await pg.posts()).items}
    assert (items[reel].latest_engagements, items[reel].unavailable_reason) == (70, "reel_stats_unsupported")
    assert items[story].latest_engagements is None and unread in items


async def test_the_best_post_has_engagements_and_the_newer_one_wins(pg):
    older, newer = await pg.post(at=ago(hours=9)), await pg.post(post_format="reel", at=ago(hours=5), trial="manual")
    for post in (older, newer):
        await pg.reading(post, ago(hours=2), impressions=50, engagements=0)
    summary = await pg.summary()
    assert (summary.best_post, summary.engagement_rate, summary.total_engagements) == (None, 0, 0)

    for post in (older, newer):
        await pg.reading(post, ago(hours=1), impressions=50, engagements=5)
    best = (await pg.summary()).best_post
    assert (best.published_post_id, best.campaign_id, best.engagements) == (newer, pg.campaign_id, 5)
    assert (best.published_at, best.trial, best.campaign_title) == (ago(hours=5), "manual", "Spring launch")

    twins = [await pg.post("threads", f, at=ago(hours=4)) for f in ("feed", "carousel")]
    for post in twins:
        await pg.reading(post, ago(hours=1), platform="threads", engagements=5)
    assert (await pg.summary()).best_post.published_post_id == min(twins, key=str)


async def test_only_a_trial_reel_has_a_trial(pg):
    async def reel(trial, platform="instagram", post_format="reel"):
        campaign = Campaign(client_id=pg.client_id, brain_dump="x", status="published")
        await pg.add(campaign)
        return await pg.post(platform, post_format, on=campaign, **({} if trial == "none" else {"trial": trial}))

    expected = {
        await reel("manual"): "manual", await reel("auto"): "auto", await reel("none"): None, await reel(None): None,
        await reel("later"): None, await reel(["auto"]): None, await reel({"a": 1}): None,
        await reel("auto", "facebook_page"): None, await reel("auto", post_format="feed"): None,
    }
    items = (await pg.posts()).items
    assert {item.published_post_id: item.trial for item in items} == expected
    assert {item.campaign_title for item in items} == {"Untitled Campaign"}


async def test_a_post_has_the_name_its_campaign_has_everywhere(pg):
    from app.services.campaign_title import campaign_list_title

    campaigns = [Campaign(client_id=pg.client_id, brain_dump="Never this", status="published", **fields) for fields in (
        {"blog_html": "<p>" + "x" * 6000 + "</p>\n<H1 class='a'>Tea &amp;\n<b>cake</b></H1>", "x_post": "no"},
        {"blog_html": "<h2>No first heading</h2>", "origin": {"type": "clip", "title": " A clip "}, "x_post": "no"},
        {"origin": {"type": "other", "title": "no"}, "linkedin_post": "A long post " * 12},
        {"x_post": " ", "threads_post": "Short"},
        {},
    )]
    expected = {}
    for campaign in campaigns:
        await pg.add(campaign)
        expected[campaign.id] = campaign_list_title(campaign)
        await pg.post(on=campaign)
    assert {item.campaign_id: item.campaign_title for item in (await pg.posts()).items} == expected
    names = list(expected.values())
    assert names[:2] == ["Tea & cake", "A clip"] and names[2].startswith("A long post A long") and names[3:] == [
        "Short", "Untitled Campaign"]


async def test_a_platform_that_is_not_connected_any_more(pg):
    never, before = await pg.post("threads"), await pg.post("threads", "video")
    await pg.reading(before, ago(hours=1), platform="threads", impressions=8)
    unknown = await pg.post("threads", "carousel", ref=None)
    old = await pg.post("threads", at=ago(days=100), on=await _campaign(pg))
    fine = await pg.post("instagram")
    await pg.connect("threads", None)
    items = {item.published_post_id: item for item in (await pg.posts()).items}
    assert {post: items[post].unavailable_reason for post in items} == {
        never: "not_connected", before: "not_connected", unknown: "post_unknown", old: "too_old", fine: "no_snapshot"}
    assert items[before].latest_impressions == 8


async def test_a_reconnect_takes_the_warning_from_posts_that_are_not_read_any_more(pg):
    old, ended = await pg.post(at=ago(days=100)), await pg.post(post_format="story", at=ago(hours=30))
    for post, at in ((old, ago(days=12)), (ended, ago(hours=8))):
        await pg.reading(post, at, impressions=3)
        await pg.reading(post, at + timedelta(minutes=30), unavailable_reason="token_expired")
    assert {item.unavailable_reason for item in (await pg.posts()).items} == {"token_expired"}
    await pg.connect("instagram", ago(hours=1))
    assert {item.unavailable_reason for item in (await pg.posts()).items} == {None}


@pytest.mark.parametrize("reason", [*FIXED_BY_RECONNECT, "not_enough_viewers", "post_stats_unsupported"])
async def test_an_ended_story_names_a_broken_connection_until_the_reconnect(pg, reason):
    story = await pg.post(post_format="story", at=ago(hours=30))
    await pg.reading(story, ago(hours=8), unavailable_reason=reason)

    async def shown():
        [item] = (await pg.posts()).items
        return item.unavailable_reason, item.last_reason

    assert await shown() == ("story_ended", reason)
    await pg.connect("instagram", ago(hours=1))
    assert await shown() == ("story_ended", None if reason in FIXED_BY_RECONNECT else reason)


async def _campaign(pg):
    campaign = Campaign(client_id=pg.client_id, brain_dump="x", status="published")
    await pg.add(campaign)
    return campaign


# ── The sweep and deletions (the rest is in ``test_metrics_sweep.py``) ────────


async def _due(pg) -> set:
    async with pg.sessions() as s:
        await s.execute(sa.text("SET LOCAL TIME ZONE 'America/New_York'"))
        return {p for p in await worker._select_due_posts(s, NOW) if p.client_id == pg.client_id}


async def test_published_posts_of_every_format_are_due(pg):
    ids = {await pg.post(post_format=f.value): f.value for f in PostFormat}
    due = await _due(pg)
    assert {p.id: p.post_format for p in due} == ids
    assert {(p.platform, p.platform_post_id, p.published_at) for p in due} == {("instagram", "1", ago(hours=5))}


async def test_posts_that_are_not_read(pg):
    await pg.post("x")
    await pg.post("threads", status="failed")
    await pg.post("linkedin", ref=None)
    await pg.post("linkedin", post_format="video", ref="")
    await pg.post("facebook_page", at=ago(days=91))
    await pg.reading(await pg.post(), ago(minutes=30), impressions=1)
    assert await _due(pg) == set()


async def test_a_post_that_went_out_again_is_due(pg):
    post = await pg.post(at=ago(minutes=10))
    await pg.reading(post, ago(minutes=20), impressions=1)
    assert {p.id for p in await _due(pg)} == {post}


async def test_a_passing_trouble_and_a_reconnect_in_what_is_due(pg):
    async def post(*readings):
        made = await pg.post(at=ago(days=10), on=await _campaign(pg))
        for at, values in readings:
            await pg.reading(made, at, **values)
        return made

    trouble = {"raw": {TEMPORARY: "rate_limited"}, "unavailable_reason": "unknown"}
    after_trouble = await post((ago(days=8), {"impressions": 1}), (ago(hours=8), trouble))
    await post((ago(days=8), {"impressions": 1}), (ago(hours=2), trouble))  # Rests.
    await post((ago(days=2), {"impressions": 1}), (ago(hours=8), trouble))  # Read this week.
    locked_out = {await post((ago(days=1), {"unavailable_reason": reason})) for reason in FIXED_BY_RECONNECT}
    assert {p.id for p in await _due(pg)} == {after_trouble}
    await pg.connect("instagram", ago(hours=1))
    assert {p.id for p in await _due(pg)} == {after_trouble, *locked_out}


def _snapshot(pg, post_id):
    return MetricSnapshot(
        campaign_post_id=post_id, client_id=pg.client_id, platform="instagram", captured_at=NOW, impressions=1)


async def test_a_deleted_post_does_not_cost_the_others_their_reading(pg):
    kept, gone = await pg.post(), uuid.uuid4()
    async with pg.sessions() as s:
        assert await bulk_insert_snapshots(s, [_snapshot(pg, gone), _snapshot(pg, kept)]) == 1
        # Nobody can delete the post between this check and the commit.
        async with pg.sessions() as other:
            await other.execute(sa.text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(DBAPIError, match="lock timeout"):
                await other.execute(sa.delete(CampaignPost).where(CampaignPost.id == kept))
        await s.commit()
    assert [row.campaign_post_id for row in await pg.metrics()] == [kept]


async def test_a_campaign_with_readings_of_any_format_can_be_deleted(pg):
    await pg.reading(await pg.post(post_format="reel"), NOW, impressions=1)
    await pg.add(PostMetric(
        published_post_id=await pg.old_post("threads"), client_id=pg.client_id, platform="threads", captured_at=NOW,
    ))
    async with pg.sessions() as s:
        await delete_campaign_children(s, [pg.campaign_id])
        await s.commit()
    assert await pg.metrics() == []


async def test_a_format_switch_on_posts_with_readings(pg):
    failed, stray = await pg.post(status="failed"), await pg.post(post_format="carousel", status="failed")
    for post in (failed, stray):
        await pg.reading(post, ago(hours=1), impressions=1)
    async with pg.sessions() as s:
        row = await set_post_format(
            s, campaign_id=pg.campaign_id, client_id=pg.client_id, platform="instagram", post_format="reel")
    assert (row.id, row.post_format) == (failed, "reel")
    assert [m.campaign_post_id for m in await pg.metrics()] == [failed]


async def test_a_reading_belongs_to_a_post(pg):
    with pytest.raises(DBAPIError, match="post_metrics_has_a_post"):
        await pg.reading(None, NOW)


# ── The migrations ────────────────────────────────────────────────────────────

PUBLISHED = datetime(2026, 12, 1, 9, 0)
READ = "2026-12-02 09:00+00"
#: The tables as the release before 36-5a had them, with the columns that the migrations use.
OLD_TABLES = """
    CREATE TYPE campaign_status_enum AS ENUM
        ('pending_approval', 'approved', 'published', 'rejected', 'failed', 'partially_published');
    CREATE TYPE campaign_post_status_enum AS ENUM ('pending', 'published', 'failed');
    CREATE TYPE post_format_enum AS ENUM
        ('feed', 'carousel', 'multi_image', 'reel', 'story', 'thread', 'poll', 'document', 'video');
    CREATE TABLE campaigns (
        id uuid PRIMARY KEY, client_id uuid NOT NULL, status campaign_status_enum NOT NULL DEFAULT 'published',
        x_post text, linkedin_post text, instagram_caption text, facebook_post text, threads_post text, image_url text
    );
    CREATE TABLE jobs (
        id uuid PRIMARY KEY, campaign_id uuid REFERENCES campaigns (id), job_type varchar NOT NULL,
        status varchar NOT NULL
    );
    CREATE TABLE media_items (
        id uuid PRIMARY KEY, campaign_id uuid NOT NULL REFERENCES campaigns (id), url text NOT NULL,
        position integer NOT NULL, created_at timestamp NOT NULL DEFAULT now()
    );
    CREATE TABLE published_posts (
        id uuid PRIMARY KEY, campaign_id uuid NOT NULL REFERENCES campaigns (id), client_id uuid NOT NULL,
        platform text NOT NULL, platform_post_id text NOT NULL, permalink text, published_at timestamp NOT NULL,
        UNIQUE (campaign_id, platform)
    );
    CREATE TABLE campaign_posts (
        id uuid PRIMARY KEY, campaign_id uuid NOT NULL REFERENCES campaigns (id), client_id uuid NOT NULL,
        platform text NOT NULL, post_format post_format_enum NOT NULL, content jsonb NOT NULL DEFAULT '{}',
        meta jsonb NOT NULL DEFAULT '{}', media_refs jsonb NOT NULL DEFAULT '[]',
        status campaign_post_status_enum NOT NULL, platform_post_id text, permalink text, published_at timestamp,
        created_at timestamp NOT NULL DEFAULT now(), updated_at timestamp NOT NULL DEFAULT now(),
        UNIQUE (campaign_id, platform, post_format)
    );
    CREATE TABLE post_metrics (
        id uuid PRIMARY KEY, published_post_id uuid NOT NULL REFERENCES published_posts (id), client_id uuid NOT NULL,
        platform text NOT NULL, captured_at timestamptz NOT NULL, impressions bigint, engagements bigint, likes bigint,
        comments bigint, shares bigint, raw jsonb, unavailable_reason text
    );
"""


def _migration(revision):
    [path] = (Path(__file__).resolve().parents[2] / "alembic" / "versions").glob(f"*_{revision}_*.py")
    spec = importlib.util.spec_from_file_location(f"migration_{revision}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OldDatabase:
    """What the release before 36-5a stored, and the migrations over it."""

    def __init__(self, conn, async_conn=None):
        self.conn, self.async_conn = conn, async_conn
        self.client_id = uuid.uuid4()
        self.first, self.second = _migration("ef20a40f0108"), _migration("34be9a2c8b80")

    def upgrade(self):
        self._run(self.first.upgrade, self.second.upgrade)

    def downgrade(self):
        self._run(self.second.downgrade, self.first.downgrade)

    def _run(self, *steps):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        with Operations.context(MigrationContext.configure(self.conn)):
            for step in steps:
                step()

    def adopt(self):
        """What the first sweep of the new code does with readings written after the migration."""
        async def run():
            async with AsyncSession(self.async_conn, join_transaction_mode="create_savepoint") as session:
                adopted = await adopt_old_readings(session)
                await session.commit()
                return adopted
        return await_only(run())

    def campaign(self, status="published", **fields):
        return self.insert("campaigns", client_id=self.client_id, status=status, **fields)

    def published(self, campaign, platform, ref="old", at=PUBLISHED):
        return self.insert(
            "published_posts", campaign_id=campaign, client_id=self.client_id, platform=platform, platform_post_id=ref,
            permalink=f"https://example.com/{ref}", published_at=at,
        )

    def post(self, campaign, platform, ref=None, post_format="feed", status="published", at=None, content=None, **more):
        return self.insert(
            "campaign_posts", campaign_id=campaign, client_id=self.client_id, platform=platform,
            post_format=post_format, status=status, platform_post_id=ref, published_at=at,
            content=content or {}, **more,
        )

    def reading(self, published, platform, raw=None, at=READ):
        """Written by the old code, which knows no other columns."""
        return self.insert(
            "post_metrics", published_post_id=published, client_id=self.client_id, platform=platform, captured_at=at,
            impressions=9, engagements=8, likes=7, comments=6, shares=5, raw=raw,
        )

    def metric(self, metric):
        return self.conn.execute(sa.text("SELECT * FROM post_metrics WHERE id = :id"), {"id": metric}).one_or_none()

    def posts(self, campaign):
        rows = self.conn.execute(sa.text("SELECT * FROM campaign_posts WHERE campaign_id = :id"), {"id": campaign})
        return {(row.platform, row.post_format): row for row in rows}

    def insert(self, table, **values):
        types = dict(self.conn.execute(sa.text(
            "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute"
            " WHERE attrelid = CAST(:t AS regclass) AND attnum > 0 AND NOT attisdropped"
        ), {"t": table}).all())
        row = uuid.uuid4()
        values = {"id": row, **values}
        self.conn.execute(
            sa.text(f"INSERT INTO {table} ({', '.join(values)}) VALUES ("
                    f"{', '.join(f'CAST(CAST(:{name} AS text) AS {types[name]})' for name in values)})"),
            {name: json.dumps(value) if types[name] == "jsonb" and value is not None
             else None if value is None else str(value) for name, value in values.items()},
        )
        return row


def _build(conn, schema):
    # Only this schema: a table of the real database can never be meant.
    conn.execute(sa.text(f"SET LOCAL search_path TO {schema}"))
    conn.execute(sa.text("SET LOCAL TIME ZONE 'America/New_York'"))


def _create(conn, schema):
    conn.execute(sa.text(f"CREATE SCHEMA {schema}"))
    _build(conn, schema)
    for statement in OLD_TABLES.split(";\n"):
        if statement.strip():
            conn.execute(sa.text(statement))


async def _on_old_database(pg, scenario):
    """Run ``scenario(old)`` over the old tables in a schema of its own, rolled back afterwards."""
    schema = f"metrics_{uuid.uuid4().hex}"

    def run(conn):
        _create(conn, schema)
        scenario(OldDatabase(conn, async_conn))

    async with pg.engine.connect() as async_conn:
        await async_conn.run_sync(run)
        await async_conn.rollback()


async def test_migration_joins_old_readings_to_the_feed_row(pg):
    def scenario(old):
        campaign = old.campaign()
        feed = old.post(campaign, "instagram", "old", at=PUBLISHED, content={"text": "mine"})
        old.post(campaign, "instagram", "reel", "reel", at=PUBLISHED)
        metric = old.reading(old.published(campaign, "instagram"), "instagram", {"data": []})
        before = old.posts(campaign)
        old.upgrade()
        row = old.metric(metric)
        assert row.campaign_post_id == feed
        assert (row.impressions, row.engagements, row.likes, row.comments, row.shares) == (9, 8, 7, 6, 5)
        assert (row.reach, row.avg_watch_ms, row.unavailable_reason) == (None, None, None)
        assert old.posts(campaign) == before

    await _on_old_database(pg, scenario)


async def test_migration_makes_a_missing_feed_row(pg):
    def scenario(old):
        campaign = old.campaign(
            linkedin_post="Shared text", facebook_post=" \n", x_post="Short", image_url="https://example.com/1.png",
        )
        image = old.insert("media_items", campaign_id=campaign, url="https://example.com/1.png", position=0)
        metric = old.reading(old.published(campaign, "facebook_page", "fb"), "facebook_page")
        old.published(campaign, "x", "tweet")
        old.published(campaign, "threads", "th")
        old.published(campaign, "instagram", "ig")
        old.published(campaign, "linkedin", SHARE)
        old.published(campaign, "wordpress", "7")
        old.upgrade()
        posts = old.posts(campaign)
        assert {key: row.content for key, row in posts.items()} == {
            ("facebook_page", "feed"): {"text": "Shared text"}, ("instagram", "feed"): {"text": "Shared text"},
            ("linkedin", "feed"): {"text": "Shared text"}, ("x", "feed"): {"text": "Short"},
            ("threads", "feed"): {"text": "Short"},
        }
        made = posts["facebook_page", "feed"]
        assert (made.status, made.platform_post_id, made.permalink) == ("published", "fb", "https://example.com/fb")
        assert (made.published_at, made.client_id) == (PUBLISHED, old.client_id)
        assert (made.media_refs, made.meta) == ([str(image)], {})
        assert abs(made.created_at - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(minutes=5)
        assert old.metric(metric).campaign_post_id == made.id

    await _on_old_database(pg, scenario)


async def test_migration_makes_a_feed_row_next_to_a_published_reel(pg, capsys):
    def scenario(old):
        campaign = old.campaign(instagram_caption="Caption")
        reel = old.post(campaign, "instagram", "reel", "reel", at=PUBLISHED)
        metric = old.reading(old.published(campaign, "instagram", "ig"), "instagram")
        old.upgrade()
        posts = old.posts(campaign)
        assert posts["instagram", "reel"].id == reel and posts["instagram", "reel"].platform_post_id == "reel"
        feed = posts["instagram", "feed"].id
        assert old.metric(metric).campaign_post_id == feed
        assert f"Feed rows made in campaign_posts (1): {feed}" in capsys.readouterr().out

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("status", ["pending", "failed"])
async def test_migration_leaves_a_platform_alone_where_another_format_waits(pg, status):
    """A published feed row would win over the waiting Reel, and the feed post would go out again."""
    def scenario(old):
        campaign = old.campaign(instagram_caption="Caption")
        old.post(campaign, "instagram", post_format="reel", status=status)
        metric = old.reading(old.published(campaign, "instagram"), "instagram")
        both = old.campaign()
        old.post(both, "threads", status="pending")
        old.post(both, "threads", post_format="carousel", status=status)
        old.published(both, "threads")
        before = old.posts(campaign), old.posts(both)
        old.upgrade()
        assert (old.posts(campaign), old.posts(both)) == before
        assert old.metric(metric).campaign_post_id is None and old.metric(metric).impressions == 9

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("status, job", [
    ("approved", None), ("pending_approval", None), ("failed", None), ("published", ("publish", "in_progress")),
    ("partially_published", ("scheduled_publish", "scheduled")), ("published", ("publish", "pending")),
])
async def test_migration_leaves_a_campaign_alone_that_is_not_done(pg, status, job):
    def scenario(old):
        campaign = old.campaign(status, linkedin_post="Text")
        if job:
            old.insert("jobs", campaign_id=campaign, job_type=job[0], status=job[1])
        old.post(campaign, "threads", status="pending")
        metrics = [old.reading(old.published(campaign, platform), platform) for platform in ("threads", "linkedin")]
        before = old.posts(campaign)
        old.upgrade()
        assert old.posts(campaign) == before
        assert {old.metric(metric).campaign_post_id for metric in metrics} == {None}

    await _on_old_database(pg, scenario)


async def test_migration_corrects_a_feed_row_that_missed_its_publish(pg, capsys):
    def failure(at):
        return {"publish_failure": {"reason": "Refused", "failed_at": at.isoformat()}, "kept": 1}

    def scenario(old):
        campaign = old.campaign("partially_published", threads_post="From the Campaign", linkedin_post="Text")
        old.insert("jobs", campaign_id=campaign, job_type="publish", status="complete")
        old.insert("jobs", campaign_id=campaign, job_type="generation", status="in_progress")
        later, earlier = PUBLISHED + timedelta(days=1), PUBLISHED - timedelta(days=1)
        ids = {
            "threads": old.post(campaign, "threads", status="pending", content={"text": "mine"}),
            "linkedin": old.post(campaign, "linkedin", status="failed", meta=failure(earlier)),
            "instagram": old.post(campaign, "instagram", "first", at=earlier),
            "facebook_page": old.post(campaign, "facebook_page", "newer", at=later),
        }
        for platform in ids:
            old.published(campaign, platform)
        old.upgrade()
        posts = {platform: row for (platform, _format), row in old.posts(campaign).items()}
        assert {platform: row.id for platform, row in posts.items()} == ids
        assert {row.status for row in posts.values()} == {"published"}
        assert {platform: (row.platform_post_id, row.published_at) for platform, row in posts.items()} == {
            "threads": ("old", PUBLISHED), "linkedin": ("old", PUBLISHED), "instagram": ("old", PUBLISHED),
            "facebook_page": ("newer", later),  # Published again since: the feed row knows better.
        }
        assert posts["threads"].content == {"text": "mine"} and posts["linkedin"].content == {"text": "Text"}
        assert posts["linkedin"].meta == {"kept": 1}
        said = capsys.readouterr().out
        assert "Feed rows corrected in campaign_posts (3)" in said and str(ids["facebook_page"]) not in said
        assert all(str(ids[platform]) in said for platform in ("threads", "linkedin", "instagram"))

    await _on_old_database(pg, scenario)


async def test_migration_leaves_a_feed_row_alone_that_changed_after_its_publish(pg):
    later = PUBLISHED + timedelta(hours=1)
    failed = {"publish_failure": {"reason": "Refused", "failed_at": later.isoformat()}}

    def scenario(old):
        campaign = old.campaign()
        old.post(campaign, "threads", status="failed", meta=failed)
        old.post(campaign, "linkedin", status="failed", updated_at=later)
        old.post(campaign, "instagram", status="pending", meta={"publish_claim": {"token": "t"}})
        old.post(campaign, "facebook_page", status="pending", meta={"publish_attempt": {"step": "post"}})
        for platform in ("threads", "linkedin", "instagram", "facebook_page"):
            old.reading(old.published(campaign, platform), platform)
        before = old.posts(campaign)
        old.upgrade()
        assert old.posts(campaign) == before

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("path", ["migration", "sweep"])
async def test_readings_of_an_earlier_publish_are_not_joined(pg, path):
    """``published_at`` is UTC: this database runs in New York, five hours behind."""
    def scenario(old):
        campaign = old.campaign()
        feed = old.post(campaign, "threads", "old", at=PUBLISHED)
        published = old.published(campaign, "threads")
        if path == "sweep":
            old.upgrade()
        before = old.reading(published, "threads", at="2026-12-01 08:59+00")
        after = old.reading(published, "threads", at="2026-12-01 09:01+00")
        if path == "sweep":
            assert old.adopt() == (1, 0)
        else:
            old.upgrade()
        assert (old.metric(before).campaign_post_id, old.metric(after).campaign_post_id) == (None, feed)
        assert old.metric(before).impressions == 9

    await _on_old_database(pg, scenario)


async def test_the_sweep_counts_the_readings_without_a_feed_row(pg):
    def scenario(old):
        campaign = old.campaign()
        old.post(campaign, "threads", post_format="video", status="pending")
        published = old.published(campaign, "threads")
        old.upgrade()
        old.reading(published, "threads")
        assert old.adopt() == (0, 1)
        old.post(campaign, "threads", "old", at=PUBLISHED)
        assert old.adopt() == (1, 0)
        assert old.adopt() == (0, 0)

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("path", ["migration", "sweep"])
async def test_the_texts_of_comments_are_removed(pg, path, capsys):
    count = {"summary": {"total_count": 2}}
    written = {"data": [{"message": "WORDS", "from": {"name": "SOMEBODY"}}], "paging": {"cursors": {"after": "x"}}}
    rest = {"data": [{"name": "post_media_view"}], "_object": {"id": "1", "shares": {"count": 3}}}

    def raw(comments):
        return {**rest, "_object": {**rest["_object"], "comments": comments}}

    readings = {
        "texts": ("facebook_page", raw({**written, **count}), raw(count)),
        "only paging": ("facebook_page", raw({"paging": {}, **count}), raw(count)),
        "counts": ("facebook_page", raw(count), raw(count)),
        "no post": ("facebook_page", rest, rest),
        "nothing": ("facebook_page", None, None),
        "another platform": ("instagram", raw(written), raw(written)),
    }

    def scenario(old):
        clean = _migration("01ec99fa7a64").upgrade
        if path == "sweep":
            old.upgrade()
            old._run(clean)
        ids = {
            name: old.reading(old.published(old.campaign(), platform), platform, stored)
            for name, (platform, stored, _left) in readings.items()}
        capsys.readouterr()
        if path == "sweep":
            old.adopt()
        else:
            old.upgrade()
            old._run(clean)
            assert "only the number of comments: 2" in capsys.readouterr().out
        for name, (_platform, _stored, left) in readings.items():
            row = old.metric(ids[name])
            assert row.raw == left, name
            assert (row.impressions, row.comments, row.unavailable_reason) == (9, 6, None), name

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("path", ["migration", "sweep"])
async def test_only_page_totals_are_emptied(pg, path):
    def element(**name):
        return {"elements": [{**name, **TOTALS}]}

    readings = {
        "page total": (UGC, PAGE_TOTAL, False),
        "blank name": (UGC, element(share="", ugcPost=None), False),
        "unknown id": ("urn:li:activity:1", PAGE_TOTAL, False),
        "share without a name": (SHARE, PAGE_TOTAL, False),
        "one post": (UGC, element(ugcPost=UGC), True),
        "one share": (SHARE, element(share=SHARE), True),
        "published again": (UGC, element(share=SHARE), True),
        "personal": (UGC, {"memberCreatorPostAnalytics": {"IMPRESSION": 9}}, True),
        "odd answer": (UGC, {"elements": "none"}, True),
        "nothing": (UGC, None, True),
    }

    def scenario(old):
        posts = {name: old.published(old.campaign(), "linkedin", ref) for name, (ref, _raw, _kept) in readings.items()}
        if path == "sweep":
            old.upgrade()
        ids = {name: old.reading(posts[name], "linkedin", raw) for name, (_ref, raw, _kept) in readings.items()}
        earlier = old.reading(posts["page total"], "linkedin", PAGE_TOTAL, at="2026-11-01 00:00+00")
        if path == "sweep":
            assert old.adopt() == (len(readings), 0)
        else:
            old.upgrade()
        for name, (_ref, raw, kept) in readings.items():
            row = old.metric(ids[name])
            numbers = (row.impressions, row.engagements, row.likes, row.comments, row.shares)
            assert numbers == ((9, 8, 7, 6, 5) if kept else (None,) * 5), name
            assert row.unavailable_reason == (None if kept else "org_total_only"), name
            assert row.raw == raw and row.campaign_post_id is not None, name
        assert (old.metric(earlier).impressions, old.metric(earlier).campaign_post_id) == (None, None)

    await _on_old_database(pg, scenario)


async def test_migration_stops_at_a_reading_without_a_feed_row(pg):
    def scenario(old):
        campaign = old.campaign()
        old.reading(old.published(campaign, "webflow"), "webflow")
        metric = old.reading(old.published(campaign, "wordpress"), "linkedin")
        with pytest.raises(RuntimeError, match=f"^1 post_metrics rows have no feed row.*{metric}"):
            old.upgrade()

    await _on_old_database(pg, scenario)


async def test_the_old_code_still_writes_after_the_migration(pg):
    def scenario(old):
        published = old.published(old.campaign(), "threads")
        old.upgrade()
        row = old.metric(old.reading(published, "threads"))
        assert (row.published_post_id, row.campaign_post_id, row.impressions) == (published, None, 9)

    await _on_old_database(pg, scenario)


async def test_downgrade_keeps_feed_readings_and_removes_the_others(pg, capsys):
    def scenario(old):
        campaign = old.campaign()
        published = old.published(campaign, "instagram")
        kept = old.reading(published, "instagram")
        reel = old.post(campaign, "instagram", "reel", "reel", at=PUBLISHED)
        old.upgrade()
        new = {name: old.insert(
            "post_metrics", campaign_post_id=post, client_id=old.client_id, platform="instagram", captured_at=NOW,
            impressions=3, reach=2,
        ) for name, post in (("feed", old.posts(campaign)["instagram", "feed"].id), ("reel", reel))}
        old.downgrade()
        assert "Readings deleted, because published_posts has no post for them: 1\n" in capsys.readouterr().out
        assert old.metric(kept).published_post_id == published
        assert (old.metric(new["feed"]).published_post_id, old.metric(new["feed"]).impressions) == (published, 3)
        assert old.metric(new["reel"]) is None
        columns = {c["name"]: c["nullable"] for c in sa.inspect(old.conn).get_columns(
            "post_metrics", schema=old.conn.execute(sa.text("SELECT current_schema()")).scalar())}
        assert columns["published_post_id"] is False
        assert not {"campaign_post_id", "reach", "avg_watch_ms"} & set(columns)
        old.upgrade()  # And up again.
        assert old.metric(kept).campaign_post_id == old.posts(campaign)["instagram", "feed"].id

    await _on_old_database(pg, scenario)


@pytest.mark.parametrize("held", ["SELECT id FROM post_metrics", "SELECT id FROM campaigns FOR UPDATE"])
@pytest.mark.parametrize("lets_go", [True, False])
async def test_migration_waits_for_a_busy_table(pg, held, lets_go):
    schema = f"metrics_{uuid.uuid4().hex}"

    def fill(conn):
        _create(conn, schema)
        old = OldDatabase(conn)
        campaign = old.campaign()
        return campaign, old.reading(old.published(campaign, "threads"), "threads")

    def migrate(conn):
        _build(conn, schema)
        old = OldDatabase(conn)
        lock = old.first._LOCK_TABLES
        old.first._LOCK_TABLES = lock.replace("1..150", "1..50" if lets_go else "1..3")
        assert old.first._LOCK_TABLES != lock
        old.upgrade()

    def look(conn):
        _build(conn, schema)
        old = OldDatabase(conn)
        return old.metric(metric), old.posts(campaign)

    async with pg.engine.connect() as busy, pg.engine.connect() as conn:
        campaign, metric = await conn.run_sync(fill)
        await conn.commit()
        try:
            await busy.execute(sa.text(f"SET LOCAL search_path TO {schema}"))
            await busy.execute(sa.text(held))
            migrating = asyncio.create_task(conn.run_sync(migrate))
            await asyncio.sleep(0.5)
            if lets_go:
                assert not migrating.done()
                await busy.rollback()
                await migrating
                await conn.commit()
                row, posts = await conn.run_sync(look)
                assert row.campaign_post_id == posts["threads", "feed"].id
            else:
                with pytest.raises(DBAPIError, match="stayed in use for 30 seconds: run the migration again"):
                    await migrating
                await conn.rollback()
                row, posts = await conn.run_sync(look)
                assert "campaign_post_id" not in row._fields and posts == {}
        finally:
            await busy.rollback()
            await conn.rollback()
            await conn.execute(sa.text(f"DROP SCHEMA {schema} CASCADE"))
            await conn.commit()
