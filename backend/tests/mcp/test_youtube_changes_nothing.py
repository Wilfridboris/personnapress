"""A connected YouTube channel changes nothing about a Campaign that has no Short (32-4, 32-5),
and its routes over HTTP. The rules of connecting are in tests/db/test_youtube_connection.py."""
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.config import settings
from app.core.security import encrypt_credential
from app.db.repositories.models import CampaignPost, PostFormat, utcnow
from app.db.repositories.platform_connections import get_connection
from app.services import publishing, youtube_connection
from tests.mcp.real_app import router

CALLBACK = {"code": "x", "code_verifier": "v" * 43}


class Page:
    """The web app of one person, for a Client with these connections and an approved Campaign."""

    def __init__(self, world, headers, client_id, campaign_id):
        self.world, self.headers, self.client_id, self.campaign_id = world, headers, client_id, campaign_id

    async def ask(self, method, path, **json_body):
        reply = await self.world.http.request(
            method, f"/api/v1{path}", headers=self.headers, **({"json": json_body} if json_body else {})
        )
        body = reply.json() if reply.content else None
        # The ids and the moment of the answer differ from one Campaign to the next.
        text = json.dumps(body)
        for value in (self.client_id, self.campaign_id):
            text = text.replace(str(value), "ID")
        return reply.status_code, json.loads(text)


async def _page(world, *platforms):
    user_id = await world.user()
    client_id = await world.client(user_id, *platforms)
    campaign_id = await world.campaign(client_id, status="approved")
    return Page(world, await world.session(user_id), client_id, campaign_id)


@pytest.fixture
def posts(world, monkeypatch):
    """Every publisher answers success. ``posts`` lists where something was sent."""
    sent = []

    def to(platform):
        async def post(*_args, **_kwargs):
            sent.append(platform)
            return "success"
        return post

    monkeypatch.setattr(publishing, "_publish_x_feed", to("x"))
    monkeypatch.setattr(publishing, "_publish_linkedin_feed", to("linkedin"))
    monkeypatch.setattr(publishing, "_refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, *_: creds))
    monkeypatch.setattr(publishing, "decrypt_credential", lambda _: "{}")
    return sent


@pytest.mark.parametrize("others", [("x", "linkedin"), ()])
@pytest.mark.parametrize("named", [None, [], ["x"], ["x", "linkedin"]])
async def test_a_publish_is_the_same_with_and_without_youtube(world, posts, others, named):
    seen = []
    for platforms in (others, (*others, "youtube")):
        page = await _page(world, *platforms)
        posts.clear()
        async with world.sessions() as s:
            campaign = await publishing.get_campaign(s, page.campaign_id)
            targets = await publishing.resolve_publish_targets(s, campaign, named)
            missing = await publishing.results_without_connection(s, campaign, named)
            results = await publishing.dispatch_publish(s, page.campaign_id, uuid.uuid4(), named)
        seen.append((targets, missing, results, sorted(posts)))
    assert seen[0] == seen[1]
    assert "youtube" not in seen[1][0] and "youtube" not in seen[1][2]


async def test_youtube_named_without_a_short_sends_nothing_there(world, posts):
    page = await _page(world, "x", "youtube")
    async with world.sessions() as s:
        results = await publishing.dispatch_publish(s, page.campaign_id, uuid.uuid4(), ["x", "youtube"])
        retried = await publishing.dispatch_publish_for_platform(s, page.campaign_id, "youtube")
    assert (results, posts) == ({"x": "success", "youtube": "skipped"}, ["x"])
    assert retried == {"youtube": "skipped"}
    for path, body in (
        ("/publish", {"platforms": ["youtube"]}),
        ("/publish/schedule", {"scheduled_at": SOON, "platforms": ["youtube"]}),
        ("/publish/schedule", {"runs": [{"scheduled_at": SOON, "platforms": ["youtube"]}]}),
    ):
        status, answer = await page.ask("POST", _CAMPAIGN.format(campaign=page.campaign_id) + path, **body)
        error = answer["detail"]["error"]
        assert (status, error["code"]) == (422, "FORMAT_VALIDATION_FAILED"), answer
        [violation] = error["violations"]
        # The channel of this Client cannot be read either, so everything that is missing is named.
        assert (violation["platform"], violation["post_format"], violation["messages"]) == ("youtube", "short", [
            "Choose a video.", "Add a title.", "Say if this video is made for kids.", "Reconnect YouTube in Connections.",
        ])


async def test_a_channel_without_a_short_is_no_platform_that_is_left(world):
    """Taking the last other platform away leaves nothing to post, though YouTube is connected."""
    if not world.is_postgres:
        pytest.skip("Publishing needs Postgres")
    page = await _page(world, "x", "youtube")
    campaign = _CAMPAIGN.format(campaign=page.campaign_id)
    status, _ = await page.ask("POST", campaign + "/publish/schedule", scheduled_at=SOON, platforms=["x"])
    assert status == 200
    status, answer = await page.ask("PUT", campaign + "/post-formats/x/inclusion", included=False)
    assert (status, answer["detail"]["error"]["code"]) == (409, "SCHEDULE_NEEDS_PLATFORM")

    page = await _page(world, "x", "youtube")
    campaign = _CAMPAIGN.format(campaign=page.campaign_id)
    assert (await page.ask("PUT", campaign + "/post-formats/x/inclusion", included=False))[0] == 200
    await page.ask("POST", campaign + "/approve")
    status, answer = await page.ask("POST", campaign + "/publish", platforms=[])
    assert (status, answer["detail"]["error"]["code"]) == (422, "NO_PLATFORMS_INCLUDED")


SOON = (utcnow() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:00Z")
_CAMPAIGN = "/campaigns/{campaign}"


@pytest.mark.parametrize("others", [("x", "linkedin"), ()])
@pytest.mark.parametrize("method, path, body", [
    ("GET", _CAMPAIGN, {}),
    ("POST", _CAMPAIGN + "/approve", {}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"scheduled_at": SOON}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"scheduled_at": SOON, "platforms": ["x"]}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"runs": [{"scheduled_at": SOON, "platforms": ["x"]}]}),
    ("POST", _CAMPAIGN + "/publish", {"platforms": ["x"]}),
    ("GET", "/clients/{client}/dashboard", {}),
])
async def test_the_routes_answer_the_same_with_and_without_youtube(world, workers, others, method, path, body):
    seen = []
    for platforms in (others, (*others, "youtube")):
        page = await _page(world, *platforms)
        status, answer = await page.ask(
            method, path.format(campaign=page.campaign_id, client=page.client_id), **body
        )
        seen.append((status, _without_times(answer)))
    assert seen[0] == seen[1]
    assert seen[0][0] not in (404, 405)


async def test_the_posts_of_a_campaign_say_that_youtube_takes_no_part(world):
    """The one thing that is new: YouTube is listed, so that the page can offer to add it."""
    seen = []
    for platforms in (("x",), ("x", "youtube")):
        page = await _page(world, *platforms)
        _, answer = await page.ask("GET", _CAMPAIGN.format(campaign=page.campaign_id) + "/post-formats")
        seen.append(answer["posts"])
    [youtube] = [p for p in seen[1] if p["platform"] == "youtube"]
    assert [p for p in seen[1] if p is not youtube] == seen[0]
    assert (youtube["included"], youtube["post_format"], youtube["available_formats"]) == (False, "short", ["short"])


def _without_times(part):
    if isinstance(part, dict):
        return {k: _without_times(v) for k, v in part.items() if k not in ("created_at", "updated_at", "job_id", "id")}
    return [_without_times(v) for v in part] if isinstance(part, list) else part


async def test_an_agent_cannot_publish_to_youtube_without_a_short(world, workers):
    user_id = await world.user()
    client_id = await world.client(user_id, "x", "youtube")
    client = (await world.call("get_client", await world.token(user_id), client_id=client_id)).data
    assert [item["platform"] for item in client["connected_platforms"]] == ["x", "youtube"]
    campaign_id = await world.campaign(client_id, status="approved")
    token = await world.token(user_id)
    for platforms in (["youtube"], ["x", "youtube"]):
        error = (await world.call("publish_campaign", token, campaign_id=campaign_id, platforms=platforms)).error
        assert (error["code"], error["detail"]) == ("FORMAT_VALIDATION_FAILED", {"platforms": ["youtube"]})
        assert error["message"] == "This Campaign has no YouTube Short."
    assert not workers.publish.called
    # YouTube was the reason: without it the same call publishes.
    assert "error" not in (await world.call("publish_campaign", token, campaign_id=campaign_id, platforms=["x"])).payload
    assert workers.publish.called


async def test_a_schedule_for_every_platform_does_not_name_youtube(world):
    """Neither on the Dashboard nor in the filter of the list."""
    if not world.is_postgres:
        pytest.skip("The list asks Postgres")
    page = await _page(world, "x", "youtube")
    status, _ = await page.ask(
        "POST", _CAMPAIGN.format(campaign=page.campaign_id) + "/publish/schedule", scheduled_at=SOON
    )
    assert status == 200
    _, dashboard = await page.ask("GET", f"/clients/{page.client_id}/dashboard")
    assert [item["platforms"] for item in dashboard["going_out_next"]] == [["x"]]
    for platform, found in (("x", 1), ("youtube", 0)):
        _, listed = await page.ask("GET", f"/campaigns?client_id={page.client_id}&platform={platform}")
        assert len(listed["items"]) == found, platform


async def test_the_list_filter_finds_only_campaigns_with_a_short(world):
    if not world.is_postgres:
        pytest.skip("The list asks Postgres")
    page = await _page(world, "youtube")
    path = f"/campaigns?client_id={page.client_id}&platform=youtube"
    status, listed = await page.ask("GET", path)
    assert (status, listed["items"]) == (200, [])
    await world.add(CampaignPost(
        campaign_id=page.campaign_id, client_id=page.client_id, platform="youtube", post_format=PostFormat.short,
        content={"title": "T"},
    ))
    _, listed = await page.ask("GET", path)
    assert [item["id"] for item in listed["items"]] == ["ID"]


async def test_the_start_over_http(world, monkeypatch):
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_ID", "yt-client")
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", "yt-secret")
    page = await _page(world)
    path = f"/clients/{page.client_id}/connections/youtube/start"
    status, answer = await page.ask("POST", path, state="s" * 64, code_challenge="c" * 43)
    assert (status, list(answer)) == (200, ["authorize_url"])
    assert answer["authorize_url"].startswith("https://accounts.google.com/o/oauth2/v2/auth?client_id=yt-client&")
    assert "yt-secret" not in answer["authorize_url"]
    assert (await page.ask("POST", path, state="short", code_challenge="c" * 43))[0] == 422


async def test_the_answer_over_http(world):
    page = await _page(world, "youtube")
    async with world.sessions() as s:
        row = await get_connection(s, page.client_id, "youtube")
        row.encrypted_credentials = encrypt_credential(json.dumps({"channel_id": "UC1"}))
        s.add(row)
        await s.commit()
    path = f"/clients/{page.client_id}/connections/youtube/settings"
    assert await page.ask("PATCH", path, made_for_kids=False, channel_id="UC1") == (200, {"made_for_kids": False})
    status, answer = await page.ask("PATCH", path, made_for_kids=True, channel_id="UC2")
    assert (status, answer["detail"]["error"]["code"]) == (409, "YOUTUBE_CHANNEL_CHANGED")
    assert (await page.ask("PATCH", path, made_for_kids="no", channel_id="UC1"))[0] == 422
    _, listed = await page.ask("GET", f"/clients/{page.client_id}/connections")
    assert next(i for i in listed["items"] if i["platform"] == "youtube")["made_for_kids"] is False


async def test_the_callback_is_rate_limited_per_person(world, monkeypatch):
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", "")  # refused before Google is asked
    codes = []
    page = await _page(world)
    for _ in range(11):
        codes.append((await page.ask("POST", f"/clients/{page.client_id}/connections/youtube/callback", **CALLBACK))[0])
    assert codes == [400] * 10 + [429]


async def test_a_refusal_is_one_error_under_detail(world, monkeypatch):
    """The web app reads exactly this shape."""
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", "")
    page = await _page(world)
    assert (await page.ask("POST", f"/clients/{page.client_id}/connections/youtube/callback", **CALLBACK))[1] == {
        "detail": {"error": {
            "code": "YOUTUBE_NOT_AVAILABLE", "message": "Connecting YouTube is not available yet.", "detail": {},
        }}
    }


async def test_only_youtube_answers_a_disconnect_with_words(world, monkeypatch):
    monkeypatch.setattr(youtube_connection.youtube_auth, "revoke_token", AsyncMock(return_value=True))
    page = await _page(world, "x", "wordpress-com", "youtube")
    assert await page.ask("DELETE", f"/clients/{page.client_id}/connections/x") == (204, None)
    assert await page.ask("DELETE", f"/clients/{page.client_id}/connections/wordpress-com") == (204, None)
    # The stored credential cannot be read here, so Google could not be asked.
    assert await page.ask("DELETE", f"/clients/{page.client_id}/connections/youtube") == (200, {"google": "not_confirmed"})
    status, answer = await page.ask("DELETE", f"/clients/{page.client_id}/connections/youtube")
    assert (status, answer["detail"]["error"]["code"]) == (404, "NOT_FOUND")


async def test_the_callback_marks_its_request_private(world, monkeypatch):
    marked = Mock()
    monkeypatch.setattr(router("publishing"), "mark_private", marked)
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", "")
    page = await _page(world)
    await page.ask("POST", f"/clients/{page.client_id}/connections/youtube/callback", **CALLBACK)
    marked.assert_called_once()
