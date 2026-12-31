"""A Short from the Publish button to YouTube, against a pretend YouTube (story 32-5).

The claims of a publish are written for Postgres alone, so these need ``TEST_POSTGRES_URL``.
"""
import asyncio
import json
import logging
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.db.repositories import campaign_posts
from app.db.repositories.models import utcnow
from app.services import account_export, publishing, youtube_allowance, youtube_connection, youtube_publish
from app.services import video_publish as vp
from app.services.pre_publish_validation import validate_campaign_for_publish
from app.services.publish_dispatch import PUBLISH_IN_PROGRESS_RESULT, publish_outcome_unknown_message
from app.workers import publish_continuation
from tests.db.account_seed import TEST_POSTGRES_URL
from tests.db.test_campaign_posts_postgres import _require_local
from tests.mcp.youtube_world import FAULTS, OTHER_VIDEO, SECRET, UNIT, VIDEO, google_says, pretend

REFUSED = (
    "YouTube received the Short and then removed it: it is a copy of another video. Check it in YouTube Studio."
)
NOTHING_POSTED = ("nothing was posted", "was not sent", "could not reach YouTube")


@pytest_asyncio.fixture
async def short(world, monkeypatch):
    if not world.is_postgres:
        pytest.skip("The claims of a publish are written for Postgres alone")
    # A publish opens many sessions, and a new connection for each takes most of the time of these tests.
    engine, plain = create_async_engine(_require_local(TEST_POSTGRES_URL)), world.sessions.kw["bind"]
    world.sessions.configure(bind=engine)
    try:
        yield pretend(monkeypatch, world)
    finally:
        world.sessions.configure(bind=plain)
        await engine.dispose()


def reason(leg) -> str:
    return ((leg.meta or {}).get("publish_failure") or {}).get("reason", "")


async def _state(short) -> dict:
    """What the card shows."""
    _, formats = await short.ask("GET", "/post-formats")
    [state] = [p for p in formats["posts"] if p["platform"] == "youtube"]
    return state


async def _not_ready(short) -> list[str]:
    """What the card, Publish now and a schedule say, which must be the same."""
    state = await _state(short)
    assert state["validation"]["valid"] is False
    for path, body in (
        ("/publish", {"platforms": ["youtube"]}),
        ("/publish/schedule", {"scheduled_at": "2099-01-01T10:00:00Z", "platforms": ["youtube"]}),
    ):
        status, answer = await short.ask("POST", path, body)
        assert status == 422, answer
        [violation] = answer["detail"]["error"]["violations"]
        assert (violation["platform"], violation["messages"]) == ("youtube", state["validation"]["messages"])
    return state["validation"]["messages"]


async def _stopped_at_the_last_piece(short, **make) -> None:
    """A first version whose last piece never arrived, as far as anybody knows."""
    await short.make(**make)
    short.youtube.fault = (len(short.youtube.calls) + 5, "lost")
    assert await short.publish() == youtube_publish.STOPPED


async def no_answer_after_the_last_piece(short) -> None:
    """The whole video arrives, and YouTube does not tell."""
    answer = short.youtube._answer

    async def silent_after_the_last(request):
        if short.youtube.videos and short.youtube._kind(request) == "ask":
            raise httpx.ReadTimeout("no answer")
        return await answer(request)

    short.youtube._answer = silent_after_the_last
    short.youtube.fault = (5, "hang")


async def _connection(short):
    async with short.world.sessions() as s:
        return await youtube_connection.get_connection(s, short.client_id, "youtube")


async def test_a_short_goes_out_once_with_exactly_what_was_approved(short, caplog):
    caplog.set_level(logging.DEBUG)
    await short.make(content={
        "title": "  Why it takes two days ", "caption": "Line one\n\n#bread \U0001f35e",
        "visibility": "unlisted", "altered_content": True,
    }, token_minutes=5)
    assert await short.publish() == "success"

    [(video_id, video)] = short.youtube.videos.items()
    assert video["data"] == VIDEO
    assert video["metadata"] == {
        "snippet": {"title": "  Why it takes two days ", "description": "Line one\n\n#bread \U0001f35e"},
        "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
    }
    leg = await short.leg()
    assert (leg.status, leg.platform_post_id) == ("published", video_id)
    assert leg.permalink == f"https://www.youtube.com/shorts/{video_id}"
    assert (await short.job()).status == "complete"
    assert short.youtube.calls == ["token", "start", "ask", "piece", "piece", "ask", "last", "status"]

    # The address of the session works like a password.
    assert SECRET not in json.dumps(leg.meta) and SECRET not in caplog.text
    _, formats = await short.ask("GET", "/post-formats")
    assert SECRET not in json.dumps(formats) and "publish_progress" not in json.dumps(formats)
    # The renewed token is kept, and when the channel was read is still true.
    async with short.world.sessions() as s:
        row = await youtube_connection.get_connection(s, short.client_id, "youtube")
    kept = youtube_connection.read_credential(row.encrypted_credentials)
    assert (kept["access_token"], kept["refresh_token"]) == ("fresh-token", "refresh")
    assert kept["channel_read_at"] == "2026-12-29T00:00:00+00:00" and kept["made_for_kids"] is False


async def test_a_file_of_one_piece_needs_no_upload_step(short):
    await short.make()
    leg = await short.leg()
    await short.edit(media=[str(await short.video(b"small"))])
    assert (await short.leg()).media_refs != leg.media_refs
    assert await short.publish() == "success"
    assert short.youtube.calls == ["start", "ask", "last", "status"]


async def test_the_childrens_answer_of_the_post_goes_before_the_channels(short):
    await short.make(answer=False, content={"made_for_kids": True})
    assert await short.publish() == "success"
    [video] = short.youtube.videos.values()
    assert video["metadata"]["status"]["selfDeclaredMadeForKids"] is True


# ── Never a second video ─────────────────────────────────────────────────────


#: The calls of a publish that renews its token: see the first test.
CALLS = ("token", "start", "ask", "piece", "piece", "ask", "last", "status")


@pytest.mark.parametrize("how", FAULTS)
async def test_whatever_goes_wrong_with_one_call_there_is_one_video(short, how):
    """Each call of a publish goes wrong once, and the person presses Retry until it is out, or until
    PersonPress says that it does not know."""
    for number, kind in enumerate(CALLS):
        youtube = short.youtube
        youtube.videos.clear(), youtube.sessions.clear(), youtube.calls.clear()
        youtube.fault = None
        await short.make(token_minutes=5)
        youtube.fault = (number, how)
        where = f"{how} at {number} ({kind})"
        result = await short.publish()
        assert youtube.calls[:number + 1][-1] == kind, where
        for _ in range(3):
            leg = await short.leg()
            assert len(youtube.videos) <= 1, where
            if leg.status == "published" or result == "outcome_unknown":
                break
            if how != "late":  # then it is true when it is said, and stops being true afterwards
                assert not (youtube.videos and any(words in f"{result} {reason(leg)}" for words in NOTHING_POSTED)), where
            status, answer = await short.retry()
            assert status == 202, (where, answer)
            result = await short.result()
        leg = await short.leg()
        assert len(youtube.videos) <= 1, where
        if result == "outcome_unknown":
            # A process that ended after the step that posts had begun: nobody saw how far it got.
            assert kind == "last" or (how, number) == ("killed", CALLS.index("last") - 1), where
            status, answer = await short.retry()
            assert status == 409 and len(youtube.videos) <= 1, (where, answer)
        else:
            assert (leg.status, [leg.platform_post_id]) == ("published", list(youtube.videos)), (where, result)
            assert [v["data"] for v in youtube.videos.values()] == [VIDEO], where


@pytest.mark.parametrize("how", ["lost", "hang", "500", "500_after", "garbage"])
async def test_a_short_silence_needs_no_retry(short, how):
    """Google says: ask again, then go on. Only the call that opens a session is not made twice."""
    for number in (2, 3, 4, 5, 6, 7):
        await short.make()
        short.youtube.videos.clear(), short.youtube.calls.clear()
        short.youtube.fault = (number - 1, how)
        result = await short.publish()
        # A last piece that never arrived is an ordinary failure: the person presses Retry.
        if (number, how) in ((6, "lost"), (6, "500")):
            assert result == youtube_publish.STOPPED and not short.youtube.videos
        else:
            assert (result, len(short.youtube.videos)) == ("success", 1), (number, how)


async def test_an_upload_goes_on_where_it_stopped(short):
    await short.make()
    # Three tries for one piece, and none arrives.
    short.youtube.refuse["piece"] = httpx.Response(503)
    assert await short.publish() == youtube_publish.STOPPED or await short.result() == youtube_publish.NOT_REACHED
    del short.youtube.refuse["piece"]
    short.youtube.sessions[f"{SECRET}-1"].data = VIDEO[:UNIT]
    short.youtube.calls.clear()
    await short.retry()
    assert short.youtube.calls == ["ask", "piece", "ask", "last", "status"]
    assert [v["data"] for v in short.youtube.videos.values()] == [VIDEO]


async def test_a_session_that_is_gone_gets_a_new_one(short):
    await short.make()
    short.youtube.refuse["last"] = google_says(403, "forbidden")
    await short.publish()
    del short.youtube.refuse["last"]
    short.youtube.sessions.clear()
    status, _ = await short.retry()
    assert (status, await short.result(), len(short.youtube.videos)) == (202, "success", 1)


async def test_a_last_piece_nobody_knows_about_waits_for_a_person(short):
    await short.make()
    short.youtube.fault = (5, "hang")
    short.youtube.refuse["status"] = httpx.Response(500)

    answer = short.youtube._answer

    async def silent_after_the_last(request):
        if short.youtube.videos and short.youtube._kind(request) == "ask":
            raise httpx.ReadTimeout("no answer")
        return await answer(request)

    short.youtube._answer = silent_after_the_last
    assert await short.publish() == "outcome_unknown"
    assert reason(await short.leg()) == publish_outcome_unknown_message("youtube")
    assert (await short.retry())[0] == 409 and len(short.youtube.videos) == 1

    # Only this may make a second one, and it makes exactly one.
    short.youtube._answer = answer
    short.youtube.refuse.clear()
    short.youtube.fault = (len(short.youtube.calls) + 2, "500")
    assert (await short.retry(again=True))[0] == 202
    if await short.result() != "success":
        await short.retry()
    assert (await short.result(), len(short.youtube.videos)) == ("success", 2)
    assert (await short.leg()).platform_post_id == "video-2"


async def test_two_runs_at_once_send_one_video(short):
    await short.make()

    async def run():
        async with short.world.sessions() as s:
            return (await publishing.dispatch_publish_for_platform(s, short.campaign_id, "youtube"))["youtube"]

    results = await asyncio.gather(*(run() for _ in range(4)))
    assert len(short.youtube.videos) == 1 and results.count("success") == 1
    assert set(results) <= {"success", "already_publishing", "already_published"}


# ── A post that was changed after a failure ──────────────────────────────────


async def test_the_new_text_goes_out_in_a_new_session(short):
    await short.make()
    short.youtube.refuse["last"] = google_says(400, "invalidTitle")
    assert await short.publish() == youtube_publish.TITLE_REFUSED
    short.youtube.refuse.clear()
    await short.edit(title="A better title")
    assert await short.publish() == "success"
    assert short.youtube.titles() == ["A better title"]
    assert short.youtube.sessions[f"{SECRET}-1"].video_id is None


async def test_a_last_piece_that_arrives_after_the_text_was_changed(short):
    """The old version is out after all. A second one is not sent for the new text."""
    await short.make()
    short.youtube.fault = (5, "lost")
    assert await short.publish() == youtube_publish.STOPPED
    first = short.youtube.sessions[f"{SECRET}-1"]
    await short.edit(title="A better title")
    # What was on its way arrives now.
    first.video_id = "video-1"
    short.youtube.videos["video-1"] = {"metadata": first.metadata, "data": VIDEO}
    assert await short.publish() == "success"
    assert len(short.youtube.videos) == 1
    assert (await short.leg()).platform_post_id == "video-1"


async def test_a_session_that_had_its_last_piece_and_is_gone_is_a_question(short):
    await short.make()
    short.youtube.fault = (5, "lost")
    assert await short.publish() == youtube_publish.STOPPED
    short.youtube.sessions.clear()
    await short.retry()
    assert await short.result() == "outcome_unknown" and not short.youtube.videos
    await short.retry(again=True)
    assert (await short.result(), len(short.youtube.videos)) == ("success", 1)


@pytest.mark.parametrize("answer", [
    google_says(401, "authError"), google_says(403, "forbidden"), google_says(400, "badRequest"),
    httpx.Response(308, headers={"Range": f"bytes=0-{len(VIDEO) - 1}"}),
])
async def test_an_earlier_upload_that_does_not_tell_is_a_question(short, answer):
    """No access to it, or all of it is there and no video yet. That says nothing about the connection."""
    await _stopped_at_the_last_piece(short)
    await short.edit(title="A better title")
    short.youtube.about[1] = answer
    assert await short.publish() == "outcome_unknown"
    assert not short.youtube.videos and (await _connection(short)).reconnect_reason is None
    assert (await short.retry())[0] == 409
    assert (await short.retry(again=True))[0] == 202
    assert (await short.result(), short.youtube.titles()) == ("success", ["A better title"])


async def test_an_earlier_upload_of_a_google_that_is_away_is_an_ordinary_failure(short):
    await _stopped_at_the_last_piece(short)
    await short.edit(title="A better title")
    short.youtube.about[1] = httpx.Response(503)
    assert await short.publish() == youtube_publish.NOT_REACHED and not short.youtube.videos
    short.youtube.about.clear()
    await short.retry()
    assert (await short.result(), short.youtube.titles()) == ("success", ["A better title"])


async def test_an_earlier_upload_to_another_channel_is_a_question(short):
    await _stopped_at_the_last_piece(short)
    await short.connect_another_channel()
    short.youtube.calls.clear()

    async def asked():
        raise AssertionError("the access of UC2 is not for a session of UC1")

    short.youtube.about[1] = asked
    await short.retry()
    assert await short.result() == "outcome_unknown" and not short.youtube.videos
    assert (await _connection(short)).reconnect_reason is None


async def test_another_channel_gets_its_own_upload(short):
    await short.make()
    short.youtube.refuse["piece"] = httpx.Response(503)
    await short.publish()
    short.youtube.refuse.clear(), short.youtube.calls.clear()
    await short.connect_another_channel()
    await short.retry()
    assert (await short.result(), short.youtube.calls[0]) == ("success", "start")
    assert short.youtube.sessions[f"{SECRET}-1"].video_id is None
    [video] = short.youtube.videos.values()
    assert (video["data"], video["metadata"]["status"]["selfDeclaredMadeForKids"]) == (VIDEO, True)


async def test_a_channel_connected_while_the_access_is_renewed_stays(short):
    """The token that Google gives is for the old channel, and nothing may go there under the new one."""
    await short.make(token_minutes=1)
    answer, stored = short.youtube._answer, []

    async def reconnect_first(request):
        if short.youtube._kind(request) == "token" and not stored:
            stored.append(await short.connect_another_channel())
        return await answer(request)

    short.youtube._answer = reconnect_first
    assert await short.publish() == youtube_publish.NOT_REACHED
    assert short.youtube.calls == ["token"] and await short.credential() == stored[0]
    await short.retry()
    [video] = short.youtube.videos.values()
    assert (await short.result(), video["metadata"]["status"]["selfDeclaredMadeForKids"]) == ("success", True)


async def test_an_earlier_video_that_appears_while_the_last_piece_is_looked_for(short):
    """Never "nothing was posted" then."""
    await _stopped_at_the_last_piece(short)
    await short.edit(title="A better title")
    first, answer = short.youtube.sessions[f"{SECRET}-1"], short.youtube._answer

    async def it_arrives_with_the_last_piece(request):
        if short.youtube._kind(request) != "last":
            return await answer(request)
        first.video_id = "video-1"
        short.youtube.videos["video-1"] = {"metadata": first.metadata, "data": VIDEO}
        raise httpx.ConnectError("no route")

    short.youtube._answer = it_arrives_with_the_last_piece
    assert await short.publish() == "outcome_unknown"
    assert (await short.retry())[0] == 409 and len(short.youtube.videos) == 1


async def test_a_refused_earlier_video_is_not_taken_for_the_one_on_the_post_now(short):
    await _stopped_at_the_last_piece(short)
    first = short.youtube.sessions[f"{SECRET}-1"]
    await short.edit(media=[str(await short.video(OTHER_VIDEO))])
    first.video_id = "video-1"
    short.youtube.videos["video-1"] = {"metadata": first.metadata, "data": VIDEO}
    short.youtube.upload_status = {"uploadStatus": "rejected", "rejectionReason": "duplicate"}
    assert await short.publish() == REFUSED
    assert list((await short.leg()).meta[youtube_publish.PUBLISH_REFUSED_VIDEOS_KEY]) == [str(short.media_id)]

    short.youtube.upload_status = {"uploadStatus": "processed"}
    assert (await short.retry())[0] == 202
    assert (await short.result(), short.youtube.videos["video-2"]["data"]) == ("success", OTHER_VIDEO)


async def test_asking_about_earlier_uploads_ends_well_before_the_claim(short, monkeypatch):
    assert youtube_publish._ASK_EARLIER_SECONDS * 5 <= publishing.PUBLISH_CLAIM_TTL_SECONDS
    await _stopped_at_the_last_piece(short)
    await short.edit(title="A better title")

    async def slow():
        await asyncio.sleep(3)

    monkeypatch.setattr(youtube_publish, "_ASK_EARLIER_SECONDS", 0.2)
    short.youtube.about[1] = slow
    assert await short.publish() == "outcome_unknown" and not short.youtube.videos


@pytest.mark.parametrize("gone", [True, False])
async def test_an_upload_that_got_its_last_piece_nine_days_ago_is_asked(short, monkeypatch, gone):
    await _stopped_at_the_last_piece(short)
    monkeypatch.setattr(youtube_publish, "utcnow", lambda: utcnow() + timedelta(days=9))
    async with short.world.sessions() as s:
        await youtube_publish.forget_old_sessions(s)
    if gone:
        short.youtube.sessions.clear()
    short.youtube.calls.clear()
    await short.retry()
    assert "start" not in short.youtube.calls
    assert (await short.result(), len(short.youtube.videos)) == (("outcome_unknown", 0) if gone else ("success", 1))


# ── YouTube has the video ────────────────────────────────────────────────────


@pytest.mark.parametrize("answer", [
    None, google_says(401, "authError"), google_says(403, "quotaExceeded"), httpx.Response(500),
    httpx.Response(200, json={"items": []}),
])
async def test_a_video_that_is_still_processing_is_published(short, answer):
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    if answer is not None:
        short.youtube.refuse["status"] = answer
    began = short.clock.now
    assert await short.publish() == "success"
    assert 20 * 60 <= short.clock.now - began < 30 * 60
    leg = await short.leg()
    assert (leg.status, leg.permalink) == ("published", "https://www.youtube.com/shorts/video-1") and not reason(leg)
    _, formats = await short.ask("GET", "/post-formats")
    [state] = [p for p in formats["posts"] if p["platform"] == "youtube"]
    assert state["still_processing"] is True and state["publish_error"] is None


@pytest.mark.parametrize("said, sentence", [
    ({"uploadStatus": "rejected", "rejectionReason": "duplicate"}, REFUSED),
    ({"uploadStatus": "rejected", "rejectionReason": "legal"},
     "YouTube received the Short and then removed it: YouTube gave no reason. Check it in YouTube Studio."),
    ({"uploadStatus": "failed", "failureReason": "codec"}, youtube_publish.NOT_PROCESSED),
])
async def test_a_refused_video_is_not_sent_again_until_it_is_another_one(short, said, sentence):
    await short.make()
    short.youtube.upload_status = said
    assert await short.publish() == sentence
    leg = await short.leg()
    assert (leg.status, reason(leg)) == ("failed", sentence)

    calls = len(short.youtube.calls)
    status, answer = await short.retry()
    assert (status, answer["detail"]["error"]["message"]) == (422, sentence)
    await short.edit(title="Another title")  # still the same video, so it is not ready
    assert await _not_ready(short) == [sentence]
    async with short.world.sessions() as s:
        assert await publishing.dispatch_publish_for_platform(s, short.campaign_id, "youtube") == {"youtube": sentence}
    assert (len(short.youtube.calls), len(short.youtube.videos)) == (calls, 1)

    short.youtube.upload_status = {"uploadStatus": "processed"}
    await short.edit(media=[str(await short.video(OTHER_VIDEO))])
    assert await short.publish() == "success"
    assert [v["data"] for v in short.youtube.videos.values()] == [VIDEO, OTHER_VIDEO]


@pytest.mark.parametrize("stop", ["disconnected", "campaign", "job"])
async def test_a_wait_that_is_cut_off_does_not_say_that_nothing_was_posted(short, stop):
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    if stop == "disconnected":
        await short.sql("DELETE FROM platform_connections WHERE client_id = :c", c=short.client_id)
    elif stop == "campaign":
        await short.sql("UPDATE campaigns SET status = 'pending_approval' WHERE id = :c", c=short.campaign_id)
    else:
        await short.sql("UPDATE jobs SET status = 'failed' WHERE campaign_id = :c", c=short.campaign_id)
    leg, job = await short.leg(), await short.job()
    short.clock.now = leg.meta["publish_continuation"]["next_run_at"]
    from app.workers.publish_continuation import run_publish_continuation

    await run_publish_continuation(str(job.id), str(short.campaign_id))
    assert await short.result() in ("success", "already_published")
    assert ((await short.leg()).status, len(short.youtube.videos)) == ("published", 1)


async def test_a_wait_that_goes_on_leaves_no_lock_on_the_post(short):
    """The caller locks the Campaign next. A publish does it the other way round, and both would wait for good."""
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    claim = {"token": "t", "expires_at": short.clock.now + 60}
    await short.sql(
        "UPDATE campaign_posts SET meta = jsonb_set(meta, '{publish_claim}', CAST(:v AS jsonb)) WHERE campaign_id = :c",
        v=json.dumps(claim), c=short.campaign_id,
    )
    free = "SELECT id FROM campaign_posts WHERE campaign_id = :c FOR UPDATE NOWAIT"
    async with short.world.sessions() as s:
        assert await youtube_publish.settle(s, short.campaign_id) is False
        await short.sql(free, c=short.campaign_id)
        second_run = await publishing.dispatch_publish_for_platform(s, short.campaign_id, "youtube")
        assert second_run == {"youtube": PUBLISH_IN_PROGRESS_RESULT}
        await short.sql(free, c=short.campaign_id)
    await short.sql("UPDATE campaign_posts SET status = 'published' WHERE campaign_id = :c", c=short.campaign_id)
    async with short.world.sessions() as s:
        assert await youtube_publish.settle(s, short.campaign_id) is True
        await short.sql(free, c=short.campaign_id)


@pytest.mark.parametrize("stop", ["disconnected", "not ready"])
async def test_a_publish_that_cannot_ask_youtube_knows_that_the_video_is_there(short, stop):
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    if stop == "disconnected":
        await short.sql("DELETE FROM platform_connections WHERE client_id = :c", c=short.client_id)
    else:
        await short.sql("UPDATE campaign_posts SET content = jsonb_set(content, '{title}', '\"\"') "
                        "WHERE campaign_id = :c", c=short.campaign_id)
    async with short.world.sessions() as s:
        results = await publishing.dispatch_publish(s, short.campaign_id, uuid.uuid4(), ["youtube"], fire_time_gate=True)
    assert results == {"youtube": "already_published"}
    assert ((await short.leg()).status, len(short.youtube.videos)) == ("published", 1)


async def test_a_wait_that_gives_up_leaves_a_published_short(short, monkeypatch):
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    broken = AsyncMock(side_effect=RuntimeError("no database"))
    monkeypatch.setattr(publishing, "dispatch_publish_for_platform", broken)
    await short.go_on()
    assert broken.await_count == publish_continuation.CONTINUATION_MAX_ERRORS
    assert (await short.result(), (await short.leg()).status) == ("success", "published")


async def test_a_worker_that_died_while_waiting_does_not_end_the_wait(short):
    """Its continuation still asks YouTube, and YouTube can still refuse the video."""
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    # The process ended before the job got its results.
    await short.sql("UPDATE jobs SET error_details = NULL, started_at = started_at - interval '1 hour' "
                    "WHERE campaign_id = :c", c=short.campaign_id)
    await publish_continuation.recover_publish_continuations()
    assert ((await short.leg()).status, (await short.job()).status) == ("pending", "in_progress")
    short.youtube.upload_status = {"uploadStatus": "rejected", "rejectionReason": "duplicate"}
    await short.go_on()
    assert (await short.result(), (await short.leg()).status) == (REFUSED, "failed")


async def test_a_retry_that_waits_is_not_a_failed_post(short):
    """A failed post can be edited, and the recovery after a restart does not look at it."""
    await short.make()
    short.youtube.refuse["start"] = google_says(400, "invalidDescription")
    await short.publish()
    assert (await short.leg()).status == "failed"
    short.youtube.refuse.clear()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    status, _ = await short.ask("POST", "/publish/retry", {"platform": "youtube"})
    assert status == 202
    for _ in range(20):
        await asyncio.sleep(0)
    worker, args = short.started.pop()
    await worker(*args)
    leg = await short.leg()
    assert (await short.result(), leg.status, (await _state(short))["publish_error"]) == ("processing", "pending", None)
    async with short.world.sessions() as s:
        waiting = await campaign_posts.list_legs_with_continuation(s, overdue_before=short.clock.now + 86400, limit=9)
    assert leg.id in [other.id for other in waiting]


async def test_a_video_that_was_processed_is_not_still_processing(short, monkeypatch):
    await short.make()
    assert await short.publish() == "success" and (await _state(short))["still_processing"] is False
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.publish() == "success" and (await _state(short))["still_processing"] is True
    monkeypatch.setattr(youtube_publish, "utcnow", lambda: utcnow() + timedelta(days=1))
    assert (await _state(short))["still_processing"] is False


async def test_a_short_found_later_was_published_when_youtube_got_it(short):
    await short.make()
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    then = utcnow() - timedelta(days=3)
    progress = [{**r, "done_at": then.isoformat()} for r in (await short.leg()).meta["publish_progress"]]
    await short.sql("UPDATE campaign_posts SET meta = jsonb_set(meta, '{publish_progress}', CAST(:v AS jsonb)) "
                    "WHERE campaign_id = :c", v=json.dumps(progress), c=short.campaign_id)
    async with short.world.sessions() as s:
        assert await youtube_publish.settle(s, short.campaign_id) is True
    assert (await short.leg()).published_at == then and (await _state(short))["still_processing"] is False


# ── What YouTube was told about children ─────────────────────────────────────


async def _channel_answers(short, answer) -> None:
    """The person changes the answer for the whole channel."""
    await short.sql("UPDATE platform_connections SET encrypted_credentials = :v WHERE client_id = :c "
                    "AND platform = 'youtube'", v=short._credential("UC1", answer, 50), c=short.client_id)


async def _told(short) -> tuple:
    """What the page reads, and what YouTube got with its first video."""
    video = next(iter(short.youtube.videos.values()), None)
    return (await _state(short))["sent_made_for_kids"], video and video["metadata"]["status"]["selfDeclaredMadeForKids"]


@pytest.mark.parametrize("channel, own, told", [(True, None, True), (False, None, False), (False, True, True), (True, False, False)])
async def test_the_answer_a_short_was_sent_with_is_kept(short, channel, own, told):
    await short.make(answer=channel, content={"made_for_kids": own})
    assert await _told(short) == (None, None)
    assert await short.publish() == "success"
    await _channel_answers(short, not channel)
    async with short.world.sessions() as s:
        await youtube_publish.forget_old_sessions(s)
    assert await _told(short) == (told, told)
    leg = await short.leg()
    assert account_export._campaign_post(leg)["sent_made_for_kids"] is told
    assert leg.content.get("made_for_kids") is own and youtube_publish._START not in json.dumps(leg.meta)


async def test_the_answer_stays_when_nobody_waited_for_the_end(short):
    await short.make(answer=True)
    short.youtube.upload_status = {"uploadStatus": "uploaded"}
    assert await short.first_run() == "processing"
    assert (await _told(short))[0] is None  # not out yet
    await _channel_answers(short, False)
    async with short.world.sessions() as s:
        assert await youtube_publish.settle(s, short.campaign_id) is True
    assert await _told(short) == (True, True)


async def test_an_earlier_version_that_is_out_has_its_own_answer(short):
    await _stopped_at_the_last_piece(short, answer=True)
    first = short.youtube.sessions[f"{SECRET}-1"]
    await _channel_answers(short, False)
    first.video_id = "video-1"
    short.youtube.videos["video-1"] = {"metadata": first.metadata, "data": VIDEO}
    await short.retry()
    assert await short.result() == "success" and len(short.youtube.videos) == 1
    assert await _told(short) == (True, True)


async def test_the_answer_of_a_short_that_may_be_out(short):
    """Also after a person saw it on YouTube, which ends the attempt and later the session."""
    await short.make(answer=True)
    await no_answer_after_the_last_piece(short)
    assert await short.publish() == "outcome_unknown"
    await _channel_answers(short, False)
    assert await _told(short) == (True, True)
    status, said = await short.ask("POST", "/publish/confirm-live", {"platform": "youtube"})
    assert status == 200, said
    assert await _told(short) == (True, True)
    async with short.world.sessions() as s:
        await youtube_publish.forget_old_sessions(s)
    assert youtube_publish._START not in json.dumps((await short.leg()).meta)
    assert await _told(short) == (True, True)


async def test_two_versions_that_may_be_out_with_different_answers_say_nothing(short):
    await _stopped_at_the_last_piece(short, answer=True)
    await _channel_answers(short, False)
    short.youtube.about[1] = google_says(403, "forbidden")
    await short.retry()
    assert await short.result() == "outcome_unknown"
    assert (await _told(short))[0] is None
    # Nobody knows which one the person saw, and nothing that happens later tells.
    status, said = await short.ask("POST", "/publish/confirm-live", {"platform": "youtube"})
    assert status == 200, said
    assert (await _told(short))[0] is None
    await _forget(short)
    meta = (await short.leg()).meta
    assert meta[youtube_publish.PUBLISH_SENT_FOR_KIDS_KEY] == {"answer": None}
    assert youtube_publish._START not in json.dumps(meta) and (await _told(short))[0] is None


def _session(step: str, answer, **more) -> dict:
    sealed = "not sealed" if answer == "unreadable" else youtube_publish.Session("https://x", 1, "UC1", [], answer).seal()
    return {"step": youtube_publish._START + step, "ref": sealed, "done_at": utcnow().isoformat(), **more}


async def _with_meta(short, status: str, **meta) -> None:
    await short.sql("UPDATE campaign_posts SET status = CAST(:s AS campaign_post_status_enum), meta = CAST(:m AS jsonb) "
                    "WHERE campaign_id = :c", s=status, m=json.dumps(meta), c=short.campaign_id)


async def _forget(short) -> None:
    async with short.world.sessions() as s:
        await youtube_publish.forget_old_sessions(s)


@pytest.mark.parametrize("answer, told", [(True, True), (False, False), ("unreadable", None)])
async def test_the_answer_stays_when_the_session_goes_later(short, answer, told):
    """A Short that is out with its session still there, and nothing noted."""
    await short.make()
    video = {"step": youtube_publish._FINISH + "a", "ref": "video-1", "posted": True}
    await _with_meta(short, "published", publish_progress=[_session("a", answer), _session("b", True), video])
    assert (await _state(short))["sent_made_for_kids"] is told
    await _forget(short)
    meta = (await short.leg()).meta
    assert youtube_publish._START not in json.dumps(meta)
    assert meta[youtube_publish.PUBLISH_SENT_FOR_KIDS_KEY] == {"answer": told}
    assert (await _state(short))["sent_made_for_kids"] is told
    await _forget(short)
    assert (await _state(short))["sent_made_for_kids"] is told


@pytest.mark.parametrize("sessions, told", [
    ([_session("a", True)], True), ([_session("a", "unreadable")], None),
    ([_session("a", True), _session("b", True, last_piece_sent=True)], True),
    ([_session("a", True), _session("b", "unreadable", last_piece_sent=True)], None),
    ([_session("a", True), _session("b", False)], True), ([], False),
])
async def test_an_older_note_counts_only_without_a_session(short, sessions, told):
    await short.make()
    await _with_meta(
        short, "failed", publish_attempt={"step": youtube_publish._FINISH + "a"}, publish_progress=sessions,
        **{youtube_publish.PUBLISH_SENT_FOR_KIDS_KEY: {"answer": False}},
    )
    assert (await _state(short))["sent_made_for_kids"] is told


async def test_a_session_from_before_or_that_cannot_be_read_says_nothing(short):
    await short.make(answer=True)
    sealed = youtube_publish.Session("https://x", 1, "UC1", []).seal()
    attempt = {"step": youtube_publish._FINISH + "a"}
    for ref in (sealed, "not sealed"):
        meta = {"publish_attempt": attempt, "publish_progress": [{"step": youtube_publish._START + "a", "ref": ref}]}
        await short.sql("UPDATE campaign_posts SET status = 'failed', meta = CAST(:m AS jsonb) WHERE campaign_id = :c",
                        m=json.dumps(meta), c=short.campaign_id)
        assert (await _state(short))["sent_made_for_kids"] is None


# ── A video that YouTube refused ─────────────────────────────────────────────


async def test_the_page_knows_which_video_was_refused(short):
    await short.make()
    assert (await _state(short))["refused_video"] is None
    short.youtube.upload_status = {"uploadStatus": "rejected", "rejectionReason": "duplicate"}
    assert await short.publish() == REFUSED
    refused = str(short.media_id)
    assert (await _state(short))["refused_video"] == {"reason": REFUSED, "on_post": True}

    # Out of the Campaign it is nobody's problem, like the failure itself.
    for included, said in ((False, None), (True, {"reason": REFUSED, "on_post": True})):
        await short.ask("PUT", "/post-formats/youtube/inclusion", {"included": included})
        state = await _state(short)
        assert (state["refused_video"], state["publish_error"]) == (said, REFUSED if included else None)

    # Removed, and replaced: the last failure is still about it.
    await short.ask("PUT", "/post-formats/youtube/media", {"items": []})
    assert (await _state(short))["refused_video"] == {"reason": REFUSED, "on_post": False}
    other = str(await short.video(OTHER_VIDEO))
    await short.edit(media=[other])
    assert (await _state(short))["refused_video"] == {"reason": REFUSED, "on_post": False}

    # A later failure is about something else, and the refusal counts again when that video comes back.
    short.youtube.refuse["start"] = google_says(400, "invalidTitle")
    assert await short.publish() == youtube_publish.TITLE_REFUSED
    state = await _state(short)
    assert (state["publish_error"], state["refused_video"]) == (youtube_publish.TITLE_REFUSED, None)
    await short.edit(media=[refused])
    assert (await _state(short))["refused_video"] == {"reason": REFUSED, "on_post": True}

    short.youtube.refuse.clear()
    short.youtube.upload_status = {"uploadStatus": "processed"}
    await short.edit(media=[other])
    assert await short.publish() == "success" and (await _state(short))["refused_video"] is None


async def test_the_words_of_a_refusal_alone_are_no_refused_video(short):
    await short.make()
    async with short.world.sessions() as s:
        await campaign_posts.set_publish_failure(
            s, campaign_id=short.campaign_id, platform="youtube", post_format="short", reason=REFUSED)
    state = await _state(short)
    assert (state["publish_error"], state["refused_video"]) == (REFUSED, None)


# ── The address of an upload ─────────────────────────────────────────────────


async def test_a_short_that_is_out_keeps_no_address(short):
    await short.make()
    assert await short.publish() == "success"
    steps = [r["step"] for r in (await short.leg()).meta["publish_progress"]]
    assert steps and not [s for s in steps if s.startswith(youtube_publish._START)]


@pytest.mark.parametrize("last_piece_sent", [False, True])
async def test_an_old_address_goes_unless_a_video_may_have_come_of_it(short, monkeypatch, last_piece_sent):
    await short.make()
    short.youtube.fault = (5 if last_piece_sent else 99, "lost")
    if not last_piece_sent:
        short.youtube.refuse["piece"] = httpx.Response(503)
    await short.publish()

    async def kept() -> bool:
        async with short.world.sessions() as s:
            await youtube_publish.forget_old_sessions(s)
        return youtube_publish._START in json.dumps((await short.leg()).meta)

    assert await kept()
    monkeypatch.setattr(youtube_publish, "utcnow", lambda: utcnow() + timedelta(days=9))
    assert await kept() is last_piece_sent


# ── Limits and access ────────────────────────────────────────────────────────


async def test_four_days_at_the_daily_limit(short):
    await short.make(timezone_name="America/Toronto")
    short.youtube.refuse["start"] = google_says(403, "quotaExceeded")
    result = await short.publish()
    assert result.startswith(
        "PersonPress has reached YouTube's upload limit for today, so this Short was not sent. Retry after "
    ) and result.endswith(", 3:00 AM.")
    for _ in range(3):
        short.clock.now += 24 * 3600
        assert (await short.retry())[0] == 202
        assert (await short.result()).startswith("PersonPress has reached YouTube's upload limit for today")
        assert (await short.job()).attempt_count == 0
    del short.youtube.refuse["start"]
    assert (await short.retry())[0] == 202
    assert (await short.result(), len(short.youtube.videos)) == ("success", 1)


async def test_the_limit_of_the_channel(short):
    await short.make()
    short.youtube.refuse["start"] = google_says(400, "uploadLimitExceeded")
    sentence = (
        "YouTube says this channel has uploaded too many videos for now, so this Short was not sent. Retry tomorrow."
    )
    assert await short.publish() == sentence
    await short.retry()
    assert (await short.result(), (await short.job()).attempt_count) == (sentence, 0)


@pytest.mark.parametrize("answer", [google_says(403, "rateLimitExceeded"), httpx.Response(429)])
async def test_too_many_calls_in_a_minute_uses_no_attempt(short, answer):
    await short.make()
    short.youtube.refuse["start"] = answer
    assert await short.publish() == youtube_publish.NOT_REACHED
    await short.retry()
    assert (await short.result(), (await short.job()).attempt_count) == (youtube_publish.NOT_REACHED, 0)
    short.youtube.refuse.clear()
    # At the last piece it is as clear: Google did not take it.
    short.youtube.refuse["last"] = answer
    await short.retry()
    assert await short.result() == youtube_publish.NOT_REACHED and not short.youtube.videos
    short.youtube.refuse.clear()
    await short.retry()
    assert (await short.result(), len(short.youtube.videos)) == ("success", 1)


async def test_a_limit_that_a_later_run_meets_gives_the_attempt_back(short):
    await short.make()
    short.youtube.refuse["start"] = google_says(400, "invalidDescription")
    await short.publish()
    short.youtube.refuse.clear()
    answer = short.youtube._answer

    async def slow_pieces(request):
        if short.youtube._kind(request) == "piece":
            short.clock.now += vp.UPLOAD_STEP_BUDGET_SECONDS + 1
        return await answer(request)

    short.youtube._answer = slow_pieces
    await short.ask("POST", "/publish/retry", {"platform": "youtube"})
    for _ in range(20):
        await asyncio.sleep(0)
    worker, args = short.started.pop()
    await worker(*args)
    assert (await short.result(), (await short.job()).attempt_count) == ("processing", 1)
    short.youtube.sessions.clear()
    short.youtube.refuse["start"] = google_says(403, "quotaExceeded")
    await short.go_on()
    assert (await short.result()).startswith("PersonPress has reached YouTube's upload limit for today")
    assert (await short.job()).attempt_count == 0


# One account cannot use up the day of all the others.


async def _sent_today(short) -> list[int]:
    rows = await short.sql("SELECT sessions FROM youtube_upload_days WHERE user_id = :u ORDER BY day", u=short.user_id)
    return list(rows.scalars())


async def test_an_account_that_sent_enough_today_waits_until_tomorrow(short, monkeypatch):
    monkeypatch.setattr(settings, "YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT", 1)
    await short.make(timezone_name="America/Toronto")
    async with short.world.sessions() as s:
        await youtube_allowance.Allowance(s, short.user_id).take()
    result = await short.publish()
    assert result.startswith(
        "This account has sent 1 Shorts to YouTube today, the most PersonPress allows in one day, "
        "so this one was not sent. Retry after "
    ) and result.endswith(", 3:00 AM.")
    await short.retry()
    assert (await short.job()).attempt_count == 0 and not short.youtube.calls
    short.clock.now += 24 * 3600
    await short.retry()
    assert (await short.result(), await _sent_today(short)) == ("success", [1, 1])


async def test_the_last_place_of_the_day_goes_to_one_run(short, monkeypatch):
    monkeypatch.setattr(settings, "YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT", 3)
    await short.make()

    async def take() -> bool:
        async with short.world.sessions() as s:
            scalar = s.scalar

            async def slow(*args):  # time for the others to read the same number
                found = await scalar(*args)
                await asyncio.sleep(0.1)
                return found

            s.scalar = slow
            try:
                await youtube_allowance.Allowance(s, short.user_id).take()
            except youtube_allowance.AllSent:
                return False
            return True

    assert sorted(await asyncio.gather(*(take() for _ in range(6)))) == [False] * 3 + [True] * 3
    assert await _sent_today(short) == [3]


@pytest.mark.parametrize("answer, counted", [(google_says(403, "quotaExceeded"), 0), (httpx.Response(500), 1)])
async def test_an_upload_that_google_refused_to_start_does_not_count(short, answer, counted):
    await short.make()
    short.youtube.refuse["start"] = answer
    await short.publish()
    assert await _sent_today(short) == [counted]


async def test_the_app_is_warned_once_before_the_day_is_full(short, monkeypatch):
    monkeypatch.setattr(youtube_allowance, "_warned", None)
    said = []
    monkeypatch.setattr(youtube_allowance.sentry_sdk, "capture_message", lambda text, **_: said.append(text))
    short.clock.now += 400 * 24 * 3600  # a day that no other test counts in
    for number in range(4):
        user_id = await short.world.user()
        async with short.world.sessions() as s:
            for _ in range(20 if number < 3 else 19):
                await youtube_allowance.Allowance(s, user_id).take()
            assert not said
            if number == 3:
                last = youtube_allowance.Allowance(s, user_id)
                await last.take(), await last.give_back(), await last.take()
    assert said == ["PersonPress opened 80 YouTube uploads today. Google allows 100 a day for the whole app."]


async def test_another_failure_uses_an_attempt(short):
    await short.make()
    short.youtube.refuse["start"] = google_says(400, "invalidDescription")
    assert await short.publish() == youtube_publish.DESCRIPTION_REFUSED
    for _ in range(3):
        assert (await short.retry())[0] == 202
    status, answer = await short.retry()
    assert (status, answer["detail"]["error"]["code"]) == (400, "MAX_RETRIES_REACHED")
    # A new sign-in does not change a description.
    assert answer["detail"]["error"]["message"] == "Maximum retries reached for YouTube."


async def test_a_sign_in_that_ended_is_worth_a_reconnect_after_the_last_retry(short):
    await short.make()
    short.youtube.refuse["start"] = google_says(401, "authError")
    await short.publish()
    for _ in range(3):
        await short.retry()
    _, answer = await short.retry()
    assert answer["detail"]["error"]["message"] == (
        "Maximum retries reached for YouTube. Reconnect the platform and try again."
    )


async def test_an_access_that_still_works_is_used_when_google_does_not_renew_it(short):
    await short.make(token_minutes=5)
    short.youtube.refuse["token"] = httpx.Response(503)
    assert await short.publish() == "success"


@pytest.mark.parametrize("kind, answer, sentence, marked", [
    ("token", httpx.Response(400, json={"error": "invalid_grant"}), youtube_publish.RECONNECT, "refresh_failed"),
    ("token", httpx.Response(503), youtube_publish.NOT_REACHED, None),
    ("start", google_says(401, "authError"), youtube_publish.RECONNECT, "signed_out"),
    ("start", google_says(401, "youtubeSignupRequired"), youtube_publish.NO_CHANNEL, "signed_out"),
    ("start", google_says(403, "insufficientPermissions"), youtube_publish.NOT_ALLOWED, None),
    ("start", google_says(400, "somethingNew"),
     "YouTube refused this Short: YouTube gave no reason. Check it, then publish again.", None),
])
async def test_what_a_person_reads_and_nothing_of_googles_text(short, kind, answer, sentence, marked, caplog):
    await short.make(token_minutes=1)
    short.youtube.refuse[kind] = answer
    assert await short.publish() == sentence
    async with short.world.sessions() as s:
        row = await youtube_connection.get_connection(s, short.client_id, "youtube")
    assert row.reconnect_reason == marked
    assert not short.youtube.videos and "own words" not in caplog.text + json.dumps((await short.leg()).meta)


# ── Ready, or not ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("make, clauses", [
    ({"content": {"title": ""}}, ["Add a title."]),
    ({"content": {"title": "x" * 103}}, ["The title is 3 characters over the limit."]),
    ({"content": {"title": "a <b>"}}, ["YouTube does not allow < or > in a title."]),
    ({"content": {"caption": "é" * 2501}}, ["The description is too long for YouTube."]),
    ({"answer": None}, ["Say if this video is made for kids."]),
    ({"facts": {"width": 1920, "height": 1080, "coded_width": 1920, "coded_height": 1080}},
     ["The video does not fit a Short."]),
    ({"facts": {"duration_seconds": 181.0}}, ["The video does not fit a Short."]),
    ({"content": {"title": "", "caption": "1 > 0"}, "answer": None, "facts": {"duration_seconds": 200.0}},
     ["The video does not fit a Short.", "Add a title.", "YouTube does not allow < or > in a description.",
      "Say if this video is made for kids."]),
])
async def test_a_short_that_is_not_ready_is_refused_everywhere_with_the_same_words(short, make, clauses):
    await short.make(**make)
    assert await _not_ready(short) == clauses
    assert not short.youtube.calls


async def test_the_connection_is_named_last_and_not_at_the_time_of_publishing(short):
    """The publisher itself finds out whether the access still works."""
    await short.make(content={"title": ""}, answer=None)
    await short.sql("UPDATE platform_connections SET reconnect_reason = 'signed_out' WHERE client_id = :c", c=short.client_id)
    others = ["Add a title.", "Say if this video is made for kids."]
    assert await _not_ready(short) == [*others, "Reconnect YouTube in Connections."]
    async with short.world.sessions() as s:
        [violation] = await validate_campaign_for_publish(s, short.campaign_id, ["youtube"], fire_time=True)
    assert violation["messages"] == others


async def test_a_post_that_stopped_being_ready_sends_nothing(short):
    """The gate of the worker is skipped by a retry, so the publisher checks again."""
    await short.make(answer=None)
    async with short.world.sessions() as s:
        result = await publishing.dispatch_publish_for_platform(s, short.campaign_id, "youtube")
    assert result == {"youtube": "Say if this video is made for kids."} and not short.youtube.calls


async def test_the_answer_of_a_schedule_that_does_not_name_youtube(short, monkeypatch):
    """Without a Short a connected channel takes no part; with one it does."""
    await short.make()
    async with short.world.sessions() as s:
        campaign = await publishing.get_campaign(s, short.campaign_id)
        assert await publishing.resolve_publish_targets(s, campaign, []) == ["youtube"]
    await short.sql("DELETE FROM campaign_posts WHERE campaign_id = :c", c=short.campaign_id)
    async with short.world.sessions() as s:
        campaign = await publishing.get_campaign(s, short.campaign_id)
        assert await publishing.resolve_publish_targets(s, campaign, []) == []
        assert await publishing.dispatch_publish(s, short.campaign_id, uuid.uuid4(), []) == {}
