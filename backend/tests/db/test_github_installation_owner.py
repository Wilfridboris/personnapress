"""A GitHub installation opens repositories, and its number comes from the browser:
connecting one that another account uses is refused, and so is a number we do not know
that was not installed just now, in the same words. These are the rules while GitHub's sign-in is off (no
GITHUB_APP_CLIENT_SECRET); test_github_sign_in.py has the rules with it. On a real database."""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.core.exceptions import PlatformError
from app.core.security import encrypt_credential
from app.db.repositories.models import Client, PlatformConnection, User
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)
from tests.mcp.real_app import router

# A copy of its own: loading the router here would keep the real rate limiter for the router tests.
publishing = router("publishing")
GitHubConnectRequest = publishing.GitHubConnectRequest
connect_github = publishing.connect_github


def _number() -> str:
    return str(uuid.uuid4().int)[:15].replace("0", "1")


@pytest.fixture
def github(monkeypatch):
    token = AsyncMock(return_value={"token": "ghs_x", "expires_at": "2026-12-24T13:00:00Z"})
    monkeypatch.setattr(publishing.github_integration, "get_installation_token", token)
    monkeypatch.setattr(publishing.settings, "GITHUB_APP_CLIENT_SECRET", "")
    _installed(monkeypatch, minutes_ago=5)
    return token


def _installed(monkeypatch, minutes_ago):
    created_at = AsyncMock(return_value=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago))
    monkeypatch.setattr(publishing.github_integration, "get_installation_created_at", created_at)
    return created_at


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


async def _connect(session, person, number, replace=False):
    user_id, client_id = person
    body = GitHubConnectRequest(installation_id=number, replace=replace)
    return await connect_github(client_id, body, {"user_id": str(user_id)}, session)


#: Word for word the same for every reason, so the answer says nothing about a number.
REFUSAL = {
    "code": "GITHUB_INSTALLATION_NOT_ACCEPTED",
    "message": "We could not confirm that this GitHub account is yours. Try again in a minute. If PersonPress was "
               "installed on it more than an hour ago, remove the app on GitHub and install it again. That cuts off "
               "every other connection that uses it. If it still does not work, write to support@personnapress.com.",
    "detail": {},
}


async def _refused(session, person, number, github):
    with pytest.raises(HTTPException) as refused:
        await _connect(session, person, number)
    assert (refused.value.status_code, refused.value.detail) == (403, {"error": REFUSAL})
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
        # Also when the account keeps the same number from before, never confirmed.
        with pytest.raises(HTTPException) as refused:
            await _connect(session, await _person(session, seeded, installation_id=number), number)
        assert refused.value.detail == {"error": REFUSAL}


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


async def test_an_unknown_number_must_be_installed_just_now(db, github, monkeypatch, caplog):  # noqa: F811
    sessions, seeded = db
    _installed(monkeypatch, minutes_ago=61)
    async with sessions() as session:
        person = await _person(session, seeded)
        with caplog.at_level(logging.WARNING):
            await _refused(session, person, _number(), github)
        assert "GITHUB_APP_CLIENT_SECRET" in caplog.text and "more than 1:00:00 ago" in caplog.text


async def test_a_number_github_does_not_know_is_refused_in_the_same_words(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    unknown = AsyncMock(side_effect=PlatformError("github", 404, "Not Found"))
    monkeypatch.setattr(publishing.github_integration, "get_installation_created_at", unknown)
    async with sessions() as session:
        await _refused(session, await _person(session, seeded), _number(), github)


async def test_two_colleagues_who_both_use_an_installation_connect_again(db, github, monkeypatch):  # noqa: F811
    """Each through their own connection, also when that connection is all they have."""
    sessions, seeded = db
    _installed(monkeypatch, minutes_ago=100_000)
    number = _number()
    kept = encrypt_credential(json.dumps({"installation_id": number, "installation_token": "t"}))
    async with sessions() as session:
        people = [await _person(session, seeded, installation_id=number, credential=kept) for _ in range(2)]
        for person in people:
            assert (await _connect(session, person, number))["connected"] is True


async def test_a_chosen_repository_stays_and_is_replaced_only_when_asked(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    kept = {"installation_id": number, "installation_token": "t", "repo_full_name": "acme/blog", "publish_path": "_posts"}
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number, credential=encrypt_credential(json.dumps(kept)))
        assert (await _connect(session, person, number))["account_identifier"] == "acme/blog"
        other = _number()
        with pytest.raises(HTTPException) as refused:
            await _connect(session, person, other)
        assert (refused.value.status_code, refused.value.detail["error"]["code"]) == (409, "GITHUB_CHOICE_REQUIRED")
        assert (await _connect(session, person, other, replace=True))["account_identifier"] is None


@pytest.mark.parametrize("known_from", ["account", "connection"])
async def test_a_number_the_person_already_uses_can_be_old(db, github, monkeypatch, known_from):  # noqa: F811
    sessions, seeded = db
    asked = _installed(monkeypatch, minutes_ago=100_000)
    number = _number()
    async with sessions() as session:
        if known_from == "account":
            person = await _person(session, seeded, installation_id=number)
        else:
            kept = encrypt_credential(json.dumps({"installation_id": number, "installation_token": "t"}))
            person = await _person(session, seeded, credential=kept)
        assert (await _connect(session, person, number))["connected"] is True
        asked.assert_not_awaited()


@pytest.mark.parametrize("number", ["", "12a", "-1", " 1", "\u0661\u0662", "1" * 21])
def test_only_plain_numbers_are_taken(number):
    with pytest.raises(ValidationError):
        GitHubConnectRequest(installation_id=number)
