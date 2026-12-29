"""Publishing through ``/mcp``: nothing goes out twice, and nothing nobody agreed to."""
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.db.repositories.models import Article, Campaign, Job, utcnow
from app.mcp.caller import ApiCaller, ApiError
from app.services import running_work
from app.workers import publish as publish_worker
from app.workers import publish_articles
from tests.mcp.conftest import writes
from tests.mcp.real_app import router

SOON = "2030-01-15T09:00:00+01:00"
BLOG = {"status": "approved", "campaign_type": "blog_full", "blog_html": "<h1>Second bakery</h1><p>We open in Lyon.</p>"}


async def _failed(world, client_id, results, status="failed"):
    campaign_id = await world.campaign(client_id, status=status)
    await world.add(Job(
        campaign_id=campaign_id, client_id=client_id, job_type="publish", status="failed", attempt_count=1,
        error_details=json.dumps(results) if results is not None else None,
    ))
    return campaign_id


# ── Retry ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("result", ["x returned 500: down", "over_limit", "interrupted", "The video is too long."])
async def test_a_recorded_failure_is_sent_again(world, setup, workers, result):
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": result, "linkedin": "success"}, "partially_published")
    data = (await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")).data
    assert data["job_id"] and workers.retry.call_args.args[1:] == (campaign_id, "x")


@pytest.mark.parametrize("results", [
    None, {}, {"linkedin": "linkedin returned 500: down"}, {"general": "No connected account."}, {"x": "processing"}, {"x": "skipped"},
])
async def test_a_platform_without_a_recorded_failure_is_never_sent_again(world, setup, workers, results):
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, results)
    for anyway in (False, True):
        reply = await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=anyway)
        assert reply.error["code"] == "NO_RECORDED_FAILURE" and writes(world) == []
    workers.retry.assert_not_called()


async def test_a_published_platform_is_never_sent_again(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": "success", "linkedin": "linkedin returned 500: x"}, "partially_published")
    reply = await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=True)
    assert reply.error["code"] in ("ALREADY_PUBLISHED", "NO_RECORDED_FAILURE") and writes(world) == []
    workers.retry.assert_not_called()


async def test_an_unknown_outcome_waits_for_the_person(world, setup, workers, monkeypatch):
    if not world.is_postgres:  # it edits a JSON column with a Postgres operator
        monkeypatch.setattr(router("publishing"), "clear_publish_attempt", AsyncMock(return_value=0))
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": "outcome_unknown"})
    reply = await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")
    assert reply.error["code"] == "OUTCOME_UNKNOWN" and "does not know if this post went out" in reply.error["message"]
    assert "Ask the person to look" in reply.payload["next"] and writes(world) == []
    workers.retry.assert_not_called()
    await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=True)
    assert world.last[3] == {"platform": "x", "post_again_anyway": True}
    workers.retry.assert_awaited_once()


async def test_a_publish_leaves_out_a_platform_with_an_unknown_outcome(world, setup, workers):
    """A blog that went to GitHub meanwhile makes the Campaign count as published."""
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": "outcome_unknown"}, "published")
    reply = await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])
    assert reply.error["code"] == "OUTCOME_UNKNOWN" and "does not know if this post went out" in reply.error["message"]
    assert "Ask the person to look" in reply.payload["next"]
    workers.publish.assert_not_called()


async def test_post_again_anyway_is_not_passed_on_for_a_plain_failure(world, setup):
    """It would remove the marker that stops a second copy of a post nobody was asked about."""
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": "x returned 500: down"})
    await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=True)
    assert world.last[3] == {"platform": "x"}


@pytest.mark.parametrize("name", ["wordpress", "wordpress-com"])
async def test_a_wordpress_com_site_answers_to_both_names(world, setup, workers, name):
    user_id, _, _, full = setup
    client_id = await world.client(user_id, "wordpress-com")
    campaign_id = await world.campaign(client_id, **BLOG)
    await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=[name])
    assert world.last[1:] == (f"/api/v1/campaigns/{campaign_id}/publish", "", {"platforms": ["wordpress-com"]})
    assert workers.publish.call_args.args[2] == ["wordpress-com"]
    failed = await _failed(world, client_id, {"wordpress-com": "wordpress-com returned 500: down"})
    await world.call("retry_publish", full, campaign_id=failed, platform=name)
    assert workers.retry.call_args.args[2] == "wordpress-com"


# ── Moving a schedule ────────────────────────────────────────────────────────


async def _scheduled(world, client_id, platforms):
    when = utcnow() + timedelta(days=3)
    campaign_id = await world.campaign(client_id, status="approved", scheduled_at=when)
    job = Job(campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled", scheduled_at=when)
    if platforms is not None:
        from app.db.repositories.jobs import set_scheduled_platforms

        set_scheduled_platforms(job, platforms)
    await world.add(job)
    return campaign_id


@pytest.mark.parametrize("stored", [[], None])
async def test_moving_a_schedule_for_every_platform_needs_names(world, setup, stored):
    """A stored empty list means every connected platform, which nobody named to the agent."""
    _, client_id, _, full = setup
    campaign_id = await _scheduled(world, client_id, stored)
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=SOON)
    assert reply.error["code"] == "PLATFORMS_REQUIRED" and writes(world) == []


async def test_moving_a_schedule_checks_its_platforms_again(world, setup):
    _, client_id, _, full = setup
    gone = await _scheduled(world, client_id, ["x", "threads"])
    reply = await world.call("schedule_campaign", full, campaign_id=gone, scheduled_at=SOON)
    assert reply.error["code"] == "PLATFORM_NOT_CONNECTED" and "threads" in reply.error["message"] and writes(world) == []
    kept = await _scheduled(world, client_id, ["x"])
    data = (await world.call("schedule_campaign", full, campaign_id=kept, scheduled_at=SOON)).data
    assert data["platforms"] == ["x"] and world.sent[0] == "PUT" and world.sent[3]["platforms"] == ["x"]


# ── Separate times (Story 36-6a) ─────────────────────────────────────────────


async def _at_separate_times(world, client_id, *runs, out=None, failed=None):
    """An approved Campaign whose posts wait, each platform for its own time: (days from now, platform)."""
    from app.db.repositories.jobs import set_scheduled_platforms

    now = utcnow().replace(microsecond=0)
    first = min(now + timedelta(days=days) for days, _ in runs)
    campaign_id = await world.campaign(client_id, status="approved", scheduled_at=first)
    for days, platform in runs:
        at = now + timedelta(days=days)
        job = Job(campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled", scheduled_at=at)
        set_scheduled_platforms(job, [platform])
        job.result = {**job.result, "schedule_id": "one"}
        await world.add(job)
    ended = {platform: "success" for platform in [out] if platform} | {platform: "x returned 500: down" for platform in [failed] if platform}
    if ended:
        await world.add(Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish",
            status="failed" if failed else "complete", error_details=json.dumps(ended), completed_at=now,
            result={"schedule_id": "one", "scheduled_platforms": list(ended)},
        ))
    return campaign_id


async def test_a_post_that_failed_while_others_wait_can_be_retried(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await _at_separate_times(world, client_id, (3, "linkedin"), failed="x")
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert read["failed_platforms"] == ["x"]
    assert (await world.call("retry_publish", full, campaign_id=campaign_id, platform="x")).data["platform"] == "x"
    assert workers.retry.call_args.args[2] == "x"
    waiting = await _at_separate_times(world, client_id, (3, "linkedin"), failed="x")
    reply = await world.call("retry_publish", full, campaign_id=waiting, platform="linkedin")
    assert reply.error["code"] == "NO_RECORDED_FAILURE"


async def test_a_new_time_for_some_posts_does_not_cancel_the_others(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _at_separate_times(world, client_id, (3, "x"), (4, "linkedin"))
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=SOON, platforms=["x"])
    assert reply.error["code"] == "PLATFORMS_LEFT_OUT" and writes(world) == []
    for run in (await world.call("get_campaign", full, campaign_id=campaign_id)).data["schedule_runs"]:
        assert f"{run['platforms'][0]} at {run['scheduled_at'][:16].replace('T', ' ')} UTC" in reply.error["message"]
    # All of them by name is one time for all.
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at=SOON, platforms=["linkedin", "x"])).data
    assert data["platforms"] == ["linkedin", "x"]


async def test_after_canceling_the_next_step_is_one_that_works(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _at_separate_times(world, client_id, (3, "linkedin"), out="x")
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data
    assert (data["status"], data["published_platforms"], data["publishing"]) == ("published", ["x"], False)
    assert "publish_campaign" in data["next"] and "schedule_campaign" in data["next"] and "refused" not in data["next"]
    # And that is true: what is not out gets a time again, and what is out stays out.
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at=SOON, platforms=["linkedin"])).data
    assert data["platforms"] == ["linkedin"]
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert (read["status"], read["published_platforms"]) == ("approved", ["x"])
    campaign_id = await _at_separate_times(world, client_id, (3, "linkedin"))
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data
    assert data["status"] == "approved" and "schedule_campaign" in data["next"] and "refused" not in data["next"]


@pytest.mark.parametrize("status, results", [
    ("published", {"x": "success"}),
    ("partially_published", {"x": "success", "linkedin": "linkedin returned 500: down"}),
    ("failed", {"linkedin": "linkedin returned 500: down"}),
])
@pytest.mark.parametrize("as_runs", [False, True])
async def test_what_is_not_out_yet_can_get_a_time(world, setup, status, results, as_runs):
    """Of a Campaign whose last publish is over (Story 36-6a). Canceling gives it back the status it had."""
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, results, status)

    def when(*platforms):
        one = {"scheduled_at": SOON, "platforms": list(platforms)}
        return {"runs": [one]} if as_runs else one

    if status != "failed":
        reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, **when("x"))
        assert reply.error["code"] == "ALREADY_POSTED"
        assert (await world.load(Campaign, campaign_id)).status == status
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, **when("linkedin"))).data
    assert [run["platforms"] for run in data["runs"]] == [["linkedin"]]
    assert (await world.load(Campaign, campaign_id)).status == "approved"
    data = (await world.call("cancel_schedule", full, campaign_id=campaign_id)).data
    assert data["status"] == status and "schedule_campaign" in data["next"] and "refused" not in data["next"]
    assert ("retry_publish" in data["next"]) == (status != "published")


async def test_a_failed_campaign_says_that_it_can_get_a_time(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _failed(world, client_id, {"x": "success", "linkedin": "linkedin returned 500: x"}, "partially_published")
    said = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    assert "retry_publish" in said and "schedule_campaign" in said


async def _approved_late(world, full, campaign_id):
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).status = "pending_approval"
        await s.commit()
    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert data["dropped_platforms"] == ["linkedin"] and "did not go out: linkedin." in data["next"]
    return data


async def test_an_approval_after_the_time_of_every_post(world, setup):
    _, client_id, _, full = setup
    campaign_id = await _at_separate_times(world, client_id, (-1, "linkedin"))
    data = await _approved_late(world, full, campaign_id)
    assert data["status"] == "approved" and "retry_publish" not in data["next"]
    assert "publish_campaign" in data["next"] and "schedule_campaign" in data["next"]
    assert (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["linkedin"])).data["job_id"]


@pytest.mark.parametrize("waits", [False, True])
async def test_an_approval_after_the_time_of_some_posts(world, setup, workers, waits):
    """The posts it came too late for count as failed, so another try is what sends them."""
    _, client_id, _, full = setup
    runs, out = ([(-1, "linkedin"), (3, "x")], None) if waits else ([(-1, "linkedin")], "x")
    campaign_id = await _at_separate_times(world, client_id, *runs, out=out)
    data = await _approved_late(world, full, campaign_id)
    assert data["status"] == ("approved" if waits else "partially_published")
    assert bool(data.get("scheduled_at")) == waits
    assert "retry_publish" in data["next"] and "publish_campaign" not in data["next"]
    assert (await world.call("retry_publish", full, campaign_id=campaign_id, platform="linkedin")).data["job_id"]
    assert workers.retry.call_args.args[2] == "linkedin"


# ── GitHub ───────────────────────────────────────────────────────────────────


async def test_a_running_github_publish_holds_everything_else(world, setup, workers, monkeypatch):
    user_id, _, _, full = setup
    client_id = await world.client(user_id, "x", "github_pages")
    ready = json.dumps({"repo_full_name": "acme/site", "detected_framework": "astro"})
    monkeypatch.setattr(router("publishing"), "decrypt_credential", lambda _stored: ready)
    campaign_id = await world.campaign(client_id, **BLOG)
    sent = (await world.call("publish_blog", full, campaign_id=campaign_id, destination="github_commit")).data
    for tool, arguments in (
        ("publish_blog", {"destination": "github_commit"}),
        ("publish_blog", {"destination": "hosted_blog"}),
        ("publish_campaign", {"platforms": ["x"]}),
        ("schedule_campaign", {"platforms": ["x"], "scheduled_at": SOON}),
        ("update_campaign_text", {"x_post": "Changed"}),
        ("reject_campaign", {}),
    ):
        reply = await world.call(tool, full, campaign_id=campaign_id, **arguments)
        assert reply.error["code"] == "PUBLISH_IN_PROGRESS" and sent["job_id"] in reply.payload["next"], tool
        assert writes(world) == [], tool
    assert sent["job_id"] in (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"]
    workers.github.assert_awaited_once()


@pytest.mark.parametrize("module, worker, kind", [
    ("app.workers.publish", "publish_github_job", running_work.GITHUB_PUBLISH),
    ("app.workers.generate", "run_generation", running_work.GENERATION),
])
async def test_a_worker_crosses_its_job_out_however_it_ends(monkeypatch, module, worker, kind):
    import importlib

    loaded = importlib.import_module(module)
    campaign_id, job_id, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    running_work.note_started(kind, campaign_id, job_id)
    running_work.note_started(kind, other, other)

    def _down():
        assert running_work.running_job_id(kind, campaign_id) == str(job_id)
        raise RuntimeError("no database")

    for name in ("get_session_context", "AsyncSessionLocal"):
        monkeypatch.setattr(loaded, name, _down, raising=False)
    try:
        await getattr(loaded, worker)(job_id, *([campaign_id, "pr"] if kind == running_work.GITHUB_PUBLISH else []))
    except RuntimeError:
        pass
    assert running_work.running_job_id(kind, campaign_id) is None
    assert running_work.running_job_id(kind, other) == str(other)


# ── The blog ─────────────────────────────────────────────────────────────────


async def scheduled_blog(world, client_id, when):
    campaign_id = await world.campaign(client_id, **BLOG)
    await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="a", title="Old", html="<p>Old</p>", status="hidden",
        scheduled_at=when,
    ))
    return campaign_id


async def test_an_article_written_in_blog_shows_with_its_time(world, setup):
    _, client_id, _, full = setup
    when = (utcnow() + timedelta(days=2)).replace(microsecond=0)
    article = await world.add(Article(
        client_id=client_id, slug="mine", title="Mine", html="<p>Mine</p>", status="hidden", origin="app", scheduled_at=when,
    ))
    [row] = (await world.call("get_client", full, client_id=client_id)).data["going_out_next"]
    assert row == {
        "article_id": str(article.id), "scheduled_at": when.isoformat() + "Z", "platforms": ["headless"],
        "has_social_posts": False,
    }
    [listed] = (await world.call("list_articles", full, client_id=client_id)).data["articles"]
    assert (listed["status"], listed["scheduled_at"]) == ("hidden", when.isoformat() + "Z")
    read = (await world.call("get_article", full, article_id=article.id)).data
    assert read["scheduled_at"] == when.isoformat() + "Z" and "goes live at scheduled_at" in read["next"]


async def test_a_blog_time_holds_and_shows_like_a_social_one(world, setup):
    _, client_id, draft, full = setup
    when = (utcnow() + timedelta(days=2)).replace(microsecond=0)
    shown = when.isoformat() + "Z"
    campaign_id = await scheduled_blog(world, client_id, when)
    assert (await world.call("get_campaign", full, campaign_id=campaign_id)).data["next"].startswith("Its blog has a time of its own")
    [row] = (await world.call("list_campaigns", full, client_id=client_id)).data["campaigns"]
    assert (row.get("scheduled_at"), row["article_scheduled_at"]) == (None, shown)

    # Edited after approval: the Blog keeps its time and waits, so a Draft only token may no longer change it.
    data = (await world.call("update_campaign_text", full, campaign_id=campaign_id, x_post="New")).data
    assert (data["status"], data["article_scheduled_at"]) == ("pending_approval", shown)
    assert "edited after it was scheduled" in (
        await world.call("get_campaign", full, campaign_id=campaign_id)
    ).data["next"]
    reply = await world.call("update_campaign_text", draft, campaign_id=campaign_id, x_post="Newer")
    assert reply.error["code"] == "FULL_ACCESS_REQUIRED" and "is scheduled" in reply.error["message"]
    assert writes(world) == [] and (await world.load(Campaign, campaign_id)).x_post == "New"

    data = (await world.call("approve_campaign", full, campaign_id=campaign_id)).data
    assert data["article_scheduled_at"] == shown and "has a time of its own" in data["next"]


async def test_a_schedule_of_both_is_canceled_together(world, setup):
    _, client_id, _, full = setup
    when = utcnow() + timedelta(days=3)
    campaign_id = await scheduled_blog(world, client_id, when)
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).scheduled_at = when
        s.add(Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled", scheduled_at=when,
        ))
        await s.commit()
    assert (await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)).data["status"]
    article = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    assert (await world.load(Campaign, campaign_id)).scheduled_at is None
    assert (await world.load(Article, article)).scheduled_at is None


async def _posts_are_out(world, campaign_id, job_id):
    async with world.sessions() as s:
        await publish_worker.finalize_publish_results(s, uuid.UUID(str(job_id)), uuid.UUID(str(campaign_id)), {"x": "success"})


@pytest.mark.parametrize("again", ["schedule_campaign", "publish_campaign"])
@pytest.mark.parametrize("alone", [False, True])
async def test_a_blog_canceled_with_the_posts_goes_live_with_them_later(world, setup, workers, again, alone):
    """One that was waiting alone was held back by the person: it waits until that blog itself is chosen."""
    _, client_id, _, full = setup
    when = utcnow() + timedelta(days=3)
    campaign_id = await scheduled_blog(world, client_id, when)
    if alone:
        await world.call("cancel_schedule", full, campaign_id=campaign_id)
    else:
        await world.add(Job(
            campaign_id=campaign_id, client_id=client_id, job_type="scheduled_publish", status="scheduled", scheduled_at=when,
        ))
        await world.call("cancel_schedule", full, campaign_id=campaign_id, include_blog=True)
    arguments = {"scheduled_at": SOON} if again == "schedule_campaign" else {}
    data = (await world.call(again, full, campaign_id=campaign_id, platforms=["x"], **arguments)).data
    await _posts_are_out(world, campaign_id, data["job_id"])
    article = (await world.call("get_campaign", full, campaign_id=campaign_id)).data["article_id"]
    assert (await world.load(Article, article)).status == ("hidden" if alone else "published")
    if alone:
        await world.call("publish_article", full, article_id=article)
        assert (await world.load(Article, article)).status == "published"


@pytest.mark.parametrize("later", [False, True])
async def test_after_the_blogs_time_the_social_posts_can_go_out(world, setup, workers, monkeypatch, later):
    _, client_id, _, full = setup
    campaign_id = await scheduled_blog(world, client_id, utcnow() - timedelta(hours=1))
    # The real sweep, on this Client only. The posts were not sent, so the Campaign stays approved and can go on.
    due = publish_articles.due_articles_statement
    monkeypatch.setattr(publish_articles, "async_session_factory", world.sessions)
    monkeypatch.setattr(publish_articles, "_failed", {})
    monkeypatch.setattr(
        publish_articles, "due_articles_statement", lambda *args: due(*args).where(Article.client_id == client_id),
    )
    assert await publish_articles.publish_due_articles() == 1
    assert (await world.load(Campaign, campaign_id)).status == "approved"
    if later:
        data = (await world.call(
            "schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON,
        )).data
        assert data["platforms"] == ["x"]
        return
    assert (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data["job_id"]
    workers.publish.assert_awaited_once()


@pytest.mark.parametrize("status, code, words, tool", [
    ("published", "ALREADY_PUBLISHED", "already live", "update_article"), ("hidden", "ARTICLE_HIDDEN", "hidden", "publish_article"),
])
async def test_an_article_that_exists_is_reported_and_left_alone(world, setup, status, code, words, tool):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    article = await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="a", title="Old", html="<p>Old</p>", status=status,
    ))
    reply = await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")
    assert reply.error["code"] == code and words in reply.error["message"] and "draft" not in reply.http.text.lower()
    assert reply.error["detail"]["article_id"] == str(article.id) and tool in reply.payload["next"]
    assert writes(world) == [] and (await world.load(Campaign, campaign_id)).status == "approved"


async def test_the_hosted_blog_says_that_the_campaign_is_now_published(world, setup):
    _, client_id, _, full = setup
    waiting = await world.campaign(client_id, **BLOG)
    data = (await world.call("publish_blog", full, campaign_id=waiting, destination="hosted_blog")).data
    assert data["campaign_status"] == "approved" and "schedule_campaign can follow" in data["next"]
    # Without a post to send, the Blog was all of it.
    campaign_id = await world.campaign(client_id, **{**BLOG, "x_post": None, "linkedin_post": None})
    data = (await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")).data
    assert data["campaign_status"] == "published" and "refused" not in data["next"]
    # There is no post to send. One that is written later can go out, now or at a time.
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON)
    assert reply.result["isError"] and (await world.load(Campaign, campaign_id)).status == "published"
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).x_post = "Written later."
        await s.commit()
    timed = {"campaign_id": campaign_id, "platforms": ["x"], "scheduled_at": SOON}
    assert (await world.call("schedule_campaign", full, **timed)).data["platforms"] == ["x"]
    await world.call("cancel_schedule", full, campaign_id=campaign_id)
    assert (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data["job_id"]


# ── A change that is done is never called a failure ──────────────────────────


async def test_a_change_is_a_success_also_when_the_read_after_it_fails(world, setup, monkeypatch):
    _, client_id, _, full = setup
    real = ApiCaller.get

    async def _get(self, path, query=None, **params):
        if any(method != "GET" for method, _ in world.inner):
            raise ApiError("INTERNAL_ERROR", "Something went wrong.", status=500)
        return await real(self, path, query, **params)

    monkeypatch.setattr(ApiCaller, "get", _get)
    waiting = await world.campaign(client_id)
    data = (await world.call("approve_campaign", full, campaign_id=waiting)).data
    assert data["status"] == "approved" and "get_campaign" in data["next"]
    assert (await world.load(Campaign, waiting)).status == "approved"
    for tool, arguments in (
        ("publish_campaign", {"platforms": ["x"]}), ("schedule_campaign", {"platforms": ["x"], "scheduled_at": SOON}),
        ("publish_blog", {"destination": "hosted_blog"}),
    ):
        campaign_id = await world.campaign(client_id, **BLOG)
        assert (await world.call(tool, full, campaign_id=campaign_id, **arguments)).data["campaign_id"], tool
