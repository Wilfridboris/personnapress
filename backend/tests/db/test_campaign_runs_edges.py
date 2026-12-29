"""What a schedule with several times does at its edges (Story 36-6a).

Reviews, cut-off runs, a lost answer, the Blog, WordPress.com, and what the page and the lists are told.
Uses the routes, the worker and the database of ``test_campaign_runs``.
"""
import json
import time
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa

from app.core.security import encrypt_credential
from app.db.repositories.jobs import note_on_job
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    CampaignStatus,
    Job,
    PlatformConnection,
    utcnow,
)
from app.services import campaign_schedule, publishing
from app.services.publish_results import publish_result_message
from app.workers import publish, publish_catchup, publish_continuation
from tests.db.test_article_schedule_postgres import on_postgres
from tests.db.test_campaign_runs import (  # noqa: F401
    ALL,
    HOUR,
    MINUTE,
    REFUSED,
    _asks,
    _listed,
    _times,
    _z,
    app,
    ends_after,
    triggers,
)
from tests.db.test_safe_restarts import TOO_LATE, pg  # noqa: F401

pytestmark = pytest.mark.filterwarnings("ignore")
PASSED = (
    "The time of this post had passed when the Campaign was approved, so it was not sent. Retry to post it now."
)
LOST = httpx.ReadTimeout("no answer")


def _two(pg, first="x", second="linkedin"):  # noqa: F811
    return (pg.now + HOUR, [first]), (pg.now + 2 * HOUR, [second])


async def _results(app, campaign, name):  # noqa: F811
    return json.loads((await app.jobs(campaign))[name].error_details or "{}")


async def _delete_article(pg, article):  # noqa: F811
    async with pg.sessions() as s:
        await s.execute(sa.delete(ArticleRevision).where(ArticleRevision.article_id == article.id))
        await s.execute(sa.delete(Article).where(Article.id == article.id))
        await s.commit()


async def _github(pg, monkeypatch, campaign):  # noqa: F811
    """The Blog of the Campaign is committed to GitHub."""
    if not hasattr(pg, "github"):
        pg.github = await pg.add(PlatformConnection(
            client_id=pg.client_id, platform="github_pages", encrypted_credentials=encrypt_credential(
                json.dumps({"installation_token": "t", "repo_full_name": "me/site"}))))
    monkeypatch.setattr(publish, "_refresh_token_if_needed", AsyncMock(side_effect=lambda cred, *_: cred))
    monkeypatch.setattr(publish, "generate_github_post_file", AsyncMock(return_value=("a.md", "text", "post", "Title")))
    monkeypatch.setattr(publish.github_integration, "create_file_commit", AsyncMock(return_value="abc"))
    job = await pg.job("github_publish", "pending", campaign_id=campaign)
    await publish.publish_github_job(job, campaign, "commit")


# ── Which name WordPress has ─────────────────────────────────────────────────


@pytest.fixture
def wordpress_com(app):  # noqa: F811
    async def only():
        await app.disconnect("wordpress")
        await app.connect("wordpress-com")

    return only


@pytest.mark.parametrize("how", ["runs", "one time", "put", "now"])
async def test_a_wordpress_com_site_is_named_wordpress_by_the_page(pg, app, wordpress_com, how):
    await wordpress_com()
    at = pg.now + HOUR
    if how == "now":
        campaign = await app.campaign()
        assert (await app.ask("POST", campaign, "/publish", platforms=["x", "wordpress"]))[0] == 202
    else:
        campaign = await app.campaign() if how != "put" else await app.scheduled((at, ["x"]))
        if how == "one time":
            code, answer = await app.ask(
                "POST", campaign, "/publish/schedule", scheduled_at=_z(at), platforms=["x", "wordpress"])
        else:
            code, answer = await app.schedule(campaign, [(at, ["x", "wordpress"])], "PUT" if how == "put" else "POST")
        assert code == 200 and answer["runs"][0]["platforms"] == ["x", "wordpress-com"], answer
        assert await app.fire(campaign, "x,wordpress-com") == "sent"
    assert sorted(app.posts) == ["wordpress-com", "x"] and (await app.state(campaign))[0] == "published"


async def test_a_schedule_stored_with_the_other_name_goes_out(pg, app, wordpress_com):
    campaign = await app.scheduled((pg.now + HOUR, ["x", "wordpress"]))
    await wordpress_com()
    assert await app.fire(campaign, "x,wordpress") == "sent"
    assert sorted(app.posts) == ["wordpress-com", "x"]
    assert set(await _results(app, campaign, "x,wordpress")) == {"x", "wordpress-com"}


async def _switch(app, old, new, both=False):  # noqa: F811
    if not both:
        await app.disconnect(old)
    await app.connect(new)


_SWITCHES = pytest.mark.parametrize("old, new, both", [
    ("wordpress", "wordpress-com", False), ("wordpress-com", "wordpress", False), ("wordpress-com", "wordpress", True),
])


async def _lost_on(pg, app, name, *others):  # noqa: F811
    """A Campaign whose article went to ``name``, and nobody knows if it arrived."""
    if name == "wordpress-com":
        await _switch(app, "wordpress", name)
    app.answers[name] = LOST
    campaign = await app.campaign()
    assert (await app.ask("POST", campaign, "/publish", platforms=["wordpress", *others]))[0] == 202
    app.answers.clear()
    app.posts.clear()
    return campaign


@_SWITCHES
@pytest.mark.parametrize("asked", ["wordpress", "wordpress-com"])
async def test_an_article_that_may_be_live_is_not_sent_to_the_other_wordpress(pg, app, old, new, both, asked):
    campaign = await _lost_on(pg, app, old)
    await _switch(app, old, new, both)
    code, error = await app.ask("POST", campaign, "/publish/retry", platform=asked)
    assert (code, error["code"], error["detail"]["platforms"]) == (409, "OUTCOME_UNKNOWN", [old]) and app.posts == []
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["status"], detail["unknown_result_platforms"]) == ("failed", [old])

    assert (await app.ask("POST", campaign, "/publish/confirm-live", platform=asked))[0] == 200
    detail = (await app.ask("GET", campaign))[1]
    assert (detail["status"], detail["unknown_result_platforms"], app.posts) == ("published", [], [])


@_SWITCHES
@pytest.mark.parametrize("answer", ["success", "failure"])
async def test_posting_it_again_on_the_other_wordpress_closes_the_question(pg, app, old, new, both, answer):
    # Another publish ended after it, so more than one job holds the lost answer.
    if old == "wordpress-com":
        await _switch(app, "wordpress", old)
    campaign = await app.scheduled(*_two(pg, "wordpress"))
    app.answers.update({old: LOST, "linkedin": REFUSED})
    await app.fire(campaign, old)
    await app.fire(campaign, "linkedin")
    app.answers.clear()
    await _switch(app, old, new, both)
    assert (await app.ask("GET", campaign))[1]["unknown_result_platforms"] == [old]
    if answer == "failure":
        app.answers[new] = REFUSED
    code, _ = await app.ask("POST", campaign, "/publish/retry", platform="wordpress", post_again_anyway=True)
    assert code == 202 and app.posts == ([new] if answer == "success" else [])
    detail = (await app.ask("GET", campaign))[1]
    assert detail["unknown_result_platforms"] == [] and old not in detail["failed_platforms"]
    assert (new in detail["published_platforms"]) is (answer == "success")
    app.answers.clear()
    if answer == "failure":  # an ordinary failure now, on the new site
        assert (await app.ask("POST", campaign, "/publish/retry", platform="wordpress"))[0] == 202
        assert app.posts == [new]
    assert (await app.ask("POST", campaign, "/publish/retry", platform="linkedin"))[0] == 202
    assert (await app.state(campaign))[0] == "published"


@_SWITCHES
async def test_no_other_way_sends_it_to_the_other_wordpress(pg, app, old, new, both):
    campaign = await _lost_on(pg, app, old, "x")
    await _switch(app, old, new, both)
    # Publishing to more platforms is for a published Campaign: one from before the unknown results had a status.
    await pg.change(Campaign, campaign, status="published")
    for more in ({"platforms": ["wordpress"]}, {}):
        code, error = await app.ask("POST", campaign, "/publish", **more)
        assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN"), more
    # An Approved Campaign: a schedule, a change of it, and one that was made before the switch.
    app.answers["x"] = app.answers["linkedin"] = REFUSED
    waits = await app.campaign()
    at = pg.now + HOUR
    assert (await app.schedule(waits, [(at, ["x"]), (at + HOUR, ["linkedin"])]))[0] == 200
    await app.fire(waits, "x")
    job = (await app.jobs(waits))["x"]
    await pg.change(Job, job.id, error_details=json.dumps({"x": "no", old: "outcome_unknown"}))
    code, error = await app.schedule(waits, [(at, ["wordpress", "linkedin"])], "PUT")
    assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN")
    waiting = (await app.jobs(waits))["linkedin"]
    await pg.change(Job, waiting.id, result={**waiting.result, "scheduled_platforms": ["linkedin", new]})
    app.answers.clear()
    assert await app.fire(waits, f"linkedin,{new}" if f"linkedin,{new}" in await app.jobs(waits) else f"{new},linkedin") == "sent"
    assert app.posts == ["linkedin"]
    detail = (await app.ask("GET", waits))[1]
    assert (detail["status"], detail["unknown_result_platforms"]) == ("partially_published", [old])


async def test_a_failure_on_the_site_before_does_not_count_after_the_switch(pg, app, wordpress_com):
    campaign = await app.scheduled(*_two(pg, "wordpress"))
    app.answers["wordpress"] = REFUSED
    await app.fire(campaign, "wordpress")
    await wordpress_com()
    app.answers.clear()
    code, answer = await app.schedule(campaign, [(pg.now + HOUR, ["wordpress"]), (pg.now + 2 * HOUR, ["linkedin"])], "PUT")
    assert code == 200, answer
    await app.fire(campaign, "wordpress-com")
    await app.fire(campaign, "linkedin")
    assert app.posts == ["wordpress-com", "linkedin"] and await app.state(campaign) == ("published", None)


async def test_the_own_site_comes_first_when_both_are_connected(pg, app):
    await app.connect("wordpress-com")
    campaign = await app.scheduled((pg.now + HOUR, ["wordpress"]))
    await app.fire(campaign, "wordpress")
    assert app.posts == ["wordpress"] and (await app.state(campaign))[0] == "published"


async def test_retry_and_it_is_live_know_both_names(pg, app, wordpress_com):
    await wordpress_com()
    campaign, other = await app.scheduled(*_two(pg, "wordpress")), await app.scheduled(*_two(pg, "wordpress"))
    app.answers["wordpress-com"] = REFUSED
    await app.fire(campaign, "wordpress-com")
    app.answers["wordpress-com"] = LOST
    await app.fire(other, "wordpress-com")
    app.answers.clear()
    assert (await app.ask("POST", campaign, "/publish/retry", platform="wordpress"))[0] == 202
    assert app.posts == ["wordpress-com"]
    code, answer = await app.ask("POST", other, "/publish/confirm-live", platform="wordpress")
    assert (code, answer["platform"]) == (200, "wordpress-com") and app.posts == ["wordpress-com"]


@pytest.mark.parametrize("now", [True, False])
async def test_a_named_platform_without_a_connection_says_so(pg, app, now):
    """Also when it is the only publish: a post never goes missing without a word."""
    campaign = await app.campaign()
    if now:
        await app.disconnect("linkedin")
        assert (await app.ask("POST", campaign, "/publish", platforms=["x", "linkedin"]))[0] == 202
        name = "x"
    else:
        assert (await app.schedule(campaign, [(pg.now + HOUR, ["x", "linkedin"])]))[0] == 200
        await app.disconnect("linkedin")
        name = "x,linkedin"
        await app.fire(campaign, name)
    results = await _results(app, campaign, name)
    assert results["x"] == "success" and "Connect LinkedIn, then retry." in results["linkedin"]
    assert app.posts == ["x"] and (await app.state(campaign))[0] == "partially_published"
    _, page = await app.ask("GET", campaign)
    assert page["failed_platforms"] == ["linkedin"]


async def test_a_late_run_of_a_disconnected_platform_says_so(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x", "linkedin"]))
    [job] = (await app.jobs(campaign)).values()
    app.triggers.clear()
    await app.disconnect("linkedin")
    await app.comes_due(job, ago=30 * HOUR)
    await publish_catchup.scheduled_publish_catchup()
    results = await _results(app, campaign, "x,linkedin")
    assert results["x"] == TOO_LATE and "Connect LinkedIn, then retry." in results["linkedin"]


# ── An answer that never came, and an error after it ─────────────────────────


@pytest.mark.parametrize("platform", ["wordpress", "wordpress-com"])
async def test_a_blog_whose_answer_was_lost_may_be_live(pg, app, wordpress_com, platform, monkeypatch):
    if platform == "wordpress-com":
        await wordpress_com()
    campaign = await app.scheduled(*_two(pg, platform))
    app.answers[platform] = LOST
    await app.fire(campaign, platform)
    assert await _results(app, campaign, platform) == {platform: "outcome_unknown"}
    code, error = await app.ask("POST", campaign, "/publish/retry", platform=platform)
    assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN") and "If the article is there" in error["message"]
    # Sent again on purpose, and lost again.
    assert (await app.ask("POST", campaign, "/publish/retry", platform=platform, post_again_anyway=True))[0] == 202
    _, page = await app.ask("GET", campaign)
    assert page["unknown_result_platforms"] == [platform] and page["failed_platforms"] == []
    app.answers.clear()
    assert (await app.ask("POST", campaign, "/publish/retry", platform=platform, post_again_anyway=True))[0] == 202
    assert app.posts == [platform]
    _, page = await app.ask("GET", campaign)
    assert page["published_platforms"] == [platform] and page["unknown_result_platforms"] == []


@pytest.mark.parametrize("retried", [False, True])
async def test_an_error_after_the_posts_are_out_does_not_lose_them(app, monkeypatch, retried):
    campaign = await app.scheduled()
    if retried:
        app.answers["x"] = REFUSED
        await app.fire(campaign, "x")
        app.answers.clear()
    monkeypatch.setattr(publishing, "_clear_marks_after_success", AsyncMock(side_effect=RuntimeError("gone")))
    if retried:
        assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    else:
        await app.fire(campaign, "x")
    assert await _results(app, campaign, "x") == {"x": "success"}
    code, _ = await app.ask("POST", campaign, "/publish/retry", platform="x")
    assert code >= 400 and app.posts == ["x"]


async def test_a_post_sent_before_the_publish_broke_off_may_be_live(pg, app, monkeypatch):
    """Even when the error comes where nobody expects one: it is not offered for a plain retry."""
    campaign = await app.scheduled((pg.now + HOUR, ["x", "linkedin"]))

    def _breaks(exc):
        raise RuntimeError("cannot say why")

    app.answers["x"] = LOST
    monkeypatch.setattr(publishing, "failure_result", _breaks)
    await app.fire(campaign, "x,linkedin")
    assert await _results(app, campaign, "x,linkedin") == {"x": "outcome_unknown", "linkedin": "interrupted"}
    code, error = await app.ask("POST", campaign, "/publish/retry", platform="x")
    assert (code, error["code"]) == (409, "OUTCOME_UNKNOWN")


@pytest.mark.parametrize("several", [True, False])
async def test_a_publish_that_never_got_to_a_post_can_be_retried(pg, app, monkeypatch, several):
    campaign = await app.scheduled(*(_two(pg) if several else [(pg.now + HOUR, ["x", "linkedin"])]))
    name = "x" if several else "x,linkedin"
    real, broken = publishing.get_last_publish_results, [1]

    async def _breaks(db, campaign_id):
        if broken:
            raise RuntimeError(f"no database {broken.pop()}")
        return await real(db, campaign_id)

    monkeypatch.setattr(publishing, "get_last_publish_results", _breaks)
    assert await app.fire(campaign, name) == "failed" and app.posts == []
    results = await _results(app, campaign, name)
    _, page = await app.ask("GET", campaign)
    if several:  # its post says what happened, while the other one waits
        assert results == {"x": "Unexpected error: RuntimeError"} and page["failed_platforms"] == ["x"]
    else:
        assert set(results) == {"general"} and page["publish_failure_reason"]
    assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    assert app.posts == ["x"]
    if not several:  # LinkedIn did not go out, and nobody says that it did
        assert (await app.state(campaign))[0] == "partially_published"
        _, page = await app.ask("GET", campaign)
        assert page["failed_platforms"] == ["linkedin"]
        assert (await app.ask("POST", campaign, "/publish/retry", platform="linkedin"))[0] == 202
        assert (await app.state(campaign))[0] == "published"


async def test_the_reason_of_a_whole_run_is_kept_at_its_post(pg, app, monkeypatch):
    campaign = await app.scheduled(*_two(pg))
    monkeypatch.setattr(publish, "dispatch_publish", AsyncMock(return_value={"general": "Something is missing."}))
    await app.fire(campaign, "x")
    assert await _results(app, campaign, "x") == {"x": "Something is missing."}


# ── What the merge keeps ─────────────────────────────────────────────────────


@pytest.mark.parametrize("earlier, own, removed, merged", [
    ([{"x": "success"}], {"x": "X returned 500: no"}, (), {"x": "success"}),
    ([{"x": "no"}], {"x": "success"}, (), {"x": "success"}),
    ([{"x": "no"}], {"x": "skipped"}, (), {"x": "no"}),
    ([{"x": "outcome_unknown"}], {"x": "already_publishing"}, (), {"x": "outcome_unknown"}),
    ([{"x": "no"}], {"x": "other"}, (), {"x": "other"}),
    ([{}], {"x": "skipped"}, (), {"x": "skipped"}),
    ([{"x": "no", "linkedin": "success"}], {}, ("x", "linkedin"), {"linkedin": "success"}),
    ([{"x": "outcome_unknown"}], {}, ("x",), {"x": "outcome_unknown"}),
    ([{"general": "Stopped.", "error": "gone", "x": "success"}], {"linkedin": "success"}, (),
     {"x": "success", "linkedin": "success"}),
    ([{"x": "success"}], {"general": "Stopped."}, (), {"x": "success", "general": "Stopped."}),
])
def test_what_is_known_of_each_post_over_the_runs(earlier, own, removed, merged):
    assert campaign_schedule.merge_results(earlier, own, removed) == merged


# ── The end of a run ─────────────────────────────────────────────────────────


async def test_a_run_does_not_settle_the_campaign_while_another_publish_is_open(pg, app):
    campaign = await app.scheduled((pg.now + HOUR, ["x"]))
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    other = await pg.job("publish", "in_progress", campaign_id=campaign)
    app.answers.clear()
    await app.goes_on(campaign, "x")
    assert (await app.state(campaign))[0] == "approved"
    job = (await app.jobs(campaign))["x"]
    assert job.status == "complete" and not job.result.get("settled")
    assert (await pg.get(Job, other)).status == "in_progress"


async def test_a_removed_platform_does_not_make_its_run_fail(pg, app):
    """The run worked for every post it still has, so its Blog follows."""
    campaign = await app.scheduled((pg.now + HOUR, ["x", "linkedin"]), (pg.now + 2 * HOUR, ["wordpress"]))
    app.answers["linkedin"] = "processing"
    await app.fire(campaign, "x,linkedin")
    job = await ends_after(pg, app, campaign, {"excluded_platforms": ["x"]}, {"x": "no", "linkedin": "success"})
    assert job.status == "complete" and await app.article(campaign) is not None


@pytest.mark.parametrize("how", ["next run", "retry", "confirm", "github"])
async def test_a_blog_somebody_deleted_is_not_written_again(pg, app, how, monkeypatch):
    campaign = await app.scheduled()
    app.answers["x"] = {"confirm": "outcome_unknown", "retry": REFUSED}.get(how, "success")
    await app.fire(campaign, "x")
    await app.fire(campaign, "linkedin")
    await _delete_article(pg, await app.article(campaign))
    app.answers.clear()
    if how in ("confirm", "retry"):
        code, answer = await app.ask(
            "POST", campaign, "/publish/confirm-live" if how == "confirm" else "/publish/retry", platform="x")
        assert code in (200, 202), answer
    elif how == "github":
        await _github(pg, monkeypatch, campaign)
    await app.fire(campaign, "wordpress")
    assert await app.article(campaign) is None and (await app.state(campaign))[0] == "published"


async def test_a_new_publish_after_the_schedule_brings_the_blog_again(pg, app):
    """As before: what a person publishes anew takes the Blog along. Only the same schedule never does it twice."""
    campaign = await app.scheduled((pg.now + HOUR, ["x"]))
    await app.fire(campaign, "x")
    await _delete_article(pg, await app.article(campaign))
    assert (await app.ask("POST", campaign, "/publish", platforms=["linkedin"]))[0] == 202
    assert app.posts == ["x", "linkedin"] and await app.article(campaign) is not None


async def test_a_retry_in_the_job_that_wrote_the_blog_leaves_the_blog_alone(pg, app):
    """The note is on the job itself."""
    campaign = await app.campaign()
    app.answers["linkedin"] = REFUSED
    assert (await app.ask("POST", campaign, "/publish", platforms=["x", "linkedin"]))[0] == 202
    [job] = (await app.jobs(campaign)).values()
    assert await app.article(campaign) is None
    async with pg.sessions() as s:  # as after a run that worked
        row = await s.get(Job, job.id)
        note_on_job(row, "blog_written", True)
        s.add(row)
        await s.commit()
    app.answers.clear()
    assert (await app.ask("POST", campaign, "/publish/retry", platform="linkedin"))[0] == 202
    assert (await app.state(campaign))[0] == "published" and await app.article(campaign) is None


async def _held_back(pg, app, *more):  # noqa: F811
    """X went out while the Campaign waited for review, so its Blog did not follow yet."""
    campaign = await app.scheduled(*_two(pg), *more)
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    await ends_after(pg, app, campaign, {"status": CampaignStatus.pending_approval}, {"x": "success"})
    assert await app.article(campaign) is None and (await app.state(campaign))[0] == "pending_approval"
    app.answers.clear()
    return campaign


@pytest.mark.parametrize("then", ["cancelled", "too late", "refused", "in review"])
async def test_a_blog_that_was_held_back_follows_in_the_end(pg, app, then):
    campaign = await _held_back(pg, app)
    if then == "in review":  # cancelled first, approved afterwards
        assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "pending_approval"
        assert await app.article(campaign) is None
        code, answer = await app.ask("POST", campaign, "/approve")
        assert (code, answer["status"], answer["dropped_platforms"]) == (200, "published", [])
        assert await app.article(campaign) is not None
        return
    assert (await app.ask("POST", campaign, "/approve"))[1]["status"] == "approved"
    assert await app.article(campaign) is None
    if then == "cancelled":
        assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    elif then == "too late":
        job = (await app.jobs(campaign))["linkedin"]
        app.triggers.clear()
        await app.comes_due(job, ago=30 * HOUR)
        await publish_catchup.scheduled_publish_catchup()
        assert (await app.state(campaign))[0] == "partially_published"
    else:
        app.answers["linkedin"] = REFUSED
        await app.fire(campaign, "linkedin")
        assert (await app.state(campaign))[0] == "partially_published"
    assert (await app.article(campaign)).status.value == "published"


@pytest.mark.parametrize("then", ["next run", "next run fails", "cancelled", "too late", "rejected and restored"])
@pytest.mark.parametrize("by", ["posts", "github"])
async def test_an_edit_right_after_the_results_does_not_go_live(pg, app, monkeypatch, then, by):
    """The text changes between the commit of the results and the Blog. It goes live once somebody approved it."""
    campaign = await app.scheduled(*_two(pg))
    real = campaign_schedule.write_blog

    async def _after_an_edit(*args):
        monkeypatch.setattr(campaign_schedule, "write_blog", real)
        change = {"x_post": "Changed"} if by == "github" else {"blog_html": "<h1>Changed</h1>"}
        answer = await app.client.patch(f"/campaigns/{campaign}", json=change)
        assert (answer.status_code, answer.json()["status"]) == (200, "pending_approval")
        await real(*args)

    monkeypatch.setattr(campaign_schedule, "write_blog", _after_an_edit)
    if by == "github":
        await _github(pg, monkeypatch, campaign)
    else:
        await app.fire(campaign, "x")
    assert campaign_schedule.write_blog is real
    assert await app.article(campaign) is None and (await app.state(campaign))[0] == "pending_approval"

    jobs = await app.jobs(campaign)
    if then == "too late":
        for name in {"x", "linkedin"} & set(jobs):
            if jobs[name].status == "scheduled":
                await app.comes_due(jobs[name])
    if then == "rejected and restored":
        assert (await app.ask("POST", campaign, "/reject", reason="no"))[0] == 200
        await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    assert (await app.ask("POST", campaign, "/approve"))[0] == 200
    if then == "next run fails":
        app.answers["linkedin"] = app.answers["x"] = REFUSED
    if then.startswith("next run"):
        assert await app.article(campaign) is None
        for name in ("x", "linkedin"):
            if (await app.jobs(campaign))[name].status == "scheduled":
                await app.fire(campaign, name)
    elif then == "cancelled":
        assert (await app.ask("DELETE", campaign, "/publish/schedule"))[0] == 200
    article = await app.article(campaign)
    assert article is not None and article.title == ("Hello" if by == "github" else "Changed") and article.status.value == "published"


async def test_a_blog_with_its_own_time_does_not_go_live_when_everything_is_cancelled(pg, app):
    campaign = await app.scheduled()
    at = pg.now + 9 * HOUR
    assert (await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(at)))[0] == 200
    await app.fire(campaign, "x")
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "published"
    blog = await app.article(campaign)
    assert blog.status.value == "hidden" and blog.scheduled_at is None


async def test_a_late_run_waits_while_another_publish_is_open(pg, app):
    campaign = await app.scheduled(*_two(pg))
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    job = (await app.jobs(campaign))["linkedin"]
    app.triggers.clear()
    await app.comes_due(job, ago=30 * HOUR)
    await publish_catchup.scheduled_publish_catchup()
    assert (await pg.get(Job, job.id)).status == "scheduled"
    app.answers.clear()
    await app.goes_on(campaign, "x")
    await publish_catchup.scheduled_publish_catchup()
    assert json.loads((await pg.get(Job, job.id)).error_details) == {"x": "success", "linkedin": TOO_LATE}


# ── Cancelled, approved late ─────────────────────────────────────────────────


async def test_cancelling_the_rest_waits_for_the_open_run_with_the_status(pg, app):
    campaign = await app.scheduled()
    await app.fire(campaign, "x")
    app.answers["linkedin"] = "processing"
    await app.fire(campaign, "linkedin")
    code, answer = await app.ask("DELETE", campaign, "/publish/schedule")
    assert (code, answer["status"], answer["publishing"]) == (200, "approved", True)
    app.answers["linkedin"] = REFUSED
    await app.goes_on(campaign, "linkedin")
    assert await app.state(campaign) == ("partially_published", None)


@pytest.mark.parametrize("fails, status", [(False, "published"), (True, "partially_published")])
async def test_a_blog_on_github_counts_when_the_rest_is_cancelled(pg, app, monkeypatch, fails, status):
    campaign = await app.scheduled(*_two(pg))
    if fails:
        app.answers["x"] = REFUSED
        await app.fire(campaign, "x")
    await _github(pg, monkeypatch, campaign)
    assert (await app.state(campaign))[0] == "approved"
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == status


async def test_a_live_blog_counts_when_the_rest_is_cancelled(pg, app):
    campaign, other = await app.scheduled(*_two(pg)), await app.scheduled(*_two(pg))
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    for one in (campaign, other):
        assert (await app.ask("POST", one, "/publish-headless"))[0] == 200
    assert (await app.ask("DELETE", campaign, "/publish/schedule"))[1]["status"] == "partially_published"
    # With no post tried yet, all of them can still be scheduled.
    assert (await app.ask("DELETE", other, "/publish/schedule"))[1]["status"] == "approved"


async def test_an_approval_that_comes_too_late_names_what_it_dropped(pg, app):
    """Their posts say so and can be retried, now and after the last one."""
    campaign = await app.scheduled()
    await app.fire(campaign, "x")
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    jobs = await app.jobs(campaign)
    await app.comes_due(jobs["linkedin"])
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, "approved", ["linkedin"])
    detail = (await app.ask("GET", campaign))[1]
    assert detail["failed_platforms"] == ["linkedin"]
    formats = (await app.ask("GET", campaign, "/post-formats"))[1]["posts"]
    assert {state["platform"]: state["publish_error"] for state in formats} == {"x": None, "linkedin": PASSED}
    assert publish_result_message("linkedin", PASSED) == PASSED
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    await app.comes_due(jobs["wordpress"])
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, "partially_published", ["wordpress"])
    assert await app.state(campaign) == ("partially_published", None) and app.triggers == {} and app.posts == ["x"]
    assert sorted((await app.ask("GET", campaign))[1]["failed_platforms"]) == ["linkedin", "wordpress"]
    for name in ("linkedin", "wordpress"):
        assert (await app.ask("POST", campaign, "/publish/retry", platform=name))[0] == 202
    assert app.posts == ["x", "linkedin", "wordpress"] and (await app.state(campaign))[0] == "published"


@pytest.mark.parametrize("how", ["retry", "new time", "left alone"])
async def test_a_dropped_post_while_others_wait(pg, app, how):
    """Nothing is out yet, and LinkedIn still waits. The Campaign never counts as published without X."""
    campaign = await app.scheduled(*_two(pg))
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    await app.comes_due((await app.jobs(campaign))["x"])
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, "approved", ["x"])
    assert (await app.state(campaign)) == ("approved", pg.now + 2 * HOUR) and len(app.triggers) == 1
    if how == "retry":
        assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    elif how == "new time":
        assert (await app.schedule(campaign, _two(pg), "PUT"))[0] == 200
        trigger = next(t for t in app.triggers.values() if t.args[2] == ["x"])
        app.triggers.pop(trigger.args[0])
        await pg.change(Job, uuid.UUID(trigger.args[0]), scheduled_at=utcnow() - MINUTE)
        assert await publish.run_publish(*trigger.args) == "sent"
    await app.fire(campaign, "linkedin")
    done = ("partially_published", ["linkedin"]) if how == "left alone" else ("published", ["x", "linkedin"])
    assert ((await app.state(campaign))[0], app.posts) == done


async def test_nothing_out_and_every_time_passed_starts_over(pg, app):
    campaign = await app.scheduled(*_two(pg))
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    app.answers.clear()
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    await app.comes_due((await app.jobs(campaign))["linkedin"])
    answer = (await app.ask("POST", campaign, "/approve"))[1]
    assert (answer["status"], answer["dropped_platforms"]) == ("approved", ["linkedin"])
    assert set(await app.jobs(campaign)) == {"x"}
    code, answer = await app.schedule(campaign, _two(pg))
    assert code == 200, answer


@pytest.mark.parametrize("out", ["github", "blog"])
async def test_a_dropped_post_after_the_blog_went_out(pg, app, monkeypatch, out):
    campaign = await app.scheduled(*_two(pg))
    if out == "github":
        await _github(pg, monkeypatch, campaign)
    else:
        app.answers["x"] = REFUSED
        await app.fire(campaign, "x")
        assert (await app.ask("POST", campaign, "/publish-headless"))[0] == 200
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    for job in (await app.jobs(campaign)).values():
        if job.status == "scheduled":
            await app.comes_due(job)
    answer = (await app.ask("POST", campaign, "/approve"))[1]
    assert answer["status"] == "partially_published" and "linkedin" in answer["dropped_platforms"]
    assert sorted((await app.ask("GET", campaign))[1]["failed_platforms"]) == ["linkedin", "x"]


async def test_an_approval_that_drops_a_run_for_every_platform_names_them(pg, app):
    campaign = await app.campaign(excluded_platforms=["linkedin"])
    assert (await app.ask("POST", campaign, "/publish/schedule", scheduled_at=_z(pg.now + HOUR)))[0] == 200
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    await app.comes_due((await app.jobs(campaign))["all"])
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["status"], answer["dropped_platforms"]) == (200, "approved", ["wordpress", "x"])


async def test_a_run_that_only_waits_behind_a_video_is_not_dropped(pg, app):
    campaign = await app.scheduled(*_two(pg))
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    jobs = await app.jobs(campaign)
    await pg.change(Job, jobs["x"].id, started_at=pg.now - 9 * MINUTE)
    await app.comes_due(jobs["linkedin"])
    await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
    code, answer = await app.ask("POST", campaign, "/approve")
    assert (code, answer["dropped_platforms"]) == (200, []) and "linkedin" in await app.jobs(campaign)
    app.answers.clear()
    await app.goes_on(campaign, "x")
    app.triggers.clear()
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["x", "linkedin"] and await app.state(campaign) == ("published", None)


@pytest.mark.parametrize("how", ["late approval", "cancelled"])
async def test_failures_of_every_run_stay_on_the_page(pg, app, how):
    campaign = await app.scheduled()
    app.answers.update(x=REFUSED, linkedin=REFUSED)
    await app.fire(campaign, "x")
    await app.fire(campaign, "linkedin")
    if how == "cancelled":
        await app.ask("DELETE", campaign, "/publish/schedule")
    else:
        await pg.change(Campaign, campaign, status=CampaignStatus.pending_approval)
        await app.comes_due((await app.jobs(campaign))["wordpress"])
        await app.ask("POST", campaign, "/approve")
    assert (await app.state(campaign))[0] == "approved"
    _, page = await app.ask("GET", campaign)
    assert page["failed_platforms"] == ["linkedin", "x"]


async def test_what_a_person_confirmed_settles_the_schedule(pg, app):
    """The next schedule is one of its own then."""
    campaign = await app.scheduled(*_two(pg))
    app.answers["x"] = "outcome_unknown"
    await app.fire(campaign, "x")
    await app.ask("DELETE", campaign, "/publish/schedule")
    assert (await app.state(campaign))[0] == "approved"
    code, answer = await app.ask("POST", campaign, "/publish/confirm-live", platform="x")
    assert (code, answer["campaign_status"]) == (200, "published")
    assert (await app.jobs(campaign))["x"].result.get("settled") and await app.article(campaign) is not None


# ── A run that was cut off ───────────────────────────────────────────────────


async def _sweep(pg):  # noqa: F811
    import sys

    async with pg.sessions() as s:
        return await publish_continuation._close_interrupted_jobs(
            s, time.time(), sys.modules["app.scheduler.scheduler"].scheduler)


async def _cut_off(pg, app, campaign, name, **fields):  # noqa: F811
    job = (await app.jobs(campaign))[name]
    app.triggers.pop(str(job.id), None)
    await pg.change(Job, job.id, status="in_progress", scheduled_at=pg.now - 2 * HOUR, started_at=pg.now - 2 * HOUR,
                    created_at=pg.now - 3 * HOUR, result={**job.result, "targets": name.split(",")}, **fields)
    return job


async def test_the_blog_follows_a_run_that_was_cut_off_after_its_posts(pg, app):
    campaign = await app.scheduled(*_two(pg))
    job = await _cut_off(pg, app, campaign, "x", error_details=json.dumps({"x": "success"}))
    assert await _sweep(pg) == 1
    assert (await pg.get(Job, job.id)).status == "complete" and (await app.state(campaign))[0] == "approved"
    assert await app.article(campaign) is not None


async def test_the_others_go_out_after_a_run_that_was_cut_off(pg, app):
    campaign = await app.scheduled()
    job = await _cut_off(pg, app, campaign, "x")
    assert await app.fire(campaign, "linkedin") == "held"  # as long as nobody closed it
    assert await _sweep(pg) == 1
    assert json.loads((await pg.get(Job, job.id)).error_details) == {"x": "outcome_unknown"}
    [again] = [app.triggers.pop(key) for key, trigger in list(app.triggers.items()) if trigger.args[2] == ["linkedin"]]
    assert await publish.run_publish(*again.args) == "sent"
    await app.fire(campaign, "wordpress")
    assert app.posts == ["linkedin", "wordpress"] and (await app.state(campaign))[0] == "partially_published"


async def _strand(pg, job, campaign, platform, *, also):  # noqa: F811
    """The video of this platform was left behind by its job. The sweep fails it."""
    leg = await pg.add(CampaignPost(
        campaign_id=campaign, client_id=pg.client_id, platform=platform, post_format="video", content={}, media_refs=[],
        meta={"publish_progress": [{"step": "upload"}]}))
    async with pg.sessions() as s:
        row, legs = await s.get(Job, job), [await s.get(CampaignPost, leg)]
        assert {**json.loads(row.error_details or "{}"), **also}
        await publish_continuation._fail_stranded_legs(s, row, campaign, legs)


@pytest.fixture
def leg_writers(monkeypatch):
    """These edit a JSON column with a Postgres operator."""
    for name in ("set_publish_failure", "clear_publish_meta"):
        monkeypatch.setattr(publish_continuation, name, AsyncMock())


async def test_an_old_video_that_was_left_behind_does_not_change_a_newer_result(pg, app, leg_writers):
    campaign = await app.campaign(status=CampaignStatus.published)
    old = await pg.job("publish", "complete", campaign_id=campaign, age=9 * HOUR, completed_at=pg.now - 9 * HOUR,
                       error_details=json.dumps({"linkedin": "processing"}))
    await pg.job("publish", "complete", campaign_id=campaign, age=HOUR, completed_at=pg.now - HOUR,
                 error_details=json.dumps({"x": "success"}))
    await _strand(pg, old, campaign, "linkedin", also={"linkedin": ""})
    assert (await app.state(campaign))[0] == "published"
    row = await pg.get(Job, old)
    assert row.status == "failed" and "was not posted" in json.loads(row.error_details)["linkedin"]


async def test_the_blog_follows_when_a_video_was_left_behind(pg, app, leg_writers):
    """Its run is closed again, and an earlier one worked while the Campaign waited for review."""
    campaign = await _held_back(pg, app)
    assert (await app.ask("POST", campaign, "/approve"))[0] == 200
    app.answers["linkedin"] = "processing"
    await app.fire(campaign, "linkedin")
    job = (await app.jobs(campaign))["linkedin"]
    await pg.change(Job, job.id, status="complete", completed_at=utcnow())
    await _strand(pg, job.id, campaign, "linkedin", also={"linkedin": ""})
    assert (await app.state(campaign))[0] == "partially_published" and await app.article(campaign) is not None


# ── Moving ───────────────────────────────────────────────────────────────────


async def test_the_list_on_the_job_counts_and_not_that_of_an_old_trigger(app):
    campaign = await app.scheduled()
    job = (await app.jobs(campaign))["linkedin"]
    app.triggers.clear()
    await app.comes_due(job)
    assert await publish.run_publish(str(job.id), str(campaign), ["x"]) == "sent"
    assert app.posts == ["linkedin"]


@pytest.mark.parametrize("answer", ["processing", "success"])
async def test_one_time_never_names_a_post_that_goes_out_or_is_out(pg, app, answer):
    campaign, at = await app.scheduled(), pg.now + 7 * HOUR
    app.answers["x"] = answer
    await app.fire(campaign, "x")
    code, answer_ = await app.ask("PUT", campaign, "/publish/schedule", scheduled_at=_z(at), platforms=["x"])
    assert (code, answer_["code"]) == (409, "PUBLISH_IN_PROGRESS" if answer == "processing" else "ALREADY_POSTED")
    code, answer_ = await app.ask(
        "PUT", campaign, "/publish/schedule", scheduled_at=_z(at), platforms=["x", "linkedin"])
    assert code == 200 and _times(answer_) == [(_z(at), ["linkedin"])], answer_


async def test_one_time_for_every_platform_names_the_rest_in_plain_words(pg, app):
    campaign, at = await app.scheduled(), pg.now + 7 * HOUR
    await app.fire(campaign, "x")
    code, answer = await app.ask("PUT", campaign, "/publish/schedule", scheduled_at=_z(at), platforms=[])
    assert code == 200 and _times(answer) == [(_z(at), ["linkedin", "wordpress"])], answer
    [trigger] = app.triggers.values()
    assert [str(p) for p in trigger.args[2]] == ["linkedin", "wordpress"]


async def test_new_times_while_a_post_is_being_published(pg, app):
    campaign = await app.scheduled()
    app.answers["x"] = "processing"
    await app.fire(campaign, "x")
    at = pg.now + 6 * HOUR
    code, error = await app.schedule(campaign, [(at, ["x"]), (at + HOUR, ["linkedin"])], "PUT")
    assert (code, error["code"], error["detail"]) == (409, "PUBLISH_IN_PROGRESS", {"platforms": ["x"]})
    code, answer = await app.schedule(campaign, [(at, ["linkedin"]), (at + HOUR, ["wordpress"])], "PUT")
    assert code == 200 and _times(answer) == [(_z(at), ["linkedin"]), (_z(at + HOUR), ["wordpress"])], answer
    app.answers.clear()
    await app.goes_on(campaign, "x")
    await app.fire(campaign, "linkedin")
    await app.fire(campaign, "wordpress")
    assert app.posts == list(ALL) and await app.state(campaign) == ("published", None)


async def test_a_move_that_was_not_saved_does_not_delay_the_post(pg, app):
    """The trigger has the new time already, the job still the old one."""
    campaign = await app.scheduled((pg.now + HOUR, ["x"]))
    [job] = (await app.jobs(campaign)).values()
    campaign_schedule.register(job, at=pg.now + 9 * HOUR)
    await app.comes_due(job)
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["x"]
    # One that is about to fire is left to it.
    campaign = await app.scheduled((pg.now + HOUR, ["linkedin"]))
    [job] = (await app.jobs(campaign)).values()
    campaign_schedule.register(job, at=utcnow() + timedelta(seconds=20))
    await app.comes_due(job)
    await publish_catchup.scheduled_publish_catchup()
    assert app.posts == ["x"]


async def test_the_next_time_knows_an_old_row_next_to_a_new_one(pg, app):
    at = pg.now + 3 * HOUR
    campaign = await app.campaign(scheduled_at=at)
    old = await pg.job("scheduled_publish", "scheduled", campaign_id=campaign, result={"scheduled_platforms": ["x"]})
    async with pg.sessions() as s:
        row = await campaign_schedule.lock_campaign(s, campaign)
        await campaign_schedule.add_run(s, row, campaign_schedule.Run(at + HOUR, ["linkedin"]), str(uuid.uuid4()))
        assert await campaign_schedule.set_next_time(s, row) == at
        await s.commit()
    assert (await pg.get(Job, old)).scheduled_at == at and (await app.state(campaign))[1] == at


# ── What the page and the lists are told ─────────────────────────────────────


async def test_the_page_says_whether_the_blog_goes_with_the_posts(pg, app):
    async def with_blog(campaign):
        return (await app.ask("GET", campaign))[1]["with_blog"]

    campaign = await app.campaign()
    assert await with_blog(campaign) is None  # nothing waits
    runs = list(_two(pg))
    assert (await app.schedule(campaign, runs, with_blog=False))[0] == 200
    assert await with_blog(campaign) is False
    assert (await app.schedule(campaign, runs, "PUT"))[0] == 200
    assert await with_blog(campaign) is False  # it stays as somebody chose it
    assert (await app.ask("PUT", campaign, "/publish/schedule", scheduled_at=_z(pg.now + HOUR)))[0] == 200
    assert await with_blog(campaign) is False
    assert (await app.schedule(campaign, runs, "PUT", with_blog=True))[0] == 200
    assert await with_blog(campaign) is True
    assert (await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(pg.now + 9 * HOUR)))[0] == 200
    assert await with_blog(campaign) is False  # it has a time of its own

    without = await app.scheduled(blog_html=None)
    assert await with_blog(without) is False
    done = await app.scheduled()
    await app.fire(done, "x")
    assert await with_blog(done) is False  # it is live
    await _delete_article(pg, await app.article(done))
    assert await with_blog(done) is False  # and once deleted it stays away


@pytest.mark.parametrize("by_hand", [True, False])
async def test_a_blog_that_lost_its_time_goes_with_the_posts_unless_a_person_took_it_away(pg, app, by_hand):
    campaign = await app.scheduled(*_two(pg))
    assert (await app.ask("POST", campaign, "/publish-headless", scheduled_at=_z(pg.now + 9 * HOUR)))[0] == 200
    await pg.change(Article, (await app.article(campaign)).id, scheduled_at=None,
                    unscheduled_reason="by_hand" if by_hand else None)
    says = (await app.ask("GET", campaign))[1]["with_blog"]
    await app.fire(campaign, "x")
    assert says is (not by_hand) and ((await app.article(campaign)).status.value == "published") is says


async def test_the_page_names_the_posts_that_are_being_published(pg, app):
    async def going_out(campaign):
        return (await app.ask("GET", campaign))[1]["publishing_platforms"]

    campaign = await app.scheduled((pg.now + HOUR, ["x", "linkedin"]), (pg.now + 2 * HOUR, ["wordpress"]))
    assert await going_out(campaign) == []
    seen = []

    async def looks():
        if not on_a_file(pg):
            seen.append(await going_out(campaign))
        return "processing"

    app.answers["x"] = looks
    await app.fire(campaign, "x,linkedin")
    assert seen in ([], [["linkedin", "x"]])
    assert await going_out(campaign) == ["x"]  # LinkedIn is out, the video of X is not
    app.answers.clear()
    await app.goes_on(campaign, "x,linkedin")
    assert await going_out(campaign) == []

    app.answers["wordpress"] = REFUSED
    await app.fire(campaign, "wordpress")
    job = (await app.jobs(campaign))["wordpress"]
    await pg.change(Job, job.id, status="pending", error_details=json.dumps({"x": "success", "wordpress": "retrying"}))
    assert await going_out(campaign) == ["wordpress"]


def on_a_file(pg):  # noqa: F811
    return pg.sessions.kw["bind"].dialect.name == "sqlite"


async def test_a_post_that_does_not_fit_is_named(pg, app):
    app.violations.append({"platform": "linkedin", "post_format": "feed", "messages": ["LinkedIn is too long."]})
    for path, body in (
        ("/publish/schedule", {"runs": [{"scheduled_at": _z(pg.now + HOUR), "platforms": ["x", "linkedin"]}]}),
        ("/publish", {}),
    ):
        code, error = await app.ask("POST", await app.campaign(), path, **body)
        assert (code, error["code"], error["detail"]) == (422, "FORMAT_VALIDATION_FAILED", {"platforms": ["linkedin"]})
        assert error["violations"] == app.violations


@on_postgres
@pytest.mark.parametrize("more", [{"platform": "x"}, {"post_format": "feed"}, {"source": "notes"}])
@pytest.mark.parametrize("result", ["waits", "unknown"])
async def test_a_range_together_with_another_filter(pg, app, more, result):
    campaign = await app.scheduled()
    around = {"from": _z(pg.now), "to": _z(pg.now + 5 * HOUR)}
    if result == "unknown":
        app.answers["x"] = "outcome_unknown"
        await app.fire(campaign, "x")
        around = {"from": _z(utcnow() - MINUTE), "to": _z(utcnow() + MINUTE)}
    page = await _listed(app, client_id=str(pg.client_id), **around, **more)
    assert [item["id"] for item in page["items"]] == [str(campaign)]


@on_postgres
async def test_a_failed_post_needs_attention_while_the_others_wait(pg, app):
    campaign, fine = await app.scheduled(), await app.scheduled()
    app.answers["x"] = REFUSED
    await app.fire(campaign, "x")
    app.answers.clear()
    await app.fire(fine, "x")
    assert await _asks(pg, app) == [str(campaign)]
    [row] = (await _listed(app, client_id=str(pg.client_id), status="may_be_live"))["items"]
    assert row["failed_platforms"] == ["x"] and row["status"] == "approved"
    assert {p["platform"]: p["status"] for p in row["posts"]}["x"] == "failed"
    # Not by a time it was sent: it never was. And not once it is out, or taken out of the Campaign.
    assert (await _listed(app, client_id=str(pg.client_id), **{
        "from": _z(utcnow() - MINUTE), "to": _z(utcnow() + MINUTE)}))["total"] == 1
    await pg.change(Campaign, campaign, excluded_platforms=["x"])
    assert await _asks(pg, app) == []
    await pg.change(Campaign, campaign, excluded_platforms=[])
    assert (await app.ask("POST", campaign, "/publish/retry", platform="x"))[0] == 202
    assert await _asks(pg, app) == []


@on_postgres
async def test_an_overdue_run_does_not_hide_the_times_of_the_others(pg, app):
    campaign, late = await app.scheduled(), await app.scheduled((pg.now + HOUR, ["x"]))
    await app.comes_due((await app.jobs(campaign))["x"])
    await app.comes_due((await app.jobs(late))["x"])
    for one in (campaign, late):
        async with pg.sessions() as s:
            await campaign_schedule.set_next_time(s, await campaign_schedule.lock_campaign(s, one))
            await s.commit()

    async def found(status):
        return [item["id"] for item in (await _listed(app, client_id=str(pg.client_id), status=status))["items"]]

    assert await found("scheduled") == [str(campaign)] and await found("approved") == [str(late)]


@on_postgres
async def test_when_a_post_was_sent_is_when_it_was_sent_first(pg, app):
    """A later publish leaves out a post that may be live, and says so again. It sent nothing."""
    campaign = await app.campaign(status=CampaignStatus.failed)
    sent = pg.now - 9 * HOUR
    for at in (sent, pg.now - HOUR):
        await pg.job("publish", "failed", campaign_id=campaign, started_at=at, completed_at=at + MINUTE,
                     age=pg.now - at, error_details=json.dumps({"x": "outcome_unknown"}))
    [row] = (await _listed(app, client_id=str(pg.client_id), status="may_be_live"))["items"]
    assert [post["sent_at"] for post in row["posts"]] == [_z(sent)]
    assert (await app.ask("POST", campaign, "/publish/confirm-live", platform="x"))[0] == 200
    async with pg.sessions() as s:
        post = (await s.execute(sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign))).scalar_one()
    assert post.published_at == sent
