"""A plain Post (feed) is never sent again while its first result is unknown (Story 36-8a).

Runs both dispatchers for all five platforms on a real Postgres database (opt-in,
see ``test_campaign_posts_postgres``). Only the network is fake: it remembers
every post it took, so a second post shows up as a second post.
"""
import asyncio
import json
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.repositories import campaign_posts as repo
from app.db.repositories.models import Campaign, CampaignPost, Job, PlatformConnection, PublishedPost, utcnow
from app.routers.campaigns import leg_publish_error
from app.services import confirm_live as confirm_service
from app.services import publishing
from app.services.confirm_live import PublishRunsError, confirm_live
from app.workers import publish_continuation as continuation
from app.workers.publish_continuation import interrupted_results
from tests.db.test_campaign_posts_postgres import TEST_POSTGRES_URL, needs_postgres, pg  # noqa: F401

pytestmark = needs_postgres

UNKNOWN = publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
RUNNING = publishing.PUBLISH_IN_PROGRESS_RESULT
CREDS = {
    "x": {"access_token": "t"},
    "linkedin": {"access_token": "t"},
    "instagram": {"instagram_user_id": "ig", "page_access_token": "t"},
    "facebook_page": {"page_id": "fb", "page_access_token": "t"},
    "threads": {"threads_user_id": "th", "user_access_token": "t"},
}
# The requests that make a post public.
PUBLIC = ("/2/tweets", "/rest/posts", "/v2/ugcPosts", "/media_publish", "/fb/photos", "/fb/feed", "/threads_publish")
EVERY_PLATFORM = list(CREDS)
# X keeps no copy of a Post; the others do.
STORED = [platform for platform in EVERY_PLATFORM if platform != "x"]
IMAGE = "https://cdn/image.jpg"
# Instagram has no Post without an image.
EVERY_POST = [(p, image) for p in EVERY_PLATFORM for image in (IMAGE, None) if image or p != "instagram"]


class Killed(BaseException):
    """The process is gone: nothing after this runs."""


class Network:
    """All platforms. ``answers`` is what the next requests that post get; then every one works."""

    def __init__(self):
        self.posts, self.answers, self.broken = [], [], {}
        self.waiting, self.go_on = asyncio.Event(), asyncio.Event()
        self.go_on.set()

    async def handle(self, request):
        path = request.url.path
        for fragment, failure in self.broken.items():
            if fragment in path and request.method in failure.get("method", request.method):
                if "error" in failure:
                    raise failure["error"]
                return httpx.Response(failure["status"], json=failure.get("json", {}), request=request)
        if request.method == "POST" and path.endswith(PUBLIC):
            return await self.post(request)
        return httpx.Response(200, request=request, json={
            "id": "made-1", "data": {"id": "made-1"}, "status": "FINISHED", "status_code": "FINISHED",
            "permalink": "https://live", "permalink_url": "https://live",
            "value": {"uploadUrl": "https://upload.linkedin.com/put", "image": "urn:li:image:1"},
        })

    async def post(self, request):
        answer = self.answers.pop(0) if self.answers else "ok"
        if answer in ("ok", "lost", "bad gateway", "unreadable", "killed"):
            self.posts.append(request.content.decode())
        self.waiting.set()
        await self.go_on.wait()
        if answer in ("lost", "dropped"):
            raise httpx.ReadTimeout("no answer")
        if answer == "never connected":
            raise httpx.ConnectError("no route")
        if answer == "killed":
            raise Killed
        if isinstance(answer, int):
            answer = answer, "no"
        if isinstance(answer, tuple):
            status, words = answer
            if isinstance(words, dict):  # the platform's whole answer
                return httpx.Response(status, json=words, request=request)
            error = {"message": words, "code": 506 if "uplicate" in words else 100}
            return httpx.Response(status, json={"message": words, "detail": words, "error": error}, request=request)
        if answer == "refused as a page":
            return httpx.Response(403, text="<html>no</html>", request=request)
        if answer == "bad gateway":
            return httpx.Response(502, text="<html>502</html>", request=request)
        created = 201 if "twitter" in request.url.host or "linkedin" in request.url.host else 200
        if answer == "unreadable":
            if "linkedin" in request.url.host:  # Its answer is a header, so only the status can be wrong.
                return httpx.Response(504, text="", request=request)
            return httpx.Response(created, text="[]", request=request)
        name = f"live-{len(self.posts)}"
        return httpx.Response(created, json={"id": name, "data": {"id": name}},
                              headers={"x-restli-id": f"urn:li:share:{len(self.posts)}"}, request=request)


def _is_with_image(body):
    return any(mark in body for mark in ("media_ids", "urn:li:image", "url=", "creation_id"))


@pytest_asyncio.fixture
async def feed(pg):  # noqa: F811
    network = Network()
    # A publish commits often: keep the connections open between commits.
    engine = create_async_engine(TEST_POSTGRES_URL)
    pg.sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with pg.sessions() as s:
        client_id = (await s.get(Campaign, pg.campaign_id)).client_id
        s.add_all(PlatformConnection(client_id=client_id, platform=platform, encrypted_credentials=json.dumps(creds))
                  for platform, creds in CREDS.items())
        await s.execute(sa.update(Campaign).where(Campaign.id == pg.campaign_id).values(
            x_post="Hello", linkedin_post="Hello", instagram_caption="Hello", facebook_post="Hello",
            threads_post="Hello", image_url=IMAGE, status="approved",
        ))
        await s.commit()

    async def set_campaign(**values):
        async with pg.sessions() as s:
            await s.execute(sa.update(Campaign).where(Campaign.id == pg.campaign_id).values(**values))
            await s.commit()

    async def publish(*platforms, retry=False):
        with ExitStack() as stack:
            for target, value in {
                "httpx._client.AsyncHTTPTransport": lambda **_: httpx.MockTransport(network.handle),
                "app.services.publishing.fetch_media": AsyncMock(return_value=SimpleNamespace(data=b"image")),
                "app.services.publishing.decrypt_credential": lambda value: value,
                "app.services.publishing._note_signed_out": AsyncMock(),
                "app.services.publishing._refresh_x_token_if_needed": AsyncMock(side_effect=lambda c, *_: c),
                "app.services.publishing._refresh_threads_token_if_needed": AsyncMock(side_effect=lambda c, *_: c),
                "app.integrations.meta.asyncio": SimpleNamespace(sleep=AsyncMock()),
            }.items():
                stack.enter_context(patch(target, value))
            async with pg.sessions() as s:
                if retry:
                    results = await publishing.dispatch_publish_for_platform(s, pg.campaign_id, platforms[0])
                else:
                    results = await publishing.dispatch_publish(s, pg.campaign_id, uuid.uuid4(), list(platforms))
        return results[platforms[0]] if len(platforms) == 1 else results

    async def legs():
        async with pg.sessions() as s:
            return await repo.list_campaign_posts_for_campaign(s, pg.campaign_id)

    async def change_leg(**values):
        async with pg.sessions() as s:
            await s.execute(sa.update(CampaignPost).where(CampaignPost.campaign_id == pg.campaign_id).values(**values))
            await s.commit()

    async def post_again(platform):
        """What the retry route does when the customer chooses "Post again anyway"."""
        async with pg.sessions() as s:
            await repo.clear_publish_attempt(s, campaign_id=pg.campaign_id, platform=platform)
        return await publish(platform, retry=True)

    async def killed(platform):
        """The process stops after the platform took the post: no cleanup, the claim stays."""
        network.answers = ["killed"]
        with patch("app.services.publishing._release_claim_quietly", AsyncMock()), pytest.raises(Killed):
            await publish(platform)

    try:
        yield SimpleNamespace(pg=pg, network=network, publish=publish, legs=legs, change_leg=change_leg,
                              set_campaign=set_campaign, post_again=post_again, killed=killed)
    finally:
        async with pg.sessions() as s:
            await s.execute(sa.delete(PublishedPost).where(PublishedPost.campaign_id == pg.campaign_id))
            await s.execute(sa.delete(PlatformConnection).where(PlatformConnection.client_id == client_id))
            await s.commit()
        await engine.dispose()


async def _assert_nothing_recorded(feed, platform):
    """As if the Post was never recorded, except the copy of a post that went out."""
    legs = await feed.legs()
    if platform in STORED and feed.network.posts:
        (leg,) = legs
        assert leg.status.value == "published" and leg.platform_post_id and leg.meta == {}
    else:
        assert legs == []


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("platform, image", EVERY_POST)
async def test_a_post_that_works_leaves_nothing_behind(feed, platform, image, retry):
    await feed.set_campaign(image_url=image)
    assert await feed.publish(platform, retry=retry) == "success"
    assert len(feed.network.posts) == 1
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("answer", ["lost", "dropped", "bad gateway", "unreadable", 408, 500])
@pytest.mark.parametrize("platform, image", EVERY_POST)
async def test_a_lost_answer_is_unknown_and_nothing_sends_it_again(feed, platform, answer, image):
    await feed.set_campaign(image_url=image)
    feed.network.answers = [answer]
    assert await feed.publish(platform) == UNKNOWN
    sent = len(feed.network.posts)
    assert sent == (0 if answer in ("dropped", 408, 500) else 1)
    # The retry, and the runs that publish the whole Campaign.
    for retry in (True, False, True):
        assert await feed.publish(platform, retry=retry) == UNKNOWN
    assert len(feed.network.posts) == sent
    (leg,) = await feed.legs()
    assert leg.status.value == "failed" and leg.meta["publish_attempt"] and "publish_claim" not in leg.meta
    assert "Post again anyway" in leg_publish_error(platform, leg, UNKNOWN, None)


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_the_customer_can_post_it_again(feed, platform):
    feed.network.answers = ["lost"]
    assert await feed.publish(platform) == UNKNOWN
    assert await feed.post_again(platform) == "success"
    assert len(feed.network.posts) == 2
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_posting_again_can_end_unknown_too(feed, platform):
    feed.network.answers = ["lost", "lost"]
    await feed.publish(platform)
    assert await feed.post_again(platform) == UNKNOWN
    assert await feed.publish(platform, retry=True) == UNKNOWN
    assert len(feed.network.posts) == 2


@pytest.mark.parametrize("answer", ["never connected", 401, 429])
@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_post_that_surely_did_not_go_out_can_be_retried(feed, platform, answer):
    feed.network.answers = [answer]
    result = await feed.publish(platform)
    assert result not in (UNKNOWN, RUNNING) and "success" not in result
    # Not without its image either: the image was not the problem.
    assert feed.network.posts == [] and await feed.legs() == []
    assert await feed.publish(platform, retry=True) == "success"
    assert len(feed.network.posts) == 1 and _is_with_image(feed.network.posts[0])


@pytest.mark.parametrize("answer", [
    (400, "Your media IDs are invalid."), (403, "The image is not allowed"), (422, "urn:li:image:1 is not ready"),
])
@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_a_refused_image_leaves_the_text(feed, platform, answer):
    feed.network.answers = [answer]
    assert await feed.publish(platform) == ("success_text_only" if platform == "x" else "success")
    (body,) = feed.network.posts
    assert not _is_with_image(body)
    await _assert_nothing_recorded(feed, platform)


INVALID = "One or more parameters to your request was invalid."


def _x_refusal(*messages, detail=INVALID, **more):
    return 400, {"title": "Invalid Request", "detail": detail, "errors": [{"message": m, **more} for m in messages]}


# How the platforms name an image they cannot use, from their documentation.
IMAGE_REFUSALS = [
    ("x", _x_refusal("Your media IDs are invalid.", parameters={"media.media_ids": ["[1]"]})),
    ("x", _x_refusal("Something else.", "Your media IDs are invalid.")),
    ("x", (400, {"title": "Your media IDs are invalid.", "detail": INVALID})),
    ("x", _x_refusal("The `media.media_ids` query parameter value [1] is not valid")),
    ("linkedin", (400, {"message": "The URN ID provided is invalid", "code": "INVALID_URN_ID", "status": 400})),
    ("linkedin", (400, {"message": "The URN type is not supported", "code": "INVALID_URN_TYPE", "status": 400})),
    ("linkedin", (422, {"message": 'ERROR :: /content/media/id :: "urn:li:image:1" is invalid', "status": 422})),
    ("linkedin", (400, {"message": "Invalid request", "errorDetails": {"inputErrors": [{"code": "INVALID_URN_ID"}]}})),
]


@pytest.mark.parametrize("platform, answer", IMAGE_REFUSALS)
async def test_every_reason_of_a_refusal_is_read(feed, platform, answer):
    feed.network.answers = [answer]
    assert await feed.publish(platform) == ("success_text_only" if platform == "x" else "success")
    (body,) = feed.network.posts
    assert not _is_with_image(body)
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("platform, answer", IMAGE_REFUSALS)
async def test_the_card_names_the_image_when_the_text_is_not_sent(feed, platform, answer):
    feed.network.answers = ["lost"]
    assert await feed.publish(platform) == UNKNOWN
    feed.network.answers = [answer]
    result = await feed.post_again(platform)
    name = "X" if platform == "x" else "LinkedIn"
    expected = (
        f"{name} did not take the image, so nothing was posted this time. Change or remove the image, then retry {name}."
    )
    (leg,) = await feed.legs()
    assert result == expected == leg_publish_error(platform, leg, result, None)
    assert len(feed.network.posts) == 1


@pytest.mark.parametrize("platform, answer", [
    ("x", _x_refusal("You already posted this. Duplicate content.", "Your media IDs are invalid.")),
    ("x", (403, {"title": "Forbidden", "detail": "You are not allowed to create a Tweet with duplicate content."})),
    ("linkedin", (400, {"message": "Content is a duplicate of urn:li:share:7", "code": "INVALID_URN_ID"})),
])
async def test_a_duplicate_wins_over_the_image(feed, platform, answer):
    feed.network.answers = [answer]
    result = await feed.publish(platform)
    assert feed.network.posts == []
    assert "already has a post with this text" in leg_publish_error(platform, None, result, None)


@pytest.mark.parametrize("text", ["My photo, no duplicate image", 'A "photo" [of my image] and a duplicate'])
@pytest.mark.parametrize("platform, answer", [
    ("x", lambda text: _x_refusal(f"The `text` field value [{text}] is not valid", detail=f"{INVALID} {text}")),
    ("x", lambda text: _x_refusal("Not valid.", value=text, parameters={"text": [text]})),
    ("linkedin", lambda text: (422, {"message": f'ERROR :: /commentary :: "{text}" is not valid'})),
])
async def test_the_words_of_the_post_are_not_the_platforms(feed, platform, answer, text):
    """A person writes about a photo. The platform refuses the text, and repeats it."""
    await feed.set_campaign(x_post=text, linkedin_post=text)
    feed.network.answers = [answer(text)]
    result = await feed.publish(platform)
    assert "success" not in result and result != UNKNOWN and feed.network.posts == []


@pytest.mark.parametrize("answer, card", [
    (400, "did not accept the post"), ((403, "Not permitted"), "did not allow this post"),
    ("refused as a page", "did not allow this post"),
    ((403, "Tweet with duplicate content and image"), "already has a post with this text"),
    ((422, "Content is a duplicate of urn:li:share:7"), "already has a post with this text"),
])
@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_a_refusal_of_the_post_itself_sends_nothing_else(feed, platform, answer, card):
    feed.network.answers = [answer]
    result = await feed.publish(platform)
    assert feed.network.posts == [] and await feed.legs() == []
    shown = leg_publish_error(platform, None, result, None)
    assert card in shown and "returned" not in shown


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_duplicate_after_an_unknown_result_is_no_failure(feed, platform):
    """The first post is live. Whatever happens in between, nobody is told to send it again."""
    feed.network.answers = ["lost"]
    assert await feed.publish(platform) == UNKNOWN
    feed.network.answers = [429]
    assert await feed.post_again(platform) not in (UNKNOWN, "success")
    (leg,) = await feed.legs()
    assert leg.status.value == "failed" and "publish_attempt" not in leg.meta
    assert "limiting posts" in leg_publish_error(platform, leg, None, None)

    feed.network.answers = [(403, "This is a duplicate")]
    assert await feed.publish(platform, retry=True) == UNKNOWN
    (leg,) = await feed.legs()
    shown = leg_publish_error(platform, leg, UNKNOWN, None)
    assert "already has this post" in shown and "It is live" in shown and "publish_attempt" in leg.meta
    assert await feed.publish(platform, retry=True) == UNKNOWN
    assert len(feed.network.posts) == 1


@pytest.mark.parametrize("failure", ["upload", "refusal"])
@pytest.mark.parametrize("platform, path", [("x", "/2/media/upload"), ("linkedin", "/rest/images")])
async def test_posting_again_never_leaves_the_image_out(feed, platform, path, failure):
    feed.network.answers = ["lost"]
    assert await feed.publish(platform) == UNKNOWN
    if failure == "upload":
        feed.network.broken = {path: {"status": 400}}
    else:
        feed.network.answers = [(400, "The image is not allowed")]
    result = await feed.post_again(platform)
    assert "did not take the image" in result
    assert len(feed.network.posts) == 1
    (leg,) = await feed.legs()
    assert leg_publish_error(platform, leg, result, None) == result
    # A normal retry knows it too, and the post that goes out has its image.
    if failure == "refusal":
        feed.network.answers = [(400, "The image is not allowed")]
    assert await feed.publish(platform, retry=True) == result
    feed.network.broken = {}
    assert await feed.publish(platform, retry=True) == "success"
    assert len(feed.network.posts) == 2 and _is_with_image(feed.network.posts[1])
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("answer", [400, 403, "refused as a page"])
@pytest.mark.parametrize("platform", ["instagram", "facebook_page", "threads"])
async def test_the_meta_platforms_have_no_post_without_the_image(feed, platform, answer):
    feed.network.answers = [answer]
    result = await feed.publish(platform)
    assert result != UNKNOWN and "success" not in result
    assert feed.network.posts == [] and await feed.legs() == []


@pytest.mark.parametrize("failure", [{"error": httpx.ReadTimeout("slow")}, {"status": 503}, {"status": 400}])
@pytest.mark.parametrize("platform, path", [("x", "/2/media/upload"), ("linkedin", "/rest/images")])
async def test_a_failed_upload_leaves_the_text(feed, platform, path, failure):
    feed.network.broken = {path: failure}
    assert await feed.publish(platform) == ("success_text_only" if platform == "x" else "success")
    assert len(feed.network.posts) == 1 and not _is_with_image(feed.network.posts[0])


@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_the_text_after_a_refused_image_can_be_unknown(feed, platform):
    feed.network.answers = [(422, "The image is not allowed"), "lost"]
    assert await feed.publish(platform) == UNKNOWN
    assert await feed.publish(platform, retry=True) == UNKNOWN
    assert len(feed.network.posts) == 1


@pytest.mark.parametrize("failure", [
    {"error": httpx.ReadTimeout("slow")}, {"status": 500}, {"status": 200, "json": {"status": "ERROR", "status_code": "ERROR"}},
])
@pytest.mark.parametrize("platform, path, method", [
    ("instagram", "/ig/media", ["POST"]), ("instagram", "/made-1", ["GET"]),
    ("threads", "/th/threads", ["POST"]), ("threads", "/made-1", ["GET"]), ("linkedin", "/v2/me", ["GET"]),
])
async def test_an_error_before_the_public_request_is_an_ordinary_failure(feed, platform, path, method, failure):
    if platform == "linkedin":
        await feed.set_campaign(image_url=None)
    # ``/ig/media`` is also the start of ``/ig/media_publish``, which is never reached here.
    feed.network.broken = {path: {**failure, "method": method}}
    result = await feed.publish(platform)
    assert result != UNKNOWN and "success" not in result
    assert feed.network.posts == [] and await feed.legs() == []
    feed.network.broken = {}
    assert await feed.publish(platform, retry=True) == "success"
    assert len(feed.network.posts) == 1


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_kill_after_the_platform_took_the_post(feed, platform):
    await feed.killed(platform)
    (leg,) = await feed.legs()
    assert leg.status.value == "pending" and leg.meta["publish_attempt"]
    # Nobody else starts while the claim holds, and then nobody posts it again.
    assert await feed.publish(platform) == RUNNING
    await feed.change_leg(meta={**leg.meta, "publish_claim": {**leg.meta["publish_claim"], "expires_at": 1}})
    (leg,) = await feed.legs()
    recovered = interrupted_results({}, [leg], [platform], job_started_at=None, never_started=False, now_epoch=2.0)
    assert recovered == {platform: UNKNOWN}
    # Also when the job knows its start: the attempt says that the request began.
    recovered = interrupted_results(
        {}, [leg], [platform], job_started_at=datetime(1969, 12, 31), never_started=False, now_epoch=2.0)
    assert recovered == {platform: UNKNOWN}
    # The card has its alert, which offers "Post again anyway".
    shown = leg_publish_error(platform, leg, UNKNOWN, None)
    assert "Post again anyway" in shown and "sent this post" in shown and "did not get an answer" in shown
    assert leg_publish_error(platform, leg, "retrying", None) is None
    for retry in (True, False):
        assert await feed.publish(platform, retry=retry) == UNKNOWN
    assert len(feed.network.posts) == 1
    assert await feed.post_again(platform) == "success"
    assert len(feed.network.posts) == 2


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_kill_right_before_the_public_request_is_an_ordinary_failure(feed, platform):
    """The claim of this run and no attempt: the request never began, so a plain Retry sends the post once."""
    started = utcnow()
    with (
        patch("app.services.publishing.set_publish_attempt", AsyncMock(side_effect=Killed)),
        patch("app.services.publishing._release_claim_quietly", AsyncMock()),
        pytest.raises(Killed),
    ):
        await feed.publish(platform)
    (leg,) = await feed.legs()
    assert leg.status.value == "pending" and "publish_attempt" not in leg.meta and feed.network.posts == []

    def judged(started_at, now):
        return interrupted_results(
            {}, [leg], [platform], job_started_at=started_at, never_started=False, now_epoch=now)

    assert judged(started, time.time()) is None  # the claim still holds
    assert judged(started, time.time() + 3600) == {platform: "interrupted"}
    # A run that began after that claim ended did not make it, so the claim says nothing about its request.
    assert judged(started + timedelta(hours=2), time.time() + 10800) == {platform: UNKNOWN}
    shown = leg_publish_error(platform, leg, "interrupted", None)
    assert "Retry" in shown and "Post again anyway" not in shown

    await feed.change_leg(meta={**leg.meta, "publish_claim": {**leg.meta["publish_claim"], "expires_at": 1}})
    assert await feed.publish(platform, retry=True) == "success"
    assert len(feed.network.posts) == 1
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_two_runs_at_once_post_once(feed, platform):
    feed.network.go_on.clear()
    first = asyncio.create_task(feed.publish(platform))
    await asyncio.wait_for(feed.network.waiting.wait(), 20)
    try:
        # The attempt is in the database before the platform has answered.
        (leg,) = await feed.legs()
        assert leg.meta["publish_attempt"] and leg.meta["publish_claim"]
        async with feed.pg.sessions() as s:
            campaign = await publishing.get_campaign(s, feed.pg.campaign_id)
            send = AsyncMock()
            assert await publishing._publish_feed(s, campaign, platform, send) == RUNNING
            send.assert_not_awaited()
    finally:
        feed.network.go_on.set()
    assert await first == "success"
    assert len(feed.network.posts) == 1
    await _assert_nothing_recorded(feed, platform)


@pytest.mark.parametrize("platform", STORED)
async def test_a_post_that_cannot_be_stored_is_still_a_success(feed, platform):
    """A failed write empties the Campaign in the session: the next platform needs it all the same."""
    other = "x"
    with patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=RuntimeError("full"))):
        results = await feed.publish(platform, other)
    assert results == {platform: "success", other: "success"}
    assert len(feed.network.posts) == 2 and await feed.legs() == []


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_nothing_is_sent_when_the_attempt_cannot_be_recorded(feed, platform):
    with patch("app.services.publishing.set_publish_attempt", AsyncMock(side_effect=RuntimeError("full"))):
        result = await feed.publish(platform)
    assert result != UNKNOWN and "success" not in result
    assert feed.network.posts == [] and await feed.legs() == []


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_record_that_cannot_be_dropped_sends_nothing_again(feed, platform):
    """The post is out, so it is a success. ``published_posts`` says so later; for X only the person can."""
    with patch("app.services.publishing.close_feed_publish", AsyncMock(side_effect=RuntimeError("full"))):
        assert await feed.publish(platform) == "success"
    assert await feed.publish(platform, retry=True) == ("already_published" if platform in STORED else UNKNOWN)
    assert len(feed.network.posts) == 1


@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_the_row_is_not_locked_while_the_image_is_uploaded(feed, platform):
    async def upload(*_a, **_k):
        async with feed.pg.sessions() as s:
            await s.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
            await repo.list_campaign_posts_for_campaign(s, feed.pg.campaign_id, for_update=True)
        return "urn:li:image:1"

    name = "twitter_integration.upload_media" if platform == "x" else "linkedin_integration.upload_image"
    with patch(f"app.services.publishing.{name}", upload):
        assert await feed.publish(platform) == "success"
    assert _is_with_image(feed.network.posts[0])


async def test_a_post_row_with_files_is_kept(feed):
    """A Post that was a Carousel before keeps the files the customer chose."""
    files = [str(uuid.uuid4())]
    await feed.pg.add_leg(platform="instagram", post_format="feed", media_refs=files)
    feed.network.answers = ["lost", 400]
    assert await feed.publish("instagram") == UNKNOWN
    assert await feed.post_again("instagram") != UNKNOWN
    (leg,) = await feed.legs()
    assert (leg.media_refs, leg.status.value) == (files, "failed")
    assert set(leg.meta) == {"publish_failure", "publish_sent_before"}
    feed.network.broken = {"/ig/media": {"status": 400}}
    await feed.change_leg(status="pending", meta={})
    assert await feed.publish("instagram") != UNKNOWN
    (leg,) = await feed.legs()
    assert (leg.media_refs, leg.status.value, leg.meta) == (files, "pending", {})


async def test_a_published_post_stays_published(feed):
    assert await feed.publish("linkedin") == "success"
    (before,) = await feed.legs()
    for retry in (True, False):
        assert await feed.publish("linkedin", retry=retry) == "already_published"
    assert len(feed.network.posts) == 1
    # Without that record it can be sent once more. Losing that answer does not undo the first post.
    async with feed.pg.sessions() as s:
        await s.execute(sa.delete(PublishedPost).where(PublishedPost.campaign_id == feed.pg.campaign_id))
        await s.commit()
    feed.network.answers = ["lost"]
    assert await feed.publish("linkedin", retry=True) == UNKNOWN
    (leg,) = await feed.legs()
    assert leg.status.value == "published" and leg.platform_post_id == before.platform_post_id
    assert await feed.publish("linkedin", retry=True) == UNKNOWN
    assert len(feed.network.posts) == 2


async def test_one_unknown_post_does_not_stop_the_others(feed):
    feed.network.answers = ["lost"]
    results = await feed.publish(*EVERY_PLATFORM)
    assert sorted(results.values()) == [UNKNOWN] + ["success"] * 4
    assert len(feed.network.posts) == 5


async def _broken_statement(db, **_):
    await repo._execute_and_commit(db, sa.text("select 1/0"))


async def _broken_transaction(db, **_):
    await db.execute(sa.text("select 1/0"))  # Nobody rolls this back.


@pytest.mark.parametrize("broken", [_broken_statement, _broken_transaction])
@pytest.mark.parametrize("which", [
    "open_feed_publish", "acquire_publish_claim", "set_publish_attempt", "_reject_unpublishable_format",
])
async def test_a_database_error_stops_only_its_own_platform(feed, which, broken):
    real, calls = getattr(publishing, which), []

    async def second_fails(*args, **kwargs):
        platform = kwargs.get("platform") or args[2]
        if platform not in calls:
            calls.append(platform)
        if calls.index(platform) == 1:
            await broken(args[0])
        return await real(*args, **kwargs)

    with patch.object(publishing, which, second_fails):
        results = await feed.publish(*EVERY_PLATFORM)
    failed = results.pop(calls[1])
    assert set(results.values()) == {"success"} and len(results) == len(feed.network.posts) == 4
    assert failed == "Unexpected error: DBAPIError" or failed.startswith("Unexpected error: ") and "select" not in failed
    shown = leg_publish_error(calls[1], None, failed, None)
    assert "unexpected error" in shown and "select" not in shown
    assert calls[1] not in {leg.platform for leg in await feed.legs()}
    assert await feed.publish(calls[1], retry=True) == "success"


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_retry_with_a_database_error_can_be_tried_again(feed, platform):
    with patch.object(publishing, "open_feed_publish", _broken_transaction):
        failed = await feed.publish(platform, retry=True)
    assert failed.startswith("Unexpected error: ") and "select" not in failed
    assert await feed.publish(platform, retry=True) == "success"


async def test_a_post_that_cannot_be_stored_does_not_stop_the_next(feed):
    """The rollback empties the Campaign and the connections, which are real rows here."""
    with patch.object(publishing, "upsert_campaign_post", AsyncMock(side_effect=RuntimeError("full"))):
        assert set((await feed.publish(*EVERY_PLATFORM)).values()) == {"success"}
    assert len(feed.network.posts) == 5


@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_the_card_has_its_reason_when_the_unknown_result_cannot_be_stored(feed, platform):
    feed.network.answers = ["lost"]
    with patch.object(publishing, "set_publish_failure", _broken_transaction):
        assert await feed.publish(platform) == UNKNOWN
    (leg,) = await feed.legs()
    assert "publish_attempt" in leg.meta and "It is live" in leg_publish_error(platform, leg, UNKNOWN, None)
    assert await feed.publish(platform, retry=True) == UNKNOWN and len(feed.network.posts) == 1


# ── A person saw the post ────────────────────────────────────────────────────


async def _confirm(feed, platform):
    async with feed.pg.sessions() as s:
        return await confirm_live(s, await s.get(Campaign, feed.pg.campaign_id), platform)


async def _with_job(feed, platform, **values):
    async with feed.pg.sessions() as s:
        s.add(Job(campaign_id=feed.pg.campaign_id, job_type="publish", status="failed", completed_at=utcnow(),
                  error_details=json.dumps({platform: UNKNOWN}), **values))
        await s.commit()
    await feed.set_campaign(status="failed")


@pytest.fixture
async def with_jobs(feed):
    yield feed
    async with feed.pg.sessions() as s:
        await s.execute(sa.delete(Job).where(Job.campaign_id == feed.pg.campaign_id))
        await s.commit()


@pytest.mark.parametrize("kept_row", [True, False])
@pytest.mark.parametrize("platform", EVERY_PLATFORM)
async def test_a_confirmed_post_is_never_sent_again(with_jobs, platform, kept_row):
    feed = with_jobs
    feed.network.answers = ["lost"]
    assert await feed.publish(platform) == UNKNOWN
    await _with_job(feed, platform)
    assert await _confirm(feed, platform) == "published"
    if not kept_row:  # The note on the job is enough.
        async with feed.pg.sessions() as s:
            await s.execute(sa.delete(CampaignPost).where(CampaignPost.campaign_id == feed.pg.campaign_id))
            await s.commit()
    # A schedule that still waited, and a retry.
    for retry in (False, True):
        assert await feed.publish(platform, retry=retry) == "already_published"
    assert len(feed.network.posts) == 1


async def test_two_confirmations_at_once(with_jobs):
    feed = with_jobs
    feed.network.answers = ["lost"]
    await feed.publish("linkedin")
    await _with_job(feed, "linkedin")
    assert await asyncio.gather(_confirm(feed, "linkedin"), _confirm(feed, "linkedin")) == ["published"] * 2
    (leg,) = await feed.legs()
    assert leg.status.value == "published" and set(leg.meta) == {"confirmed_live"}


@pytest.mark.parametrize("first", ["recovery", "person"])
async def test_a_confirmation_and_the_recovery_after_a_restart_at_once(with_jobs, first):
    """Both lock the Campaign before its jobs, so the second one waits and neither is stopped."""
    feed = with_jobs
    await _with_job(feed, "x")
    async with feed.pg.sessions() as s:
        s.add(Job(campaign_id=feed.pg.campaign_id, job_type="publish", status="in_progress",
                  created_at=utcnow() + timedelta(seconds=1), started_at=utcnow() - timedelta(minutes=10),
                  result={"targets": ["threads"]}))
        await s.commit()
    holds, go_on = asyncio.Event(), asyncio.Event()
    module = continuation if first == "recovery" else confirm_service
    real = module.list_campaign_posts_for_campaign

    async def slow(db, campaign_id, **kwargs):
        if campaign_id == feed.pg.campaign_id:
            holds.set()  # It has its locks.
            await go_on.wait()
        return await real(db, campaign_id, **kwargs)

    async def recover():
        async with feed.pg.sessions() as s:
            return await continuation._close_interrupted_jobs(s, time.time(), SimpleNamespace(get_job=lambda _: None))

    async def confirm():
        try:
            return await _confirm(feed, "x")
        except PublishRunsError:
            return "runs"

    order = (recover, confirm) if first == "recovery" else (confirm, recover)
    with patch.object(module, "list_campaign_posts_for_campaign", slow):
        started = asyncio.create_task(order[0]())
        await holds.wait()
        waiting = asyncio.create_task(order[1]())
        await asyncio.sleep(0.5)
        assert not waiting.done()
        go_on.set()
        done = dict(zip(order, await asyncio.wait_for(asyncio.gather(started, waiting), 20)))
    assert done[recover] >= 1  # other tests can leave a job behind
    async with feed.pg.sessions() as s:
        jobs = (await s.execute(sa.select(Job).where(Job.campaign_id == feed.pg.campaign_id).order_by(Job.created_at))).scalars().all()
        campaign = await s.get(Campaign, feed.pg.campaign_id)
    # While the cut off job was still open, nothing can be confirmed.
    confirmed = first == "recovery"
    assert done[confirm] == ("partially_published" if confirmed else "runs")
    assert json.loads(jobs[0].error_details) == {"x": "success" if confirmed else UNKNOWN}
    assert json.loads(jobs[1].error_details) == {"threads": UNKNOWN}
    assert campaign.status == ("partially_published" if confirmed else "failed")


async def test_nothing_is_confirmed_while_the_post_is_sent(with_jobs):
    feed = with_jobs
    await _with_job(feed, "linkedin")
    feed.network.go_on.clear()
    run = asyncio.create_task(feed.publish("linkedin", retry=True))
    await asyncio.wait_for(feed.network.waiting.wait(), 20)
    with pytest.raises(PublishRunsError):
        await _confirm(feed, "linkedin")
    feed.network.go_on.set()
    assert await run == "success"
