"""The metrics sweep over real rows, with only the platforms' HTTP answers faked (Story 36-5a).

Runs on SQLite with foreign keys enforced, so also without ``TEST_POSTGRES_URL``.
What only Postgres can show is in ``test_post_metrics_postgres.py``.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import encrypt_credential
from app.db.repositories.campaign_posts import set_post_format
from app.db.repositories.models import (
    Campaign, CampaignPost, Client, Job, PlatformConnection, PostFormat, PostMetric, User,
)
from app.db.repositories.post_metrics import FIXED_BY_RECONNECT, Adopted
from app.integrations import metric_table
from app.integrations.meta_metrics import MetricSnapshot
from app.workers import analytics as worker
from tests.db.account_seed import _sqlite_factory

NOW = datetime.now(timezone.utc).replace(microsecond=0)
SHARE = "urn:li:share:7"
CREDENTIALS = {
    "instagram": {"page_access_token": "t"},
    "facebook_page": {"page_access_token": "t"},
    "threads": {"user_access_token": "t"},
    "linkedin": {"access_token": "t", "org_id": "1", "target": "organization", "scopes": "rw_organization_admin"},
}


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


@pytest_asyncio.fixture
async def world(monkeypatch, caplog):
    engine = await _sqlite_factory()
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email="sweep@example.com")
    monkeypatch.setattr(worker, "async_session_factory", sessions)
    monkeypatch.setattr(worker.settings, "ANALYTICS_ENABLED", True)
    monkeypatch.setattr(worker.asyncio, "sleep", AsyncMock())
    # Its SQL is Postgres only.
    monkeypatch.setattr(worker, "adopt_old_readings", AsyncMock(return_value=Adopted(0, 0)))
    metric_table.forget_all()

    def reported():
        """What the sweep reports: Sentry makes an event of every error in the log."""
        errors = [record for record in caplog.records if record.levelname == "ERROR"]
        assert not any(record.exc_info for record in errors)  # An exception can hold a token.
        return [record.getMessage() for record in errors]

    async def add(row):
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def client(*platforms, connected_at=ago(days=200), **credentials):
        client_id = await add(Client(user_id=user.id, name="Sweep"))
        for platform in platforms:
            await add(PlatformConnection(
                client_id=client_id, platform=platform, updated_at=connected_at.replace(tzinfo=None),
                encrypted_credentials=encrypt_credential(credentials.get(platform, json.dumps(CREDENTIALS[platform]))),
            ))
        return client_id

    async def post(client_id, platform="instagram", post_format="feed", *, status="published", at=ago(hours=5), ref="1"):
        campaign = await add(Campaign(client_id=client_id, brain_dump="x", status="published"))
        return await add(CampaignPost(
            campaign_id=campaign, client_id=client_id, platform=platform, post_format=post_format, status=status,
            content={"text": "x"}, platform_post_id=ref, published_at=at and at.replace(tzinfo=None),
        ))

    async def reading(client_id, post_id, at, **values):
        await add(PostMetric(
            campaign_post_id=post_id, client_id=client_id, platform="instagram", captured_at=at, **values,
        ))

    async def rows(model):
        async with sessions() as s:
            return list((await s.execute(sa.select(model))).scalars().all())

    async def due():
        async with sessions() as s:
            return await worker._select_due_posts(s, NOW)

    await add(user)
    yield SimpleNamespace(
        sessions=sessions, client=client, post=post, reading=reading, rows=rows, due=due, reported=reported,
    )
    await engine.dispose()


def _snapshot(post, platform, **values):
    return MetricSnapshot(
        campaign_post_id=post.id, client_id=post.client_id, platform=platform, captured_at=NOW, **values,
    )


# ── Which posts are read ──────────────────────────────────────────────────────


async def test_published_posts_of_every_format_are_due(world):
    client = await world.client()
    ids = {await world.post(client, post_format=f.value): f.value for f in PostFormat}
    due = await world.due()
    assert {p.id: p.post_format for p in due} == ids
    assert {(p.client_id, p.platform, p.platform_post_id, p.published_at) for p in due} == {
        (client, "instagram", "1", ago(hours=5))}


async def test_posts_that_are_not_read(world):
    client = await world.client()
    await world.post(client, "x")
    await world.post(client, "threads", status="failed")
    await world.post(client, "linkedin", ref=None)
    await world.post(client, "linkedin", ref="")
    await world.post(client, "threads", at=None)
    await world.post(client, "facebook_page", at=ago(days=91))
    await world.reading(client, await world.post(client), ago(minutes=30))
    assert await world.due() == []


async def test_a_post_that_went_out_again_is_read_like_a_new_one(world):
    client = await world.client()
    post = await world.post(client, at=ago(minutes=10))
    await world.reading(client, post, ago(minutes=20))  # Of the earlier post.
    assert [p.id for p in await world.due()] == [post]
    await world.reading(client, post, ago(minutes=5))
    assert await world.due() == []


async def test_a_story_is_read_on_every_sweep_until_it_is_over(world):
    client = await world.client()
    young = await world.post(client, post_format="story", at=ago(hours=23))
    await world.reading(client, young, ago(minutes=12))  # The sweep before this one was slow.
    await world.post(client, post_format="story", at=ago(hours=23, minutes=55))  # Can end before its turn.
    feed = await world.post(client, at=ago(hours=25))
    assert {p.id for p in await world.due()} == {young, feed}


async def test_a_passing_trouble_does_not_count_for_the_cadence(world):
    """A post of ten days is read once a week, and once a day in its first week."""
    client = await world.client()
    trouble = {"raw": {metric_table.TEMPORARY: "rate_limited"}, "unavailable_reason": "unknown"}
    old, resting, read, young, young_resting = [
        await world.post(client, at=at) for at in (ago(days=10),) * 3 + (ago(days=3),) * 2]
    await world.reading(client, old, ago(days=8))
    await world.reading(client, old, ago(hours=8), **trouble)
    await world.reading(client, resting, ago(hours=6), **trouble)  # Seven hours of rest.
    await world.reading(client, read, ago(days=2))
    await world.reading(client, read, ago(hours=8), **trouble)
    await world.reading(client, young, ago(minutes=65), **trouble)
    await world.reading(client, young_resting, ago(minutes=30), **trouble)
    assert {p.id for p in await world.due()} == {old, young}


@pytest.mark.parametrize("reason", FIXED_BY_RECONNECT)
async def test_a_reconnect_makes_a_locked_out_post_due(world, reason):
    renewed, same = await world.client("instagram", connected_at=ago(minutes=5)), await world.client(
        "instagram", connected_at=ago(days=2))
    waiting, still_out = [await world.post(client, at=ago(days=20)) for client in (renewed, same)]
    await world.reading(renewed, waiting, ago(days=2), impressions=4)
    await world.reading(renewed, waiting, ago(hours=1), unavailable_reason=reason)
    await world.reading(same, still_out, ago(hours=1), unavailable_reason=reason)
    assert [p.id for p in await world.due()] == [waiting]


async def test_what_a_reconnect_does_not_make_due(world):
    client = await world.client("instagram", connected_at=ago(minutes=5))
    out = {"unavailable_reason": "token_expired"}
    read = await world.post(client, at=ago(days=20))
    await world.reading(client, read, ago(days=1), impressions=4)
    other_reason = await world.post(client, at=ago(days=20))
    await world.reading(client, other_reason, ago(days=1), unavailable_reason="post_stats_unsupported")
    for at, post_format in ((ago(days=91), "feed"), (ago(hours=25), "story")):
        await world.reading(client, await world.post(client, post_format=post_format, at=at), ago(hours=1), **out)
    tried = await world.post(client, at=ago(days=20))  # Read after the reconnect, and in trouble.
    await world.reading(client, tried, ago(hours=1), **out)
    await world.reading(client, tried, ago(minutes=2), raw={metric_table.TEMPORARY: "server_error"})
    again = await world.post(client, at=ago(days=20))  # Still refused after the reconnect.
    await world.reading(client, again, ago(minutes=2), **out)
    assert await world.due() == []


# ── What a sweep stores ───────────────────────────────────────────────────────


async def test_every_platform_is_read_through_its_own_api(world, monkeypatch):
    client = await world.client(*CREDENTIALS)
    posts = {p: await world.post(client, p, ref=SHARE if p == "linkedin" else p) for p in CREDENTIALS}
    asked = []

    async def get(_self, url, **_kwargs):
        asked.append(url)
        if "api.linkedin.com" in url:
            body = {"elements": [{"share": SHARE, "totalShareStatistics": {"impressionCount": 40, "likeCount": 4}}]}
        elif url.endswith("/insights"):
            name = "post_media_view" if "facebook_page" in url else "views"
            body = {"data": [{"name": name, "values": [{"value": 30 if "graph.threads.com" in url else 20}]}]}
        else:
            body = {"shares": {"count": 3}}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    await worker.metrics_poll()

    stored = {row.platform: row for row in await world.rows(PostMetric)}
    assert {p: row.campaign_post_id for p, row in stored.items()} == posts
    assert {p: row.unavailable_reason for p, row in stored.items()} == {
        **dict.fromkeys(("instagram", "threads", "facebook_page"), "no_data_yet"), "linkedin": None}
    assert {p: row.impressions for p, row in stored.items()} == {
        "instagram": 20, "facebook_page": 20, "threads": 30, "linkedin": 40}
    assert stored["facebook_page"].shares == 3 and stored["linkedin"].likes == 4
    assert {row.published_post_id for row in stored.values()} == {None}
    assert {row.client_id for row in stored.values()} == {client}
    assert len(asked) == 5  # Facebook takes two.
    [job] = await world.rows(Job)
    assert (job.job_type, job.status) == ("metrics_poll", "complete") and job.completed_at
    assert world.reported() == []


async def test_linkedin_and_meta_each_get_their_own_posts(world, monkeypatch):
    client = await world.client(*CREDENTIALS)
    posts = {p: await world.post(client, p) for p in CREDENTIALS}
    asked = []

    def fake(module):
        async def fetch(due, creds, platform):
            asked.append((module, platform, [p.id for p in due], creds))
            return [_snapshot(p, platform, impressions=1, reach=11, avg_watch_ms=3000) for p in due]
        return fetch

    monkeypatch.setattr(worker.linkedin_metrics, "fetch", fake("linkedin"))
    monkeypatch.setattr(worker.meta_metrics, "fetch", fake("meta"))
    await worker.metrics_poll()
    assert sorted(asked, key=lambda a: a[1]) == [
        ("linkedin" if p == "linkedin" else "meta", p, [posts[p]], CREDENTIALS[p]) for p in sorted(CREDENTIALS)]
    assert {(row.reach, row.avg_watch_ms) for row in await world.rows(PostMetric)} == {(11, 3000)}


async def test_two_sweeps_add_two_readings(world, monkeypatch):
    client = await world.client("instagram")
    post = await world.post(client)
    for impressions, minutes in ((10, 120), (30, 0)):
        monkeypatch.setattr(worker.meta_metrics, "fetch", AsyncMock(return_value=[MetricSnapshot(
            campaign_post_id=post, client_id=client, platform="instagram", captured_at=ago(minutes=minutes),
            impressions=impressions,
        )]))
        await worker.metrics_poll()
    assert [row.impressions for row in await world.rows(PostMetric)] == [10, 30]


@pytest.mark.parametrize("platform, stored", [
    ("linkedin", json.dumps({**CREDENTIALS["linkedin"], "org_id": None})), ("threads", "{}"),
    ("instagram", "no JSON"), ("facebook_page", '["a list"]'),
])
async def test_a_connection_that_cannot_be_read_says_so(world, monkeypatch, platform, stored):
    client = await world.client(platform, **{platform: stored})
    posts = {await world.post(client, platform), await world.post(client, platform, "video")}
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(side_effect=AssertionError("asked")))
    await worker.metrics_poll()
    rows = await world.rows(PostMetric)
    assert {row.campaign_post_id for row in rows} == posts
    assert {(row.unavailable_reason, row.impressions) for row in rows} == {("not_connected", None)}


async def test_a_rate_limit_ends_the_batch_and_the_rest_stays_due(world, monkeypatch):
    client, other = await world.client("instagram"), await world.client("instagram")
    posts = {await world.post(client, ref=f"mine{n}") for n in range(3)}
    fine = await world.post(other, ref="fine")
    asked = []

    async def get(_self, url, **_kwargs):
        asked.append(url)
        if "mine" in url:
            return httpx.Response(429, json={"error": {"code": 4}}, request=httpx.Request("GET", url))
        body = {"data": [{"name": "views", "values": [{"value": 7}]}]}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    await worker.metrics_poll()
    rows = {row.campaign_post_id: row for row in await world.rows(PostMetric)}
    [limited] = set(rows) & posts
    assert (rows[limited].unavailable_reason, rows[limited].raw[metric_table.TEMPORARY]) == ("unknown", "rate_limited")
    assert rows[fine].impressions == 7
    assert sum("mine" in url for url in asked) == 1
    assert {p.id for p in await world.due()} == posts - {limited}


# ── What goes wrong in between ────────────────────────────────────────────────


async def test_a_post_deleted_during_the_sweep_costs_only_its_own_reading(world, monkeypatch):
    first, second = await world.client("instagram"), await world.client("instagram")
    gone, kept, other = await world.post(first), await world.post(first), await world.post(second)

    async def fetch(posts, _creds, platform):
        if gone in {p.id for p in posts}:
            async with world.sessions() as s:
                await s.execute(sa.delete(CampaignPost).where(CampaignPost.id == gone))
                await s.commit()
        return [_snapshot(p, platform, impressions=5) for p in posts]

    monkeypatch.setattr(worker.meta_metrics, "fetch", fetch)
    await worker.metrics_poll()
    assert {row.campaign_post_id for row in await world.rows(PostMetric)} == {kept, other}
    assert [job.status for job in await world.rows(Job)] == ["complete"]


@pytest.mark.parametrize("broken_first", [True, False])
async def test_a_batch_the_database_refuses_stops_nobody_else(world, monkeypatch, broken_first):
    broken, fine = await world.client("instagram"), await world.client("instagram")
    clients = [broken, fine] if broken_first else [fine, broken]
    posts = {client: await world.post(client) for client in clients}

    async def fetch(due, _creds, platform):
        snaps = [_snapshot(p, platform, impressions=5) for p in due]
        for snap in snaps:
            if snap.client_id == broken:
                snap.client_id = uuid.uuid4()  # No such Client: a foreign key error.
        return snaps

    monkeypatch.setattr(worker.meta_metrics, "fetch", fetch)
    await worker.metrics_poll()
    assert [row.campaign_post_id for row in await world.rows(PostMetric)] == [posts[fine]]
    assert [job.status for job in await world.rows(Job)] == ["complete"]
    [report] = world.reported()
    assert f"client={broken} platform=instagram formats=feed: IntegrityError at" in report


async def test_a_sweep_that_breaks_the_transaction_still_ends_its_job(world, monkeypatch):
    async def broken(db, _now):
        await db.execute(sa.insert(PostMetric).values(
            id=uuid.uuid4(), campaign_post_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="x", captured_at=NOW))

    monkeypatch.setattr(worker, "_select_due_posts", broken)
    await worker.metrics_poll()
    [job] = await world.rows(Job)
    assert job.status == "failed" and job.completed_at
    [report] = world.reported()
    assert "sweep failed: IntegrityError at" in report


async def test_old_readings_that_cannot_be_joined_do_not_stop_the_sweep(world, monkeypatch):
    client = await world.client("instagram")
    post = await world.post(client)

    async def refused(db):
        await db.execute(sa.text("SELECT nothing FROM nowhere"))

    monkeypatch.setattr(worker, "adopt_old_readings", refused)
    monkeypatch.setattr(worker.meta_metrics, "fetch", AsyncMock(return_value=[MetricSnapshot(
        campaign_post_id=post, client_id=client, platform="instagram", captured_at=NOW, impressions=1)]))
    await worker.metrics_poll()
    assert len(await world.rows(PostMetric)) == 1
    assert [job.status for job in await world.rows(Job)] == ["complete"]
    [report] = world.reported()
    assert "could not join" in report


async def test_old_readings_that_stay_without_a_post_are_logged(world, monkeypatch, caplog):
    monkeypatch.setattr(worker, "adopt_old_readings", AsyncMock(return_value=Adopted(2, 3)))
    with caplog.at_level("INFO", logger=worker.logger.name):
        await worker.metrics_poll()
    assert "2 reading(s) of the old release joined" in caplog.text
    assert "3 reading(s) of the old release have no feed row to join" in caplog.text


async def test_no_transaction_is_open_while_a_platform_answers(world, monkeypatch):
    client = await world.client("instagram", "linkedin")
    await world.post(client)
    await world.post(client, "linkedin")
    opened, during = [], []

    def session():
        opened.append(world.sessions())
        return opened[-1]

    async def fetch(posts, _creds, platform):
        during.append(opened[-1].in_transaction())
        return [_snapshot(p, platform, impressions=1) for p in posts]

    monkeypatch.setattr(worker, "async_session_factory", session)
    monkeypatch.setattr(worker.linkedin_metrics, "fetch", fetch)
    monkeypatch.setattr(worker.meta_metrics, "fetch", fetch)
    await worker.metrics_poll()
    assert during == [False, False]


# ── Changing the format of a post with readings ───────────────────────────────


async def test_a_format_switch_deletes_the_readings_of_a_stray_row_only(world):
    client = await world.client()
    kept = await world.post(client, status="failed")
    async with world.sessions() as s:
        campaign = (await s.get(CampaignPost, kept)).campaign_id
        stray = CampaignPost(campaign_id=campaign, client_id=client, platform="instagram", post_format="carousel",
                             status="failed", created_at=datetime(2100, 1, 1))
        s.add(stray)
        await s.commit()
    await world.reading(client, kept, ago(hours=1))
    await world.reading(client, stray.id, ago(hours=1))
    async with world.sessions() as s:
        row = await set_post_format(
            s, campaign_id=campaign, client_id=client, platform="instagram", post_format="reel")
    assert (row.id, row.post_format) == (kept, "reel")
    assert [m.campaign_post_id for m in await world.rows(PostMetric)] == [kept]
