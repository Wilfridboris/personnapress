"""A Campaign that goes out at a separate time for each platform (Story 36-6a).

The real routes, worker, catch-up and database (SQLite, and Postgres where one is
given). X, LinkedIn and WordPress only remember what they were sent, so a second
post shows up as a second post. A run fires with what its trigger was given.
"""
import ast
import asyncio
import json
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI

from app.core.dependencies import get_current_user
from app.core.exceptions import PlatformError
from app.core.security import encrypt_credential
from app.db.connection import get_session
from app.db.repositories.models import Article, Campaign, CampaignPost, CampaignStatus, Job, PlatformConnection, utcnow
from app.schemas.campaign import CampaignPatch
from app.services import campaign_schedule, publishing
from app.workers import publish, publish_catchup, publish_continuation, running_publishes
from tests.db.test_article_schedule_postgres import on_postgres
from tests.db.test_safe_restarts import TOO_LATE, pg  # noqa: F401
from tests.mcp.real_app import router

MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)
ALL = ("x", "linkedin", "wordpress")
REFUSED = PlatformError("the platform", 400, "no")


@pytest.fixture
def triggers(monkeypatch):
    """The scheduler: ``set`` holds the triggers by id, with the time and the arguments of each."""
    made = {}

    def add_job(_run, trigger, args, id, **_):
        made[id] = SimpleNamespace(at=trigger.run_date.replace(tzinfo=None), args=args, next_run_time=trigger.run_date)

    scheduler = MagicMock(set=made, get_job=made.get, remove_job=lambda job_id: made.pop(job_id, None))
    scheduler.add_job.side_effect = add_job
    monkeypatch.setattr(sys.modules["app.scheduler.scheduler"], "scheduler", scheduler)
    return scheduler


@pytest_asyncio.fixture
async def app(pg, triggers, monkeypatch):  # noqa: F811
    """The routes, three connected platforms, and a way to let runs come due."""
    posts, answers, violations = [], {}, []

    async def _session():
        async with pg.sessions() as s:
            yield s

    web = FastAPI()
    for name in ("campaigns", "campaign_destinations", "publishing", "clients"):
        web.include_router(router(name).router)
    web.dependency_overrides[get_session] = _session
    web.dependency_overrides[get_current_user] = lambda: {"user_id": str(pg.user_id)}

    async def _answer(platform):
        posts.append(platform)
        answer = answers.get(platform, "success")
        if callable(answer):
            answer = await answer()
        if isinstance(answer, Exception):
            posts.pop()
            raise answer
        if answer == "processing":
            posts.pop()  # a video that is not out yet
        return answer

    async def _x(_db, _campaign, _creds):
        return await _answer("x")

    async def _linkedin(_db, _campaign, _creds):
        return await _answer("linkedin")

    async def _wordpress(_creds, _campaign):
        await _answer("wordpress")

    async def _wordpress_com(_creds, _campaign):
        await _answer("wordpress-com")

    async def _gate(_db, _campaign_id, platforms=None, **_):
        return [v for v in violations if not platforms or v["platform"] in platforms]

    async def _in_order(db, client_id):
        rows = (await db.execute(sa.select(PlatformConnection).where(PlatformConnection.client_id == client_id))).scalars()
        return sorted(rows, key=lambda row: (*ALL, "wordpress-com", "github_pages").index(row.platform))

    monkeypatch.setattr(publishing, "_publish_x_feed", _x)
    monkeypatch.setattr(publishing, "_publish_linkedin_feed", _linkedin)
    monkeypatch.setattr(publishing.wordpress_integration, "publish_post", _wordpress)
    monkeypatch.setattr(publishing.wordpress_com_integration, "publish_post", _wordpress_com)
    monkeypatch.setattr(publishing, "_remember_blog_link", AsyncMock())
    monkeypatch.setattr(publishing, "get_connections_for_client", _in_order)
    monkeypatch.setattr(router("publishing"), "validate_campaign_for_publish", _gate)
    monkeypatch.setattr("app.services.pre_publish_validation.validate_campaign_for_publish", AsyncMock(return_value=[]))
    monkeypatch.setattr(router("publishing"), "clear_publish_attempt", AsyncMock(return_value=0))
    monkeypatch.setattr(publish_continuation, "schedule_publish_continuation", AsyncMock())
    monkeypatch.setattr(publish_continuation, "get_session_context", publish.get_session_context)

    async def connect(platform):
        await pg.add(PlatformConnection(
            client_id=pg.client_id, platform=platform,
            encrypted_credentials=encrypt_credential(json.dumps({"access_token": "t"}))))

    async def disconnect(platform):
        async with pg.sessions() as s:
            await s.execute(sa.delete(PlatformConnection).where(
                PlatformConnection.client_id == pg.client_id, PlatformConnection.platform == platform))
            await s.commit()

    for platform in ALL:
        await connect(platform)

    async def campaign(**fields):
        return await pg.campaign(**{
            "status": CampaignStatus.approved, "x_post": "Hello", "linkedin_post": "Hello", "blog_html": "<h1>Hello</h1>",
            **fields})

    async def jobs(campaign_id):
        """The publish jobs by the platforms they are for."""
        async with pg.sessions() as s:
            rows = (await s.execute(sa.select(Job).where(Job.campaign_id == campaign_id))).scalars().all()
        return {",".join((j.result or {}).get("scheduled_platforms") or (j.result or {}).get("targets") or ["all"]): j for j in rows}

    async def state(campaign_id):
        """(status, next time) of the Campaign."""
        row = await pg.get(Campaign, campaign_id)
        return row.status.value, row.scheduled_at

    async def comes_due(job, ago=MINUTE):
        await pg.change(Job, job.id, scheduled_at=utcnow() - ago)

    async def fire(campaign_id, name):
        """The time of this run comes, and its trigger fires."""
        job = (await jobs(campaign_id))[name]
        trigger = triggers.set.pop(str(job.id))
        await comes_due(job)
        return await publish.run_publish(*trigger.args)

    async def goes_on(campaign_id, name):
        """The platform is done with the video of this run: its continuation asks again and ends the run."""
        await publish_continuation.run_publish_continuation(str((await jobs(campaign_id))[name].id), str(campaign_id))

    async def article(campaign_id):
        async with pg.sessions() as s:
            return (await s.execute(sa.select(Article).where(Article.campaign_id == campaign_id))).scalar_one_or_none()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="http://test") as client:

        async def ask(method, campaign_id, path="", **body):
            """(status code, answer or error), after a publish it started has ended."""
            answer = await client.request(method, f"/campaigns/{campaign_id}{path}", json=body or None)
            await asyncio.sleep(0)
            await running_publishes.wait_for_running(10)
            data = answer.json()
            return answer.status_code, data["detail"]["error"] if answer.status_code >= 400 else data

        async def schedule(campaign_id, runs, method="POST", **more):
            return await ask(method, campaign_id, "/publish/schedule", runs=[
                {"scheduled_at": at.isoformat() + "Z", "platforms": platforms} for at, platforms in runs], **more)

        async def scheduled(*runs, **fields):
            """An Approved Campaign with these runs. Default: X, LinkedIn and WordPress, an hour apart."""
            made = await campaign(**fields)
            code, answer = await schedule(
                made, runs or [(pg.now + n * HOUR, [p]) for n, p in enumerate(ALL, 1)])
            assert code == 200, answer
            return made

        yield SimpleNamespace(
            client=client, posts=posts, answers=answers, violations=violations, campaign=campaign, jobs=jobs, state=state,
            comes_due=comes_due, fire=fire, goes_on=goes_on, ask=ask, schedule=schedule, scheduled=scheduled,
            triggers=triggers.set, connect=connect, disconnect=disconnect, article=article)


def _times(answer):
    return [(run["scheduled_at"], run["platforms"]) for run in answer["runs"]]


def _z(at):
    return at.isoformat() + "Z"


# ── Setting a schedule ───────────────────────────────────────────────────────


async def test_several_times_make_a_run_and_a_trigger_each(pg, app):
    campaign = await app.campaign()
    early, late = pg.now + HOUR, pg.now + 9 * HOUR
    code, answer = await app.schedule(campaign, [(late, ["wordpress"]), (early, ["linkedin"]), (late, ["x"])])
    assert code == 200, answer
    assert _times(answer) == [(_z(early), ["linkedin"]), (_z(late), ["wordpress", "x"])]  # one minute, one run
    assert (answer["job_id"], answer["scheduled_at"]) == (answer["runs"][0]["job_id"], _z(early))
    jobs = await app.jobs(campaign)
    assert {name: job.scheduled_at for name, job in jobs.items()} == {"linkedin": early, "wordpress,x": late}
    assert len({job.result["schedule_id"] for job in jobs.values()}) == 1
    assert {k: (t.at, t.args) for k, t in app.triggers.items()} == {
        str(job.id): (job.scheduled_at, [str(job.id), str(campaign), job.result["scheduled_platforms"]])
        for job in jobs.values()}
    assert await app.state(campaign) == ("approved", early)

    _, page = await app.ask("GET", campaign)
    assert [(run["scheduled_at"], run["platforms"]) for run in page["schedule_runs"]] == [
        (_z(early), ["linkedin"]), (_z(late), ["wordpress", "x"])]
    assert sorted(page["scheduled_platforms"]) == ["linkedin", "wordpress", "x"]


@pytest.mark.parametrize("body, stored", [({}, []), ({"platforms": ["x"]}, ["x"])])
async def test_one_time_works_as_before(pg, app, body, stored):
    campaign, at = await app.campaign(), pg.now + HOUR
    code, answer = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=_z(at), **body)
    assert code == 200 and answer["scheduled_at"] == _z(at) and answer["runs"] == [
        {"job_id": answer["job_id"], "scheduled_at": _z(at), "platforms": stored}]
    [job] = (await app.jobs(campaign)).values()
    assert str(job.id) == answer["job_id"] and job.result["scheduled_platforms"] == stored
    trigger = app.triggers.pop(str(job.id))
    await app.comes_due(job)
    assert await publish.run_publish(*trigger.args) == "sent"
    assert sorted(app.posts) == sorted(stored or ALL)
    assert await app.state(campaign) == ("published", None)
    assert (await pg.get(Job, job.id)).status == "complete"


def _run(at, *platforms):
    return {"scheduled_at": _z(at), "platforms": list(platforms)}


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("body, code, error, about", [
    (lambda t: {"scheduled_at": _z(t), "runs": [_run(t, "x")]}, 422, "INVALID_SCHEDULE", None),
    (lambda t: {"platforms": ["x"], "runs": [_run(t, "x")]}, 422, "INVALID_SCHEDULE", None),
    (lambda t: {"runs": []}, 422, "INVALID_SCHEDULE", None),
    (lambda t: {"platforms": ["x"]}, 422, "INVALID_SCHEDULE", None),
    (lambda t: {"runs": [_run(t, "x"), _run(t + HOUR)]}, 422, "INVALID_SCHEDULE", None),
    (lambda t: {"runs": [_run(t, "x"), _run(t + HOUR, "x", "linkedin")]}, 422, "PLATFORM_SCHEDULED_TWICE", ["x"]),
    (lambda t: {"runs": [_run(t, "x"), _run(t - 9 * HOUR, "linkedin")]}, 400, "SCHEDULED_TIME_IN_PAST", ["linkedin"]),
    (lambda t: {"runs": [_run(t, "x"), _run(t, "threads")]}, 422, "PLATFORM_NOT_CONNECTED", ["threads"]),
])
async def test_a_bad_request_saves_nothing(pg, app, method, body, code, error, about):
    campaign = await (app.scheduled() if method == "PUT" else app.campaign())
    before, triggers = await app.jobs(campaign), dict(app.triggers)
    status, answer = await app.ask(method, campaign, "/publish/schedule", **body(pg.now + 5 * HOUR))
    assert (status, answer["code"], answer["detail"].get("platforms")) == (code, error, about), answer
    assert "--" not in answer["message"] and answer["message"].endswith(".")
    after = await app.jobs(campaign)
    assert {n: (j.id, j.scheduled_at) for n, j in after.items()} == {n: (j.id, j.scheduled_at) for n, j in before.items()}
    assert app.triggers == triggers


@pytest.mark.parametrize("method", ["POST", "PUT"])
async def test_a_post_that_does_not_fit_stops_every_run(pg, app, method):
    campaign = await (app.scheduled() if method == "PUT" else app.campaign())
    before = await app.state(campaign), len(app.triggers)
    app.violations.append({"platform": "linkedin", "post_format": "feed", "messages": ["LinkedIn is too long."]})
    code, error = await app.schedule(campaign, [(pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"])], method)
    assert (code, error["code"], error["message"]) == (422, "FORMAT_VALIDATION_FAILED", "LinkedIn is too long.")
    assert (await app.state(campaign), len(app.triggers)) == before


async def test_a_trigger_that_cannot_be_set_saves_nothing(pg, app, triggers):
    campaign, set_one = await app.campaign(), triggers.add_job.side_effect
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("no store")
        set_one(*args, **kwargs)

    triggers.add_job.side_effect = second_fails
    code, error = await app.schedule(campaign, [(pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"])])
    assert (code, error["code"]) == (500, "SCHEDULER_ERROR")
    assert app.triggers == {} and await app.jobs(campaign) == {} and await app.state(campaign) == ("approved", None)


# ── Going out ────────────────────────────────────────────────────────────────


async def test_each_run_goes_out_at_its_time_and_the_last_one_settles_the_campaign(pg, app):
    campaign = await app.scheduled()
    assert await app.fire(campaign, "x") == "sent"
    assert app.posts == ["x"] and await app.state(campaign) == ("approved", pg.now + 2 * HOUR)
    _, page = await app.ask("GET", campaign)
    assert page["published_platforms"] == ["x"] and [r["platforms"] for r in page["schedule_runs"]] == [
        ["linkedin"], ["wordpress"]]
    assert await app.fire(campaign, "linkedin") == "sent"
    assert await app.state(campaign) == ("approved", pg.now + 3 * HOUR)
    assert await app.fire(campaign, "wordpress") == "sent"
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)
    last = (await app.jobs(campaign))["wordpress"]
    assert last.status == "complete" and json.loads(last.error_details) == dict.fromkeys(ALL, "success")


@pytest.mark.parametrize("fails, status", [
    ((), "published"), (("x",), "partially_published"), (("wordpress",), "partially_published"), (ALL, "failed")])
async def test_the_status_counts_every_run(app, fails, status):
    campaign = await app.scheduled()
    app.answers.update(dict.fromkeys(fails, REFUSED))
    for name in ALL:
        assert await app.fire(campaign, name) == ("failed" if name in fails else "sent")
    assert await app.state(campaign) == (status, None)
    results = json.loads((await app.jobs(campaign))["wordpress"].error_details)
    assert {name for name, result in results.items() if result != "success"} == set(fails) and set(results) == set(ALL)


async def test_an_early_failure_can_be_retried_while_the_others_wait(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    _, page = await app.ask("GET", campaign)
    assert page["status"] == "approved" and page["failed_platforms"] == ["x"]
    assert [r["platforms"] for r in page["schedule_runs"]] == [["linkedin"], ["wordpress"]]

    # One that waits for its own time is not retried, and nothing is published now.
    code, error = await app.ask("POST", campaign, "/publish/retry", platform="linkedin")
    assert (code, error["code"]) == (409, "PUBLISH_SCHEDULED")
    code, error = await app.ask("POST", campaign, "/publish", platforms=["linkedin"])
    assert (code, error["code"]) == (409, "PUBLISH_SCHEDULED")

    app.answers.clear()
    assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    assert app.posts == ["x"] and await app.state(campaign) == ("approved", pg.now + 2 * HOUR)
    code, error = await app.ask("POST", campaign, "/publish/retry", platform="x")
    assert code >= 400 and app.posts == ["x"], error
    await app.fire(campaign, "linkedin")
    await app.fire(campaign, "wordpress")
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_an_early_failure_can_be_retried_after_the_last_run(app):
    campaign = await app.scheduled()
    app.answers["x"] = REFUSED
    for name in ALL:
        await app.fire(campaign, name)
    app.answers.clear()
    assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    assert sorted(app.posts) == sorted(ALL) and (await app.state(campaign))[0] == "published"


async def test_a_run_that_meets_a_video_still_processing_waits_and_goes_out_after_it(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = "processing"
    assert await app.fire(campaign, "x") == "sent"
    first = (await app.jobs(campaign))["x"]
    assert first.status == "in_progress"

    # Its time comes, its trigger fires, and the catch-up finds it as well.
    second = (await app.jobs(campaign))["linkedin"]
    assert await app.fire(campaign, "linkedin") == "held"
    again = app.triggers[str(second.id)]
    assert utcnow() < again.at <= utcnow() + MINUTE and again.args[2] == ["linkedin"]
    app.triggers.pop(str(second.id))
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == [] and (await pg.get(Job, second.id)).status == "scheduled"
    assert (await pg.get(Job, second.id)).error_details is None  # never failed for that reason

    app.answers.clear()
    await app.goes_on(campaign, "x")
    assert app.posts == ["x"] and (await app.state(campaign))[0] == "approved"
    assert await publish.run_publish(*again.args) == "sent"
    assert await app.fire(campaign, "wordpress") == "sent"
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_a_video_that_ends_after_the_last_run_settles_the_campaign(pg, app):
    """The last run waits for it, so the last one to end always knows all results."""
    campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"]))
    app.answers["linkedin"] = "processing"
    await app.fire(campaign, "x")
    await app.fire(campaign, "linkedin")
    assert await app.state(campaign) == ("approved", None)
    last = (await app.jobs(campaign))["linkedin"]
    app.answers["linkedin"] = REFUSED
    await app.goes_on(campaign, "linkedin")
    assert await app.state(campaign) == ("partially_published", None)
    assert json.loads((await pg.get(Job, last.id)).error_details)["x"] == "success"


async def test_after_a_stop_two_due_runs_go_out_once_each(pg, app):
    campaign = await app.scheduled()
    jobs = await app.jobs(campaign)
    await app.comes_due(jobs["linkedin"], ago=2 * HOUR)
    await app.comes_due(jobs["x"], ago=HOUR)
    for name in ("x", "linkedin"):
        app.triggers.pop(str(jobs[name].id))
    for _ in range(3):
        await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["linkedin", "x"]
    assert await app.state(campaign) == ("approved", pg.now + 3 * HOUR)


async def test_a_run_more_than_a_day_late_says_so_at_its_post_and_the_others_go_out(pg, app):
    campaign = await app.scheduled()
    jobs = await app.jobs(campaign)
    await app.comes_due(jobs["x"], ago=30 * HOUR)
    await app.comes_due(jobs["linkedin"], ago=HOUR)
    for name in ("x", "linkedin"):
        app.triggers.pop(str(jobs[name].id))
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["linkedin"] and (await app.state(campaign)) == ("approved", pg.now + 3 * HOUR)
    late = await pg.get(Job, jobs["x"].id)
    assert late.status == "failed" and json.loads(late.error_details) == {"x": TOO_LATE}
    await app.fire(campaign, "wordpress")
    assert (await app.state(campaign))[0] == "partially_published"


async def test_a_platform_that_was_disconnected_says_so_at_its_post(pg, app):
    campaign = await app.scheduled()
    await app.disconnect("x")
    assert await app.fire(campaign, "x") == "failed"
    results = json.loads((await app.jobs(campaign))["x"].error_details)
    assert "not connected" in results["x"] and app.posts == []
    assert (await app.state(campaign))[0] == "approved"


async def test_the_blog_goes_live_once_with_the_first_run_that_works(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    assert await app.article(campaign) is None
    await app.fire(campaign, "linkedin")
    live = await app.article(campaign)
    assert live.status.value == "published"
    # Somebody hides it, and writes on: the runs that follow leave it alone.
    await pg.change(Article, live.id, status="hidden", title="By hand")
    await app.fire(campaign, "wordpress")
    after = await app.article(campaign)
    assert (after.id, after.status.value, after.title) == (live.id, "hidden", "By hand")


# ── Changing what waits ──────────────────────────────────────────────────────


async def test_new_runs_take_the_place_of_every_waiting_one(pg, app):
    campaign = await app.scheduled()
    await app.fire(campaign, "x")
    done, old = (await app.jobs(campaign))["x"], set(app.triggers)
    code, error = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["x"]), (pg.now + 6 * HOUR, ["linkedin"])], "PUT")
    assert (code, error["code"], error["detail"]) == (409, "ALREADY_POSTED", {"platforms": ["x"]})
    assert set(app.triggers) == old

    code, answer = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"]), (pg.now + 6 * HOUR, ["wordpress"])], "PUT")
    assert code == 200 and len(answer["runs"]) == 2, answer
    jobs = await app.jobs(campaign)
    assert set(jobs) == set(ALL) and not old & set(app.triggers) and len(app.triggers) == 2
    assert jobs["x"].error_details == done.error_details and jobs["x"].completed_at == done.completed_at
    assert len({job.result["schedule_id"] for job in jobs.values()}) == 1
    assert await app.state(campaign) == ("approved", pg.now + 5 * HOUR)
    await app.fire(campaign, "linkedin")
    await app.fire(campaign, "wordpress")
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_one_time_moves_everything_that_waits(pg, app):
    """An old tab, or an AI agent, that knows only one time."""
    campaign, at = await app.scheduled(), pg.now + 7 * HOUR
    await app.fire(campaign, "x")
    code, answer = await app.ask("PUT", campaign, "/publish/schedule", scheduled_at=_z(at))
    assert code == 200 and _times(answer) == [(_z(at), ["linkedin", "wordpress"])], answer
    assert [(t.at, t.args[2]) for t in app.triggers.values()] == [(at, ["linkedin", "wordpress"])]
    assert await app.state(campaign) == ("approved", at)
    assert await app.fire(campaign, "linkedin,wordpress") == "sent"
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_unscheduling_before_anything_went_out(pg, app):
    campaign = await app.scheduled()
    code, answer = await app.ask("DELETE", campaign, "/publish/schedule")
    assert (code, answer) == (200, {
        "campaign_id": str(campaign), "status": "approved", "publishing": False, "published_platforms": []})
    assert app.triggers == {} and await app.jobs(campaign) == {} and await app.state(campaign) == ("approved", None)
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[0] == 404
    assert (await app.schedule(campaign, [(pg.now + HOUR, ["x"])]))[0] == 200


@pytest.mark.parametrize("fails, status", [((), "published"), (("linkedin",), "partially_published"), (("x", "linkedin"), "approved")])
async def test_unscheduling_the_rest_settles_what_went_out(pg, app, fails, status):
    campaign = await app.scheduled()
    app.answers.update(dict.fromkeys(fails, REFUSED))
    await app.fire(campaign, "x")
    await app.fire(campaign, "linkedin")
    code, answer = await app.ask("DELETE", campaign, "/publish/schedule")
    assert (code, answer["status"]) == (200, status) and answer["published_platforms"] == sorted({"x", "linkedin"} - set(fails))
    assert app.triggers == {} and await app.state(campaign) == (status, None)
    # A failed one can still be tried again, and then counts with the others.
    app.answers.clear()
    for name in fails:
        assert (await app.ask("POST", campaign, "/publish/retry", platform=name))[0] == 202
    assert sorted(app.posts) == ["linkedin", "x"] and (await app.state(campaign))[0] == "published"


async def test_unscheduling_while_a_run_goes_on_cancels_the_others_and_says_so(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    code, answer = await app.ask("DELETE", campaign, "/publish/schedule")
    assert code == 200 and answer["publishing"] is True and answer["status"] == "approved"
    jobs = await app.jobs(campaign)
    assert set(jobs) == {"x"} and app.triggers == {}
    app.answers.clear()
    await app.goes_on(campaign, "x")
    assert await app.state(campaign) == ("published", None)
    # With nothing else to cancel it is refused, as before.
    other = await app.scheduled((pg.now + HOUR, ["x"]))
    app.answers["x"] = "processing"
    await app.fire(other, "x")
    code, error = await app.ask("DELETE", other, "/publish/schedule")
    assert (code, error["code"]) == (409, "PUBLISH_IN_PROGRESS")


# ── Edited, rejected, a platform added or removed ────────────────────────────


async def test_an_edit_after_the_first_run_holds_the_others_until_it_is_approved(pg, app):
    campaign = await app.scheduled()
    await app.fire(campaign, "x")
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    assert await app.fire(campaign, "linkedin") == "held"
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["x"] and (await app.state(campaign))[0] == "pending_approval"

    # The time of LinkedIn has passed: only that run ends. It is not sent late, and says so.
    assert (await app.ask("POST", campaign, "/approve"))[0] == 200
    assert (await app.jobs(campaign))["linkedin"].status == "failed"
    assert await app.state(campaign) == ("approved", pg.now + 3 * HOUR)
    await publish_catchup.scheduled_publish_catchup()
    assert await app.fire(campaign, "wordpress") == "sent"
    assert app.posts == ["x", "wordpress"] and await app.state(campaign) == ("partially_published", None)


async def ends_after(pg, app, campaign, change, results):
    """The one open run of the Campaign ends with these results, and the Campaign changed just before."""
    [job] = [job for job in (await app.jobs(campaign)).values() if job.status == "in_progress"]
    await pg.change(Campaign, campaign, **change)
    async with pg.sessions() as s:
        await publish.settle_publish(s, job.id, campaign, results)
    return await pg.get(Job, job.id)


@pytest.mark.parametrize("platforms", [["x"], ["x", "linkedin"]])
@pytest.mark.parametrize("status", ["pending_approval", "rejected"])
async def test_a_run_that_ends_while_the_campaign_is_in_review_leaves_it_there(pg, app, platforms, status):
    """Also the only one, or the last one: nobody approved the text the Blog would show."""
    campaign = await app.scheduled(*((pg.now + n * HOUR, [p]) for n, p in enumerate(platforms, 1)))
    for name in platforms[:-1]:
        app.answers[name] = REFUSED
        await app.fire(campaign, name)
    app.answers[platforms[-1]] = "processing"
    await app.fire(campaign, platforms[-1])
    job = await ends_after(
        pg, app, campaign, {"status": CampaignStatus(status), "blog_html": "<h1>New</h1><p>Not approved.</p>"},
        {platforms[-1]: "success"})
    assert (await app.state(campaign))[0] == status and await app.article(campaign) is None
    results = json.loads(job.error_details)
    assert set(results) == set(platforms) and results[platforms[-1]] == "success"
    assert not job.result.get("settled")
    _, page = await app.ask("GET", campaign)
    assert page["published_platforms"] == [platforms[-1]] and page["failed_platforms"] == platforms[:-1]

    if status == "rejected":
        return
    code, answer = await app.ask("POST", campaign, "/approve")
    done = "published" if len(platforms) == 1 else "partially_published"
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, done, [])
    assert await app.state(campaign) == (done, None)
    assert "Not approved." in (await app.article(campaign)).html  # approved now
    assert (await pg.get(Job, job.id)).result["settled"]


async def test_rejecting_cancels_every_run(pg, app):
    campaign = await app.scheduled()
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    assert (await app.ask("POST", campaign, "/reject", reason="No"))[0] == 200
    assert app.triggers == {} and await app.jobs(campaign) == {} and await app.state(campaign) == ("rejected", None)


async def test_a_platform_that_is_removed_takes_its_run_with_it(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"]))
    code, answer = await app.ask("PUT", campaign, "/post-formats/x/inclusion", included=False)
    assert code == 200, answer
    assert set(await app.jobs(campaign)) == {"linkedin"} and len(app.triggers) == 1
    assert (await app.state(campaign))[1] == pg.now + 2 * HOUR
    code, error = await app.ask("PUT", campaign, "/post-formats/linkedin/inclusion", included=False)
    assert (code, error["code"]) == (409, "SCHEDULE_NEEDS_PLATFORM")
    assert set(await app.jobs(campaign)) == {"linkedin"}


# ── An unknown result, and the next schedule ─────────────────────────────────


async def test_a_post_confirmed_live_while_others_wait_counts_in_the_end(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = "outcome_unknown"
    await app.fire(campaign, "x")
    _, page = await app.ask("GET", campaign)
    assert page["unknown_result_platforms"] == ["x"] and page["failed_platforms"] == []
    code, error = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["x"])], "PUT")
    assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN")
    assert (await app.ask("POST", campaign, "/publish/confirm-live", platform="x"))[0] == 200
    assert await app.state(campaign) == ("approved", pg.now + 2 * HOUR)
    await app.fire(campaign, "linkedin")
    await app.fire(campaign, "wordpress")
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_a_failure_still_counts_when_the_rest_is_scheduled_again(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"]))
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "approved"
    assert (await app.schedule(campaign, [(pg.now + 4 * HOUR, ["linkedin"])]))[0] == 200
    await app.fire(campaign, "linkedin")
    assert (await app.state(campaign))[0] == "partially_published"


async def test_a_blog_committed_to_github_leaves_the_waiting_posts_alone(pg, app, monkeypatch):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"]))
    await pg.add(PlatformConnection(client_id=pg.client_id, platform="github_pages", encrypted_credentials=encrypt_credential(
        json.dumps({"installation_token": "t", "repo_full_name": "me/site"}))))
    monkeypatch.setattr(publishing, "get_connections_for_client", AsyncMock(return_value=[]))
    monkeypatch.setattr(publish, "_refresh_token_if_needed", AsyncMock(side_effect=lambda cred, *_: cred))
    monkeypatch.setattr(publish, "generate_github_post_file", AsyncMock(return_value=("a.md", "text", "post", "Title")))
    monkeypatch.setattr(publish.github_integration, "create_file_commit", AsyncMock(return_value="abc"))
    job = await pg.job("github_publish", "pending", campaign_id=campaign)
    await publish.publish_github_job(job, campaign, "commit")
    assert (await pg.get(Job, job)).status == "complete"
    assert await app.state(campaign) == ("approved", pg.now + HOUR) and len(app.triggers) == 2


async def test_a_platform_added_while_runs_wait_is_in_none_of_them(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["wordpress"]), excluded_platforms=["linkedin"])
    assert (await app.ask("PUT", campaign, "/post-formats/linkedin/inclusion", included=True))[0] == 200
    assert (await app.ask("POST", campaign, "/approve"))[0] == 200  # it is an edit, so it is looked at again
    _, page = await app.ask("GET", campaign)
    assert [r["platforms"] for r in page["schedule_runs"]] == [["x"], ["wordpress"]]
    code, answer = await app.schedule(campaign, [(pg.now + HOUR, ["x", "linkedin"]), (pg.now + 2 * HOUR, ["wordpress"])], "PUT")
    assert code == 200, answer
    await app.fire(campaign, "x,linkedin")
    assert sorted(app.posts) == ["linkedin", "x"] and (await app.state(campaign))[0] == "approved"


# ── Rows of the release before ───────────────────────────────────────────────


@pytest.mark.parametrize("result", [{"scheduled_platforms": ["x"]}, {"scheduled_platforms": []}, None])
async def test_a_schedule_of_the_old_release_goes_out(pg, app, result):
    at = pg.now - MINUTE
    campaign = await app.campaign(scheduled_at=at)
    job_id = await pg.job("scheduled_publish", "scheduled", campaign_id=campaign, result=result)  # and no time of its own
    await publish_catchup.scheduled_publish_catchup()
    assert sorted(app.posts) == (["x"] if result and result["scheduled_platforms"] else sorted(ALL))
    assert await app.state(campaign) == ("published", None) and (await pg.get(Job, job_id)).status == "complete"


async def test_a_schedule_of_the_old_release_can_be_split_and_cancelled(pg, app):
    at = pg.now + HOUR
    campaign = await app.campaign(scheduled_at=at)
    old = await pg.job("scheduled_publish", "scheduled", campaign_id=campaign, result={"scheduled_platforms": []})
    _, page = await app.ask("GET", campaign)
    assert [r["platforms"] for r in page["schedule_runs"]] == [[]]
    assert (await app.schedule(campaign, [(at, ["x"]), (at + HOUR, ["linkedin"])], "PUT"))[0] == 200
    assert await pg.get(Job, old) is None and set(await app.jobs(campaign)) == {"x", "linkedin"}
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "approved"


async def test_a_failure_of_the_old_release_does_not_count_in_a_new_schedule(pg, app):
    """A row without a schedule is one of its own, and its result was the Campaign's status already."""
    campaign = await app.campaign()
    await pg.job("publish", "failed", campaign_id=campaign, completed_at=pg.now - HOUR,
                 error_details=json.dumps({"x": "X returned 500: no"}))
    assert (await app.schedule(campaign, [(pg.now + HOUR, ["linkedin"])]))[0] == 200
    await app.fire(campaign, "linkedin")
    assert (await app.state(campaign))[0] == "published"


# ── At the same moment (Postgres) ────────────────────────────────────────────


@on_postgres
async def test_two_runs_that_fire_together_send_each_post_once(pg, app):
    campaign = await app.scheduled()
    jobs = await app.jobs(campaign)
    fired = {name: app.triggers.pop(str(jobs[name].id)) for name in ("x", "linkedin")}
    for name in fired:
        await app.comes_due(jobs[name])
    for name in fired:
        app.answers[name] = lambda: asyncio.sleep(0.2, "success")
    outcomes = await asyncio.gather(
        *(publish.run_publish(*trigger.args) for trigger in fired.values()), publish_catchup.scheduled_publish_catchup())
    assert len(app.posts) == len(set(app.posts)) >= 1 and "failed" not in outcomes
    for _ in range(3):  # what waited has a trigger, or the next catch-up finds it
        for job_id, trigger in list(app.triggers.items()):
            if trigger.at < utcnow() + MINUTE:
                app.triggers.pop(job_id)
                await publish.run_publish(*trigger.args)
        await publish_catchup.scheduled_publish_catchup()
    assert sorted(app.posts) == ["linkedin", "x"]
    assert await app.state(campaign) == ("approved", pg.now + 3 * HOUR)


@on_postgres
async def test_cancelling_as_a_run_fires_ends_one_way_or_the_other(pg, app):
    for _ in range(8):
        app.posts.clear()
        campaign = await app.scheduled((pg.now + HOUR, ["x"]), (pg.now + 2 * HOUR, ["linkedin"]))
        job = (await app.jobs(campaign))["x"]
        trigger = app.triggers.pop(str(job.id))
        await app.comes_due(job)
        outcome, (code, answer) = await asyncio.gather(
            publish.run_publish(*trigger.args), app.ask("DELETE", campaign, "/publish/schedule"))
        assert code == 200, answer
        assert "linkedin" not in app.posts and "linkedin" not in await app.jobs(campaign)
        if outcome == "refused":  # its job was gone
            assert app.posts == [] and await app.state(campaign) == ("approved", None)
        else:
            assert app.posts == ["x"] and await app.state(campaign) == ("published", None)


@on_postgres
async def test_two_changes_at_once_leave_one_schedule(pg, app):
    campaign = await app.scheduled()
    answers = await asyncio.gather(*(
        app.schedule(campaign, [(pg.now + n * HOUR, ["x"]), (pg.now + (n + 1) * HOUR, ["linkedin"])], "PUT")
        for n in (4, 6, 8)))
    assert [code for code, _ in answers] == [200] * 3
    jobs = await app.jobs(campaign)
    assert set(jobs) == {"x", "linkedin"} and set(app.triggers) == {str(j.id) for j in jobs.values()}
    assert await app.state(campaign) == ("approved", min(j.scheduled_at for j in jobs.values()))


@on_postgres
async def test_a_retry_and_a_run_at_the_same_moment(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    app.answers["x"] = lambda: asyncio.sleep(0.2, "success")
    outcome, (code, answer) = await asyncio.gather(
        app.fire(campaign, "linkedin"), app.ask("POST", campaign, "/publish/retry", platform="x"))
    assert code in (202, 409), answer
    for job_id, trigger in list(app.triggers.items()):
        if trigger.at < utcnow() + MINUTE:
            await publish.run_publish(*app.triggers.pop(job_id).args)
    if code == 409:
        assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    assert sorted(app.posts) == ["linkedin", "x"], outcome
    await app.fire(campaign, "wordpress")
    assert await app.state(campaign) == ("published", None)


# ── The lists ────────────────────────────────────────────────────────────────


# The filters of the list read JSONB, so they need Postgres.
async def _listed(app, **params):
    answer = await app.client.get("/campaigns", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


@on_postgres
async def test_each_post_shows_its_own_time_in_the_list_the_calendar_and_the_dashboard(pg, app):
    campaign = await app.scheduled()
    [row] = (await _listed(app, client_id=str(pg.client_id)))["items"]
    assert {p["platform"]: p["scheduled_at"][:19] for p in row["posts"]} == {
        "x": (pg.now + HOUR).isoformat()[:19], "linkedin": (pg.now + 2 * HOUR).isoformat()[:19]}
    # The calendar finds it by the time of any run, not only the next one.
    for n, found in ((0, 0), (1, 1), (2, 1), (5, 0)):
        day = {"from": _z(pg.now + n * HOUR - MINUTE), "to": _z(pg.now + n * HOUR + MINUTE)}
        page = await _listed(app, client_id=str(pg.client_id), **day)
        assert (page["total"], len(page["items"])) == (found, found), n
    dashboard = (await app.client.get(f"/clients/{pg.client_id}/dashboard")).json()
    rows = [(r["scheduled_at"][:19], sorted(r["platforms"])) for r in dashboard["going_out_next"]]
    assert rows == [((pg.now + n * HOUR).isoformat()[:19], [p]) for n, p in enumerate(ALL, 1)]

    await app.fire(campaign, "x")
    [row] = (await _listed(app, client_id=str(pg.client_id), status="scheduled"))["items"]
    by_platform = {p["platform"]: p for p in row["posts"]}
    assert by_platform["x"]["status"] == "published" and by_platform["linkedin"]["scheduled_at"]


# ── A post that may be live, in the lists ────────────────────────────────────


async def _around(pg, app, at, **params):
    """The Campaigns the calendar finds in the minutes around ``at``."""
    page = await _listed(app, client_id=str(pg.client_id), **{
        "from": _z(at - 2 * MINUTE), "to": _z(at + 2 * MINUTE)}, **params)
    assert page["total"] == len(page["items"])
    return {item["id"]: item for item in page["items"]}


async def _asks(pg, app, status="needs_review,partially_published,may_be_live"):
    """What "Waiting for review" in the calendar finds."""
    return [item["id"] for item in (await _listed(app, client_id=str(pg.client_id), status=status))["items"]]


@on_postgres
async def test_a_post_published_now_that_may_be_live_is_in_the_calendar_until_somebody_answers(pg, app):
    campaign, other = await app.campaign(), await app.campaign()
    app.answers.update(x="outcome_unknown", linkedin=REFUSED)
    assert (await app.ask("POST", campaign, "/publish", platforms=["x"]))[0] == 202
    assert (await app.ask("POST", other, "/publish", platforms=["linkedin"]))[0] == 202
    assert [(await app.state(c))[0] for c in (campaign, other)] == ["failed", "failed"]
    [job] = (await app.jobs(campaign)).values()

    found = await _around(pg, app, utcnow())
    assert set(found) == {str(campaign)}  # a plain failure is not in the calendar, as before
    row = found[str(campaign)]
    [post] = [p for p in row["posts"] if p["platform"] == "x"]
    assert post["sent_at"] == _z(job.started_at)
    assert post["status"] != "published" and not post["published_at"] and not row["published_at"]
    assert row["unknown_result_platforms"] == ["x"] and row["failed_platforms"] == []
    assert await _asks(pg, app) == [str(campaign)]
    assert set(await _asks(pg, app, "failed")) == {str(campaign), str(other)}  # no new filter
    assert not await _around(pg, app, pg.now - 5 * HOUR)

    assert (await app.ask("POST", campaign, "/publish/confirm-live", platform="x"))[0] == 200
    row = (await _around(pg, app, utcnow()))[str(campaign)]
    [post] = [p for p in row["posts"] if p["platform"] == "x"]
    assert post["status"] == "published" and post["published_at"] and not post["sent_at"]
    assert await _asks(pg, app) == [] and await _asks(pg, app, "failed") == [str(other)]


@on_postgres
async def test_the_attempt_on_the_post_says_when_it_was_sent(pg, app):
    """Not the time somebody had planned, and not when the job was closed."""
    sent = pg.now - 3 * HOUR
    campaign = await app.campaign(status=CampaignStatus.failed)
    await pg.add(CampaignPost(
        campaign_id=campaign, client_id=pg.client_id, platform="x", post_format="feed", content={}, media_refs=[],
        meta={"publish_attempt": {"step": "post", "started_at": sent.isoformat() + "+00:00"}}))
    await pg.job("scheduled_publish", "failed", campaign_id=campaign, scheduled_at=pg.now - 9 * HOUR,
                 started_at=pg.now - 2 * HOUR, completed_at=pg.now, error_details=json.dumps({"x": "outcome_unknown"}))
    row = (await _around(pg, app, sent))[str(campaign)]
    [post] = row["posts"]
    assert post["sent_at"] == _z(sent) and not post["published_at"]
    assert str(campaign) not in await _around(pg, app, pg.now)


@on_postgres
async def test_one_that_was_scheduled_and_one_of_a_removed_platform(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]))
    app.answers["x"] = "outcome_unknown"
    await app.fire(campaign, "x")
    assert (await app.state(campaign))[0] == "failed"
    assert set(await _around(pg, app, utcnow())) == {str(campaign)} and await _asks(pg, app) == [str(campaign)]
    # Not in this Campaign any more: nobody has to answer.
    await pg.change(Campaign, campaign, excluded_platforms=["x"])
    assert not await _around(pg, app, utcnow()) and await _asks(pg, app) == []


@on_postgres
async def test_another_persons_campaign_is_never_found(pg, app):
    from app.db.repositories.models import Client, User

    user = User(email=f"runs-{uuid.uuid4()}@example.com")
    brand = Client(user_id=user.id, name="Not mine")
    brand_id, user_id = brand.id, user.id
    await pg.add(user)
    await pg.add(brand)
    theirs = await pg.add(Campaign(client_id=brand_id, brain_dump="notes", status=CampaignStatus.failed, x_post="Hello"))
    job = await pg.job("publish", "failed", campaign_id=theirs, started_at=pg.now, completed_at=pg.now,
                       error_details=json.dumps({"x": "outcome_unknown"}))
    try:
        assert (await _listed(app, status="may_be_live"))["items"] == []
    finally:
        async with pg.sessions() as s:
            for model, row_id in ((Job, job), (Campaign, theirs), (Client, brand_id), (User, user_id)):
                await s.execute(sa.delete(model).where(model.id == row_id))
            await s.commit()


@pytest.mark.parametrize("platform", ["wordpress", "webflow", "github_pages"])
@pytest.mark.parametrize("result, failed, unknown", [("no", True, False), ("outcome_unknown", False, True)])
async def test_the_list_and_the_page_agree_about_a_blog_platform(pg, app, platform, result, failed, unknown):
    campaign = await app.campaign(status=CampaignStatus.failed)
    await pg.job("publish", "failed", campaign_id=campaign, started_at=pg.now, completed_at=pg.now,
                 error_details=json.dumps({"x": "outcome_unknown", platform: result}))
    [row] = (await _listed(app, client_id=str(pg.client_id)))["items"]
    _, page = await app.ask("GET", campaign)
    for key in ("failed_platforms", "unknown_result_platforms", "publish_failure_reason"):
        assert row[key] == page[key], key
    assert row["failed_platforms"] == ([platform] if failed else [])
    assert row["unknown_result_platforms"] == sorted(["x", *([platform] if unknown else [])])


@on_postgres
async def test_pages_and_totals_stay_right_and_the_number_of_queries_does_not_grow(pg, app):
    async def unknown():
        made = await app.campaign(status=CampaignStatus.failed)
        await pg.job("publish", "failed", campaign_id=made, started_at=pg.now, completed_at=pg.now,
                     error_details=json.dumps({"x": "outcome_unknown", "wordpress": "no"}))
        return str(made)

    queries = []
    engine = pg.sessions.kw["bind"].sync_engine

    def _count(*_):
        queries.append(1)

    async def counted(**params):
        queries.clear()
        page = await _listed(app, client_id=str(pg.client_id), status="needs_review,partially_published,may_be_live",
                             **{"from": _z(pg.now - HOUR), "to": _z(pg.now + HOUR)}, **params)
        return page, len(queries)

    sa.event.listen(engine, "before_cursor_execute", _count)
    try:
        made = {await unknown()}
        _, few = await counted()
        made |= {await unknown() for _ in range(6)}
        page, many = await counted()
        assert page["total"] == 7 and {item["id"] for item in page["items"]} == made
        assert many == few
        first, _ = await counted(per_page=4)
        second, _ = await counted(per_page=4, page=2)
        assert first["total"] == second["total"] == 7
        assert [len(p["items"]) for p in (first, second)] == [4, 3]
        assert {item["id"] for p in (first, second) for item in p["items"]} == made
    finally:
        sa.event.remove(engine, "before_cursor_execute", _count)


# ── One writer ───────────────────────────────────────────────────────────────


def test_only_one_function_writes_the_time_of_a_campaign():
    """Every place that writes a ``scheduled_at`` is named here. Those of a job or an article are not the Campaign's."""
    app_dir = Path(campaign_schedule.__file__).parents[1]
    found = {
        (path.name, *write)
        for path in app_dir.rglob("*.py")
        for write in _writes_of_a_time(ast.parse(path.read_text(encoding="utf-8")))
    }
    assert found == {
        ("campaign_schedule.py", "set_next_time", "campaign.scheduled_at"),
        ("campaign_schedule.py", "set_next_time", "job.scheduled_at"),
        ("campaign_schedule.py", "add_run", "job.scheduled_at"),
        ("publishing.py", "_move_to_one_time", "first.scheduled_at"),
        ("articles.py", "set_article_status", "article.scheduled_at"),
        ("articles.py", "set_article_schedule", "article.scheduled_at"),
        ("articles.py", "clear_article_schedule", "article.scheduled_at"),
        ("clients.py", "unlink_articles", "values(scheduled_at=)"),
    }
    assert "scheduled_at" not in CampaignPatch.model_fields  # the route copies its fields to the Campaign


def _writes_of_a_time(tree, where="module"):
    for node in ast.iter_child_nodes(tree):
        inside = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
        if isinstance(node, ast.Attribute) and node.attr == "scheduled_at" and isinstance(node.ctx, ast.Store):
            yield where, ast.unparse(node)
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            named = any(keyword.arg == "scheduled_at" for keyword in node.keywords)
            if named and name in ("values", "Campaign", "Job"):
                yield where, f"{name}(scheduled_at=)"
            if name == "setattr" and "scheduled_at" in ast.unparse(node):
                yield where, "setattr"
        yield from _writes_of_a_time(node, inside)
