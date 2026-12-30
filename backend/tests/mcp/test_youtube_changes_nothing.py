"""A connected YouTube channel changes nothing about Campaigns until posts can go there (32-4),
and its routes over HTTP. The rules of connecting are in tests/db/test_youtube_connection.py."""
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.config import settings
from app.core.security import encrypt_credential
from app.db.repositories.models import utcnow
from app.db.repositories.platform_connections import get_connection
from app.services import publishing, youtube_connection
from app.services.post_formats import NOT_PUBLISHED_YET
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
@pytest.mark.parametrize("named", [None, [], ["youtube"], ["x", "youtube"]])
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
    assert "youtube" not in seen[1][0] and seen[1][2].get("youtube") != "success"


async def test_a_retry_sends_nothing_to_youtube(world, posts):
    page = await _page(world, "youtube")
    async with world.sessions() as s:
        result = await publishing.dispatch_publish_for_platform(s, page.campaign_id, "youtube")
    assert result == {"youtube": publishing.not_connected_message("youtube")}


SOON = (utcnow() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:00Z")
_CAMPAIGN = "/campaigns/{campaign}"


@pytest.mark.parametrize("others", [("x", "linkedin"), ()])
@pytest.mark.parametrize("method, path, body", [
    ("GET", _CAMPAIGN, {}),
    ("GET", _CAMPAIGN + "/post-formats", {}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"scheduled_at": SOON}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"scheduled_at": SOON, "platforms": ["youtube"]}),
    ("POST", _CAMPAIGN + "/publish/schedule", {"runs": [{"scheduled_at": SOON, "platforms": ["youtube"]}]}),
    ("POST", _CAMPAIGN + "/publish", {"platforms": ["youtube"]}),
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


def _without_times(part):
    if isinstance(part, dict):
        return {k: _without_times(v) for k, v in part.items() if k not in ("created_at", "updated_at", "job_id", "id")}
    return [_without_times(v) for v in part] if isinstance(part, list) else part


async def test_an_agent_does_not_hear_of_youtube(world):
    user_id = await world.user()
    client_id = await world.client(user_id, "x", "youtube")
    client = (await world.call("get_client", await world.token(user_id), client_id=client_id)).data
    assert "youtube" not in json.dumps(client)
    campaign_id = await world.campaign(client_id, status="approved")
    error = (await world.call(
        "publish_campaign", await world.token(user_id), campaign_id=campaign_id, platforms=["youtube"]
    )).payload
    assert "error" in error


async def test_the_list_filter_does_not_know_youtube(world):
    page = await _page(world, "youtube")
    status, _ = await page.ask("GET", f"/campaigns?client_id={page.client_id}&platform=youtube")
    assert status in (400, 422)


def test_only_youtube_waits():
    """32-5 takes it out. Until then nobody else may be in here."""
    assert NOT_PUBLISHED_YET == {"youtube"}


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
