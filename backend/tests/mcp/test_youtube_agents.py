"""An AI agent makes, reads, schedules and sends a YouTube Short through ``/mcp`` (story 32-6)."""
import json
import re
from datetime import timedelta
from typing import get_args
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.security import decrypt_credential, encrypt_credential
from app.db.repositories.jobs import set_scheduled_platforms
from app.db.repositories.models import Campaign, Clip, Job, PostFormat, utcnow
from app.mcp.registry import TOOLS
from app.mcp.server import AgentTool
from app.mcp.tools._types import ASK_FOR_SHORT, PublishPlatform, SocialPlatform
from app.mcp.tools.post_formats import PostFormatName
from app.routers.publishing import ALL_PLATFORMS
from app.services import youtube_publish
from app.services.post_formats import VALID_FORMATS_BY_PLATFORM
from tests.mcp.conftest import writes
from tests.mcp.real_app import app
from tests.mcp.studio import Studio, real_workers
from tests.mcp.test_youtube_short import no_answer_after_the_last_piece
from tests.mcp.test_youtube_short import short as live  # noqa: F401  (publishes for real, against a pretend YouTube)
from tests.mcp.youtube_world import VIDEO, google_says, pretend

SOON = "2030-01-15T09:00:00+01:00"
OPEN = "Say if this video is made for kids."
ASKS = "ask them that too and never guess"
STUDIO = "in YouTube Studio, under Content. "
HIDDEN = "A private, unlisted or still processing Short does not show on the channel page."
NO_TIME = "the Short has no time and does not go out with it"
WIDE = "This clip is wider than it is tall. A Short must be vertical or square."


@pytest.fixture
def short(world, monkeypatch):
    return pretend(monkeypatch, world)


def _id(short):
    return short.campaign_id if short.world.is_postgres else short.campaign_id.hex


async def _call(short, tool: str, *, scope: str = "full", **arguments):
    token = await short.world.token(short.user_id, scope)
    return await short.world.call(tool, token, campaign_id=short.campaign_id, **arguments)


async def _call_job(short):
    token = await short.world.token(short.user_id)
    return await short.world.call("get_job", token, job_id=(await short.job()).id)


async def _read(short) -> dict:
    """The youtube post as get_campaign gives it."""
    posts = (await _call(short, "get_campaign")).data["posts"]
    return next(p for p in posts if p["platform"] == "youtube")


async def _set(short, **arguments):
    media = arguments.pop("media", [{"media_id": short.media_id}])
    return await _call(short, "set_post_media", platform="youtube", media=media, **arguments)


async def _without_short(short) -> None:
    await short.sql("DELETE FROM campaign_posts WHERE campaign_id = :c", c=_id(short))


# ── One Short, from nothing to ready ─────────────────────────────────────────


@pytest.mark.parametrize("tool, arguments", [
    ("set_platform_inclusion", {"included": True}), ("set_post_format", {"post_format": "short"}),
])
async def test_an_agent_makes_a_short_and_reads_all_of_it_back(short, tool, arguments):
    await short.make(answer=None)
    await _without_short(short)
    before = await _read(short)
    assert before["included"] is False and "no YouTube Short" in before["note"] and "problems" not in before
    added = (await _call(short, tool, platform="youtube", **arguments)).data
    assert (added["post_format"], added["included"], added["ready"]) == ("short", True, False)
    assert {"Choose a video.", OPEN} <= set(added["problems"])
    assert "set_post_media" in added["next"] and ASKS in added["next"]

    # The question stays open until the person answers it.
    data = (await _set(short, title="Two days\nin a loaf", caption="Flour, water and time.")).data
    assert data["ready"] is False and data["problems"] == [OPEN] and ASKS in data["next"]
    data = (await _set(short, made_for_kids=False, altered_content=True, visibility="unlisted")).data
    assert data["ready"] is True and "problems" not in data

    read = await _read(short)
    assert read["content"] == {
        "title": "Two days in a loaf", "caption": "Flour, water and time.", "visibility": "unlisted", "made_for_kids": False,
        "altered_content": True,
    }
    assert read["media_refs"] == [str(short.media_id)] and read["ready"] is True


async def test_an_agent_can_go_back_to_the_answer_of_the_channel(short):
    await short.make(answer=False, content={"made_for_kids": True})
    assert (await _read(short))["content"]["made_for_kids"] is True
    # Another change leaves the answer as it is.
    assert (await _set(short, visibility="private")).data["content"]["made_for_kids"] is True
    data = (await _set(short, made_for_kids="channel")).data
    assert data["content"]["made_for_kids"] == "channel" and data["ready"] is True
    assert (await short.leg()).content["made_for_kids"] is None


async def test_only_the_answer_about_children_can_be_the_one_of_the_channel(short):
    await short.make(answer=False, content={"made_for_kids": True})
    content = (await _set(short, title="channel", caption="channel")).data["content"]
    assert (content["title"], content["caption"], content["made_for_kids"]) == ("channel", "channel", True)


async def test_a_change_of_nothing_is_refused(short):
    await short.make()
    reply = await _call(short, "set_post_media", platform="youtube")
    assert reply.error["code"] == "INVALID_INPUT" and "at least one thing to change" in reply.error["message"]
    assert writes(short.world) == [] and (await _call(short, "get_campaign")).data["status"] == "approved"


async def test_a_change_by_an_agent_goes_back_to_review(short):
    await short.make()
    assert (await _set(short, title="Another title")).data["campaign_status"] == "pending_approval"


async def test_an_agent_saves_a_text_without_naming_the_video(short):
    """Also when the video is gone. Only a Short keeps what is not named."""
    await short.make("x", facts={"status": "removed", "removed_at": "2026-12-01T00:00:00"})
    data = (await _call(short, "set_post_media", platform="youtube", title="Another title")).data
    assert (data["content"]["title"], data["media_refs"]) == ("Another title", [str(short.media_id)])
    assert "items" not in short.world.last[3]
    assert (await _set(short, media=[])).data["media_refs"] == []
    reply = await _call(short, "set_post_media", platform="x", caption="Hi")
    assert reply.error["code"] == "INVALID_INPUT" and "media" in reply.error["message"]


async def test_an_agent_reads_what_youtube_was_told(live):  # noqa: F811
    await live.make(answer=False)
    assert "sent_made_for_kids" not in await _read(live)
    assert await live.publish() == "success"
    read = await _read(live)
    assert (read["content"]["made_for_kids"], read["sent_made_for_kids"]) == ("channel", False)


@pytest.mark.parametrize("arguments, code, words", [
    ({"title": "x" * 101}, "", "1 character over the limit. Shorten it to save."),
    ({"title": "a < b"}, "", "YouTube does not allow < or > in a title. Remove them to save."),
    ({"caption": "\u00e9" * 2501}, "", "The description is too long for YouTube. Shorten it to save."),
    ({"share_to_feed": True}, "NOT_FOR_SHORT", "Use its title and description."),
])
async def test_an_agent_gets_the_refusals_of_the_page(short, arguments, code, words):
    await short.make()
    before = (await short.leg()).content
    error = (await _set(short, **arguments)).error
    page = await short.world.rest_error(short.user_id)
    assert (error["code"], error["message"]) == (page["code"], page["message"]) and words in error["message"]
    assert code in error["code"] and (await short.leg()).content == before


@pytest.mark.parametrize("arguments", [
    {"made_for_kids": "yes"}, {"made_for_kids": 1}, {"altered_content": "false"}, {"visibility": "secret"},
])
async def test_an_answer_that_is_not_clear_is_not_taken(short, arguments):
    await short.make()
    assert (await _set(short, **arguments)).error["code"] == "INVALID_INPUT" and writes(short.world) == []


@pytest.mark.parametrize("arguments", [{"title": "A title"}, {"made_for_kids": False}, {"made_for_kids": "channel"}])
async def test_only_a_short_takes_a_title_and_an_answer(short, arguments):
    await short.make("instagram")
    assert (await _call(short, "set_post_format", platform="instagram", post_format="reel")).data
    reply = await _call(
        short, "set_post_media", platform="instagram", media=[{"media_id": short.media_id}], **arguments)
    assert reply.error["code"] == "SHORT_ONLY"


async def test_a_short_has_no_thread_or_poll_text(short):
    await short.make()
    assert (await _call(short, "set_post_content", platform="youtube", thread_posts=["One"])).error["code"] == "FORMAT_NOT_WRITABLE"


# ── Sending it ───────────────────────────────────────────────────────────────


async def test_an_agent_cannot_send_a_short_without_the_answer(live):  # noqa: F811
    await live.make(answer=None)
    for tool, arguments in (("publish_campaign", {}), ("schedule_campaign", {"scheduled_at": SOON})):
        reply = await _call(live, tool, platforms=["youtube"], **arguments)
        assert (reply.error["code"], reply.error["message"]) == ("FORMAT_VALIDATION_FAILED", OPEN), tool
        assert ASKS in reply.payload["next"]
    assert not live.youtube.calls and not live.started


async def test_a_short_that_is_not_there_is_made_first(live):  # noqa: F811
    await live.make("x")
    await _without_short(live)
    steps = []
    for tool, arguments in (("publish_campaign", {}), ("schedule_campaign", {"scheduled_at": SOON})):
        reply = await _call(live, tool, platforms=["youtube"], **arguments)
        assert (reply.error["code"], reply.error["message"]) == (
            "FORMAT_VALIDATION_FAILED", "This Campaign has no YouTube Short."), tool
        steps.append(reply.payload["next"])
    reply = await _set(live)
    assert reply.error["code"] == "MEDIA_FORMAT_REQUIRED" and "a Reel, Video or Short post" in reply.error["message"]
    for step in (*steps, reply.payload["next"]):
        assert "call set_platform_inclusion with platform youtube and included true" in step and "problems" not in step
    assert not live.started
    # With another platform that is not ready either, that one is named too.
    await live.sql("UPDATE campaigns SET x_post = :t WHERE id = :c", t="x" * 5000, c=_id(live))
    reply = await _call(live, "publish_campaign", platforms=["x", "youtube"])
    assert reply.error["message"].startswith("This Campaign has no YouTube Short. ")
    assert "set_platform_inclusion" in reply.payload["next"]
    assert "For x, call get_campaign and read the problems." in reply.payload["next"]


async def test_a_draft_token_writes_a_short_but_never_sends_one(short):
    await short.make()
    for tool, arguments in (
        ("publish_campaign", {"platforms": ["youtube"]}), ("schedule_campaign", {"platforms": ["youtube"], "scheduled_at": SOON}),
        ("retry_publish", {"platform": "youtube"}),
    ):
        reply = await _call(short, tool, scope="draft", **arguments)
        assert reply.error["code"] == "FULL_ACCESS_REQUIRED" and short.world.inner == [], tool
    await short.sql("UPDATE campaigns SET status = 'pending_approval' WHERE id = :c", c=_id(short))
    token = await short.world.token(short.user_id, "draft")
    reply = await short.world.call(
        "set_post_media", token, campaign_id=short.campaign_id, platform="youtube", media=[{"media_id": short.media_id}], title="T")
    assert reply.data["content"]["title"] == "T"


async def test_an_agent_sends_a_short_once(live):  # noqa: F811
    await live.make()
    data = (await _set(live, title="Why bread takes time", visibility="private", altered_content=True)).data
    assert data["ready"] is True
    assert (await _call(live, "publish_campaign", platforms=["youtube"])).error["code"] == "NEEDS_APPROVAL"
    assert (await _call(live, "approve_campaign")).data["status"] == "approved"
    assert (await _call(live, "publish_campaign", platforms=["youtube"])).data["platforms"] == ["youtube"]
    await live.work()
    [video] = live.youtube.videos.values()
    assert (video["data"], video["metadata"]["snippet"]["title"]) == (VIDEO, "Why bread takes time")
    assert video["metadata"]["status"] == {
        "privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True,
    }
    read = await _read(live)
    assert read["status"] == "published" and read["permalink"].startswith("https://www.youtube.com/shorts/")
    for tool, arguments in (("publish_campaign", {"platforms": ["youtube"]}), ("retry_publish", {"platform": "youtube"})):
        assert (await _call(live, tool, **arguments)).error["code"] == "ALREADY_PUBLISHED", tool
    assert len(live.youtube.videos) == 1


async def test_an_agent_cannot_send_a_video_again_that_youtube_refused(live):  # noqa: F811
    await live.make()
    live.youtube.upload_status = {"uploadStatus": "rejected", "rejectionReason": "duplicate"}
    await live.publish()
    assert "it is a copy of another video" in (await _read(live))["publish_error"]
    for again in (False, True):
        reply = await _call(live, "retry_publish", platform="youtube", post_again_anyway=again)
        assert reply.error["code"] == "VIDEO_REFUSED" and "set_post_media" in reply.payload["next"]
    refused = (await _read(live))["refused_video"]
    assert refused["on_post"] is True and "it is a copy of another video" in refused["reason"]
    await live.sql("UPDATE campaigns SET status = 'approved' WHERE id = :c", c=_id(live))
    for tool, arguments in (("publish_campaign", {}), ("schedule_campaign", {"scheduled_at": SOON})):
        reply = await _call(live, tool, platforms=["youtube"], **arguments)
        assert reply.error["code"] == "FORMAT_VALIDATION_FAILED", tool
        for words in ("cannot be sent again", "another video", "set_post_media", "back to review"):
            assert words in reply.payload["next"], (tool, words)
        assert ASKS not in reply.payload["next"], tool
    assert len(live.youtube.videos) == 1 and not live.started


async def test_an_agent_does_not_send_a_short_again_that_may_be_out(live):  # noqa: F811
    await live.make(content={"visibility": "unlisted"})
    await no_answer_after_the_last_piece(live)
    assert await live.publish() == "outcome_unknown"
    look = f"look for the Short {STUDIO}This Short is unlisted. {HIDDEN}"

    data = (await _call(live, "get_campaign")).data
    post = next(p for p in data["posts"] if p["platform"] == "youtube")
    assert data["unknown_result_platforms"] == ["youtube"]
    for said in (post["note"], data["next"]):
        assert look in said and "Do not send it again on your own." in said and "It is live" in said
    assert "retry_publish" not in data["next"]
    job = (await _call_job(live)).data
    assert f"{STUDIO}{HIDDEN}" in job["platforms"]["youtube"]["message"]

    await live.sql("UPDATE campaigns SET status = 'approved' WHERE id = :c", c=_id(live))
    for tool, arguments in (
        ("retry_publish", {"platform": "youtube"}), ("publish_campaign", {"platforms": ["youtube"]}),
        ("schedule_campaign", {"platforms": ["youtube"], "scheduled_at": SOON}),
    ):
        reply = await _call(live, tool, **arguments)
        assert reply.error["code"] == "OUTCOME_UNKNOWN", tool
        assert look in reply.payload["next"] and "ask you to post it again" in " ".join(reply.payload["next"].split()), tool
    assert len(live.youtube.videos) == 1 and not live.started

    # The advice stays when the channel is disconnected and its post is not listed any more.
    await live.sql("UPDATE campaigns SET status = 'failed' WHERE id = :c", c=_id(live))
    await live.sql("DELETE FROM platform_connections WHERE client_id = :c AND platform = 'youtube'", c=live.client_id)
    data = (await _call(live, "get_campaign")).data
    assert data["posts"] == [] and f"{STUDIO}{HIDDEN}" in data["next"]


async def test_another_post_that_failed_can_still_be_retried(live):  # noqa: F811
    await live.make("x")
    await no_answer_after_the_last_piece(live)
    assert await live.publish() == "outcome_unknown"
    job = await live.job()
    await live.sql("UPDATE jobs SET error_details = :r WHERE id = :j", j=job.id,
                   r='{"youtube": "outcome_unknown", "x": "x returned 500: down"}')
    said = (await _call(live, "get_campaign")).data["next"]
    assert said.startswith("Read publish_error on each post") and STUDIO in said


async def test_an_agent_can_retry_what_youtube_never_had(live):  # noqa: F811
    await live.make()
    live.youtube.refuse["start"] = google_says(400, "invalidTitle")
    assert await live.publish() == youtube_publish.TITLE_REFUSED
    live.youtube.refuse.clear()
    assert (await _call(live, "retry_publish", platform="youtube")).data["platform"] == "youtube"
    await live.work()
    assert len(live.youtube.videos) == 1


async def test_a_short_that_youtube_still_processes_says_so(short):
    await short.make()
    mark = f'{{"{youtube_publish.PUBLISH_STILL_PROCESSING_KEY}": {{"at": "{utcnow().isoformat()}"}}}}'
    await short.sql("UPDATE campaign_posts SET status = 'published', meta = :m WHERE campaign_id = :c", m=mark, c=_id(short))
    assert (await _read(short))["note"] == "YouTube is still processing it, so it may take a while to appear."


# ── Moving a scheduled Campaign ──────────────────────────────────────────────


async def _waiting(short, *runs) -> None:
    """The Campaign waits: one run for each list of platforms, None for a run that names none."""
    when = utcnow().replace(microsecond=0) + timedelta(days=3)
    for days, platforms in enumerate(runs):
        job = Job(
            campaign_id=short.campaign_id, client_id=short.client_id, job_type="scheduled_publish", status="scheduled",
            scheduled_at=when + timedelta(days=days),
        )
        set_scheduled_platforms(job, platforms or [])
        job.result = {**job.result, "schedule_id": "one"}
        await short.world.add(job)
    async with short.world.sessions() as s:
        (await s.get(Campaign, short.campaign_id)).scheduled_at = when
        await s.commit()


@pytest.mark.parametrize("tool, arguments", [
    ("set_platform_inclusion", {"included": True}), ("set_post_format", {"post_format": "short"}),
])
@pytest.mark.parametrize("runs, without", [([["x"]], True), ([["x"], None], False), ([["x", "youtube"]], False), ([], False)])
async def test_a_short_that_comes_after_the_schedule_has_no_time(short, tool, arguments, runs, without):
    await short.make("x")
    await _without_short(short)
    if runs:
        await _waiting(short, *runs)
    step = (await _call(short, tool, platform="youtube", **arguments)).data["next"]
    assert (NO_TIME in step) is without
    for status in ("pending_approval", "approved"):
        await short.sql("UPDATE campaigns SET status = :s WHERE id = :c", s=status, c=_id(short))
        step = (await _call(short, "get_campaign")).data["next"]
        assert (NO_TIME in step) is without, status
    if without:
        assert "call schedule_campaign once the Campaign is approved, with the full list as runs" in step


async def test_a_short_that_was_left_out_misses_no_time(short):
    await short.make("x")
    await _waiting(short, ["x"])
    assert NO_TIME not in (await _call(short, "set_platform_inclusion", platform="youtube", included=False)).data["next"]
    assert NO_TIME not in (await _call(short, "get_campaign")).data["next"]


async def _move(short, **arguments):
    return await _call(short, "schedule_campaign", **{"scheduled_at": SOON, **arguments})


@pytest.mark.parametrize("runs", [[["x", "youtube"]], [["x"], ["youtube"]], [None]])
async def test_moving_a_campaign_never_drops_its_short_in_silence(short, runs):
    await short.make("x")
    await _waiting(short, *runs)
    reply = await _move(short, platforms=["x"])
    assert reply.error["code"] == "PLATFORMS_LEFT_OUT" and reply.error["detail"]["platforms"] == ["youtube"]
    assert "leave_out" in reply.payload["next"] and writes(short.world) == []
    # Kept by its name.
    assert sorted((await _move(short, platforms=["x", "youtube"])).data["platforms"]) == ["x", "youtube"]
    # Left out, because the person wants that.
    data = (await _move(short, platforms=["x"], leave_out=["youtube"])).data
    assert data["platforms"] == ["x"] and data["no_longer_scheduled"] == ["youtube"]
    assert "No longer scheduled: youtube." in data["next"]


async def test_a_short_moves_to_a_time_of_its_own_or_stays_without_being_named(short):
    await short.make("x")
    await _waiting(short, ["x", "youtube"])
    assert sorted((await _move(short)).data["platforms"]) == ["x", "youtube"]
    runs = [{"scheduled_at": SOON, "platforms": ["x"]}, {"scheduled_at": "2030-01-16T09:00:00+01:00", "platforms": ["youtube"]}]
    data = (await _move(short, scheduled_at=None, runs=runs)).data
    assert [run["platforms"] for run in data["runs"]] == [["x"], ["youtube"]]


async def test_a_run_for_every_platform_does_not_mean_a_youtube_without_a_short(short):
    await short.make("x")
    await _without_short(short)
    await _waiting(short, None)
    assert (await _move(short, platforms=["x"], leave_out=["youtube"])).error["code"] == "NOT_SCHEDULED"
    assert (await _move(short, platforms=["x"])).data["platforms"] == ["x"]


async def test_a_short_the_person_took_out_does_not_wait(short):
    await short.make("x")
    await _call(short, "set_platform_inclusion", platform="youtube", included=False)
    await short.sql("UPDATE campaigns SET status = 'approved' WHERE id = :c", c=_id(short))
    await _waiting(short, None)
    reply = await _move(short, platforms=["x", "youtube"])
    assert reply.error["code"] == "PLATFORM_NOT_INCLUDED"
    assert (await _move(short, platforms=["x"])).data["platforms"] == ["x"]


# ── A clip and the person's own media ────────────────────────────────────────


async def _clip(world, user_id, client_id, **facts):
    studio = Studio(world, user_id, client_id)
    clip = await studio.clip(recording := await studio.recording(), title="The clock")
    await studio.export(clip.id)
    row = await world.load(Clip, clip.id)
    await studio.change(clip.id, export={**row.export, "video": {**row.export["video"], **facts}})
    return studio.ids(recording, clip)


async def test_an_agent_makes_a_short_from_a_clip(world, setup, workers, monkeypatch):
    real_workers(world, monkeypatch)
    user_id, _, draft, _ = setup
    client_id = await world.client(user_id, "x", "youtube")
    data = (await world.call("create_campaign_from_clip", draft, **await _clip(world, user_id, client_id), platforms=["youtube"])).data
    assert data["gets_the_video"] == [{"platform": "youtube", "post_format": "short"}] and ASKS in data["next"]
    posts = (await world.call("get_campaign", draft, campaign_id=data["campaign_id"])).data["posts"]
    [post] = [p for p in posts if p["platform"] == "youtube"]
    assert (post["content"]["title"], post["content"]["caption"], post["included"]) == ("The clock", "", True)


async def test_a_wide_clip_says_why_it_is_no_short(world, setup, workers, monkeypatch):
    real_workers(world, monkeypatch)
    user_id, _, draft, _ = setup
    client_id = await world.client(user_id, "x", "youtube")
    ids = await _clip(world, user_id, client_id, width=1920, height=1080)
    reply = await world.call("create_campaign_from_clip", draft, **ids, platforms=["x", "youtube"])
    assert (reply.error["code"], reply.error["message"]) == ("TEXT_ONLY_UNAVAILABLE", "YouTube cannot post text alone.")
    assert reply.error["detail"]["cannot_be_used"] == [{"platform": "youtube", "reason": WIDE}]
    data = (await world.call("create_campaign_from_clip", draft, **ids, platforms=["x"])).data
    assert {"platform": "youtube", "reason": WIDE} in data["left_out"] and ASKS not in data["next"]


async def _staged(world, token, client_id, monkeypatch, **facts) -> str:
    from tests.services.test_media_staging import FACTS

    monkeypatch.setattr("app.services.video_assets.verify_stored_video", AsyncMock(return_value={**FACTS, **facts}))
    started = (await world.call(
        "start_video_upload", token, client_id=client_id, filename="oven.mp4", content_type="video/mp4", byte_size=5_000_000)).data
    ready = (await world.call(
        "confirm_video_upload", token, client_id=client_id, staged_id=started["staged_id"], upload_token=started["upload_token"])).data
    return ready["media_token"]


async def test_an_agent_makes_a_short_from_the_persons_own_video(world, setup, storage, monkeypatch):
    user_id, _, draft, _ = setup
    client_id = await world.client(user_id, "x", "youtube")
    tall = await _staged(world, draft, client_id, monkeypatch)
    long = await _staged(world, draft, client_id, monkeypatch, duration_seconds=200.0)

    async def row(*tokens):
        data = (await world.call("plan_media_campaign", draft, client_id=client_id, media_tokens=list(tokens))).data
        return next(p for p in data["platforms"] if p["platform"] == "youtube")

    assert await row(tall) == {"platform": "youtube", "chosen_format": "short", "text_only": False, "formats": ["short"]}
    assert (await row(tall, long))["reason"] == "A Short takes one video."
    assert (await row(long))["reason"] == "The video is 3:20. A Short can be up to 3:00."
    data = (await world.call(
        "create_media_campaign", draft, client_id=client_id, media_tokens=[tall],
        platforms=[{"platform": "youtube", "post_format": "short"}])).data
    # Everything is asked before the Campaign is approved.
    assert data["next"].index("get_campaign") < data["next"].index(ASKS) < data["next"].index("approve_campaign")
    posts = (await world.call("get_campaign", draft, campaign_id=data["campaign_id"])).data["posts"]
    assert next(p for p in posts if p["platform"] == "youtube")["included"] is True


# ── The Client ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("answer, said", [(None, "not answered"), (False, False), (True, True)])
async def test_get_client_says_what_the_person_answered_for_the_channel(short, answer, said):
    await short.make(answer=answer)
    token = await short.world.token(short.user_id)
    data = (await short.world.call("get_client", token, client_id=short.client_id)).data
    [channel] = [c for c in data["connected_platforms"] if c["platform"] == "youtube"]
    assert (channel["account_identifier"], channel["made_for_kids"]) == ("Bakery", said)
    assert "channel_handle" not in channel and "refresh" not in str(data)


async def test_get_client_names_the_channel_by_its_handle(short):
    await short.make()
    credential = {**json.loads(decrypt_credential(short._credential("UC1", False, 50))), "channel_handle": "@bakery"}
    await short.sql("UPDATE platform_connections SET encrypted_credentials = :v WHERE platform = 'youtube'",
                    v=encrypt_credential(json.dumps(credential)))
    data = (await short.world.call("get_client", await short.world.token(short.user_id), client_id=short.client_id)).data
    assert [c["channel_handle"] for c in data["connected_platforms"] if c["platform"] == "youtube"] == ["@bakery"]


@pytest.mark.parametrize("status, note", [("pending_approval", True), ("failed", True), ("published", False), ("rejected", False)])
async def test_a_short_is_only_offered_while_the_campaign_can_change(short, status, note):
    await short.make("x")
    await _without_short(short)
    await short.sql("UPDATE campaigns SET status = :s WHERE id = :c", s=status, c=_id(short))
    read = await _read(short)
    assert ("no YouTube Short" in read.get("note", "")) is note and "problems" not in read


async def test_nobody_is_sent_to_numbers_that_youtube_does_not_give(live):  # noqa: F811
    await live.make("x")
    await live.publish()
    data = (await _call(live, "get_campaign")).data
    assert data["status"] == "published" and "get_analytics" not in data["next"] and "YouTube gives no numbers" in data["next"]
    token = await live.world.token(live.user_id)
    said = (await live.world.call("get_analytics", token, client_id=live.client_id)).data
    assert said["total_posts"] == 0 and "Use what worked" not in said["next"] and "YouTube" in said["next"]
    job = await live.job()
    await live.sql("UPDATE jobs SET error_details = :r WHERE id = :j", j=job.id, r='{"youtube": "success", "x": "success"}')
    assert "get_analytics" in (await _call(live, "get_campaign")).data["next"]


@pytest.mark.parametrize("keys", ["", "set"])
async def test_a_client_without_youtube_works_as_before(world, setup, storage, monkeypatch, keys):
    """And YouTube is only named as something to connect when it can be connected."""
    for name in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"):
        monkeypatch.setattr(settings, name, keys)
    _, client_id, _, full = setup
    client = (await world.call("get_client", full, client_id=client_id)).data
    assert ("youtube" in client["not_connected"]) == bool(keys)
    assert all("made_for_kids" not in c for c in client["connected_platforms"])
    plan = (await world.call(
        "plan_media_campaign", full, client_id=client_id, media_tokens=[await _staged(world, full, client_id, monkeypatch)])).data
    assert ("youtube" in plan["not_connected"]) == bool(keys) and {"instagram", "threads"} <= set(plan["not_connected"])

    campaign_id = await world.campaign(client_id, status="approved")
    read = (await world.call("get_campaign", full, campaign_id=campaign_id)).data
    assert [p["platform"] for p in read["posts"]] == ["linkedin", "x"]
    for tool, arguments in (
        ("publish_campaign", {"platforms": ["x", "youtube"]}),
        ("schedule_campaign", {"platforms": ["youtube"], "scheduled_at": SOON}),
        ("set_post_format", {"platform": "youtube", "post_format": "short"}),
        ("set_platform_inclusion", {"platform": "youtube", "included": True}),
    ):
        error = (await world.call(tool, full, campaign_id=campaign_id, **arguments)).error
        assert error["code"] in ("PLATFORM_NOT_CONNECTED", "POST_FORMAT_PLATFORM_NOT_CONNECTED"), (tool, error)
    data = (await world.call("schedule_campaign", full, campaign_id=campaign_id, scheduled_at=SOON, platforms=["x"])).data
    assert data["platforms"] == ["x"] and not any("post-formats" in path for _, path in world.inner)
    # What an agent sends for another platform is what it sent before.
    await world.call("set_post_media", full, campaign_id=campaign_id, platform="x", media=[], caption="Hi")
    assert world.last[3] == {"items": [], "caption": "Hi"}


# ── Names and words ──────────────────────────────────────────────────────────


def test_the_tools_name_the_platforms_and_formats_the_app_has():
    assert set(get_args(SocialPlatform)) == set(VALID_FORMATS_BY_PLATFORM)
    assert set(get_args(PublishPlatform)) == {*ALL_PLATFORMS, "wordpress-com"} - {"github_pages"}
    assert set(get_args(PostFormatName)) == {f.value for f in PostFormat}


async def test_plan_my_week_has_no_youtube(world, setup):
    _, client_id, draft, _ = setup
    built = AgentTool.build(TOOLS["create_week_plan"], app)
    assert "youtube" not in f"{built.description} {built.parameters}".lower()
    for extra in ({"youtube_count": 1}, {"platforms": ["youtube"]}):
        reply = await world.call(
            "create_week_plan", draft, client_id=client_id, brain_dump="We open a second bakery in Lyon.", x_count=1, **extra)
        assert reply.error["code"] == "INVALID_INPUT" and world.inner == []


def test_the_tools_say_what_only_the_person_can_answer():
    def words(name: str) -> str:
        return " ".join(AgentTool.build(TOOLS[name], app).description.split())

    fields = AgentTool.build(TOOLS["set_post_media"], app).parameters["properties"]
    for name in ("made_for_kids", "altered_content"):
        assert re.search(r"[Aa]sk (them|the person), never guess", fields[name]["description"]), name
        assert fields[name]["default"] is None, name
    assert "Ask the person" in fields["title"]["description"] and "public" in fields["visibility"]["description"]
    assert "ask the person whether the video is made for kids" in words("set_post_media")
    for said in (words("set_post_media"), ASK_FOR_SHORT):
        assert "altered or made with AI" in said and re.search(r"[Aa] new Short is public", said)
    again = AgentTool.build(TOOLS["retry_publish"], app).parameters["properties"]["post_again_anyway"]
    assert "YouTube Studio, under Content" in again["description"] and "does not show on the channel page" in again["description"]
    for name in ("publish_campaign", "schedule_campaign"):
        assert "A YouTube Short is public unless its visibility says otherwise" in words(name)
        assert "cannot be sent again once YouTube has it" in words(name)
    assert "cannot be sent again once YouTube has its video" in words("retry_publish")
