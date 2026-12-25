"""Turns REST answers into what an agent reads: compact JSON with the next step."""
import json
import re
from typing import Any, Iterable, Optional

from mcp_types import CallToolResult, TextContent

from app.mcp.caller import ApiError

#: Refusals by a plan, a trial or a day's limit. Trying again soon cannot help, so nothing suggests it.
LIMIT_CODES = frozenset({
    "CLIENT_LIMIT_REACHED",
    "CAMPAIGN_LIMIT_EXCEEDED",
    "ROADMAP_LIMIT_EXCEEDED",
    "IMAGE_LIMIT_EXCEEDED",
    "TRIAL_EXPIRED",
    "PAYMENT_DUE",
    "PLAN_CANCELED",
    "DAILY_IMPORT_LIMIT",
})

_NAIVE_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?")
_TIME_KEYS = ("scheduled_for",)


def tidy(value: Any, key: str = "") -> Any:
    """The value without empty fields, and with our naive UTC times marked as UTC."""
    if isinstance(value, dict):
        return {k: tidy(v, k) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [tidy(v, key) for v in value]
    if isinstance(value, str) and (key.endswith("_at") or key in _TIME_KEYS) and _NAIVE_TIME.fullmatch(value):
        return value + "Z"
    return value


def pick(data: dict, keys: Iterable[str]) -> dict:
    return {k: data[k] for k in keys if data.get(k) is not None}


def with_next(data: dict, next_step: Optional[str]) -> dict:
    return {**data, "next": next_step} if next_step else data


def _text(payload: dict, *, is_error: bool) -> CallToolResult:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


def success(data: dict) -> CallToolResult:
    return _text(tidy(data), is_error=False)


def failure(error: ApiError) -> CallToolResult:
    body: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.detail:
        body["detail"] = tidy(error.detail)
    payload: dict[str, Any] = {"error": body}
    if error.code not in LIMIT_CODES:
        next_step = error.next_step
        if next_step is None and error.status in (429, 503):
            pause = f"{error.retry_after} seconds" if error.retry_after else "a minute"
            next_step = f"Wait {pause}, then try again."
        if next_step:
            payload["next"] = next_step
    return _text(payload, is_error=True)
