"""What a YouTube Short holds and how a person changes it, over HTTP, and the calls to Google one by one
(story 32-5). Publishing it is in test_youtube_short.py."""
import json
import logging
from unittest.mock import AsyncMock

import httpx
import pytest

from app.db.repositories.models import CampaignPost, Job, PostFormat
from app.integrations import youtube_video
from app.integrations.youtube_auth import GoogleError
from app.services import youtube_short
from app.services.clipping import clip_copy
from tests.mcp.youtube_world import SECRET, VIDEO, pretend

ADDRESS = f"https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id={SECRET}"


@pytest.fixture
def short(world, monkeypatch):
    return pretend(monkeypatch, world)


async def _status(short) -> str:
    return (await short.ask("GET", ""))[1]["status"]


async def _approved(short) -> None:
    await short.sql("UPDATE campaigns SET status = 'approved' WHERE id = :c", c=_id(short))


def _id(short):
    return short.campaign_id if short.world.is_postgres else short.campaign_id.hex


async def test_adding_youtube_makes_an_empty_short_with_a_title(short):
    await short.make()
    await short.sql("DELETE FROM campaign_posts WHERE campaign_id = :c", c=_id(short))
    await short.sql("UPDATE campaigns SET angle = 'x' WHERE id = :c", c=_id(short))
    path = "/post-formats/youtube/inclusion"
    status, state = await short.ask("PUT", path, {"included": True})
    assert (status, state["post_format"], state["included"], state["media_refs"]) == (200, "short", True, [])
    content = state["content"]
    assert {**content, "title": ""} == {
        "title": "", "caption": "", "visibility": "public", "made_for_kids": None, "altered_content": False, "slides": None,
    }
    assert "Choose a video." in state["validation"]["messages"]
    assert await _status(short) == "pending_approval"
    # Again, and out and in: it stays the same post.
    leg = await short.leg()
    for included in (True, False, True):
        assert (await short.ask("PUT", path, {"included": included}))[0] == 200
    assert (await short.leg()).id == leg.id


@pytest.mark.parametrize("change", [
    {"title": "Another title"}, {"caption": "Another text"}, {"visibility": "private"}, {"made_for_kids": True},
    {"altered_content": True},
])
async def test_every_change_goes_back_to_review_and_leaves_the_rest(short, change):
    await short.make(content={"made_for_kids": False})
    items = [{"media_item_id": str(short.media_id)}]
    _, state = await short.ask("PUT", "/post-formats/youtube/media", {"items": items})
    before = state["content"]
    await _approved(short)
    status, state = await short.ask("PUT", "/post-formats/youtube/media", {"items": items, **change})
    assert status == 200, state
    assert state["content"] == {**before, **change} != before
    assert await _status(short) == "pending_approval"


async def test_null_takes_the_answer_of_the_channel_again(short):
    await short.make(answer=False, content={"made_for_kids": True})
    body = {"items": [{"media_item_id": str(short.media_id)}], "made_for_kids": None}
    _, state = await short.ask("PUT", "/post-formats/youtube/media", body)
    assert state["content"]["made_for_kids"] is None and state["validation"]["valid"] is True


@pytest.mark.parametrize("change, message", [
    ({"title": "x" * 101}, "1 character over the limit. Shorten it to save."),
    ({"title": "a < b"}, "YouTube does not allow < or > in a title. Remove them to save."),
    ({"caption": "a > b"}, "YouTube does not allow < or > in a description. Remove them to save."),
    ({"caption": "\u00e9" * 2501}, "The description is too long for YouTube. Shorten it to save."),
])
async def test_a_text_that_youtube_refuses_is_not_saved(short, change, message):
    await short.make()
    before = (await short.leg()).content
    items = [{"media_item_id": str(short.media_id)}]
    status, answer = await short.ask("PUT", "/post-formats/youtube/media", {"items": items, **change})
    assert (status, answer["detail"]["error"]["message"]) == (422, message)
    assert (await short.leg()).content == before and await _status(short) == "approved"


@pytest.mark.parametrize("change", [
    {"visibility": "secret"}, {"made_for_kids": "yes"}, {"altered_content": 1}, {"cover_media_id": None, "trial": "auto"},
])
async def test_what_a_short_does_not_take(short, change):
    await short.make()
    items = [{"media_item_id": str(short.media_id)}]
    assert (await short.ask("PUT", "/post-formats/youtube/media", {"items": items, **change}))[0] == 422


async def test_a_line_break_in_a_title_becomes_a_space(short):
    await short.make()
    items = [{"media_item_id": str(short.media_id)}]
    _, state = await short.ask("PUT", "/post-formats/youtube/media", {"items": items, "title": "a\nb"})
    assert state["content"]["title"] == "a b"


@pytest.mark.parametrize("change", [{"title": "T"}, {"visibility": "private"}, {"made_for_kids": False}, {"altered_content": True}])
async def test_only_a_short_has_a_title_and_its_choices(short, change):
    await short.make("instagram")
    assert (await short.ask("PATCH", "/post-formats/instagram", {"post_format": "reel"}))[0] == 200
    items = [{"media_item_id": str(short.media_id)}]
    status, answer = await short.ask("PUT", "/post-formats/instagram/media", {"items": items, **change})
    assert (status, answer["detail"]["error"]["code"]) == (422, "SHORT_ONLY")
    assert (await short.ask("PUT", "/post-formats/instagram/media", {"items": items}))[0] == 200


@pytest.mark.parametrize("item, change", [({}, {"share_to_feed": False}), ({"caption": "Words"}, {})])
async def test_a_short_has_no_feed_choice_and_no_text_for_its_video(short, item, change):
    await short.make()
    before = (await short.leg()).content
    items = [{"media_item_id": str(short.media_id), **item}]
    status, answer = await short.ask("PUT", "/post-formats/youtube/media", {"items": items, **change})
    assert (status, answer["detail"]["error"]["code"]) == (422, "NOT_FOR_SHORT")
    assert (await short.leg()).content == before


async def test_a_video_that_does_not_fit_a_scheduled_short_says_why(short):
    await short.make()
    await short.sql("UPDATE campaigns SET scheduled_at = '2099-01-01 10:00:00' WHERE id = :c", c=_id(short))
    long = await short.video(b"long", duration_seconds=200.0)
    items = [{"media_item_id": str(long)}]
    status, answer = await short.ask("PUT", "/post-formats/youtube/media", {"items": items})
    error = answer["detail"]["error"]
    assert (status, error["code"]) == (409, "SCHEDULED_CHANGE_DOES_NOT_FIT")
    assert error["message"].endswith(
        "This video is 3 minutes 20 seconds long. YouTube Shorts can be at most 3 minutes long."
    )


PATH = "/post-formats/youtube/media"


@pytest.mark.parametrize("facts", [
    {"status": "removed", "removed_at": "2026-12-01T00:00:00"}, {"status": "pending"}, {"duration_seconds": 200.0}, None,
])
@pytest.mark.parametrize("scheduled", [False, True])
async def test_a_text_is_saved_whatever_became_of_the_video(short, facts, scheduled):
    """``items`` left out: the video stays as it is. ``None``: its file is gone from the Campaign."""
    await short.make(facts=facts)
    if facts is None:
        await short.sql("DELETE FROM media_items WHERE campaign_id = :c", c=_id(short))
    if scheduled:
        await short.sql("UPDATE campaigns SET scheduled_at = '2099-01-01 10:00:00' WHERE id = :c", c=_id(short))
    for change in ({"title": "Another title"}, {"caption": "Words"}, {"made_for_kids": True}, {"visibility": "private"}):
        await _approved(short)
        status, state = await short.ask("PUT", PATH, change)
        assert status == 200, state
        assert state["content"].items() >= change.items() and state["media_refs"] == [str(short.media_id)]
        assert await _status(short) == "pending_approval"


async def test_an_old_page_does_not_put_an_earlier_video_back(short):
    await short.make()
    new = str(await short.video(b"new"))
    assert (await short.ask("PUT", PATH, {"items": [{"media_item_id": new}]}))[1]["media_refs"] == [new]
    assert (await short.ask("PUT", PATH, {"title": "From the old page"}))[1]["media_refs"] == [new]
    # The rules for the texts stay, and an empty list still takes the video off.
    assert (await short.ask("PUT", PATH, {"title": "a < b"}))[0] == 422
    assert (await short.ask("PUT", PATH, {"items": []}))[1]["media_refs"] == []


async def test_a_video_that_stays_is_not_checked_against_the_schedule_again(short):
    await short.make(facts={"duration_seconds": 200.0})
    await short.sql("UPDATE campaigns SET scheduled_at = '2099-01-01 10:00:00' WHERE id = :c", c=_id(short))
    items = [{"media_item_id": str(short.media_id)}]
    status, state = await short.ask("PUT", PATH, {"items": items, "title": "Another title"})
    assert (status, state["media_refs"]) == (200, [str(short.media_id)])


@pytest.mark.parametrize("platform, post_format, content", [
    ("instagram", "reel", {"caption": "Old"}), ("facebook_page", "reel", {"caption": "Old"}), ("x", "video", {"caption": "Old"}),
    ("linkedin", "video", {"caption": "Old"}), ("threads", "video", {"caption": "Old"}),
])
async def test_another_format_without_items_loses_its_video_as_before(short, platform, post_format, content):
    await short.make(platform)
    await short.world.add(CampaignPost(
        campaign_id=short.campaign_id, client_id=short.client_id, platform=platform, post_format=PostFormat(post_format),
        media_refs=[str(short.media_id)], content=content,
    ))
    status, state = await short.ask("PUT", f"/post-formats/{platform}/media", {"caption": "New"})
    assert (status, state["media_refs"], state["content"]["caption"]) == (200, [], "New")
    assert (state["sent_made_for_kids"], state["refused_video"]) == (None, None)


#: Cut at the last whole word within 100 characters.
LONG_TITLE = "Why our sourdough bread takes two whole days and why we would never ever make it any faster than that, not even at Christmas"
STARTS_WITH = "Why our sourdough bread takes two whole days and why we would never ever make it any faster than"


@pytest.mark.parametrize("method, path, body", [
    ("PUT", "/post-formats/youtube/inclusion", {"included": True}),
    ("PATCH", "/post-formats/youtube", {"post_format": "short"}),
])
async def test_a_new_short_starts_with_the_title_of_the_campaign(short, method, path, body):
    assert len(STARTS_WITH) <= 100 < len(STARTS_WITH + " that,")
    await short.make()
    await short.sql("DELETE FROM campaign_posts WHERE campaign_id = :c", c=_id(short))
    await short.sql("UPDATE campaigns SET blog_html = :h WHERE id = :c", h=f"<h1>{LONG_TITLE}</h1><p>x</p>", c=_id(short))
    assert (await short.ask(method, path, body))[0] == 200
    content = (await short.leg()).content
    assert (content["title"], content["caption"]) == (STARTS_WITH, "")


@pytest.mark.parametrize("written, expected", [("", STARTS_WITH), ("My own title", "My own title")])
async def test_a_short_of_posted_media_gets_its_title_with_the_texts(short, written, expected):
    """"Post my media" has no title until its texts are there."""
    if not short.world.is_postgres:
        pytest.skip("The guarded write is for Postgres")
    await short.make("x", content={"title": written})
    await short.sql("UPDATE campaigns SET origin = CAST(:o AS jsonb) WHERE id = :c", c=short.campaign_id,
                    o=json.dumps({"type": "media", "platforms": ["x", "youtube"]}))
    await short.sql("UPDATE campaigns SET x_post = NULL WHERE id = :c", c=short.campaign_id)
    job = Job(job_type="clip_copy_generation", status="pending", campaign_id=short.campaign_id, client_id=short.client_id)
    await short.world.add(job)
    async with short.world.sessions() as s:
        await clip_copy.run_clip_copy(job.id, s, generate=AsyncMock(return_value={"x_post": LONG_TITLE}))
    assert (await short.leg()).content["title"] == expected
    assert await _status(short) == "pending_approval"


async def test_a_removed_youtube_gets_nothing(short):
    if not short.world.is_postgres:
        pytest.skip("Publishing needs Postgres")
    await short.make("x")
    await short.ask("PUT", "/post-formats/youtube/inclusion", {"included": False})
    await _approved(short)
    status, answer = await short.ask("POST", "/publish", {"platforms": ["youtube"]})
    assert (status, answer["detail"]["error"]["code"]) == (422, "NO_PLATFORMS_INCLUDED") and not short.youtube.calls


async def test_a_video_that_was_removed_is_not_sent(short):
    if not short.world.is_postgres:
        pytest.skip("Publishing needs Postgres")
    await short.make(facts={"status": "removed", "removed_at": "2026-12-01T00:00:00"})
    status, _ = await short.ask("POST", "/publish", {"platforms": ["youtube"]})
    assert status == 422 and not short.youtube.calls


@pytest.mark.parametrize("source, title", [
    ("Why it <b>takes</b> two\ndays", "Why it btakes/b two days"),
    ("word " * 30, ("word " * 20).strip()),
    ("x" * 130, "x" * 100),
    (None, ""),
])
def test_the_title_a_short_starts_with(source, title):
    assert youtube_short.seeded_title(source) == title


# ── The calls to Google ──────────────────────────────────────────────────────


def _google(monkeypatch, answer):
    seen = []

    def handler(request):
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    real = httpx.AsyncClient
    monkeypatch.setattr(
        youtube_video.httpx, "AsyncClient", lambda **o: real(transport=httpx.MockTransport(handler), timeout=o["timeout"])
    )
    return seen


async def _start():
    return await youtube_video.start_session(
        "token", title="T", description="D", visibility="public", made_for_kids=False, altered_content=False,
        total_bytes=len(VIDEO), media_type="video/mp4",
    )


@pytest.mark.parametrize("address", [
    None, "http://www.googleapis.com/upload", "https://evil.example/upload", "https://googleapis.com.evil.example/x",
    "https://www.googleapis.com:8443/upload",
])
async def test_the_video_goes_only_to_google(monkeypatch, address):
    _google(monkeypatch, httpx.Response(200, headers={"Location": address} if address else {}))
    with pytest.raises(GoogleError) as failed:
        await _start()
    assert "evil" not in str(failed.value)


@pytest.mark.parametrize("answer", [
    httpx.ReadTimeout(f"no answer from {ADDRESS}"), httpx.Response(500, text=ADDRESS),
    httpx.Response(200, json={"id": "../x"}), httpx.Response(308, headers={"Range": "bytes=5-9"}),
    httpx.Response(400, json={"error": {"errors": [{"reason": ADDRESS, "message": ADDRESS}]}}),
])
async def test_an_error_never_holds_the_address_of_the_upload(monkeypatch, caplog, answer):
    caplog.set_level(logging.INFO, logger="app")
    _google(monkeypatch, answer)
    with pytest.raises(GoogleError) as failed:
        await youtube_video.send_piece(ADDRESS, "token", b"12345", 0, 25)
    error = failed.value
    assert SECRET not in f"{error!r} {error} {error.__dict__} {error.__cause__!r} {error.__context__!r} {caplog.text}"


def _too_many(status: int, reason: str = "", message: str = "", **metadata) -> httpx.Response:
    details = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "RATE_LIMIT_EXCEEDED", "metadata": metadata}]
    errors = [{"reason": reason, "message": message}] if reason else []
    return httpx.Response(status, json={"error": {"errors": errors, "message": message, "details": details}})


@pytest.mark.parametrize("answer, name", [
    (_too_many(403, "quotaExceeded"), "quotaExceeded"),
    (_too_many(400, "uploadLimitExceeded"), "uploadLimitExceeded"),
    (_too_many(403, "rateLimitExceeded"), "rateLimitExceeded"),
    (_too_many(429, "rateLimitExceeded", quota_limit="VideoUploadsPerMinutePerProject"), "rateLimitExceeded"),
    (_too_many(429, "rateLimitExceeded", quota_limit="VideoUploadsPerDayPerProject"), "dailyLimitExceeded"),
    (_too_many(403, "rateLimitExceeded", "Quota exceeded for 'Video Uploads per day'"), "dailyLimitExceeded"),
    (_too_many(429, quota_unit="1/d/{project}"), "dailyLimitExceeded"),
    (httpx.Response(429, text="<html>"), "rateLimitExceeded"),
])
async def test_which_limit_google_means(monkeypatch, answer, name):
    _google(monkeypatch, answer)
    with pytest.raises(GoogleError) as failed:
        await _start()
    assert failed.value.name == name and "per day" not in str(failed.value)


async def test_one_piece_of_a_video(monkeypatch):
    [seen, now] = [
        _google(monkeypatch, httpx.Response(308, headers={"Range": "bytes=0-14"})),
        await youtube_video.send_piece(ADDRESS, "token", b"12345", 10, 25),
    ]
    assert now == youtube_video.Upload(received=15)
    assert (str(seen[0].url), seen[0].headers["Content-Range"], seen[0].content) == (ADDRESS, "bytes 10-14/25", b"12345")


def test_pieces_are_what_google_takes():
    from app.services import youtube_publish

    assert youtube_publish.PIECE_BYTES % youtube_video.PIECE_UNIT == 0
