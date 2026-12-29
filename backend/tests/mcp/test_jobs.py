"""``get_job`` and the other results an agent reads: what they say, how long they wait, and what they leave out."""
import json
import time
import uuid
from datetime import date

import pytest

from app.db.repositories.models import Campaign, Job, Roadmap
from app.mcp.caller import ApiError
from app.mcp.tools import jobs
from app.services.publish_results import publish_result_message


async def _job(world, client_id, job_type, status, details):
    campaign_id = await world.campaign(client_id)
    job = await world.add(Job(
        campaign_id=campaign_id, client_id=client_id, job_type=job_type, status=status,
        error_details=json.dumps(details) if isinstance(details, dict) else details,
    ))
    return job.id


@pytest.mark.parametrize("status, details, expected", [
    ("complete", {"x": "success"}, {"platforms": {"x": {"result": "success"}}}),
    ("failed", {"x": "over_limit", "linkedin": "success"}, {"platforms": {
        "x": {"result": "failed", "message": publish_result_message("x", "over_limit")}, "linkedin": {"result": "success"},
    }}),
    ("failed", {"x": "outcome_unknown"}, {"platforms": {
        "x": {"result": "failed", "message": publish_result_message("x", "outcome_unknown")},
    }}),
    ("failed", {"general": "The Campaign has no connected account."}, {"failure": "The Campaign has no connected account."}),
    ("failed", {"x": "x returned 500: secret body"}, {"platforms": {
        "x": {"result": "failed", "message": publish_result_message("x", "x returned 500: secret body")},
    }}),
    # Whatever is or is not recorded, a failure has a reason.
    ("failed", None, {"failure": jobs._NO_REASON}),
    ("failed", {}, {"failure": jobs._NO_REASON}),
    ("failed", "not json", {"failure": jobs._NO_REASON}),
    ("failed", {"x": "success"}, {"platforms": {"x": {"result": "success"}}, "failure": jobs._NO_REASON}),
])
async def test_what_a_publish_job_says(world, setup, status, details, expected):
    _, client_id, draft, _ = setup
    for job_type in ("publish", "scheduled_publish"):
        reply = await world.call("get_job", draft, job_id=await _job(world, client_id, job_type, status, details))
        assert {k: v for k, v in reply.data.items() if k in ("platforms", "failure")} == expected
        assert "secret body" not in reply.http.text


@pytest.mark.parametrize("status, details, expected", [
    ("complete", {"pr_url": "https://github.com/a/b/pull/7", "title": "Hi"}, {"pr_url": "https://github.com/a/b/pull/7"}),
    ("complete", {"commit_sha": "abc123", "repo_full_name": "a/b"}, {"commit_sha": "abc123", "repo_full_name": "a/b"}),
    ("failed", {"platform": "github_pages", "message": "No repository selected"}, {"failure": "No repository selected"}),
    ("failed", None, {"failure": jobs._UNEXPECTED}),
])
async def test_what_a_github_job_says(world, setup, status, details, expected):
    _, client_id, draft, _ = setup
    data = (await world.call("get_job", draft, job_id=await _job(world, client_id, "github_publish", status, details))).data
    shown = ("pr_url", "commit_sha", "repo_full_name", "failure")
    assert {k: v for k, v in data.items() if k in shown} == expected


# ── Waiting ──────────────────────────────────────────────────────────────────


class Clock:
    """Time that moves only when something waits."""

    def __init__(self, monkeypatch):
        self.now = 1000.0
        monkeypatch.setattr(jobs.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(jobs.asyncio, "sleep", self._sleep)

    async def _sleep(self, seconds):
        self.now += seconds


@pytest.mark.parametrize("seconds, looks", [(0, 1), (1, 2), (2, 3), (4, 4), (25, 8)])
async def test_the_wait_uses_all_the_time_asked_for(monkeypatch, seconds, looks):
    clock, seen = Clock(monkeypatch), []

    async def _read():
        seen.append(clock.now - 1000.0)
        return {"status": "in_progress"}

    await jobs.wait_until(_read, lambda j: True, seconds)
    assert seen[-1] == pytest.approx(seconds) and len(seen) == looks


async def test_a_limit_met_while_waiting_does_not_end_the_wait_early(monkeypatch):
    clock, seen = Clock(monkeypatch), []

    async def _read():
        seen.append(clock.now - 1000.0)
        if len(seen) == 2:
            error = ApiError("RATE_LIMIT_EXCEEDED", "Too many calls.", status=429)
            error.retry_after = 10
            raise error
        return {"status": "in_progress" if clock.now < 1011 else "complete"}

    assert (await jobs.wait_until(_read, lambda j: j["status"] == "in_progress", 25))["status"] == "complete"
    assert seen[:2] == [0.0, 1.0] and seen[2] >= 11.0


async def test_a_job_that_ends_in_the_last_second_is_seen(world, setup):
    _, client_id, draft, _ = setup
    job_id = await _job(world, client_id, "generation", "in_progress", None)
    began = time.monotonic()
    data = (await world.call("get_job", draft, job_id=job_id, wait_seconds=1)).data
    assert 0.9 < time.monotonic() - began < 4 and data["status"] == "in_progress"
    assert [path for _, path in world.inner] == [f"/jobs/{job_id}"] * 2


async def test_a_limit_says_how_long_to_wait(world, setup):
    _, client_id, draft, _ = setup
    job_id = await _job(world, client_id, "generation", "in_progress", None)
    for _ in range(60):
        assert (await world.call("get_job", draft, job_id=job_id)).data
    reply = await world.call("get_job", draft, job_id=job_id)
    assert reply.error["code"] == "RATE_LIMIT_EXCEEDED"
    seconds = int(reply.payload["next"].split()[1])
    assert 1 <= seconds <= 61 and f"Wait {seconds} seconds" in reply.error["message"]


# ── Lists and edits ──────────────────────────────────────────────────────────


async def test_a_cut_list_of_week_plans_says_so(world, setup):
    user_id, client_id, draft, _ = setup
    for _ in range(3):
        await world.add(Roadmap(
            user_id=user_id, client_id=client_id, brain_dump="x" * 20, status="ready", week_start_date=date(2030, 1, 7),
        ))
    first = (await world.call("list_week_plans", draft, page_size=2)).data
    assert len(first["week_plans"]) == 2 and first["total"] == 3 and "page 2" in first["next"]
    last = (await world.call("list_week_plans", draft, page_size=2, page=2)).data
    assert len(last["week_plans"]) == 1 and "page" not in last["next"]
    assert len({p["id"] for p in first["week_plans"] + last["week_plans"]}) == 3


async def test_cut_analytics_say_so(world, setup, monkeypatch):
    _, client_id, draft, _ = setup
    from app.mcp.caller import ApiCaller

    async def _get(self, path, query=None, **params):
        return {"total": 1} if path.endswith("/summary") else {"items": [{"published_post_id": str(i)} for i in range(5)]}

    monkeypatch.setattr(ApiCaller, "get", _get)
    first = (await world.call("get_analytics", draft, client_id=client_id, page_size=3)).data
    assert len(first["posts"]) == 3 and first["total_posts"] == 5 and "page 2" in first["next"]
    last = (await world.call("get_analytics", draft, client_id=client_id, page_size=3, page=2)).data
    assert [p["published_post_id"] for p in last["posts"]] == ["3", "4"] and "page" not in last["next"]


async def test_analytics_tell_the_formats_of_one_platform_apart(world, setup, monkeypatch):
    _, client_id, draft, _ = setup
    from app.mcp.caller import ApiCaller

    post = {
        "published_post_id": "1", "platform": "instagram", "post_format": "reel", "published_at": "2026-12-28T09:00:00Z",
        "latest_impressions": 400, "latest_reach": 350, "latest_avg_watch_ms": 4200,
        "last_checked_at": "2026-12-28T10:00:00Z", "campaign_id": "2", "trial": "auto", "last_reason": "token_expired",
    }

    async def _get(self, path, query=None, **params):
        return {"total": 1} if path.endswith("/summary") else {"items": [{**post, "series": [1]}]}

    monkeypatch.setattr(ApiCaller, "get", _get)
    [given] = (await world.call("get_analytics", draft, client_id=client_id)).data["posts"]
    assert {key: given[key] for key in post} == post and "series" not in given


async def test_an_edit_reports_what_really_changed(world, setup):
    _, client_id, draft, _ = setup
    campaign_id = await world.campaign(client_id, blog_html="<h1>Old</h1><p>Text.</p>")

    async def edit(**texts):
        return (await world.call("update_campaign_text", draft, campaign_id=campaign_id, **texts)).data

    same = await edit(x_post="Plant early.", linkedin_post="Plant now.")
    assert same["changed"] == ["linkedin_post"] and "cleared" not in same
    nothing = await edit(x_post="Plant early.")
    assert nothing["changed"] == [] and "Nothing changed" in nothing["next"]
    cleared = await edit(x_post="")
    assert cleared["changed"] == cleared["cleared"] == ["x_post"]
    assert not (await world.load(Campaign, campaign_id)).x_post
    assert (await edit(blog_title="New"))["changed"] == ["blog_title"]
    assert (await edit(blog_title="New"))["changed"] == []
    assert (await edit(blog_html="<h1>New</h1><p>Other.</p>"))["changed"] == ["blog_html"]


async def test_a_voice_profile_is_never_emptied_and_sliders_take_no_other_name(world, setup):
    _, client_id, draft, _ = setup
    reply = await world.call("update_client", draft, client_id=client_id, brand_voice_profile={})
    assert reply.error["code"] == "INVALID_INPUT" and world.inner == []
    reply = await world.call("submit_voice_questionnaire", draft, client_id=client_id, tone_sliders={
        "formal_casual": 1, "professional_friendly": 1, "concise_elaborate": 1, "funny": 5,
    })
    assert reply.error["code"] == "INVALID_INPUT" and "funny" in reply.error["message"] and world.inner == []


async def test_the_refusal_for_a_draft_token_names_the_page(world, setup):
    _, _, draft, _ = setup
    reply = await world.call("approve_campaign", draft, campaign_id=uuid.uuid4())
    assert "under Account, AI agents" in reply.error["message"]
