"""Proof that a person can use a GitHub installation (story 36-3).

Our app's key opens every installation, so the number alone proves nothing. The
person signs in at GitHub, GitHub says which installations and repositories they
can write to, and only those are accepted. The user token lives inside
``read_accounts`` and nowhere else.
"""
import asyncio
import json
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from urllib.parse import urlencode

from app.core.config import settings
from app.core.exceptions import PlatformError
from app.core.security import decrypt_credential, encrypt_credential
from app.integrations import github as github_integration

logger = logging.getLogger(__name__)

CHOICE_MINUTES = 10
#: How long GitHub's word counts for connecting again. Connections that exist are never asked.
PROOF_DAYS = 30
#: For everything we ask GitHub during one sign-in.
SIGN_IN_SECONDS = 25.0
_CHOICE_TOKEN_TYPE = "github_accounts"
_LISTS_AT_ONCE = 5
#: Repositories in one choice token, shared between the accounts.
_CHOICE_REPOSITORIES = 10_000

#: ok: can be connected. read_only: no repository to write to. closed: GitHub refused
#: the list (single sign-on, for example). failed: GitHub did not answer in time.
AccountState = Literal["ok", "read_only", "suspended", "closed", "failed"]


@dataclass(frozen=True)
class GitHubAccount:
    """One installation the person can see, with the repositories they can push to: {id, name}."""

    installation_id: str
    login: str
    type: str
    state: AccountState
    repositories: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Proof:
    """What GitHub confirmed for one installation, and when."""

    repositories: list
    at: datetime
    #: The account's name on GitHub. Connections from before do not know it.
    login: Optional[str] = None


class RepositoryList:
    """Finds a repository in a stored list: by GitHub's id, or by name where an id is missing."""

    def __init__(self, stored: Iterable):
        self._ids: set[int] = set()
        self._names: set[str] = set()
        self._names_without_id: set[str] = set()
        for entry in stored:
            number, name = (entry.get("id"), entry.get("name")) if isinstance(entry, dict) else (None, entry)
            self._names.add(str(name).lower())
            if number is None:
                self._names_without_id.add(str(name).lower())
            else:
                self._ids.add(number)

    def has(self, number: Optional[int], full_name: str) -> bool:
        if number is None:
            return full_name.lower() in self._names
        return number in self._ids or full_name.lower() in self._names_without_id


def is_on() -> bool:
    return bool(settings.GITHUB_APP_CLIENT_ID and settings.GITHUB_APP_CLIENT_SECRET)


def warn_when_off() -> None:
    if settings.GITHUB_APP_PRIVATE_KEY and not is_on():
        logger.warning(
            "The GitHub App is configured without GITHUB_APP_CLIENT_SECRET: people connect GitHub "
            "without proving that they can use the installation. See docs/launch-runbook.md (GitHub App)."
        )


def redirect_uri() -> str:
    """Must be a Callback URL of the GitHub App, letter for letter."""
    return f"{settings.APP_URL.rstrip('/')}/api/auth/github/callback"


def authorize_url(state: str, code_challenge: str, choose: bool = False) -> str:
    """``choose``: GitHub also asks which of its users to sign in as."""
    return "https://github.com/login/oauth/authorize?" + urlencode({
        "client_id": settings.GITHUB_APP_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        **({"prompt": "select_account"} if choose else {}),
    })


def still_proven(proven_at: Optional[datetime]) -> bool:
    if proven_at is None:
        return False
    return datetime.now(timezone.utc) - as_utc(proven_at) < timedelta(days=PROOF_DAYS)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def _read_account(user_token: str, found: dict, gate: asyncio.Semaphore) -> GitHubAccount:
    state: AccountState = "suspended"
    repositories: list[dict] = []
    if not found["suspended"]:
        try:
            async with gate:
                repositories = await github_integration.list_writable_repositories(user_token, found["id"])
            state = "ok" if repositories else "read_only"
        except github_integration.GitHubListError as e:
            state = "closed" if e.closed else "failed"
            logger.warning("GitHub installation %s could not be read (%s): %s", found["id"], state, e.message)
    return GitHubAccount(found["id"], found["login"], found["type"], state, repositories)


async def read_accounts(code: str, code_verifier: str) -> list[GitHubAccount]:
    """The installations this person can see, newest first.

    One account that fails or is slow is marked and the others still count. No
    request to GitHub is left running, and the user token is ended at the end.
    """
    clock = asyncio.get_running_loop().time
    deadline = clock() + SIGN_IN_SECONDS
    token = None
    tasks: list[asyncio.Task[GitHubAccount]] = []
    try:
        try:
            async with asyncio.timeout_at(deadline):
                token = await github_integration.exchange_sign_in_code(code, code_verifier, redirect_uri())
                installations = await github_integration.list_user_installations(token)
        except TimeoutError:
            raise PlatformError("github", 0, "GitHub took too long.") from None
        if not installations:
            return []
        gate = asyncio.Semaphore(_LISTS_AT_ONCE)
        tasks = [asyncio.create_task(_read_account(token, found, gate)) for found in installations]
        await asyncio.wait(tasks, timeout=max(0.0, deadline - clock()))
        accounts = []
        for task, found in zip(tasks, installations):
            if task.done() and not task.cancelled() and task.exception() is None:
                accounts.append(task.result())
            else:
                logger.warning("GitHub installation %s could not be read in time", found["id"])
                accounts.append(GitHubAccount(found["id"], found["login"], found["type"], "failed"))
        return accounts
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if token is not None:
            await github_integration.revoke_user_token(token)


def create_choice_token(user_id: uuid.UUID, accounts: list[GitHubAccount]) -> str:
    """What GitHub confirmed, for this person only, for the time they need to choose.

    Encrypted, because it names private repositories, and the encryption also
    proves that we made it. It is no JWT, so it can never pass for a session.
    """
    usable = [a for a in accounts if a.state == "ok"]
    each = _CHOICE_REPOSITORIES // max(1, len(usable))
    for account in usable:
        if len(account.repositories) > each:
            logger.warning("GitHub installation %s: the choice keeps %s repositories", account.installation_id, each)
    now = datetime.now(timezone.utc)
    return encrypt_credential(json.dumps({
        "type": _CHOICE_TOKEN_TYPE,
        "uid": str(user_id),
        "at": now.isoformat(),
        "exp": (now + timedelta(minutes=CHOICE_MINUTES)).isoformat(),
        "accounts": {a.installation_id: {"login": a.login, "repositories": a.repositories[:each]} for a in usable},
    }))


def read_choice_token(token: str, user_id: uuid.UUID) -> Optional[dict[str, Proof]]:
    """Proof by installation id, or None when the token is expired, forged or somebody else's."""
    try:
        payload = json.loads(decrypt_credential(token))
        if payload["type"] != _CHOICE_TOKEN_TYPE or payload["uid"] != str(user_id):
            return None
        if datetime.now(timezone.utc) >= datetime.fromisoformat(payload["exp"]):
            return None
        at = datetime.fromisoformat(payload["at"])
        return {number: Proof(a["repositories"], at, a["login"]) for number, a in payload["accounts"].items()}
    except Exception:  # whatever a made-up token breaks
        return None
