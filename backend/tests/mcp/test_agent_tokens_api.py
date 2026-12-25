"""``/account/agent-tokens``: a person makes, lists and revokes access tokens."""
import asyncio
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select

from app.core.security import (
    create_agent_session_token,
    create_password_reset_token,
    create_session_token,
    decode_session_token,
    password_fingerprint,
    session_credential,
)
from app.db.repositories.agent_tokens import MAX_ACTIVE_TOKENS, hash_token, looks_like_agent_token
from app.db.repositories.models import AgentToken, User, utcnow
from app.integrations.google_identity import GoogleIdentity
from app.services import auth_service
from app.services.account_service import wipe_user

URL = "/api/v1/account/agent-tokens"


async def _make(world, user_id, **body):
    return await world.http.post(URL, json={"name": "Claude", "scope": "draft", **body}, headers=await world.session(user_id))


async def test_a_new_token_is_shown_once_and_works(world):
    user_id = await world.user()
    made = await _make(world, user_id, scope="full", expires_in_days=30)
    assert made.status_code == 201 and made.headers["cache-control"] == "no-store"
    token = made.json()["token"]
    assert looks_like_agent_token(token) and made.json()["expires_at"]
    listed = await world.http.get(URL, headers=await world.session(user_id))
    assert token not in listed.text and hash_token(token) not in listed.text
    assert [(t["name"], t["scope"]) for t in listed.json()["items"]] == [("Claude", "full")]
    async with world.sessions() as s:
        row = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalar_one()
    assert row.token_hash == hash_token(token)
    assert token not in [getattr(row, c.key) for c in AgentToken.__table__.columns]
    assert (await world.call("list_clients", token)).data["clients"] == []


async def test_a_name_alone_gives_a_draft_token_for_90_days(world):
    user_id = await world.user()
    made = await world.http.post(URL, json={"name": "Claude"}, headers=await world.session(user_id))
    assert made.status_code == 201 and made.json()["scope"] == "draft"
    async with world.sessions() as s:
        row = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id))).scalar_one()
    assert row.scope == "draft"
    assert timedelta(days=89, hours=23) < row.expires_at - utcnow() <= timedelta(days=90)


async def test_the_owner_revokes_it_and_nobody_else_can(world):
    user_id, other = await world.user(), await world.user()
    made = (await _make(world, user_id)).json()
    theirs = await world.http.delete(f"{URL}/{made['id']}", headers=await world.session(other))
    missing = await world.http.delete(f"{URL}/{uuid.uuid4()}", headers=await world.session(other))
    assert theirs.status_code == missing.status_code == 404 and theirs.json() == missing.json()
    assert (await world.call("list_clients", made["token"])).status == 200
    for _ in range(2):
        assert (await world.http.delete(f"{URL}/{made['id']}", headers=await world.session(user_id))).status_code == 204
    assert (await world.rpc("ping", token=made["token"])).status == 401


async def test_an_access_token_cannot_manage_access_tokens(world):
    token = await world.token(await world.user())
    for headers in ({"Authorization": f"Bearer {token}"}, {"Cookie": f"session={token}"}, {}):
        assert (await world.http.get(URL, headers=headers)).status_code == 401
        assert (await world.http.post(URL, json={"name": "a", "scope": "full"}, headers=headers)).status_code == 401


@pytest.mark.parametrize("body", [
    {"name": ""}, {"name": "   "}, {"name": "x" * 500}, {"scope": "admin"}, {"expires_in_days": 0}, {"expires_in_days": 100_000},
])
async def test_wrong_input_is_refused(world, body):
    assert (await _make(world, await world.user(), **body)).status_code == 422


async def test_an_unverified_user_gets_none(world):
    reply = await _make(world, await world.user(verified=False))
    assert reply.status_code == 403 and reply.json()["detail"]["error"]["code"] == "EMAIL_NOT_VERIFIED"


async def test_a_deleted_account_gets_none_and_keeps_none(world):
    user_id = await world.user()
    await world.token(user_id)
    async with world.sessions() as s:
        await wipe_user(s, user_id)
        await s.commit()
        left = (await s.execute(
            select(func.count()).select_from(AgentToken).where(AgentToken.user_id == user_id)
        )).scalar_one()
    assert left == 0
    async with world.sessions() as s:
        still_there = await s.get(User, user_id)
    if still_there is not None:
        assert (await _make(world, user_id)).status_code == 404


async def test_the_number_of_active_tokens_is_limited(world):
    user_id = await world.user()
    for _ in range(MAX_ACTIVE_TOKENS):
        await world.token(user_id)
    reply = await _make(world, user_id)
    assert reply.status_code == 409 and reply.json()["detail"]["error"]["code"] == "TOKEN_LIMIT_REACHED"
    async with world.sessions() as s:
        row = (await s.execute(select(AgentToken).where(AgentToken.user_id == user_id).limit(1))).scalar_one()
        row.revoked_at = utcnow()
        await s.commit()
    assert (await _make(world, user_id)).status_code == 201


async def test_making_tokens_is_rate_limited(world):
    user_id = await world.user()
    codes = [(await _make(world, user_id)).status_code for _ in range(11)]
    assert codes == [201] * 10 + [429]


async def test_two_at_once_cannot_both_take_the_last_place(world):
    if not world.is_postgres:
        pytest.skip("the row lock is a Postgres one")
    user_id = await world.user()
    for _ in range(MAX_ACTIVE_TOKENS - 1):
        await world.token(user_id)
    replies = await asyncio.gather(*(_make(world, user_id) for _ in range(2)))
    assert sorted(r.status_code for r in replies) == [201, 409]


# ── Which browser sessions may make one ──────────────────────────────────────

OLD, NEW = "old-password-1", "new-password-1"


@pytest.fixture(autouse=True)
def _no_mail(monkeypatch):
    for name in ("_schedule_add_contact", "_schedule_welcome_email", "_schedule_password_reset_email"):
        monkeypatch.setattr(auth_service, name, MagicMock())


async def _post(world, path, body, headers=None):
    reply = await world.http.request("PATCH" if path.endswith("step") else "POST", "/api/v1" + path, json=body, headers=headers)
    world.http.cookies.clear()  # each request names its own session
    return reply


def _cookie(reply) -> dict:
    assert reply.status_code == 200, reply.text
    return {"Cookie": f"session={reply.cookies['session']}"}


async def _create(world, session):
    return await _post(world, "/account/agent-tokens", {"name": "Claude"}, session)


async def _person(world):
    user_id = await world.user(hashed_password=auth_service._hash_password(OLD))
    async with world.sessions() as s:
        user = await s.get(User, user_id)
    signed_in = _cookie(await _post(world, "/auth/login", {"email": user.email, "password": OLD}))
    return user, signed_in


async def _refused(world, session):
    reply = await _create(world, session)
    assert reply.status_code == 403
    error = reply.json()["detail"]["error"]
    assert (error["code"], error["message"]) == ("SIGN_IN_AGAIN", "Sign in again to create a token.")
    # Nothing else changes for that session.
    assert (await world.http.get(URL, headers=session)).status_code == 200


async def test_a_session_from_before_a_reset_makes_no_token(world):
    user, before = await _person(world)
    made = await _create(world, before)
    assert made.status_code == 201
    link = create_password_reset_token(user.id, user.hashed_password)
    after = _cookie(await _post(world, "/auth/reset-password", {"token": link, "password": NEW}))
    # The reset revoked the token, and the old browser cannot make another.
    assert (await world.rpc("ping", token=made.json()["token"])).status == 401
    await _refused(world, before)
    # Nor does it become a new session by way of a route that refreshes it.
    for path, body in (("/auth/onboarding-step", {"step": 2}), ("/auth/complete-onboarding", None)):
        await _refused(world, _cookie(await _post(world, path, body, before)))
        assert (await _create(world, _cookie(await _post(world, path, body, after)))).status_code == 201
    assert (await _create(world, after)).status_code == 201
    signed_in = _cookie(await _post(world, "/auth/login", {"email": user.email, "password": NEW}))
    assert (await _create(world, signed_in)).status_code == 201


async def test_a_session_without_the_claim_makes_no_token(world):
    """Sessions from before the claim, and the ones made for an agent's own calls."""
    user_id = await world.user()
    old = create_session_token(user_id, "a@example.com", "agency", True, credential=None)
    assert "cred" not in decode_session_token(old)
    for session in (old, create_agent_session_token(user_id)):
        await _refused(world, {"Cookie": f"session={session}"})
        refreshed = await _post(world, "/auth/onboarding-step", {"step": 2}, {"Cookie": f"session={session}"})
        await _refused(world, _cookie(refreshed))


async def test_a_google_account_makes_tokens_until_a_password_is_set(world, monkeypatch):
    user_id = await world.user(hashed_password=None, google_sub=f"google-{uuid.uuid4().hex}")
    async with world.sessions() as s:
        user = await s.get(User, user_id)
    identity = AsyncMock(return_value=GoogleIdentity(user.google_sub, user.email, True))
    monkeypatch.setattr(auth_service, "verify_google_id_token", identity)
    sign_in = {"id_token": "signed by Google"}
    session = _cookie(await _post(world, "/auth/google", sign_in))
    assert (await _create(world, session)).status_code == 201
    async with world.sessions() as s:
        (await s.get(User, user_id)).hashed_password = auth_service._hash_password(NEW)
        await s.commit()
    await _refused(world, session)
    assert (await _create(world, _cookie(await _post(world, "/auth/google", sign_in)))).status_code == 201


async def test_changing_the_password_keeps_the_tokens_and_this_browser(world):
    """Only a reset revokes tokens: here the person is signed in and knows the old password."""
    _, session = await _person(world)
    token = (await _create(world, session)).json()["token"]
    changed = await _post(world, "/account/password", {"current_password": OLD, "new_password": NEW}, session)
    assert (await world.rpc("ping", token=token)).status == 200
    assert (await _create(world, _cookie(changed))).status_code == 201
    await _refused(world, session)


def test_the_claim_is_no_reset_fingerprint_and_never_the_hash():
    stored = "$2b$12$abcdefghijklmnopqrstuv"
    claim = session_credential(stored)
    assert claim not in (password_fingerprint(stored), session_credential(stored + "x"), session_credential(None))
    assert stored not in claim and session_credential(None) == session_credential("")
