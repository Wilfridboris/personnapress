"""A person says that a post with an unknown result is live (Story 36-8a).

Over HTTP on the real app, on SQLite and on Postgres. Nothing here may start a
worker or reach a platform: the route only writes down what the person saw.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text

from app.db.repositories.campaign_posts import SENT_MEDIA_KEY, count_publish_drift
from app.db.repositories.jobs import (
    get_last_publish_results,
    get_published_platforms_for_campaign,
    get_published_platforms_for_campaigns,
)
from app.db.repositories.models import Article, Campaign, CampaignPost, Job, PublishedPost, Roadmap, utcnow
from app.services import confirm_live as service
from app.services import publishing, video_retention
from app.services.account_export import export_account
from app.services.publishing import resolve_publish_targets
from app.services.video_assets import object_prefix
from app.workers import publish as publish_worker
from app.workers import publish_retry as retry_worker
from tests.mcp.real_app import router
from tests.mcp.test_publishing import _failed

ATTEMPT_AT = datetime(2026, 12, 1, 9, 30)
ATTEMPT = {"step": "post", "started_at": ATTEMPT_AT.replace(tzinfo=timezone.utc).isoformat()}
BLOG = {"campaign_type": "blog_full", "blog_html": "<h1>Second bakery</h1><p>We open in Lyon.</p>"}
MISSING = {"error": {"code": "NOT_FOUND", "message": "Campaign not found.", "detail": {}}}
RUNNING = "This campaign is still being published. Refresh in a few minutes to see the result."


@pytest.fixture
async def page(world, setup, workers):
    """The Campaign page of the signed-in person."""
    user_id, client_id, _, full = setup
    headers = await world.session(user_id)

    async def confirm(campaign_id, platform="x", as_=headers):
        return await world.http.post(
            f"/api/v1/campaigns/{campaign_id}/publish/confirm-live", json={"platform": platform}, headers=as_,
        )

    async def get(path):
        reply = await world.http.get(f"/api/v1{path}", headers=headers)
        assert reply.status_code == 200, reply.text
        return reply.json()

    async def include(campaign_id, platform, included):
        return await world.http.put(
            f"/api/v1/campaigns/{campaign_id}/post-formats/{platform}/inclusion",
            json={"included": included}, headers=headers,
        )

    async def send(method, path, body=None):
        reply = await world.http.request(method, f"/api/v1{path}", json=body, headers=headers)
        error = {} if reply.status_code < 400 else reply.json()["detail"]["error"]
        return reply.status_code, error.get("code")

    async def post(campaign_id, platform, post_format="feed", **values):
        return (await world.add(CampaignPost(**{
            "campaign_id": campaign_id, "client_id": client_id, "platform": platform, "post_format": post_format,
            "status": "failed", "content": {}, "media_refs": [], "meta": {"publish_attempt": ATTEMPT}, **values,
        }))).id

    async def job(campaign_id):
        async with world.sessions() as s:
            return (await s.execute(select(Job).where(Job.campaign_id == campaign_id).order_by(Job.created_at))).scalars().first()

    async def posts(campaign_id):
        async with world.sessions() as s:
            return (await s.execute(select(CampaignPost).where(CampaignPost.campaign_id == campaign_id))).scalars().all()

    async def article(campaign_id):
        async with world.sessions() as s:
            return (await s.execute(select(Article).where(Article.campaign_id == campaign_id))).scalar_one_or_none()

    yield SimpleNamespace(user_id=user_id, client_id=client_id, full=full, confirm=confirm, get=get, include=include, send=send,
                          post=post, job=job, posts=posts, article=article)
    workers.publish.assert_not_called()
    workers.retry.assert_not_called()


@pytest.mark.parametrize("platform, post_format", [
    ("x", "feed"), ("linkedin", "feed"), ("instagram", "feed"), ("facebook_page", "feed"), ("threads", "feed"),
    ("instagram", "reel"), ("instagram", "story"), ("instagram", "carousel"), ("facebook_page", "reel"),
    ("linkedin", "poll"), ("linkedin", "document"), ("x", "video"),
])
async def test_the_post_is_recorded_as_a_normal_success(world, page, platform, post_format):
    campaign_id = await _failed(world, page.client_id, {platform: "outcome_unknown"})
    post_id = await page.post(campaign_id, platform, post_format)
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == [platform]

    reply = await page.confirm(campaign_id, platform)
    assert (reply.status_code, reply.json()) == (
        200, {"platform": platform, "result": "success", "campaign_status": "published"},
    )
    post, job, campaign = await world.load(CampaignPost, post_id), await page.job(campaign_id), await world.load(Campaign, campaign_id)
    assert post.status == "published" and post.published_at == ATTEMPT_AT and post.platform_post_id is None
    assert set(post.meta) == {"confirmed_live"} and post.meta["confirmed_live"]["sent_at"] == ATTEMPT_AT.isoformat()
    assert job.status == "complete" and json.loads(job.error_details) == {platform: "success"}
    assert list(job.result["confirmed_live"]) == [platform]
    assert campaign.status == "published"
    detail = await page.get(f"/campaigns/{campaign_id}")
    assert detail["status"] == "published" and detail["unknown_result_platforms"] == []


@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_a_result_without_a_post_row_gets_one(world, page, platform):
    """Every Post from before this release, and every Post on X."""
    campaign_id = await _failed(world, page.client_id, {platform: "outcome_unknown"})
    assert (await page.confirm(campaign_id, platform)).status_code == 200
    (post,) = await page.posts(campaign_id)
    assert (post.platform, post.post_format, post.status) == (platform, "feed", "published")
    assert post.content == {"text": "Plant early." if platform == "x" else "Plant early this spring."}
    assert post.published_at is not None


async def test_a_thread_keeps_the_first_part_it_knows(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"})
    progress = [{"posted": True, "ref": "111"}, {"posted": True, "ref": "112"}]
    post_id = await page.post(campaign_id, "x", "thread", meta={"publish_attempt": ATTEMPT, "publish_progress": progress})
    assert (await page.confirm(campaign_id)).status_code == 200
    assert (await world.load(CampaignPost, post_id)).platform_post_id == "111"


async def test_a_blog_destination_has_only_its_result(world, page):
    campaign_id = await _failed(world, page.client_id, {"wordpress": "outcome_unknown", "x": "success"}, "partially_published")
    reply = await page.confirm(campaign_id, "wordpress")
    assert reply.json()["campaign_status"] == "published"
    assert await page.posts(campaign_id) == []
    assert json.loads((await page.job(campaign_id)).error_details) == {"wordpress": "success", "x": "success"}


@pytest.mark.parametrize("with_blog", [True, False])
async def test_the_blog_follows_as_after_every_publish(world, page, with_blog):
    campaign_id = await world.campaign(page.client_id, status="partially_published", **BLOG)
    await world.add(Job(
        campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="failed", completed_at=utcnow(),
        error_details=json.dumps({"x": "outcome_unknown", "linkedin": "success"}), result={"with_blog": with_blog},
    ))
    assert (await page.confirm(campaign_id)).json()["campaign_status"] == "published"
    assert (await page.article(campaign_id)).status == ("published" if with_blog else "hidden")
    assert (await page.job(campaign_id)).result["with_blog"] is with_blog


@pytest.mark.parametrize("other, status", [
    ("success", "published"), ("linkedin returned 500: down", "partially_published"), ("outcome_unknown", "partially_published"),
])
async def test_the_other_results_stay(world, page, other, status):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": other}, "partially_published")
    await page.post(campaign_id, "x")
    kept = await page.post(campaign_id, "linkedin")
    # The retry of X has a job of its own.
    await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="failed",
                        created_at=utcnow() + timedelta(minutes=1), error_details=json.dumps({"x": "outcome_unknown"})))
    assert (await page.confirm(campaign_id)).json()["campaign_status"] == status
    assert (await world.load(CampaignPost, kept)).meta == {"publish_attempt": ATTEMPT}
    async with world.sessions() as s:
        assert await get_last_publish_results(s, campaign_id) == {"x": "success", "linkedin": other}
        assert "x" in await get_published_platforms_for_campaign(s, campaign_id)
    if status != "published":
        assert await page.article(campaign_id) is None


async def test_twice_is_harmless(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": "no"})
    post_id = await page.post(campaign_id, "x")
    first = await page.confirm(campaign_id)
    before = (await world.load(CampaignPost, post_id)).meta, (await page.job(campaign_id)).result
    second = await page.confirm(campaign_id)
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert ((await world.load(CampaignPost, post_id)).meta, (await page.job(campaign_id)).result) == before


@pytest.mark.parametrize("held", ["pending", "in_progress", "claim", "other claim", "processing"])
async def test_not_while_a_publish_runs(world, page, held):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"})
    claim = {"publish_claim": {"token": "t", "expires_at": datetime.now(timezone.utc).timestamp() + 300}}
    if held in ("pending", "in_progress"):
        await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status=held))
    elif held == "claim":
        await page.post(campaign_id, "x", meta={"publish_attempt": ATTEMPT, **claim})
    elif held == "other claim":
        await page.post(campaign_id, "linkedin", status="pending", meta=claim)
    else:
        await page.post(campaign_id, "linkedin", "video", status="pending", meta={"publish_continuation": {"step": "poll"}})
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == []
    reply = await page.confirm(campaign_id)
    error = reply.json()["detail"]["error"]
    assert (reply.status_code, error["code"], error["message"]) == (409, "PUBLISH_IN_PROGRESS", RUNNING)
    assert json.loads((await page.job(campaign_id)).error_details) == {"x": "outcome_unknown"}


async def test_a_post_that_is_known_to_be_out_asks_nothing(world, page):
    """Its attempt could not be closed, and the job says that it worked."""
    campaign_id = await _failed(world, page.client_id, {"x": "success", "linkedin": "no"}, "partially_published")
    await page.post(campaign_id, "x", status="published")
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == []
    assert (await page.confirm(campaign_id)).status_code == 409


@pytest.mark.parametrize("results", [None, {"x": "success"}, {"x": "x returned 500: down"}, {"linkedin": "outcome_unknown"}])
async def test_a_known_result_is_not_confirmed(world, page, results):
    campaign_id = await _failed(world, page.client_id, results)
    reply = await page.confirm(campaign_id)
    error = reply.json()["detail"]["error"]
    assert (reply.status_code, error["code"]) == (409, "RESULT_NOT_UNKNOWN")
    assert error["message"] == "There is nothing to confirm for X. Refresh the page to see its result."
    assert await page.posts(campaign_id) == [] and (await world.load(Campaign, campaign_id)).status == "failed"


async def test_only_the_owner_can_confirm(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"})
    stranger = await world.session(await world.user())
    for reply in (await page.confirm(campaign_id, as_=stranger), await page.confirm(uuid.uuid4())):
        assert (reply.status_code, reply.json()["detail"]) == (404, MISSING)
    assert (await page.confirm(campaign_id, as_={})).status_code == 401
    assert (await page.confirm(campaign_id, "")).status_code == 422
    assert json.loads((await page.job(campaign_id)).error_details) == {"x": "outcome_unknown"}


async def test_an_agent_cannot_confirm_and_says_who_can(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"}, "published")
    tools = {tool["name"] for tool in (await world.rpc("tools/list", token=page.full)).result["tools"]}
    assert not [name for name in tools if "confirm" in name and "live" in name]
    for tool, arguments in (("retry_publish", {"platform": "x"}), ("publish_campaign", {"platforms": ["x"]})):
        reply = await world.call(tool, page.full, campaign_id=campaign_id, **arguments)
        assert reply.error["code"] == "OUTCOME_UNKNOWN"
        assert "they confirm it themselves with It is live on the Campaign page" in reply.payload["next"]


async def _with_an_older_unknown(world, page, platform="x"):
    """The unknown result is on the first job; a later publish was about another platform only."""
    campaign_id = await _failed(world, page.client_id, {platform: "outcome_unknown"}, "published")
    await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="complete",
                        created_at=utcnow() + timedelta(minutes=1), error_details=json.dumps({"wordpress": "success"})))
    return campaign_id


async def test_an_unknown_result_of_an_older_job_is_still_open(world, page):
    campaign_id = await _with_an_older_unknown(world, page)
    detail = await page.get(f"/campaigns/{campaign_id}")
    assert "outcome_unknown" not in detail["publish_job"]["error_details"]
    assert detail["unknown_result_platforms"] == ["x"] and detail["published_platforms"] == ["wordpress"]
    # The card has its reason too, and the agent reads the same.
    (card,) = [p for p in (await page.get(f"/campaigns/{campaign_id}/post-formats"))["posts"] if p["platform"] == "x"]
    assert "It is live" in card["publish_error"] and "Post again anyway" in card["publish_error"]
    seen = await world.call("get_campaign", page.full, campaign_id=campaign_id)
    assert seen.data["unknown_result_platforms"] == ["x"]
    reply = await world.call("retry_publish", page.full, campaign_id=campaign_id, platform="x")
    assert reply.error["code"] == "OUTCOME_UNKNOWN"

    assert (await page.confirm(campaign_id)).json()["campaign_status"] == "published"
    detail = await page.get(f"/campaigns/{campaign_id}")
    assert detail["unknown_result_platforms"] == [] and detail["published_platforms"] == ["wordpress", "x"]


async def test_post_again_works_for_an_older_job_too(world, setup, workers, monkeypatch):
    if not world.is_postgres:  # it edits a JSON column with a Postgres operator
        monkeypatch.setattr(router("publishing"), "clear_publish_attempt", AsyncMock(return_value=0))
    _, client_id, _, full = setup
    campaign_id = await _with_an_older_unknown(world, SimpleNamespace(client_id=client_id))
    reply = await world.call("retry_publish", full, campaign_id=campaign_id, platform="x", post_again_anyway=True)
    assert reply.data["platform"] == "x" and world.last[3] == {"platform": "x", "post_again_anyway": True}
    workers.retry.assert_awaited_once()


async def test_a_removed_platform_keeps_its_unknown_post(world, page):
    campaign_id = await _failed(
        world, page.client_id, {"x": "outcome_unknown", "linkedin": "success"}, "partially_published",
    )
    post_id = await page.post(campaign_id, "x")
    removed = await page.include(campaign_id, "x", False)
    assert removed.status_code == 200, removed.text
    assert (await world.load(Campaign, campaign_id)).status == "published"
    assert (await world.load(CampaignPost, post_id)).meta["publish_attempt"] == ATTEMPT
    # Still open: adding it back cannot send it, and the person can still confirm it.
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == ["x"]
    assert (await page.confirm(campaign_id)).json()["campaign_status"] == "published"
    campaign = await world.load(Campaign, campaign_id)
    assert not campaign.excluded_platforms and (await world.load(CampaignPost, post_id)).status == "published"


@pytest.mark.parametrize("known_by", ["the job", "an older job", "the post"])
async def test_a_platform_added_back_still_waits_for_the_person(world, page, known_by):
    """One place is enough: a plain Post on X has no row once the recovery after a restart closed its job."""
    results = {"x": "outcome_unknown", "linkedin": "no"}
    newest = results if known_by == "the job" else {"linkedin": "no"}
    campaign_id = await _failed(world, page.client_id, newest)
    if known_by == "an older job":
        await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="failed",
                            created_at=utcnow() - timedelta(days=1), error_details=json.dumps(results)))
    elif known_by == "the post":
        await page.post(campaign_id, "x")

    async def asks():
        assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == ["x"]

    removed = await page.include(campaign_id, "x", False)
    assert removed.status_code == 200, removed.text
    assert (await world.load(Campaign, campaign_id)).status == "failed"
    await asks()
    added = await page.include(campaign_id, "x", True)
    assert added.status_code == 200 and added.json()["included"] is True
    await asks()
    if known_by != "the post":
        assert "It is live" in added.json()["publish_error"] and "Post again anyway" in added.json()["publish_error"]

    path = f"/campaigns/{campaign_id}/publish"
    assert await page.send("POST", f"{path}/retry", {"platform": "x"}) == (409, "OUTCOME_UNKNOWN")
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).status = "approved"
        await s.commit()
    later = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    for platforms in ([], ["x"]):
        assert await page.send("POST", path, {"platforms": platforms}) == (409, "OUTCOME_UNKNOWN")
        body = {"platforms": platforms, "scheduled_at": later}
        assert await page.send("POST", f"{path}/schedule", body) == (409, "OUTCOME_UNKNOWN")
    assert (await page.confirm(campaign_id)).status_code == 200


async def test_a_platform_added_back_can_be_posted_again(world, setup, workers, monkeypatch):
    if not world.is_postgres:  # it edits a JSON column with a Postgres operator
        monkeypatch.setattr(router("publishing"), "clear_publish_attempt", AsyncMock(return_value=0))
    user_id, client_id, _, _ = setup
    headers = await world.session(user_id)
    campaign_id = await _failed(world, client_id, {"x": "outcome_unknown", "linkedin": "no"})
    path = f"/api/v1/campaigns/{campaign_id}"
    for included in (False, True):
        reply = await world.http.put(f"{path}/post-formats/x/inclusion", json={"included": included}, headers=headers)
        assert reply.status_code == 200, reply.text
    reply = await world.http.post(f"{path}/publish/retry", json={"platform": "x", "post_again_anyway": True}, headers=headers)
    assert reply.status_code == 202, reply.text
    workers.retry.assert_awaited_once()


@pytest.mark.parametrize("known_by", [
    "success", "success_text_only", "already_published", "an older job", "published_posts", "a person",
])
async def test_a_platform_whose_post_is_out_stays_in_the_campaign(world, page, known_by):
    platform, campaign_id = "x", None
    if known_by == "published_posts":
        platform, campaign_id = "linkedin", await _published_before(world, page.client_id)
    elif known_by == "an older job":
        campaign_id = await _failed(world, page.client_id, {"x": "success"})
        await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="failed",
                            created_at=utcnow() + timedelta(minutes=1), error_details=json.dumps({"linkedin": "no"})))
    elif known_by == "a person":
        campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": "no"})
        assert (await page.confirm(campaign_id)).status_code == 200
        async with world.sessions() as s:
            for post in (await s.execute(select(CampaignPost).where(CampaignPost.campaign_id == campaign_id))).scalars():
                await s.delete(post)
            await s.commit()
    else:
        campaign_id = await _failed(world, page.client_id, {"x": known_by, "linkedin": "no"})
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).status = "partially_published"
        await s.commit()
    before = (await page.job(campaign_id)).error_details

    reply = await page.include(campaign_id, platform, False)
    error = reply.json()["detail"]["error"]
    name = "X" if platform == "x" else "LinkedIn"
    assert (reply.status_code, error["code"]) == (409, "POST_PUBLISHED")
    assert error["message"] == f"The {name} post is published, so it stays in this Campaign."
    assert not (await world.load(Campaign, campaign_id)).excluded_platforms
    assert (await page.job(campaign_id)).error_details == before
    async with world.sessions() as s:
        assert platform in await get_published_platforms_for_campaign(s, campaign_id)


@pytest.mark.parametrize("removed_result, linkedin, status, job_status, kept", [
    ("outcome_unknown", "success", "published", "complete", True),
    ("outcome_unknown", "no", "failed", "failed", True),
    ("x returned 400: no", "success", "published", "complete", False),
    ("x returned 400: no", "no", "failed", "failed", False),
])
async def test_a_removed_platform_does_not_count_for_the_status(world, page, removed_result, linkedin, status, job_status, kept):
    campaign_id = await _failed(
        world, page.client_id, {"x": removed_result, "linkedin": linkedin},
        "partially_published" if linkedin == "success" else "failed",
    )
    assert (await page.include(campaign_id, "x", False)).status_code == 200
    job = await page.job(campaign_id)
    assert json.loads(job.error_details) == {"linkedin": linkedin} | ({"x": removed_result} if kept else {})
    assert ((await world.load(Campaign, campaign_id)).status, job.status) == (status, job_status)
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == (["x"] if kept else [])


async def test_a_removal_never_hides_what_an_earlier_publish_sent(world, page):
    campaign_id = await _failed(world, page.client_id, {"threads": "success"}, "failed")
    await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="failed",
                        created_at=utcnow() + timedelta(minutes=1), error_details=json.dumps({"x": "no", "linkedin": "no"})))
    assert (await page.include(campaign_id, "x", False)).status_code == 200
    assert (await world.load(Campaign, campaign_id)).status == "partially_published"


# ── What a run writes down at its end ────────────────────────────────────────


async def _run(world, monkeypatch, worker, campaign_id, results):
    """The run of the newest publish job, whose platforms answer with ``results``."""
    async with world.sessions() as s:
        job = (await s.execute(
            select(Job).where(Job.campaign_id == campaign_id).order_by(Job.created_at.desc()).limit(1)
        )).scalar_one()
    monkeypatch.setattr(worker, "get_session_context", world.sessions)
    if worker is retry_worker:
        monkeypatch.setattr(worker, "dispatch_publish_for_platform", AsyncMock(return_value=results))
        await worker.run_publish_retry(job.id, campaign_id, next(iter(results)))
    else:
        async with world.sessions() as s:
            await worker.finalize_publish_results(s, job.id, campaign_id, results)
    return await world.load(Campaign, campaign_id), await world.load(Job, job.id)


async def test_a_retry_of_another_platform_keeps_the_unknown_result_of_a_removed_one(world, page, monkeypatch):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": "no"})
    assert (await page.include(campaign_id, "x", False)).status_code == 200
    campaign, job = await _run(world, monkeypatch, retry_worker, campaign_id, {"linkedin": "success"})
    assert (campaign.status, job.status) == ("published", "complete")
    assert json.loads(job.error_details) == {"x": "outcome_unknown", "linkedin": "success"}
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == ["x"]


@pytest.mark.parametrize("out", ["github", "article", "an earlier publish", None])
@pytest.mark.parametrize("worker", [retry_worker, publish_worker])
async def test_a_failed_run_never_hides_what_is_out(world, page, monkeypatch, worker, out):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"}, "published" if out == "github" else "failed")
    if out == "article":
        await world.add(Article(client_id=page.client_id, campaign_id=campaign_id, slug=f"bakery-{campaign_id}",
                                title="Second bakery", html="<p>Lyon</p>", status="published"))
    elif out == "an earlier publish":
        await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="complete",
                            created_at=utcnow() - timedelta(days=1), error_details=json.dumps({"linkedin": "success"})))
    campaign, job = await _run(world, monkeypatch, worker, campaign_id, {"x": "x returned 400: no"})
    assert campaign.status == ("partially_published" if out else "failed")
    assert job.status == "failed" and json.loads(job.error_details) == {"x": "x returned 400: no"}


async def test_a_hidden_article_is_not_out(world, page, monkeypatch):
    campaign_id = await _failed(world, page.client_id, {"x": "no"})
    await world.add(Article(client_id=page.client_id, campaign_id=campaign_id, slug=f"bakery-{campaign_id}",
                            title="Second bakery", html="<p>Lyon</p>", status="hidden"))
    campaign, _ = await _run(world, monkeypatch, retry_worker, campaign_id, {"x": "no"})
    assert campaign.status == "failed"


async def test_a_run_that_breaks_never_hides_what_is_out(world, page):
    campaign_id = await _failed(world, page.client_id, {"linkedin": "success"}, "approved")
    row = await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="publish", status="in_progress",
                              created_at=utcnow() + timedelta(minutes=1)))
    async with world.sessions() as s:
        await publish_worker._settle_after_error(s, row.id, campaign_id, None, RuntimeError("broken"))
    assert (await world.load(Campaign, campaign_id)).status == "partially_published"
    assert (await world.load(Job, row.id)).status == "failed"


async def test_the_format_stays_until_the_person_decides(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"})
    await page.post(campaign_id, "x")
    headers = await world.session(page.user_id)
    reply = await world.http.patch(
        f"/api/v1/campaigns/{campaign_id}/post-formats/x", json={"post_format": "thread"}, headers=headers,
    )
    assert reply.status_code == 409
    message = reply.json()["detail"]["error"]["message"]
    assert "It is live" in message and "Post again anyway" in message


async def test_a_post_without_an_id_breaks_no_other_page(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": "outcome_unknown"})
    for platform in ("x", "linkedin"):
        await page.post(campaign_id, platform)
        assert (await page.confirm(campaign_id, platform)).status_code == 200
    dashboard = await page.get(f"/clients/{page.client_id}/dashboard")
    assert str(campaign_id) in json.dumps(dashboard)
    async with world.sessions() as s:
        exported = await export_account(s, page.user_id)
    (campaign,) = exported["clients"][0]["campaigns"]
    assert {(p["platform"], p["status"], p["platform_post_id"]) for p in campaign["posts"]} == {
        ("x", "published", None), ("linkedin", "published", None),
    }
    if world.is_postgres:  # These queries use Postgres functions.
        listed = await page.get(f"/campaigns?client_id={page.client_id}")
        (row,) = [item for item in listed["items"] if item["id"] == str(campaign_id)]
        assert {(p["platform"], p["status"]) for p in row["posts"]} == {("x", "published"), ("linkedin", "published")}
        numbers = await page.get(f"/analytics/clients/{page.client_id}/posts")
        assert "post_unknown" in json.dumps(numbers)
        async with world.sessions() as s:
            drift = await count_publish_drift(s)
        for post in await page.posts(campaign_id):
            async with world.sessions() as s:
                stored = await s.get(CampaignPost, post.id)
                stored.status = "failed"
                await s.commit()
        async with world.sessions() as s:
            assert await count_publish_drift(s) == drift  # They were never counted.


@pytest.mark.parametrize("noted", [True, False], ids=["media-noted", "older-attempt"])
async def test_a_confirmed_video_can_be_deleted_later(world, page, noted):
    """An open attempt keeps the video. After the confirmation the post counts like every posted one, when its
    attempt noted what it sent (36-9). Without that note nobody can tell, and the video stays."""
    campaign_id = await _failed(world, page.client_id, {"instagram": "outcome_unknown"})
    item_id = uuid.uuid4()
    sent = {SENT_MEDIA_KEY: [str(item_id)]} if noted else {}
    post_id = await page.post(
        campaign_id, "instagram", "reel", media_refs=[str(item_id)], meta={"publish_attempt": ATTEMPT, **sent}
    )

    async def verdict(**meta):
        campaign, post = await world.load(Campaign, campaign_id), await world.load(CampaignPost, post_id)
        now = datetime.now(timezone.utc)
        return video_retention.verdict(
            item_id=item_id, campaign=campaign, posts=[post], publish_open=False, now=now,
            meta={"storage_bucket": video_retention.VIDEO_BUCKET,
                  "storage_path": f"{object_prefix(campaign_id)}/{item_id}.mp4", **meta},
            start=now - timedelta(days=400),
        )

    assert (await verdict()).reason == video_retention.RESULT_UNKNOWN
    assert (await page.confirm(campaign_id, "instagram")).status_code == 200
    after = await verdict()
    if not noted:
        assert after.reason == video_retention.SENT_UNCLEAR
        return
    assert after.reason == video_retention.DONE
    assert after.last_posted_at == ATTEMPT_AT.replace(tzinfo=timezone.utc)
    long_ago, just_now = ((datetime.now(timezone.utc) - timedelta(days=d)).isoformat() for d in (60, 0))
    assert (await verdict(**{video_retention.DONE_SINCE_KEY: long_ago, video_retention.DONE_SEEN_KEY: just_now})).due


async def test_a_campaign_with_a_waiting_schedule_keeps_its_status(world, page):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"}, "approved")
    await world.add(Job(campaign_id=campaign_id, client_id=page.client_id, job_type="scheduled_publish",
                        status="scheduled", scheduled_at=utcnow() + timedelta(days=1)))
    assert (await page.confirm(campaign_id)).json()["campaign_status"] == "approved"
    async with world.sessions() as s:
        assert await get_published_platforms_for_campaign(s, campaign_id) == {"x"}


async def test_the_page_still_opens_when_the_unknown_results_cannot_be_read(world, page, monkeypatch):
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown"})

    async def broken(*_):
        raise RuntimeError("no")

    monkeypatch.setattr(service, "get_last_publish_results_for_campaigns", broken)
    assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == []
    (item,) = (await page.get(f"/campaigns?client_id={page.client_id}"))["items"]
    assert item["unknown_result_platforms"] == []


# ── The screens that show many Campaigns ─────────────────────────────────────


async def _many(world, page, **fields):
    """One Campaign for every way in which a result is unknown or known, and what its screens must say."""
    expected = {}

    async def made(results, unknown, status="failed"):
        campaign_id = await _failed(world, page.client_id, results, status)
        expected[str(campaign_id)] = unknown
        return campaign_id

    await made({"x": "outcome_unknown", "linkedin": "outcome_unknown"}, ["linkedin", "x"])
    await made({"x": "x returned 400: no"}, [])
    await made({"x": "success", "linkedin": "no"}, [], "partially_published")
    await page.post(await made({"linkedin": "no"}, ["x"]), "x")  # only the post knows
    running = await made({"x": "outcome_unknown"}, [])
    await world.add(Job(campaign_id=running, client_id=page.client_id, job_type="publish", status="in_progress"))
    expected[str(await _with_an_older_unknown(world, page))] = ["x"]
    expected[str(await world.campaign(page.client_id))] = []
    if fields:
        async with world.sessions() as s:
            for campaign_id in expected:
                for name, value in fields.items():
                    setattr(await s.get(Campaign, uuid.UUID(campaign_id)), name, value)
            await s.commit()
    return expected


async def test_the_list_says_the_same_as_each_campaign(world, page):
    expected = await _many(world, page)
    items = (await page.get(f"/campaigns?client_id={page.client_id}"))["items"]
    assert {item["id"]: item["unknown_result_platforms"] for item in items} == expected
    for campaign_id, unknown in expected.items():
        assert (await page.get(f"/campaigns/{campaign_id}"))["unknown_result_platforms"] == unknown
    # The agent's list too, and only where there is something to decide.
    seen = (await world.call("list_campaigns", page.full, client_id=page.client_id)).data["campaigns"]
    assert {c["id"]: c["unknown_result_platforms"] for c in seen if "unknown_result_platforms" in c} == {
        campaign_id: unknown for campaign_id, unknown in expected.items() if unknown
    }


async def test_a_week_plan_says_it_too(world, page):
    plan = await world.add(Roadmap(client_id=page.client_id, user_id=page.user_id, brain_dump="Spring",
                                   status="approved"))
    expected = await _many(world, page, roadmap_id=plan.id)
    posts = (await page.get(f"/roadmaps/{plan.id}"))["campaigns"]
    assert {post["id"]: post["unknown_result_platforms"] for post in posts} == expected
    seen = (await world.call("get_week_plan", page.full, week_plan_id=plan.id)).data["posts"]
    assert {p["id"]: p["unknown_result_platforms"] for p in seen if "unknown_result_platforms" in p} == {
        campaign_id: unknown for campaign_id, unknown in expected.items() if unknown
    }


async def test_a_long_list_needs_three_queries(world, page):
    for _ in range(3):
        expected = await _many(world, page)
    ids = [uuid.UUID(campaign_id) for campaign_id in expected]
    async with world.sessions() as s:
        run, calls = s.execute, []

        async def counted(*args, **kwargs):
            calls.append(args)
            return await run(*args, **kwargs)

        s.execute = counted
        found = await service.unknown_result_platforms_by_campaign(s, ids)
        assert found == {uuid.UUID(key): value for key, value in expected.items() if value}
        assert len(calls) == 3
        assert await service.unknown_result_platforms_by_campaign(s, []) == {} and len(calls) == 3


async def test_an_older_schedule_does_not_send_a_platform_that_came_back(world, page, monkeypatch):
    """It was made for every platform while X was removed, so no route looks at it again."""
    campaign_id = await _failed(world, page.client_id, {"x": "outcome_unknown", "linkedin": "no"}, "approved")
    x, linkedin = AsyncMock(return_value="success"), AsyncMock(return_value="success")
    monkeypatch.setattr(publishing, "_publish_x_feed", x)
    monkeypatch.setattr(publishing, "_publish_linkedin_feed", linkedin)
    monkeypatch.setattr(publishing, "_refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, *_: creds))
    monkeypatch.setattr(publishing, "decrypt_credential", lambda _: "{}")
    async with world.sessions() as s:
        results = await publishing.dispatch_publish(s, campaign_id, uuid.uuid4(), [])
        assert results == {"x": "outcome_unknown", "linkedin": "success"}
        x.assert_not_called()
        # The retry is where a person chose Post again anyway.
        assert await publishing.dispatch_publish_for_platform(s, campaign_id, "x") == {"x": "success"}


# ── Posts that only published_posts still knows ──────────────────────────────


async def _published_before(world, client_id):
    """As the release before left it: the retry that worked wiped the results of its job."""
    campaign_id = await _failed(world, client_id, None, "published")
    async with world.sessions() as s:
        job = (await s.execute(select(Job).where(Job.campaign_id == campaign_id))).scalar_one()
        job.status, job.result = "complete", {"targets": ["linkedin", "x"]}
        await s.commit()
    await world.add(PublishedPost(campaign_id=campaign_id, client_id=client_id, platform="linkedin",
                                  platform_post_id="urn:li:share:1", published_at=ATTEMPT_AT))
    return campaign_id


async def test_an_old_post_is_known_everywhere(world, page):
    campaign_id = await _published_before(world, page.client_id)
    other = await _failed(world, page.client_id, {"x": "success"}, "published")
    nothing = await world.campaign(page.client_id)
    async with world.sessions() as s:
        assert await get_published_platforms_for_campaigns(s, [campaign_id, other, nothing]) == {
            campaign_id: {"linkedin"}, other: {"x"},
        }
        campaign = await s.get(Campaign, campaign_id)
        # The targets on the old job name X too, which may have been skipped: that is no proof.
        assert await resolve_publish_targets(s, campaign, None) == ["x"]
        assert await resolve_publish_targets(s, campaign, ["linkedin"]) == []
    assert (await page.get(f"/campaigns/{campaign_id}"))["published_platforms"] == ["linkedin"]
    reply = await world.call("publish_campaign", page.full, campaign_id=campaign_id, platforms=["linkedin"])
    assert reply.error["code"] == "ALREADY_PUBLISHED"


async def test_many_campaigns_need_two_queries(world, page):
    ids = [await _published_before(world, page.client_id) for _ in range(5)]
    async with world.sessions() as s:
        run, calls = s.execute, []

        async def counted(*args, **kwargs):
            calls.append(args)
            return await run(*args, **kwargs)

        s.execute = counted
        assert await get_published_platforms_for_campaigns(s, ids) == dict.fromkeys(ids, {"linkedin"})
        assert len(calls) == 2


@pytest.mark.parametrize("status", ["published", "approved", "failed"])
async def test_the_send_path_leaves_an_old_post_alone(world, page, monkeypatch, status):
    campaign_id = await _published_before(world, page.client_id)
    async with world.sessions() as s:
        (await s.get(Campaign, campaign_id)).status = status
        await s.commit()
    sent = AsyncMock(return_value="success")
    monkeypatch.setattr(publishing, "_publish_linkedin_feed", sent)
    monkeypatch.setattr(publishing, "_publish_x_feed", AsyncMock(return_value="success"))
    monkeypatch.setattr(publishing, "_refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, *_: creds))
    monkeypatch.setattr(publishing, "decrypt_credential", lambda _: "{}")
    async with world.sessions() as s:
        results = await publishing.dispatch_publish(s, campaign_id, uuid.uuid4(), [])
    # A re-publish leaves it out, a first publish names it.
    assert results == {"x": "success"} | ({} if status == "published" else {"linkedin": "already_published"})
    async with world.sessions() as s:
        assert await publishing.dispatch_publish_for_platform(s, campaign_id, "linkedin") == {"linkedin": "already_published"}
    sent.assert_not_called()


async def test_the_runbooks_query_finds_what_nothing_remembers(world, page):
    if not world.is_postgres:
        pytest.skip("written for Postgres")
    runbook = (Path(__file__).parents[3] / "docs" / "launch-runbook.md").read_text(encoding="utf-8")
    query = next(part for part in runbook.split("```sql\n")[1:] if part.startswith("SELECT pc.platform, count(*)"))
    lines = query.split("```")[0].strip().splitlines()
    assert lines[-2].startswith("GROUP BY") and lines[-1].startswith("ORDER BY")
    old = await _published_before(world, page.client_id)  # LinkedIn has its row, X has nothing.
    known = await _published_before(world, page.client_id)
    await world.add(Job(campaign_id=known, client_id=page.client_id, job_type="publish", status="failed",
                        error_details=json.dumps({"x": "success_text_only", "linkedin": "no"})))
    await _failed(world, page.client_id, None, "failed")
    async with world.sessions() as s:
        found = (await s.execute(text("\n".join(["SELECT c.id, c.client_id, pc.platform", *lines[1:-2]])))).all()
        await s.execute(text("\n".join(lines).rstrip(";")))
    assert [(row.id, row.platform) for row in found if row.client_id == page.client_id] == [(old, "x")]
