"""A GitHub installation opens repositories, and its number comes from the browser:
connecting one that another account uses is refused. On a real database."""
import json
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.core.security import encrypt_credential
from app.db.repositories.models import Client, PlatformConnection, User
from app.routers import publishing
from app.routers.publishing import GitHubConnectRequest, connect_github
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)


def _number() -> str:
    return str(uuid.uuid4().int)[:15].replace("0", "1")


@pytest.fixture
def github(monkeypatch):
    token = AsyncMock(return_value={"token": "ghs_x", "expires_at": "2026-12-24T13:00:00Z"})
    monkeypatch.setattr(publishing.github_integration, "get_installation_token", token)
    return token


async def _person(session, seeded, installation_id=None, credential=None):
    user = User(email=f"gh-{uuid.uuid4().hex}@example.com", verified=True, github_installation_id=installation_id)
    session.add(user)
    await session.flush()
    seeded.append(user.id)
    client = Client(user_id=user.id, name="Acme")
    session.add(client)
    await session.flush()
    if credential is not None:
        session.add(PlatformConnection(client_id=client.id, platform="github_pages", encrypted_credentials=credential))
    await session.commit()
    return user.id, client.id


async def _connect(session, person, number):
    user_id, client_id = person
    return await connect_github(client_id, GitHubConnectRequest(installation_id=number), {"user_id": str(user_id)}, session)


async def _refused(session, person, number, github):
    with pytest.raises(HTTPException) as refused:
        await _connect(session, person, number)
    assert refused.value.status_code == 409
    assert refused.value.detail["error"]["code"] == "GITHUB_INSTALLATION_IN_USE"
    github.assert_not_awaited()  # GitHub is not even asked for a key
    assert await session.scalar(select(User.github_installation_id).where(User.id == person[0])) is None


async def test_another_accounts_installation_cannot_be_connected(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    async with sessions() as session:
        await _person(session, seeded, installation_id=number)
        stranger = await _person(session, seeded)
        await _refused(session, stranger, number, github)
        await _refused(session, stranger, f"00{number}", github)


async def test_an_installation_only_a_connection_knows_is_protected_too(db, github):  # noqa: F811
    sessions, seeded = db
    older, newer = _number(), _number()
    async with sessions() as session:
        await _person(session, seeded, credential="not readable")
        kept = encrypt_credential(json.dumps({"installation_id": older, "installation_token": "t"}))
        await _person(session, seeded, installation_id=newer, credential=kept)
        await _refused(session, await _person(session, seeded), older, github)


async def test_the_owner_connects_and_connects_again(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    async with sessions() as session:
        owner = await _person(session, seeded)
        assert (await _connect(session, owner, number))["connected"] is True
        assert (await _connect(session, owner, number))["connected"] is True
        assert await session.scalar(select(User.github_installation_id).where(User.id == owner[0])) == number


@pytest.mark.parametrize("number", ["", "12a", "-1", " 1", "\u0661\u0662", "1" * 21])
def test_only_plain_numbers_are_taken(number):
    with pytest.raises(ValidationError):
        GitHubConnectRequest(installation_id=number)
