"""Token check and rate limits for ``/mcp``.

Two kinds of token open it: an access token a person made and pasted
(``ppa_``), and the hourly one of an app they signed in with (``ppo_``, see
``app.mcp.oauth``). Both give the same two levels and share the limits.

``AgentTokenVerifier`` runs on every HTTP request, so a revoked or expired
token, a password reset or a deleted account stops an agent on its next call.
The raw token goes no further than ``hash_bearer``, at the door: an error report
carries the variables of every frame below, headers included. The verifier sees
the hash, and tools see the token's row id.
"""
import ipaddress
import logging
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Iterable, Iterator, Optional

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.db import connection
from app.db.repositories.agent_tokens import (
    SCOPE_FULL,
    agent_token_exists,
    get_active_agent_token,
    hash_token,
    looks_like_agent_token,
    needs_touch,
    touch_last_used,
)
from app.db.repositories.oauth import find_access, looks_like_access_token, touch_connection

logger = logging.getLogger(__name__)

RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_CALLS = 120
#: All tokens of one user together: two busy agents.
USER_RATE_LIMIT_CALLS = 240
FAILED_TOKENS_PER_ADDRESS = 30
_KNOWN_TOKENS = 10_000
#: Marks the hash of a signed-in app's token. A pasted token has a bare hash.
_APP_TOKEN = "app:"


@dataclass(frozen=True)
class Agent:
    """Who is calling: the token's user and what the token allows.

    ``token_id`` is the id of the access token, or of the connection of an app
    that signed in: its hourly tokens count as one.
    """

    user_id: str
    token_id: str
    full_access: bool
    signed_in: bool = False


def hash_bearer(headers: Iterable[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """The headers with the raw access token replaced by its hash, and anything else sent there blanked.

    A hash sent from outside is hashed again or blanked, so it never opens anything.
    """

    def _safe(value: bytes) -> bytes:
        kind, _, token = value.decode("latin-1").partition(" ")
        if kind.lower() != "bearer":
            return b"none"
        if looks_like_agent_token(token):
            return b"Bearer " + hash_token(token).encode()
        if looks_like_access_token(token):
            return f"Bearer {_APP_TOKEN}{hash_token(token)}".encode()
        return b"Bearer invalid"

    return [(name, _safe(value) if name.lower() == b"authorization" else value) for name, value in headers]


class AgentTokenVerifier(TokenVerifier):
    """Reads the hash ``hash_bearer`` left in the header, never a raw token."""

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        if token == "invalid":
            return None
        # The session closes here: no connection is held while a tool runs.
        async with connection.AsyncSessionLocal() as session:
            if token.startswith(_APP_TOKEN):
                access = await find_access(session, token.removeprefix(_APP_TOKEN))
                if access is not None:
                    mark_known()
                if access is None or not access.works:
                    return None
                record, expires_at, touch = access.connection, access.expires_at, touch_connection
            else:
                record, touch = await get_active_agent_token(session, token), touch_last_used
                if record is None:
                    if await agent_token_exists(session, token):
                        mark_known()
                    return None
                expires_at = record.expires_at
            verified = _verified(record, expires_at, signed_in=touch is touch_connection)
            if needs_touch(record):
                await _record_use(session, touch(session, record.id), verified.client_id)
        return verified


def _verified(record, expires_at: Optional[datetime], signed_in: bool) -> AccessToken:
    return AccessToken(
        token=str(record.id),
        client_id=str(record.id),
        subject=str(record.user_id),
        scopes=[record.scope],
        expires_at=int(expires_at.replace(tzinfo=timezone.utc).timestamp()) if expires_at else None,
        claims={"signed_in": signed_in},
    )


async def _record_use(session, touch: Awaitable[None], token_id: str) -> None:
    try:
        await touch
        await session.commit()
    except Exception as exc:
        logger.warning("agent token last use not recorded token=%s: %s", token_id, type(exc).__name__)


def current_agent() -> Optional[Agent]:
    """The agent of the request being served, or None outside one."""
    access = get_access_token()
    if access is None or not access.subject:
        return None
    return Agent(
        user_id=access.subject, token_id=access.client_id, full_access=SCOPE_FULL in access.scopes,
        signed_in=bool((access.claims or {}).get("signed_in")),
    )


_seen: ContextVar[Optional[set[str]]] = ContextVar("sent_token_seen", default=None)


def mark_known() -> None:
    """Say that the token or code being checked is one we gave out, whether or not it still works."""
    seen = _seen.get()
    if seen is not None:
        seen.add("known")


@contextmanager
def watch_known() -> Iterator[set[str]]:
    """The set is empty until ``mark_known`` is called inside the block."""
    seen: set[str] = set()
    reset = _seen.set(seen)
    try:
        yield seen
    finally:
        _seen.reset(reset)


class SlidingWindow:
    """Counts events per key: at most ``limit`` in any ``window`` seconds. In memory, like the app's other limits."""

    def __init__(self, limit: int, window: float = RATE_LIMIT_WINDOW_SECONDS):
        self.limit = limit
        self.window = window
        self._events: dict[str, deque[float]] = {}
        self._swept = time.monotonic()

    def wait(self, key: str) -> Optional[int]:
        """None while there is room, else the whole seconds until there is."""
        events = self._events.get(key)
        now = time.monotonic()
        while events and events[0] <= now - self.window:
            events.popleft()
        if not events or len(events) < self.limit:
            return None
        return max(1, int(events[0] + self.window - now) + 1)

    def add(self, key: str) -> None:
        now = time.monotonic()
        if now - self._swept > self.window:
            # Forget the keys gone quiet, once a window at most.
            self._swept = now
            for old in [k for k, events in self._events.items() if not events or events[-1] <= now - self.window]:
                del self._events[old]
        self._events.setdefault(key, deque(maxlen=self.limit)).append(now)


def too_many(wait: int) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"error": {
            "code": "RATE_LIMIT_EXCEEDED",
            "message": f"Too many calls. Wait {wait} seconds, then go on.",
            "detail": {},
        }},
        headers={"Retry-After": str(wait)},
    )


class TokenRateLimit:
    """The limits per token and, over all tokens of one user, per user.

    Wraps the MCP handler inside the token check, so a request without a valid
    token never counts here (``FailedTokens`` counts those). A refused request
    does not count either.
    """

    def __init__(self, app: ASGIApp):
        self.app = app
        self._tokens = SlidingWindow(RATE_LIMIT_CALLS)
        self._users = SlidingWindow(USER_RATE_LIMIT_CALLS)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        access = scope["user"].access_token
        wait = max(self._tokens.wait(access.client_id) or 0, self._users.wait(access.subject) or 0)
        if wait:
            await too_many(wait)(scope, receive, send)
            return
        self._tokens.add(access.client_id)
        self._users.add(access.subject)
        await self.app(scope, receive, send)


def client_address(scope: Scope) -> str:
    """Who sent the request, for counting.

    uvicorn has already put the address nginx saw in ``client`` (it trusts the
    forwarding header from this machine only, and takes its last entry), so a
    header the caller wrote is never read. An IPv6 caller owns a whole /64.
    """
    host = (scope.get("client") or ("unknown", 0))[0]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        return str(ipaddress.ip_network((address, 64), strict=False))
    return host


class FailedTokens:
    """Stops an address that keeps sending tokens we never gave out.

    Over the limit its requests are answered before any database work, except
    those with a token known from before: AI apps send many people's calls from
    one address, and one of them must not lock the others out. Such a token is
    still checked like any other. One that is known but expired or revoked is
    no guess. It counts against itself only.
    """

    def __init__(self) -> None:
        self._failures = SlidingWindow(FAILED_TOKENS_PER_ADDRESS)
        self._ended = SlidingWindow(FAILED_TOKENS_PER_ADDRESS)
        self._known: OrderedDict[bytes, None] = OrderedDict()

    def wait(self, scope: Scope, bearer: Optional[bytes]) -> Optional[int]:
        """Seconds to wait when this request must not be looked at now."""
        if bearer is None:
            return None
        if bearer in self._known:
            return self._ended.wait(bearer.decode("latin-1"))
        return self._failures.wait(client_address(scope))

    def note(self, scope: Scope, bearer: Optional[bytes], known: bool) -> None:
        """Count what the token check said, whatever the path and the answer were.

        The check leaves its result in ``scope``; it left none if it broke down.
        A request without any token is how an app says hello, not an attempt.
        """
        if bearer is None or "user" not in scope:
            return
        works = isinstance(scope["user"], AuthenticatedUser)
        if works or known:
            self.remember(bearer)
            if not works:
                self.count_ended(bearer)
        else:
            self._known.pop(bearer, None)
            self.count_unknown(scope)

    def count_unknown(self, scope: Scope) -> None:
        self._failures.add(client_address(scope))

    def count_ended(self, bearer: bytes) -> None:
        self._ended.add(bearer.decode("latin-1"))

    def remember(self, bearer: bytes) -> None:
        """Also for a token just given out: its first use comes from the same shared address."""
        self._known[bearer] = None
        self._known.move_to_end(bearer)
        if len(self._known) > _KNOWN_TOKENS:
            self._known.popitem(last=False)


def bearer_of(headers: Iterable[tuple[bytes, bytes]]) -> Optional[bytes]:
    """What ``hash_bearer`` left in the header, or None when no token was sent."""
    return next((v for k, v in headers if k.lower() == b"authorization" and v != b"none"), None)
