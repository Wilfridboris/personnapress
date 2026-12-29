"""Post numbers from Meta: Facebook Page, Instagram and Threads.

Which numbers a Post Format is asked for, and the column each one goes into, is in
``metric_table.py``. This file asks for them and turns every refusal into a reason.

- Meta refuses a whole call when the post does not have one of the numbers (code 100, with
  a message about a metric). The core list is then asked for once more. After that the
  optional numbers, or all of them when the core list is refused too, are asked for one at a
  time, so that losing one of them costs only that one. What was refused is left out for a day.
- A number that Meta does not give is None, never 0. A 0 that Meta gives is stored.
- A sum of which a part did not come this time is None, so that the last full one stays.
- Facebook comments and shares are not insights. They come from a second call to the
  post itself, and a failure there costs only those two and their sum (AD-A10).
- A rate limit ends the batch. A reading that lost something to a passing trouble says so
  in ``raw`` (``metric_table.TEMPORARY``), and the sweep asks for the post again soon.
- Facebook gives no post insights for Pages under 100 likes: ``page_under_100_likes``.
- Facebook Reels: Meta lists ``pages_manage_engagement`` for their numbers, and the app
  does not ask for it (docs/meta-app-setup-and-approval.md). A refusal is expected there,
  so the video's own likes and comments are read instead, and nobody is told to reconnect.
- Threads has its own host (THREADS_GRAPH_BASE) and needs ``threads_manage_insights``.
"""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, Iterable, Optional

import httpx
import sentry_sdk

from app.core.sentry import error_place, unrecorded_requests
from app.integrations.meta import META_GRAPH_BASE, THREADS_GRAPH_BASE
from app.integrations.metric_table import (
    FACEBOOK, INSTAGRAM, NO_ANSWER, RATE_LIMITED, SERVER_ERROR, TEMPORARY, THREADS, MetricSet, format_of,
    log_unreadable, metrics_for, refused, report_refused,
)

logger = logging.getLogger(__name__)

SUPPORTS_METRICS = True
META_PLATFORMS = frozenset({FACEBOOK, INSTAGRAM, THREADS})

# Unavailability reason codes (machine-readable; each has its text in the frontend)
_REASON_PAGE_UNDER_100_LIKES = "page_under_100_likes"
_REASON_PERMISSION_MISSING = "permission_missing"
_REASON_NO_DATA_YET = "no_data_yet"
_REASON_TOKEN_EXPIRED = "token_expired"
_REASON_NOT_ENOUGH_VIEWERS = "not_enough_viewers"
_REASON_POST_STATS_UNSUPPORTED = "post_stats_unsupported"
_REASON_UNKNOWN = "unknown"
# Inside this file only. For the first two ``MetricSet.refused_reason`` is stored, for the others ``unknown``.
_NUMBER_REFUSED = "number_refused"  # the post does not have one of the numbers
_POST_REFUSED = "post_refused"  # the post has none of them
_REFUSED = frozenset({_NUMBER_REFUSED, _POST_REFUSED})
_PASSING = frozenset({RATE_LIMITED, SERVER_ERROR, NO_ANSWER})
# The next reading will not give more either, so what else there is may be added up.
_FINAL = _REFUSED | {_REASON_PAGE_UNDER_100_LIKES, _REASON_NOT_ENOUGH_VIEWERS, _REASON_POST_STATS_UNSUPPORTED}

# developers.facebook.com/docs/graph-api/overview/rate-limiting
_RATE_LIMIT_CODES = frozenset({4, 17, 32, 613, *range(80000, 80015)})
_OBJECT_NUMBERS = ("object_likes", "object_comments", "object_shares")


@dataclass
class MetricSnapshot:
    """Normalized engagement snapshot for one post at one point in time.

    `unavailable_reason` says why numbers are missing; raw then carries the API's answer.
    An answer without a single number is one too: `no_data_yet`.
    Only ever INSERTed; never updated (AD-A3).
    """
    campaign_post_id: uuid.UUID
    client_id: uuid.UUID
    platform: str
    captured_at: datetime
    impressions: Optional[int] = None
    engagements: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    shares: Optional[int] = None
    reach: Optional[int] = None
    avg_watch_ms: Optional[int] = None
    raw: dict = field(default_factory=dict)
    unavailable_reason: Optional[str] = None

    def __post_init__(self) -> None:
        numbers = (self.impressions, self.engagements, self.likes, self.comments, self.shares, self.reach,
                   self.avg_watch_ms)
        if self.unavailable_reason is None and all(number is None for number in numbers):
            self.unavailable_reason = _REASON_NO_DATA_YET


# ── Reading an answer ─────────────────────────────────────────────────────────

def _values(raw: dict) -> dict[str, Optional[int]]:
    """Every number of an answer by its name, those of the post itself as ``object_*``."""
    values: dict[str, Optional[int]] = {}
    # Only the total since the post went out is its number. A day or a week is not.
    for item in _items(raw):
        if item.get("period", "lifetime") != "lifetime":
            continue
        entries = item.get("values")
        first = entries[0] if isinstance(entries, list) and entries else None
        given = first.get("value") if isinstance(first, dict) else None
        values[str(item.get("name", ""))] = _int_or_none(given)
        if item.get("name") == "post_video_social_actions" and isinstance(given, dict):
            for key, count in given.items():
                if (kind := str(key).lower().rstrip("s")) in ("comment", "share"):
                    values[f"social_{kind}s"] = _int_or_none(count)
    post = raw.get("_object")
    if isinstance(post, dict):
        for name in ("likes", "comments"):
            values[f"object_{name}"] = _count_in(post, name, "summary", "total_count")
        values["object_shares"] = _count_in(post, "shares", "count")
    return values


def _items(raw: dict) -> list[dict]:
    data = raw.get("data")
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _count_in(part: object, *path: str) -> Optional[int]:
    for key in path:
        part = part.get(key) if isinstance(part, dict) else None
    return _int_or_none(part)


def _counts_only(answer: dict) -> dict:
    """The counts in an answer about a post itself, in its own shape. Nothing that a person wrote."""
    counts: dict = {}
    for name in ("likes", "comments"):
        if (count := _count_in(answer, name, "summary", "total_count")) is not None:
            counts[name] = {"summary": {"total_count": count}}
    if (count := _count_in(answer, "shares", "count")) is not None:
        counts["shares"] = {"count": count}
    return counts


# ── Asking ────────────────────────────────────────────────────────────────────

async def fetch(
    posts: list,  # list[workers.analytics.DuePost]
    creds: dict,
    platform: str,
) -> list[MetricSnapshot]:
    """Fetch insights for a batch of published posts from a single Meta platform.

    Fault-isolated per item (AD-A10): one post failing is caught, logged to Sentry,
    and skipped. The sweep continues for all other posts. A rate limit ends the batch:
    the posts after it have no reading, so the next sweep asks for them again.
    Neither the credentials nor an exception, which can hold them, go into the log.
    """
    results: list[MetricSnapshot] = []
    now = datetime.now(timezone.utc)

    async with httpx.AsyncClient(timeout=15.0) as client:
        for i, post in enumerate(posts):
            if i > 0:
                # Stagger between individual post fetches to avoid bursting Meta's rate limits.
                await asyncio.sleep(0.2)
            try:
                snapshot = await _fetch_one(client, post, creds, platform, now)
            except Exception as exc:
                logger.error(
                    "meta_metrics fetch error platform=%s format=%s: %s", platform, format_of(post), error_place(exc))
                continue
            results.append(snapshot)
            if snapshot.raw.get(TEMPORARY) == RATE_LIMITED:
                logger.warning(
                    "meta_metrics: %s limits our calls, %d post(s) wait for the next sweep",
                    platform, len(posts) - i - 1)
                break
    return results


@dataclass
class _Reading:
    """What is known about one post so far."""
    raw: dict
    reason: Optional[str] = None
    # Numbers that did not come this time and may come the next (``MetricSet.read``).
    missing: set[str] = field(default_factory=set)
    temporary: Optional[str] = None  # one of ``_PASSING``

    def lose(self, names: Iterable[str], why: str) -> None:
        self.missing.update(names)
        if why in _PASSING and self.temporary != RATE_LIMITED:
            self.temporary = why


# Asks Meta at a path with parameters: the answer, and why it has no numbers if Meta refused.
_Ask = Callable[[str, dict], Awaitable[tuple[dict, Optional[str]]]]


async def _fetch_one(client: httpx.AsyncClient, post, creds: dict, platform: str, now: datetime) -> MetricSnapshot:
    if platform not in META_PLATFORMS:
        raise ValueError(f"meta_metrics: unsupported platform '{platform}'")
    post_format = format_of(post)
    metrics = metrics_for(platform, post_format)

    async def ask(path: str, params: dict) -> tuple[dict, Optional[str]]:
        try:
            status, raw = await _get(client, platform, creds, path, params)
        except httpx.HTTPError as exc:
            logger.error("meta_metrics: no answer platform=%s format=%s: %s", platform, post_format, error_place(exc))
            return {}, NO_ANSWER
        return raw, None if status == 200 else _refusal_reason(platform, post_format, status, raw)

    reading = await _read_insights(ask, post, platform, post_format, metrics)
    if reading.reason is None:
        reading.reason = _reason_for_nothing(reading, platform, post_format, metrics)
    if reading.reason is not None and reading.reason not in _FINAL:
        reading.lose(metrics.names, reading.reason)
    if (
        metrics.object_fields and not (metrics.object_instead and reading.reason is None)
        and reading.reason != _REASON_TOKEN_EXPIRED and reading.temporary != RATE_LIMITED
    ):
        await _read_object(ask, post, metrics, reading)

    values = _values(reading.raw)
    if reading.reason is None and not reading.missing:
        # Meta leaves out a number that it does not have at the moment.
        absent = set(metrics.core) - set(values) - set(reading.raw.get("_refused", []))
        if absent:
            reading.reason = _REASON_NO_DATA_YET
            reading.lose(absent, reading.reason)

    reason = reading.reason
    if reason in _REFUSED:
        reason = metrics.refused_reason
    elif reason in _PASSING or (reason is None and reading.missing):
        reason = _REASON_UNKNOWN
    if reason:
        logger.info(
            "meta_metrics unavailable platform=%s format=%s post=%s reason=%s",
            platform, post_format, post.platform_post_id, reason,
        )
    return MetricSnapshot(
        campaign_post_id=post.id,
        client_id=post.client_id,
        platform=platform,
        captured_at=now,
        raw={**reading.raw, TEMPORARY: reading.temporary} if reading.temporary else reading.raw,
        unavailable_reason=reason,
        **metrics.read(values, reading.missing - metrics.also_on_object),
    )


def _reason_for_nothing(reading: _Reading, platform: str, post_format: str, metrics: MetricSet) -> Optional[str]:
    """Why an accepted answer has no numbers, or None when it has some."""
    values = _values(reading.raw)
    if any(values.get(name) is not None for name in metrics.names):
        return None
    if reading.missing:
        return _REASON_UNKNOWN
    if reading.raw.get("data") == []:
        return _REASON_NO_DATA_YET
    log_unreadable(platform, post_format)
    return _REASON_UNKNOWN


async def _read_insights(ask: _Ask, post, platform: str, post_format: str, metrics: MetricSet) -> _Reading:
    """The insights of a post. ``raw["_refused"]`` names the numbers that Meta does not give for its format."""
    async def numbers(names: Iterable[str]) -> tuple[dict, Optional[str]]:
        return await ask(f"{post.platform_post_id}/{metrics.endpoint}", {"metric": ",".join(names), **metrics.params})

    edge = ("edge", post.client_id)
    if metrics.object_instead and edge in refused:
        return _Reading({}, _POST_REFUSED)

    names = tuple(name for name in metrics.names if (platform, post_format, name) not in refused) or metrics.names
    raw, reason = await numbers(names)
    if reason == _REASON_NOT_ENOUGH_VIEWERS and metrics.when_small:
        few, again = await numbers(metrics.when_small)
        reading = _Reading(few if again is None else raw, reason)
        if again in _PASSING:
            reading.lose(metrics.when_small, again)
        return reading

    reading = _Reading(raw, reason)
    if ("post", post.id) not in refused and (
        reason == _NUMBER_REFUSED or (reason == _REASON_PERMISSION_MISSING and set(names) & set(metrics.optional))
    ):
        reading = await _read_in_parts(numbers, reading, post, platform, post_format, metrics, names)
    if metrics.object_instead and reading.reason == _REASON_PERMISSION_MISSING:
        # A reconnect does not give a permission that the app does not ask for.
        refused.add(edge)
        report_refused(platform, post_format, metrics.endpoint, _error(reading.raw).get("code"))
        reading.reason = _POST_REFUSED
    if reading.reason is None and (left_out := [name for name in metrics.names if name not in names]):
        reading.raw = {**reading.raw, "_refused": [*left_out, *reading.raw.get("_refused", [])]}
    return reading


async def _read_in_parts(
    numbers: Callable[[Iterable[str]], Awaitable[tuple[dict, Optional[str]]]],
    refusal: _Reading, post, platform: str, post_format: str, metrics: MetricSet, names: tuple[str, ...],
) -> _Reading:
    """Find out which of ``names`` Meta refuses, and read the others."""
    core = tuple(name for name in names if name in metrics.core)
    todo = names
    accepted, items, gone = False, [], {}
    if len(names) == 1:
        gone, todo = {names[0]: _error(refusal.raw).get("code")}, ()
    elif core and core != names:
        answer, reason = await numbers(core)
        if reason is None:
            accepted, items = True, _items(answer)
        elif reason != _NUMBER_REFUSED:
            return _Reading(answer, reason)
        elif len(core) == 1:
            gone = {core[0]: _error(answer).get("code")}
        if accepted or gone:
            todo = tuple(name for name in names if name not in core)

    reading = _Reading({})
    for i, name in enumerate(todo):
        answer, reason = await numbers((name,))
        if reason is None:
            accepted = True
            items += _items(answer)
        elif reason in (_NUMBER_REFUSED, _REASON_PERMISSION_MISSING):
            gone[name] = _error(answer).get("code")
        else:
            reading.lose(todo[i:], reason)
            if not accepted:
                return _Reading(answer, reason)
            break

    if not accepted:
        # This post has nothing. That says nothing about its format, so only the post is remembered.
        refused.add(("post", post.id))
        error = _error(refusal.raw)
        report_refused(platform, post_format, ",".join(names), error.get("code"), _position(error, names))
        return _Reading(refusal.raw, _NUMBER_REFUSED)
    for name, code in gone.items():
        refused.add((platform, post_format, name))
        report_refused(platform, post_format, name, code)
    reading.raw = {"data": items, "_refused": list(gone)}
    return reading


async def _read_object(ask: _Ask, post, metrics: MetricSet, reading: _Reading) -> None:
    """Add the counts of the post itself to ``reading``. Without them when that call fails (AD-A10)."""
    if metrics.object_instead and _error(reading.raw):
        reading.raw = {"_insights_error": _error(reading.raw)}
    answer, reason = await ask(post.platform_post_id, {"fields": metrics.object_fields})
    if reason is None and "_raw" not in answer and "_raw_text" not in answer:
        reading.raw = {**reading.raw, "_object": _counts_only(answer)}
        return
    reason = reason or _REASON_UNKNOWN
    reading.raw = {**reading.raw, "_object_error": _error(answer).get("code")}
    if reason in _FINAL or reason == _REASON_PERMISSION_MISSING:
        return
    reading.lose(_OBJECT_NUMBERS, reason)
    # A Reel: neither its insights nor the video itself.
    if reason == _REASON_TOKEN_EXPIRED or reading.reason in _REFUSED:
        reading.reason = reason


async def _get(
    client: httpx.AsyncClient, platform: str, creds: dict, path: str, params: dict,
) -> tuple[int, dict]:
    if platform == THREADS:
        # Threads wants its token in the address, and Sentry keeps the address of every request it sees.
        params = {**params, "access_token": creds["user_access_token"]}
        with unrecorded_requests():
            resp = await client.get(f"{THREADS_GRAPH_BASE}/{path}", params=params)
    else:
        resp = await client.get(
            f"{META_GRAPH_BASE}/{path}", params=params,
            headers={"Authorization": f"Bearer {creds['page_access_token']}"},
        )
    return resp.status_code, _safe_json(resp)


# ── Why there are no numbers ──────────────────────────────────────────────────

def _refusal_reason(platform: str, post_format: str, status: int, raw: dict) -> str:
    """The reason in Meta's error answer, or one of ``_REFUSED`` and ``_PASSING``."""
    error = _error(raw)
    code, subcode, message = error.get("code"), error.get("error_subcode"), str(error.get("message", "")).lower()
    if status == 429 or code in _RATE_LIMIT_CODES:
        return RATE_LIMITED
    if code == 190:
        return _REASON_TOKEN_EXPIRED
    if code == 10 and "not enough viewers" in message:
        return _REASON_NOT_ENOUGH_VIEWERS  # Instagram, for a Story with a value below 5.
    if code == 10 or (isinstance(code, int) and 200 <= code <= 299):
        return _REASON_PERMISSION_MISSING
    if code == 100 and subcode == 2108006:
        # The post is older than the business account. Not in Meta's list of errors, but reported
        # by several tools that read insights: those numbers never come.
        return _REASON_POST_STATS_UNSUPPORTED
    if code == 100 and subcode == 33:
        return _missing_object_reason(platform, post_format, error)
    # Code 100 is any wrong parameter. Only the message tells which.
    if code == 100 and "nonexisting field" in message:
        return _POST_REFUSED
    if code == 100 and "metric" in message:
        return _NUMBER_REFUSED
    if status >= 500 or code in (1, 2) or error.get("is_transient") is True:
        return SERVER_ERROR
    return _REASON_UNKNOWN


def _position(error: dict, names: tuple[str, ...]) -> Optional[int]:
    """The place in ``names`` that a message such as "metric[2] must be one of" speaks of."""
    found = re.search(r"metric\[(\d+)\]", str(error.get("message", "")))
    return int(found[1]) if found and int(found[1]) < len(names) else None


def _missing_object_reason(platform: str, post_format: str, error: dict) -> str:
    """Subcode 33: the object does not exist, may not be read, or has no such call.

    UNCERTAIN for Facebook feed posts: it is read as the 100 likes rule since Story
    24.2, but may as well be a deleted post. The breadcrumb is there to settle it.
    """
    if platform != FACEBOOK:
        return _REASON_UNKNOWN
    if post_format in ("story", "reel"):
        return _POST_REFUSED
    sentry_sdk.add_breadcrumb(
        category="meta_metrics",
        message="FB error code=100 subcode=33: verify whether this is under-100-likes or object-not-found",
        data={"code": error.get("code"), "error_subcode": error.get("error_subcode")},
        level="warning",
    )
    return _REASON_PAGE_UNDER_100_LIKES


# ── Helpers ───────────────────────────────────────────────────────────────────

def _error(raw: dict) -> dict:
    error = raw.get("error")
    return error if isinstance(error, dict) else {}


def _safe_json(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except Exception:
        return {"_raw_text": resp.text[:500]}
    return body if isinstance(body, dict) else {"_raw": body}


def _int_or_none(val) -> Optional[int]:
    """A count, or the sum of a map of counts. An empty map says nothing."""
    if isinstance(val, dict):
        counts = [v for v in val.values() if isinstance(v, int)]
        return sum(counts) if counts else None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None
