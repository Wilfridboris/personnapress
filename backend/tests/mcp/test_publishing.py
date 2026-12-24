"""Publishing through ``/mcp``: nothing goes out twice, and nothing nobody agreed to."""
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.db.repositories.models import Article, Campaign, Job, utcnow
from app.mcp.caller import ApiCaller, ApiError
from app.services import running_work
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
    assert reply.error["code"] == "OUTCOME_UNKNOWN" and "may already be live" in reply.error["message"]
    assert "Ask the person to look" in reply.payload["next"] and writes(world) == []
    workers.retry.assert_not_called()
    await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=True)
    assert world.last[3] == {"platform": "x", "post_again_anyway": True}
    workers.retry.assert_awaited_once()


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
    assert data["platforms"] == ["x"] and world.last[0] == "PUT" and world.last[3]["platforms"] == ["x"]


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


async def test_a_blog_scheduled_in_the_web_app_is_explained(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, scheduled_at=utcnow() + timedelta(days=2), **BLOG)
    for tool, arguments in (
        ("schedule_campaign", {"platforms": ["x"], "scheduled_at": SOON}),
        ("cancel_schedule", {}),
        ("publish_campaign", {"platforms": ["x"]}),
        ("publish_blog", {"destination": "hosted_blog"}),
    ):
        reply = await world.call(tool, full, campaign_id=campaign_id, **arguments)
        assert reply.error["code"] == "BLOG_SCHEDULED" and "Tell the person" in reply.payload["next"], tool
        assert "cancel_schedule" not in reply.payload["next"] and writes(world) == [], tool


async def test_after_the_blogs_time_the_social_posts_can_go_out(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, scheduled_at=utcnow() - timedelta(hours=1), **BLOG)
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON)
    assert reply.error["code"] == "BLOG_SCHEDULED" and "publish_campaign" in reply.payload["next"]
    assert (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).data["job_id"]
    workers.publish.assert_awaited_once()


@pytest.mark.parametrize("status, code, words", [
    ("published", "ALREADY_PUBLISHED", "already live"), ("hidden", "ARTICLE_HIDDEN", "hidden"),
])
async def test_an_article_that_exists_is_reported_and_left_alone(world, setup, status, code, words):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    article = await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="a", title="Old", html="<p>Old</p>", status=status,
    ))
    reply = await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")
    assert reply.error["code"] == code and words in reply.error["message"] and "draft" not in reply.http.text.lower()
    assert reply.error["detail"]["article_id"] == str(article.id) and "update_article" in reply.payload["next"]
    assert writes(world) == [] and (await world.load(Campaign, campaign_id)).status == "approved"


async def test_the_hosted_blog_says_that_the_campaign_is_now_published(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, **BLOG)
    data = (await world.call("publish_blog", full, campaign_id=campaign_id, destination="hosted_blog")).data
    assert data["campaign_status"] == "published" and "schedule_campaign is refused" in data["next"]
    # And that is true.
    reply = await world.call("schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON)
    assert reply.result["isError"]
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
