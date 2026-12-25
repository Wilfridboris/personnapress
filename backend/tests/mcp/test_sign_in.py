"""Sign-in for AI apps (Story 35-5): the flow, its rules and the states of the consent page."""
import asyncio
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata
from sqlalchemy import update

from app.core.config import settings
from app.core.security import create_password_reset_token
from app.db.repositories import oauth as store
from app.db.repositories.agent_tokens import hash_token
from app.db.repositories.models import OAuthApp, OAuthConnection, OAuthRequest, OAuthToken, User, utcnow
from app.integrations.google_identity import GoogleIdentity
from app.services import auth_service
from tests.mcp.conftest import ORIGIN
from tests.mcp.sign_in_world import (
    CALLBACK,
    AiApp,
    Browser,
    answer_of,
    code_of,
    connections,
    older,
    person,
    rows,
)


async def _works(world, token: str) -> bool:
    status = (await world.rpc("ping", token=token)).status
    assert status in (200, 401)
    return status == 200


async def _reset_password(world, user_id) -> None:
    async with world.sessions() as s:
        user = await s.get(User, user_id)
        link = create_password_reset_token(user.id, user.hashed_password)
        with patch.object(auth_service, "_issue_session", AsyncMock()):
            await auth_service.reset_password(link, "a-new-password", s)


# ── The whole flow, with the SDK's own client ────────────────────────────────


class _Kept(TokenStorage):
    tokens = client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client_info):
        self.client = client_info


@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic", None])
@pytest.mark.parametrize("level", ["draft", "full"])
async def test_the_sdks_client_finds_the_sign_in_from_the_server_address_alone(world, setup, level, method):
    """It is given nothing but the address of ``/mcp``."""
    user_id = await person(world)
    client_id = await world.client(user_id, "x")
    campaign_id = await world.campaign(client_id, status="approved")
    kept, opened = _Kept(), []

    async def open_browser(link):
        """The person opens the link, signs in, chooses a level and presses Allow."""
        opened.append(parse_qs(urlsplit(link).query))
        reply = await world.http.get(link)
        browser = Browser(world, None, await world.session(user_id))
        await browser.claim(parse_qs(urlsplit(reply.headers["location"]).query)["request"][0])
        browser.view = await browser.look()
        assert browser.view["redirect"] == {"kind": "computer", "host": "localhost:33418"}
        opened.append(answer_of(await browser.allow(level)))

    async def callback():
        return AuthorizationCodeResult(code=opened[-1]["code"], state=opened[-1]["state"])

    sign_in = OAuthClientProvider(
        f"{ORIGIN}/mcp",
        OAuthClientMetadata(
            client_name="SDK app", redirect_uris=["http://localhost:33418/callback"], token_endpoint_auth_method=method,
        ),
        kept, open_browser, callback,
    )
    transport = httpx2.ASGITransport(app=world.gate)
    async with httpx2.AsyncClient(transport=transport, auth=sign_in, base_url=ORIGIN) as http:
        async with streamable_http_client(f"{ORIGIN}/mcp", http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                listed = await session.call_tool("list_clients", {})
                assert json.loads(listed.content[0].text)["clients"][0]["id"] == str(client_id)
                refused = await session.call_tool("publish_campaign", {
                    "campaign_id": str(campaign_id), "platforms": ["x"],
                }) if level == "draft" else None
    # It asked for both levels, and was told the one the person chose.
    assert opened[0]["scope"] == ["draft full"] and opened[0]["resource"] == [settings.MCP_RESOURCE_URL]
    assert kept.tokens.scope == level and kept.tokens.expires_in == 3600
    if level == "draft":
        # A refusal by the tool. The app was not sent to sign in a second time.
        problem = json.loads(refused.content[0].text)["error"]
        assert refused.is_error and problem["code"] == "FULL_ACCESS_REQUIRED"
        assert "disconnects the app" in problem["message"] and "token" not in problem["message"]
        assert len(opened) == 2
    [made] = await connections(world, user_id)
    assert (made.name, made.scope, made.redirect_uri) == ("SDK app", level, "http://localhost:33418/callback")
    assert made.last_used_at is not None


async def test_a_connection_shows_in_the_list_and_disconnecting_ends_it(world):
    user_id, other = await person(world), await person(world)
    app = await AiApp.register(world, name="ChatGPT")
    tokens = await app.connect(user_id, "draft")
    assert await _works(world, tokens["access_token"])
    session, stranger = await world.session(user_id), await world.session(other)
    listed = await world.http.get("/api/v1/account/connected-apps", headers=session)
    [item] = listed.json()["items"]
    assert (item["name"], item["redirect"], item["scope"], item["expired"]) == (
        "ChatGPT", {"kind": "web", "host": "ai.example"}, "draft", False)
    assert item["created_at"] and item["last_used_at"]
    assert not {tokens["access_token"], tokens["refresh_token"], app.id} & set(listed.text.split('"'))

    # Somebody else sees none of it and cannot end it.
    assert (await world.http.get("/api/v1/account/connected-apps", headers=stranger)).json() == {"items": []}
    path = f"/api/v1/account/connected-apps/{item['id']}"
    assert (await world.http.delete(path, headers=stranger)).status_code == 404
    assert (await world.http.delete(path)).status_code == 401
    assert await _works(world, tokens["access_token"])

    for _ in range(2):
        assert (await world.http.delete(path, headers=session)).status_code == 204
    assert not await _works(world, tokens["access_token"])
    assert (await app.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await world.http.get("/api/v1/account/connected-apps", headers=session)).json() == {"items": []}


async def test_two_sign_ins_of_one_app_are_two_connections_with_their_own_level(world):
    """A second consent never raises the first connection."""
    user_id = await person(world)
    app = await AiApp.register(world)
    first = await app.connect(user_id, "draft")
    second = await app.connect(user_id, "full")
    assert sorted(c.scope for c in await connections(world, user_id)) == ["draft", "full"]
    assert (await app.refresh(first["refresh_token"], scope="full")).json()["scope"] == "draft"
    reply = await world.call("approve_campaign", first["access_token"], campaign_id=uuid.uuid4())
    assert reply.error["code"] == "FULL_ACCESS_REQUIRED"
    reply = await world.call("approve_campaign", second["access_token"], campaign_id=uuid.uuid4())
    assert reply.error["code"] == "CAMPAIGN_NOT_FOUND"


async def test_pasted_tokens_work_next_to_connected_apps(world):
    user_id = await person(world)
    pasted = await world.token(user_id, "draft")
    tokens = await (await AiApp.register(world)).connect(user_id)
    assert await _works(world, pasted) and await _works(world, tokens["access_token"])
    await store_call(world, store.end_user_connections, user_id)
    assert await _works(world, pasted) and not await _works(world, tokens["access_token"])


async def store_call(world, function, *args):
    async with world.sessions() as s:
        result = await function(s, *args)
        await s.commit()
        return result


# ── The consent page ─────────────────────────────────────────────────────────


async def test_the_page_shows_what_the_app_really_registered(world):
    user_id = await person(world, email=f"sarah-{uuid.uuid4().hex}@example.com")
    app = await AiApp.register(world, "http://127.0.0.1:1/cb", "com.example.app:/done", CALLBACK, name="Claude")
    seen = []
    for address in ("https://ai.example/callback", "http://127.0.0.1:61234/cb", "com.example.app:/done"):
        browser = await Browser.open(app, user_id, redirect_uri=address)
        seen.append(browser.view["redirect"])
        view = browser.view
        assert (view["state"], view["app_name"]) == ("ready", "Claude") and view["email"].startswith("sarah-")
        assert set(view) == {"state", "request_id", "expires_in", "app_name", "redirect", "email"}
        assert 590 <= view["expires_in"] <= 600
    assert seen == [
        {"kind": "web", "host": "ai.example"}, {"kind": "computer", "host": "127.0.0.1:61234"},
        {"kind": "app", "host": "com.example.app", "path": "done"},
    ]


async def test_cancel_tells_the_app_and_makes_nothing(world):
    user_id = await person(world)
    app = await AiApp.register(world, "https://ai.example/callback?tenant=a%20b")
    browser = await Browser.open(app, user_id)
    reply = await browser.cancel()
    assert reply.json()["redirect_to"].startswith("https://ai.example/callback?tenant=a%20b&error=access_denied&")
    assert answer_of(reply) == {"tenant": "a b", "error": "access_denied", "state": app.state}
    assert await connections(world, user_id) == []
    assert (await browser.look())["state"] == "expired"
    assert code_of(await browser.allow()) == "REQUEST_EXPIRED"
    assert code_of(await browser.cancel()) == "REQUEST_EXPIRED"


async def test_an_old_request_gives_no_access(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    browser = await Browser.open(app, user_id)
    unopened = (await app.authorize()).headers["location"].split("request=")[1]
    await older(world, OAuthRequest, timedelta(minutes=10, seconds=1), OAuthRequest.app_id == uuid.UUID(app.id))
    assert (await browser.look())["state"] == "expired"
    assert (await browser.allow()).status_code == 410 and (await browser.cancel()).status_code == 410
    assert (await Browser(world, None, {}).claim(unopened)).status_code == 410
    assert await connections(world, user_id) == []


async def test_a_request_is_answered_once(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    browser = await Browser.open(app, user_id)
    replies = await asyncio.gather(*(browser.allow() for _ in range(3))) if world.is_postgres else [
        await browser.allow() for _ in range(3)]
    assert sorted(r.status_code for r in replies) == [200, 410, 410]
    [won] = [r for r in replies if r.status_code == 200]
    assert (await browser.look())["state"] == "expired"
    assert (await app.exchange(answer_of(won)["code"])).status_code == 200
    # Opened again, the page can say what came of it.
    assert await browser.look() == {
        "state": "connected", "request_id": browser.view["request_id"], "expires_in": None, "app_name": None,
        "redirect": None, "email": None}
    # Until the access ends: then the page does not say it is there.
    [made] = await connections(world, user_id)
    await store_call(world, store.end_connection, made.id)
    assert (await browser.look())["state"] == "expired"


async def test_the_states_of_somebody_who_cannot_answer_yet(world):
    app = await AiApp.register(world, name="Claude")
    unverified = await person(world, verified=False)
    new = await world.user(onboarding_completed=False)
    for user_id, state in ((None, "signed_out"), (unverified, "verify_email"), (new, "finish_setup")):
        browser = await Browser.open(app, user_id)
        assert browser.view["state"] == state
        # Nothing about the app, and the address of the account only where the page says where the link went.
        assert browser.view["app_name"] is None and browser.view["redirect"] is None
        assert bool(browser.view["email"]) is (state == "verify_email")
        [asked] = await rows(world, OAuthRequest, OAuthRequest.browser_hash == hash_token(browser.key))
        reply = await browser.allow(request_id=str(asked.id), email="x@example.com")
        assert reply.status_code == (401 if user_id is None else 403)
        assert user_id is None or code_of(reply) == state.upper()
    assert await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(app.id), OAuthRequest.decided_at.is_not(None)) == []


async def test_a_blocked_plan_can_still_connect(world):
    """The app then meets the same limits as the person."""
    from app.db.repositories.models import Subscription

    user_id = await person(world)
    async with world.sessions() as s:
        await s.execute(update(Subscription).where(Subscription.user_id == user_id).values(status="trial_expired"))
        await s.commit()
    assert (await (await AiApp.register(world)).connect(user_id))["scope"] == "full"


async def test_twenty_connected_apps_are_the_most(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    tokens = await app.connect(user_id)
    [first] = await connections(world, user_id)
    async with world.sessions() as s:
        s.add_all([
            OAuthConnection(user_id=user_id, app_id=first.app_id, redirect_uri=CALLBACK, scope="draft")
            for _ in range(store.MAX_CONNECTED_APPS - 2)
        ])
        await s.commit()
    # Two people's worth of consent for the one place left: the second code comes to nothing.
    codes = [answer_of(await (await Browser.open(app, user_id)).allow())["code"] for _ in range(2)]
    waiting = await Browser.open(app, user_id)
    assert [(await app.exchange(code)).status_code for code in codes] == [200, 400]
    reply = await waiting.allow()
    assert reply.status_code == 409 and code_of(reply) == "APP_LIMIT_REACHED"
    assert "Disconnect one" in reply.json()["detail"]["error"]["message"]
    # The page stays, and works once there is room. Expired connections take none.
    await older(world, OAuthConnection, timedelta(days=91), OAuthConnection.id == first.id)
    await older(world, OAuthConnection, timedelta(days=91), OAuthConnection.id == first.id, column="last_used_at") \
        if (await connections(world, user_id))[0].last_used_at else None
    assert not await _works(world, tokens["access_token"])
    assert (await waiting.allow()).status_code == 200


async def test_two_apps_never_share_the_last_place(world):
    if not world.is_postgres:
        pytest.skip("SQLite has no row locks")
    app = await AiApp.register(world)
    for _ in range(4):
        user_id = await person(world)
        async with world.sessions() as s:
            s.add_all([
                OAuthConnection(user_id=user_id, app_id=uuid.UUID(app.id), redirect_uri=CALLBACK, scope="draft")
                for _ in range(store.MAX_CONNECTED_APPS - 1)
            ])
            await s.commit()
        codes = [answer_of(await (await Browser.open(app, user_id)).allow())["code"] for _ in range(3)]
        replies = await asyncio.gather(*(app.exchange(code) for code in codes))
        assert sorted(r.status_code for r in replies) == [200, 400, 400]


# ── Codes ────────────────────────────────────────────────────────────────────


async def _code(app, user_id, level="draft") -> str:
    return answer_of(await (await Browser.open(app, user_id)).allow(level))["code"]


async def test_a_code_used_twice_ends_the_access_it_made(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    kept = await app.connect(user_id)
    code = await _code(app, user_id)
    tokens = (await app.exchange(code)).json()
    assert await _works(world, tokens["access_token"])
    # The thief knows the code only: no verifier, another address.
    again = await app.exchange(code, code_verifier="x" * 43, redirect_uri="https://evil.example/")
    assert (again.status_code, again.json()["error"]) == (400, "invalid_grant")
    assert not await _works(world, tokens["access_token"])
    assert (await app.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert await _works(world, kept["access_token"])


async def test_two_uses_of_a_code_at_the_same_moment(world):
    if not world.is_postgres:
        pytest.skip("SQLite runs one after the other")
    user_id = await person(world)
    app = await AiApp.register(world)
    code = await _code(app, user_id)
    replies = await asyncio.gather(*(app.exchange(code) for _ in range(4)))
    assert sorted(r.status_code for r in replies) == [200, 400, 400, 400]
    [won] = [r.json() for r in replies if r.status_code == 200]
    assert not await _works(world, won["access_token"]) and len(await connections(world, user_id)) == 1


async def test_a_code_lives_one_minute(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    code = await _code(app, user_id)
    await older(world, OAuthRequest, timedelta(seconds=61), OAuthRequest.user_id == user_id, column="decided_at")
    assert (await app.exchange(code)).json()["error"] == "invalid_grant"
    async with world.sessions() as s:  # also when the clock runs out during the exchange
        [asked] = await rows(world, OAuthRequest, OAuthRequest.user_id == user_id)
        assert await store.exchange_code(s, asked) is None
        await s.rollback()
    assert await connections(world, user_id) == []


async def test_a_password_reset_ends_every_connection_and_every_waiting_code(world):
    user_id = await person(world, hashed_password=auth_service._hash_password("old-password"))
    other = await person(world)
    app = await AiApp.register(world)
    connected, kept = await app.connect(user_id), await app.connect(other)
    code = await _code(app, user_id, "full")
    old = await Browser.open(app, user_id)
    await _reset_password(world, user_id)
    assert not await _works(world, connected["access_token"]) and await _works(world, kept["access_token"])
    assert (await app.refresh(connected["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await app.exchange(code)).json()["error"] == "invalid_grant"
    assert len(await connections(world, user_id)) == 1
    # The browser session from before the reset cannot let an app in. A new sign-in can.
    assert (await old.look())["state"] == "sign_in_again"
    assert code_of(await old.allow("full")) == "SIGN_IN_AGAIN"
    old.session = await world.session(user_id)
    assert (await old.look())["state"] == "ready" and (await old.allow()).status_code == 200


@pytest.mark.parametrize("verified", [True, False])
async def test_google_ends_the_access_on_an_account_nobody_had_verified(world, monkeypatch, verified):
    """Whoever registered the address may not be its owner, who arrives here with Google."""
    user_id = await person(world, hashed_password=auth_service._hash_password("a-password"))
    app = await AiApp.register(world)
    connected, pasted = await app.connect(user_id), await world.token(user_id)
    async with world.sessions() as s:
        user = await s.get(User, user_id)
        user.verified = verified
        identity = GoogleIdentity(uuid.uuid4().hex, user.email, True)
        await s.commit()
    monkeypatch.setattr(auth_service, "verify_google_id_token", AsyncMock(return_value=identity))
    async with world.sessions() as s:
        await auth_service.auth_google("signed by Google", s)
        assert ((await s.get(User, user_id)).hashed_password is not None) is verified
    assert await _works(world, connected["access_token"]) is verified
    assert await _works(world, pasted) is verified


@pytest.mark.parametrize("step", ["allow", "exchange"])
async def test_a_reset_at_the_same_moment_is_never_missed(world, step):
    """Whoever locks the account first, no access is left after the reset."""
    if not world.is_postgres:
        pytest.skip("SQLite has no row locks")
    user_id = await person(world, hashed_password=auth_service._hash_password("old-password"))
    app = await AiApp.register(world)
    for _ in range(4):
        async with world.sessions() as s:
            await s.execute(update(User).where(User.id == user_id).values(
                hashed_password=auth_service._hash_password("old-password")))
            await s.commit()
        browser = await Browser.open(app, user_id)
        if step == "allow":
            answered, _ = await asyncio.gather(browser.allow("full"), _reset_password(world, user_id))
            reply = await app.exchange(answer_of(answered)["code"]) if answered.status_code == 200 else None
            assert reply is None or reply.status_code == 400
        else:
            code = answer_of(await browser.allow("full"))["code"]
            reply, _ = await asyncio.gather(app.exchange(code), _reset_password(world, user_id))
            assert reply.status_code == 400 or not await _works(world, reply.json()["access_token"])
    assert all(c.ended_at for c in await connections(world, user_id))


# ── Refresh ──────────────────────────────────────────────────────────────────


async def _replaced(world, token: str, ago: timedelta) -> None:
    await older(world, OAuthToken, ago, OAuthToken.token_hash == hash_token(token), column="replaced_at")


async def test_refresh_rotates_with_two_minutes_of_grace(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    first = await app.connect(user_id, "draft")
    # Whatever the app asks for, the answer states the level the person gave.
    second = (await app.refresh(first["refresh_token"], scope="draft full openid")).json()
    assert second["scope"] == "draft" and second["expires_in"] == 3600
    assert len({first["refresh_token"], second["refresh_token"], first["access_token"], second["access_token"]}) == 4
    await _replaced(world, first["refresh_token"], timedelta(seconds=110))
    again = (await app.refresh(first["refresh_token"])).json()
    # Using it once more does not make the two minutes longer.
    await _replaced(world, first["refresh_token"], timedelta(seconds=11))
    for tokens in (second, again):
        assert await _works(world, tokens["access_token"])
    reply = await app.refresh(first["refresh_token"])
    assert (reply.status_code, reply.json()["error"]) == (400, "invalid_grant")
    assert reply.headers["cache-control"] == "no-store"
    for tokens in (second, again):
        assert not await _works(world, tokens["access_token"])
        assert (await app.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"


async def test_two_refreshes_at_the_same_moment_both_work(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    tokens = await app.connect(user_id)
    replies = await asyncio.gather(*(app.refresh(tokens["refresh_token"]) for _ in range(2)))
    assert [r.status_code for r in replies] == [200, 200]
    for reply in replies:
        assert await _works(world, reply.json()["access_token"])
        assert (await app.refresh(reply.json()["refresh_token"])).status_code == 200


async def test_an_access_token_lives_one_hour(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    tokens = await app.connect(user_id)
    mine = OAuthToken.token_hash == hash_token(tokens["access_token"])
    await older(world, OAuthToken, timedelta(minutes=59), mine)
    assert await _works(world, tokens["access_token"])
    await older(world, OAuthToken, timedelta(minutes=1), mine)
    assert not await _works(world, tokens["access_token"])
    assert await _works(world, (await app.refresh(tokens["refresh_token"])).json()["access_token"])


async def test_a_connection_unused_for_90_days_expires(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    tokens = await app.connect(user_id)
    assert await _works(world, tokens["access_token"])
    [made] = await connections(world, user_id)
    for days, expired in ((89, False), (1, True)):
        for column in ("created_at", "last_used_at"):
            await older(world, OAuthConnection, timedelta(days=days), OAuthConnection.id == made.id, column=column)
        listed = await world.http.get("/api/v1/account/connected-apps", headers=await world.session(user_id))
        assert [item["expired"] for item in listed.json()["items"]] == [expired]
        reply = await app.refresh(tokens["refresh_token"])
        assert (reply.status_code == 400) is expired  # fetching tokens is no use of the connection
        tokens = tokens if expired else reply.json()
    assert not await _works(world, tokens["access_token"])


# ── Many people behind one address ───────────────────────────────────────────


async def test_ended_tokens_of_others_lock_nobody_out(world):
    """Every person of an AI vendor comes from the same few addresses."""
    app = await AiApp.register(world)
    ended = []
    for _ in range(5):
        user_id = await person(world)
        ended.append(await app.connect(user_id))
        await store_call(world, store.end_user_connections, user_id)
    for i in range(35):
        assert not await _works(world, ended[i % 5]["access_token"])
        assert (await app.refresh(ended[i % 5]["refresh_token"])).status_code == 400
    # A new person connects from there, and an old one still gets the 401 that sends the app to sign in.
    tokens = await app.connect(await person(world))
    assert await _works(world, tokens["access_token"]) and not await _works(world, ended[0]["access_token"])


async def test_unknown_tokens_still_count_but_not_against_tokens_just_issued(world):
    app = await AiApp.register(world)
    for i in range(30):
        assert (await world.rpc("ping", token="ppo_" + f"{i:043}")).status == 401
    assert (await world.rpc("ping", token="ppo_" + "x" * 43)).status == 429
    tokens = await app.connect(await person(world))
    assert await _works(world, tokens["access_token"])


async def test_an_ended_token_that_keeps_calling_is_slowed_down_alone(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    tokens, other = await app.connect(user_id), await app.connect(await person(world))
    await store_call(world, store.end_user_connections, user_id)
    seen = [(await world.rpc("ping", token=tokens["access_token"])).status for _ in range(32)]
    assert seen == [401] * 30 + [429] * 2
    assert await _works(world, other["access_token"])


# ── Clean-up ─────────────────────────────────────────────────────────────────


async def test_clean_up_removes_only_what_serves_no_purpose(world):
    user_id = await person(world)
    used, idle, new = [await AiApp.register(world, name=name) for name in ("used", "idle", "new")]
    tokens = await used.connect(user_id)
    fresh = (await used.refresh(tokens["refresh_token"])).json()
    gone = await used.connect(user_id)
    for app in (used, idle):
        await older(world, OAuthApp, timedelta(days=31), OAuthApp.id == uuid.UUID(app.id))
    by_hash = lambda token: OAuthToken.token_hash == hash_token(token)  # noqa: E731
    for token in (tokens["access_token"], fresh["access_token"], tokens["refresh_token"], fresh["refresh_token"]):
        await older(world, OAuthToken, timedelta(days=8), by_hash(token))
    connection_id = (await rows(world, OAuthToken, by_hash(gone["refresh_token"])))[0].connection_id
    async with world.sessions() as s:
        await s.execute(update(OAuthConnection).where(OAuthConnection.id == connection_id).values(
            ended_at=utcnow() - timedelta(days=31)))
        await s.commit()
    await older(world, OAuthRequest, timedelta(hours=25), OAuthRequest.app_id == uuid.UUID(used.id))
    waiting = await Browser.open(new, user_id)

    await store_call(world, store.clean_up)

    assert [c.id == connection_id for c in await connections(world, user_id)] == [False]
    left = {t.token_hash for t in await rows(world, OAuthToken)}
    assert not {hash_token(t) for t in (tokens["access_token"], gone["access_token"], gone["refresh_token"])} & left
    # The newest access token is still told "expired", and a second use of the replaced one is still noticed.
    assert {hash_token(t) for t in (fresh["access_token"], tokens["refresh_token"], fresh["refresh_token"])} <= left
    assert await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(used.id)) == []
    assert [bool(await rows(world, OAuthApp, OAuthApp.id == uuid.UUID(a.id))) for a in (used, idle, new)] == [
        True, True, True]
    assert (await waiting.look())["state"] == "ready"
    # What was kept still works.
    assert (await used.refresh(fresh["refresh_token"])).status_code == 200


async def test_a_flood_of_registrations_pushes_out_the_oldest_and_nobody_in_use(world, monkeypatch):
    if world.is_postgres:
        pytest.skip("Counts every app of the database")
    monkeypatch.setattr(store, "MAX_UNCONNECTED_APPS", 5)
    user_id = await person(world)
    connected, connecting = await AiApp.register(world), await AiApp.register(world)
    tokens = await connected.connect(user_id)
    browser = await Browser.open(connecting, user_id)
    others = [await AiApp.register(world) for _ in range(12)]
    left = {str(a.id) for a in await rows(world, OAuthApp)}
    assert len(left) <= 5 + 2 and others[0].id not in left and others[-1].id in left
    assert {connected.id, connecting.id} <= left
    assert await _works(world, tokens["access_token"])
    assert (await connecting.exchange(answer_of(await browser.allow())["code"])).status_code == 200


async def test_the_scheduled_clean_up_runs_and_a_failure_shows_no_values(world, monkeypatch, caplog):
    from app.workers import cleanup

    monkeypatch.setattr(cleanup, "async_session_factory", world.sessions)
    app = await AiApp.register(world)
    await app.authorize()
    await older(world, OAuthRequest, timedelta(days=2), OAuthRequest.app_id == uuid.UUID(app.id))
    await cleanup.oauth_cleanup()
    assert await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(app.id)) == []
    monkeypatch.setattr(cleanup.oauth, "clean_up", AsyncMock(side_effect=RuntimeError("SECRET VALUE")))
    await cleanup.oauth_cleanup()
    assert "RuntimeError" in caplog.text and "SECRET VALUE" not in caplog.text


def test_the_numbers_shown_on_the_ai_agents_page_are_ours():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[3] / "frontend" / "lib" / "aiAgents.ts").read_text(encoding="utf-8")
    shown = {name: int(value) for name, value in re.findall(r"export const (\w+) = (\d+);", text)}
    assert shown["MAX_CONNECTED_APPS"] == store.MAX_CONNECTED_APPS
    assert shown["CONNECTION_UNUSED_DAYS"] == store.CONNECTION_UNUSED_DAYS


