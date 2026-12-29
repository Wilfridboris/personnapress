"""A plain Post whose answer is lost is unknown, not failed, and not sent again (Story 36-8a).

Without a database: what counts as unknown, and what goes out in one run. What a
later run does is in ``tests/db/test_plain_post_postgres.py``.
"""
import json
import uuid
from copy import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost
from app.integrations import linkedin, meta, twitter
from app.integrations.public_request import nothing_public_yet
from app.routers.campaigns import leg_publish_error
from app.services import publishing
from app.services.publish_dispatch import is_outcome_unknown

UNKNOWN = publishing.PUBLISH_OUTCOME_UNKNOWN_RESULT
LOST = httpx.ReadTimeout("no answer")


def _answers(*answers):
    """Every client of httpx gets these answers, one after the other."""
    left = list(answers)

    def handle(request):
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise copy(answer)  # An error that was raised once keeps its mark.
        return answer

    return patch("httpx._client.AsyncHTTPTransport", lambda **_: httpx.MockTransport(handle))


async def _error_of(call, *answers):
    with _answers(*answers), patch("app.integrations.meta.asyncio.sleep", AsyncMock()), pytest.raises(Exception) as info:
        await call()
    return info.value


def _instagram():
    return meta.publish_instagram_feed_post("ig", "t", "https://cdn/i.jpg", "Hi")


def _threads():
    return meta.publish_threads_post("th", "t", "Hi")


MADE = httpx.Response(200, json={"id": "c1"})
READY = httpx.Response(200, json={"status_code": "FINISHED", "status": "FINISHED"})
FAILED = httpx.Response(200, json={"status_code": "ERROR", "status": "ERROR"})
DOWN = httpx.Response(503, text="<html>down</html>")


@pytest.mark.parametrize("call", [_instagram, _threads])
@pytest.mark.parametrize("before", [[LOST], [DOWN], [httpx.Response(200, json={})], [MADE, LOST], [MADE, DOWN], [MADE, FAILED]])
async def test_an_error_before_the_public_request_is_not_unknown(call, before):
    assert not is_outcome_unknown(await _error_of(call, *before))


@pytest.mark.parametrize("call", [_instagram, _threads])
@pytest.mark.parametrize("answer, unknown", [
    (LOST, True), (DOWN, True), (httpx.Response(200, text="[]"), True), (httpx.Response(200, text="oops"), True),
    (httpx.ConnectError("no route"), False), (httpx.Response(400, text="no"), False),
])
async def test_the_public_request_of_a_container(call, answer, unknown):
    assert is_outcome_unknown(await _error_of(call, MADE, READY, answer)) is unknown


ONE_REQUEST = {
    "x": lambda: twitter.create_tweet("t", "Hi"),
    "x image": lambda: twitter.create_tweet_with_media("t", "Hi", "m1"),
    "linkedin": lambda: linkedin.create_ugc_post("t", "", "Hi", org_id="7"),
    "linkedin image": lambda: linkedin.create_post_with_image("t", "", "Hi", "urn:li:image:1", org_id="7"),
    "facebook": lambda: meta.publish_facebook_page_post("fb", "t", "Hi"),
    "facebook image": lambda: meta.publish_facebook_page_post("fb", "t", "Hi", "https://cdn/i.jpg"),
}


@pytest.mark.parametrize("name", ONE_REQUEST)
@pytest.mark.parametrize("answer, unknown", [
    (LOST, True), (DOWN, True), (httpx.Response(408, text=""), True), (httpx.ConnectError("no route"), False),
    # A refusal is a refusal, also when it is a web page.
    (httpx.Response(403, text="<html>no</html>"), False), (httpx.Response(429, text=""), False),
])
async def test_the_one_request_of_a_post(name, answer, unknown):
    assert is_outcome_unknown(await _error_of(ONE_REQUEST[name], answer)) is unknown


@pytest.mark.parametrize("name", ["x", "x image"])
@pytest.mark.parametrize("body", ["[]", "null", "oops", "{}", '{"data": null}', '{"data": []}'])
async def test_a_tweet_without_a_readable_id_is_unknown(name, body):
    assert is_outcome_unknown(await _error_of(ONE_REQUEST[name], httpx.Response(201, text=body)))


async def test_the_author_of_a_linkedin_post_is_read_before_it():
    assert not is_outcome_unknown(await _error_of(lambda: linkedin.create_ugc_post("t", "", "Hi"), LOST))
    author = httpx.Response(200, json={"id": "me"})
    assert is_outcome_unknown(await _error_of(lambda: linkedin.create_ugc_post("t", "", "Hi"), author, LOST))


def test_an_answer_that_cannot_be_unpacked_is_unknown():
    assert is_outcome_unknown(httpx.DecodingError("bad gzip"))
    with pytest.raises(httpx.DecodingError) as info, nothing_public_yet():
        raise httpx.DecodingError("bad gzip")
    assert not is_outcome_unknown(info.value)


# One run of the dispatchers.

IMAGE_POST = {"x": "twitter_integration.create_tweet_with_media", "linkedin": "linkedin_integration.create_post_with_image"}
TEXT_POST = {"x": "twitter_integration.create_tweet", "linkedin": "linkedin_integration.create_ugc_post"}
UPLOAD = {"x": "twitter_integration.upload_media", "linkedin": "linkedin_integration.upload_image"}


async def _run(platform, *, retry, **mocks):
    campaign = SimpleNamespace(
        id=uuid.uuid4(), client_id=uuid.uuid4(), status="approved", excluded_platforms=[], blog_html="",
        x_post="Hi", linkedin_post="Hi", image_url="https://cdn/i.jpg",
    )
    creds = json.dumps({"access_token": "t", "target": "organization", "org_id": "7"})
    connection = SimpleNamespace(platform=platform, encrypted_credentials=creds)
    with patch.multiple(
        "app.services.publishing",
        get_campaign=AsyncMock(return_value=campaign), decrypt_credential=lambda value: value,
        get_connections_for_client=AsyncMock(return_value=[connection]),
        get_connection_for_platform=AsyncMock(return_value=connection),
        get_campaign_post=AsyncMock(return_value=None), _note_signed_out=AsyncMock(),
        _refresh_x_token_if_needed=AsyncMock(side_effect=lambda value, *_: value),
        fetch_media=AsyncMock(return_value=SimpleNamespace(data=b"i")),
    ), patch(f"app.services.publishing.{UPLOAD[platform]}", mocks.get("upload") or AsyncMock(return_value="m1")), \
            patch(f"app.services.publishing.{IMAGE_POST[platform]}", mocks["image"]), \
            patch(f"app.services.publishing.{TEXT_POST[platform]}", mocks["text"]):
        db = AsyncMock()
        if retry:
            return (await publishing.dispatch_publish_for_platform(db, campaign.id, platform))[platform]
        return (await publishing.dispatch_publish(db, campaign.id, uuid.uuid4(), [platform]))[platform]


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("platform", ["x", "linkedin"])
@pytest.mark.parametrize("error, unknown", [
    (LOST, True), (PlatformError("p", 502, "bad gateway"), True), (PlatformError("p", 408, "slow"), True),
    (httpx.ConnectError("no route"), False), (PlatformError("p", 401, "expired"), False),
    (PlatformError("p", 429, "slow down"), False),
])
async def test_no_text_post_unless_the_image_was_refused(platform, retry, error, unknown):
    text = AsyncMock(return_value="live")
    result = await _run(platform, retry=retry, image=AsyncMock(side_effect=error), text=text)
    text.assert_not_awaited()
    assert (result == UNKNOWN) is unknown and "success" not in result


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("platform", ["x", "linkedin"])
async def test_the_text_goes_out_when_the_image_does_not(platform, retry):
    done = "success_text_only" if platform == "x" else "success"
    for mocks in (
        {"image": AsyncMock(side_effect=PlatformError("p", 422, "bad image"))},
        {"image": AsyncMock(), "upload": AsyncMock(side_effect=LOST)},
    ):
        text = AsyncMock(return_value="live")
        assert await _run(platform, retry=retry, text=text, **mocks) == done
        text.assert_awaited_once()


# The card of the Post.

@pytest.mark.parametrize("post_format, meta, result, shown", [
    ("feed", {"publish_attempt": {"step": "feed_post"}}, UNKNOWN, True),
    ("feed", {}, UNKNOWN, True),
    ("reel", {"publish_attempt": {"step": "publish"}}, UNKNOWN, True),
    # Another format was chosen since: the page asks about the earlier post all the same, so it needs the reason.
    ("reel", {}, UNKNOWN, True),
    # The retry runs.
    ("feed", {"publish_attempt": {"step": "feed_post"}}, "retrying", False),
    ("feed", {}, "x returned 400: no", False),
])
def test_a_run_that_was_cut_off_shows_that_the_post_may_be_live(post_format, meta, result, shown):
    leg = CampaignPost(
        campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="instagram", post_format=post_format,
        status="pending", meta={**meta, "publish_failure": {"reason": "An older reason."}},
    )
    message = leg_publish_error("instagram", leg, result, None)
    assert ("Post again anyway" in message and "It is live" in message) if shown else message is None
    if shown:
        # It says that the post was sent only when a record of that is there.
        assert ("sent this post" in message) is ("publish_attempt" in meta)
        assert ("was interrupted while it published to Instagram" in message) is ("publish_attempt" not in meta)


@pytest.mark.parametrize("platform, said", [
    ("x", "was interrupted while it published to X"),
    # A blog keeps no record: its answer can have been lost as well.
    ("wordpress", "does not know if this article went out to WordPress"),
])
def test_a_platform_without_a_record_never_claims_that_it_was_sent(platform, said):
    message = leg_publish_error(platform, None, UNKNOWN, None)
    assert said in message and "sent this" not in message
    assert "It is live" in message and "Post again anyway" in message
