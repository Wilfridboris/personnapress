"""An article's own schedule on a real database (Story 36-1a).

The routes and the sweep run on a SQLite file always, and on Postgres when
``TEST_POSTGRES_URL`` is set (a local database with the migrations applied, see
``test_campaign_posts_postgres.py``). Row locks, races, the Content list filters
and the migration need Postgres.

Each test makes its own user and Client and removes exactly what is under them,
and its sweep sees only the articles of that Client.
"""
import asyncio
import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel

from app.core.dependencies import get_current_user
from app.core.security import encrypt_credential
from app.db.connection import get_session
from app.db.repositories import articles as article_rows
from app.db.repositories.articles import waiting_articles_by_campaign
from app.db.repositories.clients import delete_client_rows, unlink_articles
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    CampaignPostStatus,
    CampaignStatus,
    Client,
    Job,
    PlatformConnection,
    Subscription,
    User,
    utcnow,
)
from app.services import campaign_list
from app.services.articles import create_or_update_article_from_campaign
from app.workers import publish as publish_worker
from app.workers import publish_articles
from tests.db.account_seed import _postgres_engine  # and the JSONB type on SQLite
from tests.db.test_campaign_posts_postgres import needs_postgres
from tests.mcp.real_app import router

# With the real rate limiter, which the router tests replace for everyone.
articles, campaigns, clients, public_articles, publishing = (
    router(name) for name in ("articles", "campaigns", "clients", "public_articles", "publishing")
)


def on_postgres(test):
    return needs_postgres(pytest.mark.parametrize("pg", ["postgres"], indirect=True)(test))


async def _sqlite_engine(path):
    """A file, not memory: a route and the sweep each need a transaction of their own."""
    made = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}", poolclass=NullPool, connect_args={"timeout": 5})
    async with made.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    return made


BLOG = "<h1>Launch day</h1><p>The first text.</p>"
NEW_BLOG = "<h1>Launch week</h1><p>The approved text.</p>"


@pytest_asyncio.fixture(params=["sqlite", pytest.param("postgres", marks=needs_postgres)])
async def pg(request, monkeypatch, tmp_path):
    engine = _postgres_engine() if request.param == "postgres" else await _sqlite_engine(tmp_path / "articles.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"articles-{uuid.uuid4()}@example.com")
    brand = Client(user_id=user.id, name="Article test")
    user_id, client_id = user.id, brand.id
    signed_in = {"user_id": str(user_id)}

    async def _session():
        async with sessions() as s:
            yield s

    async def _user():
        return signed_in

    async def _write_client():
        return client_id

    app = FastAPI()
    for module in (articles, campaigns, clients, publishing):
        app.include_router(module.router)
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user] = _user
    app.mount("/public", public_articles.public_app)
    monkeypatch.setitem(public_articles.public_app.dependency_overrides, get_session, _session)
    monkeypatch.setitem(
        public_articles.public_app.dependency_overrides, public_articles.get_delivery_client_write, _write_client
    )
    monkeypatch.setattr(publish_articles, "async_session_factory", sessions)
    monkeypatch.setattr(publish_articles, "_failed", {})
    every_due_article = publish_articles.due_articles_statement
    monkeypatch.setattr(
        publish_articles, "due_articles_statement",
        lambda *args: every_due_article(*args).where(Article.client_id == client_id),
    )

    async def add(row):
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def campaign(status="approved", **fields):
        values = {"brain_dump": "notes", "blog_html": BLOG, **fields}
        return await add(Campaign(client_id=client_id, status=CampaignStatus(status), **values))

    async def social_job(campaign_id, at):
        await add(Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled",
            scheduled_at=at, result={"scheduled_platforms": ["x"]},
        ))
        await change(Campaign, campaign_id, scheduled_at=at)

    async def change(model, row_id, **values):
        async with sessions() as s:
            await s.execute(sa.update(model).where(model.id == row_id).values(**values))
            await s.commit()

    async def get(model, row_id):
        async with sessions() as s:
            return (await s.execute(sa.select(model).where(model.id == row_id))).scalar_one_or_none()

    async def article_of(campaign_id):
        async with sessions() as s:
            return (await s.execute(sa.select(Article).where(Article.campaign_id == campaign_id))).scalar_one_or_none()

    async def revisions(article_id):
        async with sessions() as s:
            result = await s.execute(
                sa.select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                .order_by(ArticleRevision.revision_number)
            )
            return result.scalars().all()

    transport = httpx.ASGITransport(app=app)
    try:
        async with sessions() as s:
            s.add(user)
            await s.flush()
            s.add(brand)
            await s.commit()
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield SimpleNamespace(
                http=http, sessions=sessions, client_id=client_id, user_id=user_id, signed_in=signed_in, add=add,
                campaign=campaign, social_job=social_job, change=change, get=get, article_of=article_of,
                revisions=revisions, engine=engine,
            )
    finally:
        try:
            async with sessions() as s:
                await delete_client_rows(s, [client_id])
                await s.execute(sa.delete(Subscription).where(Subscription.user_id == user_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


def ahead(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).replace(microsecond=0)


def naive(at):
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def code(response):
    return response.json()["detail"]["error"]["code"]


async def another_blog(pg, at=None):
    """A scheduled Blog of another Campaign, older than what the test does next. Nothing may move it."""
    campaign_id = await pg.campaign()
    row = await schedule_blog(pg, campaign_id, at or ahead(days=1))

    async def is_untouched():
        now = await pg.get(Article, row.id)
        assert (now.scheduled_at, now.html, now.unscheduled_reason) == (row.scheduled_at, row.html, None)

    return SimpleNamespace(is_untouched=is_untouched)


async def with_x(pg):
    """Connect X, so that an X post can still go out."""
    await pg.add(PlatformConnection(client_id=pg.client_id, platform="x", encrypted_credentials="-"))


@pytest.fixture
def valid_posts(monkeypatch):
    async def nothing_left(*args, **kwargs):
        return False

    async def valid(*args, **kwargs):
        return []

    monkeypatch.setattr("app.services.publishing.nothing_left_to_publish", nothing_left)
    monkeypatch.setattr(publishing, "validate_campaign_for_publish", valid)


async def write(pg, title="My article", html="<p>Some text.</p>"):
    response = await pg.http.post("/articles", json={"client_id": str(pg.client_id), "title": title, "html": html})
    assert response.status_code == 201, response.text
    return response.json()


async def schedule_blog(pg, campaign_id, at):
    response = await pg.http.post(f"/campaigns/{campaign_id}/publish-headless", json={"scheduled_at": at.isoformat()})
    assert response.status_code == 200, response.text
    return await pg.article_of(campaign_id)


async def make_due(pg, article_id, **ago):
    await pg.change(Article, article_id, scheduled_at=utcnow() - timedelta(**(ago or {"seconds": 5})))


# ── Direct articles ───────────────────────────────────────────────────────────


async def test_create_makes_a_hidden_article_with_its_first_revision(pg):
    made = await write(pg, "Hello, World!", '<p onclick="x()">Hi</p><script>bad()</script>')
    assert (made["status"], made["slug"], made["origin"], made["campaign_id"]) == ("hidden", "hello-world", "app", None)
    assert made["scheduled_at"] is None and made["first_published_at"] is None
    assert made["html"] == "<p>Hi</p>"
    [first] = await pg.revisions(uuid.UUID(made["id"]))
    assert (first.revision_number, first.source, first.title, first.html) == (1, "initial", "Hello, World!", "<p>Hi</p>")

    bare = await pg.http.post("/articles", json={"client_id": str(pg.client_id), "title": "Hello, World!"})
    assert (bare.status_code, bare.json()["slug"], bare.json()["html"]) == (201, "hello-world-2", "")


@pytest.mark.parametrize("title", ["", "   "])
async def test_create_needs_a_title(pg, title):
    response = await pg.http.post("/articles", json={"client_id": str(pg.client_id), "title": title})
    assert response.status_code == 422


async def test_create_takes_another_slug_when_one_was_just_taken(pg, monkeypatch):
    from app.services import articles as service

    await write(pg, "Same title")
    real, calls = service._unique_slug, []

    async def late(session, client_id, base):
        calls.append(base)
        return base if len(calls) == 1 else await real(session, client_id, base)

    monkeypatch.setattr(service, "_unique_slug", late)
    assert (await write(pg, "Same title"))["slug"] == "same-title-2"
    assert len(calls) == 2


async def test_schedule_and_move_store_utc(pg):
    made = await write(pg)
    local = (ahead(days=1)).astimezone(timezone(timedelta(hours=5)))
    for at in (local, local + timedelta(days=1)):
        response = await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": at.isoformat()})
        assert response.status_code == 200, response.text
        row = await pg.get(Article, uuid.UUID(made["id"]))
        assert (row.scheduled_at, row.status.value) == (naive(at), "hidden")

    response = await pg.http.delete(f"/articles/{made['id']}/schedule")
    assert (response.status_code, response.json()["scheduled_at"], response.json()["status"]) == (200, None, "hidden")


async def test_schedule_refusals(pg):
    made = await write(pg)
    url = f"/articles/{made['id']}/schedule"
    past = await pg.http.put(url, json={"scheduled_at": ahead(minutes=-1).isoformat()})
    assert (past.status_code, code(past)) == (400, "SCHEDULED_TIME_IN_PAST")
    no_zone = await pg.http.put(url, json={"scheduled_at": "2099-01-01T09:00:00"})
    assert no_zone.status_code == 422

    title_only = {"client_id": str(pg.client_id), "title": "Empty"}
    blank = await pg.http.post("/articles", json={**title_only, "html": "<p> </p>"})
    assert (blank.status_code, code(blank)) == (400, "NO_CONTENT")
    # The web page starts with a title only.
    started = await pg.http.post("/articles", json=title_only)
    assert started.status_code == 201
    empty = started.json()
    refused = await pg.http.put(f"/articles/{empty['id']}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    assert (refused.status_code, code(refused)) == (400, "NO_CONTENT")
    for response in (
        await pg.http.post(f"/articles/{empty['id']}/publish"),
        await pg.http.patch(f"/articles/{empty['id']}", json={"status": "published"}),
    ):
        assert (response.status_code, code(response)) == (400, "NO_CONTENT")

    assert (await pg.http.post(f"/articles/{made['id']}/publish")).status_code == 200
    for response in (
        await pg.http.put(url, json={"scheduled_at": ahead(days=1).isoformat()}),
        await pg.http.delete(url),
    ):
        assert (response.status_code, code(response)) == (409, "ALREADY_PUBLISHED")


async def test_first_publication_sets_the_date_and_showing_again_keeps_it(pg):
    made = await write(pg)
    article_id = uuid.UUID(made["id"])
    await pg.change(Article, article_id, published_at=datetime(2026, 1, 1), scheduled_at=utcnow() + timedelta(days=1))
    shown = (await pg.http.post(f"/articles/{article_id}/publish")).json()
    assert shown["status"] == "published" and shown["scheduled_at"] is None
    assert shown["published_at"] == shown["first_published_at"] > "2026-06"

    await pg.http.patch(f"/articles/{article_id}", json={"status": "hidden"})
    again = (await pg.http.patch(f"/articles/{article_id}", json={"status": "published"})).json()
    assert again["published_at"] == shown["published_at"]

    # A scheduled publication is new, whenever it was published before.
    await pg.http.patch(f"/articles/{article_id}", json={"status": "hidden"})
    await pg.change(Article, article_id, published_at=datetime(2026, 1, 1))
    await make_due(pg, article_id)
    assert await publish_articles.publish_due_articles() == 1
    row = await pg.get(Article, article_id)
    assert row.published_at > datetime(2026, 6, 1) and row.first_published_at.isoformat() == shown["first_published_at"]


async def test_hiding_by_hand_takes_the_time_away(pg):
    made = await write(pg)
    await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    saved = await pg.http.patch(f"/articles/{made['id']}", json={"title": "Better title"})
    assert saved.json()["scheduled_at"] is not None
    hidden = await pg.http.patch(f"/articles/{made['id']}", json={"status": "hidden"})
    assert (hidden.json()["status"], hidden.json()["scheduled_at"]) == ("hidden", None)


async def test_delete_only_a_direct_article_that_was_never_published(pg):
    made = await write(pg)
    await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    assert (await pg.http.delete(f"/articles/{made['id']}")).status_code == 204
    assert await pg.get(Article, uuid.UUID(made["id"])) is None
    assert await pg.revisions(uuid.UUID(made["id"])) == []

    shown = await write(pg)
    await pg.http.post(f"/articles/{shown['id']}/publish")
    from_campaign = await schedule_blog(pg, await pg.campaign(), ahead(days=1))
    responses = [await pg.http.delete(f"/articles/{shown['id']}")]
    await pg.http.patch(f"/articles/{shown['id']}", json={"status": "hidden"})
    responses += [await pg.http.delete(f"/articles/{shown['id']}"), await pg.http.delete(f"/articles/{from_campaign.id}")]
    assert [(r.status_code, code(r)) for r in responses] == [(409, "ARTICLE_NOT_DELETABLE")] * 3


async def test_another_users_article_is_not_found(pg):
    made = await write(pg)
    pg.signed_in["user_id"] = str(uuid.uuid4())
    url, when = f"/articles/{made['id']}", {"scheduled_at": ahead(days=1).isoformat()}
    responses = [
        await pg.http.post("/articles", json={"client_id": str(pg.client_id), "title": "Not mine"}),
        await pg.http.post(f"{url}/publish"),
        await pg.http.put(f"{url}/schedule", json=when),
        await pg.http.delete(f"{url}/schedule"),
        await pg.http.delete(url),
    ]
    assert [r.status_code for r in responses] == [404] * 5


async def test_an_ended_trial_can_hide_unschedule_and_delete_only(pg):
    made, other = await write(pg), await write(pg)
    when = {"scheduled_at": ahead(days=1).isoformat()}
    await pg.http.put(f"/articles/{made['id']}/schedule", json=when)
    await pg.add(Subscription(
        user_id=pg.user_id, plan_tier="starter", status="trial_expired",
        billing_cycle_start=utcnow(), billing_cycle_end=utcnow(),
    ))
    refused = [
        await pg.http.post("/articles", json={"client_id": str(pg.client_id), "title": "New"}),
        await pg.http.post(f"/articles/{made['id']}/publish"),
        await pg.http.patch(f"/articles/{made['id']}", json={"status": "published"}),
        await pg.http.put(f"/articles/{made['id']}/schedule", json=when),
    ]
    assert [(r.status_code, code(r)) for r in refused] == [(403, "TRIAL_EXPIRED")] * 4
    assert (await pg.http.delete(f"/articles/{made['id']}/schedule")).status_code == 200
    assert (await pg.http.patch(f"/articles/{made['id']}", json={"status": "hidden"})).status_code == 200
    assert (await pg.http.delete(f"/articles/{other['id']}")).status_code == 204


async def test_the_list_takes_a_range_of_scheduled_and_published_times(pg):
    waiting, shown, hidden = await write(pg, "Waiting"), await write(pg, "Shown"), await write(pg, "Hidden")
    await pg.change(Article, uuid.UUID(waiting["id"]), scheduled_at=datetime(2099, 5, 10, 9))
    await pg.http.post(f"/articles/{shown['id']}/publish")
    await pg.change(Article, uuid.UUID(shown["id"]), published_at=datetime(2099, 5, 20, 9))
    await pg.change(Article, uuid.UUID(hidden["id"]), published_at=datetime(2099, 5, 15, 9))

    async def titles(start, end):
        response = await pg.http.get("/articles", params={"client_id": str(pg.client_id), "from": start, "to": end})
        assert response.status_code == 200, response.text
        return {a["title"] for a in response.json()["items"]}

    assert await titles("2099-05-01T00:00:00Z", "2099-06-01T00:00:00Z") == {"Waiting", "Shown"}
    assert await titles("2099-05-10T09:00:00Z", "2099-05-20T09:00:00Z") == {"Waiting"}
    assert await titles("2099-05-20T09:00:00Z", "2099-05-21T00:00:00Z") == {"Shown"}
    backwards = await pg.http.get(
        "/articles", params={"client_id": str(pg.client_id), "from": "2099-06-01T00:00:00Z", "to": "2099-05-01T00:00:00Z"}
    )
    assert backwards.status_code == 422


# ── The sweep ─────────────────────────────────────────────────────────────────


async def test_due_articles_go_out_also_after_hours_and_past_a_bad_one(pg, monkeypatch):
    made = [await write(pg, f"Article {n}") for n in range(3)]
    ids = [uuid.UUID(m["id"]) for m in made]
    for n, article_id in enumerate(ids):
        await make_due(pg, article_id, hours=9 - n)
    real = publish_articles.set_article_status

    async def fails_once(session, article, *args, **kwargs):
        if article.id == ids[0]:
            raise RuntimeError("bad row")
        return await real(session, article, *args, **kwargs)

    monkeypatch.setattr(publish_articles, "set_article_status", fails_once)
    before = (await pg.get(Article, ids[1])).updated_at
    assert await publish_articles.publish_due_articles() == 2
    rows = [await pg.get(Article, article_id) for article_id in ids]
    assert [r.status.value for r in rows] == ["hidden", "published", "published"]
    assert rows[1].scheduled_at is None and rows[1].updated_at > before
    assert await publish_articles.publish_due_articles() == 0

    # It rests before the next try, longer after each failure.
    monkeypatch.setattr(publish_articles, "set_article_status", real)
    assert await publish_articles.publish_due_articles() == 0
    publish_articles._failed[ids[0]] = (1, utcnow())
    assert await publish_articles.publish_due_articles() == 1
    assert publish_articles._failed == {}


async def test_an_article_that_is_not_due_stays(pg):
    made = await write(pg)
    await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": ahead(minutes=5).isoformat()})
    assert await publish_articles.publish_due_articles() == 0


@on_postgres
async def test_a_row_another_sweep_holds_is_left_alone(pg):
    made = await write(pg)
    article_id = uuid.UUID(made["id"])
    await make_due(pg, article_id)
    async with pg.sessions() as other:
        await other.execute(sa.select(Article).where(Article.id == article_id).with_for_update(key_share=True))
        assert await publish_articles.publish_due_articles() == 0
    assert await publish_articles.publish_due_articles() == 1


async def test_held_while_its_campaign_needs_review_then_late_approve_clears_the_time(pg):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, campaign_id, status="pending_approval")
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 0
    assert (await pg.article_of(campaign_id)).scheduled_at is not None

    assert (await pg.http.post(f"/campaigns/{campaign_id}/approve")).status_code == 200
    row = await pg.article_of(campaign_id)
    assert (row.scheduled_at, row.status.value, row.unscheduled_reason) == (None, "hidden", "time_passed")
    assert await publish_articles.publish_due_articles() == 0


async def test_a_rejected_campaign_loses_its_blog_time(pg):
    bystander = await another_blog(pg)
    by_hand = await pg.campaign()
    await schedule_blog(pg, by_hand, ahead(days=1))
    await pg.change(Campaign, by_hand, status="pending_approval")
    assert (await pg.http.post(f"/campaigns/{by_hand}/reject", json={})).status_code == 200
    row = await pg.article_of(by_hand)
    assert (row.scheduled_at, row.unscheduled_reason) == (None, "campaign_rejected")
    await bystander.is_untouched()

    other = await pg.campaign()
    article = await schedule_blog(pg, other, ahead(days=1))
    await pg.change(Campaign, other, status="rejected")
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 0
    row = await pg.article_of(other)
    assert (row.scheduled_at, row.status.value, row.unscheduled_reason) == (None, "hidden", "campaign_rejected")
    for refused in (
        await pg.http.put(f"/articles/{row.id}/schedule", json={"scheduled_at": ahead(days=1).isoformat()}),
        await pg.http.post(f"/articles/{row.id}/publish"),
        await pg.http.patch(f"/articles/{row.id}", json={"status": "published"}),
    ):
        assert (refused.status_code, code(refused)) == (409, "CAMPAIGN_REJECTED")


@pytest.mark.parametrize("edited_in_blog", [None, {"html": "<p>My own words.</p>"}, {"featured_image_alt": "My image"}])
async def test_the_approved_text_goes_out_unless_the_article_was_edited_in_blog(pg, edited_in_blog):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    if edited_in_blog:
        assert (await pg.http.patch(f"/articles/{article.id}", json=edited_in_blog)).status_code == 200
    kept = await pg.get(Article, article.id)
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG, image_alt="New image")
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 1

    row = await pg.get(Article, article.id)
    revisions = await pg.revisions(article.id)
    assert row.slug == "launch-day"
    if edited_in_blog:
        assert (row.title, row.html, row.featured_image_alt) == (kept.title, kept.html, kept.featured_image_alt)
        assert len(revisions) == 2
    else:
        assert (row.title, row.html, row.featured_image_alt) == ("Launch week", NEW_BLOG, "New image")
        assert [(r.revision_number, r.source, r.html) for r in revisions] == [(1, "initial", NEW_BLOG)]


async def test_approving_again_before_the_time_brings_the_waiting_copy_up_to_date(pg):
    bystander = await another_blog(pg)
    campaign_id = await pg.campaign()
    at = ahead(days=1)
    await schedule_blog(pg, campaign_id, at)
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG, status="pending_approval")
    await pg.http.post(f"/campaigns/{campaign_id}/approve")
    row = await pg.article_of(campaign_id)
    assert (row.html, row.scheduled_at) == (NEW_BLOG, naive(at))
    await bystander.is_untouched()

    await pg.change(Campaign, campaign_id, blog_html=None, status="pending_approval")
    await pg.http.post(f"/campaigns/{campaign_id}/approve")
    row = await pg.article_of(campaign_id)
    assert (row.html, row.scheduled_at, row.unscheduled_reason) == (NEW_BLOG, None, "blog_removed")
    detail = (await pg.http.get(f"/campaigns/{campaign_id}")).json()
    assert detail["article_unscheduled_reason"] == "blog_removed"


async def stale_blog(pg, **fields):
    """A hidden article of an approved Campaign, still with the text from before the last edit: how the release
    before Story 36-7 left it, and how it is while the edit waits for approval."""
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Article, article.id, scheduled_at=None)
    await pg.change(Campaign, campaign_id, **{"blog_html": NEW_BLOG, **fields})
    return campaign_id, article.id


@pytest.mark.parametrize("edited_in_blog", [False, True])
async def test_approving_brings_a_blog_without_a_time_up_to_date(pg, edited_in_blog):
    """What Blog shows is what was approved, before somebody publishes it."""
    campaign_id, article_id = await stale_blog(pg, status="pending_approval")
    if edited_in_blog:
        await pg.http.patch(f"/articles/{article_id}", json={"html": "<p>My own words.</p>"})
    assert (await pg.http.post(f"/campaigns/{campaign_id}/approve")).status_code == 200
    row = await pg.get(Article, article_id)
    assert row.html == ("<p>My own words.</p>" if edited_in_blog else NEW_BLOG)
    assert (row.status.value, row.scheduled_at) == ("hidden", None)


async def test_a_late_approval_brings_the_blog_up_to_date_as_well(pg):
    campaign_id, article_id = await stale_blog(pg, status="pending_approval")
    await make_due(pg, article_id)
    await pg.http.post(f"/campaigns/{campaign_id}/approve")
    row = await pg.get(Article, article_id)
    assert (row.html, row.scheduled_at, row.unscheduled_reason) == (NEW_BLOG, None, "time_passed")


async def test_approving_never_changes_a_blog_that_was_public(pg):
    campaign_id, article_id = await stale_blog(pg, status="pending_approval")
    await pg.change(Article, article_id, first_published_at=utcnow())
    await pg.http.post(f"/campaigns/{campaign_id}/approve")
    assert (await pg.get(Article, article_id)).html == BLOG


async def _put_live(pg, article_id, way):
    """Publish it, show it, or schedule it and let its time come."""
    if way == "schedule":
        answer = await pg.http.put(f"/articles/{article_id}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    elif way == "publish":
        answer = await pg.http.post(f"/articles/{article_id}/publish")
    else:
        answer = await pg.http.patch(f"/articles/{article_id}", json={"status": "published"})
    return answer


@pytest.mark.parametrize("way", ["publish", "show", "schedule"])
async def test_publishing_or_scheduling_an_article_takes_the_approved_text(pg, way):
    _, article_id = await stale_blog(pg)
    answer = await _put_live(pg, article_id, way)
    assert (answer.status_code, answer.json()["html"]) == (200, NEW_BLOG)
    assert (await pg.http.get(f"/articles/{article_id}")).json()["html"] == NEW_BLOG
    if way == "schedule":
        await make_due(pg, article_id)
        assert await publish_articles.publish_due_articles() == 1
    row = await pg.get(Article, article_id)
    assert (row.status.value, row.html) == ("published", NEW_BLOG)


@pytest.mark.parametrize("way", ["publish", "show", "schedule"])
async def test_an_article_whose_blog_was_taken_out_is_refused_until_somebody_edits_it(pg, way):
    _, article_id = await stale_blog(pg, blog_html=None)
    refused = await _put_live(pg, article_id, way)
    assert (refused.status_code, code(refused)) == (409, "NO_CONTENT")
    said = refused.json()["detail"]["error"]["message"]
    assert "taken out of its Campaign" in said and "edit this article in Blog" in said
    row = await pg.get(Article, article_id)
    assert (row.status.value, row.scheduled_at, row.html) == ("hidden", None, BLOG)
    # And that is a way out.
    await pg.http.patch(f"/articles/{article_id}", json={"html": "<p>My own words.</p>"})
    assert (await _put_live(pg, article_id, way)).status_code == 200


@pytest.mark.parametrize("way", ["publish", "show", "schedule"])
@pytest.mark.parametrize("kept_because", ["edited", "public_before", "not_approved"])
async def test_what_keeps_its_own_text_still_does(pg, way, kept_because):
    _, article_id = await stale_blog(pg, **({"status": "failed"} if kept_because == "not_approved" else {}))
    if kept_because == "edited":
        await pg.http.patch(f"/articles/{article_id}", json={"excerpt": "Mine"})
    elif kept_because == "public_before":
        await pg.change(Article, article_id, first_published_at=utcnow())
    assert (await _put_live(pg, article_id, way)).status_code == 200
    assert (await pg.get(Article, article_id)).html == BLOG


async def test_showing_an_article_does_not_go_around_the_review(pg):
    _, article_id = await stale_blog(pg, status="pending_approval")
    refused = await pg.http.patch(f"/articles/{article_id}", json={"status": "published", "html": "<p>Nobody read this.</p>"})
    assert (refused.status_code, code(refused)) == (409, "CAMPAIGN_NEEDS_REVIEW")
    row = await pg.get(Article, article_id)
    assert (row.status.value, row.html) == ("hidden", BLOG)


async def test_a_blog_taken_out_of_the_campaign_does_not_go_out(pg):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, campaign_id, blog_html=None)
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 0
    row = await pg.get(Article, article.id)
    assert (row.scheduled_at, row.status.value, row.html) == (None, "hidden", BLOG)
    assert row.unscheduled_reason == "blog_removed"


async def test_blog_only_marks_the_campaign_published_unless_social_posts_wait(pg):
    alone, with_social = await pg.campaign(), await pg.campaign()
    later = utcnow() + timedelta(days=2)
    for campaign_id in (alone, with_social):
        article = await schedule_blog(pg, campaign_id, ahead(days=1))
        await make_due(pg, article.id)
    await pg.social_job(with_social, later)
    assert await publish_articles.publish_due_articles() == 2
    assert (await pg.get(Campaign, alone)).status.value == "published"
    waiting = await pg.get(Campaign, with_social)
    assert (waiting.status.value, waiting.scheduled_at) == ("approved", later)


# ── Campaigns ─────────────────────────────────────────────────────────────────


async def test_scheduling_the_blog_leaves_the_social_time_alone(pg):
    campaign_id = await pg.campaign()
    at = ahead(days=1)
    article = await schedule_blog(pg, campaign_id, at)
    assert (article.scheduled_at, article.status.value, article.first_published_at) == (naive(at), "hidden", None)
    assert (await pg.get(Campaign, campaign_id)).scheduled_at is None
    detail = (await pg.http.get(f"/campaigns/{campaign_id}")).json()
    assert (detail["article_id"], detail["article_status"], detail["article_scheduled_at"], detail["scheduled_at"]) == (
        str(article.id), "hidden", naive(at).isoformat(), None
    )


@pytest.mark.parametrize("social", [True, False])
async def test_unschedule_cancels_social_and_blog(pg, social):
    bystander = await another_blog(pg)
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, ahead(days=1))
    if social:
        await pg.social_job(campaign_id, naive(ahead(days=1)))
    url = f"/campaigns/{campaign_id}/publish/schedule"
    assert (await pg.http.delete(url)).status_code == 200
    await bystander.is_untouched()
    assert (await pg.get(Campaign, campaign_id)).scheduled_at is None
    assert (await pg.article_of(campaign_id)).scheduled_at is None
    async with pg.sessions() as s:
        assert (await s.execute(sa.select(Job.id).where(Job.campaign_id == campaign_id))).all() == []
    assert (await pg.http.delete(url)).status_code == 404


@pytest.mark.parametrize("social", [True, False])
async def test_change_time_moves_social_and_blog(pg, social, valid_posts):
    before = ahead(days=1)
    bystander = await another_blog(pg, before)
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, before)
    if social:
        await pg.social_job(campaign_id, naive(before))
    at = ahead(days=3)
    url = f"/campaigns/{campaign_id}/publish/schedule"
    moved = await pg.http.put(url, json={"scheduled_at": at.isoformat()})
    assert moved.status_code == 200, moved.text
    assert (await pg.article_of(campaign_id)).scheduled_at == naive(at)
    assert (await pg.get(Campaign, campaign_id)).scheduled_at == (naive(at) if social else None)
    await bystander.is_untouched()
    past = await pg.http.put(url, json={"scheduled_at": ahead(days=-1).isoformat()})
    assert (past.status_code, code(past)) == (400, "SCHEDULED_TIME_IN_PAST")

    await pg.http.delete(url)
    nothing = await pg.http.put(url, json={"scheduled_at": at.isoformat()})
    assert (nothing.status_code, code(nothing)) == (400, "NOT_SCHEDULED")


async def test_publish_the_blog_now_shows_a_hidden_or_scheduled_article(pg):
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG)
    response = await pg.http.post(f"/campaigns/{campaign_id}/publish-headless")
    assert (response.status_code, response.json()["status"]) == (200, "published")
    row = await pg.article_of(campaign_id)
    assert (row.status.value, row.scheduled_at, row.html) == ("published", None, NEW_BLOG)
    assert row.first_published_at == row.published_at
    assert (await pg.get(Campaign, campaign_id)).status.value == "published"

    again = await pg.http.post(
        f"/campaigns/{campaign_id}/publish-headless", json={"scheduled_at": ahead(days=1).isoformat()}
    )
    assert (again.status_code, code(again)) == (409, "ALREADY_PUBLISHED")


async def test_a_finished_social_publish_keeps_the_blog_time(pg):
    campaign_id = await pg.campaign()
    at = ahead(days=1)
    await schedule_blog(pg, campaign_id, at)
    job_id = await pg.add(Job(campaign_id=campaign_id, job_type="publish", status="in_progress"))
    async with pg.sessions() as s:
        await publish_worker.finalize_publish_results(s, job_id, campaign_id, {"x": "success"})
    row = await pg.article_of(campaign_id)
    assert (row.status.value, row.scheduled_at) == ("hidden", naive(at))
    assert (await pg.get(Campaign, campaign_id)).status.value == "published"
    await make_due(pg, row.id)
    assert await publish_articles.publish_due_articles() == 1


async def test_a_write_token_cannot_overwrite_an_article_written_in_the_app(pg):
    made = await write(pg, "Our launch")
    body = {"title": "Other", "content": "<p>Other</p>", "format": "html", "slug": "our-launch"}
    for step in (None, {"scheduled_at": ahead(days=1).isoformat()}):
        if step:
            await pg.http.put(f"/articles/{made['id']}/schedule", json=step)
        response = await pg.http.post("/public/v1/articles", json=body)
        assert (response.status_code, code(response)) == (409, "SLUG_CONFLICT_APP_ARTICLE")
    row = await pg.get(Article, uuid.UUID(made["id"]))
    assert (row.title, row.html) == ("Our launch", "<p>Some text.</p>") and row.scheduled_at is not None

    own = await pg.http.post("/public/v1/articles", json={**body, "slug": "their-own"})
    assert own.status_code == 201
    assert (await pg.http.post("/public/v1/articles", json={**body, "slug": "their-own"})).status_code == 200
    listed = (await pg.http.get("/public/v1/authored/articles")).json()["data"]
    assert {a["slug"]: a["api_authored"] for a in listed} == {"our-launch": False, "their-own": True}


# ── Dashboard and Content list ────────────────────────────────────────────────


async def test_dashboard_shows_an_article_of_a_client_without_campaigns(pg):
    made = await write(pg, "On its own")
    at = ahead(days=1)
    await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": at.isoformat()})
    data = (await pg.http.get(f"/clients/{pg.client_id}/dashboard")).json()
    assert data["has_campaigns"] is False
    assert data["going_out_next"] == [{
        "campaign": None, "article": {"id": made["id"], "title": "On its own"},
        "scheduled_at": naive(at).isoformat(), "platforms": ["headless"], "has_social_posts": False,
    }]


async def test_dashboard_joins_a_blog_with_its_social_posts_at_the_same_time_only(pg):
    together, apart = await pg.campaign(), await pg.campaign()
    first, second, third = ahead(days=1), ahead(days=2), ahead(days=3)
    await schedule_blog(pg, together, second)
    await pg.social_job(together, naive(second))
    await schedule_blog(pg, apart, third)
    await pg.social_job(apart, naive(first))
    rows = (await pg.http.get(f"/clients/{pg.client_id}/dashboard")).json()["going_out_next"]
    # No platform is connected, so ``platforms`` alone does not tell a Blog from a Blog with its social posts.
    seen = [(r["campaign"]["id"], r["scheduled_at"], bool(r["article"]), r["platforms"], r["has_social_posts"]) for r in rows]
    assert seen == [
        (str(apart), naive(first).isoformat(), False, [], True),
        (str(together), naive(second).isoformat(), True, ["headless"], True),
        (str(apart), naive(third).isoformat(), True, ["headless"], False),
    ]


async def test_a_list_row_carries_the_blog_time(pg):
    waiting, idle = await pg.campaign(), await pg.campaign()
    at = ahead(days=1)
    await schedule_blog(pg, waiting, at)
    async with pg.sessions() as s:
        rows = [await s.get(Campaign, campaign_id) for campaign_id in (waiting, idle)]
        built = await campaigns.build_campaign_responses(s, rows, with_list_details=True)
    assert [(row.scheduled_at, row.article_scheduled_at) for row in built] == [(None, naive(at)), (None, None)]


async def test_a_blog_that_is_due_keeps_its_time_in_the_list_until_it_is_out(pg):
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, ahead(days=1))
    passed = utcnow() - timedelta(minutes=5)
    article = await pg.article_of(campaign_id)
    await pg.change(Article, article.id, scheduled_at=passed)

    async def row_time():
        async with pg.sessions() as s:
            [row] = await campaigns.build_campaign_responses(s, [await s.get(Campaign, campaign_id)], with_list_details=True)
            return row.article_scheduled_at

    detail = (await pg.http.get(f"/campaigns/{campaign_id}")).json()
    assert await row_time() == passed
    assert detail["article_scheduled_at"] == passed.isoformat()
    assert await publish_articles.publish_due_articles() == 1
    assert await row_time() is None


@on_postgres
async def test_content_list_reads_the_blog_time(pg):
    at = ahead(days=1)
    blog_only, idle, held, rejected = await pg.campaign(), await pg.campaign(), await pg.campaign(), await pg.campaign()
    for campaign_id in (blog_only, held, rejected):
        await schedule_blog(pg, campaign_id, at)
    await pg.change(Campaign, held, status="pending_approval")
    await pg.change(Campaign, rejected, status="rejected")

    async def ids(now=None, **filters):
        conditions = campaign_list.list_filter_conditions(now=now or utcnow(), **filters)
        async with pg.sessions() as s:
            result = await s.execute(sa.select(Campaign.id).where(Campaign.client_id == pg.client_id, *conditions))
            return set(result.scalars().all())

    around = {"start": naive(at) - timedelta(hours=1), "end": naive(at) + timedelta(hours=1)}
    assert await ids(status="scheduled") == {blog_only}
    assert await ids(status="approved") == {idle}
    assert await ids(**around) == {blog_only, held}
    # Its time has passed and the sweep has not published it yet: it still waits.
    late = naive(at) + timedelta(minutes=1)
    assert await ids(now=late, status="scheduled") == {blog_only}
    assert await ids(now=late, status="approved") == {idle}
    assert await ids(now=late, **around) == {blog_only, held}

    rows = {r["id"]: r for r in (await pg.http.get("/campaigns", params={"client_id": str(pg.client_id)})).json()["items"]}
    assert rows[str(blog_only)]["article_scheduled_at"] == naive(at).isoformat()
    assert rows[str(blog_only)]["scheduled_at"] is None
    assert rows[str(held)]["article_scheduled_at"] == naive(at).isoformat()
    assert rows[str(idle)]["article_id"] is None


# ── The migration's backfill ──────────────────────────────────────────────────


def _migration():
    [path] = (Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_2aa62cd3cde3_*.py")
    spec = importlib.util.spec_from_file_location("articles_own_schedule", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _backfilled(pg, rows, *, scheduler_table=True):
    """Run the backfill over ``rows`` in a schema of its own, rolled back afterwards."""
    schema = f"backfill_{uuid.uuid4().hex}"
    result = {}

    def run(conn):
        for table in ("campaigns", "jobs", "articles", "article_revisions"):
            conn.execute(sa.text(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING DEFAULTS)"))
        if scheduler_table:
            conn.execute(sa.text(
                f"CREATE TABLE {schema}.apscheduler_jobs (id varchar(191) PRIMARY KEY, next_run_time double precision)"
            ))
        # These tables come before the database's own; public is there for the enum types.
        conn.execute(sa.text(f"SET LOCAL search_path TO {schema}, public"))
        conn.execute(sa.text("SET LOCAL TIME ZONE 'America/New_York'"))
        keys = {}
        for name, row in rows.items():
            campaign_id = article_id = uuid.uuid4()
            keys[name] = (campaign_id, article_id)
            if row.get("campaign"):
                conn.execute(sa.insert(Campaign).values(
                    id=campaign_id, client_id=uuid.uuid4(), brain_dump="", status=CampaignStatus(row["campaign"]),
                    scheduled_at=row.get("time"),
                ))
            if row.get("job"):
                conn.execute(sa.insert(Job).values(
                    id=uuid.uuid4(), campaign_id=campaign_id, job_type="scheduled_publish", status=row["job"],
                    scheduled_at=row.get("job_time", row.get("time")),
                ))
            conn.execute(sa.insert(Article).values(
                id=article_id, client_id=uuid.uuid4(), campaign_id=campaign_id if row.get("campaign") else None,
                slug=name, title=name, html="", status=row.get("article", "hidden"), published_at=PUBLISHED,
                created_at=row.get("created", PUBLISHED), origin="campaign",
            ))
            if row.get("trigger"):
                conn.execute(
                    sa.text("INSERT INTO apscheduler_jobs VALUES (:id, :at)"),
                    {"id": f"headless_{campaign_id}", "at": row["trigger"].replace(tzinfo=timezone.utc).timestamp()},
                )
        if scheduler_table:
            conn.execute(sa.text("INSERT INTO apscheduler_jobs VALUES ('headlessXother', 1), ('subscription_cleanup', 1)"))
        _migration().backfill(conn)
        for name, (campaign_id, article_id) in keys.items():
            article = conn.execute(sa.select(
                Article.scheduled_at, Article.first_published_at, Article.origin
            ).where(Article.id == article_id)).one()
            time = conn.execute(sa.select(Campaign.scheduled_at).where(Campaign.id == campaign_id)).scalar_one_or_none()
            result[name] = (article.scheduled_at, time, article.first_published_at, article.origin)
        if scheduler_table:
            result["triggers"] = set(conn.execute(sa.text("SELECT id FROM apscheduler_jobs")).scalars())

    async with pg.engine.connect() as conn:
        await conn.execute(sa.text(f"CREATE SCHEMA {schema}"))
        await conn.run_sync(run)
        await conn.rollback()
    return result


AT = datetime(2027, 1, 5, 9)
LATER = datetime(2027, 1, 9, 9)
PUBLISHED = datetime(2026, 12, 1, 8)


@on_postgres
async def test_backfill(pg):
    result = await _backfilled(pg, {
        "blog_only": {"campaign": "approved", "time": AT, "trigger": AT},
        "blog_only_trigger_lost": {"campaign": "approved", "time": AT},
        "held": {"campaign": "pending_approval", "time": AT, "trigger": AT},
        "with_social": {"campaign": "approved", "time": AT, "trigger": AT, "job": "scheduled"},
        "with_social_other_time": {"campaign": "approved", "time": LATER, "trigger": LATER, "job": "scheduled", "job_time": AT},
        "social_only_hidden_by_hand": {"campaign": "approved", "time": AT, "job": "scheduled"},
        "social_running": {"campaign": "approved", "time": AT, "job": "in_progress"},
        "social_done_blog_later": {"campaign": "published", "trigger": LATER, "job": "complete"},
        "social_running_blog_later": {"campaign": "approved", "trigger": LATER, "job": "in_progress"},
        "social_going_out_now": {"campaign": "approved", "time": AT, "trigger": LATER, "job": "in_progress"},
        "social_failed_blog_later": {"campaign": "failed", "trigger": LATER, "job": "failed"},
        "cancelled": {"campaign": "approved", "trigger": AT},
        "rejected": {"campaign": "rejected", "time": AT, "trigger": AT},
        "live": {"campaign": "approved", "time": AT, "article": "published"},
        "hidden_after_publish": {"campaign": "published"},
        "hidden_after_its_schedule": {"campaign": "failed", "created": datetime(2026, 11, 1)},
        "from_the_api": {},
        "from_the_api_live": {"article": "published"},
    })
    waits = lambda at, social=None: (at, social, None, "campaign")  # noqa: E731
    idle = lambda social=None, public=None: (None, social, public, "campaign")  # noqa: E731
    assert result == {
        "blog_only": waits(AT),
        "blog_only_trigger_lost": waits(AT),
        "held": waits(AT),
        "with_social": waits(AT, AT),
        "with_social_other_time": waits(LATER, AT),
        "social_only_hidden_by_hand": idle(AT),
        "social_running": idle(),
        "social_done_blog_later": waits(LATER),
        "social_running_blog_later": waits(LATER),
        "social_going_out_now": waits(LATER),
        "social_failed_blog_later": waits(LATER),
        "cancelled": idle(),
        "rejected": idle(),
        "live": idle(public=PUBLISHED),
        "hidden_after_publish": idle(public=PUBLISHED),
        "hidden_after_its_schedule": idle(public=PUBLISHED),
        "from_the_api": (None, None, None, "api"),
        "from_the_api_live": (None, None, PUBLISHED, "api"),
        "triggers": {"headlessXother", "subscription_cleanup"},
    }


@on_postgres
async def test_backfill_without_a_scheduler_table(pg):
    result = await _backfilled(pg, {"blog_only": {"campaign": "approved", "time": AT}}, scheduler_table=False)
    assert result == {"blog_only": (AT, None, None, "campaign")}


async def old_blog_schedule(pg, **campaign):
    """A Campaign with a hidden article without a time, as the old release left it."""
    campaign_id = await pg.campaign(**campaign)
    async with pg.sessions() as s:
        row = await s.get(Campaign, campaign_id)
        await create_or_update_article_from_campaign(s, row, status_override="hidden")
        await s.commit()
    return campaign_id


async def test_a_leftover_trigger_hands_its_time_to_the_article(pg, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def context():
        async with pg.sessions() as s:
            yield s

    monkeypatch.setattr(publish_worker, "get_session_context", context)
    late = await old_blog_schedule(pg, scheduled_at=AT)
    for campaign_id in (late, uuid.uuid4(), "nonsense"):
        await publish_worker.run_publish_headless(str(campaign_id))
    assert ((await pg.article_of(late)).scheduled_at, (await pg.get(Campaign, late)).scheduled_at) == (AT, None)


# ── Publishing by hand, and what the Campaign becomes ─────────────────────────


@pytest.mark.parametrize("way", ["sweep", "publish", "patch", "headless"])
@pytest.mark.parametrize("post,after", [(None, "published"), ("Our launch", "approved")])
async def test_a_live_blog_settles_its_campaign_only_without_a_post_to_send(pg, valid_posts, monkeypatch, way, post, after):
    await with_x(pg)
    campaign_id = await pg.campaign(x_post=post, linkedin_post="Not connected")
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    if way == "sweep":
        await make_due(pg, article.id)
        assert await publish_articles.publish_due_articles() == 1
    elif way == "publish":
        assert (await pg.http.post(f"/articles/{article.id}/publish")).status_code == 200
    elif way == "patch":
        assert (await pg.http.patch(f"/articles/{article.id}", json={"status": "published"})).status_code == 200
    else:
        response = await pg.http.post(f"/campaigns/{campaign_id}/publish-headless")
        assert response.json()["campaign_status"] == after
    assert (await pg.get(Article, article.id)).status.value == "published"
    assert (await pg.get(Campaign, campaign_id)).status.value == after

    later = await pg.http.post(
        f"/campaigns/{campaign_id}/publish/schedule", json={"scheduled_at": ahead(days=2).isoformat()}
    )
    # A published Campaign can get a time for what is not out (Story 36-6a). The check of the texts, which
    # would refuse the empty X post, is off here (``valid_posts``).
    assert later.status_code == 200, later.text
    assert (await pg.get(Campaign, campaign_id)).status.value == "approved"


@pytest.mark.parametrize("case,after", [("excluded", "published"), ("sent", "published"), ("carousel", "approved")])
async def test_which_posts_are_left_to_send(pg, case, after):
    await with_x(pg)
    fields = {"excluded": {"x_post": "Hi", "excluded_platforms": ["x"]}, "sent": {"x_post": "Hi"}, "carousel": {}}[case]
    campaign_id = await pg.campaign(**fields)
    if case != "excluded":
        await pg.add(CampaignPost(
            campaign_id=campaign_id, client_id=pg.client_id, platform="x", content={},
            status=CampaignPostStatus.published if case == "sent" else CampaignPostStatus.pending,
            media_refs=["1", "2"] if case == "carousel" else [],
        ))
    await pg.http.post(f"/campaigns/{campaign_id}/publish-headless")
    assert (await pg.get(Campaign, campaign_id)).status.value == after


async def test_an_article_waits_for_the_approval_of_its_campaign_before_it_is_first_public(pg):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, campaign_id, status="pending_approval")
    for refused in (
        await pg.http.post(f"/articles/{article.id}/publish"),
        await pg.http.patch(f"/articles/{article.id}", json={"status": "published"}),
    ):
        assert (refused.status_code, code(refused)) == (409, "CAMPAIGN_NEEDS_REVIEW")
    # It was public before: showing it again publishes nothing new.
    await pg.change(Article, article.id, first_published_at=datetime(2026, 1, 1), published_at=datetime(2026, 1, 1))
    assert (await pg.http.post(f"/articles/{article.id}/publish")).json()["published_at"].startswith("2026-01-01")
    assert (await pg.get(Campaign, campaign_id)).status.value == "pending_approval"


async def test_a_scheduled_article_can_not_be_emptied(pg):
    made = await write(pg)
    url, public = f"/articles/{made['id']}", f"/public/v1/authored/articles/{made['id']}"
    await pg.add(ArticleRevision(
        article_id=uuid.UUID(made["id"]), revision_number=2, title="T", html="<p></p>", source="edit",
    ))
    await pg.http.put(f"{url}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    for refused in (
        await pg.http.patch(url, json={"html": "<p> </p>"}),
        await pg.http.post(f"{url}/revisions/2/restore"),
        await pg.http.put(public, json={"title": "T", "content": "<script>x</script>", "format": "html"}),
    ):
        assert (refused.status_code, code(refused)) == (409, "SCHEDULED_ARTICLE_EMPTY")
    assert (await pg.get(Article, uuid.UUID(made["id"]))).html == "<p>Some text.</p>"
    assert (await pg.http.patch(url, json={"html": "<p> </p>", "status": "hidden"})).status_code == 200


async def test_an_article_that_only_holds_an_image_can_go_out(pg):
    made = await write(pg)
    article_id = uuid.UUID(made["id"])
    await pg.change(Article, article_id, html='<p><img src="https://x.example/a.png"></p>')
    at = {"scheduled_at": ahead(days=1).isoformat()}
    assert (await pg.http.put(f"/articles/{article_id}/schedule", json=at)).status_code == 200
    await make_due(pg, article_id)
    assert await publish_articles.publish_due_articles() == 1


async def test_a_due_article_without_content_says_why_it_lost_its_time(pg):
    made = await write(pg)
    article_id = uuid.UUID(made["id"])
    await make_due(pg, article_id)
    await pg.change(Article, article_id, html="<p></p>")
    assert await publish_articles.publish_due_articles() == 0
    shown = (await pg.http.get(f"/articles/{article_id}")).json()
    assert (shown["scheduled_at"], shown["unscheduled_reason"]) == (None, "empty")
    [row] = (await pg.http.get("/articles", params={"client_id": str(pg.client_id)})).json()["items"]
    assert row["unscheduled_reason"] == "empty"
    await pg.http.patch(f"/articles/{article_id}", json={"html": "<p>Text</p>"})
    again = await pg.http.put(f"/articles/{article_id}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    assert again.json()["unscheduled_reason"] is None


async def test_times_no_calendar_holds_are_refused(pg):
    made = await write(pg)
    campaign_id = await pg.campaign()
    extreme = {"scheduled_at": "9999-12-31T23:59:59-10:00"}
    for refused in (
        await pg.http.put(f"/articles/{made['id']}/schedule", json=extreme),
        await pg.http.post(f"/campaigns/{campaign_id}/publish-headless", json=extreme),
        await pg.http.post(f"/campaigns/{campaign_id}/publish/schedule", json=extreme),
    ):
        assert (refused.status_code, code(refused)) == (400, "INVALID_SCHEDULED_TIME")
    client = {"client_id": str(pg.client_id), "from": extreme["scheduled_at"]}
    assert (await pg.http.get("/articles", params=client)).status_code == 422
    assert (await pg.http.get("/campaigns", params=client)).status_code == 422


@pytest.mark.parametrize(
    "status,copied", [("approved", True), ("published", True), ("failed", False), ("partially_published", False)]
)
async def test_text_nobody_approved_does_not_go_out(pg, status, copied):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG, status=status)
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 1
    assert (await pg.get(Article, article.id)).html == (NEW_BLOG if copied else BLOG)


async def test_an_image_changed_while_it_is_live_counts_as_an_edit(pg):
    campaign_id = await pg.campaign()
    await pg.http.post(f"/campaigns/{campaign_id}/publish-headless")
    row = await pg.article_of(campaign_id)
    await pg.http.patch(f"/articles/{row.id}", json={"featured_image_alt": "Mine"})
    assert [r.source for r in await pg.revisions(row.id)] == ["initial", "edit"]


async def test_an_article_that_was_public_keeps_its_text(pg):
    campaign_id = await pg.campaign()
    await pg.http.post(f"/campaigns/{campaign_id}/publish-headless")
    row = await pg.article_of(campaign_id)
    await pg.http.patch(f"/articles/{row.id}", json={"status": "hidden"})
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG)
    await make_due(pg, row.id)
    assert await publish_articles.publish_due_articles() == 1
    assert (await pg.get(Article, row.id)).html == BLOG


@pytest.mark.parametrize("way", ["put", "post"])
async def test_an_image_changed_with_a_write_token_is_kept(pg, way):
    campaign_id = await pg.campaign(image_alt="Old")
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    same = {
        "title": article.title, "content": article.html, "format": "html", "excerpt": article.excerpt or None,
        "meta_description": article.meta_description or None, "featured_image_alt": "Theirs",
    }
    if way == "put":
        response = await pg.http.put(f"/public/v1/authored/articles/{article.id}", json=same)
    else:
        response = await pg.http.post("/public/v1/articles", json={**same, "slug": article.slug})
    assert response.status_code == 200, response.text
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 1
    assert (await pg.get(Article, article.id)).featured_image_alt == "Theirs"


async def test_a_write_token_works_by_id_on_every_article_of_its_client(pg):
    made = await write(pg)
    await pg.http.put(f"/articles/{made['id']}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})
    url = f"/public/v1/authored/articles/{made['id']}"
    changed = await pg.http.put(url, json={"title": "Theirs", "content": "<p>Theirs</p>", "format": "html"})
    row = await pg.get(Article, uuid.UUID(made["id"]))
    assert changed.status_code == 200 and (row.title, row.scheduled_at is None) == ("Theirs", False)
    assert (await pg.http.delete(url)).json()["status"] == "hidden"
    row = await pg.get(Article, uuid.UUID(made["id"]))
    assert (row.scheduled_at, row.unscheduled_reason) == (None, "by_hand")


@pytest.mark.parametrize("way", ["schedule", "publish"])
async def test_an_article_that_lost_its_campaign_can_be_scheduled_or_published_by_hand(pg, way):
    made = await write(pg)
    article_id = uuid.UUID(made["id"])
    await pg.change(Article, article_id, origin="campaign")
    if way == "publish":
        assert (await pg.http.post(f"/articles/{article_id}/publish")).status_code == 200
    else:
        at = {"scheduled_at": ahead(days=1).isoformat()}
        assert (await pg.http.put(f"/articles/{article_id}/schedule", json=at)).status_code == 200
        await make_due(pg, article_id)
        assert await publish_articles.publish_due_articles() == 1
    assert (await pg.get(Article, article_id)).status.value == "published"


async def test_an_article_shows_the_status_of_its_campaign(pg, monkeypatch):
    async def no_links(*_):  # it reads JSON with a Postgres operator
        return {}

    monkeypatch.setattr(articles, "live_urls_for_campaigns", no_links)
    waiting, going = await pg.campaign(), await pg.campaign()
    for campaign_id in (waiting, going):
        await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Campaign, waiting, status="pending_approval")
    direct = await write(pg)
    assert direct["campaign_status"] is None
    expected = {
        str((await pg.article_of(waiting)).id): "pending_approval", str((await pg.article_of(going)).id): "approved",
        direct["id"]: None,
    }
    listed = (await pg.http.get("/articles", params={"client_id": str(pg.client_id)})).json()["items"]
    assert {a["id"]: a["campaign_status"] for a in listed} == expected
    for article_id, status in expected.items():
        url = f"/articles/{article_id}"
        assert (await pg.http.get(url)).json()["campaign_status"] == status
        assert (await pg.http.patch(url, json={"category": "News"})).json()["campaign_status"] == status
        at = {"scheduled_at": ahead(days=2).isoformat()}
        assert (await pg.http.put(f"{url}/schedule", json=at)).json()["campaign_status"] == status
        assert (await pg.http.post(f"{url}/revisions/1/restore")).json()["campaign_status"] == status
        assert (await pg.http.delete(f"{url}/schedule")).json()["campaign_status"] == status
        public = (await pg.http.get(f"/public/v1/authored/articles/{article_id}")).json()
        assert public["id"] == article_id and "campaign_status" not in public


async def test_publishing_answers_with_the_settled_campaign(pg):
    article = await schedule_blog(pg, await pg.campaign(), ahead(days=1))
    assert (await pg.http.post(f"/articles/{article.id}/publish")).json()["campaign_status"] == "published"


async def test_an_article_whose_campaign_goes_loses_its_time_and_says_why(pg):
    going, by_hand, kept = await pg.campaign(), await pg.campaign(), await pg.campaign()
    rows = [await schedule_blog(pg, campaign_id, ahead(days=1)) for campaign_id in (going, by_hand, kept)]
    await pg.http.delete(f"/articles/{rows[1].id}/schedule")
    async with pg.sessions() as s:
        await unlink_articles(s, [going, by_hand])
        await s.commit()
    seen = [await pg.get(Article, row.id) for row in rows]
    assert [(a.campaign_id, a.scheduled_at, a.unscheduled_reason) for a in seen] == [
        (None, None, "blog_removed"), (None, None, "by_hand"), (kept, rows[2].scheduled_at, None),
    ]


# ── Social posts and the Blog ─────────────────────────────────────────────────


async def test_change_time_leaves_a_blog_with_a_time_of_its_own(pg, valid_posts):
    campaign_id = await pg.campaign()
    blog, social, at = ahead(days=5), ahead(days=1), ahead(days=3)
    await schedule_blog(pg, campaign_id, blog)
    await pg.social_job(campaign_id, naive(social))
    url = f"/campaigns/{campaign_id}/publish/schedule"
    assert (await pg.http.put(url, json={"scheduled_at": at.isoformat()})).status_code == 200
    assert (await pg.get(Campaign, campaign_id)).scheduled_at == naive(at)
    assert (await pg.article_of(campaign_id)).scheduled_at == naive(blog)


async def test_change_time_of_a_blog_needs_a_running_plan(pg):
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.add(Subscription(
        user_id=pg.user_id, plan_tier="starter", status="trial_expired",
        billing_cycle_start=utcnow(), billing_cycle_end=utcnow(),
    ))
    refused = await pg.http.put(
        f"/campaigns/{campaign_id}/publish/schedule", json={"scheduled_at": ahead(days=2).isoformat()}
    )
    assert (refused.status_code, code(refused)) == (403, "TRIAL_EXPIRED")


@pytest.mark.parametrize("status", ["pending", "in_progress"])
async def test_unschedule_is_refused_while_the_social_posts_go_out(pg, status):
    campaign_id = await pg.campaign()
    await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.add(Job(campaign_id=campaign_id, job_type="scheduled_publish", status=status))
    refused = await pg.http.delete(f"/campaigns/{campaign_id}/publish/schedule")
    assert (refused.status_code, code(refused)) == (409, "PUBLISH_IN_PROGRESS")
    assert (await pg.article_of(campaign_id)).scheduled_at is not None


async def test_unschedule_clears_a_time_without_a_job(pg):
    campaign_id = await pg.campaign(scheduled_at=naive(ahead(days=1)))
    url = f"/campaigns/{campaign_id}/publish/schedule"
    assert (await pg.http.delete(url)).status_code == 200
    assert (await pg.get(Campaign, campaign_id)).scheduled_at is None
    assert (await pg.http.delete(url)).status_code == 404


async def finish_social(pg, campaign_id):
    job_id = await pg.add(Job(campaign_id=campaign_id, job_type="publish", status="in_progress"))
    async with pg.sessions() as s:
        await publish_worker.finalize_publish_results(s, job_id, campaign_id, {"x": "success"})


@pytest.mark.parametrize("lost_by,after", [
    ("late_approval", "hidden"), ("campaign_with_posts", "published"), ("campaign", "hidden"),
    ("campaign_after_its_posts", "hidden"), ("campaign_after_posts_were_cancelled", "hidden"),
    ("campaign_with_a_leftover_time", "hidden"), ("hand", "hidden"), ("hidden_later", "hidden"),
])
async def test_a_blog_without_a_time_goes_live_with_the_posts_unless_it_was_held_by_hand(pg, lost_by, after):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    if lost_by == "late_approval":
        await pg.change(Article, article.id, scheduled_at=None, unscheduled_reason="time_passed")
    elif lost_by.startswith("campaign"):
        url = f"/campaigns/{campaign_id}/publish/schedule"
        if lost_by == "campaign_with_posts":
            await pg.social_job(campaign_id, naive(ahead(days=1)))
        elif lost_by == "campaign_after_its_posts":
            await finish_social(pg, campaign_id)
        elif lost_by == "campaign_after_posts_were_cancelled":
            await pg.social_job(campaign_id, naive(ahead(days=1)))
            assert (await pg.http.delete(url)).status_code == 200
            await schedule_blog(pg, campaign_id, ahead(days=2))
        elif lost_by == "campaign_with_a_leftover_time":  # a time without a job sends nothing
            await pg.change(Campaign, campaign_id, scheduled_at=naive(ahead(days=1)))
        cancelled = await pg.http.delete(url)
        assert cancelled.status_code == 200
        detail = (await pg.http.get(f"/campaigns/{campaign_id}")).json()
        assert (detail["scheduled_at"], detail["article_unscheduled_reason"]) == (
            None, None if lost_by == "campaign_with_posts" else "by_hand"
        )
    elif lost_by == "hand":
        await pg.http.delete(f"/articles/{article.id}/schedule")
    else:
        await pg.http.post(f"/articles/{article.id}/publish")
        await pg.http.patch(f"/articles/{article.id}", json={"status": "hidden"})
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG)
    await finish_social(pg, campaign_id)
    row = await pg.get(Article, article.id)
    assert (row.status.value, row.html) == (after, NEW_BLOG if after == "published" else BLOG)
    assert (await pg.get(Campaign, campaign_id)).status.value == "published"


@pytest.mark.parametrize("later", [True, False])
async def test_a_blog_that_was_unscheduled_alone_goes_out_when_it_is_chosen_again(pg, later):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    assert (await pg.http.delete(f"/campaigns/{campaign_id}/publish/schedule")).status_code == 200
    if later:
        row = await schedule_blog(pg, campaign_id, ahead(days=2))
        assert (row.scheduled_at is not None, row.unscheduled_reason) == (True, None)
        await finish_social(pg, campaign_id)  # its own time stays
        assert (await pg.get(Article, article.id)).status.value == "hidden"
        await make_due(pg, article.id)
        assert await publish_articles.publish_due_articles() == 1
    else:
        assert (await pg.http.post(f"/campaigns/{campaign_id}/publish-headless", json={})).status_code == 200
    assert (await pg.get(Article, article.id)).status.value == "published"


# ── Publishing without the Blog ───────────────────────────────────────────────


@pytest.fixture
def runs(pg, monkeypatch, valid_posts):
    """Real publish requests and runs, with the answers of the platforms given. Nothing is sent."""
    from app.workers import publish_retry

    async def request(campaign_id, *, at=None, method="post", **body):
        path = "publish/schedule" if at else "publish"
        body = {"platforms": ["x"], **body, **({"scheduled_at": at.isoformat()} if at else {})}
        answer = await getattr(pg.http, method)(f"/campaigns/{campaign_id}/{path}", json=body)
        assert answer.status_code in (200, 202), answer.text
        return uuid.UUID(answer.json()["job_id"])

    async def not_yet(*args, **kwargs):
        return None

    async def run(job_id, campaign_id, results):
        async def dispatch(*args, **kwargs):
            return dict(results)

        monkeypatch.setattr(publish_worker, "dispatch_publish", dispatch)
        if (await pg.get(Job, job_id)).scheduled_at is not None:
            await pg.change(Job, job_id, scheduled_at=utcnow())  # its time has come
        await publish_worker.run_publish(job_id, campaign_id, ["x"])

    async def retry(job_id, campaign_id, results):
        async def dispatch(*args, **kwargs):
            return dict(results)

        monkeypatch.setattr(publish_retry, "dispatch_publish_for_platform", dispatch)
        await publish_retry.run_publish_retry(job_id, campaign_id, "x")

    for module in (publish_worker, publish_retry):
        monkeypatch.setattr(module, "get_session_context", pg.sessions)
    monkeypatch.setattr(publishing, "run_publish", not_yet)
    return SimpleNamespace(request=request, run=run, retry=retry)


@pytest.mark.parametrize("body,after", [({"with_blog": False}, "hidden"), ({"with_blog": True}, "published"), ({}, "published")])
@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("before", ["none", "hidden", "published"])
async def test_a_publish_without_the_blog_leaves_it_hidden(pg, runs, before, later, body, after):
    campaign_id = await pg.campaign()
    await with_x(pg)
    if before != "none":
        article = await schedule_blog(pg, campaign_id, ahead(days=1))
        await pg.change(Article, article.id, scheduled_at=None)
    if before == "published":
        await pg.http.post(f"/articles/{article.id}/publish")
        await pg.change(Campaign, campaign_id, status="approved")
        after = "published"
    job_id = await runs.request(campaign_id, at=ahead(days=1) if later else None, **body)
    if later:
        await pg.change(Job, job_id, scheduled_at=utcnow())
    await runs.run(job_id, campaign_id, {"x": "success"})
    row = await pg.article_of(campaign_id)
    assert (row.status.value, row.unscheduled_reason) == (after, None)
    assert (row.first_published_at is None) == (after == "hidden")
    assert (await pg.get(Campaign, campaign_id)).status.value == "published"


@pytest.mark.parametrize("with_blog", [False, True])
@pytest.mark.parametrize("way", ["retry", "continuation"])
async def test_the_retry_and_the_continuation_keep_the_choice(pg, runs, monkeypatch, way, with_blog):
    async def no_trigger(*args, **kwargs):
        return None

    monkeypatch.setattr("app.workers.publish_continuation.schedule_publish_continuation", no_trigger)
    campaign_id = await pg.campaign()
    await with_x(pg)
    job_id = await runs.request(campaign_id, with_blog=with_blog)
    if way == "retry":
        await runs.run(job_id, campaign_id, {"x": "It failed."})
        assert await pg.article_of(campaign_id) is None
        await runs.retry(job_id, campaign_id, {"x": "success"})
    else:
        await runs.run(job_id, campaign_id, {"x": "processing"})
        assert await pg.article_of(campaign_id) is None
        async with pg.sessions() as s:
            await publish_worker.finalize_publish_results(s, job_id, campaign_id, {"x": "success"})
    assert (await pg.article_of(campaign_id)).status.value == ("published" if with_blog else "hidden")


@pytest.mark.parametrize("with_blog", [False, True])
async def test_a_github_commit_without_the_blog_leaves_it_hidden(pg, runs, monkeypatch, with_blog):
    repo = {
        "installation_token": "-", "expires_at": "2099-01-01T00:00:00Z", "repo_full_name": "owner/repo",
        "detected_framework": "jekyll",
    }
    await pg.add(PlatformConnection(
        client_id=pg.client_id, platform="github_pages", encrypted_credentials=encrypt_credential(json.dumps(repo)),
    ))

    async def not_yet(*args, **kwargs):
        return None

    async def fresh(credential, *args):
        return credential

    async def file(*args, **kwargs):
        return "_posts/post.md", "text", "message", "Title"

    async def commit(*args, **kwargs):
        return "abc123"

    monkeypatch.setattr(publishing, "publish_github_job", not_yet)
    monkeypatch.setattr(publish_worker, "_refresh_token_if_needed", fresh)
    monkeypatch.setattr(publish_worker, "generate_github_post_file", file)
    monkeypatch.setattr(publish_worker.github_integration, "create_file_commit", commit)
    campaign_id = await pg.campaign()
    answer = await pg.http.post(f"/campaigns/{campaign_id}/publish/github", json={"mode": "commit", "with_blog": with_blog})
    assert answer.status_code == 202, answer.text
    await publish_worker.publish_github_job(uuid.UUID(answer.json()["job_id"]), campaign_id, "commit")
    assert (await pg.article_of(campaign_id)).status.value == ("published" if with_blog else "hidden")


async def test_a_blog_with_its_own_time_keeps_it_when_the_posts_go_out_without_it(pg, runs):
    campaign_id, at = await pg.campaign(), ahead(days=3)
    await with_x(pg)
    article = await schedule_blog(pg, campaign_id, at)
    await runs.run(await runs.request(campaign_id, with_blog=False), campaign_id, {"x": "success"})
    row = await pg.get(Article, article.id)
    assert (row.status.value, row.scheduled_at) == ("hidden", naive(at))
    await make_due(pg, article.id)
    assert await publish_articles.publish_due_articles() == 1


async def test_moving_a_schedule_keeps_the_choice_unless_it_is_sent(pg, runs):
    campaign_id = await pg.campaign()
    await with_x(pg)
    job_id = await runs.request(campaign_id, at=ahead(days=1), with_blog=False)

    async def chosen():
        return (await pg.get(Job, job_id)).result

    assert (await chosen())["with_blog"] is False
    await runs.request(campaign_id, at=ahead(days=2), method="put")
    kept = await chosen()
    assert (kept["scheduled_platforms"], kept["with_blog"]) == (["x"], False)
    await runs.request(campaign_id, at=ahead(days=2), method="put", with_blog=True)
    assert (await chosen())["with_blog"] is True


async def test_the_next_publish_with_the_blog_puts_it_live(pg, runs):
    campaign_id = await pg.campaign()
    await with_x(pg)
    await runs.run(await runs.request(campaign_id, with_blog=False), campaign_id, {"x": "success"})
    await pg.change(Campaign, campaign_id, blog_html=NEW_BLOG)
    await runs.run(await runs.request(campaign_id), campaign_id, {"x": "success"})
    row = await pg.article_of(campaign_id)
    assert (row.status.value, row.html) == ("published", NEW_BLOG)


# ── A text save never overwrites text saved elsewhere ─────────────────────────


async def test_the_text_version_changes_with_the_text_and_nothing_else(pg):
    article = await write(pg)
    url = f"/articles/{article['id']}"
    version = article["text_version"]
    same = [
        (await pg.http.get(url)).json(),
        (await pg.http.put(f"{url}/schedule", json={"scheduled_at": ahead(days=1).isoformat()})).json(),
        (await pg.http.delete(f"{url}/schedule")).json(),
        (await pg.http.post(f"{url}/publish")).json(),
        (await pg.http.patch(url, json={"status": "hidden", "slug": "another-address"})).json(),
    ]
    assert {answer["text_version"] for answer in same} == {version}
    seen = {version}
    for change in (
        {"title": "T"}, {"html": "<p>B</p>"}, {"excerpt": "E"}, {"meta_description": "M"}, {"tags": ["a", "b"]},
        {"category": "C"}, {"author": "A"}, {"featured_image_alt": "Alt"},
    ):
        answer = (await pg.http.patch(url, json=change)).json()
        assert answer["text_version"] == (await pg.http.get(url)).json()["text_version"]
        seen.add(answer["text_version"])
    assert len(seen) == 9
    await pg.change(Article, uuid.UUID(article["id"]), featured_image_url="https://cdn.example.com/a.png")
    assert (await pg.http.get(url)).json()["text_version"] not in seen


async def test_a_save_over_text_it_does_not_know_is_refused(pg):
    article = await write(pg)
    url, article_id = f"/articles/{article['id']}", uuid.UUID(article["id"])
    first = article["text_version"]
    other = (await pg.http.patch(url, json={"html": "<p>From elsewhere.</p>", "base_text_version": first})).json()

    refused = await pg.http.patch(url, json={
        "html": "<p>Mine.</p>", "slug": "mine", "status": "published", "base_text_version": first,
    })
    assert (refused.status_code, code(refused)) == (409, "ARTICLE_CHANGED_ELSEWHERE")
    assert refused.json()["detail"]["error"]["message"] == "This article was changed somewhere else."
    assert (await pg.http.get(url)).json() == other
    alt = await pg.http.patch(url, json={"featured_image_alt": "Mine", "base_text_version": first})
    assert (alt.status_code, code(alt)) == (409, "ARTICLE_CHANGED_ELSEWHERE")

    # What is stored already, or no text at all, is no conflict. Nor is a save that says nothing.
    same = await pg.http.patch(url, json={"html": "<p>From elsewhere.</p>", "base_text_version": first})
    assert (same.status_code, same.json()["text_version"]) == (200, other["text_version"])
    assert (await pg.http.patch(url, json={"slug": "mine", "base_text_version": first})).status_code == 200
    assert (await pg.http.patch(url, json={"title": "Mine"})).status_code == 200

    # Keeping one's own text after the refusal: the other text is in the history.
    known = (await pg.http.get(url)).json()["text_version"]
    assert (await pg.http.patch(url, json={"html": "<p>Mine.</p>", "base_text_version": known})).status_code == 200
    assert "<p>From elsewhere.</p>" in [r.html for r in await pg.revisions(article_id)]


async def test_keeping_ones_own_text_right_after_a_refusal_keeps_the_other_text(pg):
    article = await write(pg)
    url = f"/articles/{article['id']}"
    first = article["text_version"]
    theirs = (await pg.http.patch(url, json={"html": "<p>Theirs.</p>", "base_text_version": first})).json()
    assert (await pg.http.patch(url, json={"html": "<p>Mine.</p>", "base_text_version": first})).status_code == 409
    mine = await pg.http.patch(url, json={"html": "<p>Mine.</p>", "base_text_version": theirs["text_version"]})
    assert mine.status_code == 200
    history = [(r.html, r.source) for r in await pg.revisions(uuid.UUID(article["id"]))]
    assert history == [("<p>Some text.</p>", "initial"), ("<p>Theirs.</p>", "edit"), ("<p>Mine.</p>", "edit")]


async def test_a_restart_during_typing_starts_a_new_revision(pg):
    answer = await write(pg)
    url = f"/articles/{answer['id']}"
    for text in ("<p>Before</p>", "<p>After</p>"):
        answer = (await pg.http.patch(url, json={"html": text, "base_text_version": answer["text_version"]})).json()
        article_rows._open_revisions.clear()
    assert [r.html for r in await pg.revisions(uuid.UUID(answer["id"]))] == [
        "<p>Some text.</p>", "<p>Before</p>", "<p>After</p>",
    ]


async def test_the_server_remembers_a_limited_number_of_typing_sessions(pg, monkeypatch):
    monkeypatch.setattr(article_rows, "_open_revisions", {})
    monkeypatch.setattr(article_rows, "_MAX_OPEN_REVISIONS", 1)
    first, second = await write(pg), await write(pg)
    for made in (first, second):
        body = {"html": "<p>New</p>", "base_text_version": made["text_version"]}
        assert (await pg.http.patch(f"/articles/{made['id']}", json=body)).status_code == 200
    assert list(article_rows._open_revisions) == [uuid.UUID(second["id"])]


async def test_a_typing_session_stays_one_revision(pg):
    answer = await write(pg)
    url = f"/articles/{answer['id']}"
    for text in ("<p>O</p>", "<p>On</p>", "<p>One</p>"):
        saved = await pg.http.patch(url, json={"html": text, "base_text_version": answer["text_version"]})
        assert saved.status_code == 200
        answer = saved.json()
    assert [r.html for r in await pg.revisions(uuid.UUID(answer["id"]))] == ["<p>Some text.</p>", "<p>One</p>"]


@pytest.mark.parametrize("way", ["no_base", "write_token"])
async def test_an_edit_from_elsewhere_and_the_editors_never_share_a_revision(pg, way):
    article = await write(pg)
    url, article_id = f"/articles/{article['id']}", uuid.UUID(article["id"])

    async def in_the_editor(html):
        base = (await pg.http.get(url)).json()["text_version"]
        assert (await pg.http.patch(url, json={"html": html, "base_text_version": base})).status_code == 200

    async def elsewhere(html):
        if way == "no_base":  # as the agents' tool sends it
            answer = await pg.http.patch(url, json={"html": html})
        else:
            answer = await pg.http.put(
                f"/public/v1/authored/articles/{article_id}", json={"title": "T", "content": html, "format": "html"}
            )
            assert "text_version" not in answer.json()
        assert answer.status_code == 200, answer.text

    await in_the_editor("<p>1</p>")
    await elsewhere("<p>2</p>")
    await elsewhere("<p>3</p>")
    await in_the_editor("<p>4</p>")
    await in_the_editor("<p>5</p>")
    assert [r.html for r in await pg.revisions(article_id)] == [
        "<p>Some text.</p>", "<p>1</p>", "<p>2</p>", "<p>3</p>", "<p>5</p>",
    ]


async def test_a_stored_text_that_the_history_misses_is_kept_first(pg):
    article = await write(pg)
    article_id = uuid.UUID(article["id"])
    await pg.change(Article, article_id, html="<p>Not in the history.</p>")
    url = f"/articles/{article_id}"
    base = (await pg.http.get(url)).json()["text_version"]
    assert (await pg.http.patch(url, json={"html": "<p>New</p>", "base_text_version": base})).status_code == 200
    rows = await pg.revisions(article_id)
    assert [(r.revision_number, r.html) for r in rows] == [
        (1, "<p>Some text.</p>"), (2, "<p>Not in the history.</p>"), (3, "<p>New</p>"),
    ]


@on_postgres
async def test_of_two_saves_at_once_one_is_refused(pg):
    article = await write(pg)
    url, base = f"/articles/{article['id']}", article["text_version"]
    for _ in range(5):
        answers = await asyncio.gather(*(
            pg.http.patch(url, json={"html": f"<p>{uuid.uuid4()}</p>", "base_text_version": base}) for _ in range(2)
        ))
        assert sorted(a.status_code for a in answers) == [200, 409]
        base = next(a.json()["text_version"] for a in answers if a.status_code == 200)


@on_postgres
async def test_a_save_that_waits_for_another_compares_with_what_that_one_stored(pg):
    article = await write(pg)
    article_id = uuid.UUID(article["id"])
    async with pg.sessions() as s:
        row = (await s.execute(sa.select(Article).where(Article.id == article_id).with_for_update())).scalar_one()
        row.html = "<p>Stored meanwhile.</p>"
        await s.flush()
        saving = asyncio.create_task(pg.http.patch(
            f"/articles/{article_id}", json={"html": "<p>Mine.</p>", "base_text_version": article["text_version"]}
        ))
        await asyncio.sleep(0.5)
        assert not saving.done()
        await s.commit()
    answer = await saving
    assert (answer.status_code, code(answer)) == (409, "ARTICLE_CHANGED_ELSEWHERE")
    assert (await pg.get(Article, article_id)).html == "<p>Stored meanwhile.</p>"


async def test_no_blog_is_scheduled_or_published_without_a_blog_in_the_campaign(pg):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    empty = await pg.campaign(blog_html="<p> </p>")
    await pg.change(Campaign, campaign_id, blog_html="<h1></h1>")
    for each in (campaign_id, empty):
        for body in ({"scheduled_at": ahead(days=2).isoformat()}, {}):
            refused = await pg.http.post(f"/campaigns/{each}/publish-headless", json=body)
            assert (refused.status_code, code(refused)) == (400, "NO_CONTENT")
    assert await pg.article_of(empty) is None
    row = await pg.get(Article, article.id)
    assert (row.status.value, row.scheduled_at) == ("hidden", article.scheduled_at)


async def test_only_a_hidden_article_with_a_time_is_waiting(pg):
    waiting, idle, live, none = [await pg.campaign() for _ in range(4)]
    for campaign_id in (waiting, idle, live):
        await schedule_blog(pg, campaign_id, ahead(days=1))
    await pg.change(Article, (await pg.article_of(idle)).id, scheduled_at=None)
    await pg.change(Article, (await pg.article_of(live)).id, status="published")
    row = await pg.article_of(waiting)
    async with pg.sessions() as s:
        found = await waiting_articles_by_campaign(s, [waiting, idle, live, none])
    assert found == {waiting: (waiting, row.id, row.scheduled_at)}


@on_postgres
async def test_two_publishes_that_finish_together_get_two_slugs(pg):
    one, two = await pg.campaign(), await pg.campaign()
    await asyncio.gather(finish_social(pg, one), finish_social(pg, two))
    assert {(await pg.article_of(c)).slug for c in (one, two)} == {"launch-day", "launch-day-2"}


async def test_a_failed_article_does_not_undo_a_finished_publish(pg, monkeypatch):
    async def fails(session, campaign, *, with_blog):
        await session.execute(sa.text("SELECT no_such_column FROM articles"))

    campaign_id = await pg.campaign()
    monkeypatch.setattr("app.services.articles.create_or_update_article_from_campaign", fails)
    await finish_social(pg, campaign_id)
    assert (await pg.get(Campaign, campaign_id)).status.value == "published"


# ── Requests that meet the sweep ──────────────────────────────────────────────


@pytest.fixture
def during_the_sweep(monkeypatch):
    """Send a request while the real sweep holds the article it is publishing; returns the answer."""
    real = publish_articles.set_article_status

    async def run(request):
        reached, go = asyncio.Event(), asyncio.Event()

        async def waits(*args, **kwargs):
            reached.set()
            await go.wait()
            return await real(*args, **kwargs)

        monkeypatch.setattr(publish_articles, "set_article_status", waits)
        sweep = asyncio.create_task(publish_articles.publish_due_articles())
        await asyncio.wait_for(reached.wait(), 10)
        answer = asyncio.create_task(request)
        await asyncio.sleep(0.5)
        assert not answer.done()  # it waits for the row
        go.set()
        assert await sweep == 1
        return await answer

    return run


@on_postgres
@pytest.mark.parametrize("from_campaign", [True, False])
async def test_taking_an_article_down_as_it_goes_out_takes_it_down(pg, during_the_sweep, from_campaign):
    if from_campaign:
        article_id = (await schedule_blog(pg, await pg.campaign(), ahead(days=1))).id
    else:
        article_id = uuid.UUID((await write(pg))["id"])
    await make_due(pg, article_id)
    response = await during_the_sweep(pg.http.delete(f"/public/v1/authored/articles/{article_id}"))
    assert (response.status_code, response.json()["status"]) == (200, "hidden")
    row = await pg.get(Article, article_id)
    assert (row.status.value, row.scheduled_at) == ("hidden", None)


@on_postgres
@pytest.mark.parametrize("way", ["patch", "public", "post"])
async def test_an_edit_as_it_goes_out_is_kept_and_keeps_it_live(pg, during_the_sweep, way):
    article = await schedule_blog(pg, await pg.campaign(), ahead(days=1))
    await make_due(pg, article.id)
    body = {"title": "New", "content": "<p>New</p>", "format": "html"}
    if way == "patch":
        request = pg.http.patch(f"/articles/{article.id}", json={"title": "New", "html": "<p>New</p>"})
    elif way == "public":
        request = pg.http.put(f"/public/v1/authored/articles/{article.id}", json=body)
    else:
        request = pg.http.post("/public/v1/articles", json={**body, "slug": article.slug})
    response = await during_the_sweep(request)
    row = await pg.get(Article, article.id)
    if way == "post":  # it is public by now, which this route never overwrites
        assert (response.status_code, code(response)) == (409, "SLUG_CONFLICT_PUBLISHED")
    else:
        assert response.status_code == 200, response.text
        assert (row.title, row.html) == ("New", "<p>New</p>")
    assert (row.status.value, row.scheduled_at) == ("published", None)


@on_postgres
async def test_cancelling_as_it_goes_out_does_not_pretend(pg, during_the_sweep):
    campaign_id = await pg.campaign()
    article = await schedule_blog(pg, campaign_id, ahead(days=1))
    await make_due(pg, article.id)
    response = await during_the_sweep(pg.http.delete(f"/campaigns/{campaign_id}/publish/schedule"))
    assert (response.status_code, code(response)) == (404, "NOT_FOUND")

    own = uuid.UUID((await write(pg))["id"])
    await make_due(pg, own)
    response = await during_the_sweep(pg.http.delete(f"/articles/{own}/schedule"))
    assert (response.status_code, code(response)) == (409, "ALREADY_PUBLISHED")


# ── What the old release left between the migration and the restart ───────────


class OldTriggers:
    """A scheduler with the Blog triggers of the old release."""

    def __init__(self, **triggers):
        self.jobs = [SimpleNamespace(id="subscription_cleanup", next_run_time=None)]
        self.jobs += [SimpleNamespace(id=i, next_run_time=at) for i, at in triggers.items()]

    def get_jobs(self):
        return list(self.jobs)

    def remove_job(self, job_id):
        self.jobs = [j for j in self.jobs if j.id != job_id]


@pytest.mark.parametrize("pg", ["sqlite"], indirect=True)
async def test_startup_takes_over_what_the_old_release_wrote(pg):
    """On SQLite only: this looks at every article of the database."""
    at, social_at = ahead(days=2), ahead(days=1)
    alone, both = await old_blog_schedule(pg, scheduled_at=naive(at)), await old_blog_schedule(pg)
    going_out, cancelled = await old_blog_schedule(pg), await old_blog_schedule(pg)
    await pg.social_job(both, naive(social_at))
    await pg.change(Campaign, both, scheduled_at=naive(at))
    await pg.add(Job(campaign_id=going_out, job_type="scheduled_publish", status="in_progress"))
    api, live = uuid.UUID((await write(pg))["id"]), uuid.UUID((await write(pg))["id"])
    await pg.change(Article, api, origin="campaign")
    await pg.change(Article, live, status="published", published_at=AT, first_published_at=None)

    scheduler = OldTriggers(**{f"headless_{c}": at for c in (alone, both, going_out, cancelled)}, headless_nonsense=at)
    for _ in range(2):  # a second start changes nothing
        await publish_articles.take_over_from_old_release(scheduler)
        seen = {
            name: ((await pg.article_of(c)).scheduled_at, (await pg.get(Campaign, c)).scheduled_at)
            for name, c in (("alone", alone), ("both", both), ("going_out", going_out), ("cancelled", cancelled))
        }
        assert seen == {
            "alone": (naive(at), None), "both": (naive(at), naive(social_at)),
            "going_out": (naive(at), None), "cancelled": (None, None),
        }
    assert [j.id for j in scheduler.jobs] == ["subscription_cleanup", "headless_nonsense"]
    assert (await pg.get(Article, api)).origin == "api"
    assert (await pg.get(Article, live)).first_published_at == AT


@pytest.mark.parametrize("pg", ["sqlite"], indirect=True)
async def test_startup_goes_on_when_the_old_schedules_can_not_be_read(pg):
    await publish_articles.take_over_from_old_release(None)


# ── The backfill's result ─────────────────────────────────────────────────────


@on_postgres
async def test_a_backfilled_blog_goes_out_when_it_is_due(pg):
    past = naive(ahead(minutes=-1))
    moved = await _backfilled(pg, {"blog_only": {"campaign": "approved", "time": past, "trigger": past}})
    article_at, campaign_at, first_published_at, origin = moved["blog_only"]
    campaign_id = await old_blog_schedule(pg, scheduled_at=campaign_at)
    article = await pg.article_of(campaign_id)
    await pg.change(
        Article, article.id, scheduled_at=article_at, first_published_at=first_published_at, origin=origin,
    )
    async with pg.sessions() as s:
        assert (await s.execute(publish_articles.due_articles_statement(utcnow()))).all() == [(article.id, campaign_id)]
    assert await publish_articles.publish_due_articles() == 1
    assert (await pg.article_of(campaign_id)).status.value == "published"
