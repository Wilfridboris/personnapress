"""Calls the app's own REST routes in-process, as the token's user.

Every tool reaches data this way, so ownership checks, plan limits and publish
guards are the ones the web app uses. ``httpx.ASGITransport`` is not used: it
returns only when the route's BackgroundTasks have ended, which for a
generation is minutes. Here the call returns when the response body is
complete, and the route goes on in a task of its own, also when the agent has
gone away meanwhile.
"""
import asyncio
import contextvars
import json
import logging
import math
import re
import time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Coroutine, Mapping, Optional
from urllib.parse import quote, urlencode

from starlette.types import ASGIApp, Message

from app.core.security import create_agent_session_token
from app.core.sentry import agent_scope
from app.db.repositories.models import Platform

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
#: For one whole tool call: its wait for a turn and every route it calls. Below
#: nginx's 120 s, so the agent gets an answer and not a gateway error.
CALL_TIMEOUT_SECONDS = 110.0

_PLATFORM_NAMES = frozenset(p.value for p in Platform)
_PATH_PARAM = re.compile(r"\{(\w+)\}")
# Strong references: a task nobody holds can be garbage collected mid-flight.
_running: set[asyncio.Task] = set()

_GENERIC_ERROR = "Something went wrong in PersonPress. Try again in a few minutes."
_STATUS_CODES = {401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 422: "INVALID_INPUT", 429: "RATE_LIMIT_EXCEEDED"}


class ApiError(Exception):
    """A refusal the agent can read: our code, a plain message and safe details."""

    def __init__(self, code: str, message: str, *, status: int = 400, detail: Any = None, next_step: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail
        self.next_step = next_step
        #: Seconds to wait, when a limit said so.
        self.retry_after: Optional[int] = None


@dataclass(frozen=True)
class Route:
    """One REST route a tool may call: ``Route("GET", "/campaigns/{campaign_id}")``."""

    method: str
    path: str

    @classmethod
    def parse(cls, text: str) -> "Route":
        method, path = text.split(" ", 1)
        return cls(method, path)


def _path_value(name: str, value: Any) -> str:
    """A path value that is a UUID, a known platform name or a revision number, never free text."""
    if name == "platform":
        if value in _PLATFORM_NAMES:
            return str(value)
        raise ApiError("INVALID_INPUT", "This is not a platform PersonPress knows.", status=422)
    if name == "revision_number":
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return str(value)
        raise ApiError("INVALID_INPUT", "A revision number is a whole number from 1.", status=422)
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise ApiError("INVALID_INPUT", f"{name} is not a valid id.", status=422) from None


def _build_path(template: str, params: Mapping[str, Any]) -> str:
    return API_PREFIX + _PATH_PARAM.sub(lambda m: _path_value(m.group(1), params[m.group(1)]), template)


def _error_from(status: int, body: Any) -> ApiError:
    """The route's own code and message; anything unexpected becomes a generic sentence."""
    code = _STATUS_CODES.get(status, "REQUEST_FAILED")
    detail = body.get("detail") if isinstance(body, dict) else None
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
        error = detail["error"]
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return ApiError(str(error.get("code") or code), error["message"], status=status, detail=error.get("detail"))
    if isinstance(detail, list):
        # Pydantic's 422: the field and the reason, never the rejected value.
        problems = [
            f"{'.'.join(str(p) for p in item.get('loc', ())[1:]) or 'input'}: {item.get('msg', 'not valid')}"
            for item in detail if isinstance(item, dict)
        ]
        return ApiError("INVALID_INPUT", "; ".join(problems) or "The input is not valid.", status=status)
    if isinstance(detail, str) and status < 500:
        return ApiError(code, detail, status=status)
    return ApiError("INTERNAL_ERROR" if status >= 500 else code, _GENERIC_ERROR, status=status)


def error_place(exc: BaseException) -> str:
    """The type of an error and the lines it went through, for the log.

    Never the traceback object: error reports would add every frame's
    variables, and ours hold the agent's session and content. Nor the message,
    which can quote them.
    """
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    return f"{type(exc).__name__} at " + " > ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames)


class ApiCaller:
    """REST calls of one tool call, limited to the routes that tool declares and to one deadline."""

    def __init__(
        self,
        app: ASGIApp,
        user_id: str,
        routes: frozenset[Route],
        full_access: bool = False,
        timeout: Optional[float] = None,
    ):
        self.app = app
        self.user_id = user_id
        self.routes = routes
        self.full_access = full_access
        self._deadline = time.monotonic() + (CALL_TIMEOUT_SECONDS if timeout is None else timeout)
        self._unanswered: set[asyncio.Event] = set()
        self._wrote = False

    def time_left(self) -> float:
        """Seconds left of the tool call, for waits and routes together."""
        return max(0.0, self._deadline - time.monotonic())

    def unanswered(self) -> list[asyncio.Event]:
        """One event for each route that still runs after its caller stopped waiting."""
        return list(self._unanswered)

    async def get(self, path: str, query: Optional[Mapping[str, Any]] = None, **params: Any) -> Any:
        return await self.call("GET", path, query=query, **params)

    async def post(self, path: str, body: Any = None, **params: Any) -> Any:
        return await self.call("POST", path, body=body, **params)

    async def put(self, path: str, body: Any = None, **params: Any) -> Any:
        return await self.call("PUT", path, body=body, **params)

    async def patch(self, path: str, body: Any = None, **params: Any) -> Any:
        return await self.call("PATCH", path, body=body, **params)

    async def delete(self, path: str, **params: Any) -> Any:
        return await self.call("DELETE", path, **params)

    async def look(self, path: str, **params: Any) -> Optional[Any]:
        """A read that only adds detail to a change that is done: None when it fails, never an error."""
        try:
            return await self.get(path, **params)
        except ApiError as exc:
            logger.info("agent follow-up read failed %s: %s", path, exc.code)
            return None

    async def call(
        self, method: str, path: str, *, query: Optional[Mapping[str, Any]] = None, body: Any = None, **params: Any
    ) -> Any:
        """The route's JSON (None for an empty body). Raises ``ApiError`` for any refusal."""
        if Route(method, path) not in self.routes:
            raise RuntimeError(f"{method} {path} is not declared by this tool")
        url = _build_path(path, params)
        given = {k: v for k, v in (query or {}).items() if v is not None}
        if not self.time_left():
            raise self._out_of_time()
        try:
            async with asyncio.timeout(self.time_left()):
                status, raw, wait = await self._send(method, url, urlencode(given), body)
        except TimeoutError:
            raise self._out_of_time() from None
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        if status >= 400:
            error = _error_from(status, data)
            if status == 429 and wait:
                error.retry_after = wait
                error.message = f"Too many calls of this kind. Wait {wait} seconds, then try again."
            raise error
        return data

    def _out_of_time(self) -> ApiError:
        if not self._wrote:
            return ApiError(
                "TIMED_OUT", "PersonPress took too long to answer. Nothing was changed.", status=503,
            )
        return ApiError(
            "STILL_WORKING",
            "PersonPress is still working on this. It may yet finish, so look at the result before you repeat it.",
            status=504,
        )

    def _limit_wait(self, state: Mapping[str, Any]) -> Optional[int]:
        """Seconds until the limit the route just hit opens again, when slowapi noted which one."""
        hit = state.get("view_rate_limit")
        if not hit:
            return None
        try:
            limit, keys = hit
            reset_at, _ = self.app.state.limiter.limiter.get_window_stats(limit, *keys)  # type: ignore[attr-defined]
            return max(1, math.ceil(reset_at - time.time()))
        except Exception:
            return None

    async def _send(self, method: str, path: str, query: str, body: Any) -> tuple[int, bytes, Optional[int]]:
        """Run the route. Returns its status, its body and, after a 429, the seconds to wait."""
        payload = b"" if body is None else json.dumps(body).encode()
        headers = [
            (b"host", b"agent.internal"),
            (b"content-length", str(len(payload)).encode()),
            (b"cookie", f"session={create_agent_session_token(uuid.UUID(self.user_id))}".encode()),
            # Some limits key on this header. No route reads it as a credential.
            (b"authorization", f"Agent {self.user_id}".encode()),
        ]
        if body is not None:
            headers.append((b"content-type", b"application/json"))
        state: dict[str, Any] = {}
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": quote(path).encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": headers,
            "server": ("agent.internal", 80),
            # Limits keyed by address then count per user, not for all agents together.
            "client": (f"agent-{self.user_id}", 0),
            "state": state,
        }
        answered = asyncio.Event()
        chunks: list[bytes] = []
        status = 500
        sent = False

        async def receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await answered.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            nonlocal status
            if answered.is_set():
                return
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    answered.set()

        async def run() -> None:
            nonlocal status
            try:
                with agent_scope():
                    await self.app(scope, receive, send)
            except Exception as exc:
                logger.error("agent call failed %s %s: %s", method, path, error_place(exc))
            finally:
                if not answered.is_set():
                    # It ended without an answer.
                    status = 500
                    chunks.clear()
                    answered.set()
                self._unanswered.discard(answered)

        self._unanswered.add(answered)
        self._wrote = self._wrote or method != "GET"
        keep_running(run())
        await answered.wait()
        self._unanswered.discard(answered)
        return status, b"".join(chunks), self._limit_wait(state) if status == 429 else None


def keep_running(work: Coroutine[Any, Any, None]) -> None:
    """Run something to its end, also when the tool call that started it is over.

    In a clean context: a route and its background work must not inherit the
    agent request's own (its token, its trace).
    """
    task = contextvars.Context().run(asyncio.get_running_loop().create_task, work)
    _running.add(task)
    task.add_done_callback(_running.discard)


async def wait_for_running_calls(timeout: float) -> None:
    """Let the background work agents started end before the process stops."""
    if _running:
        await asyncio.wait(set(_running), timeout=timeout)
