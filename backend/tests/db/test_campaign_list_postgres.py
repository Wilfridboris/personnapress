"""GET /campaigns filters on a real Postgres database (opt-in, Story 34-25).

The compile tests in ``tests/test_campaign_list.py`` check the SQL text; these
run it, so jsonb operators, jsonpath, LIKE escapes and NULL handling are
checked by Postgres itself. Set ``TEST_POSTGRES_URL`` to a local database (see
``test_campaign_posts_postgres.py``; only localhost or 127.0.0.1 is accepted),
apply the migrations, and stop the local backend first.

Each test creates its own user and client and removes exactly the rows made
under that client.
"""
import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.repositories.models import (
    Campaign,
    CampaignPost,
    CampaignStatus,
    Client,
    Job,
    Platform,
    PlatformConnection,
    User,
    utcnow,
)
from app.services import campaign_list
from tests.db.test_campaign_posts_postgres import TEST_POSTGRES_URL, _require_local, needs_postgres

NOW = datetime(2026, 6, 20, 12, 0)
JUNE = (datetime(2026, 6, 1), datetime(2026, 7, 1))


@pytest_asyncio.fixture
async def pg():
    engine = create_async_engine(_require_local(TEST_POSTGRES_URL), poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"list-test-{uuid.uuid4()}@example.com")
    client = Client(user_id=user.id, name="List test")
    user_id, client_id = user.id, client.id

    async def campaign(status="pending_approval", **fields):
        row = Campaign(client_id=client_id, brain_dump=fields.pop("brain_dump", "notes"),
                       status=CampaignStatus(status), **fields)
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def post(campaign_id, platform, post_format="feed", status="pending", **fields):
        values = {
            "id": uuid.uuid4(), "campaign_id": campaign_id, "client_id": client_id, "platform": platform,
            "post_format": post_format, "status": status, "content": {}, "meta": {}, "media_refs": [],
            "created_at": utcnow(), "updated_at": utcnow(), **fields,
        }
        async with sessions() as s:
            await s.execute(sa.insert(CampaignPost).values(**values))
            await s.commit()

    async def job(campaign_id, job_type, status, **fields):
        async with sessions() as s:
            s.add(Job(campaign_id=campaign_id, client_id=client_id, job_type=job_type, status=status, **fields))
            await s.commit()

    async def connect(platform):
        async with sessions() as s:
            s.add(PlatformConnection(client_id=client_id, platform=Platform(platform), encrypted_credentials="x"))
            await s.commit()

    async def ids(**filters):
        conditions = campaign_list.list_filter_conditions(now=NOW, **filters)
        async with sessions() as s:
            result = await s.execute(sa.select(Campaign.id).where(Campaign.client_id == client_id, *conditions))
            return set(result.scalars().all())

    try:
        async with sessions() as s:
            s.add(user)
            await s.flush()
            s.add(client)
            await s.commit()
        yield SimpleNamespace(campaign=campaign, post=post, job=job, connect=connect, ids=ids)
    finally:
        try:
            async with sessions() as s:
                owned = sa.select(Campaign.id).where(Campaign.client_id == client_id)
                await s.execute(sa.delete(Job).where(Job.campaign_id.in_(owned)))
                await s.execute(sa.delete(CampaignPost).where(CampaignPost.client_id == client_id))
                await s.execute(sa.delete(PlatformConnection).where(PlatformConnection.client_id == client_id))
                await s.execute(sa.delete(Campaign).where(Campaign.client_id == client_id))
                await s.execute(sa.delete(Client).where(Client.id == client_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


@needs_postgres
async def test_needs_review_keeps_a_clip_campaign_without_jobs_and_drops_one_being_written(pg):
    clip = await pg.campaign(origin={"type": "clip", "title": "Launch clip"})
    writing = await pg.campaign()
    await pg.job(writing, "generation", "in_progress")
    copying = await pg.campaign(origin={"type": "clip", "title": "Other clip"})
    await pg.job(copying, "clip_copy_generation", "pending", created_at=NOW - timedelta(minutes=2))
    assert await pg.ids(status="needs_review") == {clip}
    assert await pg.ids(status="writing") == {writing, copying}


@needs_postgres
async def test_writing_campaigns_are_left_out_of_every_other_status(pg):
    approved = await pg.campaign("approved")
    rewriting = await pg.campaign("approved")
    await pg.job(rewriting, "generation", "pending")
    assert await pg.ids(status="approved") == {approved}


@needs_postgres
async def test_platform_reads_posts_results_and_the_scheduled_run(pg):
    on_x = await pg.campaign()
    await pg.post(on_x, "x")
    sent = await pg.campaign("published")
    await pg.job(sent, "publish", "complete", error_details=json.dumps({"linkedin": "success"}), completed_at=NOW)
    plain_text = await pg.campaign("failed")
    await pg.job(plain_text, "publish", "failed", error_details="Token expired", completed_at=NOW)
    named = await pg.campaign("approved", scheduled_at=NOW + timedelta(days=1))
    await pg.job(named, "scheduled_publish", "scheduled", result={"scheduled_platforms": ["wordpress"]})
    every = await pg.campaign("approved", scheduled_at=NOW + timedelta(days=2))
    await pg.job(every, "scheduled_publish", "scheduled", result={"scheduled_platforms": []})
    past = await pg.campaign("approved", scheduled_at=NOW - timedelta(days=1))
    await pg.job(past, "scheduled_publish", "scheduled", result={"scheduled_platforms": ["wordpress"]})
    await pg.connect("wordpress")

    assert await pg.ids(platform="x") == {on_x}
    assert await pg.ids(platform="linkedin") == {sent}
    assert await pg.ids(platform="wordpress") == {named, every}
    # A key-like name inside a value is not a platform the job tried.
    assert await pg.ids(platform="threads") == set()


@needs_postgres
async def test_post_format_uses_the_active_row_and_legacy_results(pg):
    switched = await pg.campaign("published")
    await pg.post(switched, "x", "feed", "published", published_at=NOW)
    await pg.post(switched, "x", "thread", "pending")
    legacy = await pg.campaign("published")
    await pg.job(legacy, "publish", "complete", error_details=json.dumps({"x": "success"}), completed_at=NOW)
    blog_only = await pg.campaign("published")
    await pg.job(blog_only, "publish", "complete", error_details=json.dumps({"wordpress": "success"}),
                 completed_at=NOW)

    # A plain X Post has no row, next to a Reel that has one.
    mixed = await pg.campaign("partially_published")
    await pg.post(mixed, "instagram", "reel", "published", published_at=NOW)
    await pg.job(mixed, "publish", "failed", error_details=json.dumps({"instagram": "success", "x": "over_limit"}),
                 completed_at=NOW)
    # Nothing to list: the Reel has a row, X was left out or removed.
    reel = await pg.campaign("partially_published", excluded_platforms=["x"])
    await pg.post(reel, "instagram", "reel", "published", published_at=NOW)
    await pg.job(reel, "publish", "failed", completed_at=NOW, error_details=json.dumps(
        {"instagram": "success", "x": "over_limit", "threads": "skipped", "general": "no"}))
    removed_later = await pg.campaign("published", excluded_platforms=["x"])
    await pg.job(removed_later, "publish", "complete", error_details=json.dumps({"x": "success"}), completed_at=NOW)

    assert await pg.ids(post_format="feed") == {switched, legacy, mixed, removed_later}
    assert await pg.ids(post_format="reel") == {mixed, reel}
    assert await pg.ids(post_format="thread") == set()


@needs_postgres
async def test_search_is_literal_and_reads_only_text(pg):
    sale = await pg.campaign(brain_dump="50%_off sale")
    near = await pg.campaign(brain_dump="50 percent off")
    article = await pg.campaign(blog_html="<h1>Spring</h1><p>Garden tips</p>")
    clip = await pg.campaign(origin={"type": "clip", "title": "Studio tour"})
    posted = await pg.campaign()
    await pg.post(posted, "linkedin", content={"caption_text": "Hello team", "slides": [{"text": "Ladder"}]})

    assert await pg.ids(q="50%_off") == {sale}
    assert await pg.ids(q="%") == {sale}
    assert await pg.ids(q="_") == {sale}
    assert await pg.ids(q="50") == {sale, near}
    assert await pg.ids(q="garden") == {article}
    assert await pg.ids(q="h1") == set()
    assert await pg.ids(q="studio tour") == {clip}
    assert await pg.ids(q="ladder") == {posted}
    assert await pg.ids(q="hello") == {posted}
    # Keys and JSON punctuation are not searched.
    assert await pg.ids(q="caption") == set()
    assert await pg.ids(q='"text"') == set()


@needs_postgres
async def test_date_range_uses_published_rows_live_schedules_and_the_job_fallback(pg):
    start, end = JUNE
    posted = await pg.campaign("published")
    await pg.post(posted, "x", status="published", published_at=datetime(2026, 6, 3))
    failed_old_time = await pg.campaign("failed")
    await pg.post(failed_old_time, "x", status="failed", published_at=datetime(2026, 6, 4))
    upcoming = await pg.campaign("approved", scheduled_at=datetime(2026, 6, 25))
    missed = await pg.campaign("approved", scheduled_at=datetime(2026, 6, 10))
    blog_only = await pg.campaign("published")
    await pg.job(blog_only, "publish", "complete", error_details=json.dumps({"wordpress": "success"}),
                 completed_at=datetime(2026, 6, 12))
    may_post = await pg.campaign("published")
    await pg.post(may_post, "x", status="published", published_at=datetime(2026, 5, 30))
    await pg.job(may_post, "publish", "complete", error_details=json.dumps({"x": "success"}),
                 completed_at=datetime(2026, 6, 2))

    assert await pg.ids(start=start, end=end) == {posted, upcoming, blog_only}
