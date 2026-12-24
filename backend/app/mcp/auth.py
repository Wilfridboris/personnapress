"""Token check and rate limits for ``/mcp``.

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
from dataclasses import dataclass
from datetime import timezone
from typing import Iterable, Optional

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.db import connection
from app.db.repositories.agent_tokens import (
    SCOPE_FULL,
    get_active_agent_token,
    hash_token,
    looks_like_agent_token,
    needs_touch,
    touch_last_used,
)

logger = logging.getLogger(__name__)

RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_CALLS = 120
#: All tokens of one user together: two busy agents.
USER_RATE_LIMIT_CALLS = 240
FAILED_TOKENS_PER_ADDRESS = 30
_KNOWN_GOOD_TOKENS = 10_000


@dataclass(frozen=True)
class Agent:
    """Who is calling: the token's user and what the token allows."""

    user_id: str
    token_id: str
    full_access: bool


def hash_bearer(headers: Iterable[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """The headers with the raw access token replaced by its hash, and anything else sent there blanked.

    A hash sent from outside is hashed again or blanked, so it never opens anything.
    """

    def _safe(value: bytes) -> bytes:
        kind, _, token = value.decode("latin-1").partition(" ")
        if kind.lower() != "bearer":
            return b"none"
        return b"Bearer " + (hash_token(token).encode() if looks_like_agent_token(token) else b"invalid")

    return [(name, _safe(value) if name.lower() == b"authorization" else value) for name, value in headers]


class AgentTokenVerifier(TokenVerifier):
    """Reads the hash ``hash_bearer`` left in the header, never a raw token."""

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        if token == "invalid":
            return None
        # The session closes here: no connection is held while a tool runs.
        async with connection.AsyncSessionLocal() as session:
            record = await get_active_agent_token(session, token)
            if record is None:
                return None
            token_id, user_id = str(record.id), str(record.user_id)
            scope, expires_at = record.scope, record.expires_at
            if needs_touch(record):
                try:
                    await touch_last_used(session, record.id)
                    await session.commit()
                except Exception as exc:
                    logger.warning("agent token last use not recorded token=%s: %s", token_id, type(exc).__name__)
        return AccessToken(
            token=token_id,
            client_id=token_id,
            subject=user_id,
            scopes=[scope],
            expires_at=int(expires_at.replace(tzinfo=timezone.utc).timestamp()) if expires_at else None,
        )


def current_agent() -> Optional[Agent]:
    """The agent of the request being served, or None outside one."""
    access = get_access_token()
    if access is None or not access.subject:
        return None
    return Agent(user_id=access.subject, token_id=access.client_id, full_access=SCOPE_FULL in access.scopes)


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
    """Stops an address that keeps sending tokens that do not work.

    Over the limit its requests are answered before any database work, except
    those with a token that worked lately: AI apps send many people's calls
    from one address, and one of them must not lock the others out. Such a
    token is still checked like any other.
    """

    def __init__(self) -> None:
        self._failures = SlidingWindow(FAILED_TOKENS_PER_ADDRESS)
        self._good: OrderedDict[bytes, None] = OrderedDict()

    def wait(self, scope: Scope, bearer: Optional[bytes]) -> Optional[int]:
        """Seconds to wait when this request must not be looked at now."""
        if bearer is None or bearer in self._good:
            return None
        return self._failures.wait(client_address(scope))

    def note(self, scope: Scope, bearer: Optional[bytes]) -> None:
        """Count what the token check said, whatever the path and the answer were.

        The check leaves its result in ``scope``; it left none if it broke down.
        A request without any token is how an app says hello, not an attempt.
        """
        if bearer is None or "user" not in scope:
            return
        if isinstance(scope["user"], AuthenticatedUser):
            self._remember(bearer)
        else:
            self._good.pop(bearer, None)
            self._failures.add(client_address(scope))

    def _remember(self, bearer: bytes) -> None:
        self._good[bearer] = None
        self._good.move_to_end(bearer)
        if len(self._good) > _KNOWN_GOOD_TOKENS:
            self._good.popitem(last=False)


def bearer_of(headers: Iterable[tuple[bytes, bytes]]) -> Optional[bytes]:
    """What ``hash_bearer`` left in the header, or None when no token was sent."""
    return next((v for k, v in headers if k.lower() == b"authorization" and v != b"none"), None)
