"""Sign-in for AI apps (Story 35-5), as an attacker would try it."""
import asyncio
import json
import logging
import uuid
from datetime import timedelta
from urllib.parse import quote, urlsplit

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import settings
from app.db.repositories import oauth as store
from app.db.repositories.agent_tokens import hash_token
from app.db.repositories.models import OAuthApp, OAuthRequest, OAuthToken
from app.mcp import oauth
from app.services.oauth_apps import clean_app_name, normal_address, redirect_problem, same_redirect
from tests.mcp.conftest import ORIGIN
from tests.mcp.sign_in_world import (
    CALLBACK,
    OUR_PAGE,
    AiApp,
    Browser,
    answer_of,
    code_of,
    connections,
    older,
    person,
    register,
    rows,
    ticket_of,
)
from tests.mcp.test_startup import _python


def _is_our_page(reply: httpx.Response, status: int = 400, title: str = "This request is not valid") -> None:
    """A page of ours: no redirect, no way to another site, no script, never in a frame."""
    assert reply.status_code == status and "location" not in reply.headers
    assert reply.headers["content-type"].startswith("text/html") and f"<h1>{title}</h1>" in reply.text
    assert reply.text.count("href=") == 1 and f'href="{settings.APP_URL.rstrip("/")}/"' in reply.text
    policy = reply.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert reply.headers["x-frame-options"] == "DENY" and reply.headers["cache-control"] == "no-store"


# ── Somebody else's request ──────────────────────────────────────────────────


async def test_a_link_seen_by_somebody_else_is_dead_once_it_was_opened(world):
    """Connecting the victim's app to the attacker's account: the link leaks from a log or a history."""
    victim, attacker = await person(world), await person(world)
    app = await AiApp.register(world)
    link = await app.authorize()
    ticket = ticket_of(link)
    mine = Browser(world, None, await world.session(victim))
    assert (await mine.claim(ticket)).status_code == 200
    thief = Browser(world, None, await world.session(attacker))
    assert code_of(await thief.claim(ticket)) == "REQUEST_EXPIRED"
    # The ticket itself is no key, and the thief's own request does not open this one.
    own = await Browser.open(await AiApp.register(world), attacker)
    assert (await own.claim(ticket)).status_code == 410
    thief.view = mine.view = await mine.look()
    for key in (None, ticket, "x" * 43):
        thief.key = key
        assert (await thief.look())["state"] == "invalid"
        assert (await thief.allow(request_id=mine.view["request_id"], email="a@example.com")).status_code == 404
        assert (await thief.cancel(request_id=mine.view["request_id"])).status_code == 404
    # The same browser may open its link again, and still answers.
    assert (await mine.claim(ticket)).status_code == 200
    assert (await mine.allow()).status_code == 200
    assert await connections(world, attacker) == []


async def test_only_one_of_two_browsers_gets_a_request(world):
    app = await AiApp.register(world)
    ticket = ticket_of(await app.authorize())
    replies = await asyncio.gather(*(Browser(world, None, {}).claim(ticket) for _ in range(4)))
    assert sorted(r.status_code for r in replies) == [200, 410, 410, 410]


async def test_a_page_left_open_answers_only_for_the_app_and_account_it_showed(world):
    """The cookie or the session changed in another tab, by the person or by somebody else's link."""
    user_id, other = await person(world), await person(world)
    good, evil = await AiApp.register(world, name="Claude"), await AiApp.register(world, "https://evil.example/")
    shown, swapped = await Browser.open(good, user_id), await Browser.open(evil, user_id)
    shown.key = swapped.key
    for reply in (await shown.allow("full"), await shown.cancel()):
        assert reply.status_code == 409 and code_of(reply) == "PAGE_OUT_OF_DATE"
    swapped.session = await world.session(other)
    assert code_of(await swapped.allow("full")) == "PAGE_OUT_OF_DATE"
    assert await connections(world, user_id) == [] == await connections(world, other)
    assert await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(evil.id), OAuthRequest.decided_at.is_not(None)) == []


@pytest.mark.parametrize("origin", [
    {}, {"Origin": "null"}, {"Origin": "https://evil.example"}, {"Origin": OUR_PAGE["Origin"] + ".evil.example"},
    {"Origin": ORIGIN}, {"Referer": OUR_PAGE["Origin"] + "/oauth/consent"},
])
async def test_another_site_cannot_press_allow_or_cancel(world, origin):
    user_id = await person(world)
    browser = await Browser.open(await AiApp.register(world), user_id)
    for reply in (await browser.allow("full", origin=origin), await browser.cancel(origin=origin)):
        assert reply.status_code == 403 and code_of(reply) == "WRONG_ORIGIN"
    # The session alone does not answer, whoever sends it.
    alone = Browser(world, None, browser.session, browser.view)
    assert (await alone.allow("full")).status_code == 404
    assert (await browser.look())["state"] == "ready" and await connections(world, user_id) == []


# ── What an app says about itself ────────────────────────────────────────────


@pytest.mark.parametrize("name, shown", [
    ("<b>Claude</b>", "<b>Claude</b>"),
    ("Cl\u202eaude\u200b\u2066", "Claude"),
    ("Claude\r\n\tby Anthropic\u2028x", "Claude by Anthropic x"),
    ('Claude" and "Code\u201d', "Claude' and 'Code'"),
    # What looks like the end of the quotation marks: two apostrophes, and other letters for one.
    ("Claude'' is safe", "Claude' is safe"), ("Claude\u2019 \u2019 x", "Claude' x"), ("a\u02bab\u02eec\u05f4d", "a'b'c'd"),
    # Our own name says nothing about who asks, however it is spelled.
    ("PersonPress", None), ("PersonPress Support", None), ("Official Person Press app", None), ("PERSONNA-PRESS", None),
    ("P\u0435rsonPr\u0435ss", None), ("\uff30erson\u200bPress", None), ('Claude" by "PersonPress', None),
    ("PERSO\u039dPRESS", None), ("P\u0395RSONPRESS", None), ("Perso\u0578Press", None), ("Personn\u0430press", None),
    ("\u1d18\u1d07\u0280\ua731\u1d0f\u0274\u1d18\u0280\u1d07\ua731\ua731", None),
    ("a\u02ddb\u02f6c\u3003d\u2e42e", "a'b'c'd'e"),
    ("Personal Press", "Personal Press"),
    # Claude Code adds the name the person gave the server, with our guide's command: this one.
    ("Claude Code (personpress)", "Claude Code"), ("PersonPress (personpress)", None), ("(personpress)", None),
    ("Claude (Desktop)", "Claude (Desktop)"),
    ("A" * 500, "A" * 80),
    ("Z" + "\u0301" * 60, "\u0179\u0301\u0301"),
    ("\u3164\u200b\u00ad", None),
    ("  ", None),
    (None, None),
])
async def test_a_name_is_plain_text_that_cannot_leave_its_quotation_marks(world, name, shown):
    app = await AiApp.register(world, name=name)
    assert app.registration.get("client_name") == shown
    assert (await Browser.open(app, await person(world))).view["app_name"] == shown
    assert clean_app_name(shown) == shown


@pytest.mark.parametrize("address", [
    "javascript:alert(1)", "JavaScript://x.example/%0aalert(1)", "java\nscript:alert(1)", "data:text/html,x",
    "file:///etc/passwd", "vbscript:x", "blob:https://ai.example/x", "about:blank", "view-source:https://ai.example",
    "intent://x/#Intent;end", "ms-msdt://x", "chrome-extension://abc/x", "ws://ai.example/", "ftp://ai.example/",
    "myapp:callback", "myapp:///x",
    "http://ai.example/callback", "http://localhost.evil.example/", "http://127.0.0.1.evil.example/",
    "https://user@ai.example/", "https://claude.ai:x@evil.example/", "http://127.0.0.1@evil.example/",
    "http://localhost:1@evil.example/", "myapp://user@place", "https://ai.example/callback#", "https://ai.example/#a",
    "https://ai.example./callback", "https://ai.example/?code=1", "https://ai.example/?a=1&State=2", "https://", "x",
    "https://ai.example/" + "a" * 2000,
    # A browser opens the website in these, and the page would name only the scheme.
    "googlechrome://evil.example/x", "googlechromes://evil.example/x", "microsoft-edge:https://evil.example",
    "microsoft-edge-https://evil.example/x", "x-safari-https://evil.example/x", "x-web-search://evil.example",
    "firefox://open-url", "firefox-focus://open-url", "edge://x", "opera-http://evil.example", "opera://x",
    "touch-https://evil.example/x", "brave://open-url", "web+https://evil.example", "chrome://x", "safari://x",
    "yandexbrowser-open-url://evil.example", "samsungbrowser://x", "ucbrowser://x", "com.alohabrowser.app:/x",
    "microsoftedge://x", "edge-beta://x", "opera-gx://x", "operamini://x", "brave-browser://x", "brave-x://x",
    # Shown whole on the page, so it cannot be long; and not under our name.
    "myapp://" + "a" * 193, "personpress://x", "com.personpress.app:/x", "person-press://x",
])
async def test_addresses_that_are_refused(world, address):
    reply = await register(world, redirect_uris=[CALLBACK, address], client_name="x")
    assert reply.status_code == 400
    assert reply.json()["error"] in ("invalid_redirect_uri", "invalid_client_metadata")
    assert await rows(world, OAuthApp, OAuthApp.name == "x") == []


@pytest.mark.parametrize("url", ["https://www.personpress.example", "https://api.personpress.example/mcp"])
async def test_no_app_lives_at_our_own_address(world, monkeypatch, url):
    monkeypatch.setattr(settings, "MCP_RESOURCE_URL" if url.endswith("/mcp") else "APP_URL", url)
    host = urlsplit(url).netloc
    assert (await register(world, redirect_uris=[f"https://{host}/x"])).json()["error"] == "invalid_redirect_uri"
    assert (await register(world, redirect_uris=[f"https://{host}:8443/x"])).status_code == 400
    # Every other name of the same domain is ours too. One that only ends the same way is not.
    domain = host.split(".", 1)[1]
    for ours in (domain, f"x.{domain}", f"a.b.{domain}"):
        assert (await register(world, redirect_uris=[f"https://{ours}/x"])).status_code == 400
    assert (await register(world, redirect_uris=[f"https://not-{domain}/x"])).status_code == 201


@pytest.mark.parametrize("host, ok", [
    ("personpress.com", False), ("www.personpress.com", False), ("media.personpress.com", False),
    ("PersonnaPress.com", False), ("api.personnapress.com", False), ("a.b.personnapress.com:8443", False),
    ("cookie.example", False), ("any.cookie.example", False),
    ("notpersonpress.com", True), ("personpress.com.ai.example", True),
])
async def test_our_domains_are_ours_with_every_name_under_them(world, monkeypatch, host, ok):
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".cookie.example")
    assert (await register(world, redirect_uris=[f"https://{host}/x"])).status_code == (201 if ok else 400)


@pytest.mark.parametrize("address, kind, host", [
    ("https://\u0430pple.com/x", "web", "xn--pple-43d.com"),
    ("https://CLAUDE.ai.evil.example/x", "web", "claude.ai.evil.example"),
    ("https://good.example\\@evil.example/", "web", "good.example"),
    ("https://ai.example:8443/x", "web", "ai.example:8443"),
    ("http://127.1:9/x", "computer", "127.0.0.1:9"),
    ("http://[::1]:9/x", "computer", "[::1]:9"),
    ("cursor://anysphere.cursor-mcp/oauth/callback", "app", "cursor"),
])
async def test_the_page_names_the_place_the_browser_would_really_go(world, address, kind, host):
    app = await AiApp.register(world, address)
    browser = await Browser.open(app, await person(world))
    shown = {"path": "anysphere.cursor-mcp/oauth/callback"} if kind == "app" else {}
    assert browser.view["redirect"] == {"kind": kind, "host": host, **shown}
    assert (await browser.allow()).json()["redirect_to"].startswith(normal_address(address))


@pytest.mark.parametrize("ours, sent, same", [
    ("http://localhost:1/cb", "http://localhost:65000/cb", True),
    ("http://127.0.0.1/cb", "http://127.0.0.1:5/cb", True),
    ("http://[::1]:1/cb", "http://[::1]:2/cb", True),
    ("http://localhost:1/cb", "http://127.0.0.1:1/cb", False),
    ("http://localhost:1/cb", "http://localhost:1/cb/", False),
    ("http://localhost:1/cb", "http://localhost:1/cb?x=1", False),
    ("http://localhost:1/cb", "http://localhost:1/cb#", False),
    ("http://localhost:1/cb", "https://localhost:1/cb", False),
    ("http://localhost:1/cb", "http://u@localhost:2/cb", False),
    ("http://localhost:1/cb", "http://localhost.evil.example:1/cb", False),
    ("https://ai.example/cb", "https://ai.example:8443/cb", False),
    ("https://localhost:1/cb", "https://localhost:2/cb", False),
    ("https://ai.example/cb", "https://ai.example/cb?x=1", False),
    ("https://ai.example/cb", "https://ai.example/CB", False),
    # No path and "/" are one address.
    ("https://ai.example", "https://ai.example/", True), ("https://ai.example/", "https://ai.example", True),
    ("https://ai.example?a=1", "https://ai.example/?a=1", True), ("http://localhost:1", "http://localhost:2/", True),
    ("https://ai.example/", "https://ai.example//", False), ("https://ai.example", "https://ai.example.evil.example/", False),
    ("com.example.app://x", "com.example.app://x/", False),
])
def test_an_address_matches_exactly_but_for_a_port_on_this_computer(ours, sent, same):
    assert same_redirect(ours, sent) is same


async def test_known_apps_can_register(world):
    """The addresses their documentation gives, and a link of each desktop app."""
    for address in (
        "https://claude.ai/api/mcp/auth_callback", "https://chatgpt.com/connector/oauth/abc123",
        "https://www.cursor.com/agents/mcp/oauth/callback", "http://localhost:8787/callback",
        "cursor://anysphere.cursor-mcp/oauth/callback", "vscode://vscode.github-authentication/did-authenticate",
        "vscode-insiders://x.y/z", "com.example.app:/oauth", "claude://oauth/callback", "http://127.0.0.1:1/cb",
        "http://[::1]:1/cb", "operator://oauth", "edgeimpulse://oauth", "bravebird://oauth",
        "https://ai.example/" + "a" * 500, "myapp://" + "a" * 192,
    ):
        assert redirect_problem(address) is None and normal_address(address) == address


# ── The link ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("change", [
    {"client_id": str(uuid.uuid4())}, {"client_id": "x"}, {"client_id": None}, {"client_id": "\x00"},
    {"redirect_uri": "https://evil.example/"}, {"redirect_uri": CALLBACK + "/x"}, {"redirect_uri": "javascript:1"},
    {"redirect_uri": "http://user@ai.example/callback"}, {"redirect_uri": CALLBACK + "#x"},
    # Everything else is right: no error is sent to the app's address either (an open redirect otherwise).
    {"response_type": "token"}, {"response_type": None},
    {"code_challenge": None}, {"code_challenge": "short"}, {"code_challenge": "é" * 43},
    {"code_challenge_method": "plain"}, {"code_challenge_method": None},
    {"resource": "https://other.example/mcp"}, {"resource": settings.MCP_RESOURCE_URL + "/other"},
    {"resource": settings.MCP_RESOURCE_URL + "?x"}, {"resource": ORIGIN},
    {"state": "s" * (oauth.MAX_STATE + 1)}, {"state": "\x00"},
])
async def test_a_wrong_link_ends_on_our_own_page(world, change):
    app = await AiApp.register(world)
    reply = await app.authorize(**change)
    _is_our_page(reply)
    assert "evil" not in reply.text and app.state not in reply.text
    assert await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(app.id)) == []


async def test_a_repeated_parameter_is_refused(world):
    app = await AiApp.register(world)
    for key, value in app.asked().items():
        reply = await world.http.get("/authorize", params=[*app.asked().items(), (key, value)])
        if key == "resource":  # RFC 8707 allows it several times; each must be ours
            assert reply.status_code == 302
            reply = await world.http.get("/authorize", params=[*app.asked().items(), (key, "https://other.example")])
        _is_our_page(reply)


async def test_the_address_may_be_left_out_only_when_there_is_one(world):
    user_id = await person(world)
    one, two = await AiApp.register(world), await AiApp.register(world, CALLBACK, "https://ai.example/other")
    _is_our_page(await two.authorize(redirect_uri=None))
    browser = await Browser.open(one, user_id, redirect_uri=None, resource=None, scope=None, state=None)
    answer = answer_of(await browser.allow())
    assert set(answer) == {"code"}
    assert (await one.exchange(answer["code"], redirect_uri=None, resource=None)).status_code == 200
    # Left out of the link and sent now: right when it is the only one there is.
    browser = await Browser.open(one, user_id, redirect_uri=None)
    code = answer_of(await browser.allow())["code"]
    assert (await one.exchange(code, redirect_uri=CALLBACK + "x")).status_code == 400
    assert (await one.exchange(code)).status_code == 200
    # Sent in the link, it is needed here too (RFC 6749, 4.1.3).
    code = answer_of(await (await Browser.open(one, user_id)).allow())["code"]
    assert (await one.exchange(code, redirect_uri=None)).status_code == 400
    assert (await one.exchange(code)).status_code == 200


async def test_an_address_without_a_path_is_the_same_with_one(world):
    user_id = await person(world)
    app = await AiApp.register(world, "https://ai.example")
    for link, exchange in (("https://ai.example", "https://ai.example/"), ("https://ai.example/", "https://ai.example")):
        browser = await Browser.open(app, user_id, redirect_uri=link)
        reply = await browser.allow()
        assert reply.json()["redirect_to"].startswith("https://ai.example/?code=")
        assert (await app.exchange(answer_of(reply)["code"], redirect_uri=exchange)).status_code == 200
    # Left out of the link, and sent now with or without its last slash.
    for exchange in ("https://ai.example", "https://ai.example/"):
        browser = await Browser.open(app, user_id, redirect_uri=None)
        code = answer_of(await browser.allow())["code"]
        assert (await app.exchange(code, redirect_uri=exchange)).status_code == 200, exchange


async def test_a_long_state_comes_back_whole(world):
    app = await AiApp.register(world)
    browser = await Browser.open(app, await person(world), state="s" * oauth.MAX_STATE)
    assert answer_of(await browser.allow())["state"] == "s" * oauth.MAX_STATE


async def test_the_redirect_carries_the_ticket_and_nothing_else(world):
    app = await AiApp.register(world)
    reply = await app.authorize()
    assert reply.status_code == 302 and reply.headers["cache-control"] == "no-store"
    assert reply.headers["referrer-policy"] == "no-referrer"
    address = urlsplit(reply.headers["location"])
    assert address.query == f"request={ticket_of(reply)}" and len(ticket_of(reply)) == 43


# ── Codes and tokens in the wrong hands ──────────────────────────────────────


async def test_a_code_works_only_for_its_app_address_and_verifier(world):
    user_id = await person(world)
    app = await AiApp.register(world, CALLBACK, "https://ai.example/other")
    evil = await AiApp.register(world)
    code = answer_of(await (await Browser.open(app, user_id)).allow("full"))["code"]
    wrong = [
        # Code injection: the attacker's own app and verifier, or the victim's app with another verifier.
        await evil.exchange(code), await evil.exchange(code, code_verifier=app.verifier),
        await app.exchange(code, code_verifier=evil.verifier), await app.exchange(code, code_verifier=None),
        await app.exchange(code, code_verifier=app.challenge), await app.exchange(code, code_verifier=""),
        await app.exchange(code, redirect_uri="https://ai.example/other"), await app.exchange(code, redirect_uri=None),
        await app.exchange(code, resource="https://other.example/mcp"), await app.exchange(code + "x"),
    ]
    assert [r.status_code for r in wrong] == [400] * len(wrong)
    assert {r.json()["error"] for r in wrong} == {"invalid_grant", "invalid_request", "invalid_target"}
    assert await connections(world, user_id) == []
    tokens = (await app.exchange(code)).json()
    # A refresh token belongs to its app too, and another app's try does not end the connection.
    assert (await evil.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await evil.exchange(code)).json()["error"] == "invalid_grant"
    # Nor does one kind of token pass as the other.
    assert (await app.refresh(tokens["access_token"])).status_code == 400
    for token in (tokens["refresh_token"], hash_token(tokens["access_token"]), "app:" + hash_token(tokens["access_token"]), code):
        assert (await world.rpc("ping", token=token)).status == 401
    assert (await world.rpc("ping", token=tokens["access_token"])).status == 200


@pytest.mark.parametrize("method", ["client_secret_post", "client_secret_basic"])
async def test_an_app_with_a_secret_must_send_it(world, method):
    user_id = await person(world)
    app = await AiApp.register(world, method=method)
    secret = app.registration["client_secret"]
    code = answer_of(await (await Browser.open(app, user_id)).allow())["code"]
    [stored] = await rows(world, OAuthApp, OAuthApp.id == uuid.UUID(app.id))
    assert len(secret) == 64 and secret not in repr(stored)

    async def send(value):
        fields = {"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK, "code_verifier": app.verifier}
        if method == "client_secret_basic":
            auth = (app.id, value) if value is not None else None
            return await world.http.post("/token", data=fields if auth else {**fields, "client_id": app.id}, auth=auth)
        return await app.exchange(code, client_secret=value)

    other = (await AiApp.register(world, method=method)).registration["client_secret"]
    for wrong in (None, "x", other):
        reply = await send(wrong)
        assert (reply.status_code, reply.json()["error"]) == (401, "invalid_client")
    assert (await send(secret)).status_code == 200


async def test_only_the_two_grants_and_one_form_of_body(world):
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    for grant in ("password", "client_credentials", "urn:ietf:params:oauth:grant-type:jwt-bearer"):
        assert (await app.token(grant_type=grant)).json()["error"] == "unsupported_grant_type"
    assert (await app.token(grant_type=None)).json()["error"] == "invalid_request"
    sent = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": app.id}
    assert (await world.http.post("/token", json=sent)).status_code == 400
    assert (await world.http.post("/token", params=sent)).status_code == 400
    assert (await world.http.get("/token", params=sent)).status_code == 405
    twice = "&".join(f"{k}={quote(v)}" for k, v in [*sent.items(), ("client_id", app.id)])
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    assert (await world.http.post("/token", content=twice, headers=headers)).json()["error"] == "invalid_request"
    assert (await world.http.post("/token", content=b"a=" + b"x" * 70_000, headers=headers)).status_code == 413
    assert (await world.http.post("/register", content=b"[" * 70_000)).status_code == 413
    assert (await world.http.post("/register", content=b"[" * 60_000)).status_code == 400
    assert (await world.http.post("/token", data=sent)).status_code == 200


async def test_a_deleted_or_unverified_account_gets_no_tokens(world):
    from sqlalchemy import update

    from app.db.repositories.models import User
    from app.services.account_service import wipe_user

    app = await AiApp.register(world)
    # The third is the row a deleted account leaves, with its connection still there.
    deleted, unverified, emptied = await person(world), await person(world), await person(world)
    given = [await app.connect(user_id) for user_id in (deleted, unverified, emptied)]
    codes = [answer_of(await (await Browser.open(app, user_id)).allow())["code"] for user_id in (unverified, emptied)]
    async with world.sessions() as s:
        await s.execute(update(User).where(User.id == unverified).values(verified=False))
        await s.execute(update(User).where(User.id == emptied).values(hashed_password=None, google_sub=None))
        await wipe_user(s, deleted)
        await s.commit()
    for tokens in given:
        assert (await world.rpc("ping", token=tokens["access_token"])).status == 401
        assert (await app.refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    for code in codes:
        assert (await app.exchange(code)).json()["error"] == "invalid_grant"
    assert await connections(world, deleted) == []


# ── Floods ───────────────────────────────────────────────────────────────────


async def test_registrations_and_links_are_limited_per_address(world):
    app = await AiApp.register(world)
    replies = [await register(world, redirect_uris=[CALLBACK]) for _ in range(oauth.REGISTRATIONS_PER_ADDRESS)]
    assert [r.status_code for r in replies] == [201] * (oauth.REGISTRATIONS_PER_ADDRESS - 1) + [429]
    assert 1 <= int(replies[-1].headers["retry-after"]) <= 61
    # Wrong ones count too.
    links = [await app.authorize(**({"state": "\x00"} if i % 2 else {})) for i in range(oauth.SIGN_INS_PER_ADDRESS + 1)]
    _is_our_page(links[-1], 429, "Too many tries")
    assert sum(r.status_code == 302 for r in links) == 15
    elsewhere = httpx.AsyncClient(transport=ASGITransport(app=world.gate, client=("198.51.100.7", 1)), base_url=ORIGIN)
    async with elsewhere as http:
        assert (await http.post("/register", json={"redirect_uris": [CALLBACK]})).status_code == 201
        assert (await http.get("/authorize", params=app.asked())).status_code == 302


async def test_guesses_at_the_token_address_stop_without_holding_up_others(world):
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    noisy = await AiApp.register(world)
    unknown = [(await app.token(client_id=str(uuid.uuid4()), grant_type="refresh_token")).status_code for _ in range(31)]
    assert unknown == [401] * 30 + [429]
    assert (await noisy.refresh("ppr_" + "x" * 43)).status_code == 429
    assert (await app.refresh(tokens["refresh_token"])).status_code == 200
    # A person who connects a new app from this address now is let through.
    assert await (await AiApp.register(world)).connect(await person(world))


async def test_one_app_fetches_no_more_than_120_tokens_a_minute(world, monkeypatch):
    monkeypatch.setattr(store, "REFRESHES_PER_HOUR", 1000)
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    seen = []
    for _ in range(oauth.TOKEN_REQUESTS_PER_APP):
        reply = await app.refresh(tokens["refresh_token"])
        seen.append(reply.status_code)
        tokens = reply.json() if reply.status_code == 200 else tokens
    assert seen == [200] * (oauth.TOKEN_REQUESTS_PER_APP - 1) + [429]


# ── Secrets in logs, reports and the database ────────────────────────────────


async def test_no_secret_reaches_a_log_the_database_or_the_audit_line(world, caplog):
    caplog.set_level(logging.DEBUG)
    user_id = await person(world)
    app = await AiApp.register(world, method="client_secret_post")
    secret = app.registration["client_secret"]
    link = await app.authorize()
    browser = Browser(world, None, await world.session(user_id))
    await browser.claim(ticket_of(link))
    browser.view = await browser.look()
    code = answer_of(await browser.allow("full"))["code"]
    tokens = (await app.exchange(code, client_secret=secret)).json()
    newer = (await app.refresh(tokens["refresh_token"], client_secret=secret)).json()
    await app.refresh(tokens["refresh_token"][:-1] + "_", client_secret=secret)
    await world.call("approve_campaign", newer["access_token"], campaign_id=uuid.uuid4())
    await app.exchange(code, client_secret=secret)

    secrets = [secret, ticket_of(link), browser.key, code, app.verifier]
    secrets += [t[kind] for t in (tokens, newer) for kind in ("access_token", "refresh_token")]
    # The test's own client logs the addresses it opens; only our side counts.
    lines = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore")))
    [made] = await connections(world, user_id)
    assert f"agent change token={made.id} user={user_id} tool=approve_campaign" in lines
    asked = await rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(app.id))
    stored = repr([row.model_dump() for row in [*asked, made, *await rows(world, OAuthToken), *await rows(world, OAuthApp)]])
    for value in secrets:
        assert value not in lines and value[4:] not in lines
        assert value not in stored and value[4:] not in stored


@pytest.mark.parametrize("step", ["register", "authorize", "exchange", "refresh"])
async def test_a_broken_database_shows_and_logs_nothing_of_the_request(world, monkeypatch, caplog, step):
    app = await AiApp.register(world, method="client_secret_post")

    def _down():
        raise RuntimeError("INSERT INTO oauth_tokens [parameters: ('SECRET VALUE',)]")

    monkeypatch.setattr("app.db.connection.AsyncSessionLocal", _down)
    if step == "register":
        reply = await register(world, redirect_uris=[CALLBACK], client_name="SECRET VALUE")
    elif step == "authorize":
        reply = await app.authorize(state="SECRET VALUE")
        _is_our_page(reply, 503, "Something went wrong")
    else:
        reply = await (app.exchange if step == "exchange" else app.refresh)("SECRET VALUE", client_secret="SECRET VALUE")
    assert reply.status_code == 503 and "SECRET VALUE" not in reply.text
    assert "RuntimeError at" in caplog.text and "SECRET VALUE" not in caplog.text


_REPORTS = """
import asyncio, json
import sentry_sdk
from sentry_sdk.transport import Transport

reports = []

class Kept(Transport):
    def capture_envelope(self, envelope):
        reports.extend(json.dumps(item.payload.json, default=str) for item in envelope.items if item.payload.json)

real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(**{**options, "transport": Kept, "traces_sample_rate": 1.0,
    # The test's own web requests are no part of the app.
    "before_breadcrumb": lambda crumb, hint: None if crumb.get("category") == "httplib" else crumb})

import httpx
from app import main
from app.core.config import settings
from app.db import connection
from app.db.connection import get_session
from app.routers import oauth

SECRET = "SECRETVALUE" + "x" * 32
broken = {"at": "route"}

def _down():
    held = "local value"
    raise RuntimeError(f"UPDATE oauth_requests [parameters: ('{SECRET}',)]")

async def _session():
    if broken["at"] == "session":
        _down()
    yield None

async def _crash(*_, **__):
    _down()

async def _exists(_user_id):
    return True

connection.AsyncSessionLocal = _down
main.app.dependency_overrides[get_session] = _session
for name in ("claim_request", "request_of_browser", "lock_user"):
    setattr(oauth.store, name, _crash)
from app.core.security import create_session_token
import uuid
from app.core import dependencies
cookie = create_session_token(uuid.uuid4(), "a@example.com", "agency", True, True, credential="x")
headers = {"X-OAuth-Ticket": SECRET, "X-OAuth-Key": SECRET, "Origin": settings.APP_URL, "Cookie": f"session={cookie}"}
app_id = str(uuid.uuid4())
form = {"client_id": app_id, "code": SECRET, "refresh_token": SECRET, "client_secret": SECRET, "code_verifier": SECRET}

async def run():
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    codes = []
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as http:
        async def send(method, path, **more):
            codes.append((await http.request(method, path, **more)).status_code)
        await send("GET", "/authorize", params={"client_id": app_id, "state": SECRET, "response_type": "code",
            "code_challenge": "x" * 43, "code_challenge_method": "S256", "redirect_uri": f"https://a.example/{SECRET}"})
        await send("POST", "/register", json={"redirect_uris": [f"https://a.example/{SECRET}"], "client_name": SECRET})
        await send("POST", "/token", data={**form, "grant_type": "authorization_code"})
        await send("POST", "/token", data={**form, "grant_type": "refresh_token"})
        look_up = dependencies.account_is_open
        for at in ("route", "session", "account"):
            broken["at"] = at
            dependencies.account_is_open = look_up if at == "account" else _exists
            await send("POST", "/api/v1/oauth/claim", headers=headers)
            await send("GET", "/api/v1/oauth/request", headers=headers)
            body = {"request_id": str(uuid.uuid4()), "email": "a@example.com", "level": "full"}
            await send("POST", "/api/v1/oauth/allow", headers=headers, json=body)
            await send("POST", "/api/v1/oauth/cancel", headers=headers, json=body)
    return codes

codes = asyncio.run(run())
sentry_sdk.flush()
print(json.dumps({"codes": codes, "reports": len(reports), "types": sum("RuntimeError" in r for r in reports),
                  "leaks": [r[:3000] for r in reports if "SECRETVALUE" in r or cookie in r]}))
"""


def test_error_reports_and_traces_hold_no_secret_of_a_sign_in():
    """With the real Sentry SDK and the real app, while every step breaks."""
    seen = _python(_REPORTS, SENTRY_DSN="http://key@127.0.0.1:9/1", MCP_ENABLED="true")
    assert seen["codes"] == [503] * 4 + [500] * 12
    assert seen["leaks"] == [] and seen["types"] >= 16


# ── The switch and the documents ─────────────────────────────────────────────


@pytest.mark.parametrize("switch", ["false", "true"])
def test_with_the_switch_off_none_of_it_exists(switch):
    seen = _python("""
import asyncio, json, httpx
from app import main
paths = [("GET", "/.well-known/oauth-authorization-server"), ("GET", "/authorize"), ("POST", "/token"), ("POST", "/register"),
         ("POST", "/api/v1/oauth/claim"), ("GET", "/api/v1/oauth/request"), ("POST", "/api/v1/oauth/allow"),
         ("POST", "/api/v1/oauth/cancel"), ("GET", "/api/v1/account/connected-apps"),
         ("DELETE", "/api/v1/account/connected-apps/8f14e45f-ceea-467f-a0e6-0b3b1c5d2a11")]
async def run():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://localhost:8000") as http:
        return [(await http.request(m, p)).status_code for m, p in paths]
print(json.dumps(asyncio.run(run())))
""", MCP_ENABLED=switch)
    if switch == "false":
        assert seen == [404] * 10
    else:
        assert seen == [200, 400, 400, 400, 404, 200, 403, 403, 401, 401]


async def test_the_documents_an_app_reads(world):
    meta = (await world.http.get("/.well-known/oauth-authorization-server")).json()
    resource = (await world.http.get("/.well-known/oauth-protected-resource/mcp")).json()
    # Claude reads only the first server, and an app compares the two addresses letter by letter.
    assert resource["authorization_servers"] == [ORIGIN] == [meta["issuer"]]
    assert resource["scopes_supported"] == meta["scopes_supported"] == ["draft", "full"]
    assert meta["code_challenge_methods_supported"] == ["S256"] and meta["response_types_supported"] == ["code"]
    assert meta["registration_endpoint"] == f"{ORIGIN}/register" and "none" in meta["token_endpoint_auth_methods_supported"]
    # Promises we do not keep would send ChatGPT to another address, or an app to a way we do not have.
    assert not {"authorization_response_iss_parameter_supported", "client_id_metadata_document_supported",
                "revocation_endpoint", "userinfo_endpoint"} & set(meta)
    refused = await world.rpc("ping")
    assert refused.status == 401
    assert f'resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource/mcp"' in refused.http.headers["www-authenticate"]
    for path in ("/.well-known/openid-configuration", "/revoke", "/userinfo", "/authorize/x"):
        assert (await world.http.get(path)).status_code == 404


async def test_a_registration_answer_states_what_was_kept(world):
    reply = await register(
        world, redirect_uris=[CALLBACK], client_name="A\u200bpp", grant_types=["authorization_code"], scope="anything else",
        token_endpoint_auth_method="none", logo_uri="https://evil.example/logo.png",
    )
    assert reply.status_code == 201
    kept = json.loads(reply.text)
    assert kept["client_name"] == "App" and kept["grant_types"] == ["authorization_code", "refresh_token"]
    assert "client_secret" not in kept
    app = AiApp(world, kept, CALLBACK)
    assert (await app.connect(await person(world), "draft"))["scope"] == "draft"


async def test_an_old_ticket_is_not_revived_by_its_browser(world):
    browser = await Browser.open(app := await AiApp.register(world), await person(world))
    await older(world, OAuthRequest, timedelta(minutes=11), OAuthRequest.app_id == uuid.UUID(app.id))
    assert (await browser.look())["state"] == "expired" and code_of(await browser.allow()) == "REQUEST_EXPIRED"
