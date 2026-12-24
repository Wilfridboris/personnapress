"""Who may reach ``/mcp``: the token on every request, the rate limit and the switch."""
import asyncio
import logging
from datetime import timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import select

from app.core.config import Settings, settings
from app.core.security import create_password_reset_token
from app.db.repositories.agent_tokens import generate_token, hash_token
from app.db.repositories.models import AgentToken, User, utcnow
from app.mcp import auth as mcp_auth
from app.mcp.auth import FAILED_TOKENS_PER_ADDRESS, RATE_LIMIT_CALLS, USER_RATE_LIMIT_CALLS
from app.mcp.server import _hosts
from app.services import auth_service
from app.services.account_service import wipe_user
from tests.mcp.conftest import HEADERS, ORIGIN


async def _refused(world, token):
    reply = await world.rpc("tools/call", {"name": "list_clients", "arguments": {}}, token)
    assert reply.status == 401
    assert reply.http.headers["www-authenticate"].startswith("Bearer ")
    assert "resource_metadata=" in reply.http.headers["www-authenticate"]
    assert world.inner == []


async def _update_token(world, user_id, **values):
    async with world.sessions() as s:
        row = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalar_one()
        for key, value in values.items():
            setattr(row, key, value)
        await s.commit()


@pytest.mark.parametrize("token", [None, "", "nonsense", "ppd_" + "a" * 43, generate_token(), "ppa_" + "é" * 43])
async def test_no_bad_or_unknown_token_is_401(world, token):
    await _refused(world, token)


async def test_a_good_token_works_and_its_use_is_recorded(world):
    user_id = await world.user()
    token = await world.token(user_id)
    reply = await world.call("list_clients", token)
    assert reply.data["clients"] == []
    async with world.sessions() as s:
        row = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalar_one()
    assert row.last_used_at is not None
    assert token not in row.token_hash and row.token_prefix == token[:8]


async def test_the_stored_hash_opens_nothing(world):
    token = await world.token(await world.user())
    await _refused(world, hash_token(token))
    await _refused(world, "invalid")


async def test_a_revoked_token_is_401(world):
    user_id = await world.user()
    token = await world.token(user_id)
    assert (await world.call("list_clients", token)).status == 200
    await _update_token(world, user_id, revoked_at=utcnow())
    world.inner.clear()
    await _refused(world, token)


async def test_an_expired_token_is_401(world):
    user_id = await world.user()
    token = await world.token(user_id, expires_at=utcnow() + timedelta(days=1))
    assert (await world.call("list_clients", token)).status == 200
    await _update_token(world, user_id, expires_at=utcnow() - timedelta(seconds=1))
    world.inner.clear()
    await _refused(world, token)


async def test_an_unverified_user_is_401(world):
    await _refused(world, await world.token(await world.user(verified=False)))


async def test_a_deleted_account_stops_its_token_at_once(world):
    user_id = await world.user()
    token = await world.token(user_id)
    async with world.sessions() as s:
        await wipe_user(s, user_id)
        await s.commit()
    await _refused(world, token)
    # Even a token row that outlived the wipe is of no use.
    await _refused(world, await world.token(user_id))


async def test_a_password_reset_stops_every_token_at_once(world):
    user_id = await world.user(hashed_password=auth_service._hash_password("old-password"))
    other = await world.user()
    first, second = await world.token(user_id, "full"), await world.token(user_id, "draft")
    kept = await world.token(other)
    async with world.sessions() as s:
        user = await s.get(User, user_id)
        reset = create_password_reset_token(user.id, user.hashed_password)
        with patch.object(auth_service, "_issue_session", AsyncMock()):
            await auth_service.reset_password(reset, "new-password", s)
    await _refused(world, first)
    await _refused(world, second)
    assert (await world.call("list_clients", kept)).status == 200


async def test_the_raw_token_is_never_logged(world, caplog):
    token = await world.token(await world.user())
    with caplog.at_level(logging.DEBUG):
        await world.call("list_clients", token)
        await world.call("get_client", token, client_id="not-an-id")
        await _refused(world, token[:-1] + ("A" if token[-1] != "A" else "B"))
    assert token not in caplog.text
    assert token[4:-1] not in caplog.text


async def test_a_failing_token_check_shows_and_reports_no_token(world, caplog, monkeypatch):
    """Error reports carry the variables of each frame, and the request's hold the raw token."""
    token = await world.token(await world.user())

    def _down():
        raise RuntimeError("the database is down")

    monkeypatch.setattr("app.db.connection.AsyncSessionLocal", _down)
    reply = await world.rpc("ping", token=token)  # the client raises whatever leaves the app
    assert reply.status == 500 and "database" not in reply.http.text
    assert token not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


async def test_over_120_calls_a_minute_is_429_for_that_token_only(world):
    busy = await world.token(await world.user())
    quiet = await world.token(await world.user())
    for _ in range(RATE_LIMIT_CALLS):
        assert (await world.rpc("ping", token=busy)).status == 200
    reply = await world.rpc("ping", token=busy)
    assert reply.status == 429
    assert 1 <= int(reply.http.headers["retry-after"]) <= 61
    assert reply.http.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert (await world.rpc("ping", token=quiet)).status == 200


async def test_the_tokens_of_one_user_share_a_limit(world, monkeypatch):
    assert RATE_LIMIT_CALLS < USER_RATE_LIMIT_CALLS
    user_id = await world.user()
    first, second = await world.token(user_id), await world.token(user_id)
    other = await world.token(await world.user())
    for i in range(USER_RATE_LIMIT_CALLS):
        assert (await world.rpc("ping", token=(first, second)[i % 2])).status == 200
    third = await world.token(user_id)
    reply = await world.rpc("ping", token=third)
    assert reply.status == 429 and 1 <= int(reply.http.headers["retry-after"]) <= 61
    assert (await world.rpc("ping", token=other)).status == 200


@pytest.fixture
def lookups(monkeypatch):
    """Every token hash looked up in the database."""
    seen = []
    real = mcp_auth.get_active_agent_token

    async def _spy(session, token_hash):
        seen.append(token_hash)
        return await real(session, token_hash)

    monkeypatch.setattr(mcp_auth, "get_active_agent_token", _spy)
    return seen


async def test_an_address_that_keeps_guessing_is_stopped(world, lookups):
    good, unused = await world.token(await world.user()), await world.token(await world.user())
    assert (await world.rpc("ping", token=good)).status == 200
    lookups.clear()
    for _ in range(FAILED_TOKENS_PER_ADDRESS):
        assert (await world.rpc("ping", token=generate_token())).status == 401
    assert len(lookups) == FAILED_TOKENS_PER_ADDRESS
    for headers in ({}, {"X-Forwarded-For": "203.0.113.9"}, {"X-Real-IP": "203.0.113.9"}, {"Forwarded": "for=203.0.113.9"}):
        reply = await world.rpc("ping", token=generate_token(), **headers)
        assert reply.status == 429 and 1 <= int(reply.http.headers["retry-after"]) <= 61
    # Even a real token waits, unless it worked lately; nothing was looked up.
    assert (await world.rpc("ping", token=unused)).status == 429
    assert len(lookups) == FAILED_TOKENS_PER_ADDRESS
    assert (await world.rpc("ping", token=good)).status == 200
    assert len(lookups) == FAILED_TOKENS_PER_ADDRESS + 1  # it is still checked
    # Saying hello without a token is no attempt.
    assert (await world.rpc("ping")).status == 401
    # Another address is not held up.
    other = httpx.AsyncClient(transport=ASGITransport(app=world.gate, client=("198.51.100.7", 1)), base_url=ORIGIN)
    async with other as http:
        headers = {**HEADERS, "Authorization": f"Bearer {unused}"}
        reply = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=headers)
    assert reply.status_code == 200


async def test_requests_without_a_token_do_not_count_as_guesses(world):
    for _ in range(FAILED_TOKENS_PER_ADDRESS + 5):
        assert (await world.rpc("ping")).status == 401
    assert (await world.rpc("ping", token=generate_token())).status == 401


@pytest.mark.parametrize("wrong", ["host", "path"])
async def test_a_guess_counts_on_every_path_and_never_as_a_good_token(world, wrong):
    """The token check runs on both paths, whatever the answer is."""
    guess = generate_token()
    for _ in range(FAILED_TOKENS_PER_ADDRESS):
        if wrong == "path":
            sent = {"Authorization": f"Bearer {guess}"}
            assert (await world.http.get("/.well-known/oauth-protected-resource/mcp", headers=sent)).status_code == 200
        else:
            assert (await world.rpc("ping", token=guess, Host="evil.example")).status in (401, 421)
    assert (await world.rpc("ping", token=guess)).status == 429


@pytest.mark.parametrize("seen, counted", [
    ("203.0.113.9", "203.0.113.9"), ("2001:db8:1:2:3::4", "2001:db8:1:2::/64"), ("testclient", "testclient"),
])
def test_the_address_is_the_one_the_server_saw(seen, counted):
    headers = [(b"x-forwarded-for", b"10.0.0.1")]
    assert mcp_auth.client_address({"client": (seen, 1), "headers": headers}) == counted
    assert mcp_auth.client_address({"client": None}) == "unknown"


async def test_the_limits_of_the_routes_are_per_user(world):
    """Each route counts per caller and address, so the two users must call the very same one."""
    busy, quiet = await world.user(), await world.user()
    busy_tokens = [await world.token(busy) for _ in range(2)]  # one token alone may not call that often
    quiet_token = await world.token(quiet)
    refused = []
    for _ in range(11):
        replies = await asyncio.gather(*(world.call("list_clients", busy_tokens[i % 2]) for i in range(20)))
        refused += [r.error["code"] for r in replies if r.result.get("isError")]
        if refused:
            break
    assert set(refused) == {"RATE_LIMIT_EXCEEDED"}
    assert (await world.call("list_clients", quiet_token)).data["clients"] == []


async def test_a_use_that_cannot_be_recorded_does_not_stop_the_call(world, monkeypatch, caplog):
    token = await world.token(await world.user())
    touch = AsyncMock(side_effect=RuntimeError("read only database"))
    monkeypatch.setattr(mcp_auth, "touch_last_used", touch)
    assert (await world.call("list_clients", token)).data["clients"] == []
    assert touch.await_count == 1 and "last use not recorded" in caplog.text


async def test_a_use_is_written_once_a_minute(world, monkeypatch):
    user_id = await world.user()
    token = await world.token(user_id)
    touch = AsyncMock(side_effect=mcp_auth.touch_last_used)
    monkeypatch.setattr(mcp_auth, "touch_last_used", touch)
    for _ in range(3):
        assert (await world.rpc("ping", token=token)).status == 200
    assert touch.await_count == 1
    await _update_token(world, user_id, last_used_at=utcnow() - timedelta(seconds=61))
    assert (await world.rpc("ping", token=token)).status == 200
    assert touch.await_count == 2


async def test_each_change_leaves_one_line_in_the_log(world, setup, workers, caplog):
    user_id, client_id, draft, full = setup
    other = await world.client(await world.user())
    campaign_id = await world.campaign(client_id)
    caplog.set_level(logging.INFO)

    async def line(token, tool, **arguments):
        caplog.clear()
        await world.call(tool, token, **arguments)
        lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("agent change")]
        assert "PRIVATE" not in caplog.text and token not in caplog.text
        return lines

    async with world.sessions() as s:
        rows = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalars().all()
    ids = {row.token_hash: str(row.id) for row in rows}
    who = {token: f"agent change token={ids[hash_token(token)]} user={user_id}" for token in (draft, full)}
    text = {"campaign_id": campaign_id, "x_post": "PRIVATE words"}
    assert await line(draft, "update_campaign_text", **text) == [
        f"{who[draft]} tool=update_campaign_text target=campaign:{campaign_id} outcome=ok"]
    assert await line(draft, "approve_campaign", campaign_id=campaign_id) == [
        f"{who[draft]} tool=approve_campaign target=campaign:{campaign_id} outcome=FULL_ACCESS_REQUIRED"]
    assert await line(full, "create_campaign", client_id=other, brain_dump="PRIVATE idea of a campaign") == [
        f"{who[full]} tool=create_campaign target=client:{other} outcome=CLIENT_NOT_FOUND"]
    assert await line(full, "approve_campaign", campaign_id="PRIVATE\nagent change token=x") == [
        f"{who[full]} tool=approve_campaign target=none outcome=INVALID_INPUT"]
    # Reading leaves none.
    assert await line(full, "get_campaign", campaign_id=campaign_id) == []


async def test_only_the_configured_host_is_served(world):
    token = await world.token(await world.user())
    host = urlsplit(settings.MCP_RESOURCE_URL).netloc
    assert (await world.rpc("ping", token=token, Host=host)).status == 200
    for wrong in ("evil.example", f"{host}.evil.example", f"evil.example#{host}"):
        assert (await world.rpc("ping", token=token, Host=wrong)).status == 421


@pytest.mark.parametrize("url, hosts", [
    ("https://API.personpress.com/mcp", ["api.personpress.com"]),
    ("https://api.example.com:8443/mcp", ["api.example.com:8443"]),
    ("http://localhost:8000/mcp", ["localhost", "127.0.0.1", "[::1]", "localhost:*", "127.0.0.1:*", "[::1]:*"]),
])
def test_the_hosts_the_endpoint_answers_to(url, hosts):
    assert _hosts(url) == hosts


async def test_initialize_lists_every_tool_to_a_draft_token(world):
    token = await world.token(await world.user(), "draft")
    hello = await world.rpc("initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
    }, token)
    assert hello.result["serverInfo"]["name"] == "personpress"
    assert "review rule" in hello.result["instructions"]
    names = {t["name"] for t in (await world.rpc("tools/list", token=token)).result["tools"]}
    assert {"create_campaign", "publish_campaign"} <= names


async def test_a_web_page_of_another_site_is_refused(world):
    token = await world.token(await world.user())
    assert (await world.rpc("ping", token=token, Origin="https://evil.example")).status == 403
    assert (await world.rpc("ping", token=token, Origin=settings.APP_URL)).status == 200


async def test_the_resource_metadata_and_the_other_paths(world):
    meta = await world.http.get("/.well-known/oauth-protected-resource/mcp")
    assert meta.status_code == 200 and meta.json()["resource"] == settings.MCP_RESOURCE_URL
    # The endpoint takes only its own paths: any other keeps the app's 404.
    missing = await world.http.get("/nothing-here")
    assert missing.status_code == 404 and missing.json() == {"detail": "Not Found"}
    slash = await world.http.post("/mcp/", json={}, follow_redirects=False)
    assert slash.status_code == 401


@pytest.mark.parametrize("url", ["", "https://api.example.com", "https://api.example.com/mcp/", "http://api.example.com/mcp", "https:///mcp", "https://api.example.com//mcp"])
def test_a_wrong_resource_url_stops_the_start(url):
    with pytest.raises(ValueError):
        Settings(MCP_RESOURCE_URL=url)
