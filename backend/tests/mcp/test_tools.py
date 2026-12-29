"""The tools through the real endpoint and the real REST routes; only workers and storage are stubs."""
import asyncio
import json
import time
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import update

from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignStatus,
    Client,
    Job,
    Roadmap,
    Subscription,
    utcnow,
)
from app.mcp.registry import TOOL_LEVELS
from tests.mcp.conftest import writes

SOON = "2030-01-15T09:00:00+01:00"
IDEA = "We open a second bakery in Lyon this spring."


# ── Access level ─────────────────────────────────────────────────────────────


async def test_a_draft_token_is_refused_by_every_full_tool(world, setup, workers):
    _, client_id, draft, _ = setup
    campaign_id = await world.campaign(client_id, status="approved")
    for name in [n for n, level in TOOL_LEVELS.items() if level == "full"]:
        error = (await world.call(name, draft, campaign_id=campaign_id, platforms=["x"])).error
        assert error["code"] == "FULL_ACCESS_REQUIRED" and "Full access token" in error["message"]
        assert world.inner == []
    workers.publish.assert_not_called()


async def test_a_draft_token_cannot_touch_scheduled_or_approved_work(world, setup):
    _, client_id, draft, full = setup
    when = utcnow() + timedelta(days=3)
    scheduled = await world.campaign(client_id, status="pending_approval", scheduled_at=when)
    approved = await world.campaign(client_id, status="approved")
    for campaign_id in (scheduled, approved):
        for tool, arguments in (
            ("update_campaign_text", {"x_post": "Changed"}),
            ("reject_campaign", {}),
            ("set_post_format", {"platform": "x", "post_format": "thread"}),
            ("set_platform_inclusion", {"platform": "x", "included": False}),
            ("update_campaign_image", {"image_alt": "A loaf"}),
            ("regenerate_campaign_image", {}),
        ):
            error = (await world.call(tool, draft, campaign_id=campaign_id, **arguments)).error
            assert error["code"] == "FULL_ACCESS_REQUIRED", tool
            assert writes(world) == [], tool
    row = await world.load(Campaign, scheduled)
    assert row.scheduled_at == when and row.x_post == "Plant early." and row.status == "pending_approval"
    assert (await world.call("update_campaign_text", full, campaign_id=scheduled, x_post="Changed")).data["status"]


async def test_a_draft_token_edits_work_that_needs_review(world, setup):
    _, client_id, draft, _ = setup
    campaign_id = await world.campaign(client_id)
    data = (await world.call("update_campaign_text", draft, campaign_id=campaign_id, x_post="Bread day.")).data
    assert data["changed"] == ["x_post"] and data["status"] == "pending_approval"
    assert (await world.load(Campaign, campaign_id)).x_post == "Bread day."


# ── Ownership ────────────────────────────────────────────────────────────────


async def test_another_users_ids_answer_as_if_they_did_not_exist(world, setup):
    user_id, _, _, full = setup
    other = await world.user()
    client_id = await world.client(other, "x")
    campaign_id = await world.campaign(client_id, status="approved")
    job = await world.add(Job(campaign_id=campaign_id, job_type="generation", status="complete"))
    article = await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="a", title="Private", html="<p>secret</p>", status="published",
    ))
    calls = [
        ("get_client", {"client_id": client_id}),
        ("update_client", {"client_id": client_id, "name": "Mine"}),
        ("analyze_voice", {"client_id": client_id}),
        ("create_campaign", {"client_id": client_id, "brain_dump": IDEA}),
        ("get_campaign", {"campaign_id": campaign_id}),
        ("update_campaign_text", {"campaign_id": campaign_id, "x_post": "Mine"}),
        ("list_campaign_media", {"campaign_id": campaign_id}),
        ("start_video_upload", {"campaign_id": campaign_id, "filename": "a.mp4", "content_type": "video/mp4", "byte_size": 10}),
        ("start_video_upload", {"client_id": client_id, "filename": "a.mp4", "content_type": "video/mp4", "byte_size": 10}),
        ("approve_campaign", {"campaign_id": campaign_id}),
        ("publish_campaign", {"campaign_id": campaign_id, "platforms": ["x"]}),
        ("schedule_campaign", {"campaign_id": campaign_id, "platforms": ["x"], "scheduled_at": SOON}),
        ("retry_publish", {"campaign_id": campaign_id, "platform": "x"}),
        ("publish_blog", {"campaign_id": campaign_id, "destination": "hosted_blog"}),
        ("get_job", {"job_id": job.id}),
        ("list_articles", {"client_id": client_id}),
        ("get_article", {"article_id": article.id}),
        ("update_article", {"article_id": article.id, "title": "Mine"}),
        ("get_analytics", {"client_id": client_id}),
    ]
    for tool, arguments in calls:
        real = await world.call(tool, full, **arguments)
        assert real.result.get("isError"), tool
        assert "secret" not in real.http.text and "Private" not in real.http.text
        # What the web app answers to this person for the same call, word for word.
        expected = await world.rest_error(user_id)
        assert expected.items() <= real.error.items(), tool
        assert real.error["code"].endswith("NOT_FOUND") or real.error["code"] == "FORBIDDEN", tool
    assert (await world.load(Client, client_id)).name == "Acme"


# ── Writing ──────────────────────────────────────────────────────────────────


async def test_create_campaign_answers_at_once_and_the_work_goes_on(world, setup, workers):
    _, client_id, draft, _ = setup
    ended = asyncio.Event()

    async def _slow(job_id):
        await asyncio.sleep(0.5)
        async with world.sessions() as s:
            await s.execute(update(Job).where(Job.id == job_id).values(status="complete"))
            await s.commit()
        ended.set()

    workers.generation.side_effect = _slow
    data = (await world.call("create_campaign", draft, client_id=client_id, brain_dump=IDEA)).data
    assert not ended.is_set()
    assert data["campaign_id"] and "get_job" in data["next"]
    job = (await world.call("get_job", draft, job_id=data["job_id"], wait_seconds=10)).data
    assert ended.is_set() and job["status"] == "complete"
    assert data["campaign_id"] in job["next"]


async def test_the_writing_goes_on_when_the_agent_hangs_up(world, setup, workers):
    _, client_id, draft, _ = setup
    ended = asyncio.Event()
    reached = asyncio.Event()

    async def _slow(_job_id):
        reached.set()
        await asyncio.sleep(0.3)
        ended.set()

    workers.generation.side_effect = _slow
    request = asyncio.create_task(world.call("create_campaign", draft, client_id=client_id, brain_dump=IDEA))
    await asyncio.wait_for(reached.wait(), 10)
    request.cancel()
    await asyncio.wait_for(ended.wait(), 10)


async def test_a_plan_limit_is_passed_on_without_retry_advice(world, setup):
    user_id, client_id, draft, _ = setup
    async with world.sessions() as s:
        await s.execute(update(Subscription).where(Subscription.user_id == user_id).values(
            plan_tier="starter", campaigns_used=10_000,
        ))
        await s.commit()
    reply = await world.call("create_campaign", draft, client_id=client_id, brain_dump=IDEA)
    assert reply.error["code"] == "CAMPAIGN_LIMIT_EXCEEDED" and "limit" in reply.error["message"]
    assert "next" not in reply.payload and "again" not in reply.http.text


async def test_an_ended_trial_is_passed_on_without_retry_advice(world, setup):
    user_id, client_id, draft, _ = setup
    async with world.sessions() as s:
        await s.execute(update(Subscription).where(Subscription.user_id == user_id).values(status="trial_expired"))
        await s.commit()
    reply = await world.call("create_campaign", draft, client_id=client_id, brain_dump=IDEA)
    assert reply.error["code"] == "TRIAL_EXPIRED"
    assert "next" not in reply.payload


# ── While a publish or the writing runs ──────────────────────────────────────


@pytest.mark.parametrize("job_type", ["publish", "scheduled_publish"])
async def test_no_edit_while_a_campaign_is_being_published(world, setup, job_type):
    _, client_id, draft, full = setup
    campaign_id = await world.campaign(client_id)
    job = await world.add(Job(campaign_id=campaign_id, client_id=client_id, job_type=job_type, status="in_progress"))
    for token in (draft, full):
        for tool, arguments in (
            ("update_campaign_text", {"x_post": "Changed"}),
            ("reject_campaign", {}),
            ("set_post_content", {"platform": "x", "thread_posts": ["a", "b"]}),
            ("set_post_media", {"platform": "x", "media": []}),
            ("update_campaign_image", {"image_alt": "A loaf"}),
        ):
            reply = await world.call(tool, token, campaign_id=campaign_id, **arguments)
            assert reply.error["code"] == "PUBLISH_IN_PROGRESS", tool
            assert "Wait" in reply.error["message"] and str(job.id) in reply.payload["next"]
            assert writes(world) == []
    for tool, arguments in (("approve_campaign", {}), ("publish_campaign", {"platforms": ["x"]}), ("cancel_schedule", {})):
        reply = await world.call(tool, full, campaign_id=campaign_id, **arguments)
        assert reply.error["code"] == "PUBLISH_IN_PROGRESS" and writes(world) == []


# ── Publishing ───────────────────────────────────────────────────────────────


async def test_platforms_must_be_named(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    for arguments in ({}, {"platforms": []}, {"platforms": None}):
        for tool, more in (("publish_campaign", {}), ("schedule_campaign", {"scheduled_at": SOON})):
            error = (await world.call(tool, full, campaign_id=campaign_id, **arguments, **more)).error
            assert error["code"] == "PLATFORMS_REQUIRED" and "Name the platforms" in error["message"]
            assert writes(world) == []
    workers.publish.assert_not_called()


async def test_a_platform_that_would_be_dropped_is_refused(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved", excluded_platforms=["linkedin"])
    error = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x", "threads"])).error
    assert error["code"] == "PLATFORM_NOT_CONNECTED" and "threads" in error["message"]
    error = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x", "linkedin"])).error
    assert error["code"] == "PLATFORM_NOT_INCLUDED"
    error = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["myspace"])).error
    assert error["code"] == "INVALID_INPUT"
    workers.publish.assert_not_called()


async def test_work_that_needs_review_is_not_published(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    for tool, arguments in (
        ("publish_campaign", {"platforms": ["x"]}),
        ("schedule_campaign", {"platforms": ["x"], "scheduled_at": SOON}),
        ("publish_blog", {"destination": "hosted_blog"}),
        ("publish_blog", {"destination": "github_commit"}),
    ):
        assert (await world.call(tool, full, campaign_id=campaign_id, **arguments)).error["code"] == "NEEDS_APPROVAL"
        assert writes(world) == []


async def test_schedule_move_and_cancel(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    data = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON,
    )).data
    assert data["scheduled_at"].startswith("2030-01-15T08:00:00") and data["platforms"] == ["x"]
    error = (await world.call("publish_campaign", full, campaign_id=campaign_id, platforms=["x"])).error
    assert error["code"] == "ALREADY_SCHEDULED"
    moved = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at="2030-02-01T08:00:00Z",
    )).data
    assert moved["scheduled_at"].startswith("2030-02-01T08:00:00") and moved["platforms"] == ["x"]
    error = (await world.call(
        "schedule_campaign", full, campaign_id=campaign_id, scheduled_at="2030-02-01T08:00:00",
    )).error
    assert "timezone" in error["message"]
    await world.call("cancel_schedule", full, campaign_id=campaign_id)
    row = await world.load(Campaign, campaign_id)
    assert row.scheduled_at is None and row.status == "approved"


# ── From an idea, and from a video, to a published post ──────────────────────


@pytest.fixture
def finished_workers(world, workers):
    """Workers that end at once, as the real ones do when all goes well."""

    async def _write(job_id):
        async with world.sessions() as s:
            job = await s.get(Job, job_id)
            campaign = await s.get(Campaign, job.campaign_id)
            campaign.blog_html = "<h1>Second bakery</h1><p>We open in Lyon.</p>"
            campaign.x_post = campaign.linkedin_post = "We open in Lyon."
            campaign.instagram_caption = "We open in Lyon."
            job.status = "complete"
            await s.commit()

    async def _publish(job_id, campaign_id, platforms, at_once):
        assert at_once
        async with world.sessions() as s:
            (await s.get(Job, job_id)).status = "complete"
            (await s.get(Job, job_id)).error_details = json.dumps({p: "success" for p in platforms})
            (await s.get(Campaign, campaign_id)).status = CampaignStatus.published
            await s.commit()

    workers.generation.side_effect = workers.clip_copy.side_effect = _write
    workers.publish.side_effect = _publish
    return workers


async def test_from_an_idea_to_published(world, setup, finished_workers):
    _, client_id, _, full = setup
    ids = (await world.call("create_campaign", full, client_id=client_id, brain_dump=IDEA)).data
    assert (await world.call("get_job", full, job_id=ids["job_id"], wait_seconds=10)).data["status"] == "complete"
    campaign = (await world.call("get_campaign", full, campaign_id=ids["campaign_id"])).data
    assert campaign["status"] == "pending_approval" and campaign["x_post"] == "We open in Lyon."
    assert {p["platform"] for p in campaign["posts"]} == {"x", "linkedin"}
    assert "approve_campaign" in campaign["next"]
    approved = (await world.call("approve_campaign", full, campaign_id=ids["campaign_id"])).data
    assert approved["status"] == "approved" and "publish_campaign" in approved["next"]
    sent = (await world.call(
        "publish_campaign", full, campaign_id=ids["campaign_id"], platforms=["x", "linkedin"],
    )).data
    job = (await world.call("get_job", full, job_id=sent["job_id"], wait_seconds=10)).data
    assert job["status"] == "complete" and "failure" not in job
    assert job["platforms"] == {"x": {"result": "success"}, "linkedin": {"result": "success"}}
    assert set(finished_workers.publish.call_args.args[2]) == {"x", "linkedin"}


async def test_from_a_video_file_to_a_published_reel(world, setup, finished_workers, storage):
    user_id, _, _, full = setup
    client_id = await world.client(user_id, "instagram")
    started = (await world.call(
        "start_video_upload", full, client_id=client_id, filename="oven.mp4", content_type="video/mp4", byte_size=5_000_000,
    )).data
    assert started["upload"]["method"] == "PUT" and "token=signed-token" in started["upload"]["url"]
    assert started["upload"]["url"].startswith("https://store.example/storage/v1/object/upload/sign/")
    ready = (await world.call(
        "confirm_video_upload", full, client_id=client_id, staged_id=started["staged_id"], upload_token=started["upload_token"],
    )).data
    plan = (await world.call("plan_media_campaign", full, client_id=client_id, media_tokens=[ready["media_token"]])).data
    row = plan["platforms"][0]
    assert row["platform"] == "instagram" and "reel" in row["formats"]
    ids = (await world.call(
        "create_media_campaign", full, client_id=client_id, media_tokens=[ready["media_token"]],
        platforms=[{"platform": "instagram", "post_format": "reel"}], note="Our new oven.",
    )).data
    assert (await world.call("get_job", full, job_id=ids["job_id"], wait_seconds=10)).data["status"] == "complete"
    post = (await world.call("get_campaign", full, campaign_id=ids["campaign_id"])).data["posts"][0]
    assert post["platform"] == "instagram" and post["post_format"] == "reel" and post["media_refs"]
    assert (await world.call("approve_campaign", full, campaign_id=ids["campaign_id"])).data["status"] == "approved"
    sent = (await world.call("publish_campaign", full, campaign_id=ids["campaign_id"], platforms=["instagram"])).data
    job = (await world.call("get_job", full, job_id=sent["job_id"], wait_seconds=10)).data
    assert job["status"] == "complete" and job["platforms"] == {"instagram": {"result": "success"}}


# ── Reading ──────────────────────────────────────────────────────────────────


async def test_the_read_tools_answer(world, setup):
    user_id, client_id, draft, full = setup
    campaign_id = await world.campaign(client_id, status="published", blog_html="<h1>Hi</h1>", campaign_type="blog_full")
    article = await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="hi", title="Hi", html="<p>Hi</p>", status="published",
    ))
    client = (await world.call("get_client", draft, client_id=client_id)).data
    assert {p["platform"] for p in client["connected_platforms"]} == {"x", "linkedin"}
    assert "encrypted" not in json.dumps(client)
    assert (await world.call("list_clients", draft)).data["clients"][0]["id"] == str(client_id)
    assert (await world.call("list_week_plans", draft)).data["total"] == 0
    assert (await world.call("get_article", draft, article_id=article.id)).data["html"] == "<p>Hi</p>"
    assert (await world.call("list_campaign_media", draft, campaign_id=campaign_id)).data["images"] == []
    if world.is_postgres:  # these queries are written for Postgres
        assert (await world.call("get_analytics", draft, client_id=client_id)).data["summary"] is not None
        articles = (await world.call("list_articles", draft, client_id=client_id)).data["articles"]
        assert [a["id"] for a in articles] == [str(article.id)]
        listed = (await world.call("list_campaigns", draft, client_id=client_id, status=["published"])).data
        assert [c["id"] for c in listed["campaigns"]] == [str(campaign_id)]


async def test_a_week_plan_with_a_wrong_id_to_leave_out_schedules_nothing(world, setup):
    user_id, client_id, draft, full = setup
    plan = await world.add(Roadmap(
        user_id=user_id, client_id=client_id, brain_dump=IDEA, status="ready", week_start_date=date(2030, 1, 7),
    ))
    kept = await world.campaign(client_id, roadmap_id=plan.id)
    left_out = await world.campaign(client_id, roadmap_id=plan.id)
    shown = (await world.call("get_week_plan", draft, week_plan_id=plan.id)).data
    assert {p["id"] for p in shown["posts"]} == {str(kept), str(left_out)}
    reply = await world.call("approve_week_plan", full, week_plan_id=plan.id, leave_out_campaign_ids=[uuid.uuid4()])
    assert reply.error["code"] == "INVALID_INPUT" and writes(world) == []
    await world.call("approve_week_plan", full, week_plan_id=plan.id, leave_out_campaign_ids=[left_out])
    assert (await world.load(Campaign, left_out)).status == "rejected"
    assert (await world.load(Campaign, kept)).status == "approved"


async def test_an_article_is_changed_and_brought_back(world, setup):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="published")
    article = await world.add(Article(
        client_id=client_id, campaign_id=campaign_id, slug="hi", title="Hi", html="<p>Old</p>", status="published",
    ))
    await world.add(ArticleRevision(
        article_id=article.id, revision_number=1, title="Hi", html="<p>Old</p>", source="initial",
    ))
    changed = (await world.call("update_article", full, article_id=article.id, html="<p>New</p>")).data
    assert changed["next"] == "The change is live."
    revisions = (await world.call("get_article", full, article_id=article.id)).data["revisions"]
    assert [r["revision_number"] for r in revisions] == [2, 1]
    old = (await world.call(
        "get_article", full, article_id=article.id, revision_number=revisions[-1]["revision_number"],
    )).data
    assert old["html"] == "<p>Old</p>"
    await world.call("restore_article_revision", full, article_id=article.id, revision_number=old["revision_number"])
    assert (await world.load(Article, article.id)).html == "<p>Old</p>"


async def test_get_job_waits_no_longer_than_asked(world, setup):
    _, client_id, draft, _ = setup
    campaign_id = await world.campaign(client_id)
    job = await world.add(Job(campaign_id=campaign_id, client_id=client_id, job_type="generation", status="in_progress"))
    began = time.monotonic()
    data = (await world.call("get_job", draft, job_id=job.id, wait_seconds=2)).data
    assert time.monotonic() - began < 4 and data["status"] == "in_progress"
    assert (await world.call("get_job", draft, job_id=job.id, wait_seconds=26)).error["code"] == "INVALID_INPUT"


async def test_a_jobs_raw_error_is_not_shown(world, setup):
    _, client_id, draft, _ = setup
    campaign_id = await world.campaign(client_id)
    job = await world.add(Job(
        campaign_id=campaign_id, client_id=client_id, job_type="generation", status="failed",
        error_details="Traceback (most recent call last): sqlalchemy.exc.OperationalError",
    ))
    reply = await world.call("get_job", draft, job_id=job.id)
    assert reply.data["failure"] and "Traceback" not in reply.http.text and "sqlalchemy" not in reply.http.text


# ── Errors ───────────────────────────────────────────────────────────────────


async def test_wrong_arguments_are_explained_without_the_value(world, setup):
    _, client_id, draft, _ = setup
    reply = await world.call("get_client", draft, client_id="sk-secret-value")
    assert reply.error["code"] == "INVALID_INPUT" and "client_id" in reply.error["message"]
    assert "sk-secret-value" not in reply.http.text
    reply = await world.call("create_campaign", draft, client_id=client_id, brain_dump=IDEA, publish_now=True)
    assert "publish_now" in reply.error["message"] and world.inner == []


async def test_a_crash_shows_a_plain_message(world, setup, monkeypatch):
    _, client_id, draft, _ = setup

    async def _boom(*_a, **_k):
        raise ValueError("password=hunter2")

    from app.mcp.caller import ApiCaller

    monkeypatch.setattr(ApiCaller, "get", _boom)
    reply = await world.call("list_clients", draft)
    assert reply.error["code"] == "INTERNAL_ERROR"
    assert "hunter2" not in reply.http.text and "ValueError" not in reply.http.text
