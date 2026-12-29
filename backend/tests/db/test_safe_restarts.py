"""What a restart leaves behind, on a real database (Story 36-4).

SQLite always, and Postgres when ``TEST_POSTGRES_URL`` is set (a local database
with the migrations applied, see ``test_campaign_posts_postgres.py``). Row locks
and the enums need Postgres. Each test has its own user and Client, the sweeps
see only those, and exactly their rows are removed.
"""
import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.dependencies import get_current_user
from app.core.exceptions import PlatformError
from app.core.security import encrypt_credential
from app.db.connection import get_session
from app.db.repositories.clients import delete_client_rows
from app.db.repositories.jobs import get_due_runs
from app.db.repositories.models import (
    Article,
    Campaign,
    CampaignPost,
    CampaignStatus,
    Client,
    Job,
    PlatformConnection,
    Roadmap,
    RoadmapStatus,
    SourceRecording,
    Subscription,
    User,
    utcnow,
)
from app.services import campaign_schedule, publishing
from app.services.image import IMAGE_FAILED_MESSAGE
from app.services.publish_results import is_failed_result, not_connected_message, publish_result_message
from app.workers import (
    cut_off_jobs,
    publish,
    publish_articles,
    publish_catchup,
    publish_continuation,
    publish_retry,
    running_publishes,
)
from tests.db.account_seed import _postgres_engine
from tests.db.test_article_schedule_postgres import _sqlite_engine, on_postgres
from tests.db.test_campaign_posts_postgres import needs_postgres
from tests.mcp.real_app import router

HOUR = timedelta(hours=1)
REAL_START = cut_off_jobs.STARTED_AT
TOO_LATE = (
    "This post could not go out at its time and is now more than 24 hours late, so it was not sent. "
    "Retry to post it now."
)


@pytest_asyncio.fixture(params=["sqlite", pytest.param("postgres", marks=needs_postgres)])
async def pg(request, monkeypatch, tmp_path):
    engine = _postgres_engine() if request.param == "postgres" else await _sqlite_engine(tmp_path / "restart.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    user = User(email=f"restart-{uuid.uuid4()}@example.com")
    brand = Client(user_id=user.id, name="Restart test")
    user_id, client_id = user.id, brand.id
    now = utcnow()

    @asynccontextmanager
    async def _context():
        async with sessions() as s:
            yield s

    for module in (cut_off_jobs, publish_catchup, publish_articles):
        monkeypatch.setattr(module, "async_session_factory", sessions)
    for module in (publish, publish_retry):
        monkeypatch.setattr(module, "get_session_context", _context)
    monkeypatch.setattr(publish_articles, "_failed", {})
    # No trigger is left. The module is the stand-in of tests/conftest.py.
    monkeypatch.setattr(
        sys.modules["app.scheduler.scheduler"], "scheduler", MagicMock(get_job=MagicMock(return_value=None)))

    # This process started now, and the sweeps see only the rows of this test.
    monkeypatch.setattr(cut_off_jobs, "STARTED_AT", now)
    mine = sa.select(Campaign.id).where(Campaign.client_id == client_id)
    jobs, plans, articles = (
        cut_off_jobs._left_over_jobs, cut_off_jobs._left_over_roadmaps, publish_articles.due_articles_statement
    )
    monkeypatch.setattr(cut_off_jobs, "_left_over_jobs", lambda: (
        *jobs(), sa.or_(Job.client_id == client_id, Job.user_id == user_id, Job.campaign_id.in_(mine))))
    monkeypatch.setattr(cut_off_jobs, "_left_over_roadmaps", lambda: (*plans(), Roadmap.client_id == client_id))
    monkeypatch.setattr(
        publish_articles, "due_articles_statement", lambda *args: articles(*args).where(Article.client_id == client_id))

    async def _due(db, cutoff, limit, skip):
        own = set((await db.execute(mine)).scalars())
        return [run for run in await get_due_runs(db, cutoff, limit, skip) if run[1] in own]

    monkeypatch.setattr(publish_catchup, "get_due_runs", _due)
    monkeypatch.setattr(publish_catchup, "_margin", timedelta(0))
    reports = []
    for module in (publish_catchup, cut_off_jobs):
        monkeypatch.setattr(module, "sentry_sdk", MagicMock(capture_message=lambda text, level: reports.append(text)))

    async def add(row):
        async with sessions() as s:
            s.add(row)
            await s.commit()
        return row.id

    async def campaign(**fields):
        return await add(Campaign(client_id=client_id, **{"brain_dump": "notes", **fields}))

    async def job(job_type, status="in_progress", age=HOUR, **fields):
        """A job of the former process, unless ``age`` is negative."""
        if status == "in_progress":
            fields.setdefault("started_at", now - age)
        if job_type == "generation":
            fields.setdefault("result", {"counted": True})
        return await add(Job(job_type=job_type, status=status, created_at=now - age, **fields))

    async def get(model, row_id):
        async with sessions() as s:
            return (await s.execute(sa.select(model).where(model.id == row_id))).scalar_one_or_none()

    async def used():
        async with sessions() as s:
            sub = (await s.execute(sa.select(Subscription).where(Subscription.user_id == user_id))).scalar_one()
        return sub.campaigns_used, sub.roadmaps_used

    async def change(model, row_id, **values):
        async with sessions() as s:
            await s.execute(sa.update(model).where(model.id == row_id).values(**values))
            await s.commit()

    async def scheduled(at, *, campaign_at="same", **fields):
        """An approved Campaign whose social posts wait for ``at``."""
        made = await campaign(
            status=CampaignStatus.approved, x_post="Hello",
            scheduled_at=at if campaign_at == "same" else campaign_at, **fields,
        )
        return made, await job(
            "scheduled_publish", "scheduled", campaign_id=made, client_id=client_id, scheduled_at=at,
            result={"scheduled_platforms": ["x"]},
        )

    try:
        async with sessions() as s:
            s.add(user)
            await s.flush()
            s.add(brand)
            subscription = Subscription(
                user_id=user_id, plan_tier="growth", status="active", campaigns_used=3, roadmaps_used=2,
                billing_cycle_start=now - timedelta(days=10), billing_cycle_end=now + timedelta(days=20),
            )
            s.add(subscription)
            await s.commit()
        yield SimpleNamespace(
            sessions=sessions, client_id=client_id, user_id=user_id, now=now, add=add, campaign=campaign, job=job,
            get=get, used=used, change=change, scheduled=scheduled, subscription_id=subscription.id, reports=reports,
        )
    finally:
        try:
            async with sessions() as s:
                await delete_client_rows(s, [client_id])
                for model in (Job, Subscription):
                    await s.execute(sa.delete(model).where(model.user_id == user_id))
                await s.execute(sa.delete(User).where(User.id == user_id))
                await s.commit()
        finally:
            await engine.dispose()


def outcome(job):
    return job.status, job.error_details, job.completed_at is not None


# ── Writing ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["blog_full", "social_only"])
@pytest.mark.parametrize("status", ["pending", "in_progress"])
async def test_writing_cut_off_before_the_text_fails_and_gives_the_campaign_back(pg, kind, status):
    # Not all of its text.
    text = {"blog_html": "<p>Only the blog</p>"} if kind == "blog_full" else {"x_post": "Only one post"}
    job_id = await pg.job("generation", status, campaign_id=await pg.campaign(campaign_type=kind, **text))
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert outcome(await pg.get(Job, job_id)) == (
        "failed", "Writing stopped because PersonPress restarted. Start it again.", True)
    assert await pg.used() == (2, 2)
    assert (await pg.get(Job, job_id)).result == {"counted": False}
    # The next sweep finds nothing, so it is given back once.
    assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert await pg.used() == (2, 2)


@pytest.mark.parametrize("skip_image", [False, True])
@pytest.mark.parametrize("text", [
    {"blog_html": "<h1>Title</h1>", "x_post": "A post", "linkedin_post": "A post"},
    {"campaign_type": "social_only", "x_post": "A post", "linkedin_post": "A post"},
    {"status": CampaignStatus.approved, "blog_html": "<h1>Title</h1>"},
    {"result": {"counted": True, "text_written": True}},
], ids=["blog", "social", "approved", "emptied by a person"])
async def test_writing_cut_off_at_the_image_is_complete(pg, text, skip_image):
    done = {key: text[key] for key in text if key == "result"}
    text = {key: text[key] for key in text if key != "result"}
    job_id = await pg.job("generation", campaign_id=await pg.campaign(skip_image=skip_image, **text), **done)
    await cut_off_jobs.close_cut_off_jobs()
    assert IMAGE_FAILED_MESSAGE == "Image generation failed: blog and social posts are complete."
    assert outcome(await pg.get(Job, job_id)) == ("complete", None if skip_image else IMAGE_FAILED_MESSAGE, True)
    assert await pg.used() == (3, 2)


async def test_what_is_given_back_never_goes_below_zero_and_only_in_the_same_period(pg):
    await pg.change(Subscription, pg.subscription_id, campaigns_used=1)
    for _ in range(2):
        await pg.job("generation", campaign_id=await pg.campaign())
    assert await cut_off_jobs.close_cut_off_jobs() == 2
    assert (await pg.used())[0] == 0
    # Counted in the period before this one, whose count has started again since.
    await pg.change(Subscription, pg.subscription_id, campaigns_used=5)
    await pg.job("generation", campaign_id=await pg.campaign(), age=timedelta(days=11))
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert (await pg.used())[0] == 5


@pytest.mark.parametrize("result", [None, {"counted": False}], ids=["a new voice, or an old job", "given back"])
async def test_what_was_not_counted_is_not_given_back(pg, result):
    job_id = await pg.job("generation", campaign_id=await pg.campaign(), result=result)
    await cut_off_jobs.close_cut_off_jobs()
    assert (await pg.get(Job, job_id)).status == "failed"
    assert await pg.used() == (3, 2)


async def test_a_job_is_closed_only_together_with_what_is_given_back(pg, monkeypatch):
    job_id = await pg.job("generation", campaign_id=await pg.campaign())
    with monkeypatch.context() as broken:
        broken.setattr(cut_off_jobs, "give_back_campaign", AsyncMock(side_effect=RuntimeError("connection lost")))
        assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert (await pg.get(Job, job_id)).status == "in_progress"
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert await pg.used() == (2, 2)


@on_postgres
async def test_a_campaign_counted_at_the_same_moment_is_not_lost(pg):
    await pg.job("generation", campaign_id=await pg.campaign())
    async with pg.sessions() as other:
        sub = (await other.execute(
            sa.select(Subscription).where(Subscription.user_id == pg.user_id).with_for_update())).scalar_one()
        sweep = asyncio.create_task(cut_off_jobs.close_cut_off_jobs())
        await asyncio.sleep(0.5)
        sub.campaigns_used = 4
        await other.commit()
    assert await sweep == 1
    assert (await pg.used())[0] == 3


# ── Plan my week ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [RoadmapStatus.pending, RoadmapStatus.generating])
async def test_a_cut_off_week_plan_fails_and_is_given_back(pg, status):
    before = pg.now - HOUR
    plan = await pg.add(Roadmap(
        user_id=pg.user_id, client_id=pg.client_id, brain_dump="week", status=status, created_at=before, updated_at=before,
    ))
    done = await pg.campaign(roadmap_id=plan, x_post="Written already")
    written = await pg.job("generate", campaign_id=await pg.campaign(
        roadmap_id=plan, blog_html="<h1>Blog</h1>", x_post="A post", linkedin_post="A post"))
    empty = await pg.campaign(roadmap_id=plan)
    empty_job = await pg.job("generate", campaign_id=empty)
    await cut_off_jobs.close_cut_off_jobs()
    row = await pg.get(Roadmap, plan)
    assert (row.status, row.error_message) == (
        RoadmapStatus.failed, "Planning your week stopped because PersonPress restarted. Start it again.")
    assert (await pg.get(Campaign, done)).x_post == "Written already"
    assert outcome(await pg.get(Job, written)) == ("complete", None, True)
    # Nobody could remove this one: the posts of a plan that failed are fixed.
    assert await pg.get(Campaign, empty) is None and await pg.get(Job, empty_job) is None
    assert await pg.used() == (3, 1)


async def _plan(pg, texts, **config):
    before = pg.now - HOUR
    await pg.change(Client, pg.client_id, roadmap_config=config, updated_at=before - HOUR)
    plan = await pg.add(Roadmap(
        user_id=pg.user_id, client_id=pg.client_id, brain_dump="week", status=RoadmapStatus.generating,
        created_at=before, updated_at=before,
    ))
    for text in texts:
        await pg.campaign(roadmap_id=plan, **text)
    return plan


BLOG = {"blog_html": "<h1>Blog</h1>", "x_post": "A post", "linkedin_post": "A post"}


async def test_a_week_plan_cut_off_at_its_images_is_ready(pg):
    texts = [BLOG, {"x_post": "X"}, {"linkedin_post": "L"}, {"instagram_caption": "I"}, {"facebook_post": "F"}]
    plan = await _plan(pg, texts, twitter_count=1, linkedin_count=1, instagram_count=1, facebook_count=1)
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    row = await pg.get(Roadmap, plan)
    assert (row.status, row.error_message) == (RoadmapStatus.ready, None)
    assert await pg.used() == (3, 2)


@pytest.mark.parametrize("missing", ["a post", "the blog", "its settings"])
async def test_a_week_plan_that_may_lack_a_post_fails(pg, missing):
    texts = [BLOG, {"x_post": "X"}, {"x_post": "X"}]
    plan = await _plan(pg, texts[1:] if missing == "the blog" else texts, twitter_count=3 if missing == "a post" else 2)
    if missing == "its settings":  # changed since, so nobody knows what this one was to have
        await pg.change(Client, pg.client_id, updated_at=pg.now)
    await cut_off_jobs.close_cut_off_jobs()
    assert (await pg.get(Roadmap, plan)).status == RoadmapStatus.failed
    assert await pg.used() == (3, 1)


async def test_an_empty_post_somebody_worked_on_stays(pg):
    plan = await _plan(pg, [{"x_post": "X"}], twitter_count=2)
    used = await pg.campaign(roadmap_id=plan)
    await pg.add(CampaignPost(campaign_id=used, client_id=pg.client_id, platform="instagram", post_format="feed"))
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert await pg.get(Campaign, used) is not None


async def test_a_week_plan_of_the_period_before_is_not_given_back(pg):
    before = pg.now - timedelta(days=11)
    await pg.add(Roadmap(user_id=pg.user_id, client_id=pg.client_id, brain_dump="week",
                         status=RoadmapStatus.generating, created_at=before, updated_at=before))
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert await pg.used() == (3, 2)


async def test_a_week_plan_of_this_process_goes_on(pg):
    plan = await pg.add(Roadmap(
        user_id=pg.user_id, client_id=pg.client_id, brain_dump="week", status=RoadmapStatus.generating,
        created_at=pg.now - HOUR, updated_at=pg.now + timedelta(seconds=1),
    ))
    assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert (await pg.get(Roadmap, plan)).status == RoadmapStatus.generating


# ── The other work ───────────────────────────────────────────────────────────


async def test_a_cut_off_github_publish_asks_to_look_at_the_repository(pg):
    job_id = await pg.job("github_publish", campaign_id=await pg.campaign(blog_html="<p>x</p>"))
    await cut_off_jobs.close_cut_off_jobs()
    status, details, ended = outcome(await pg.get(Job, job_id))
    assert (status, ended) == ("failed", True)
    assert json.loads(details) == {
        "platform": "github_pages",
        "message": "Publishing to GitHub stopped because PersonPress restarted. "
                   "Check your repository first, then publish again.",
    }


@pytest.mark.parametrize("kind", [
    "ingestion", "questionnaire", "transcription", "format_generation", "metrics_poll", "clip_copy_generation",
])
async def test_other_work_fails_with_its_reason(pg, kind):
    assert kind in cut_off_jobs._CLOSERS
    job_id = await pg.job(kind, client_id=pg.client_id)
    await cut_off_jobs.close_cut_off_jobs()
    status, details, ended = outcome(await pg.get(Job, job_id))
    assert (status, ended) == ("failed", True) and "stopped because PersonPress restarted" in details
    assert await pg.used() == (3, 2)


async def test_a_cut_off_scan_lets_a_new_one_start(pg, monkeypatch):
    clients = router("clients")
    monkeypatch.setattr(clients, "ingest_worker", AsyncMock())

    async def _session():
        async with pg.sessions() as s:
            yield s

    app = FastAPI()
    app.include_router(clients.router)
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(pg.user_id)}
    dead = await pg.job("ingestion", client_id=pg.client_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = f"/clients/{pg.client_id}/ingest"
        assert (await http.post(path)).json() == {"job_id": str(dead)}
        await cut_off_jobs.close_cut_off_jobs()
        scan = await http.post(path)
    assert scan.status_code == 202 and scan.json()["job_id"] != str(dead)


async def test_a_cut_off_transcription_frees_its_recording(pg):
    recording = await pg.add(SourceRecording(
        client_id=pg.client_id, user_id=pg.user_id, file_name="talk.mp4", byte_size=1, duration_seconds=60, width=1,
        height=1, container="mp4", has_audio=True, fingerprint="f", status="transcribing",
        updated_at=pg.now - HOUR,
    ))
    result = {"recording_id": str(recording)}
    job_id = await pg.job(cut_off_jobs.RECORDING_JOB_TYPE, client_id=pg.client_id, result=result)
    orphan = await pg.job(
        cut_off_jobs.RECORDING_JOB_TYPE, client_id=pg.client_id, result={"recording_id": str(uuid.uuid4())})
    await cut_off_jobs.close_cut_off_jobs()
    assert [(await pg.get(Job, i)).status for i in (job_id, orphan)] == ["failed", "failed"]
    row = await pg.get(SourceRecording, recording)
    assert (row.status, row.failure_reason) == ("transcription_failed", "interrupted")


async def test_cut_off_clip_suggestions_can_be_tried_again(pg):
    job_id = await pg.job(
        cut_off_jobs.SUGGESTION_JOB_TYPE, client_id=pg.client_id, result={"recording_id": "r", "windows": [1, 2]})
    await cut_off_jobs.close_cut_off_jobs()
    job = await pg.get(Job, job_id)
    assert outcome(job) == ("failed", "interrupted", True)
    assert job.result == {"recording_id": "r", "windows": [1, 2], "failure_code": "interrupted"}


# ── What it leaves alone, and what goes wrong ────────────────────────────────


async def test_work_of_this_process_stays_open(pg):
    """Also a job made before the start that this process has begun."""
    later = timedelta(seconds=-1)
    ids = [
        await pg.job("ingestion", client_id=pg.client_id, age=later),
        await pg.job("questionnaire", "pending", client_id=pg.client_id, age=later),
        await pg.job("generation", campaign_id=await pg.campaign(), started_at=pg.now + timedelta(seconds=1)),
    ]
    assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert [(await pg.get(Job, i)).status for i in ids] == ["in_progress", "pending", "in_progress"]


async def test_the_real_start_leaves_a_job_made_now_open(pg, monkeypatch):
    monkeypatch.setattr(cut_off_jobs, "STARTED_AT", REAL_START)
    job_id = await pg.add(Job(job_type="ingestion", status="pending", client_id=pg.client_id))
    assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert (await pg.get(Job, job_id)).status == "pending"


async def test_a_sweep_that_is_stopped_leaves_the_rest_for_the_next_process(pg, monkeypatch):
    ids = [await pg.job("ingestion", client_id=pg.client_id, age=n * HOUR) for n in (3, 2)]
    real = cut_off_jobs._close_job

    async def _close(*args):
        done = await real(*args)
        await _stop()
        return done

    monkeypatch.setattr(cut_off_jobs, "_close_job", _close)
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert [(await pg.get(Job, i)).status for i in ids] == ["failed", "in_progress"]


@pytest.mark.parametrize("kind", ["publish", "scheduled_publish", "media_import", "image_upload", "something_new"])
async def test_jobs_with_a_recovery_of_their_own_are_not_touched(pg, kind):
    job_id = await pg.job(kind, client_id=pg.client_id)
    done = await pg.job("ingestion", "complete", client_id=pg.client_id)
    assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert (await pg.get(Job, job_id)).status == "in_progress"
    assert (await pg.get(Job, done)).status == "complete"


async def test_a_database_that_is_down_at_the_start_is_only_logged(pg, monkeypatch, caplog):
    job_id = await pg.job("ingestion", client_id=pg.client_id)
    with monkeypatch.context() as down:
        down.setattr(cut_off_jobs, "async_session_factory", MagicMock(side_effect=OSError("no database")))
        assert await cut_off_jobs.close_cut_off_jobs() == 0
    assert "could not read the open jobs" in caplog.text
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert (await pg.get(Job, job_id)).status == "failed"


async def test_one_bad_row_does_not_stop_the_others(pg, monkeypatch):
    async def _broken(db, job):
        job.status = "failed"
        raise RuntimeError("bad row")

    monkeypatch.setitem(cut_off_jobs._CLOSERS, "ingestion", _broken)
    bad = await pg.job("ingestion", client_id=pg.client_id, age=2 * HOUR)
    good = await pg.job("transcription", client_id=pg.client_id)
    assert await cut_off_jobs.close_cut_off_jobs() == 1
    assert (await pg.get(Job, bad)).status == "in_progress"
    assert (await pg.get(Job, good)).status == "failed"


@on_postgres
async def test_a_job_that_ends_while_the_sweep_waits_for_it_keeps_its_end(pg):
    job_id = await pg.job("generation", campaign_id=await pg.campaign())
    async with pg.sessions() as other:
        row = (await other.execute(sa.select(Job).where(Job.id == job_id).with_for_update())).scalar_one()
        sweep = asyncio.create_task(cut_off_jobs.close_cut_off_jobs())
        await asyncio.sleep(0.4)
        assert not sweep.done()
        row.status = "complete"
        await other.commit()
    assert await sweep == 0
    assert outcome(await pg.get(Job, job_id)) == ("complete", None, False)
    assert await pg.used() == (3, 2)


@on_postgres
async def test_a_locked_row_does_not_stop_the_others(pg, monkeypatch):
    monkeypatch.setattr(cut_off_jobs, "LOCK_TIMEOUT", "200ms")
    locked = await pg.job("ingestion", client_id=pg.client_id, age=2 * HOUR)
    free = await pg.job("transcription", client_id=pg.client_id)
    async with pg.sessions() as other:
        await other.execute(sa.select(Job).where(Job.id == locked).with_for_update())
        assert await asyncio.wait_for(cut_off_jobs.close_cut_off_jobs(), 5) == 1
        await other.rollback()
    assert [(await pg.get(Job, i)).status for i in (locked, free)] == ["in_progress", "failed"]
    assert pg.reports == []  # nothing went wrong
    assert await cut_off_jobs.close_cut_off_jobs() == 1


# ── Scheduled posts ──────────────────────────────────────────────────────────


@pytest.fixture
def sent(monkeypatch):
    """Stands in for the platforms. ``during`` runs while a post is being sent."""
    record = SimpleNamespace(campaigns=[], during=None)

    async def _dispatch(_db, campaign_id, _job_id, _platforms, **_):
        record.campaigns.append(campaign_id)
        if record.during:
            await record.during()
        return {"x": "success"}

    monkeypatch.setattr(publish, "dispatch_publish", _dispatch)
    return record


async def _stop():
    running_publishes.stop_starting()


async def _killed():
    raise asyncio.CancelledError


async def test_a_catch_up_stopped_between_two_campaigns_sends_each_once(pg, sent):
    first, first_job = await pg.scheduled(pg.now - 2 * HOUR)
    second, second_job = await pg.scheduled(pg.now - HOUR)
    sent.during = _stop
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [first]
    assert (await pg.get(Job, first_job)).status == "complete"
    assert (await pg.get(Campaign, first)).scheduled_at is None
    waiting = await pg.get(Campaign, second)
    assert waiting.scheduled_at is not None and (await pg.get(Job, second_job)).status == "scheduled"

    running_publishes.allow_starting()  # the next process
    sent.during = None
    for _ in range(2):
        await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [first, second]
    assert (await pg.get(Job, second_job)).status == "complete"


async def test_a_catch_up_killed_in_the_middle_of_a_post_never_sends_it_again(pg, sent):
    first, first_job = await pg.scheduled(pg.now - 2 * HOUR)
    second, _ = await pg.scheduled(pg.now - HOUR)
    sent.during = _killed
    with pytest.raises(asyncio.CancelledError):
        await publish_catchup.scheduled_publish_catchup()
    sent.during = None
    for _ in range(2):
        await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [first, second]
    # ``publish_continuation`` closes this one, from what each post recorded.
    assert (await pg.get(Job, first_job)).status == "in_progress"


async def test_a_post_that_comes_due_during_the_stop_goes_out_after_the_start(pg, sent):
    campaign, job_id = await pg.scheduled(pg.now - timedelta(minutes=2))
    running_publishes.stop_starting()
    await publish.run_publish(job_id, campaign, ["x"])  # its trigger, which is gone now
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [] and (await pg.get(Job, job_id)).status == "scheduled"
    running_publishes.allow_starting()
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [campaign]


@pytest.mark.parametrize("campaign_at", ["same", None], ids=["has its time", "lost it to an earlier catch-up"])
@pytest.mark.parametrize("connected", [True, False])
async def test_a_post_goes_out_within_a_day_and_fails_after_it(pg, sent, campaign_at, connected):
    if connected:
        await pg.add(PlatformConnection(client_id=pg.client_id, platform="x", encrypted_credentials="none"))
    recent, _ = await pg.scheduled(pg.now - 23 * HOUR, campaign_at=campaign_at)
    old = [await pg.scheduled(pg.now - late * HOUR, campaign_at=campaign_at) for late in (25, 50)]
    for _ in range(2):
        await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [recent]
    for campaign, job_id in old:
        status, details, ended = outcome(await pg.get(Job, job_id))
        assert (status, ended) == ("failed", True)
        # At the post, where the page shows it with its Retry. Without a connection that comes first.
        assert json.loads(details) == {"x": TOO_LATE if connected else not_connected_message("x")}
        assert publish_result_message("x", TOO_LATE) == TOO_LATE
        row = await pg.get(Campaign, campaign)
        assert (row.status, row.scheduled_at) == (CampaignStatus.failed, None)
    assert [text.split(":")[1] for text in pg.reports] == [
        " 2 post(s) more than 24 hours late were not sent", " recovered 1 post(s)"]


@pytest.mark.parametrize("change", ["moved", "back in review", "cancelled"])
async def test_a_late_post_that_somebody_changed_just_now_is_not_ended(pg, sent, monkeypatch, change):
    campaign, job_id = await pg.scheduled(pg.now - 30 * HOUR)
    real = publish_catchup._give_up

    async def _changed_first(*args):
        if change == "moved":
            await pg.change(Job, job_id, scheduled_at=pg.now + HOUR)
            await pg.change(Campaign, campaign, scheduled_at=pg.now + HOUR)
        elif change == "back in review":
            await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
        else:
            async with pg.sessions() as s:
                await s.execute(sa.delete(Job).where(Job.id == job_id))
                await s.commit()
        return await real(*args)

    monkeypatch.setattr(publish_catchup, "_give_up", _changed_first)
    await publish_catchup.scheduled_publish_catchup()
    job = await pg.get(Job, job_id)
    assert job is None if change == "cancelled" else job.status == "scheduled"
    assert (await pg.get(Campaign, campaign)).status != CampaignStatus.failed
    assert sent.campaigns == [] and pg.reports == []


@on_postgres
async def test_a_late_post_that_is_being_moved_is_not_ended(pg, sent):
    """The move holds both rows when the sweep gets there, and commits while the sweep waits."""
    campaign, job_id = await pg.scheduled(pg.now - 30 * HOUR)
    async with pg.sessions() as other:
        moved = pg.now + HOUR
        await other.execute(sa.update(Campaign).where(Campaign.id == campaign).values(scheduled_at=moved))
        await other.execute(sa.update(Job).where(Job.id == job_id).values(scheduled_at=moved))
        sweep = asyncio.create_task(publish_catchup.scheduled_publish_catchup())
        await asyncio.sleep(0.5)
        assert not sweep.done()
        await other.commit()
    await asyncio.wait_for(sweep, 10)
    row = await pg.get(Campaign, campaign)
    assert (row.status, row.scheduled_at) == (CampaignStatus.approved, moved)
    assert (await pg.get(Job, job_id)).status == "scheduled" and sent.campaigns == []


async def test_what_cannot_start_does_not_block_the_places_of_the_others(pg, sent, monkeypatch):
    """Twenty-five that never start wait longer than the one that can, which also has no time on its Campaign."""
    stuck = {str((await pg.scheduled(pg.now - (n + 3) * HOUR / 2))[1]) for n in range(25)}
    monkeypatch.setattr(
        sys.modules["app.scheduler.scheduler"], "scheduler",
        MagicMock(get_job=lambda job_id: MagicMock() if job_id in stuck else None))
    lost, _ = await pg.scheduled(pg.now - HOUR, campaign_at=None)
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [lost]


async def test_the_longest_waiting_goes_first_also_without_its_time(pg, sent, monkeypatch):
    monkeypatch.setattr(publish_catchup, "BATCH_LIMIT", 2)
    second, _ = await pg.scheduled(pg.now - 2 * HOUR)
    first, _ = await pg.scheduled(pg.now - 3 * HOUR, campaign_at=None)
    third, _ = await pg.scheduled(pg.now - HOUR, campaign_at=None)
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [first, second]
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [first, second, third]


async def test_the_first_sweep_takes_what_was_due_a_moment_before_the_start(pg, sent):
    campaign, _ = await pg.scheduled(pg.now - timedelta(seconds=20))
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [campaign]
    # Later on, the trigger gets its minute.
    await pg.scheduled(pg.now - timedelta(seconds=20))
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [campaign]


@on_postgres
async def test_a_trigger_and_the_catch_up_at_the_same_moment_send_once(pg, sent):
    campaign, job_id = await pg.scheduled(pg.now - HOUR)
    async with pg.sessions() as other:
        await other.execute(sa.select(Job).where(Job.id == job_id).with_for_update())
        runs = [asyncio.create_task(publish.run_publish(job_id, campaign, ["x"])),
                asyncio.create_task(publish_catchup.scheduled_publish_catchup())]
        await asyncio.sleep(0.5)
        await other.rollback()
    assert (await asyncio.gather(*runs))[0] in ("sent", "refused")
    assert sent.campaigns == [campaign]


async def test_platforms_changed_during_the_sweep_are_the_ones_used(pg, sent, monkeypatch):
    first, _ = await pg.scheduled(pg.now - 2 * HOUR)
    second, second_job = await pg.scheduled(pg.now - HOUR)
    seen = {}

    async def _dispatch(_db, campaign_id, _job_id, platforms, **_):
        seen[campaign_id] = platforms
        if campaign_id == first:
            await pg.change(Job, second_job, result={"scheduled_platforms": ["linkedin"]})
        return {"x": "success"}

    monkeypatch.setattr(publish, "dispatch_publish", _dispatch)
    await publish_catchup.scheduled_publish_catchup()
    assert seen == {first: ["x"], second: ["linkedin"]}


# ── The check before a publish ───────────────────────────────────────────────


async def test_a_publish_whose_check_fails_sends_nothing_and_goes_out_later(pg, sent, monkeypatch):
    campaign, job_id = await pg.scheduled(pg.now - HOUR)
    with monkeypatch.context() as down:
        down.setattr(publish, "_reason_not_to_start", AsyncMock(side_effect=OSError("connection lost")))
        assert await publish.run_publish(job_id, campaign, ["x"]) == "held"
        await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [] and (await pg.get(Job, job_id)).status == "scheduled"
    assert pg.reports == []  # and nothing is said to be recovered
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [campaign]


@on_postgres
@pytest.mark.parametrize("asked_now", [False, True])
async def test_a_job_that_cannot_be_locked_is_not_sent(pg, sent, monkeypatch, asked_now):
    if asked_now:
        campaign = await pg.campaign(status=CampaignStatus.approved, x_post="Hello")
        job_id = await pg.job("publish", "pending", campaign_id=campaign)
    else:
        campaign, job_id = await pg.scheduled(pg.now - HOUR)

    @asynccontextmanager
    async def _impatient():
        async with pg.sessions() as s:
            await s.execute(sa.text("SET LOCAL lock_timeout = '200ms'"))
            yield s

    monkeypatch.setattr(publish, "get_session_context", _impatient)
    async with pg.sessions() as other:
        await other.execute(sa.select(Job).where(Job.id == job_id).with_for_update())
        assert await publish.run_publish(job_id, campaign, ["x"], asked_now) == "held"
        await other.rollback()
    assert sent.campaigns == [] and (await pg.get(Job, job_id)).status == ("pending" if asked_now else "scheduled")
    assert await publish.run_publish(job_id, campaign, ["x"], asked_now) == "sent"


@on_postgres
async def test_a_job_counts_as_started_even_when_its_platforms_cannot_be_read(pg, sent, monkeypatch):
    """A failed query undoes its transaction in Postgres. Without the mark, a second run would send it again."""
    async def _broken(db, *_):
        await db.execute(sa.text("SELECT 1 / 0"))

    monkeypatch.setattr("app.services.publishing.resolve_publish_targets", _broken)
    campaign, job_id = await pg.scheduled(pg.now - HOUR)
    seen = []

    async def _look():
        seen.append((await pg.get(Job, job_id)).status)
        seen.append(await publish.run_publish(job_id, campaign, ["x"], True))

    sent.during = _look
    assert await asyncio.wait_for(publish.run_publish(job_id, campaign, ["x"]), 10) == "sent"
    assert seen[0] == "in_progress" and sent.campaigns == [campaign]


async def test_only_a_few_scheduled_posts_go_out_at_once_and_a_stop_leaves_the_rest(pg, sent):
    made = [await pg.scheduled(pg.now - timedelta(minutes=5)) for _ in range(7)]
    release = asyncio.Event()
    sent.during = release.wait
    runs = [asyncio.create_task(publish.run_publish(job_id, campaign, ["x"])) for campaign, job_id in made]
    for _ in range(100):
        await asyncio.sleep(0.05)
        if len(sent.campaigns) >= running_publishes.SCHEDULED_AT_ONCE:
            break
    await asyncio.sleep(0.2)
    assert len(sent.campaigns) == 5
    now = await pg.campaign(status=CampaignStatus.approved, x_post="Hello")
    asked = asyncio.create_task(publish.run_publish(
        await pg.job("publish", "pending", campaign_id=now), now, ["x"], True))
    for _ in range(100):  # one somebody asked for does not wait for the others
        await asyncio.sleep(0.05)
        if now in sent.campaigns:
            break
    assert len(sent.campaigns) == 6
    running_publishes.stop_starting()
    release.set()
    await asyncio.wait_for(asyncio.gather(*runs, asked), 20)
    assert sorted(run.result() for run in runs) == ["held"] * 2 + ["sent"] * 5
    waiting = [c for c, job_id in made if (await pg.get(Job, job_id)).status == "scheduled"]
    assert len(waiting) == 2 and not set(waiting) & set(sent.campaigns)
    running_publishes.allow_starting()
    await publish_catchup.scheduled_publish_catchup()
    assert len(sent.campaigns) == len(set(sent.campaigns)) == 8


async def test_a_post_moved_by_a_minute_as_its_trigger_fires_waits_for_that_minute(pg, sent):
    campaign, job_id = await pg.scheduled(pg.now + timedelta(minutes=1))
    assert await publish.run_publish(job_id, campaign, ["x"]) == "held"
    assert sent.campaigns == [] and (await pg.get(Job, job_id)).status == "scheduled"


# ── The routes of a schedule ─────────────────────────────────────────────────


@pytest_asyncio.fixture
async def http(pg, monkeypatch):
    async def _session():
        async with pg.sessions() as s:
            yield s

    app = FastAPI()
    for name in ("campaigns", "publishing"):
        app.include_router(router(name).router)
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(pg.user_id)}
    triggers = MagicMock(get_job=MagicMock(return_value=None))
    monkeypatch.setattr(sys.modules["app.scheduler.scheduler"], "scheduler", triggers)
    monkeypatch.setattr(router("publishing"), "validate_campaign_for_publish", AsyncMock(return_value=[]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.triggers = triggers
        yield client


@pytest.mark.parametrize("campaign_at", ["lost", "later"])
async def test_approving_never_sends_a_post_whose_own_time_is_past(pg, sent, http, campaign_at):
    campaign, job_id = await pg.scheduled(
        pg.now - 2 * HOUR, campaign_at=None if campaign_at == "lost" else pg.now + HOUR)
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    answer = await http.post(f"/campaigns/{campaign}/approve")
    assert answer.status_code == 200, answer.text
    assert await pg.get(Job, job_id) is None and (await pg.get(Campaign, campaign)).scheduled_at is None
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == []


async def test_approving_before_the_time_keeps_the_schedule(pg, http):
    campaign, job_id = await pg.scheduled(pg.now + HOUR)
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    assert (await http.post(f"/campaigns/{campaign}/approve")).status_code == 200
    assert (await pg.get(Job, job_id)).status == "scheduled"


async def test_rejecting_drops_a_schedule_whose_campaign_lost_its_time(pg, http):
    campaign, job_id = await pg.scheduled(pg.now - HOUR, campaign_at=None)
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    assert (await http.post(f"/campaigns/{campaign}/reject", json={})).status_code == 200
    assert await pg.get(Job, job_id) is None


@on_postgres
@pytest.mark.parametrize("starts", [True, False])
async def test_moving_a_post_whose_trigger_fires(pg, http, starts):
    campaign, job_id = await pg.scheduled(pg.now + timedelta(seconds=30))
    later = pg.now + 3 * HOUR
    async with pg.sessions() as run:  # what the trigger's run holds while it checks
        await campaign_schedule.lock_campaign(run, campaign)
        job = (await run.execute(sa.select(Job).where(Job.id == job_id).with_for_update())).scalar_one()
        move = asyncio.create_task(http.put(
            f"/campaigns/{campaign}/publish/schedule", json={"scheduled_at": later.isoformat() + "Z"}))
        await asyncio.sleep(0.5)
        assert not move.done() and http.triggers.mock_calls == []
        if starts:
            job.status = "in_progress"
            job.result = {**job.result, "targets": ["x"]}
        await run.commit()
    answer = await asyncio.wait_for(move, 10)
    row, parent = await pg.get(Job, job_id), await pg.get(Campaign, campaign)
    if starts:
        assert answer.status_code == 409 and answer.json()["detail"]["error"]["code"] == "PUBLISH_IN_PROGRESS"
        assert http.triggers.mock_calls == []
        assert row.status == "in_progress" and row.result["targets"] == ["x"]
        assert parent.scheduled_at == pg.now + timedelta(seconds=30)
    else:
        assert answer.status_code == 200, answer.text
        assert (row.scheduled_at, parent.scheduled_at) == (later, later)
        assert await publish.run_publish(job_id, campaign, ["x"]) == "held"  # the trigger that had fired


async def test_the_catch_up_leaves_posts_that_are_not_due(pg, sent):
    """Ahead, cancelled (no job), back in review, and moved while the sweep was busy with another."""
    await pg.scheduled(pg.now + HOUR)
    await pg.scheduled(pg.now + HOUR, campaign_at=None)
    await pg.campaign(status=CampaignStatus.approved, scheduled_at=pg.now - HOUR)
    review, _ = await pg.scheduled(pg.now - HOUR)
    await pg.change(Campaign, review, status=CampaignStatus.pending_approval)
    due, _ = await pg.scheduled(pg.now - 3 * HOUR)
    moved, moved_job = await pg.scheduled(pg.now - 2 * HOUR)

    async def _move():
        await pg.change(Campaign, moved, scheduled_at=pg.now + HOUR)
        await pg.change(Job, moved_job, scheduled_at=pg.now + HOUR)

    sent.during = _move
    await publish_catchup.scheduled_publish_catchup()
    assert sent.campaigns == [due]


async def test_a_trigger_that_fires_as_its_post_is_moved_sends_nothing(pg, sent):
    campaign, job_id = await pg.scheduled(pg.now + HOUR)
    await publish.run_publish(job_id, campaign, ["x"])
    assert sent.campaigns == [] and (await pg.get(Job, job_id)).status == "scheduled"


@pytest.mark.parametrize("path,body,worker,job_type", [
    ("publish", {}, "run_publish", "publish"),
    ("publish/retry", {"platform": "x"}, "run_publish_retry", "publish"),
    ("publish/github", {"mode": "commit"}, "publish_github_job", "github_publish"),
])
async def test_a_publish_leaves_its_request_nothing_to_wait_for(pg, http, monkeypatch, path, body, worker, job_type):
    """uvicorn waits for its requests before the app hears of the stop, and would then cancel the publish."""
    release, seen = asyncio.Event(), []

    @running_publishes.tracked
    async def _publish(*args):
        seen.append(args[0])
        await release.wait()
        seen.append("ended")

    monkeypatch.setattr(router("publishing"), worker, _publish)
    credentials = encrypt_credential(json.dumps({"repo_full_name": "owner/repo", "detected_framework": "hugo"}))
    for platform in ("x", "github_pages"):
        await pg.add(PlatformConnection(
            client_id=pg.client_id, platform=platform, encrypted_credentials=credentials))
    retry = path.endswith("retry")
    campaign = await pg.campaign(
        status=CampaignStatus.failed if retry else CampaignStatus.approved, x_post="Hello", blog_html="<h1>Blog</h1>")
    if retry:
        await pg.job("publish", "failed", campaign_id=campaign, error_details=json.dumps({"x": "failed"}))
    try:
        answer = await asyncio.wait_for(http.post(f"/campaigns/{campaign}/{path}", json=body), 10)
        assert answer.status_code == 202, answer.text
        await asyncio.sleep(0.01)
        assert [str(job_id) for job_id in seen] == [answer.json()["job_id"]]
        assert (await pg.get(Job, seen[0])).job_type == job_type
    finally:
        release.set()
    await running_publishes.wait_for_running(1)
    assert seen[-1] == "ended"


# ── A post that is out is never sent again ──────────────────────────────────


@pytest_asyncio.fixture
async def accounts(pg, http, monkeypatch):
    """X and LinkedIn, connected. ``posts`` is what is live there; ``x`` and ``linkedin`` run as the platform answers.

    On Postgres X goes through the real sending of a plain Post, with its claim
    and its record; that needs Postgres, so on SQLite only its request is sent.
    """
    record = SimpleNamespace(posts=[], x=None, linkedin=None)

    async def _answer(platform):
        record.posts.append(platform)
        if during := getattr(record, platform):
            await during()

    async def _tweet(_token, _text):
        await _answer("x")
        return "tweet-1"

    async def _linkedin(_db, _campaign, _creds):
        await _answer("linkedin")
        return "success"

    async def _send_only(_db, _campaign, _platform, send, capture=None):
        return (await send(AsyncMock(), False))[0]

    async with pg.sessions() as s:
        if s.bind.dialect.name == "sqlite":
            monkeypatch.setattr(publishing, "_publish_feed", _send_only)
            monkeypatch.setattr(router("publishing"), "clear_publish_attempt", AsyncMock(return_value=0))
    monkeypatch.setattr(publishing.twitter_integration, "create_tweet", _tweet)
    monkeypatch.setattr(publishing, "_publish_linkedin_feed", _linkedin)

    async def _in_order(db, client_id):
        rows = (await db.execute(sa.select(PlatformConnection).where(PlatformConnection.client_id == client_id))).scalars()
        return sorted(rows, key=lambda row: row.platform, reverse=True)  # X first

    monkeypatch.setattr(publishing, "get_connections_for_client", _in_order)
    monkeypatch.setattr("app.services.pre_publish_validation.validate_campaign_for_publish", AsyncMock(return_value=[]))
    for platform in ("x", "linkedin"):
        await pg.add(PlatformConnection(
            client_id=pg.client_id, platform=platform,
            encrypted_credentials=encrypt_credential(json.dumps({"access_token": "t"}))))

    async def ask(campaign, path="publish", **body):
        """The answer of the route, after the publish it started has ended."""
        answer = await http.post(f"/campaigns/{campaign}/{path}", json=body)
        await asyncio.sleep(0)
        await running_publishes.wait_for_running(10)
        return answer.status_code, (answer.json().get("detail") or {}).get("error", {}).get("code")

    async def results(campaign):
        async with pg.sessions() as s:
            jobs = (await s.execute(sa.select(Job).where(Job.campaign_id == campaign))).scalars().all()
        [job] = jobs
        return job.status, json.loads(job.error_details or "{}"), (await pg.get(Campaign, campaign)).status

    async def sweep():
        """What closes the jobs of a process that is gone, some time later."""
        async with pg.sessions() as s:
            await publish_continuation._close_interrupted_jobs(
                s, publish_continuation.vp.wall_now() + 3600, MagicMock(get_job=MagicMock(return_value=None)))

    record.ask, record.results, record.sweep = ask, results, sweep
    return record


async def _refused():
    raise PlatformError("the platform", 403, "not allowed")


class _Failure:
    """Equal to the result of a post that surely did not go out, whatever its words."""

    def __eq__(self, value):
        return is_failed_result(value) and value not in ("outcome_unknown", "interrupted")


FAILED = _Failure()


def _approved(pg):
    return pg.campaign(status=CampaignStatus.approved, x_post="Hello", linkedin_post="Hello")


ACCEPTED = (202, None)


async def test_after_a_retry_every_platform_that_has_the_post_is_known(pg, accounts):
    campaign = await _approved(pg)
    accounts.linkedin = _refused
    assert await accounts.ask(campaign) == ACCEPTED
    assert await accounts.results(campaign) == (
        "failed", {"x": "success", "linkedin": FAILED}, CampaignStatus.partially_published)
    accounts.linkedin = None
    assert await accounts.ask(campaign, "publish/retry", platform="linkedin") == ACCEPTED
    assert await accounts.results(campaign) == (
        "complete", {"x": "success", "linkedin": "success"}, CampaignStatus.published)
    accounts.posts.clear()
    # Publish to more platforms, with every platform chosen, and then none named.
    assert await accounts.ask(campaign, platforms=["x", "linkedin"]) == ACCEPTED
    assert await accounts.ask(campaign) == ACCEPTED
    assert accounts.posts == []


@pytest.mark.parametrize("at", ["x", "linkedin"])
async def test_a_plain_post_accepted_before_a_kill_goes_out_again_only_when_somebody_says_so(pg, accounts, at):
    """Killed as X answers, or later in the same run, when X left no record of its own any more."""
    campaign = await _approved(pg)
    setattr(accounts, at, _killed)
    await accounts.ask(campaign)
    setattr(accounts, at, None)
    assert (await accounts.results(campaign))[0] == "in_progress"
    await accounts.sweep()
    status, results, parent = await accounts.results(campaign)
    assert (status, results["x"], parent) == ("failed", "outcome_unknown", CampaignStatus.failed)

    accounts.posts.clear()
    assert await accounts.ask(campaign, "publish/retry", platform="x") == (409, "OUTCOME_UNKNOWN")
    assert accounts.posts == [] and (await accounts.results(campaign))[1]["x"] == "outcome_unknown"
    assert await accounts.ask(campaign, "publish/retry", platform="x", post_again_anyway=True) == ACCEPTED
    assert accounts.posts == ["x"] and (await accounts.results(campaign))[1]["x"] == "success"
    # Once it is known to be out, not even then.
    assert await accounts.ask(
        campaign, "publish/retry", platform="x", post_again_anyway=True) == (400, "PLATFORM_ALREADY_PUBLISHED")


@on_postgres
async def test_a_kill_before_the_request_offers_a_plain_retry_and_after_it_asks_to_look(pg, http, accounts, monkeypatch):
    """What the page, the refusal and the next step say is what really happened."""
    campaign = await _approved(pg)
    write = publishing.set_publish_attempt
    monkeypatch.setattr(publishing, "set_publish_attempt", AsyncMock(side_effect=asyncio.CancelledError))
    monkeypatch.setattr(publishing, "_release_claim_quietly", AsyncMock())

    async def claim_runs_out():
        """Its claim has run out by the time anybody can press Retry."""
        async with pg.sessions() as s:
            [leg] = (await s.execute(sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign))).scalars()
            leg.meta = {**leg.meta, "publish_claim": {**leg.meta["publish_claim"], "expires_at": 1}}
            await s.commit()

    await accounts.ask(campaign, platforms=["x"])
    assert accounts.posts == []
    await accounts.sweep()
    assert await accounts.results(campaign) == ("failed", {"x": "interrupted"}, CampaignStatus.failed)
    monkeypatch.setattr(publishing, "set_publish_attempt", write)
    async with pg.sessions() as s:
        [leg] = (await s.execute(sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign))).scalars()
        assert "Retry" in router("campaigns").leg_publish_error("x", leg, "interrupted", None)
    await claim_runs_out()

    accounts.x = _killed
    assert await accounts.ask(campaign, "publish/retry", platform="x") == ACCEPTED
    accounts.x = None
    assert accounts.posts == ["x"]
    await accounts.sweep()
    assert (await accounts.results(campaign))[1] == {"x": "outcome_unknown"}
    await claim_runs_out()
    refused = await http.post(f"/campaigns/{campaign}/publish/retry", json={"platform": "x"})
    message = refused.json()["detail"]["error"]["message"]
    assert refused.status_code == 409 and "sent this post to X" in message and "It is live" in message


async def test_the_refusal_says_that_the_publish_was_cut_off_when_nothing_shows_a_request(pg, http, accounts):
    """LinkedIn left no record here, as a blog or a run that never got to it: nobody knows."""
    campaign = await _approved(pg)
    accounts.linkedin = _killed
    await accounts.ask(campaign, platforms=["linkedin"])
    await accounts.sweep()
    assert (await accounts.results(campaign))[1] == {"linkedin": "outcome_unknown"}
    for path, body in (("publish/retry", {"platform": "linkedin"}), ("publish", {"platforms": ["linkedin"]})):
        refused = await http.post(f"/campaigns/{campaign}/{path}", json=body)
        error = refused.json()["detail"]["error"]
        if path == "publish" and error["code"] != "OUTCOME_UNKNOWN":
            continue  # a failed Campaign is only retried
        assert refused.status_code == 409 and "was interrupted while it published to LinkedIn" in error["message"]
        assert "sent this post" not in error["message"]
        assert "It is live" in error["message"] and "Post again anyway" in error["message"]


async def test_a_platform_with_an_unknown_result_is_in_no_new_publish(pg, http, accounts):
    """The blog went to GitHub meanwhile, so the Campaign counts as published or is still approved."""
    campaign = await _approved(pg)
    await pg.job("publish", "failed", campaign_id=campaign, error_details=json.dumps({"x": "outcome_unknown"}))
    time = (pg.now + 5 * HOUR).isoformat() + "Z"
    refused = (409, "OUTCOME_UNKNOWN")
    assert await accounts.ask(campaign, "publish/schedule", scheduled_at=time, platforms=["x"]) == refused
    assert await accounts.ask(campaign, "publish/schedule", scheduled_at=time) == refused
    assert await accounts.ask(campaign, platforms=["x", "linkedin"]) == refused
    await pg.change(Campaign, campaign, status=CampaignStatus.published)
    assert await accounts.ask(campaign) == refused
    assert await accounts.ask(campaign, "publish/retry", platform="x") == refused
    assert accounts.posts == []
    # The others can go out, and this one after a look at the account.
    assert await accounts.ask(campaign, platforms=["linkedin"]) == ACCEPTED
    assert await accounts.ask(campaign, "publish/retry", platform="x", post_again_anyway=True) == ACCEPTED
    assert accounts.posts == ["linkedin", "x"]


async def test_a_post_of_a_partly_failed_publish_is_not_sent_again_with_the_others(pg, accounts):
    """Its job ended failed, and the Campaign counts as published since its blog went to GitHub."""
    campaign = await pg.campaign(status=CampaignStatus.published, x_post="Hello", linkedin_post="Hello")
    await pg.job("publish", "failed", campaign_id=campaign,
                 error_details=json.dumps({"x": "success_text_only", "linkedin": "linkedin is down"}))
    assert await accounts.ask(campaign) == ACCEPTED
    assert accounts.posts == ["linkedin"]


async def test_a_schedule_cannot_be_moved_to_a_platform_with_an_unknown_result(pg, http):
    campaign, _ = await pg.scheduled(pg.now + HOUR)
    await pg.add(PlatformConnection(client_id=pg.client_id, platform="x", encrypted_credentials="x"))
    await pg.job("publish", "failed", 2 * HOUR, campaign_id=campaign, error_details=json.dumps({"x": "outcome_unknown"}))
    answer = await http.put(
        f"/campaigns/{campaign}/publish/schedule", json={"scheduled_at": (pg.now + 5 * HOUR).isoformat() + "Z"})
    assert answer.status_code == 409 and answer.json()["detail"]["error"]["code"] == "OUTCOME_UNKNOWN"
    assert http.triggers.mock_calls == []


@on_postgres
async def test_two_people_who_post_again_at_the_same_moment_post_once(pg, http, accounts):
    campaign = await pg.campaign(status=CampaignStatus.failed, x_post="Hello")
    await pg.job("publish", "failed", campaign_id=campaign, error_details=json.dumps({"x": "outcome_unknown"}))
    answers = await asyncio.gather(*(
        http.post(f"/campaigns/{campaign}/publish/retry", json={"platform": "x", "post_again_anyway": True})
        for _ in range(3)))
    await running_publishes.wait_for_running(10)
    assert accounts.posts == ["x"]
    # The others find it on its way, or already out.
    assert [answer.status_code for answer in answers].count(202) == 1
    assert {answer.status_code for answer in answers} <= {202, 400, 409}


@pytest.fixture
def broken_write(monkeypatch):
    """The write that ends a job fails in the database ``times`` times, after the posts were sent."""
    left = SimpleNamespace(times=0)
    close = campaign_schedule.close_run

    async def _close(db, *args, **options):
        closed = await close(db, *args, **options)
        if left.times:
            left.times -= 1
            await db.execute(sa.text("SELECT * FROM no_such_table"))
        return closed

    monkeypatch.setattr(campaign_schedule, "close_run", _close)
    return left


@pytest.mark.parametrize("retried", [False, True], ids=["publish", "retry"])
async def test_a_write_that_fails_after_a_post_does_not_lose_the_post(pg, accounts, broken_write, retried):
    campaign = await _approved(pg)
    accounts.linkedin = _refused
    if retried:
        accounts.x = _refused
        await accounts.ask(campaign)
        accounts.x = None
        accounts.posts.clear()
    broken_write.times = 1
    path = {"path": "publish/retry", "platform": "x"} if retried else {}
    assert await accounts.ask(campaign, **path) == ACCEPTED
    assert broken_write.times == 0
    assert await accounts.results(campaign) == (
        "failed", {"x": "success", "linkedin": FAILED}, CampaignStatus.partially_published)
    assert await accounts.ask(campaign, "publish/retry", platform="x") == (400, "PLATFORM_ALREADY_PUBLISHED")
    accounts.linkedin = None
    assert await accounts.ask(campaign, "publish/retry", platform="linkedin") == ACCEPTED
    assert await accounts.ask(campaign) == ACCEPTED
    assert accounts.posts.count("x") == 1


async def test_a_retry_that_breaks_before_it_sends_keeps_the_other_results(pg, accounts, monkeypatch):
    campaign = await pg.campaign(status=CampaignStatus.partially_published, x_post="Hello", linkedin_post="Hello")
    await pg.job("publish", "failed", campaign_id=campaign,
                 error_details=json.dumps({"x": "success", "linkedin": "linkedin is down"}))

    async def _broken(db, *_):
        await db.execute(sa.text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(publish_retry, "dispatch_publish_for_platform", _broken)
    assert await accounts.ask(campaign, "publish/retry", platform="linkedin") == ACCEPTED
    status, results, parent = await accounts.results(campaign)
    assert (status, results["x"], parent) == ("failed", "success", CampaignStatus.partially_published)
    assert results["linkedin"].startswith("Unexpected error:")


@pytest.mark.parametrize("retried", [False, True], ids=["publish", "retry"])
async def test_when_no_result_can_be_written_the_post_is_unknown_and_not_sent_again(pg, accounts, broken_write, retried):
    campaign = await _approved(pg)
    if retried:
        accounts.x = accounts.linkedin = _refused
        await accounts.ask(campaign)
        accounts.x = None
        accounts.posts.clear()
    broken_write.times = 2
    await accounts.ask(campaign, **({"path": "publish/retry", "platform": "x"} if retried else {}))
    assert (await accounts.results(campaign))[0] == "in_progress" and accounts.posts.count("x") == 1
    await accounts.sweep()
    assert (await accounts.results(campaign))[1]["x"] == "outcome_unknown"
    assert await accounts.ask(campaign, "publish/retry", platform="x") == (409, "OUTCOME_UNKNOWN")
    assert accounts.posts.count("x") == 1


async def test_a_run_that_breaks_between_two_platforms_keeps_the_first(pg, accounts, monkeypatch):
    remember = publishing._remember_loaded_connection

    def _break(client_id, platform, conn):
        if platform == "linkedin":
            raise RuntimeError("no memory left")
        remember(client_id, platform, conn)

    campaign = await _approved(pg)
    with monkeypatch.context() as broken:
        broken.setattr(publishing, "_remember_loaded_connection", _break)
        assert await accounts.ask(campaign) == ACCEPTED
    assert await accounts.results(campaign) == (
        "failed", {"x": "success", "linkedin": FAILED}, CampaignStatus.partially_published)
    assert await accounts.ask(campaign, "publish/retry", platform="linkedin") == ACCEPTED
    assert accounts.posts == ["x", "linkedin"]


async def test_a_rollback_for_one_platform_does_not_stop_the_next(pg, accounts, monkeypatch):
    send = publishing._publish_x_feed

    async def _then_rolled_back(db, campaign, creds):
        result = await send(db, campaign, creds)
        await db.rollback()
        return result

    monkeypatch.setattr(publishing, "_publish_x_feed", _then_rolled_back)
    campaign = await _approved(pg)
    assert await accounts.ask(campaign) == ACCEPTED
    assert await accounts.results(campaign) == (
        "complete", {"x": "success", "linkedin": "success"}, CampaignStatus.published)


# ── Scheduled articles ───────────────────────────────────────────────────────


@pytest.mark.parametrize("cut", [_stop, _killed], ids=["stopped", "killed"])
async def test_an_article_sweep_cut_off_between_two_publishes_each_once(pg, monkeypatch, cut):
    ids = [
        await pg.add(Article(
            client_id=pg.client_id, slug=f"a{n}", title=f"A{n}", html="<p>Text</p>", status="hidden",
            scheduled_at=pg.now - (3 - n) * HOUR,
        )) for n in range(2)
    ]
    publish_one, seen = publish_articles._publish_if_due, []

    async def _publish(db, article_id, campaign_id):
        if cut is _killed and seen:
            await cut()
        went_out = await publish_one(db, article_id, campaign_id)
        seen.append((article_id, went_out))
        if cut is _stop:
            await cut()
        return went_out

    with monkeypatch.context() as during:
        during.setattr(publish_articles, "_publish_if_due", _publish)
        if cut is _killed:
            with pytest.raises(asyncio.CancelledError):
                await publish_articles.publish_due_articles()
        else:
            assert await publish_articles.publish_due_articles() == 1
    first, second = [await pg.get(Article, i) for i in ids]
    assert (first.status, first.scheduled_at) == ("published", None)
    assert second.status == "hidden" and second.scheduled_at is not None
    went_out_at = first.published_at

    running_publishes.allow_starting()
    assert await publish_articles.publish_due_articles() == 1
    assert await publish_articles.publish_due_articles() == 0
    first, second = [await pg.get(Article, i) for i in ids]
    assert first.published_at == went_out_at and second.status == "published"


async def test_an_article_cut_off_while_it_is_published_keeps_its_time(pg, monkeypatch):
    article = await pg.add(Article(
        client_id=pg.client_id, slug="a", title="A", html="<p>Text</p>", status="hidden", scheduled_at=pg.now - HOUR))
    with monkeypatch.context() as during:
        during.setattr(publish_articles, "set_article_status", AsyncMock(side_effect=asyncio.CancelledError))
        with pytest.raises(asyncio.CancelledError):
            await publish_articles.publish_due_articles()
    row = await pg.get(Article, article)
    assert row.status == "hidden" and row.scheduled_at is not None
    assert await publish_articles.publish_due_articles() == 1


@pytest.mark.parametrize("status,campaign_hours,wait_hours", [
    ("approved", -1, 0), ("approved", None, 0), ("approved", 3, 3), ("published", None, 0),
    ("pending_approval", 3, 3), ("pending_approval", None, 0), ("rejected", None, None),
])
async def test_a_blog_trigger_of_the_old_release_is_taken_over_even_while_stopping(
    pg, status, campaign_hours, wait_hours,
):
    """It has fired, so its time is now, unless the Campaign is rejected, waits for a review, or was moved to later."""
    at = None if campaign_hours is None else pg.now + campaign_hours * HOUR
    campaign = await pg.campaign(status=CampaignStatus(status), blog_html="<p>x</p>", scheduled_at=at)
    article = await pg.add(Article(
        client_id=pg.client_id, campaign_id=campaign, slug="b", title="B", html="<p>x</p>", status="hidden"))
    running_publishes.stop_starting()
    await publish.run_publish_headless(str(campaign))
    waits_for = (await pg.get(Article, article)).scheduled_at
    if wait_hours is None:
        assert waits_for is None
    else:
        assert abs(waits_for - (pg.now + wait_hours * HOUR)) < timedelta(minutes=1)
