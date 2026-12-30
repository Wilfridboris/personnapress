"""Verifying an email address: the password that works afterwards is its owner's (36-3).

Every test goes through the routes, with a cookie jar per browser. Runs on
SQLite always and on Postgres when ``TEST_POSTGRES_URL`` is set.
"""
import asyncio
import json
import logging
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql

from app.core.config import settings
from app.core.security import (
    ALGORITHM,
    create_signup_cookie,
    create_verification_token,
    decode_session_token,
    decode_signup_cookie,
    password_fingerprint,
    signup_cookie_name,
)
from app.db.connection import get_session
from app.db.repositories.models import AgentToken, OAuthApp, OAuthConnection, Subscription, User
from app.integrations.email import send_verification_email
from app.routers import auth
from app.services import auth_service
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)

BACKEND = Path(__file__).resolve().parents[1]
STRANGERS = "the-strangers-password"
OWNERS = "the-owners-password"
PATH = "/verify-email"


@pytest.fixture
async def world(db, monkeypatch):  # noqa: F811
    sessions, _ = db
    app = FastAPI()
    app.state.limiter = auth.limiter
    app.include_router(auth.router, prefix="/api/v1")

    async def _session():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = _session
    monkeypatch.setattr("app.db.connection.AsyncSessionLocal", sessions)
    addresses: list[str] = []
    browsers: list[AsyncClient] = []
    sent: list[tuple[str, str]] = []
    contacts: list[str] = []
    welcomes: list[str] = []
    monkeypatch.setattr(auth_service, "send_verification_email", lambda to, token: sent.append((to, token)))
    monkeypatch.setattr(auth_service, "_schedule_add_contact", lambda email, source: contacts.append(email))
    monkeypatch.setattr(auth_service, "_schedule_welcome_email", welcomes.append)
    auth_service._verification_email_sent_at.clear()

    class Browser:
        def __init__(self):
            self.http = AsyncClient(transport=ASGITransport(app=app), base_url="https://api.test")
            browsers.append(self.http)

        async def post(self, path: str, **body):
            auth.limiter.reset()
            response = await self.http.post(f"/api/v1/auth{path}", json=body)
            # Emails that go out after the answer.
            await asyncio.gather(*auth_service._background_tasks)
            return response

        async def sign_up(self, email: str, password: str) -> str:
            """Returns the token of the link in the email."""
            response = await self.post("/register", email=email, password=password)
            assert response.status_code == 200, response.text
            assert "session" not in self.http.cookies
            return sent[-1][1]

    class World:
        emails, welcome_emails, new_contacts, api = sent, welcomes, contacts, app
        browser = Browser

        def email(self, name: str = "Person") -> str:
            addresses.append(f"{name}-{uuid.uuid4().hex}@example.com")
            return addresses[-1]

        def session(self):
            return sessions()

        async def add(self, email: str, **fields) -> uuid.UUID:
            async with sessions() as s:
                user = User(email=email, **{"verified": False, **fields})
                s.add(user)
                await s.commit()
                return user.id

        async def user(self, email: str) -> User | None:
            async with sessions() as s:
                return (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()

        async def login(self, email: str, password: str) -> int:
            return (await Browser().post("/login", email=email, password=password)).status_code

        async def remove(self, emails: list[str]) -> None:
            async with sessions() as s:
                ids = select(User.id).where(User.email.in_(emails))
                for table in (Subscription, AgentToken, OAuthConnection):
                    await s.execute(delete(table).where(table.user_id.in_(ids)))
                await s.execute(delete(User).where(User.email.in_(emails)))
                await s.commit()

    here = World()
    yield here
    for http in browsers:
        await http.aclose()
    await here.remove(addresses)
    auth_service._verification_email_sent_at.clear()


def _code(response) -> str:
    return response.json()["detail"]["error"]["code"]


def _signed_in(response) -> str:
    assert response.status_code == 200, response.text
    return decode_session_token(response.cookies["session"])["user_id"]


def _signed(**claims) -> str:
    claims = {"type": "email_verification", "exp": datetime.now(timezone.utc) + timedelta(hours=1)} | claims
    return jwt.encode(claims, settings.JWT_SECRET, algorithm=ALGORITHM)


# ── The matrix ────────────────────────────────────────────────────────────────

async def test_the_browser_that_signed_up_confirms_with_one_click(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, OWNERS)
    before = (await world.user(email)).hashed_password
    response = await browser.post(PATH, token=token)
    user = await world.user(email)
    assert _signed_in(response) == str(user.id)
    assert response.json() == {"redirect_url": "/onboarding"}
    assert user.verified and user.hashed_password == before
    assert world.welcome_emails == world.new_contacts == [email]
    assert signup_cookie_name() not in browser.http.cookies
    assert await world.login(email, OWNERS) == 200


async def test_another_browser_gives_the_password(world):
    email = world.email()
    token = await world.browser().sign_up(email, OWNERS)
    other = world.browser()
    for wrong in ("not-the-password", "é" * 60):
        refused = await other.post(PATH, token=token, password=wrong)
        assert (refused.status_code, _code(refused)) == (401, "INVALID_CREDENTIALS")
        assert "set-cookie" not in refused.headers
        assert not (await world.user(email)).verified
    _signed_in(await other.post(PATH, token=token, password=OWNERS))
    assert (await world.user(email)).verified
    assert world.welcome_emails == [email]


async def test_what_is_typed_is_checked_in_the_browser_that_signed_up_too(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, STRANGERS)
    refused = await browser.post(PATH, token=token, password="not-the-password")
    assert (refused.status_code, _code(refused)) == (401, "INVALID_CREDENTIALS")
    assert not (await world.user(email)).verified
    _signed_in(await browser.post(PATH, token=token, password=STRANGERS, new_password=OWNERS))
    assert (await world.login(email, STRANGERS), await world.login(email, OWNERS)) == (401, 200)


async def test_a_strangers_password_stops_working_when_the_owner_sets_one(world):
    email, stranger, owner = world.email(), world.browser(), world.browser()
    token = await stranger.sign_up(email, STRANGERS)
    user_id = (await world.user(email)).id
    async with world.session() as s:
        app = OAuthApp(name="App", redirect_uris=["https://app.example/cb"], auth_method="none")
        s.add_all([app, AgentToken(user_id=user_id, name="t", token_hash=uuid.uuid4().hex, token_prefix="pp")])
        await s.flush()
        s.add(OAuthConnection(user_id=user_id, app_id=app.id, redirect_uri="https://app.example/cb", scope="full"))
        await s.commit()
        app_id = app.id

    _signed_in(await owner.post(PATH, token=token, new_password=OWNERS))

    assert (await world.user(email)).verified
    assert await world.login(email, STRANGERS) == 401
    assert await world.login(email, OWNERS) == 200
    async with world.session() as s:
        agent = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalar_one()
        connection = (await s.execute(select(OAuthConnection).where(OAuthConnection.user_id == user_id))).scalar_one()
        assert agent.revoked_at is not None and connection.ended_at is not None
        await s.execute(delete(OAuthConnection).where(OAuthConnection.app_id == app_id))
        await s.execute(delete(OAuthApp).where(OAuthApp.id == app_id))
        await s.commit()
    # The stranger's browser still has its cookie, and gets nothing for it.
    again = await stranger.post(PATH, token=token)
    assert again.json() == {"status": "already_verified"}
    assert "session" not in stranger.http.cookies


@pytest.mark.parametrize("password", ["x" * 7, "x" * 73, "é" * 37])
async def test_a_new_password_follows_the_rules_of_the_reset(world, password):
    email = world.email()
    token = await world.browser().sign_up(email, OWNERS)
    response = await world.browser().post(PATH, token=token, new_password=password)
    assert response.status_code == 422
    assert not (await world.user(email)).verified


async def test_the_link_alone_is_not_enough(world):
    email = world.email()
    token = await world.browser().sign_up(email, STRANGERS)
    before = (await world.user(email)).hashed_password
    response = await world.browser().post(PATH, token=token)
    assert (response.status_code, _code(response)) == (403, "PASSWORD_REQUIRED")
    assert response.json()["detail"]["error"]["detail"] == {"email": email}
    assert "set-cookie" not in response.headers
    user = await world.user(email)
    assert not user.verified and user.hashed_password == before
    assert world.welcome_emails == []


async def test_the_cookie_of_another_account_is_no_cookie(world):
    mine, theirs, browser = world.email(), world.email(), world.browser()
    token = await world.browser().sign_up(theirs, STRANGERS)
    own_token = await browser.sign_up(mine, OWNERS)
    assert _code(await browser.post(PATH, token=token)) == "PASSWORD_REQUIRED"
    _signed_in(await browser.post(PATH, token=token, password=STRANGERS))
    # It still does its own work afterwards.
    _signed_in(await browser.post(PATH, token=own_token))


async def test_the_cookie_ends_with_the_password_it_was_made_under(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, STRANGERS)
    async with world.session() as s:
        user = (await s.execute(select(User).where(User.email == email))).scalar_one()
        user.hashed_password = auth_service._hash_password(OWNERS)
        await s.commit()
    assert _code(await browser.post(PATH, token=token)) == "PASSWORD_REQUIRED"


async def test_a_verified_account_keeps_what_it_gave_to_ai_apps(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, OWNERS)
    user_id = _signed_in(await browser.post(PATH, token=token))
    async with world.session() as s:
        app = OAuthApp(name="App", redirect_uris=["https://app.example/cb"], auth_method="none")
        owner = uuid.UUID(user_id)
        s.add_all([app, AgentToken(user_id=owner, name="t", token_hash=uuid.uuid4().hex, token_prefix="pp")])
        await s.flush()
        s.add(OAuthConnection(user_id=owner, app_id=app.id, redirect_uri="https://app.example/cb", scope="full"))
        await s.commit()
        app_id = app.id
    again = await world.browser().post(PATH, token=token, new_password=STRANGERS)
    assert again.json() == {"status": "already_verified"}
    async with world.session() as s:
        agent = (await s.execute(select(AgentToken).where(AgentToken.user_id == owner))).scalar_one()
        connection = (await s.execute(select(OAuthConnection).where(OAuthConnection.user_id == owner))).scalar_one()
        assert agent.revoked_at is None and connection.ended_at is None
        await s.execute(delete(OAuthConnection).where(OAuthConnection.app_id == app_id))
        await s.execute(delete(OAuthApp).where(OAuthApp.id == app_id))
        await s.commit()


@pytest.mark.parametrize("extra", [{}, {"password": OWNERS}, {"password": "wrong"}, {"new_password": "another-one"}])
async def test_a_verified_account_is_never_signed_in_nor_changed(world, extra):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, OWNERS)
    await browser.post(PATH, token=token)
    browser.http.cookies.clear()
    response = await browser.post(PATH, token=token, **extra)
    assert (response.status_code, response.json()) == (200, {"status": "already_verified"})
    assert "set-cookie" not in response.headers
    assert await world.login(email, OWNERS) == 200
    assert world.welcome_emails == [email]


async def test_expired_and_forged_links(world):
    email = world.email()
    user_id = str(await world.add(email, hashed_password="x"))
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    cases = {
        _signed(sub=email, uid=user_id, exp=past): "TOKEN_EXPIRED",
        _signed(sub=email, uid=user_id, type="password_reset"): "TOKEN_INVALID",
        _signed(sub=email, uid="not-an-id"): "TOKEN_INVALID",
        _signed(sub=email, uid=None): "TOKEN_INVALID",
        _signed(sub="other@example.com", uid=user_id): "TOKEN_INVALID",
        create_signup_cookie(uuid.UUID(user_id), "x"): "TOKEN_INVALID",
        jwt.encode({"sub": email, "uid": user_id, "type": "email_verification"}, "guess", algorithm=ALGORITHM):
            "TOKEN_INVALID",
        "garbage": "TOKEN_INVALID",
    }
    for token, code in cases.items():
        response = await world.browser().post(PATH, token=token, new_password=OWNERS)
        assert (response.status_code, _code(response)) == (400, code)
    assert not (await world.user(email)).verified


async def test_a_link_does_not_open_an_account_made_again_with_the_same_address(world):
    email = world.email()
    token = await world.browser().sign_up(email, OWNERS)
    await world.remove([email])
    gone = await world.browser().post(PATH, token=token, new_password=OWNERS)
    assert (gone.status_code, _code(gone)) == (400, "TOKEN_INVALID")
    await world.browser().sign_up(email, STRANGERS)
    again = await world.browser().post(PATH, token=token, new_password=OWNERS)
    assert (again.status_code, _code(again)) == (400, "TOKEN_INVALID")
    assert not (await world.user(email)).verified


async def test_a_link_sent_before_this_release_follows_the_same_rules(world):
    email, browser = world.email(), world.browser()
    await browser.sign_up(email, OWNERS)
    old = _signed(sub=email)
    assert _code(await world.browser().post(PATH, token=old)) == "PASSWORD_REQUIRED"
    assert (await world.browser().post(PATH, token=old, password="wrong")).status_code == 401
    _signed_in(await browser.post(PATH, token=old))
    assert (await world.browser().post(PATH, token=old)).json() == {"status": "already_verified"}
    unknown = await world.browser().post(PATH, token=_signed(sub="nobody@example.com"), new_password=OWNERS)
    assert _code(unknown) == "TOKEN_INVALID"


async def test_opening_the_address_changes_nothing(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, OWNERS)
    for method, status in (("GET", 410), ("HEAD", 405)):
        response = await browser.http.request(method, f"/api/v1/auth{PATH}", params={"token": token})
        assert response.status_code == status
        assert "set-cookie" not in response.headers
        if method == "GET":  # the page of the earlier release shows this message
            assert response.json()["detail"]["error"] == {
                "code": "GONE", "message": "Reload this page in a minute.", "detail": {},
            }
    assert not (await world.user(email)).verified


async def test_two_clicks_make_one_verification(world, request):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, OWNERS)
    if "postgres" in request.node.name:
        answers = await asyncio.gather(*(browser.post(PATH, token=token, password=OWNERS) for _ in range(2)))
    else:  # one shared SQLite connection: in turn, and the lock is checked below
        answers = [await browser.post(PATH, token=token, password=OWNERS) for _ in range(2)]
    assert sorted(list(a.json())[0] for a in answers) == ["redirect_url", "status"]
    assert world.welcome_emails == world.new_contacts == [email]


@pytest.mark.parametrize("with_id", [True, False])
async def test_the_row_is_locked(with_id):
    seen = []

    class Session:
        async def execute(self, stmt):
            seen.append(str(stmt.compile(dialect=postgresql.dialect())))
            return SimpleNamespace(scalar_one_or_none=lambda: None)

    token = create_verification_token("a@b.co", uuid.uuid4()) if with_id else _signed(sub="a@b.co")
    with pytest.raises(auth_service.HTTPException):
        await auth_service.verify_email(token, Session())
    assert "FOR UPDATE" in seen[0]


@pytest.mark.parametrize("password,status", [("x" * 72, 200), ("x" * 73, 422), ("é" * 37, 422), ("x" * 7, 422)])
async def test_register_password_length(world, password, status):
    response = await world.browser().post("/register", email=world.email(), password=password)
    assert response.status_code == status
    if len(password.encode()) > 72:
        assert "password_too_long" in response.json()["detail"][0]["msg"]


# ── Around it ─────────────────────────────────────────────────────────────────

async def test_an_email_is_found_whatever_its_case(world):
    email, browser = world.email("Mixed.Case"), world.browser()
    token = await browser.sign_up(email, OWNERS)
    taken = await world.browser().post("/register", email=email.lower(), password=STRANGERS)
    assert (taken.status_code, _code(taken)) == (400, "EMAIL_ALREADY_EXISTS")
    assert "set-cookie" not in taken.headers
    await world.browser().post("/resend-verification", email=email.lower())
    assert [to for to, _ in world.emails] == [email, email]
    _signed_in(await browser.post(PATH, token=token))
    assert await world.login(email.lower(), OWNERS) == 200


async def test_of_two_addresses_that_differ_by_case_the_one_as_typed_signs_in(world):
    lower = world.email("twice")
    upper = lower.replace("twice", "TWICE")
    await world.add(upper, hashed_password=auth_service._hash_password(STRANGERS))
    await world.add(lower, hashed_password=auth_service._hash_password(OWNERS), verified=True)
    try:
        assert await world.login(lower, OWNERS) == 200
        assert await world.login(upper, STRANGERS) == 403
        assert await world.login(lower.replace("twice", "Twice"), OWNERS) == 200
    finally:
        await world.remove([upper])


async def test_a_login_finds_the_account_that_has_a_password(world):
    google = world.email("bob")
    typed = google.replace("bob", "Bob")
    await world.add(typed, hashed_password=auth_service._hash_password(OWNERS), verified=True)
    await world.add(google, google_sub=uuid.uuid4().hex, verified=True)
    try:
        assert [await world.login(e, OWNERS) for e in (google, typed)] == [200, 200]
        assert await world.login(google, STRANGERS) == 401
    finally:
        await world.remove([typed])


async def test_an_address_outside_ascii_is_found(world):
    # SQLite lowers ASCII only, so this fails unless the stored spelling counts too.
    email = world.email("\u00c9lodie")
    await world.add(email, hashed_password=auth_service._hash_password(OWNERS), verified=True)
    assert await world.login(email, OWNERS) == 200
    assert _code(await world.browser().post("/register", email=email, password=STRANGERS)) == "EMAIL_ALREADY_EXISTS"


def _detail(response) -> dict:
    return response.json()["detail"]["error"]["detail"]


async def test_a_taken_address_says_whether_it_still_waits_for_its_owner(world):
    email, browser = world.email(), world.browser()
    token = await browser.sign_up(email, STRANGERS)
    waiting = await world.browser().post("/register", email=email, password=OWNERS)
    assert (waiting.status_code, _code(waiting)) == (400, "EMAIL_ALREADY_EXISTS")
    assert _detail(waiting) == {"awaiting_confirmation": True}
    _signed_in(await browser.post(PATH, token=token))
    taken = await world.browser().post("/register", email=email, password=OWNERS)
    assert (taken.status_code, _code(taken), _detail(taken)) == (400, "EMAIL_ALREADY_EXISTS", {})


async def test_two_sign_ups_at_once_make_one_account(world, request, monkeypatch):
    email = world.email("Twins")
    if "postgres" in request.node.name:
        try:
            answers = await asyncio.gather(*(
                world.browser().post("/register", email=e, password=OWNERS) for e in (email, email.lower())
            ))
            assert sorted(a.status_code for a in answers) == [200, 400]
        finally:
            await world.remove([email.lower()])
        return
    # One shared SQLite connection: the first look finds nothing, as if the other came a moment later.
    await world.browser().sign_up(email, STRANGERS)
    real, looks = auth_service._user_by_email, []

    def _too_early(address, **options):
        looks.append(address)
        return real("nobody@example.com" if len(looks) == 1 else address, **options)

    monkeypatch.setattr(auth_service, "_user_by_email", _too_early)
    late = await world.browser().post("/register", email=email, password=OWNERS)
    assert (late.status_code, _code(late)) == (400, "EMAIL_ALREADY_EXISTS")
    assert _detail(late) == {"awaiting_confirmation": True}
    assert "set-cookie" not in late.headers and len(world.emails) == 1


async def test_sign_ups_for_one_address_wait_for_each_other():
    seen = []

    class Session:
        def get_bind(self):
            return SimpleNamespace(dialect=postgresql.dialect())

        async def execute(self, stmt, values=None):
            seen.append((str(stmt), values))
            return SimpleNamespace(scalar_one_or_none=lambda: User(email="bob@example.com", verified=True))

    for email in ("Bob@example.com", "bob@example.com"):
        with pytest.raises(auth_service.HTTPException):
            await auth_service.register_user(email, OWNERS, Session())
    locks = [(s, v) for s, v in seen if "pg_advisory_xact_lock" in s]
    assert len(locks) == 2 and locks[0] == locks[1] and seen[0] == locks[0]


@pytest.mark.parametrize("password", [STRANGERS, "x" * 73, "\u00e9" * 60])
async def test_every_refused_login_takes_the_time_of_one_check(world, password):
    known = world.email()
    await world.add(known, hashed_password=auth_service._hash_password(OWNERS), verified=True)
    real = auth_service._bcrypt.checkpw
    for email in (known, world.email()):
        done = []

        def _count(*args):
            answer = real(*args)  # one that refuses at once is not counted
            done.append(answer)
            return answer

        with patch.object(auth_service._bcrypt, "checkpw", _count):
            assert await world.login(email, password) == 401
        assert len(done) == 1


async def test_resend_to_a_verified_account_sends_nothing(world):
    waiting, verified, browser = world.email(), world.email(), world.browser()
    await browser.sign_up(waiting, OWNERS)
    await world.add(verified, hashed_password="x", verified=True)
    world.emails.clear()
    answers = [
        await browser.post("/resend-verification", email=e) for e in (waiting, verified, "nobody@example.com")
    ]
    assert [to for to, _ in world.emails] == [waiting]
    assert len({(a.status_code, a.text) for a in answers}) == 1


async def test_resend_answers_before_the_email_is_sent(world, monkeypatch):
    email, browser = world.email(), world.browser()
    await browser.sign_up(email, OWNERS)
    may_send, answered = asyncio.Event(), []

    async def _slow(user_id, to):
        await may_send.wait()
        answered.append(to)
        return True

    monkeypatch.setattr(auth_service, "_send_verification", _slow)
    response = await asyncio.wait_for(
        browser.http.post("/api/v1/auth/resend-verification", json={"email": email}), timeout=5
    )
    assert response.status_code == 200 and answered == []
    may_send.set()
    await asyncio.gather(*auth_service._background_tasks)
    assert answered == [email]


async def test_a_resend_that_failed_can_be_asked_again_at_once(world, monkeypatch):
    email, browser, tries = world.email(), world.browser(), []
    await browser.sign_up(email, OWNERS)

    def _down_once(to, token):
        tries.append(to)
        if len(tries) == 1:
            raise RuntimeError("down")

    monkeypatch.setattr(auth_service, "send_verification_email", _down_once)
    for _ in range(3):
        assert (await browser.post("/resend-verification", email=email)).status_code == 200
    assert tries == [email, email]  # the third is inside the minute of the second


async def test_resend_waits_a_minute_per_address(world, monkeypatch):
    first, second, browser = world.email(), world.email(), world.browser()
    await browser.sign_up(first, OWNERS)
    await browser.sign_up(second, OWNERS)
    world.emails.clear()
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(auth_service, "time", SimpleNamespace(monotonic=lambda: clock.now))
    answers = [await browser.post("/resend-verification", email=e) for e in (first, first.upper(), second)]
    assert [to for to, _ in world.emails] == [first, second]
    assert len({(a.status_code, a.text) for a in answers}) == 1
    clock.now += 60
    await browser.post("/resend-verification", email=first)
    assert [to for to, _ in world.emails] == [first, second, first]


@pytest.mark.parametrize("app_url,name", [
    ("https://www.example.com", "__Host-signup_browser"),
    ("http://localhost:3000", "signup_browser"),
])
async def test_the_sign_up_cookie(world, monkeypatch, app_url, name):
    """Only the API's own host sets and reads it, so a sibling subdomain cannot plant one."""
    monkeypatch.setattr(settings, "APP_URL", app_url)
    monkeypatch.setattr(settings, "COOKIE_DOMAIN", ".test")
    email, browser = world.email(), world.browser()
    browser.http.base_url = app_url.split("/")[0] + "//api.test"
    response = await browser.post("/register", email=email, password=OWNERS)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{name}=")
    parts = cookie.lower().split("; ")
    assert {"httponly", "samesite=lax", "max-age=86400", "path=/"} <= set(parts)
    assert "domain" not in cookie.lower()
    assert ("secure" in parts) is app_url.startswith("https")
    user = await world.user(email)
    assert decode_signup_cookie(browser.http.cookies[name]) == (str(user.id), password_fingerprint(user.hashed_password))

    done = await browser.post(PATH, token=world.emails[-1][1])
    assert done.json() == {"redirect_url": "/onboarding"}
    assert name not in browser.http.cookies
    (gone,) = [c for c in done.headers.get_list("set-cookie") if c.startswith(f"{name}=")]
    assert "max-age=0" in gone.lower() and "domain" not in gone.lower()
    assert ("secure" in gone.lower()) is app_url.startswith("https")


@pytest.mark.parametrize("how", ["signature", "expired", "type"])
async def test_a_sign_up_cookie_that_is_not_valid_is_none(world, how):
    email = world.email()
    token = await world.browser().sign_up(email, STRANGERS)
    user = await world.user(email)
    good = {
        "sub": str(user.id),
        "type": "signup_browser",
        "pwf": password_fingerprint(user.hashed_password),
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    bad = {"expired": {"exp": datetime.now(timezone.utc) - timedelta(minutes=1)}, "type": {"type": "password_reset"}}

    async def _try(claims, key):
        browser = world.browser()
        browser.http.cookies.set(signup_cookie_name(), jwt.encode(claims, key, algorithm=ALGORITHM))
        return await browser.post(PATH, token=token)

    refused = await _try(good | bad.get(how, {}), "guess" if how == "signature" else settings.JWT_SECRET)
    assert (refused.status_code, _code(refused)) == (403, "PASSWORD_REQUIRED")
    assert not (await world.user(email)).verified
    # The same cookie made well is taken, so the refusal is for the reason named.
    _signed_in(await _try(good, settings.JWT_SECRET))


async def test_neither_the_link_nor_the_cookie_passes_for_a_session(world):
    email, browser = world.email(), world.browser()
    link = await browser.sign_up(email, OWNERS)
    cookie = browser.http.cookies[signup_cookie_name()]

    async def _call(value, method, path, **body):
        async with AsyncClient(transport=ASGITransport(app=world.api), base_url="https://api.test") as http:
            return await http.request(
                method, f"/api/v1/auth{path}", json=body or None, headers={"Cookie": f"session={value}"}
            )

    for value in (link, cookie, _signed(sub=email)):
        for call in (("POST", "/complete-onboarding"), ("PATCH", "/onboarding-step")):
            refused = await _call(value, *call, **({"step": 2} if call[0] == "PATCH" else {}))
            assert (refused.status_code, _code(refused)) == (401, "INVALID_TOKEN")
    session = (await browser.post(PATH, token=link)).cookies["session"]
    assert (await _call(session, "POST", "/complete-onboarding")).status_code == 200
    # Nor does one of the two pass for the other.
    assert decode_signup_cookie(link) is None


async def test_a_failed_email_logs_no_token(world, monkeypatch, caplog):
    tokens = []

    def _down(to, token):
        tokens.append(token)
        raise RuntimeError(f"refused {token}")

    monkeypatch.setattr(auth_service, "send_verification_email", _down)
    caplog.set_level(logging.DEBUG)
    response = await world.browser().post("/register", email=world.email(), password=OWNERS)
    assert response.status_code == 200
    assert "Failed to send verification email" in caplog.text
    assert tokens[0] not in caplog.text and OWNERS not in caplog.text


_REPORTS = """
import asyncio, json, uuid
import sentry_sdk
from sentry_sdk.transport import Transport

reports = []

class Kept(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            reports.append(json.dumps(item.payload.json, default=str) if item.payload.json else str(item.get_bytes()))

real_init = sentry_sdk.init
# The app keeps the variables of frames out of every report. Here they are in, to see that the mark alone is enough.
sentry_sdk.init = lambda **options: real_init(
    **{**options, "transport": Kept, "traces_sample_rate": 1.0, "include_local_variables": True})

import httpx
from app import main
from app.core.security import create_password_reset_token, create_verification_token
from app.db.connection import get_session
from app.routers import auth
from app.services import auth_service

RESET = create_password_reset_token(uuid.uuid4(), "hash")
LINK, SECRET = create_verification_token("a@example.com", uuid.uuid4()), "SECRET_PASSWORD"

class Breaks:
    def get_bind(self):
        raise RuntimeError("the database breaks")
    async def execute(self, *_, **__):
        raise RuntimeError("the database breaks")

async def _breaking():
    yield Breaks()

async def _broken():
    raise RuntimeError("the session breaks")
    yield

async def _no_mark():
    pass

async def _crash(*_, **__):
    raise RuntimeError("google breaks")

auth_service.verify_google_id_token = _crash
who = {"email": "a@example.com"}
CALLS = {
    "register": {**who, "password": SECRET},
    "login": {**who, "password": SECRET},
    "forgot-password": who,
    "resend-verification": who,
    "reset-password": {"token": RESET, "password": SECRET},
    "verify-email": {"token": LINK, "new_password": SECRET},
    "google": {"id_token": SECRET},
}

async def run():
    seen, codes = {}, []
    overrides = main.app.dependency_overrides
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        async def post(name, body):
            codes.append((await http.post(f"/api/v1/auth/{name}", json=body)).status_code)
            sentry_sdk.flush()
            found = list(reports)
            reports.clear()
            return found
        for name, body in CALLS.items():
            for way, session in (("session", _broken), ("route", _breaking)):
                overrides[get_session] = session
                seen[f"{name} {way}"] = await post(name, body)
        # The same crash without the mark, to see that a leak would be found.
        overrides[auth._private] = _no_mark
        unmarked = {name: await post(name, CALLS[name]) for name in ("register", "verify-email")}
    return seen, codes, unmarked

def holds(found, text):
    return any(text in r for r in found)

seen, codes, unmarked = asyncio.run(run())
print(json.dumps({
    "codes": sorted(set(codes)), "calls": len(codes),
    "leaks": [n for n, found in seen.items() if any(holds(found, text) for text in (LINK, RESET, SECRET))],
    "silent": [n for n, found in seen.items() if not holds(found, "RuntimeError")],
    "unmarked": [holds(unmarked["register"], SECRET), holds(unmarked["verify-email"], SECRET), holds(unmarked["verify-email"], LINK)],
}))
"""


def test_error_reports_hold_neither_a_token_nor_a_password():
    """With the real SDK: every route here that takes one, wherever it breaks."""
    ran = subprocess.run(
        [sys.executable, "-c", _REPORTS], cwd=BACKEND, capture_output=True, text=True, encoding="utf-8", timeout=180,
        env={**os.environ, "PYTHONUTF8": "1", "SENTRY_DSN": "http://key@127.0.0.1:9/1", "GEMINI_API_KEY": "none",
             "DATABASE_URL": "postgresql+asyncpg://nobody:none@127.0.0.1:9/none"},
    )
    assert ran.returncode == 0, ran.stderr[-3000:]
    seen = json.loads(ran.stdout.strip().splitlines()[-1])
    assert (seen["leaks"], seen["silent"]) == ([], [])
    assert (seen["calls"], seen["codes"]) == (16, [500])
    assert seen["unmarked"] == [True, True, True]


@patch("app.integrations.email.resend.Emails.send")
def test_the_email_says_what_to_do_when_it_was_not_you(send):
    send_verification_email("user@example.com", "tok.en")
    html = send.call_args[0][0]["html"]
    assert "If you did not sign up, ignore this email." in html
    assert "Open the link below, then select Confirm your email. The link works for 24 hours." in html
    assert send.call_args[0][0]["subject"] == "Confirm your email"
    assert f'href="{settings.APP_URL}/verify-email/confirm?token=tok.en"' in html
    assert "erify" not in html.replace("/verify-email/", "")
    assert "—" not in html
