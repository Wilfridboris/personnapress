"""What error reports may hold about work AI agents start (Story 35-2).

Sentry records the local variables of every frame. In an agent's call those
hold the short session made for it and the content it sent. Work done for an
agent runs inside ``agent_scope``, and ``scrub_agent_event`` takes the
variables and the request out of its events. The type and the place of an
error stay.

``unrecorded_requests`` is for a web request whose address is itself a secret.
"""
import re
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import sentry_sdk

_TAG = "agent_call"
_SQL_VALUES = re.compile(r"\[parameters: .*", re.DOTALL)


@contextmanager
def agent_scope() -> Iterator[None]:
    """Mark every event from here on, background work included, as an agent's."""
    with sentry_sdk.isolation_scope() as scope:
        scope.set_tag(_TAG, "yes")
        yield


def mark_private() -> None:
    """Treat the request being served as an agent's, for a body that may hold a secret."""
    sentry_sdk.get_isolation_scope().set_tag(_TAG, "yes")


@contextmanager
def unrecorded_requests() -> Iterator[None]:
    """Web requests made inside leave no span and no breadcrumb: both would hold the full address."""
    with sentry_sdk.new_scope() as scope:
        # A client that sends nowhere and watches nothing. An empty address, because None reads the environment.
        scope.set_client(sentry_sdk.Client(dsn="", default_integrations=False, auto_enabling_integrations=False))
        yield


def error_place(exc: BaseException) -> str:
    """The type of an error and the lines it went through, for the log.

    Never the traceback object: error reports would add every frame's
    variables, and ours hold the agent's session and content. Nor the message,
    which can quote them.
    """
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    return f"{type(exc).__name__} at " + " > ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames)


def scrub_agent_event(event: dict[str, Any], hint: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """For ``before_send`` and ``before_send_transaction``. Other events pass unchanged."""
    if (event.get("tags") or {}).get(_TAG) != "yes":
        return event
    request = event.get("request") or {}
    event["request"] = {k: request[k] for k in ("method", "url") if k in request}
    # Sentry's notes on what it blanked out, for parts that are dropped here.
    event.pop("_meta", None)
    traces = [event]
    for part in ("exception", "threads"):
        traces += (event.get(part) or {}).get("values") or []
    for trace in traces:
        for frame in (trace.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    return _without_sql_values(event)


def _without_sql_values(part: Any) -> Any:
    """A failed statement's text carries the values it was run with, wherever the error was quoted."""
    if isinstance(part, str):
        return _SQL_VALUES.sub("[parameters removed]", part)
    if isinstance(part, dict):
        return {key: _without_sql_values(value) for key, value in part.items()}
    if isinstance(part, (list, tuple)):
        return [_without_sql_values(value) for value in part]
    return part
