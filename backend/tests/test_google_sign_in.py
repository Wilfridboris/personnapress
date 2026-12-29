"""POST /auth/google, which is public: only a token signed by Google for this app signs anybody in.

The keys are real, the signatures are checked by the real code; only the fetch of
Google's published keys is replaced. Runs on SQLite always and on Postgres when
``TEST_POSTGRES_URL`` is set.
"""
import base64
import http.client
import json
import logging
import subprocess
import sys
import time
import uuid
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import decode_session_token
from app.db.connection import get_session
from app.db.repositories.models import Subscription, User
from app.integrations import google_identity
from app.routers import auth
from app.services import auth_service
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)

CLIENT_ID = "our-app.apps.googleusercontent.com"
GOOGLE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
STRANGER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(key, kid: str) -> dict:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {"keys": [{**jwk, "kid": kid, "use": "sig", "alg": "RS256"}]}


def _claims(email: str, **changes) -> dict:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "azp": CLIENT_ID,
        "sub": str(uuid.uuid4().int)[:21],
        "email": email,
        "email_verified": True,
        "iat": now,
        "exp": now + 3600,
    } | changes
    return {k: v for k, v in claims.items() if v is not None}


def _token(email: str, key=GOOGLE, kid: str = "google-1", algorithm: str = "RS256", **changes) -> str:
    return jwt.encode(_claims(email, **changes), key, algorithm=algorithm, headers={"kid": kid})


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", CLIENT_ID)
    keys = google_identity._keys
    monkeypatch.setattr(keys, "fetch_data", lambda: _jwks(GOOGLE, "google-1"))
    for name in ("_schedule_add_contact", "_schedule_welcome_email"):
        monkeypatch.setattr(auth_service, name, lambda *a: None)
    return keys


@pytest.fixture
async def world(db, google):  # noqa: F811
    sessions, _ = db
    app = FastAPI()
    app.state.limiter = auth.limiter
    app.include_router(auth.router, prefix="/api/v1")

    async def _session():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = _session
    emails: list[str] = []

    class World:
        def email(self) -> str:
            emails.append(f"google-{uuid.uuid4().hex}@example.com")
            return emails[-1]

        async def add(self, email: str, **fields) -> uuid.UUID:
            async with sessions() as s:
                user = User(email=email, **{"verified": True, **fields})
                s.add(user)
                await s.commit()
                return user.id

        async def user(self, email: str) -> User | None:
            async with sessions() as s:
                return (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()

        async def post(self, path: str, body: dict):
            # Not a name imported above: test_password_reset.py loads the limiter again.
            auth.limiter.reset()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
                return await http.post(f"/api/v1/auth{path}", json=body)

        async def sign_in(self, token: str):
            return await self.post("/google", {"id_token": token})

    yield World()
    async with sessions() as s:
        ids = select(User.id).where(User.email.in_(emails))
        await s.execute(delete(Subscription).where(Subscription.user_id.in_(ids)))
        await s.execute(delete(User).where(User.email.in_(emails)))
        await s.commit()


def _signed_in_as(response) -> str:
    assert response.status_code == 200, response.text
    return decode_session_token(response.cookies["session"])["user_id"]


async def test_knowing_somebodys_email_address_signs_nobody_in(world):
    """The hole this file exists for: the old request body, sent by a stranger."""
    email = world.email()
    await world.add(email, hashed_password="x")
    told = {"google_sub": "evil", "email": email, "email_verified": True}
    for body in (told, told | {"id_token": ""}, told | {"id_token": "evil"}, told | {"id_token": None}):
        response = await world.post("/google", body)
        assert response.status_code in (401, 422), response.text
        assert "set-cookie" not in response.headers
    assert (await world.user(email)).google_sub is None


async def test_what_is_written_next_to_the_token_is_ignored(world):
    victim, own = world.email(), world.email()
    await world.add(victim)
    body = {"id_token": _token(own), "google_sub": "evil", "email": victim, "email_verified": True}
    signed_in = _signed_in_as(await world.post("/google", body))
    assert signed_in == str((await world.user(own)).id)
    assert (await world.user(victim)).google_sub is None


def _unsigned(email: str) -> str:
    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'none', 'kid': 'google-1'})}.{part(_claims(email))}."


def _signed_with_the_public_key(email: str) -> str:
    """The published key used as a shared secret, for a check that lets the token pick the algorithm."""
    import hashlib
    import hmac

    pem = GOOGLE.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def part(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    signed = ".".join(
        part(json.dumps(value).encode()) for value in ({"alg": "HS256", "kid": "google-1"}, _claims(email))
    )
    return f"{signed}.{part(hmac.new(pem, signed.encode(), hashlib.sha256).digest())}"


@pytest.mark.parametrize(
    "forge",
    [
        pytest.param(lambda e: _token(e, key=STRANGER), id="signed by somebody else"),
        pytest.param(lambda e: _token(e, key=STRANGER, kid="stranger-1"), id="unknown key"),
        pytest.param(_unsigned, id="not signed"),
        pytest.param(_signed_with_the_public_key, id="signed with the public key"),
        pytest.param(lambda e: _token(e)[:-8] + "AAAAAAAA", id="signature changed"),
        pytest.param(lambda e: _token(e, aud="other.apps.googleusercontent.com"), id="made for another app"),
        pytest.param(lambda e: _token(e, aud=None), id="made for no app"),
        pytest.param(lambda e: _token(e, iss="https://accounts.example.com"), id="another issuer"),
        pytest.param(lambda e: _token(e, iss=None), id="no issuer"),
        pytest.param(lambda e: _token(e, exp=int(time.time()) - 120), id="expired"),
        pytest.param(lambda e: _token(e, exp=None), id="never expires"),
        pytest.param(lambda e: _token(e, sub=None), id="no person"),
        pytest.param(lambda e: _token(e, sub=" "), id="empty person"),
        pytest.param(lambda e: _token("not an address"), id="no address"),
        pytest.param(lambda e: "a.b.c", id="not a token"),
    ],
)
async def test_a_token_google_did_not_make_for_us_is_refused(world, forge):
    email = world.email()
    await world.add(email)
    response = await world.sign_in(forge(email))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["error"]["code"] == "GOOGLE_SIGN_IN_INVALID"
    assert "set-cookie" not in response.headers
    assert (await world.user(email)).google_sub is None


@pytest.mark.parametrize("answer", [False, "false", None, 1, "yes"])
async def test_an_address_google_has_not_verified_is_refused(world, answer):
    email = world.email()
    await world.add(email)
    response = await world.sign_in(_token(email, email_verified=answer))
    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "EMAIL_NOT_VERIFIED"


@pytest.mark.parametrize("issuer", ["https://accounts.google.com", "accounts.google.com"])
async def test_a_new_person_gets_an_account_and_comes_back_to_it(world, issuer):
    email = world.email()
    sub = str(uuid.uuid4().int)[:21]
    first = _signed_in_as(await world.sign_in(_token(email, sub=sub, iss=issuer, email_verified="true")))
    user = await world.user(email)
    assert (str(user.id), user.google_sub, user.verified, user.hashed_password) == (first, sub, True, None)
    assert _signed_in_as(await world.sign_in(_token(email, sub=sub, iss=issuer))) == first


async def test_a_person_with_a_password_keeps_it_when_google_is_added(world):
    email = world.email()
    hashed = auth_service._hash_password("their own password")
    user_id = await world.add(email, hashed_password=hashed)
    assert _signed_in_as(await world.sign_in(_token(email))) == str(user_id)
    assert (await world.user(email)).hashed_password == hashed
    assert (await world.post("/login", {"email": email, "password": "their own password"})).status_code == 200


async def test_a_password_set_by_somebody_else_does_not_outlive_the_owners_sign_in(world):
    """Registered with a stranger's password and never verified, then the owner of the address arrives."""
    email = world.email()
    await world.add(email, hashed_password=auth_service._hash_password("the strangers"), verified=False)
    login = {"email": email, "password": "the strangers"}
    assert (await world.post("/login", login)).status_code == 403
    _signed_in_as(await world.sign_in(_token(email)))
    user = await world.user(email)
    assert user.verified and user.hashed_password is None
    assert (await world.post("/login", login)).status_code == 401


async def test_the_owners_sign_in_replaces_a_planted_google_account(world):
    email = world.email()
    user_id = await world.add(email, google_sub="evil")
    sub = str(uuid.uuid4().int)[:21]
    assert _signed_in_as(await world.sign_in(_token(email, sub=sub))) == str(user_id)
    assert (await world.user(email)).google_sub == sub


async def test_a_changed_google_address_still_finds_the_account(world):
    email, renamed = world.email(), world.email()
    sub = str(uuid.uuid4().int)[:21]
    user_id = await world.add(email, google_sub=sub)
    assert _signed_in_as(await world.sign_in(_token(renamed, sub=sub))) == str(user_id)
    assert await world.user(renamed) is None


async def test_without_our_client_id_nobody_gets_in(world, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    for token in (_token(world.email()), _token(world.email(), aud="")):
        response = await world.sign_in(token)
        assert response.status_code == 503
        assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "failure", [jwt.PyJWKClientConnectionError("down"), ConnectionResetError(), http.client.IncompleteRead(b"")]
)
async def test_when_googles_keys_are_out_of_reach_nobody_gets_in(world, google, monkeypatch, failure):
    def _down():
        raise failure

    monkeypatch.setattr(google, "fetch_data", _down)
    response = await world.sign_in(_token(world.email()))
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["code"] == "GOOGLE_SIGN_IN_UNAVAILABLE"


async def test_new_google_keys_are_picked_up(world, google, monkeypatch):
    _signed_in_as(await world.sign_in(_token(world.email())))
    monkeypatch.setattr(google, "fetch_data", lambda: _jwks(STRANGER, "google-2"))
    _signed_in_as(await world.sign_in(_token(world.email(), key=STRANGER, kid="google-2")))


async def test_a_refused_token_is_not_logged(world, caplog):
    caplog.set_level(logging.DEBUG)
    email = world.email()
    token = _token(email, key=STRANGER)
    await world.sign_in(token)
    assert "Google sign-in refused" in caplog.text
    assert token.split(".")[1] not in caplog.text and token.split(".")[2] not in caplog.text


async def test_a_key_google_withdraws_stops_working(world, google, monkeypatch):
    _signed_in_as(await world.sign_in(_token(world.email())))
    monkeypatch.setattr(google, "fetch_data", lambda: _jwks(STRANGER, "google-2"))
    assert (await world.sign_in(_token(world.email()))).status_code == 401


def test_error_reports_hold_no_google_token():
    """The settings of main.py, given to the real Sentry client (the tests replace it) in a process of its own."""
    source = (Path(__file__).parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    scrubber = "EventScrubber(denylist=[*DEFAULT_DENYLIST, *SECRET_NAMES], recursive=True)"
    assert f"event_scrubber={scrubber}" in source
    code = (
        "from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber\n"
        "from app.core.sentry import SECRET_NAMES\n"
        "event = {'request': {'data': {'id_token': 'signed-by-google'}}}\n"
        f"{scrubber}.scrub_event(event)\n"
        "print(repr(event['request']['data']['id_token']))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert "signed-by-google" not in done.stdout
