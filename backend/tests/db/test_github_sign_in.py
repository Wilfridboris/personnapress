"""Connecting GitHub with GitHub's sign-in on (GITHUB_APP_CLIENT_SECRET set): only what
GitHub confirms for the person is accepted, also on a direct POST. On a real database,
against a stand-in for GitHub that answers over httpx."""
import asyncio
import base64
import hashlib
import inspect
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from jose import jwt
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import settings
from app.core.exceptions import PlatformError
from app.core.security import decrypt_credential, encrypt_credential
from app.db.repositories.models import Client, PlatformConnection, User
from app.integrations import github as github_integration
from app.services import github_sign_in
from app.services import publishing as publish_service
from tests.db.account_seed import db  # noqa: F401  (db is a fixture)
from tests.mcp.real_app import router

# A copy of its own: loading the router here would keep the real rate limiter for the router tests.
publishing = router("publishing")
GitHubConnectRequest = publishing.GitHubConnectRequest
GitHubRepoPatchRequest = publishing.GitHubRepoPatchRequest
GitHubSignInCallbackRequest = publishing.GitHubSignInCallbackRequest
GitHubSignInStartRequest = publishing.GitHubSignInStartRequest
connect_github = publishing.connect_github
detect_github_framework = publishing.detect_github_framework
get_existing_github_installation_id = publishing.get_existing_github_installation_id
list_github_repos = publishing.list_github_repos
select_github_repo = publishing.select_github_repo
start_github_sign_in = publishing.start_github_sign_in

USER_TOKEN = "ghu_never_keep_this"
VERIFIER = "v" * 43
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


class FakeGitHub:
    """Answers for one signed-in person, and refuses what the real GitHub would refuse."""

    def __init__(self):
        self.installations: dict[str, dict] = {}
        self.exchange: httpx.Response | Exception | None = None  # instead of the real answer
        self.lists: dict[str, httpx.Response | Exception | float] = {}  # per installation; a float is a delay
        self.installation_list: httpx.Response | Exception | None = None
        self.no_token: dict[str, int] = {}  # installations that get no token: number to status
        self.requests: list[httpx.Request] = []
        self.revoked: list[str] = []
        self.revoke_status = 204
        self.sign_in: dict[str, str] | None = None
        self.ids: dict[str, int] = {}

    def install(self, number, login, repos, *, kind="Organization", suspended=False, day=1):
        """``repos``: name to whether the person can push to it."""
        for name in repos:
            self.ids.setdefault(name, len(self.ids) + 1)
        self.installations[number] = {
            "id": int(number),
            "account": {"login": login, "type": kind},
            "target_type": kind,
            "created_at": f"2026-12-{day:02}T00:00:00Z",
            "suspended_at": "2026-12-02T00:00:00Z" if suspended else None,
            "repos": repos,
        }

    def visit(self, address: str) -> str:
        """The person signs in at the address we sent them to. GitHub gives a code for exactly that sign-in."""
        self.sign_in = {key: values[0] for key, values in parse_qs(urlsplit(address).query).items()}
        return "the-code"

    def _exchange(self, request: httpx.Request) -> httpx.Response:
        sent = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        asked = self.sign_in or {}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(sent.get("code_verifier", "").encode()).digest())
        right = (
            request.method == "POST"
            and request.url.path == "/login/oauth/access_token"
            and not request.url.query  # secrets go in the body, never in an address
            and request.headers["accept"] == "application/json"
            and sent.get("code") == "the-code"
            and sent.get("client_id") == asked.get("client_id") == "Iv1.app"
            and sent.get("client_secret") == "app-secret"
            and sent.get("redirect_uri") == asked.get("redirect_uri")
            and challenge.decode().rstrip("=") == asked.get("code_challenge")
        )
        if not right:
            return httpx.Response(200, json={"error": "bad_verification_code"})
        self.sign_in = None  # a code works once
        return httpx.Response(200, json={"access_token": USER_TOKEN, "token_type": "bearer"})

    async def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host == "github.com":
            return _give(self.exchange) if self.exchange is not None else self._exchange(request)
        if request.method == "DELETE":
            assert url.path == "/applications/Iv1.app/token"
            assert request.headers["authorization"] == "Basic " + base64.b64encode(b"Iv1.app:app-secret").decode()
            self.revoked.append(json.loads(request.content)["access_token"])
            return httpx.Response(self.revoke_status)
        page, size = int(url.params.get("page", 1)), int(url.params.get("per_page", 30))

        def paged(key, items):
            return httpx.Response(200, json={"total_count": len(items), key: items[(page - 1) * size: page * size]})

        if url.path == "/installation/repositories":
            number = request.headers["authorization"].removeprefix("Bearer ghs_")
            return paged("repositories", [
                {"id": self.ids[n], "full_name": n, "private": True} for n in self.installations[number]["repos"]
            ])
        assert request.headers["authorization"] == f"Bearer {USER_TOKEN}"
        if url.path == "/user/installations":
            if self.installation_list is not None:
                return _give(self.installation_list)
            return paged("installations", list(self.installations.values()))
        number = url.path.split("/")[3]
        special = self.lists.get(number)
        if isinstance(special, float):
            await asyncio.sleep(special)
        elif special is not None:
            return _give(special)
        return paged("repositories", [
            {"id": self.ids[name], "full_name": name, "permissions": {"pull": True, "push": push}}
            for name, push in self.installations[number]["repos"].items()
        ])


def _give(answer):
    if isinstance(answer, Exception):
        raise answer
    return answer


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        github_integration.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake.answer), **kw),
    )

    async def installation_token(number):
        if number in fake.no_token:
            raise PlatformError("github", fake.no_token[number], "no")
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        return {"token": f"ghs_{number}", "expires_at": later.isoformat()}

    monkeypatch.setattr(github_integration, "get_installation_token", installation_token)
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "app-secret")
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_ID", "Iv1.app")
    monkeypatch.setattr(settings, "APP_URL", "https://www.example.com")
    return fake


def _number() -> str:
    return str(uuid.uuid4().int)[:15].replace("0", "1")


async def _person(session, seeded, *, installation_id=None, proven=False, credential=None):
    user = User(
        email=f"gh-{uuid.uuid4().hex}@example.com", verified=True, github_installation_id=installation_id,
        github_installation_proven_at=datetime.now(timezone.utc) if proven else None,
    )
    session.add(user)
    await session.flush()
    seeded.append(user.id)
    client = Client(user_id=user.id, name="Acme")
    session.add(client)
    await session.flush()
    if credential is not None:
        session.add(PlatformConnection(
            client_id=client.id, platform="github_pages", encrypted_credentials=encrypt_credential(json.dumps(credential)),
        ))
    await session.commit()
    return user.id, client.id


def _me(person):
    return {"user_id": str(person[0])}


async def _start(session, person, github, choose=False):
    """The person clicks, GitHub signs them in at our address and gives a code."""
    start = GitHubSignInStartRequest(state="s" * 64, code_challenge=CHALLENGE, choose=choose)
    return github.visit((await start_github_sign_in(person[1], start, _me(person), session))["authorize_url"])


async def _sign_in(session, person, github, **body):
    """The whole way: our address, GitHub's code, our callback."""
    code = await _start(session, person, github, body.get("choose", False))
    return await _callback(session, person, code=code, **body)


async def _callback(session, person, **body):
    body = GitHubSignInCallbackRequest(**{"code": "the-code", "code_verifier": VERIFIER, **body})
    # The rate limit is tested over HTTP, in tests/mcp/test_github_connect_api.py.
    callback = inspect.unwrap(publishing.github_sign_in_callback)
    return await callback(None, person[1], body, _me(person), session)


async def _connect(session, person, number, proof=None, replace=False):
    body = GitHubConnectRequest(installation_id=number, proof=proof, replace=replace)
    return await connect_github(person[1], body, _me(person), session)


async def _select(session, person, name):
    return await select_github_repo(person[1], GitHubRepoPatchRequest(repo_full_name=name), _me(person), session)


async def _listed(session, person):
    return [r["full_name"] for r in (await list_github_repos(person[1], _me(person), session))["repos"]]


async def _second_client(session, person):
    client = Client(user_id=person[0], name="Second")
    session.add(client)
    await session.commit()
    return person[0], client.id


async def _proven_at(session, person, when):
    await session.execute(User.__table__.update().where(User.id == person[0]).values(github_installation_proven_at=when))
    await session.commit()


async def _overwrite(session, person, cred):
    """Another window or worker writes the credential."""
    await session.execute(PlatformConnection.__table__.update().where(
        PlatformConnection.client_id == person[1]
    ).values(encrypted_credentials=encrypt_credential(json.dumps(cred))))
    await session.commit()
    session.expire_all()


def _connected(repository=None):
    return {"status": "connected", "account_identifier": repository}


async def _refused(call, status, code):
    with pytest.raises(HTTPException) as refused:
        await call
    assert (refused.value.status_code, refused.value.detail["error"]["code"]) == (status, code)
    return refused.value.detail["error"]["message"]


async def _credential(session, person):
    stored = await session.scalar(
        select(PlatformConnection.encrypted_credentials).where(PlatformConnection.client_id == person[1])
    )
    return json.loads(decrypt_credential(stored)) if stored else None


async def _account(session, person):
    row = (await session.execute(
        select(User.github_installation_id, User.github_installation_proven_at).where(User.id == person[0])
    )).one()
    return row[0], row[1] is not None


async def _nothing_stored(session, person):
    assert await _credential(session, person) is None
    assert await _account(session, person) == (None, False)


async def test_the_start_gives_githubs_address_and_none_while_the_sign_in_is_off(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    body = GitHubSignInStartRequest(state="s" * 64, code_challenge="c" * 43)
    async with sessions() as session:
        person = await _person(session, seeded)
        url = urlsplit((await start_github_sign_in(person[1], body, _me(person), session))["authorize_url"])
        assert f"{url.scheme}://{url.netloc}{url.path}" == "https://github.com/login/oauth/authorize"
        assert {k: v[0] for k, v in parse_qs(url.query).items()} == {
            "client_id": "Iv1.app", "redirect_uri": "https://www.example.com/api/auth/github/callback",
            "state": "s" * 64, "code_challenge": "c" * 43, "code_challenge_method": "S256",
        }
        stranger = await _person(session, seeded)
        await _refused(start_github_sign_in(person[1], body, _me(stranger), session), 403, "FORBIDDEN")
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
        assert await start_github_sign_in(person[1], body, _me(person), session) == {"authorize_url": None}


async def test_choosing_another_account_lets_the_person_change_the_github_login(db, github):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        body = GitHubSignInStartRequest(state="s" * 64, code_challenge="c" * 43, choose=True)
        url = urlsplit((await start_github_sign_in(person[1], body, _me(person), session))["authorize_url"])
        assert parse_qs(url.query)["prompt"] == ["select_account"]


async def test_one_installation_connects_with_the_repositories_the_person_can_push_to(  # noqa: F811
    db, github, caplog, monkeypatch
):
    sessions, seeded = db
    number = _number()
    monkeypatch.setattr(settings, "APP_URL", "https://www.example.com/")  # with a slash, as people write it
    github.install(number, "acme", {"acme/blog": True, "acme/secret": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        with caplog.at_level(logging.DEBUG):
            assert await _sign_in(session, person, github) == _connected()
        assert await _account(session, person) == (number, True)
        assert await _listed(session, person) == ["acme/blog"]
        # The user token is used, ended at GitHub and dropped.
        assert github.revoked == [USER_TOKEN]
        assert USER_TOKEN not in json.dumps(await _credential(session, person))
        assert USER_TOKEN not in caplog.text


@pytest.mark.parametrize("wrong", [{"code": "another-code"}, {"code_verifier": "w" * 43}])
async def test_github_refuses_a_wrong_exchange(db, github, wrong):  # noqa: F811
    sessions, seeded = db
    github.install(_number(), "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _start(session, person, github)
        await _refused(_callback(session, person, **wrong), 502, "GITHUB_SIGN_IN_FAILED")
        await _nothing_stored(session, person)


async def test_a_token_github_does_not_end_is_only_logged(db, github, caplog):  # noqa: F811
    sessions, seeded = db
    github.install(_number(), "acme", {"acme/blog": True})
    github.revoke_status = 500
    async with sessions() as session:
        person = await _person(session, seeded)
        assert await _sign_in(session, person, github) == _connected()
    assert "did not end a user token" in caplog.text and USER_TOKEN not in caplog.text


async def test_a_repository_that_is_not_on_the_list_is_refused(db, github):  # noqa: F811
    sessions, seeded = db
    github.install(_number(), "acme", {"acme/Blog": True, "acme/secret": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        for name in ("acme/secret", "somebody/else"):
            await _refused(_select(session, person, name), 403, "GITHUB_REPO_NOT_ALLOWED")
        assert (await _credential(session, person))["repo_full_name"] is None
        assert (await _select(session, person, "acme/blog"))["account_identifier"] == "acme/Blog"


async def test_a_repository_is_recognized_by_its_id_after_a_new_name(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/secret": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        # The person's repository got a new name, and another one took the old name.
        github.ids = {"acme/site": github.ids["acme/blog"], "acme/blog": 77}
        github.installations[number]["repos"] = {"acme/site": True, "acme/blog": True}
        assert await _listed(session, person) == ["acme/site"]
        await _refused(_select(session, person, "acme/blog"), 403, "GITHUB_REPO_NOT_ALLOWED")
        await _select(session, person, "acme/site")


async def test_another_repository_starts_without_the_settings_of_the_one_before(db, github):  # noqa: F811
    """Or posts would go to the folder of the old repository, maybe straight to its live branch."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/docs": True})
    settings_of_one = {
        "detected_framework": "jekyll", "publish_path": "_posts", "confidence": "high", "signals": ["_config.yml"],
        "candidates": [], "direct_commit_default": True,
    }
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        await _select(session, person, "acme/blog")
        await _overwrite(session, person, {**await _credential(session, person), **settings_of_one})
        # The same repository, also under a new name, keeps them.
        await _select(session, person, "acme/blog")
        github.ids["acme/site"] = github.ids["acme/blog"]
        github.installations[number]["repos"] = {"acme/site": True, "acme/docs": True}
        await _select(session, person, "acme/site")
        assert settings_of_one.items() <= (await _credential(session, person)).items()
        await _select(session, person, "acme/docs")
        assert not settings_of_one.keys() & (await _credential(session, person)).keys()


async def test_the_connection_knows_the_account_and_the_choice_marks_it(db, github):  # noqa: F811
    sessions, seeded = db
    used, other = _number(), _number()
    github.install(used, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)

        async def shown(who):
            items = (await publishing.list_platform_connections(who[1], _me(who), session))["items"]
            return next(i for i in items if i["platform"] == "github_pages")

        assert ((await shown(person))["account_identifier"], (await shown(person))["github_account"]) == (None, "acme")
        # A connect without a new sign-in takes the name over.
        second = await _second_client(session, person)
        await _connect(session, second, used)
        assert (await shown(second))["github_account"] == "acme"

        github.install(other, "sam", {"sam/site": True}, kind="User")
        choice = await _sign_in(session, person, github)
        assert {a["login"]: a["in_use"] for a in choice["accounts"]} == {"acme": True, "sam": False}
        await _connect(session, person, other, choice["proof"])
        assert (await shown(person))["github_account"] == "sam"


def test_a_list_without_ids_counts_by_name():
    names = github_sign_in.RepositoryList(["acme/Blog"])
    assert names.has(5, "acme/blog") and names.has(None, "ACME/blog") and not names.has(5, "acme/other")
    mixed = github_sign_in.RepositoryList([{"id": 5, "name": "acme/blog"}])
    assert mixed.has(5, "acme/new-name") and mixed.has(None, "acme/blog") and not mixed.has(6, "acme/blog")


async def test_choosing_a_repository_reads_no_page_after_the_match(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
    number = _number()
    github.install(number, "acme", {f"acme/r{i}": True for i in range(350)})
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number)
        await _connect(session, person, number)
        github.requests.clear()
        await _select(session, person, "acme/r3")
        assert len(github.requests) == 1


async def test_with_the_sign_in_off_the_installations_own_list_is_the_limit(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
    number = _number()
    github.install(number, "acme", {f"acme/r{i}": False for i in range(150)})
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number)
        await _connect(session, person, number)
        assert len(await _listed(session, person)) == 150
        await _select(session, person, "acme/r149")
        await _refused(_select(session, person, "acme/other"), 403, "GITHUB_REPO_NOT_ALLOWED")


async def test_switching_the_sign_in_off_opens_no_other_repository(db, github, monkeypatch):  # noqa: F811
    """The stored list counts whether the secret is there or not, also on a connect while it is off."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/secret": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
        second = await _second_client(session, person)
        for who in (person, second):
            await _connect(session, who, number)
            assert await _listed(session, who) == ["acme/blog"]
            await _refused(_select(session, who, "acme/secret"), 403, "GITHUB_REPO_NOT_ALLOWED")


async def test_several_installations_are_a_choice_only_this_person_can_make(db, github):  # noqa: F811
    sessions, seeded = db
    mine, team, readable, paused = _number(), _number(), _number(), _number()
    github.install(mine, "sam", {"sam/site": True}, kind="User", day=1)
    github.install(team, "acme", {f"acme/r{i}": True for i in range(101)}, day=4)
    github.install(readable, "other", {"other/x": False}, day=2)
    github.install(paused, "sleepy", {"sleepy/x": True}, suspended=True, day=3)
    async with sessions() as session:
        person, stranger = await _person(session, seeded), await _person(session, seeded)
        choice = await _sign_in(session, person, github)
        assert choice["status"] == "choose"
        # Newest first, whatever order GitHub answers in.
        assert [(a["login"], a["repositories"], a["state"]) for a in choice["accounts"]] == [
            ("acme", 101, "ok"), ("sleepy", 0, "suspended"), ("other", 0, "read_only"), ("sam", 1, "ok"),
        ]
        # The names of private repositories cannot be read in it.
        assert all(b"sam/site" not in read for read in (choice["proof"].encode(), base64.b64decode(choice["proof"])))
        await _nothing_stored(session, person)

        for number in (readable, paused, _number()):
            await _refused(_connect(session, person, number, choice["proof"]), 403, "GITHUB_ACCOUNT_NOT_ALLOWED")
        await _refused(_connect(session, stranger, team, choice["proof"]), 403, "GITHUB_PROOF_REQUIRED")
        await _nothing_stored(session, person)
        await _nothing_stored(session, stranger)

        assert (await _connect(session, person, team, choice["proof"]))["connected"] is True
        assert await _account(session, person) == (team, True)
        assert len(await _listed(session, person)) == 101


async def test_an_old_or_foreign_token_is_no_proof(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    number = _number()
    async with sessions() as session:
        person = await _person(session, seeded)
        account = github_sign_in.GitHubAccount(number, "acme", "Organization", "ok", [{"id": 1, "name": "acme/blog"}])
        good = github_sign_in.create_choice_token(person[0], [account])
        assert list(github_sign_in.read_choice_token(good, person[0])) == [number]
        payload = json.loads(decrypt_credential(good))
        other_type = encrypt_credential(json.dumps({**payload, "type": "something_else"}))
        monkeypatch.setattr(github_sign_in, "CHOICE_MINUTES", -1)
        expired = github_sign_in.create_choice_token(person[0], [account])
        session_like = jwt.encode({**payload, "exp": 9_999_999_999}, settings.JWT_SECRET, algorithm="HS256")
        for proof in (expired, other_type, session_like, "AAAA" + good[4:], "", "nonsense"):
            await _refused(_connect(session, person, number, proof), 403, "GITHUB_PROOF_REQUIRED")
        await _nothing_stored(session, person)


def test_a_choice_token_has_a_limited_size(caplog):
    many = [{"id": i, "name": f"acme/{i}"} for i in range(12_000)]
    accounts = [github_sign_in.GitHubAccount(str(n), "acme", "User", "ok", many) for n in (1, 2)]
    person = uuid.uuid4()
    proof = github_sign_in.read_choice_token(github_sign_in.create_choice_token(person, accounts), person)
    assert [len(proof[n].repositories) for n in ("1", "2")] == [5_000, 5_000]
    assert "keeps 5000 repositories" in caplog.text


async def test_nothing_installed_yet_says_so(db, github):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        assert await _sign_in(session, person, github) == {"status": "install"}
        await _nothing_stored(session, person)
    assert github.revoked == [USER_TOKEN]


async def test_an_account_the_person_can_only_read_is_not_connected(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        choice = await _sign_in(session, person, github)
        assert [(a["repositories"], a["state"]) for a in choice["accounts"]] == [(0, "read_only")]
        await _refused(_connect(session, person, number, choice["proof"]), 403, "GITHUB_ACCOUNT_NOT_ALLOWED")
        await _nothing_stored(session, person)


async def test_the_person_can_ask_for_the_list_or_come_from_another_installation(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        asked = await _sign_in(session, person, github, choose=True)
        assert (asked["status"], asked["preselected"], asked["missing"]) == ("choose", None, None)
        # Installed a second ago and not on GitHub's list yet: nothing is preselected, and we say so.
        fresh = _number()
        late = await _sign_in(session, person, github, installation_id=fresh)
        assert (late["status"], late["preselected"], late["missing"]) == ("choose", None, fresh)
        # Looking again with the number: preselected once GitHub lists it, but never connected without a click.
        github.install(fresh, "newer", {"newer/x": True})
        again = await _sign_in(session, person, github, choose=True, installation_id=fresh)
        assert (again["status"], again["preselected"], again["missing"]) == ("choose", fresh, None)
        github.installations.pop(fresh)
        await _nothing_stored(session, person)
        assert await _sign_in(session, person, github, installation_id=number) == _connected()


async def test_the_account_the_person_came_from_is_preselected_when_it_is_usable(db, github):  # noqa: F811
    sessions, seeded = db
    good, read_only = _number(), _number()
    github.install(good, "acme", {"acme/blog": True})
    github.install(read_only, "other", {"other/x": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        for hint, preselected in ((good, good), (read_only, None)):
            choice = await _sign_in(session, person, github, installation_id=hint)
            assert (choice["preselected"], choice["missing"]) == (preselected, None)


@pytest.mark.parametrize("answer, state", [
    (httpx.Response(403, json={"message": "Resource protected by organization SAML enforcement"}), "closed"),
    (httpx.Response(404, json={}), "closed"),
    (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}, json={}), "failed"),
    (httpx.Response(403, headers={"retry-after": "60"}, json={}), "failed"),
    (httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"}), "failed"),
    (httpx.Response(429, json={}), "failed"),
    (httpx.Response(500, text="<html>"), "failed"),
    (httpx.Response(200, json=["odd"]), "failed"),
    (httpx.Response(200, json={"repositories": None}), "failed"),
    (httpx.ConnectTimeout("slow"), "failed"),
])
async def test_an_organization_that_cannot_be_read_says_why_and_hides_no_other(db, github, answer, state):  # noqa: F811
    sessions, seeded = db
    closed, open_ = _number(), _number()
    github.install(closed, "sso", {"sso/x": True}, day=1)
    github.install(open_, "acme", {"acme/blog": True}, day=2)
    github.lists = {closed: answer}
    async with sessions() as session:
        person = await _person(session, seeded)
        choice = await _sign_in(session, person, github)
        assert [(a["login"], a["state"]) for a in choice["accounts"]] == [("acme", "ok"), ("sso", state)]
        await _refused(_connect(session, person, closed, choice["proof"]), 403, "GITHUB_ACCOUNT_NOT_ALLOWED")
        await _connect(session, person, open_, choice["proof"])
    assert github.revoked == [USER_TOKEN]


async def test_a_slow_organization_is_left_out_in_time(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    monkeypatch.setattr(github_sign_in, "SIGN_IN_SECONDS", 1.0)
    slow, quick = _number(), _number()
    github.install(slow, "slow", {"slow/x": True}, day=1)
    github.install(quick, "acme", {"acme/blog": True}, day=2)
    github.lists = {slow: 60.0}
    async with sessions() as session:
        person = await _person(session, seeded)
        before = asyncio.all_tasks()
        choice = await _sign_in(session, person, github)
        assert [(a["login"], a["state"]) for a in choice["accounts"]] == [("acme", "ok"), ("slow", "failed")]
        assert asyncio.all_tasks() <= before  # no request is left running
    assert github.revoked == [USER_TOKEN]


async def test_entries_without_an_id_or_a_name_are_skipped(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    good = {"id": 9, "full_name": "acme/blog", "permissions": {"push": True}}
    github.installation_list = httpx.Response(200, json={"installations": [
        None, {}, {"id": None}, {"id": int(number), "account": None, "target_type": None},
    ]})
    github.lists = {number: httpx.Response(200, json={"repositories": [
        None, "x", {}, {"id": 1}, {"full_name": "acme/x", "permissions": {"push": True}},
        {"id": 2, "full_name": "acme/y", "permissions": None}, good,
    ]})}
    async with sessions() as session:
        person = await _person(session, seeded)
        assert await _sign_in(session, person, github) == _connected()
        assert (await _credential(session, person))["writable_repos"] == [{"id": 9, "name": "acme/blog"}]


async def test_a_list_that_is_cut_is_logged(db, github, caplog, monkeypatch):  # noqa: F811
    sessions, seeded = db
    monkeypatch.setattr(github_integration, "_MAX_PAGES_OF_A_PERSON", 1)
    github.install(_number(), "acme", {f"acme/r{i}": True for i in range(101)})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        assert len(await _listed(session, person)) == 100
    assert "was cut after 100 entries" in caplog.text


@pytest.mark.parametrize("known", [False, True])
async def test_a_number_without_proof_is_refused(db, github, known):  # noqa: F811
    """Also the number the account kept from before this rule: it proves itself once."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number if known else None)
        await _refused(_connect(session, person, number), 403, "GITHUB_PROOF_REQUIRED")
        assert await _credential(session, person) is None
        await _sign_in(session, person, github)
        assert (await _connect(session, person, number))["connected"] is True


async def test_a_reconnect_needs_no_new_sign_in_for_thirty_days(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/secret": False})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        second = await _second_client(session, person)
        asked = len(github.requests)
        assert (await _connect(session, second, number))["connected"] is True
        assert len(github.requests) == asked
        assert await _listed(session, second) == ["acme/blog"]
        # The proof is for that number only.
        await _refused(_connect(session, second, _number()), 403, "GITHUB_PROOF_REQUIRED")
        assert await _account(session, person) == (number, True)

        # Connecting again does not make the proof younger, and after 30 days it is over.
        assert (await _credential(session, second))["writable_at"] == (await _credential(session, person))["writable_at"]
        await _proven_at(session, person, datetime.now(timezone.utc) - timedelta(days=30, minutes=1))
        await _refused(_connect(session, second, number), 403, "GITHUB_PROOF_REQUIRED")
        # The connection itself is never asked: its list and its repository go on working.
        assert await _listed(session, second) == ["acme/blog"]
        await _select(session, second, "acme/blog")


@pytest.mark.parametrize("touched_last", ["the older list", "the newer list"])
async def test_the_list_github_confirmed_last_counts(db, github, touched_last):  # noqa: F811
    """A repository the person lost does not come back through an older list, however fresh that row looks."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/lost": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        second, third = await _second_client(session, person), await _second_client(session, person)
        github.installations[number]["repos"]["acme/lost"] = False
        await _sign_in(session, second, github)
        last = person if touched_last == "the older list" else second
        for who in (person, second):
            await session.execute(PlatformConnection.__table__.update().where(
                PlatformConnection.client_id == who[1]
            ).values(updated_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=0 if who == last else 5)))
        await session.commit()
        await _connect(session, third, number)
        assert await _listed(session, third) == ["acme/blog"]

        # The connections with the newest list are gone: the older list is no answer to the newest proof.
        for who in (second, third):
            await session.execute(PlatformConnection.__table__.delete().where(PlatformConnection.client_id == who[1]))
        await session.commit()
        session.expire_all()
        await _refused(_connect(session, third, number), 403, "GITHUB_PROOF_REQUIRED")


async def test_a_proven_number_without_a_list_signs_in_first(db, github):  # noqa: F811
    """After every disconnect there is no list, so connecting would only lead to a second question."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number, proven=True)
        await _refused(_connect(session, person, number), 403, "GITHUB_PROOF_REQUIRED")
        assert await _credential(session, person) is None


async def test_a_connection_from_before_signs_in_before_it_changes_the_repository(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    old = {"installation_id": number, "installation_token": "t", "expires_at": "", "repo_full_name": "acme/blog"}
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number, credential=old)
        await _refused(list_github_repos(person[1], _me(person), session), 403, "GITHUB_PROOF_REQUIRED")
        await _refused(_select(session, person, "acme/blog"), 403, "GITHUB_PROOF_REQUIRED")
        # Same installation, repository still allowed: it stays chosen.
        assert await _sign_in(session, person, github) == _connected("acme/blog")
        assert (await _credential(session, person))["repo_full_name"] == "acme/blog"


async def test_a_reconnect_keeps_the_repository_and_its_settings(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        await _select(session, person, "acme/blog")
        await publishing.update_github_settings(
            person[1], publishing.GitHubSettingsRequest(direct_commit_default=True), _me(person), session
        )
        assert await _sign_in(session, person, github) == _connected("acme/blog")
        assert (await _connect(session, person, number))["account_identifier"] == "acme/blog"
        kept = await _credential(session, person)
        assert kept["repo_full_name"] == "acme/blog" and kept["direct_commit_default"] is True


async def test_a_chosen_repository_is_never_replaced_without_a_click(db, github):  # noqa: F811
    sessions, seeded = db
    first, other = _number(), _number()
    github.install(first, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        await _select(session, person, "acme/blog")
        before = await _credential(session, person)

        # The only account GitHub lists is another one: the person decides.
        github.installations.clear()
        github.install(other, "new", {"new/site": True})
        choice = await _sign_in(session, person, github)
        assert (choice["status"], choice["current_repository"]) == ("choose", "acme/blog")
        assert choice["accounts"][0]["keeps_repository"] is False
        assert await _credential(session, person) == before

        await _connect(session, person, other, choice["proof"])
        after = await _credential(session, person)
        assert (after["installation_id"], after["repo_full_name"]) == (other, None)


async def test_a_repository_the_person_lost_is_not_kept(db, github):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True, "acme/site": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        await _select(session, person, "acme/blog")
        second = await _second_client(session, person)
        github.installations[number]["repos"]["acme/blog"] = False
        await _sign_in(session, second, github)
        await _refused(_connect(session, person, number), 409, "GITHUB_CHOICE_REQUIRED")
        assert (await _credential(session, person))["repo_full_name"] == "acme/blog"
        choice = await _sign_in(session, person, github)
        assert choice["accounts"][0]["keeps_repository"] is False
        await _connect(session, person, number, choice["proof"])
        assert (await _credential(session, person))["repo_full_name"] is None


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("status, answer", [(404, 409), (403, 409), (500, 400), (401, 400)])
async def test_a_removed_or_suspended_installation_says_so(db, github, monkeypatch, on, status, answer):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        await _select(session, person, "acme/blog")
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "app-secret" if on else "")
        github.no_token = {number: status}
        gone = "GITHUB_INSTALLATION_GONE" if answer == 409 else None
        await _refused(_connect(session, person, number), answer, gone or "GITHUB_TOKEN_EXCHANGE_FAILED")
        await _overwrite(session, person, {**await _credential(session, person), "expires_at": ""})
        await _refused(
            list_github_repos(person[1], _me(person), session), answer, gone or "GITHUB_TOKEN_REFRESH_FAILED"
        )
        assert (await _credential(session, person))["repo_full_name"] == "acme/blog"


async def test_a_number_from_before_a_reinstall_leads_to_the_new_one(db, github):  # noqa: F811
    """The uninstall cleared the account's number, and the old one comes back from the connection."""
    sessions, seeded = db
    old, new = _number(), _number()
    github.no_token = {old: 404}
    github.install(new, "acme", {"acme/blog": True})
    credential = {"installation_id": old, "installation_token": "t", "expires_at": "", "repo_full_name": "acme/blog"}
    async with sessions() as session:
        person = await _person(session, seeded, credential=credential)
        assert await get_existing_github_installation_id(None, _me(person), session) == {"installation_id": old}
        assert await _account(session, person) == (old, False)
        await _refused(_connect(session, person, old), 403, "GITHUB_PROOF_REQUIRED")
        choice = await _sign_in(session, person, github)
        assert (await _connect(session, person, new, choice["proof"]))["connected"] is True
        assert await _account(session, person) == (new, True)


async def test_the_lookup_prefers_the_clients_own_installation(db, github):  # noqa: F811
    sessions, seeded = db
    own, latest = _number(), _number()
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=latest, credential={"installation_id": own})
        stranger = await _person(session, seeded)
        second = await _second_client(session, person)
        for client_id, number in ((person[1], own), (second[1], latest), (None, latest)):
            assert await get_existing_github_installation_id(client_id, _me(person), session) == {"installation_id": number}
        await _refused(get_existing_github_installation_id(person[1], _me(stranger), session), 403, "FORBIDDEN")


async def test_the_backfill_never_overwrites_a_number_proven_meanwhile(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    old, proven = _number(), _number()
    async with sessions() as session:
        person = await _person(session, seeded, credential={"installation_id": old})
        execute, updates = session.execute, []

        async def execute_late(statement, *args, **kwargs):
            if statement.is_update and not updates:  # another window proves a number just before the backfill
                updates.append(statement)
                await execute(User.__table__.update().where(User.id == person[0]).values(
                    github_installation_id=proven, github_installation_proven_at=datetime.now(timezone.utc)
                ))
            return await execute(statement, *args, **kwargs)

        monkeypatch.setattr(session, "execute", execute_late)
        assert await get_existing_github_installation_id(None, _me(person), session) == {"installation_id": old}
        assert updates
        assert await _account(session, person) == (proven, True)


async def test_an_answer_from_github_changes_only_its_own_fields(db, github, monkeypatch):  # noqa: F811
    """Somebody changes the connection while we wait for GitHub: their change stays."""
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        person = await _person(session, seeded)
        await _sign_in(session, person, github)
        find = github_integration.find_installation_repository
        meanwhile = {"direct_commit_default": True}

        async def slow(token, name):
            await _overwrite(session, person, {**await _credential(session, person), **meanwhile})
            return await find(token, name)

        monkeypatch.setattr(github_integration, "find_installation_repository", slow)
        await _select(session, person, "acme/blog")
        saved = await _credential(session, person)
        assert saved["direct_commit_default"] is True and saved["repo_full_name"] == "acme/blog"

        meanwhile = {"installation_id": _number(), "repo_full_name": None}
        await _refused(_select(session, person, "acme/blog"), 409, "GITHUB_CONNECTION_CHANGED")
        assert (await _credential(session, person))["repo_full_name"] is None


async def test_finding_the_framework_stores_the_result_and_the_new_token(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    number = _number()
    old = {"installation_id": number, "installation_token": "t", "expires_at": "", "repo_full_name": "acme/blog"}
    result = {"detected_framework": "jekyll", "publish_path": "_posts", "confidence": "high", "signals": [], "candidates": []}
    monkeypatch.setattr(publishing.repo_detection, "detect_framework", AsyncMock(return_value=result))
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number, credential=old)
        assert await detect_github_framework(person[1], _me(person), session) == result
        saved = await _credential(session, person)
        assert saved["detected_framework"] == "jekyll" and saved["installation_token"] == f"ghs_{number}"


async def test_an_organization_approved_later_connects(db, github):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person = await _person(session, seeded)
        assert await _sign_in(session, person, github) == {"status": "install"}
        number = _number()
        github.install(number, "acme", {"acme/blog": True})  # an owner approved it
        assert await _sign_in(session, person, github) == _connected()
        assert await _account(session, person) == (number, True)


async def test_two_people_of_one_organization_both_connect(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    number = _number()
    github.install(number, "acme", {"acme/blog": True})
    async with sessions() as session:
        people = [await _person(session, seeded) for _ in range(2)]
        for person in people:
            assert await _sign_in(session, person, github) == _connected()
            assert await _account(session, person) == (number, True)
        # With the sign-in switched off, both can still connect again.
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
        for person in people:
            assert (await _connect(session, person, number))["connected"] is True


@pytest.mark.parametrize("answer", [
    httpx.Response(200, json={"error": "bad_verification_code", "error_description": "The code is incorrect"}),
    httpx.Response(200, json={"error": "bad_verification_code", "access_token": USER_TOKEN}),
    httpx.Response(200, json=["odd"]),
    httpx.Response(200, json={"access_token": {"odd": USER_TOKEN}}),
    httpx.Response(500, text="<html>"),
    httpx.ConnectTimeout("slow"),
])
async def test_a_failed_exchange_stores_nothing(db, github, caplog, monkeypatch, answer):  # noqa: F811
    sessions, seeded = db
    github.install(_number(), "acme", {"acme/blog": True})
    github.exchange = answer
    order = []
    monkeypatch.setattr(publishing, "mark_private", lambda: order.append(("private", len(github.requests))))
    async with sessions() as session:
        person = await _person(session, seeded)
        with pytest.raises(HTTPException) as refused:
            await _sign_in(session, person, github)
        assert refused.value.status_code == 502
        assert refused.value.detail["error"] == {
            "code": "GITHUB_SIGN_IN_FAILED", "detail": {},
            "message": "GitHub did not confirm your sign-in. Try again from the GitHub Pages card.",
        }
        # Nothing hangs on the refusal that could lead an error report to the code or the token.
        assert refused.value.__context__ is None and refused.value.__cause__ is None
        await _nothing_stored(session, person)
    assert order == [("private", 0)]  # marked before GitHub was asked
    assert "GitHub sign-in failed" in caplog.text and USER_TOKEN not in caplog.text


@pytest.mark.parametrize("answer", [
    httpx.ConnectTimeout("slow"), httpx.Response(401, json={}), httpx.Response(200, json=None),
    httpx.Response(200, json={"installations": {}}),
])
async def test_a_failed_list_of_installations_stores_nothing(db, github, answer):  # noqa: F811
    sessions, seeded = db
    github.installation_list = answer
    async with sessions() as session:
        person = await _person(session, seeded)
        with pytest.raises(HTTPException) as refused:
            await _sign_in(session, person, github)
        assert refused.value.status_code == 502 and refused.value.__context__ is None
        await _nothing_stored(session, person)
    assert github.revoked == [USER_TOKEN]


async def test_a_proof_makes_the_request_private(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    marked = []
    monkeypatch.setattr(publishing, "mark_private", lambda: marked.append(True))
    async with sessions() as session:
        person = await _person(session, seeded)
        await _refused(_connect(session, person, _number()), 403, "GITHUB_PROOF_REQUIRED")
        assert marked == []
        await _refused(_connect(session, person, _number(), "x"), 403, "GITHUB_PROOF_REQUIRED")
        assert marked == [True]


async def test_nobody_signs_in_for_another_persons_client_or_while_it_is_off(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    async with sessions() as session:
        person, stranger = await _person(session, seeded), await _person(session, seeded)
        await _refused(_callback(session, (stranger[0], person[1])), 403, "FORBIDDEN")
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
        await _refused(_callback(session, person), 400, "GITHUB_SIGN_IN_OFF")
    assert github.requests == []


@pytest.mark.parametrize("extra", [{}, {"writable_repos": [], "writable_at": "2026-01-01T00:00:00+00:00"}])
async def test_a_connection_from_before_publishes_unasked(db, github, monkeypatch, extra):  # noqa: F811
    """The real publish path, with the sign-in on: the proof rules never run there."""
    sessions, seeded = db
    number = _number()
    old = {
        "installation_id": number, "installation_token": "t", "expires_at": "2026-01-01T00:00:00Z",
        "repo_full_name": "acme/blog", "detected_framework": "jekyll", "publish_path": "", **extra,
    }
    commit = AsyncMock(return_value="abc1234")
    monkeypatch.setattr(github_integration, "create_file_commit", commit)
    monkeypatch.setattr(github_integration, "get_file_contents", AsyncMock(return_value=None))
    monkeypatch.setattr(github_integration, "get_repo_root_contents", AsyncMock(return_value=[]))
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=number, credential=old)
        monkeypatch.setattr(session, "add", lambda row: None)  # the campaign below is no database row
        campaign = SimpleNamespace(
            client_id=person[1], blog_html="<h1>Hello</h1><p>Text</p>", voice_score=None, github_pr_url=None
        )
        result = await publish_service._publish_github(campaign, dict(old), session)
        assert result == {"status": "success", "commit_sha": "abc1234"}
        token, repository, path = commit.await_args.args[:3]
        assert (token, repository) == (f"ghs_{number}", "acme/blog")
        assert path.startswith("_posts/") and path.endswith("-hello.md")
        saved = await _credential(session, person)
        assert saved["installation_token"] == f"ghs_{number}" and saved["repo_full_name"] == "acme/blog"


async def test_a_token_refresh_while_publishing_does_not_undo_a_switch(db, github):  # noqa: F811
    sessions, seeded = db
    old, new = _number(), _number()
    now = {"installation_id": new, "installation_token": "new", "expires_at": "", "repo_full_name": "new/site"}
    async with sessions() as session:
        person = await _person(session, seeded, credential=now)
        stale = {"installation_id": old, "installation_token": "t", "expires_at": "", "repo_full_name": "acme/blog"}
        cred = await publish_service._refresh_token_if_needed(stale, session, person[1])
        assert cred["installation_token"] == f"ghs_{old}"  # this publish goes on
        assert await _credential(session, person) == now


@pytest.mark.parametrize("client_id, secret, key, warned", [
    ("Iv1.app", "", "key", True), ("", "secret", "key", True), ("Iv1.app", "secret", "key", False), ("", "", "", False),
])
def test_the_start_warns_when_the_app_has_no_sign_in(monkeypatch, caplog, client_id, secret, key, warned):
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_ID", client_id)
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", secret)
    monkeypatch.setattr(settings, "GITHUB_APP_PRIVATE_KEY", key)
    github_sign_in.warn_when_off()
    assert ("GITHUB_APP_CLIENT_SECRET" in caplog.text) is warned
    assert github_sign_in.is_on() is bool(client_id and secret)


def test_spaces_around_the_apps_values_are_dropped():
    from app.core.config import Settings

    read = Settings(GITHUB_APP_CLIENT_ID=" Iv1.app\n", GITHUB_APP_CLIENT_SECRET="  \n")
    assert (read.GITHUB_APP_CLIENT_ID, read.GITHUB_APP_CLIENT_SECRET) == ("Iv1.app", "")


async def test_with_the_sign_in_off_another_number_drops_the_proof(db, github, monkeypatch):  # noqa: F811
    sessions, seeded = db
    first, second = _number(), _number()
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")
    monkeypatch.setattr(
        github_integration, "get_installation_created_at", AsyncMock(return_value=datetime.now(timezone.utc))
    )
    async with sessions() as session:
        person = await _person(session, seeded, installation_id=first, proven=True)
        await _connect(session, person, first)
        assert await _account(session, person) == (first, True)
        await _connect(session, person, second)
        assert await _account(session, person) == (second, False)


@pytest.mark.parametrize("body", [
    {"state": "short", "code_challenge": "c" * 43},
    {"state": "s" * 64, "code_challenge": "c" * 42},
    {"state": "s&redirect_uri=x" * 4, "code_challenge": "c" * 43},
])
def test_the_start_takes_only_state_and_pkce_values(body):
    with pytest.raises(ValidationError):
        GitHubSignInStartRequest(**body)
