"""One change at a time for each Campaign, one deadline for each call, and no change while something writes."""
import asyncio
import time
import uuid
from datetime import date, timedelta

import pytest

from app.db.repositories.models import Campaign, CampaignPost, Job, PostFormat, Roadmap, utcnow
from app.mcp import caller
from tests.mcp.conftest import writes

IDEA = "We open a second bakery in Lyon this spring."


def _start(world, token, tool, **arguments) -> asyncio.Task:
    """The call in a task of its own. ``world.call`` would clear the list of inner calls."""
    arguments = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in arguments.items()}
    return asyncio.create_task(world.rpc("tools/call", {"name": tool, "arguments": arguments}, token))


async def _stays_out(world, task: asyncio.Task) -> None:
    """The second call does nothing at all while the first one's change is open."""
    before = len(world.inner)
    await asyncio.sleep(0.4)
    assert world.inner[before:] == [] and not task.done()


# ── Turns ────────────────────────────────────────────────────────────────────


async def test_an_edit_waits_for_a_publish(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    held = world.hold("POST", f"/campaigns/{campaign_id}/publish")
    publish = _start(world, full, "publish_campaign", campaign_id=campaign_id, platforms=["x"])
    await asyncio.wait_for(held.reached.wait(), 10)
    edit = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Changed")
    await _stays_out(world, edit)
    held.release()
    assert (await publish).data["job_id"]
    assert (await edit).error["code"] == "PUBLISH_IN_PROGRESS"
    assert (await world.load(Campaign, campaign_id)).x_post == "Plant early."


async def test_a_publish_waits_for_an_edit_and_then_sees_it(world, setup, workers):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    held = world.hold("PATCH", f"/campaigns/{campaign_id}")
    edit = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Changed")
    await asyncio.wait_for(held.reached.wait(), 10)
    publish = _start(world, full, "publish_campaign", campaign_id=campaign_id, platforms=["x"])
    await _stays_out(world, publish)
    held.release()
    assert "approve_campaign again" in (await edit).data["next"]
    # The new text was never approved.
    assert (await publish).error["code"] == "NEEDS_APPROVAL"
    workers.publish.assert_not_called()


async def test_another_campaign_does_not_wait(world, setup):
    _, client_id, _, full = setup
    busy, free = await world.campaign(client_id), await world.campaign(client_id)
    held = world.hold("PATCH", f"/campaigns/{busy}")
    first = _start(world, full, "update_campaign_text", campaign_id=busy, x_post="Changed")
    await asyncio.wait_for(held.reached.wait(), 10)
    second = await asyncio.wait_for(_start(world, full, "update_campaign_text", campaign_id=free, x_post="Changed"), 10)
    assert second.data["changed"] == ["x_post"] and not first.done()
    held.release()
    await first


@pytest.mark.parametrize("ending", ["out of time", "agent gone"])
async def test_the_turn_lasts_until_the_route_has_answered(world, setup, workers, monkeypatch, ending):
    """The tool call can be over while its route still publishes."""
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id, status="approved")
    held = world.hold("POST", f"/campaigns/{campaign_id}/publish")
    if ending == "out of time":
        monkeypatch.setattr(caller, "CALL_TIMEOUT_SECONDS", 1.5)
    publish = _start(world, full, "publish_campaign", campaign_id=campaign_id, platforms=["x"])
    await asyncio.wait_for(held.reached.wait(), 10)
    monkeypatch.setattr(caller, "CALL_TIMEOUT_SECONDS", 60.0)
    if ending == "out of time":
        reply = await publish
        assert reply.error["code"] == "STILL_WORKING" and "look at the result" in reply.error["message"]
    else:
        publish.cancel()
        await asyncio.gather(publish, return_exceptions=True)
    edit = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Changed")
    await _stays_out(world, edit)
    workers.publish.assert_not_called()
    held.release()
    # The route finished all the same, and the edit sees its publish.
    assert (await edit).error["code"] == "PUBLISH_IN_PROGRESS"
    workers.publish.assert_awaited_once()


async def test_waiting_for_a_turn_ends_with_the_deadline(world, setup, monkeypatch):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    held = world.hold("PATCH", f"/campaigns/{campaign_id}")
    first = _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="First")
    await asyncio.wait_for(held.reached.wait(), 10)
    monkeypatch.setattr(caller, "CALL_TIMEOUT_SECONDS", 0.5)
    began = time.monotonic()
    reply = await _start(world, full, "update_campaign_text", campaign_id=campaign_id, x_post="Second")
    assert reply.error["code"] == "CAMPAIGN_BUSY" and "Nothing was changed" in reply.error["message"]
    assert time.monotonic() - began < 5
    held.release()
    await first
    assert (await world.load(Campaign, campaign_id)).x_post == "First"


async def test_the_deadline_is_one_for_the_whole_call(world, setup, monkeypatch):
    """The wait for a turn and each read use up the same time: the change is not even sent."""
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    held = world.hold("GET", f"/campaigns/{campaign_id}")
    monkeypatch.setattr(caller, "CALL_TIMEOUT_SECONDS", 0.5)
    began = time.monotonic()
    reply = await world.call("update_campaign_text", full, campaign_id=campaign_id, x_post="Changed")
    assert reply.error["code"] == "TIMED_OUT" and "Nothing was changed" in reply.error["message"]
    assert time.monotonic() - began < 5 and writes(world) == []
    held.release()


def test_the_deadline_is_below_the_gateways():
    assert caller.CALL_TIMEOUT_SECONDS == 110


# ── Week plans ───────────────────────────────────────────────────────────────


async def _week(world, user_id, client_id, status="ready", posts=2):
    plan = await world.add(Roadmap(
        user_id=user_id, client_id=client_id, brain_dump=IDEA, status=status, week_start_date=date(2030, 1, 7),
    ))
    return plan.id, [await world.campaign(client_id, roadmap_id=plan.id) for _ in range(posts)]


async def test_an_edit_waits_for_the_approval_of_its_week(world, setup):
    user_id, client_id, _, full = setup
    plan_id, posts = await _week(world, user_id, client_id)
    held = world.hold("POST", f"/roadmaps/{plan_id}/approve")
    approve = _start(world, full, "approve_week_plan", week_plan_id=plan_id)
    await asyncio.wait_for(held.reached.wait(), 10)
    edits = [_start(world, full, "update_campaign_text", campaign_id=post, x_post="Changed") for post in posts]
    await _stays_out(world, edits[0])
    assert not edits[1].done()
    held.release()
    assert (await approve).data["scheduled_count"] == 2
    for edit in edits:
        assert (await edit).data["status"] == "pending_approval"


async def test_restoring_a_post_takes_its_turn(world, setup):
    user_id, client_id, _, full = setup
    _, [post] = await _week(world, user_id, client_id, posts=1)
    await world.call("reject_campaign", full, campaign_id=post)
    held = world.hold("POST", f"/campaigns/{post}/restore")
    restore = _start(world, full, "restore_campaign", campaign_id=post)
    await asyncio.wait_for(held.reached.wait(), 10)
    edit = _start(world, full, "update_campaign_text", campaign_id=post, x_post="Changed")
    await _stays_out(world, edit)
    held.release()
    assert (await restore).data["status"] == "pending_approval" and (await edit).data["changed"] == ["x_post"]


async def test_a_week_is_not_approved_while_a_post_is_being_drafted(world, setup):
    user_id, client_id, _, full = setup
    plan_id, posts = await _week(world, user_id, client_id)
    job = await _draft(world, client_id, posts[1], "thread")
    reply = await world.call("approve_week_plan", full, week_plan_id=plan_id)
    assert reply.error["code"] == "STILL_WRITING" and str(job.id) in reply.payload["next"] and writes(world) == []
    assert reply.error["detail"]["campaign_id"] == str(posts[1])
    # A post that is left out holds nothing back.
    await world.call("approve_week_plan", full, week_plan_id=plan_id, leave_out_campaign_ids=[posts[1]])
    assert (await world.load(Campaign, posts[0])).status == "approved"


# ── While something writes ───────────────────────────────────────────────────


async def _draft(world, client_id, campaign_id, post_format):
    platform = "linkedin" if post_format == "document" else "x"
    await world.add(CampaignPost(
        campaign_id=campaign_id, client_id=client_id, platform=platform, post_format=PostFormat(post_format), content={},
    ))
    return await world.add(Job(
        campaign_id=campaign_id, client_id=client_id, job_type="format_generation", status="in_progress", started_at=utcnow(),
    ))


@pytest.mark.parametrize("post_format", ["thread", "poll", "document"])
async def test_no_approval_while_a_post_is_being_drafted(world, setup, post_format):
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    job = await _draft(world, client_id, campaign_id, post_format)
    reply = await world.call("approve_campaign", full, campaign_id=campaign_id)
    assert reply.error["code"] == "STILL_WRITING" and str(job.id) in reply.payload["next"] and writes(world) == []


CHANGES = (
    ("approve_campaign", {}),
    ("update_campaign_text", {"x_post": "Changed"}),
    ("reject_campaign", {}),
    ("set_post_format", {"platform": "x", "post_format": "thread"}),
    ("set_post_content", {"platform": "x", "thread_posts": ["a", "b"]}),
    ("set_platform_inclusion", {"platform": "x", "included": False}),
    ("set_post_media", {"platform": "x", "media": []}),
    ("update_campaign_image", {"image_alt": "A loaf"}),
    ("regenerate_campaign_image", {}),
)


async def _all_refused(world, token, campaign_id, step):
    for tool, arguments in CHANGES:
        reply = await world.call(tool, token, campaign_id=campaign_id, **arguments)
        assert reply.error["code"] == "STILL_WRITING" and "Wait" in reply.error["message"], tool
        assert step in reply.payload["next"] and writes(world) == [], tool
    seen = (await world.call("get_campaign", token, campaign_id=campaign_id)).data
    assert seen["writing"] is True and step in seen["next"] and "approve_campaign" not in seen["next"]


async def test_nothing_changes_while_a_new_campaign_is_being_written(world, setup):
    _, client_id, _, full = setup
    made = (await world.call("create_campaign", full, client_id=client_id, brain_dump=IDEA)).data
    await _all_refused(world, full, made["campaign_id"], f"get_job with job_id {made['job_id']}")
    async with world.sessions() as s:
        (await s.get(Job, uuid.UUID(made["job_id"]))).status = "complete"
        await s.commit()
    assert (await world.call("update_campaign_text", full, campaign_id=made["campaign_id"], x_post="Mine")).data["changed"]


@pytest.mark.parametrize("status", ["pending", "in_progress"])
async def test_writing_from_before_a_restart_holds_for_half_an_hour(world, setup, status):
    """No note of the job is left in the process, so there is no id to give."""
    _, client_id, _, full = setup
    campaign_id = await world.campaign(client_id)
    await world.add(Job(campaign_id=campaign_id, client_id=client_id, job_type="generation", status=status))
    await _all_refused(world, full, campaign_id, "Call get_campaign again in a few minutes")
    old = await world.campaign(client_id, created_at=utcnow() - timedelta(minutes=31))
    await world.add(Job(campaign_id=old, client_id=client_id, job_type="generation", status=status))
    assert (await world.call("reject_campaign", full, campaign_id=old)).data["status"] == "rejected"


async def test_nothing_changes_while_captions_are_being_written(world, setup):
    _, client_id, _, full = setup
    job_id = uuid.uuid4()
    campaign_id = await world.campaign(
        client_id, origin={"type": "media", "title": "Our oven", "platforms": ["x"], "item_count": 1, "copy_job_id": str(job_id)},
    )
    await world.add(Job(
        id=job_id, campaign_id=campaign_id, client_id=client_id, job_type="clip_copy_generation", status="in_progress", started_at=utcnow(),
    ))
    await _all_refused(world, full, campaign_id, f"get_job with job_id {job_id}")


@pytest.mark.parametrize("status", ["pending", "generating"])
async def test_nothing_changes_while_the_week_is_being_written(world, setup, status):
    user_id, client_id, _, full = setup
    plan_id, [post] = await _week(world, user_id, client_id, status, posts=1)
    await _all_refused(world, full, post, f"get_week_plan with week_plan_id {plan_id}")
    reply = await world.call("approve_week_plan", full, week_plan_id=plan_id)
    assert reply.error["code"] == "STILL_WRITING" and str(plan_id) in reply.payload["next"] and writes(world) == []


async def test_writing_beside_it_holds_nothing_back(world, setup):
    _, client_id, _, full = setup
    writing, done = await world.campaign(client_id), await world.campaign(client_id)
    await world.add(Job(campaign_id=writing, client_id=client_id, job_type="generation", status="in_progress"))
    await world.add(Job(campaign_id=done, client_id=client_id, job_type="generation", status="complete"))
    assert (await world.call("approve_campaign", full, campaign_id=done)).data["status"] == "approved"


async def test_after_a_failed_writing_the_next_step_is_to_write_again(world, setup):
    user_id, client_id, _, full = setup
    empty = {"x_post": None, "linkedin_post": None}
    campaign_id = await world.campaign(client_id, **empty)
    await world.add(Job(campaign_id=campaign_id, client_id=client_id, job_type="generation", status="failed"))
    seen = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert "failed or stopped" in seen["next"] and "regenerate_campaign" in seen["next"] and "approve" not in seen["next"]
    media = await world.campaign(client_id, origin={"type": "media", "title": "Our oven"}, **empty)
    assert "write_media_post_text" in (await world.call("get_campaign", full, campaign_id=media)).data["next"]
