"""Connecting a YouTube channel (story 32-4), on a real database, against a stand-in for
Google that answers over httpx. No live call is ever made."""
import asyncio
import base64
import hashlib
import inspect
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import decrypt_credential, encrypt_credential
from app.db.repositories import platform_connections
from app.db.repositories.clients import delete_client
from app.db.repositories.models import Client, PlatformConnection, User
from app.integrations import youtube_auth
from app.services import account_service, youtube_connection
from app.workers import youtube_check
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)
from tests.db.test_campaign_posts_postgres import needs_postgres
from tests.mcp.real_app import router
from tests.mcp.test_startup import _python

publishing = router("publishing")

VERIFIER = "v" * 43
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
READ = "https://www.googleapis.com/auth/youtube.readonly"
BOTH = f"{UPLOAD} {READ}"
#: In every secret Google or we hand out here. It may never be seen outside the stored credential.
SECRET = "SECRET7f3a"
NOTHING_NEW = {"can_upload": True, "ask_made_for_kids": False, "channel_changed": False}


class FakeGoogle:
    def __init__(self):
        self.accounts = {"acme": ("UC-acme", "Acme Studio", "@acmestudio")}
        self.account = "acme"  # who signs in, and whose channel is read
        self.scope = BOTH
        self.lasting = True
        self.answers: dict[str, httpx.Response | Exception] = {}  # by path, instead of the real answer
        self.revoked: list[str] = []
        self.asked: list[str] = []
        self.sign_in: dict[str, str] = {}

    def visit(self, address):
        self.sign_in = {key: values[0] for key, values in parse_qs(urlsplit(address).query).items()}
        return f"code-{SECRET}"

    async def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.asked.append(path)
        assert SECRET not in str(request.url), "a secret in an address"
        sent = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        special = self.answers.get(path)
        if isinstance(special, Exception):
            raise special
        if special is not None:
            return special
        if path == "/revoke":
            assert request.method == "POST"
            self.revoked.append(sent["token"])
            return httpx.Response(200, json={})
        if path == "/token":
            assert (sent["client_id"], sent["client_secret"]) == ("yt-client", f"yt-{SECRET}")
            answer = {"access_token": f"access-{SECRET}-{self.account}", "expires_in": 3599, "scope": self.scope}
            if sent["grant_type"] == "refresh_token":
                self.account = sent["refresh_token"].rsplit("-", 1)[1]
                return httpx.Response(200, json={**answer, "access_token": f"access-{SECRET}-{self.account}"})
            challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest())
            if (
                sent["code"] != f"code-{SECRET}" or sent["redirect_uri"] != self.sign_in.get("redirect_uri")
                or challenge.decode().rstrip("=") != self.sign_in.get("code_challenge")
            ):
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": f"bad {SECRET}"})
            if self.lasting:
                answer["refresh_token"] = f"refresh-{SECRET}-{self.account}"
            return httpx.Response(200, json=answer)
        assert path == "/youtube/v3/channels"
        assert dict(request.url.params) == {"part": "snippet", "mine": "true"}
        account = request.headers["authorization"].removeprefix(f"Bearer access-{SECRET}-")
        channel = self.accounts.get(account)
        if channel is None:
            return httpx.Response(200, json={"kind": "youtube#channelListResponse"})
        snippet = {"title": channel[1], **({"customUrl": channel[2]} if channel[2] else {})}
        return httpx.Response(200, json={"items": [{"id": channel[0], "snippet": snippet}]})


@pytest.fixture
def google(monkeypatch, caplog):
    fake = FakeGoogle()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        youtube_auth.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(fake.answer), **kw)
    )
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_ID", "yt-client")
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", f"yt-{SECRET}")
    monkeypatch.setattr(settings, "APP_URL", "https://www.example.com")
    caplog.set_level(logging.INFO)
    yield fake
    assert SECRET not in caplog.text, "a secret in the log"


def on_postgres(test):
    """Row locks need a real one."""
    return needs_postgres(pytest.mark.parametrize("db", ["postgres"], indirect=True)(test))


async def _person(session, seeded):
    user = User(email=f"yt-{uuid.uuid4().hex}@example.com", verified=True)
    session.add(user)
    await session.flush()
    seeded.append(user.id)
    await session.commit()
    return await _client(session, user.id)


async def _client(session, user_id):
    client = Client(user_id=user_id, name="Acme")
    session.add(client)
    await session.commit()
    return user_id, client.id


def _me(person):
    return {"user_id": str(person[0])}


async def _start(session, person):
    body = publishing.YouTubeStartRequest(state="s" * 64, code_challenge=CHALLENGE)
    return (await publishing.start_youtube_sign_in(person[1], body, _me(person), session))["authorize_url"]


async def _connect(session, person, google, account="acme"):
    google.account = account
    code = google.visit(await _start(session, person))
    return await _callback(session, person, code)


async def _callback(session, person, code=f"code-{SECRET}"):
    body = publishing.YouTubeCallbackRequest(code=code, code_verifier=VERIFIER)
    return await inspect.unwrap(publishing.youtube_callback)(None, person[1], body, _me(person), session)


async def _answer(session, person, made_for_kids, channel_id=None):
    body = publishing.YouTubeSettingsPatch(made_for_kids=made_for_kids, channel_id=channel_id)
    return await publishing.patch_youtube_settings(person[1], body, _me(person), session)


async def _disconnect(session, person):
    return await publishing.delete_youtube_connection(person[1], _me(person), session)


async def _list(session, person):
    listed = await publishing.list_platform_connections(person[1], _me(person), session)
    assert SECRET not in json.dumps(listed)
    return listed


async def _card(session, person):
    return next(i for i in (await _list(session, person))["items"] if i["platform"] == "youtube")


async def _row(sessions, person):
    async with sessions() as session:
        return await session.scalar(select(PlatformConnection).where(
            PlatformConnection.client_id == person[1], PlatformConnection.platform == "youtube"
        ))


def _stored(row):
    return json.loads(decrypt_credential(row.encrypted_credentials))


async def _refused(call, status, code):
    with pytest.raises(HTTPException) as refused:
        await call
    error = refused.value.detail["error"]
    assert (refused.value.status_code, error["code"]) == (status, code)
    assert SECRET not in json.dumps(error)
    return error["message"]


# ── connect ──────────────────────────────────────────────────────────────────


async def test_the_start_gives_googles_address(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        url = urlsplit(await _start(session, await _person(session, seeded)))
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert {k: v[0] for k, v in parse_qs(url.query).items()} == {
        "client_id": "yt-client", "redirect_uri": "https://www.example.com/api/auth/youtube/callback",
        "response_type": "code", "scope": BOTH, "access_type": "offline", "prompt": "consent select_account",
        "state": "s" * 64, "code_challenge": CHALLENGE, "code_challenge_method": "S256",
    }


async def test_connect_saves_the_channel_and_asks(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        assert (await _list(session, person))["youtube_available"] is True
        assert await _card(session, person) == {"platform": "youtube", "connected": False}
        assert await _connect(session, person, google) == {**NOTHING_NEW, "ask_made_for_kids": True}
        card = await _card(session, person)
    assert card == {
        "platform": "youtube", "connected": True, "account_identifier": "Acme Studio",
        "channel_id": "UC-acme", "channel_title": "Acme Studio", "channel_handle": "@acmestudio",
        "made_for_kids": None, "channel_shared": False, "youtube_on_other_client": False,
        "health": "connected", "reconnect_reason": None, "token_expires_at": None, "missing_permissions": [],
    }
    row = await _row(sessions, person)
    stored = _stored(row)
    assert (stored["refresh_token"], stored["access_token"]) == (f"refresh-{SECRET}-acme", f"access-{SECRET}-acme")
    assert row.granted_scopes == [UPLOAD, READ]
    assert SECRET not in row.encrypted_credentials
    assert google.revoked == []


async def test_a_channel_without_a_handle(db, google):  # noqa: F811
    google.accounts["acme"] = ("UC-acme", "Acme Studio", None)
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        assert (await _card(session, person))["channel_handle"] is None


async def test_reconnecting_the_same_channel_keeps_the_answer(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        assert await _answer(session, person, False, "UC-acme") == {"made_for_kids": False}
        assert await _connect(session, person, google) == NOTHING_NEW
        assert (await _card(session, person))["made_for_kids"] is False


async def test_another_channel_never_gets_the_old_answer(db, google):  # noqa: F811
    google.accounts["other"] = ("UC-other", "Other", "@other")
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        await _answer(session, person, True)
        assert await _connect(session, person, google, "other") == {
            "can_upload": True, "ask_made_for_kids": True, "channel_changed": True,
        }
        assert (await _card(session, person))["made_for_kids"] is None
        # The answer to a question about the channel that was there before.
        await _refused(_answer(session, person, True, "UC-acme"), 409, "YOUTUBE_CHANNEL_CHANGED")
        assert (await _card(session, person))["made_for_kids"] is None
    assert google.revoked == []


async def test_without_the_upload_box_it_is_saved_and_asks_nothing(db, google):  # noqa: F811
    google.scope = READ
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        assert await _connect(session, person, google) == {
            "can_upload": False, "ask_made_for_kids": False, "channel_changed": False,
        }
        card = await _card(session, person)
    assert (card["health"], card["missing_permissions"]) == ("missing_permission", ["upload videos to YouTube"])


def _error(status, reason):
    return httpx.Response(status, json={"error": {"code": status, "message": SECRET, "errors": [{"reason": reason}]}})


_CHANNELS, _TOKEN = "/youtube/v3/channels", "/token"
_NOT_REACHED = "PersonPress could not reach YouTube. Try connecting again."
_NO_CHANNEL = "This Google account has no YouTube channel. Create one on YouTube, or connect again with another account."
_BOXES = "Google did not let PersonPress see your YouTube channel. Connect again and tick both boxes."
#: What goes wrong, the refusal, and whether Google had given us an access by then.
FAILURES = {
    "read box unticked": (lambda g: setattr(g, "scope", UPLOAD), 422, "YOUTUBE_NOT_ALLOWED", _BOXES, True),
    "neither box ticked": (lambda g: setattr(g, "scope", "openid"), 422, "YOUTUBE_NOT_ALLOWED", _BOXES, True),
    "no lasting access": (
        lambda g: setattr(g, "lasting", False), 422, "YOUTUBE_NO_LASTING_ACCESS",
        "Google did not give PersonPress lasting access. Try connecting again.", True,
    ),
    "no channel": (lambda g: g.accounts.clear(), 422, "YOUTUBE_NO_CHANNEL", _NO_CHANNEL, True),
    "no channel, said as a refusal": (
        lambda g: g.answers.update({_CHANNELS: _error(401, "youtubeSignupRequired")}), 422, "YOUTUBE_NO_CHANNEL",
        _NO_CHANNEL, True,
    ),
    "channel not reached": (
        lambda g: g.answers.update({_CHANNELS: httpx.ConnectError(SECRET)}), 502, "YOUTUBE_NOT_REACHED", _NOT_REACHED, True,
    ),
    "channel 503": (
        lambda g: g.answers.update({_CHANNELS: httpx.Response(503, text=SECRET)}), 502, "YOUTUBE_NOT_REACHED", _NOT_REACHED, True,
    ),
    "over our limit": (
        lambda g: g.answers.update({_CHANNELS: _error(403, "quotaExceeded")}), 502, "YOUTUBE_NOT_REACHED", _NOT_REACHED, True,
    ),
    "channel refused": (
        lambda g: g.answers.update({_CHANNELS: _error(403, "channel_closed")}), 502, "YOUTUBE_REFUSED",
        "Google refused the connection: channel closed. Try connecting again.", True,
    ),
    "a strange channel": (
        lambda g: g.answers.update({_CHANNELS: httpx.Response(200, json={"items": [SECRET]})}), 502, "YOUTUBE_NOT_REACHED",
        _NOT_REACHED, True,
    ),
    "sign-in refused": (
        lambda g: g.answers.update({_TOKEN: httpx.Response(400, json={"error": "invalid_grant", "error_description": SECRET})}),
        502, "YOUTUBE_REFUSED",
        "Google refused the connection: the sign-in expired or was already used. Try connecting again.", False,
    ),
    "refused without a name": (
        lambda g: g.answers.update({_TOKEN: httpx.Response(400, json={"error": f"no {SECRET}"})}), 502, "YOUTUBE_FAILED",
        "YouTube connection failed. Try again.", False,
    ),
    "sign-in not reached": (
        lambda g: g.answers.update({_TOKEN: httpx.ReadTimeout(SECRET)}), 502, "YOUTUBE_NOT_REACHED", _NOT_REACHED, False,
    ),
    "a strange token": (
        lambda g: g.answers.update({_TOKEN: httpx.Response(200, text=SECRET)}), 502, "YOUTUBE_NOT_REACHED", _NOT_REACHED, False,
    ),
}


@pytest.mark.parametrize("name", FAILURES)
async def test_a_failed_sign_in_saves_nothing(db, google, name):  # noqa: F811
    go_wrong, status, code, message, had_access = FAILURES[name]
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        go_wrong(google)
        assert await _refused(_connect(session, person, google), status, code) == message
    assert await _row(sessions, person) is None
    kind = "refresh" if google.lasting else "access"
    assert google.revoked == ([f"{kind}-{SECRET}-acme"] if had_access else [])


@pytest.mark.parametrize("name", FAILURES)
@pytest.mark.parametrize("on_other_client", [False, True])
async def test_a_failed_sign_in_never_touches_a_connection_that_exists(db, google, name, on_other_client):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        await _answer(session, person, False)
        before = await _row(sessions, person)
        FAILURES[name][0](google)
        asks = await _client(session, person[0]) if on_other_client else person
        await _refused(_connect(session, asks, google), *FAILURES[name][1:3])
    after = await _row(sessions, person)
    assert (after.encrypted_credentials, after.updated_at) == (before.encrypted_credentials, before.updated_at)
    # Ending the new grant would end the one in use.
    assert google.revoked == []


@pytest.mark.parametrize("on_other_client", [False, True])
async def test_a_database_error_after_the_sign_in_ends_the_new_access(  # noqa: F811
    db, google, monkeypatch, on_other_client
):
    async def breaks(session, *_args, **_kwargs):
        await session.execute(text("SELECT 1 FROM no_such_table"))

    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        if on_other_client:
            await _connect(session, await _client(session, person[0]), google)
        monkeypatch.setattr(youtube_connection, "upsert_connection", breaks)
        with pytest.raises(Exception, match="no_such_table"):
            await _connect(session, person, google)
    assert await _row(sessions, person) is None
    assert google.revoked == ([] if on_other_client else [f"refresh-{SECRET}-acme"])


async def test_an_access_of_unknown_use_is_not_ended(db, google, monkeypatch):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        with monkeypatch.context() as patched, pytest.raises(RuntimeError, match="database away"):
            patched.setattr(youtube_connection, "_lock_users", AsyncMock(side_effect=RuntimeError("database away")))
            await _connect(session, person, google)
    assert google.revoked == []


async def test_a_client_deleted_during_the_sign_in(db, google, monkeypatch):  # noqa: F811
    sessions, seeded = db
    real = youtube_auth.read_own_channel
    async with sessions() as session:
        person = await _person(session, seeded)

        async def deleted_meanwhile(token):
            async with sessions() as other:
                await delete_client(other, person[1])
                await other.commit()
            return await real(token)

        monkeypatch.setattr(youtube_auth, "read_own_channel", deleted_meanwhile)
        await _refused(_connect(session, person, google), 404, "NOT_FOUND")
    assert google.revoked == [f"refresh-{SECRET}-acme"]


async def test_without_keys_nothing_can_be_started(db, google, monkeypatch):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        for key in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"):
            with monkeypatch.context() as patched:
                patched.setattr(settings, key, "")
                listed = await _list(session, person)
                assert listed["youtube_available"] is False
                assert await _start(session, person) is None
                message = await _refused(_callback(session, person), 400, "YOUTUBE_NOT_AVAILABLE")
                assert message == "Connecting YouTube is not available yet."
        # What is connected stays, and can still be disconnected.
        assert (await _card(session, person))["connected"] is True


def test_the_keys_are_trimmed():
    from app.core.config import Settings

    keys = Settings.model_validate({
        "DATABASE_URL": "postgresql+asyncpg://x", "YOUTUBE_CLIENT_ID": " id \n", "YOUTUBE_CLIENT_SECRET": "\tsecret ",
    })
    assert (keys.YOUTUBE_CLIENT_ID, keys.YOUTUBE_CLIENT_SECRET) == ("id", "secret")


async def test_every_route_is_for_the_owner_alone(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        stranger = ((await _person(session, seeded))[0], person[1])
        asked = len(google.asked)
        for call in (_start(session, stranger), _callback(session, stranger), _answer(session, stranger, True),
                     _disconnect(session, stranger), _list(session, stranger)):
            await _refused(call, 404, "NOT_FOUND")
    assert len(google.asked) == asked
    assert _stored(await _row(sessions, person))["made_for_kids"] is None


# ── made for kids ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", [None, 1, 0, "true", "no", []])
def test_the_answer_is_yes_or_no(value):
    with pytest.raises(ValidationError):
        publishing.YouTubeSettingsPatch(made_for_kids=value)


async def test_an_answer_needs_a_connection(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _refused(_answer(session, person, True), 404, "NOT_FOUND")
        session.add(PlatformConnection(client_id=person[1], platform="youtube", encrypted_credentials="broken"))
        await session.commit()
        await _refused(_answer(session, person, True), 409, "YOUTUBE_RECONNECT")
        card = await _card(session, person)
        assert (card["connected"], card["channel_title"], card["channel_shared"]) == (True, None, False)


async def test_each_client_has_its_own_answer(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        first = await _person(session, seeded)
        second = await _client(session, first[0])
        await _connect(session, first, google)
        await _answer(session, first, True)
        assert (await _connect(session, second, google))["ask_made_for_kids"] is True
        assert (await _card(session, second))["made_for_kids"] is None


# ── disconnect and delete ────────────────────────────────────────────────────


async def test_disconnect_deletes_and_ends_the_access(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        assert await _disconnect(session, person) == {"google": "revoked"}
        assert google.revoked == [f"refresh-{SECRET}-acme"]
        assert await _row(sessions, person) is None
        await _refused(_disconnect(session, person), 404, "NOT_FOUND")


@pytest.mark.parametrize("answer, said", [
    (httpx.Response(400, json={"error": "invalid_token"}), "revoked"),  # gone already
    (httpx.Response(400, json={"error": "invalid_request"}), "not_confirmed"),
    (httpx.Response(503, text=SECRET), "not_confirmed"),
    (httpx.ConnectError(SECRET), "not_confirmed"),
])
async def test_disconnect_deletes_whatever_google_says(db, google, answer, said):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        google.answers["/revoke"] = answer
        assert await _disconnect(session, person) == {"google": said}
    assert await _row(sessions, person) is None


async def test_a_credential_nobody_can_read_is_deleted_too(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        session.add(PlatformConnection(client_id=person[1], platform="youtube", encrypted_credentials="broken"))
        await session.commit()
        assert await _disconnect(session, person) == {"google": "not_confirmed"}
    assert await _row(sessions, person) is None


async def test_a_shared_channel_keeps_its_access_until_the_last_client(db, google):  # noqa: F811
    google.accounts["other"] = ("UC-other", "Other", None)
    sessions, seeded = db
    async with sessions() as session:
        first = await _person(session, seeded)
        second, third = await _client(session, first[0]), await _client(session, first[0])
        for person, account in ((first, "acme"), (second, "acme"), (third, "other")):
            await _connect(session, person, google, account)
        flags = [
            ((card := await _card(session, p))["channel_shared"], card["youtube_on_other_client"])
            for p in (first, second, third)
        ]
        assert flags == [(True, True), (True, True), (False, True)]
        assert await _disconnect(session, first) == {"google": "kept"}
        assert google.revoked == []
        assert (await _card(session, second))["channel_shared"] is False
        assert await _disconnect(session, second) == {"google": "revoked"}
        assert google.revoked == [f"refresh-{SECRET}-acme"]


async def test_somebody_elses_client_with_the_channel_is_not_shown(db, google):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person, stranger = await _person(session, seeded), await _person(session, seeded)
        await _connect(session, person, google)
        await _connect(session, stranger, google)
        card = await _card(session, person)
        assert (card["channel_shared"], card["youtube_on_other_client"]) == (False, False)


@pytest.fixture
def no_storage(monkeypatch):
    for name in ("delete_campaign_documents", "delete_campaign_videos"):
        monkeypatch.setattr(account_service, name, AsyncMock())
    monkeypatch.setattr(account_service.supabase_storage, "delete_prefix", AsyncMock())


async def _delete_client(session, person):
    targets = await account_service.collect_wipe_targets(session, [person[1]])
    await delete_client(session, person[1])
    assert SECRET not in repr(targets) and "youtube" not in repr(targets)
    return targets


async def test_deleting_clients_follows_the_same_rule(db, google, no_storage):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        first = await _person(session, seeded)
        second = await _client(session, first[0])
        await _connect(session, first, google)
        await _connect(session, second, google)
        for person, ended in ((first, []), (second, [f"refresh-{SECRET}-acme"])):
            targets = await _delete_client(session, person)
            await session.commit()
            assert google.revoked == []  # only after the commit
            await account_service.cleanup_after_wipe(targets)
            assert google.revoked == ended


async def test_deleting_the_account_ends_every_access(db, google, no_storage):  # noqa: F811
    google.accounts["other"] = ("UC-other", "Other", None)
    sessions, seeded = db
    async with sessions() as session:
        first = await _person(session, seeded)
        await _connect(session, first, google)
        await _connect(session, await _client(session, first[0]), google, "other")
        targets = account_service.add_deleted_campaigns(await account_service.wipe_user(session, first[0]), [])
        await session.commit()
        await account_service.cleanup_after_wipe(targets)
    assert sorted(google.revoked) == [f"refresh-{SECRET}-acme", f"refresh-{SECRET}-other"]


async def test_google_never_blocks_a_delete(db, google, no_storage, monkeypatch, caplog):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        targets = await _delete_client(session, person)
        await session.commit()

    async def hangs(_token):
        account_service.supabase_storage.delete_prefix.assert_awaited()  # the files did not wait
        started.append(1)
        await asyncio.sleep(60)

    started = []

    monkeypatch.setattr(youtube_connection, "END_GRANTS_SECONDS", 0.05)
    monkeypatch.setattr(youtube_auth, "revoke_token", hangs)
    await account_service.cleanup_after_wipe(targets)
    assert started == [1]
    assert "Google did not confirm the end of YouTube access: 1 of 1" in caplog.text


# ── two at once ──────────────────────────────────────────────────────────────


@on_postgres
@pytest.mark.parametrize("change", ["connect", "disconnect", "delete"])
async def test_a_change_waits_for_another_one_of_the_same_person(db, google, no_storage, change):  # noqa: F811
    sessions, seeded = db
    async with sessions() as holder, sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        await holder.execute(select(User.id).where(User.id == person[0]).with_for_update(key_share=True))
        if change == "connect":
            code = google.visit(await _start(session, person))
            await session.commit()
            waiting = asyncio.create_task(_callback(session, person, code))
        else:
            act = _disconnect if change == "disconnect" else _delete_client
            waiting = asyncio.create_task(act(session, person))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await holder.commit()
        await asyncio.wait_for(waiting, 10)
        await session.commit()


@on_postgres
@pytest.mark.parametrize("first", ["client", "account"])
@pytest.mark.parametrize("second", ["delete", "disconnect"])
async def test_two_clients_with_one_channel_that_go_at_once_end_the_access_once(  # noqa: F811
    db, google, no_storage, first, second
):
    sessions, seeded = db
    async with sessions() as one, sessions() as two:
        person = await _person(one, seeded)
        other = await _client(one, person[0])
        await _connect(one, person, google)
        await _connect(one, other, google)

        if first == "client":
            targets = await _delete_client(one, person)
        else:
            await one.execute(select(User.id).where(User.id == person[0]).with_for_update())  # like delete_account
            targets = await account_service.wipe_user(one, person[0])

        async def goes_too():
            if second == "disconnect":
                await _disconnect(two, other)
                return
            theirs = await _delete_client(two, other)
            await two.commit()
            await account_service.cleanup_after_wipe(theirs)

        waiting = asyncio.create_task(goes_too())
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await one.commit()
        await account_service.cleanup_after_wipe(targets)
        if (first, second) == ("account", "disconnect"):
            await _refused(asyncio.wait_for(waiting, 10), 404, "NOT_FOUND")  # it is gone already
        else:
            await asyncio.wait_for(waiting, 10)
    # The account delete holds both credentials of the one grant: Google may hear of each.
    assert set(google.revoked) == {f"refresh-{SECRET}-acme"}
    assert len(google.revoked) == (2 if first == "account" else 1)


# ── the daily check ──────────────────────────────────────────────────────────


@pytest.fixture
async def daily(db, monkeypatch):  # noqa: F811
    # The check goes over every connection, and the Postgres tests share one database.
    async with db[0]() as session:
        await session.execute(PlatformConnection.__table__.delete().where(PlatformConnection.platform == "youtube"))
        await session.commit()
    monkeypatch.setattr(youtube_check, "async_session_factory", db[0])
    monkeypatch.setattr(platform_connections, "_health_session_factory", db[0])
    return youtube_check.check_youtube_connections


async def _set(sessions, person, **values):
    async with sessions() as session:
        await session.execute(PlatformConnection.__table__.update().where(
            PlatformConnection.client_id == person[1]
        ).values(**values))
        await session.commit()


async def _read_ago(sessions, person, **kw):
    """The channel was last read this long ago."""
    stored = _stored(await _row(sessions, person))
    if kw:
        stored["channel_read_at"] = _ago(**kw).isoformat()
    else:
        del stored["channel_read_at"]
    await _set(sessions, person, encrypted_credentials=encrypt_credential(json.dumps(stored)))


def _ago(**kw):
    return datetime.now(timezone.utc) - timedelta(**kw)


_GONE = httpx.Response(400, json={"error": "invalid_grant", "error_description": SECRET})


async def test_the_check_reads_the_name_again_and_clears_a_mark(db, google, daily):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        await _answer(session, person, True)
    await _set(sessions, person, reconnect_reason="refresh_failed", reconnect_marked_at=_ago(days=20))
    google.accounts["acme"] = ("UC-acme", "Acme Films", "@acmefilms")
    await daily()
    row = await _row(sessions, person)
    stored = _stored(row)
    assert (stored["channel_title"], stored["channel_handle"], stored["made_for_kids"]) == ("Acme Films", "@acmefilms", True)
    assert stored["refresh_token"] == f"refresh-{SECRET}-acme"  # Google sends none on a refresh
    assert (row.reconnect_reason, row.reconnect_marked_at) == (None, None)


@pytest.mark.parametrize("path, answer", [
    (_TOKEN, httpx.ConnectError("x")), (_TOKEN, httpx.Response(429, json={"error": "rate_limited"})),
    (_TOKEN, httpx.Response(500, json={"error": "internal_failure"})),
    # A wrong key of ours is no word about the person's access.
    (_TOKEN, httpx.Response(401, json={"error": "invalid_client"})),
    (_CHANNELS, httpx.Response(503, text="x")), (_CHANNELS, _error(403, "quotaExceeded")),
    (_CHANNELS, _error(403, "accessNotConfigured")), (_CHANNELS, _error(403, "somethingNew")),
    (_CHANNELS, _error(500, "channelClosed")),
])
@pytest.mark.parametrize("marked", [None, "refresh_failed"])
async def test_an_outage_changes_nothing(db, google, daily, path, answer, marked):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    await _set(sessions, person, reconnect_reason=marked, reconnect_marked_at=_ago(days=30) if marked else None)
    before = await _row(sessions, person)
    google.answers[path] = answer
    await daily()
    after = await _row(sessions, person)
    assert after.model_dump() == before.model_dump()


async def test_access_that_is_gone_is_marked_once_and_deleted_after_14_days(db, google, daily):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    google.answers[_TOKEN] = _GONE
    await daily()
    row = await _row(sessions, person)
    assert row.reconnect_reason == "refresh_failed"
    await _set(sessions, person, reconnect_marked_at=_ago(days=13, hours=23))
    first = (await _row(sessions, person)).reconnect_marked_at
    await daily()
    assert (await _row(sessions, person)).reconnect_marked_at == first  # the 14 days run on
    await _set(sessions, person, reconnect_marked_at=_ago(days=14, minutes=1))
    await daily()
    assert await _row(sessions, person) is None


async def test_a_deleted_channel_counts_as_gone(db, google, daily):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    google.accounts.clear()
    await daily()
    assert (await _row(sessions, person)).reconnect_reason == "refresh_failed"


async def test_another_channel_behind_the_access_counts_as_gone(db, google, daily):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        await _answer(session, person, True)
    google.accounts["acme"] = ("UC-new", "New", "@new")
    await daily()
    row = await _row(sessions, person)
    assert row.reconnect_reason == "refresh_failed"
    assert (_stored(row)["channel_id"], _stored(row)["made_for_kids"]) == ("UC-acme", True)


@pytest.mark.parametrize("reason", [
    "insufficientPermissions", "channelClosed", "channelSuspended", "youtubeSignupRequired",
    "authenticatedUserAccountClosed", "authenticatedUserAccountSuspended",
])
async def test_a_lasting_refusal_counts_as_gone(db, google, daily, reason):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    google.answers[_CHANNELS] = _error(403, reason)
    await daily()
    assert (await _row(sessions, person)).reconnect_reason == "refresh_failed"
    await _set(sessions, person, reconnect_marked_at=_ago(days=14, minutes=1))
    await daily()
    assert await _row(sessions, person) is None


@pytest.mark.parametrize("credential", ["broken", encrypt_credential(json.dumps({"channel_id": "UC-acme"}))])
async def test_a_credential_that_cannot_be_used_counts_as_gone(db, google, daily, caplog, credential):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        session.add(PlatformConnection(client_id=person[1], platform="youtube", encrypted_credentials=credential))
        await session.commit()
    await daily()
    assert (await _row(sessions, person)).reconnect_reason == "refresh_failed"
    await _set(sessions, person, reconnect_marked_at=_ago(days=14, minutes=1))
    await daily()
    assert await _row(sessions, person) is None
    assert google.asked == []
    # True for every reason that leads here.
    assert "deleted: it needed a new sign-in for 14 days" in caplog.text


@pytest.mark.parametrize("keys", [True, False])
@pytest.mark.parametrize("unread, goes", [
    ({"days": 27, "hours": 23}, False), ({"days": 28, "minutes": 1}, True),
    ({}, False),  # no time stored: the row changed just now
])
async def test_a_channel_not_read_for_28_days_is_deleted(  # noqa: F811
    db, google, daily, monkeypatch, caplog, keys, unread, goes
):
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    await _read_ago(sessions, person, **unread)
    if keys:
        google.answers[_TOKEN] = httpx.Response(503, text="x")
    else:
        monkeypatch.setattr(settings, "YOUTUBE_CLIENT_SECRET", "")
    google.asked.clear()
    await daily()
    assert (await _row(sessions, person) is None) is goes
    assert google.asked == ([_TOKEN] if keys else []) + (["/revoke"] if goes else [])
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == goes
    if goes:
        assert "its channel was not read for 28 days" in errors[0]
        assert "cme" not in errors[0]


async def test_a_credential_nobody_can_read_goes_after_28_days_too(db, google, daily, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "YOUTUBE_CLIENT_ID", "")
    sessions, seeded = db
    async with sessions() as session:
        old, new = await _person(session, seeded), await _person(session, seeded)
        for person, days in ((old, 29), (new, 27)):
            session.add(PlatformConnection(
                client_id=person[1], platform="youtube", encrypted_credentials="broken",
                created_at=_ago(days=90).replace(tzinfo=None), updated_at=_ago(days=days).replace(tzinfo=None),
            ))
        await session.commit()
    await daily()
    assert await _row(sessions, old) is None
    assert await _row(sessions, new) is not None


async def test_a_channel_that_can_be_read_again_stays(db, google, daily):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    await _read_ago(sessions, person, days=40)
    await daily()
    read_at = datetime.fromisoformat(_stored(await _row(sessions, person))["channel_read_at"])
    assert datetime.now(timezone.utc) - read_at < timedelta(minutes=5)


@pytest.mark.parametrize("on_other_client", [False, True])
@pytest.mark.parametrize("why", ["marked for 14 days", "not read for 28 days"])
async def test_the_check_ends_the_access_of_a_row_it_deletes(db, google, daily, why, on_other_client):  # noqa: F811
    google.accounts["other"] = ("UC-other", "Other", None)
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
        if on_other_client:
            await _connect(session, await _client(session, person[0]), google, "other")
    if why.startswith("marked"):
        await _set(sessions, person, reconnect_reason="refresh_failed", reconnect_marked_at=_ago(days=15))
        del google.accounts["acme"]  # the channel is gone, its Google account is not
    else:
        await _read_ago(sessions, person, days=29)
        google.answers[_CHANNELS] = httpx.Response(503, text="x")
    await daily()
    assert await _row(sessions, person) is None
    assert google.revoked == ([] if on_other_client else [f"refresh-{SECRET}-acme"])


@pytest.mark.parametrize("marked", [False, True])
async def test_a_reconnect_during_the_check_wins(db, google, daily, monkeypatch, marked):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        await _connect(session, person, google)
    if marked:
        await _set(sessions, person, reconnect_reason="refresh_failed", reconnect_marked_at=_ago(days=30))

    async def refused_while_they_reconnect(_token):
        # The columns hold UTC without a zone.
        await _set(sessions, person, updated_at=_ago().replace(tzinfo=None), reconnect_reason=None, reconnect_marked_at=None)
        raise youtube_auth.GoogleError(400, "no", "invalid_grant")

    monkeypatch.setattr(youtube_auth, "refresh_access_token", refused_while_they_reconnect)
    await daily()
    row = await _row(sessions, person)
    assert (row.reconnect_reason, row.reconnect_marked_at) == (None, None)
    assert google.revoked == []


async def test_one_broken_connection_does_not_stop_the_others(db, google, daily, monkeypatch):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        broken, good = await _person(session, seeded), await _person(session, seeded)
        session.add(PlatformConnection(client_id=broken[1], platform="youtube", encrypted_credentials="broken"))
        await session.commit()
        await _connect(session, good, google)
        bad = await _client(session, good[0])
        await _connect(session, bad, google)
    real, seen = youtube_auth.refresh_access_token, []

    async def first_one_explodes(token):
        seen.append(token)
        if len(seen) == 1:
            raise RuntimeError(f"cannot handle {token}")
        return await real(token)

    monkeypatch.setattr(youtube_auth, "refresh_access_token", first_one_explodes)
    google.accounts["acme"] = ("UC-acme", "New name", None)
    await daily()
    names = {_stored(await _row(sessions, p))["channel_title"] for p in (good, bad)}
    assert names == {"Acme Studio", "New name"}


def test_the_check_runs_every_day():
    assert _python("""
import json
from app.scheduler.scheduler import create_scheduler
print(json.dumps([[j.func.__module__, j.func.__name__, str(j.trigger)] for j in create_scheduler().get_jobs()
                  if j.id == "youtube_check"]))
""") == [["app.workers.youtube_check", "check_youtube_connections", "cron[hour='4', minute='30']"]]
