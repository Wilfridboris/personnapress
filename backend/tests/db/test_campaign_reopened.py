"""New times for a Campaign whose last publish is over (Story 36-6a): the posts that are not out can still be scheduled.

The Campaign goes back to the state it has while some posts are out and others wait. On SQLite and on Postgres.
"""
import asyncio
import json
import logging
import uuid

import pytest
from fastapi import HTTPException

from app.db.repositories.models import Article, Campaign, CampaignPost, CampaignStatus, Job, utcnow
from app.services.publish_results import PASSED_IN_REVIEW
from app.workers import publish
from tests.db.test_article_schedule_postgres import on_postgres
from tests.db.test_campaign_runs import (  # noqa: F401
    HOUR,
    MINUTE,
    REFUSED,
    _listed,
    _z,
    app,
    triggers,
)
from tests.db.test_campaign_runs_edges import LOST, _delete_article, _github, _two
from tests.db.test_safe_restarts import pg  # noqa: F401
from tests.mcp.real_app import router

pytestmark = pytest.mark.filterwarnings("ignore")


async def _fire(pg, app, *platforms):  # noqa: F811
    """The time of the waiting run for these platforms comes."""
    [job_id] = [key for key, trigger in app.triggers.items() if trigger.args[2] == list(platforms)]
    trigger = app.triggers.pop(job_id)
    await pg.change(Job, uuid.UUID(job_id), scheduled_at=utcnow() - MINUTE)
    return await publish.run_publish(*trigger.args)


async def _x_is_out(app, *runs):  # noqa: F811
    """X went out at its time and the rest was unscheduled."""
    campaign = await app.scheduled(*runs)
    await app.fire(campaign, "x")
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    return campaign


async def _page(app, campaign):  # noqa: F811
    """What the page and the list say about the results, without the times of change."""
    detail = (await app.ask("GET", campaign))[1]
    formats = (await app.ask("GET", campaign, "/post-formats"))[1]["posts"]
    return (
        {k: detail[k] for k in ("status", "scheduled_at", "schedule_runs", "published_platforms", "failed_platforms",
                                "unknown_result_platforms", "with_blog", "article_status")},
        {post["platform"]: (post["status"], post["publish_error"]) for post in formats},
    )


@pytest.mark.parametrize("blog", ["out", "hidden", "deleted"])
async def test_the_rest_gets_new_times_after_it_was_unscheduled(pg, app, blog):
    campaign = await _x_is_out(app)
    article = await app.article(campaign)
    if blog == "hidden":
        await pg.change(Article, article.id, status="hidden")
    elif blog == "deleted":
        await _delete_article(pg, article)
    at = pg.now + 5 * HOUR
    code, answer = await app.schedule(campaign, [(at, ["linkedin"]), (at + HOUR, ["wordpress"])])
    assert code == 200 and [r["platforms"] for r in answer["runs"]] == [["linkedin"], ["wordpress"]], answer
    assert await app.state(campaign) == ("approved", at)
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["published_platforms"], detail["failed_platforms"], detail["with_blog"]) == (["x"], [], False)

    await _fire(pg, app, "linkedin")
    assert await app.state(campaign) == ("approved", at + HOUR)
    await _fire(pg, app, "wordpress")
    assert app.posts == ["x", "linkedin", "wordpress"] and await app.state(campaign) == ("published", None)
    after = await app.article(campaign)
    assert (after and after.status.value) == {"out": "published", "hidden": "hidden", "deleted": None}[blog]


async def test_the_old_request_takes_what_is_left(pg, app):
    campaign, at = await _x_is_out(app), _z(pg.now + 5 * HOUR)
    code, answer = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=at)
    assert code == 200 and sorted(answer["runs"][0]["platforms"]) == ["linkedin", "wordpress"], answer
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    code, answer = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=at, platforms=["linkedin"])
    assert code == 200 and answer["runs"][0]["platforms"] == ["linkedin"]
    await _fire(pg, app, "linkedin")
    assert app.posts == ["x", "linkedin"] and (await app.state(campaign))[0] == "published"


@pytest.mark.parametrize("body, code", [
    ({"platforms": ["x"]}, "ALREADY_POSTED"), ({"platforms": ["linkedin", "x"]}, "ALREADY_POSTED"),
    ({"runs": [["x"]]}, "ALREADY_POSTED"), ({}, "ALREADY_POSTED"),
])
async def test_what_is_out_gets_no_time(pg, app, body, code):
    campaign = await _x_is_out(app)
    at = _z(pg.now + 5 * HOUR)
    if not body:
        assert (await app.ask("POST", campaign, "/publish", platforms=["linkedin", "wordpress"]))[0] == 202
    if "runs" in body:
        body = {"runs": [{"scheduled_at": at, "platforms": names} for names in body["runs"]]}
    else:
        body = {**body, "scheduled_at": at}
    before = await _page(app, campaign)
    status, error = await app.ask("POST", campaign, "/publish/schedule", **body)
    assert (status, error["code"]) == (409, code), error
    assert await _page(app, campaign) == before and app.triggers == {}


async def test_an_unknown_result_gets_no_time_and_the_others_do(pg, app):
    campaign, at = await app.campaign(), _z(pg.now + 5 * HOUR)
    app.answers.update(wordpress=LOST, linkedin=REFUSED)
    assert (await app.ask("POST", campaign, "/publish"))[0] == 202
    app.answers.clear()
    assert (await app.state(campaign))[0] == "partially_published"
    for body in ({"platforms": ["wordpress"]}, {"platforms": ["linkedin", "wordpress"]}):
        code, error = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=at, **body)
        assert (code, error["code"], error["detail"]["platforms"]) == (409, "OUTCOME_UNKNOWN", ["wordpress"])
    code, answer = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=at)
    assert code == 200 and answer["runs"][0]["platforms"] == ["linkedin"]
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["status"], detail["unknown_result_platforms"]) == ("approved", ["wordpress"])
    # The person answers while LinkedIn waits, and unschedules LinkedIn after that.
    assert (await app.ask("POST", campaign, "/publish/confirm-live", platform="wordpress"))[0] == 200
    assert (await app.state(campaign))[0] == "approved"
    await _fire(pg, app, "linkedin")
    assert app.posts == ["x", "linkedin"] and (await app.state(campaign))[0] == "published"


async def test_only_unknown_results_left(pg, app):
    campaign = await app.campaign()
    app.answers["linkedin"] = "outcome_unknown"
    assert (await app.ask("POST", campaign, "/publish"))[0] == 202
    code, error = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=_z(pg.now + HOUR))
    assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN") and (await app.state(campaign))[0] == "partially_published"


async def test_a_failed_post_gets_a_new_time(pg, app):
    campaign = await app.campaign()
    app.answers.update(linkedin=REFUSED, wordpress=REFUSED)
    assert (await app.ask("POST", campaign, "/publish"))[0] == 202
    assert (await app.state(campaign))[0] == "partially_published" and await app.article(campaign) is None
    app.answers.clear()
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]))[0] == 200
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["status"], detail["failed_platforms"]) == ("approved", ["linkedin", "wordpress"])
    # The one without a new time keeps its Retry, the one that waits has none.
    code, error = await app.ask("POST", campaign, "/publish/retry", platform="linkedin")
    assert (code, error["code"]) == (409, "PUBLISH_SCHEDULED")
    assert (await app.ask("POST", campaign, "/publish/retry", platform="wordpress"))[0] == 202
    assert (await app.state(campaign))[0] == "approved"
    await _fire(pg, app, "linkedin")
    assert app.posts == ["x", "wordpress", "linkedin"] and await app.state(campaign) == ("published", None)
    assert (await app.article(campaign)).status.value == "published"


async def test_what_an_ended_schedule_came_to_still_counts(pg, app):
    """Its runs were settled. While another post waits, the page and the list show them, and LinkedIn has its Retry."""
    campaign = await app.scheduled(*_two(pg))
    await app.fire(campaign, "x")
    app.answers["linkedin"] = REFUSED
    await app.fire(campaign, "linkedin")
    app.answers.clear()
    assert (await app.state(campaign))[0] == "partially_published"
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
    jobs = (await app.jobs(campaign)).values()
    assert len({job.result["schedule_id"] for job in jobs}) == 1 and not any(job.result.get("settled") for job in jobs)
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["published_platforms"], detail["failed_platforms"]) == (["x"], ["linkedin"])
    if pg.sessions.kw["bind"].dialect.name == "postgresql":
        [row] = (await _listed(app, client_id=str(pg.client_id)))["items"]
        assert {p["platform"]: p["status"] for p in row["posts"]} == {"x": "published", "linkedin": "failed"}
    assert (await app.ask("POST", campaign, "/publish/retry", platform="linkedin"))[0] == 202
    await _fire(pg, app, "wordpress")
    assert app.posts == ["x", "linkedin", "wordpress"] and (await app.state(campaign))[0] == "published"


async def test_a_new_time_does_not_hide_an_older_failure(pg, app):
    campaign = await app.campaign()
    app.answers["linkedin"] = REFUSED
    assert (await app.ask("POST", campaign, "/publish", platforms=["x", "linkedin"]))[0] == 202
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
    await _fire(pg, app, "wordpress")
    assert (await app.state(campaign))[0] == "partially_published"
    assert (await app.ask("GET", campaign))[1]["failed_platforms"] == ["linkedin"]


async def test_publish_now_first_and_schedule_more_later(pg, app):
    """X, then LinkedIn, each published now. A plain Post has no row, and both stay in the list."""
    campaign = await app.campaign()
    for platform in ("x", "linkedin"):
        assert (await app.ask("POST", campaign, "/publish", platforms=[platform]))[0] == 202
    before = await _page(app, campaign)
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["status"], detail["published_platforms"]) == ("approved", ["linkedin", "x"])
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    assert await _page(app, campaign) == before
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
    await _fire(pg, app, "wordpress")
    assert app.posts == ["x", "linkedin", "wordpress"] and await app.state(campaign) == ("published", None)


@pytest.mark.parametrize("was", ["published", "partially_published", "failed", "published on GitHub"])
@pytest.mark.parametrize("changed", [False, True])
async def test_cancelling_brings_back_what_it_was(pg, app, monkeypatch, was, changed):
    campaign = await app.campaign()
    if was != "published":
        app.answers["linkedin"] = REFUSED
    if was.startswith("published on") or was == "failed":
        app.answers["x"] = REFUSED
    assert (await app.ask("POST", campaign, "/publish", platforms=["x", "linkedin"]))[0] == 202
    if was == "published on GitHub":
        await _github(pg, monkeypatch, campaign)
    app.answers.clear()
    before = await _page(app, campaign)
    assert before[0]["status"] == was.split()[0]
    for _ in range(2):  # and again
        assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
        assert (await app.state(campaign))[0] == "approved"
        if changed:
            code, answer = await app.schedule(campaign, [(pg.now + 7 * HOUR, ["wordpress"])], "PUT")
            assert code == 200, answer
        code, answer = await app.ask("DELETE", campaign, "/publish/schedule")
        assert (code, answer["status"]) == (200, before[0]["status"])
        assert await _page(app, campaign) == before and app.triggers == {}


@pytest.mark.parametrize("was, answers, status", [
    ("published", {}, "published"), ("published", {"linkedin": REFUSED}, "partially_published"),
    ("failed", {}, "partially_published"), ("failed", {"linkedin": REFUSED}, "failed"),
])
async def test_cancelling_after_one_of_the_new_runs(pg, app, was, answers, status):
    campaign = await app.campaign()
    if was == "failed":
        app.answers["x"] = REFUSED
    assert (await app.ask("POST", campaign, "/publish", platforms=["x"]))[0] == 202
    app.answers.clear()
    app.answers.update(answers)
    assert (await app.schedule(campaign, _two(pg, "linkedin", "wordpress")))[0] == 200
    await _fire(pg, app, "linkedin")
    assert (await app.state(campaign))[0] == "approved"
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == status
    failed = (await app.ask("GET", campaign))[1]["failed_platforms"]
    assert failed == sorted(["linkedin"] * bool(answers) + ["x"] * (was == "failed"))


async def test_a_blog_unscheduled_with_the_posts_stays_hidden_until_a_post_goes_out(pg, app):
    campaign = await app.scheduled(*_two(pg))
    blog = await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(pg.now + 9 * HOUR))
    assert blog[0] == 200
    await app.fire(campaign, "x")
    await app.ask("DELETE", campaign, "/publish/schedule")
    for _ in range(2):
        assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]))[0] == 200
        assert (await app.ask("GET", campaign))[1]["with_blog"] is True
        assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
        assert (await app.article(campaign)).status.value == "hidden"
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]))[0] == 200
    await _fire(pg, app, "linkedin")
    assert (await app.article(campaign)).status.value == "published"


@pytest.mark.parametrize("status", ["pending_approval", "rejected"])
async def test_what_nobody_approved_gets_no_time(pg, app, status):
    campaign = await _x_is_out(app)
    await pg.change(Campaign, campaign, status=status)
    code, error = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])])
    assert (code, error["code"]) == (400, "INVALID_STATUS_TRANSITION") and app.triggers == {}


async def test_the_checks_of_every_schedule_hold_and_change_nothing(pg, app, monkeypatch):
    campaign = await _x_is_out(app)
    before = await _page(app, campaign)
    app.violations.append({"platform": "linkedin", "post_format": "feed", "messages": ["Too long."]})
    code, error = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])])
    assert (code, error["code"]) == (422, "FORMAT_VALIDATION_FAILED")
    app.violations.clear()
    code, error = await app.schedule(campaign, [(pg.now - HOUR, ["linkedin"])])
    assert code == 400 and "future" in error["message"]
    await app.disconnect("linkedin")
    code, error = await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])])
    assert (code, error["code"]) == (422, "PLATFORM_NOT_CONNECTED")
    await app.connect("linkedin")

    async def ended(*_):
        raise HTTPException(status_code=402, detail={"error": {"code": "TRIAL_EXPIRED", "message": "", "detail": {}}})

    monkeypatch.setattr(router("publishing"), "check_trial_not_expired", ended)
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]))[0] == 402
    assert app.triggers == {} and await _page(app, campaign) == before


async def test_nothing_is_scheduled_while_a_post_goes_out(pg, app):
    campaign = await _x_is_out(app)
    app.answers["linkedin"] = "processing"
    assert (await app.ask("POST", campaign, "/publish", platforms=["linkedin"]))[0] == 202
    for body in ({"platforms": ["linkedin"]}, {"platforms": ["wordpress"]}, {}):
        code, error = await app.ask("POST", campaign, "/publish/schedule", scheduled_at=_z(pg.now + 5 * HOUR), **body)
        assert (code, error["code"]) == (409, "PUBLISH_IN_PROGRESS"), body
    assert app.triggers == {}


async def test_an_edit_holds_the_new_runs_until_it_is_approved(pg, app):
    campaign = await _x_is_out(app)
    code, error = await app.ask("PATCH", campaign, linkedin_post="Changed")
    assert code in (400, 409, 422), error  # a published Campaign cannot be edited
    assert (await app.schedule(campaign, _two(pg, "linkedin", "wordpress")))[0] == 200
    assert (await app.ask("PATCH", campaign, linkedin_post="Changed"))[0] == 200
    assert (await app.state(campaign))[0] == "pending_approval"
    trigger = next(t for t in app.triggers.values() if t.args[2] == ["linkedin"])
    kept = uuid.UUID(trigger.args[0])
    await pg.change(Job, kept, scheduled_at=utcnow() - MINUTE)
    assert await publish.run_publish(*trigger.args) == "held" and app.posts == ["x"]
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, "approved", ["linkedin"])
    await _fire(pg, app, "wordpress")
    assert (await app.state(campaign))[0] == "partially_published" and app.posts == ["x", "wordpress"]


async def test_rejecting_it_drops_the_new_runs(pg, app):
    campaign = await _x_is_out(app)
    assert (await app.schedule(campaign, _two(pg, "linkedin", "wordpress")))[0] == 200
    assert (await app.ask("PATCH", campaign, linkedin_post="Changed"))[0] == 200
    assert (await app.ask("POST", campaign, "/reject", reason="no"))[0] == 200
    assert await app.state(campaign) == ("rejected", None) and app.triggers == {}


async def test_the_jobs_of_an_older_release(pg, app):
    """They have no schedule and say nothing about the Blog, which somebody deleted."""
    campaign = await app.campaign()
    for platform in ("x", "linkedin"):
        await app.ask("POST", campaign, "/publish", platforms=[platform])
    for job in (await app.jobs(campaign)).values():
        await pg.change(Job, job.id, result={"targets": job.result["targets"]})
    await _delete_article(pg, await app.article(campaign))
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["wordpress"])]))[0] == 200
    assert (await app.ask("GET", campaign))[1]["published_platforms"] == ["linkedin", "x"]
    await _fire(pg, app, "wordpress")
    assert await app.article(campaign) is None and (await app.state(campaign))[0] == "published"


async def test_a_campaign_published_on_github_only(pg, app, monkeypatch):
    campaign = await app.campaign()
    await _github(pg, monkeypatch, campaign)
    assert (await app.state(campaign))[0] == "published"
    article = await app.article(campaign)
    if article is not None:
        await _delete_article(pg, article)
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["x"])]))[0] == 200
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["x"])]))[0] == 200
    await _fire(pg, app, "x")
    assert (await app.state(campaign))[0] == "published" and await app.article(campaign) is None


# ── Two at the same time ─────────────────────────────────────────────────────


@on_postgres
async def test_two_schedules_at_once(pg, app):
    campaign = await _x_is_out(app)
    answers = await asyncio.gather(*(
        app.schedule(campaign, [(pg.now + n * HOUR, ["linkedin"]), (pg.now + (n + 1) * HOUR, ["wordpress"])])
        for n in (4, 6, 8)))
    assert sorted(code for code, _ in answers) == [200, 400, 400], answers
    assert {a["code"] for code, a in answers if code == 400} == {"ALREADY_SCHEDULED"} and len(app.triggers) == 2
    await _fire(pg, app, "linkedin")
    await _fire(pg, app, "wordpress")
    assert app.posts == ["x", "linkedin", "wordpress"] and await app.state(campaign) == ("published", None)


@on_postgres
@pytest.mark.parametrize("other", ["retry", "publish"])
async def test_a_schedule_and_a_publish_at_once(pg, app, other):
    for _ in range(6):
        app.posts.clear()
        app.answers.clear()
        campaign = await app.campaign()
        if other == "retry":
            app.answers["linkedin"] = REFUSED
        assert (await app.ask("POST", campaign, "/publish", platforms=["x", "linkedin"] if other == "retry" else ["x"]))[0] == 202
        app.answers.clear()
        path, body = ("/publish/retry", {"platform": "linkedin"}) if other == "retry" else ("/publish", {"platforms": ["linkedin"]})
        (one, said), (two, told) = await asyncio.gather(
            app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]), app.ask("POST", campaign, path, **body))
        assert (one, two) in ((200, 409), (409, 202)), (said, told)
        if one == 200:
            await _fire(pg, app, "linkedin")
        assert app.posts == ["x", "linkedin"] and app.triggers == {}
        assert await app.state(campaign) == ("published", None)


# ── What other pages say ─────────────────────────────────────────────────────


@on_postgres
async def test_the_list_and_the_calendar(pg, app):
    campaign = await app.campaign()
    for platform in ("x", "linkedin"):
        await app.ask("POST", campaign, "/publish", platforms=[platform])
    client = str(pg.client_id)

    async def found(status):
        return [item["id"] for item in (await _listed(app, client_id=client, status=status))["items"]]

    assert (await found("published"), await found("scheduled")) == ([str(campaign)], [])
    at = pg.now + 5 * HOUR
    assert (await app.schedule(campaign, [(at, ["wordpress"])]))[0] == 200
    assert (await found("published"), await found("scheduled"), await found("approved")) == ([], [str(campaign)], [])
    [row] = (await _listed(app, client_id=client))["items"]
    assert {p["platform"]: p["status"] for p in row["posts"]} == {"x": "published", "linkedin": "published"}
    around = {"from": _z(at - MINUTE), "to": _z(at + MINUTE)}
    assert (await _listed(app, client_id=client, **around))["total"] == 1
    sent = {"from": _z(utcnow() - 5 * MINUTE), "to": _z(utcnow() + 5 * MINUTE)}
    assert (await _listed(app, client_id=client, **sent))["total"] == 1


@pytest.mark.parametrize("status, shown", [("approved", True), ("pending_approval", False)])
async def test_the_dashboard_lists_only_what_goes_out(pg, app, status, shown):
    campaign = await app.scheduled(*_two(pg))
    code, _ = await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(pg.now + 9 * HOUR))
    assert code == 200
    await pg.change(Campaign, campaign, status=status)
    rows = (await app.client.get(f"/clients/{pg.client_id}/dashboard")).json()["going_out_next"]
    assert [r["platforms"] for r in rows] == ([["x"], ["linkedin"], ["headless"]] if shown else [])


async def test_opening_a_campaign_without_a_publish_logs_nothing(pg, app, caplog):
    campaign = await app.campaign()
    with caplog.at_level(logging.WARNING):
        assert (await app.ask("GET", campaign, "/post-formats"))[0] == 200
        assert (await app.ask("GET", campaign))[0] == 200
    assert [r for r in caplog.records if "last publish job" in r.getMessage()] == []


@pytest.mark.parametrize("row", [False, True])
async def test_a_post_that_was_never_begun_says_why(pg, app, row):
    """Also a post with a row, which nothing was tried for."""
    campaign = await app.scheduled(*_two(pg, "linkedin", "x"))
    if row:
        await pg.add(CampaignPost(
            campaign_id=campaign, client_id=pg.client_id, platform="linkedin", post_format="feed",
            content={"text": "Hello"}, meta={}, media_refs=[]))
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    await app.comes_due((await app.jobs(campaign))["linkedin"])
    assert (await app.ask("POST", campaign, "/approve"))[1]["dropped_platforms"] == ["linkedin"]
    errors = {p["platform"]: p["publish_error"] for p in (await app.ask("GET", campaign, "/post-formats"))[1]["posts"]}
    assert errors == {"linkedin": PASSED_IN_REVIEW, "x": None}


@pytest.mark.parametrize("then", ["scheduled", "published"])
async def test_a_blog_whose_own_time_passed_in_review_does_not_follow_the_posts(pg, app, then):
    campaign = await app.scheduled((pg.now + 5 * HOUR, ["x"]))
    await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(pg.now + HOUR))
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    article = await app.article(campaign)
    await pg.change(type(article), article.id, scheduled_at=utcnow() - MINUTE)
    assert (await app.ask("POST", campaign, "/approve"))[0] == 200
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["article_unscheduled_reason"], detail["with_blog"]) == ("time_passed", False)
    if then == "scheduled":
        await _fire(pg, app, "x")
    else:
        await app.ask("DELETE", campaign, "/publish/schedule")
        assert (await app.ask("POST", campaign, "/publish", platforms=["x"]))[0] == 202
    article = await app.article(campaign)
    assert (article.status.value, article.unscheduled_reason) == ("hidden", "time_passed")
    # The person decides.
    assert (await app.ask("POST", campaign, "/publish-headless"))[0] == 200
    assert (await app.article(campaign)).status.value == "published"


async def test_the_publish_after_it_was_reopened_knows_what_is_out(pg, app):
    """The run for LinkedIn never touches X, although the Campaign is Approved again."""
    campaign = await _x_is_out(app)
    assert (await app.schedule(campaign, [(pg.now + 5 * HOUR, ["linkedin"])]))[0] == 200
    [job] = [j for j in (await app.jobs(campaign)).values() if j.status == "scheduled"]
    await pg.change(Job, job.id, result={**job.result, "scheduled_platforms": ["x", "linkedin"]})
    [trigger] = app.triggers.values()
    app.triggers.clear()
    await app.comes_due(job)
    assert await publish.run_publish(*trigger.args) == "sent" and app.posts == ["x", "linkedin"]
    assert json.loads((await pg.get(Job, job.id)).error_details) == {"x": "already_published", "linkedin": "success"}
