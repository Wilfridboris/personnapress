"""Durable, processing-aware video publish foundation (Story 29.3).

Building blocks that a format story (29.4 to 29.10, Epic 32) composes into a
plan of registered steps run by the ONE resumable engine
(``publishing.run_resumable_publish``). This is not a second engine:

- ``processing_wait_policy``: the per-platform maximum total wait and poll /
  backoff cadence, all in this one place (documented values come from the
  29.1 constraint-map; safe defaults where a platform documents none).
- ``processing_pending`` / ``processing_ready`` / ``ProcessingFailedError``:
  what a thin status-check step returns or raises. A ``step_call`` flagged
  ``processing_wait: True`` makes the engine poll it for a short inline slice
  and then, if still processing, persist ``meta.publish_continuation`` and
  stop with ``PublishContinuationScheduled`` (result ``"processing"``); the
  worker schedules a continuation of the SAME ``jobs`` record through
  APScheduler, so the worker and the Campaign's other platforms are never
  held for minutes. Past the policy's maximum the engine raises
  ``ProcessingTimeoutError`` (leg ``failed``, distinct timeout marker).
- ``push_upload``: reads the stored video in bounded ranges
  (``supabase_storage.read_range``), calls a platform ``send_chunk`` per
  chunk, checkpoints chunk-level progress after every confirmed chunk (so a
  resumed run continues from the last confirmed chunk), renews the run claim
  as it goes, and stops cooperatively when the step's time budget is used up
  (the engine then schedules a continuation). Generic over index-based (X
  APPEND ``segment_index``, LinkedIn parts and ETags) and offset-based
  (resumable sessions that report the committed offset) protocols.
- ``record_step``: one structured log line and one in-process metric per
  ``(platform, post_format, step)`` with outcome and duration. No token,
  credential, signed URL or upload URL ever enters a payload.

The module imports no publisher and no engine code at import time (the step
result type is imported lazily), so integration steps in ``publish_dispatch``
can import it at the top without a cycle.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Awaitable, Callable, Iterator, Optional

from app.core.exceptions import PlatformError
from app.services.video_constraints import video_constraints

logger = logging.getLogger(__name__)
STEP_LOGGER = logging.getLogger("app.publish.steps")

# ---------------------------------------------------------------------------
# Wait policy: the single place for processing-wait bounds and cadence.
# ---------------------------------------------------------------------------

# Longest inline polling per run. Far below the run claim TTL (15 minutes), so
# a wait step can never outlive its lease; the claim is also renewed between
# inline polls.
PROCESSING_INLINE_SLICE_SECONDS = 25
# Continuations back off from the platform cadence by this factor, capped.
PROCESSING_BACKOFF_FACTOR = 1.5
PROCESSING_MAX_POLL_INTERVAL_SECONDS = 120
# Safe defaults where a platform documents no cadence or maximum.
PROCESSING_DEFAULT_POLL_INTERVAL_SECONDS = 30
PROCESSING_DEFAULT_MAX_WAIT_SECONDS = 15 * 60
# A recorded continuation this late with no live scheduler job is recovered by
# the catch-up sweep (a restart wiped the APScheduler entry, or the worker died
# mid-slice).
CONTINUATION_RECOVERY_GRACE_SECONDS = 120
# Time budget of one chunked-upload step per run; the rest continues in a
# continuation scheduled this soon after.
UPLOAD_STEP_BUDGET_SECONDS = 240
UPLOAD_CONTINUATION_DELAY_SECONDS = 5


@dataclass(frozen=True)
class ProcessingWaitPolicy:
    """Bounds and cadence for one platform's processing wait."""

    poll_interval_seconds: int
    max_wait_seconds: int
    initial_delay_seconds: int = 0
    inline_slice_seconds: int = PROCESSING_INLINE_SLICE_SECONDS
    backoff_factor: float = PROCESSING_BACKOFF_FACTOR
    max_poll_interval_seconds: int = PROCESSING_MAX_POLL_INTERVAL_SECONDS

    def continuation_interval(self, continuations: int, retry_after: Optional[float] = None) -> float:
        """Delay before continuation number ``continuations`` (0 based), never below ``retry_after``."""
        interval = min(
            self.poll_interval_seconds * (self.backoff_factor ** max(continuations, 0)),
            self.max_poll_interval_seconds,
        )
        if retry_after:
            interval = max(interval, float(retry_after))
        return float(interval)


# Platforms whose 29.1 entries record no cadence or maximum. X: STATUS carries
# check_after_secs (the step passes it as retry_after, it wins), no maximum is
# documented. LinkedIn and Facebook: no cadence documented. Threads waits about
# 30 seconds before the first check (29.1); its cadence and maximum come from
# the constraint-map.
_PLATFORM_WAIT_OVERRIDES: dict[str, dict[str, int]] = {
    "x": {"poll_interval_seconds": 10, "max_wait_seconds": 30 * 60},
    "linkedin": {"poll_interval_seconds": 15, "max_wait_seconds": 30 * 60},
    "facebook_page": {"poll_interval_seconds": 30, "max_wait_seconds": 15 * 60},
    "threads": {"initial_delay_seconds": 30},
    "tiktok": {"poll_interval_seconds": 10, "max_wait_seconds": 15 * 60},
    # Google documents neither. The video is on YouTube already, so nothing waits on this but the row's state.
    "youtube": {"poll_interval_seconds": 20, "max_wait_seconds": 20 * 60},
}


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item)


def processing_wait_policy(platform, post_format) -> ProcessingWaitPolicy:
    """The processing-wait policy for a ``(platform, post_format)`` pair.

    Documented values from the constraint-map win (Instagram and Threads: once a
    minute for at most 5 minutes); a platform override fills what the map leaves
    unset; the module defaults cover everything else (a test-only or future
    platform included).
    """
    platform_value = _value(platform)
    overrides = _PLATFORM_WAIT_OVERRIDES.get(platform_value, {})
    entry = None
    try:
        entry = video_constraints(platform_value, _value(post_format))
    except Exception:  # pragma: no cover - defensive: unknown format strings
        entry = None
    poll = (entry.poll_interval_seconds if entry else None) or overrides.get(
        "poll_interval_seconds", PROCESSING_DEFAULT_POLL_INTERVAL_SECONDS
    )
    max_wait = (entry.max_wait_seconds if entry else None) or overrides.get(
        "max_wait_seconds", PROCESSING_DEFAULT_MAX_WAIT_SECONDS
    )
    return ProcessingWaitPolicy(
        poll_interval_seconds=int(poll),
        max_wait_seconds=int(max_wait),
        initial_delay_seconds=int(overrides.get("initial_delay_seconds", 0)),
    )


# Indirections the tests patch (deterministic clock, no real sleeping).
def wall_now() -> float:
    return datetime.now(timezone.utc).timestamp()


def monotonic() -> float:
    return time.monotonic()


async def sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


# ---------------------------------------------------------------------------
# Processing status contract for thin status-check steps.
# ---------------------------------------------------------------------------

PROCESSING_PENDING = "pending"
PROCESSING_READY = "ready"


def processing_pending(
    ref: str, *, retry_after_seconds: Optional[float] = None, percent: Optional[int] = None
):
    """A status check that found the media still processing (one platform call)."""
    from app.services.publish_dispatch import PublishStepResult

    extra: dict[str, Any] = {"processing": PROCESSING_PENDING}
    if retry_after_seconds:
        extra["retry_after_seconds"] = float(retry_after_seconds)
    if percent is not None:
        extra["percent"] = int(percent)
    return PublishStepResult(ref=ref, extra=extra)


def processing_ready(ref: str, **extra):
    """A status check that found the media ready to post."""
    from app.services.publish_dispatch import PublishStepResult

    return PublishStepResult(ref=ref, extra={**extra, "processing": PROCESSING_READY})


def is_processing_pending(result) -> bool:
    return isinstance(getattr(result, "extra", None), dict) and result.extra.get("processing") == PROCESSING_PENDING


_PLATFORM_LABELS = {
    "x": "X",
    "linkedin": "LinkedIn",
    "instagram": "Instagram",
    "facebook_page": "Facebook",
    "threads": "Threads",
    "tiktok": "TikTok",
    "youtube": "YouTube",
}


def platform_label(platform: str) -> str:
    return _PLATFORM_LABELS.get(platform, platform)


PROCESSING_TIMEOUT_CODE = "processing_timeout"


def processing_timeout_message(platform: str) -> str:
    label = platform_label(platform)
    return (
        f"{label} did not finish processing the video in time, so it was not posted. "
        "Try publishing again."
    )


class ProcessingTimeoutError(PlatformError):
    """The platform kept processing past the policy's maximum total wait.

    A definite failure (nothing was posted): the leg is marked ``failed`` with
    this plain message and the engine records ``meta.publish_timeout`` so the
    status surface can say "timed out" distinctly. A retry starts a fresh wait.
    """

    code = PROCESSING_TIMEOUT_CODE

    def __init__(self, platform: str):
        super().__init__(platform, 422, processing_timeout_message(platform))


class ProcessingFailedError(PlatformError):
    """The platform reported that processing failed (a definite failure)."""

    code = "processing_failed"

    def __init__(self, platform: str, message: Optional[str] = None):
        label = platform_label(platform)
        super().__init__(
            platform,
            422,
            message or f"{label} could not process the video, so it was not posted. Check the video and publish again.",
        )


class VideoUploadError(PlatformError):
    """A chunked upload cannot continue (the stored file changed or a read came back short)."""

    code = "upload_failed"

    def __init__(self, platform: str, message: str):
        super().__init__(platform, 422, message)


# ---------------------------------------------------------------------------
# Step and job context (contextvars set by the engine and the workers).
# ---------------------------------------------------------------------------


class UploadSliceExhausted(Exception):
    """A chunked upload used its time budget; the engine schedules a continuation."""


@dataclass
class StepContext:
    """What a running step may use: its checkpoint, claim renewal, its time budget."""

    platform: str
    post_format: str
    step: str
    checkpoint: Optional[dict]
    budget_seconds: float
    _renew: Callable[[], Awaitable[None]]
    _save: Callable[[dict], Awaitable[None]]
    started: float = field(default_factory=lambda: monotonic())

    async def renew(self) -> None:
        """Renew the run-level claim; raises ``PublishAlreadyRunningError`` when it was lost."""
        await self._renew()

    async def save_checkpoint(self, data: dict) -> None:
        """Persist this step's checkpoint (committed at once) and renew the claim."""
        self.checkpoint = dict(data)
        await self._save(dict(data))

    def time_left(self) -> float:
        return self.budget_seconds - (monotonic() - self.started)


_CURRENT_STEP: contextvars.ContextVar[Optional[StepContext]] = contextvars.ContextVar(
    "publish_step_context", default=None
)
_CURRENT_JOB: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "publish_job_id", default=None
)


def current_step_context() -> StepContext:
    ctx = _CURRENT_STEP.get()
    if ctx is None:
        raise RuntimeError("push_upload must run inside a resumable publish step")
    return ctx


@contextmanager
def step_context(ctx: StepContext) -> Iterator[StepContext]:
    token = _CURRENT_STEP.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT_STEP.reset(token)


#: Publish jobs with a run in this process right now (the API runs one process;
#: the interrupted-job sweep leaves these alone).
_ACTIVE_PUBLISH_JOBS: dict[str, int] = {}


@contextmanager
def publish_job_context(job_id) -> Iterator[None]:
    """Mark the ``jobs`` record a publish run belongs to (read when a continuation is recorded).

    Also records that a run of this job is live in this process, so a job
    that stays ``in_progress`` without one can be recognised as cut off.
    """
    key = str(job_id) if job_id is not None else None
    token = _CURRENT_JOB.set(key)
    if key is not None:
        _ACTIVE_PUBLISH_JOBS[key] = _ACTIVE_PUBLISH_JOBS.get(key, 0) + 1
    try:
        yield
    finally:
        _CURRENT_JOB.reset(token)
        if key is not None:
            left = _ACTIVE_PUBLISH_JOBS.get(key, 1) - 1
            if left > 0:
                _ACTIVE_PUBLISH_JOBS[key] = left
            else:
                _ACTIVE_PUBLISH_JOBS.pop(key, None)


def publish_job_running_here(job_id) -> bool:
    return str(job_id) in _ACTIVE_PUBLISH_JOBS


def current_publish_job_id() -> Optional[str]:
    return _CURRENT_JOB.get()


# ---------------------------------------------------------------------------
# PUSH upload helper.
# ---------------------------------------------------------------------------


class ChunkProtocol(str, Enum):
    """How a platform resumes a chunked upload.

    ``index``: chunks are numbered (X APPEND ``segment_index``, LinkedIn part
    URLs with ETags); resume at the next unconfirmed index from our checkpoint.
    ``offset``: the platform keeps the committed byte offset (resumable
    sessions); when ``server_offset`` is given it is asked first and wins.
    """

    INDEX = "index"
    OFFSET = "offset"


# send_chunk(index=, offset=, data=, is_last=, state=) -> Optional[dict]
# Returns the protocol state to keep (for example the ETags so far), or None
# to keep the state unchanged. Raises on a refused chunk.
SendChunk = Callable[..., Awaitable[Optional[dict]]]


def _default_read_range():
    from app.integrations import supabase_storage

    return supabase_storage.read_range


async def push_upload(
    *,
    platform: str,
    bucket: str,
    path: str,
    total_bytes: int,
    chunk_size: int,
    send_chunk: SendChunk,
    protocol: ChunkProtocol = ChunkProtocol.INDEX,
    server_offset: Optional[Callable[[], Awaitable[int]]] = None,
    upload_ref: Optional[str] = None,
    read_range=None,
) -> dict:
    """Send a stored video to a platform in chunks, resumably.

    Must run inside a step flagged ``chunked_upload: True`` (the engine gives
    it a ``StepContext``). Never holds more than one chunk in memory. After
    every confirmed chunk the checkpoint ``{upload_ref, path, total_bytes,
    chunk_size, next_index, next_offset, etag, state}`` is committed; a resumed
    run with the same ``upload_ref``/path/size/chunk size continues from it
    (a different one starts again from zero, for example after the
    platform's upload session was recreated). At least one chunk is sent per
    run; then, when the step's time budget is used up, it raises
    ``UploadSliceExhausted`` and the engine schedules a continuation. Returns
    ``{"chunks": n, "bytes": total_bytes, "state": state}``.
    """
    if total_bytes <= 0 or chunk_size <= 0:
        raise ValueError("push_upload needs a positive size and chunk size")
    reader = read_range or _default_read_range()
    ctx = current_step_context()
    identity = {"upload_ref": upload_ref, "path": path, "total_bytes": total_bytes, "chunk_size": chunk_size}
    checkpoint = ctx.checkpoint or {}
    if all(checkpoint.get(key) == value for key, value in identity.items()):
        next_index = int(checkpoint.get("next_index") or 0)
        offset = int(checkpoint.get("next_offset") or 0)
        state = dict(checkpoint.get("state") or {})
        etag = checkpoint.get("etag")
    else:
        next_index, offset, state, etag = 0, 0, {}, None

    if protocol == ChunkProtocol.OFFSET and server_offset is not None and offset < total_bytes:
        committed = int(await server_offset())
        if committed < 0 or committed > total_bytes:
            raise VideoUploadError(platform, "The video upload could not be resumed. Publish again.")
        offset = committed
        next_index = committed // chunk_size

    # An offset-based platform may report a committed offset that is not on a
    # chunk boundary; chunks then start from that offset and ``index`` is only
    # informative (offset protocols address bytes, not part numbers).
    sent_this_run = 0
    while offset < total_bytes:
        if sent_this_run > 0 and ctx.time_left() <= 0:
            raise UploadSliceExhausted()
        length = min(chunk_size, total_bytes - offset)
        chunk = await reader(bucket, path, offset, length)
        data = getattr(chunk, "data", chunk)
        read_etag = getattr(chunk, "etag", None)
        if len(data) != length:
            raise VideoUploadError(platform, "The stored video could not be read completely. Publish again.")
        if etag and read_etag and read_etag != etag:
            raise VideoUploadError(
                platform, "The video file changed while it was being sent. Publish again."
            )
        etag = etag or read_etag
        is_last = offset + length >= total_bytes
        new_state = await send_chunk(
            index=next_index, offset=offset, data=data, is_last=is_last, state=dict(state)
        )
        if isinstance(new_state, dict):
            state = new_state
        offset += length
        next_index += 1
        sent_this_run += 1
        # The checkpoint save also renews the claim (engine side), so the
        # lease is renewed after every confirmed chunk: a chunk send is bounded
        # by its HTTP timeout, far below the claim TTL.
        await ctx.save_checkpoint(
            {**identity, "next_index": next_index, "next_offset": offset, "etag": etag, "state": state}
        )
        del data, chunk
    return {"chunks": next_index, "bytes": total_bytes, "state": state}


def upload_percent(checkpoint: Optional[dict]) -> Optional[int]:
    """Whole percent of a chunked upload from its checkpoint, or None."""
    if not isinstance(checkpoint, dict):
        return None
    total = checkpoint.get("total_bytes")
    done = checkpoint.get("next_offset")
    if not isinstance(total, (int, float)) or not isinstance(done, (int, float)) or total <= 0:
        return None
    return max(0, min(100, int(done * 100 // total)))


# ---------------------------------------------------------------------------
# Structured step logging and metrics.
# ---------------------------------------------------------------------------

_HEX_SUFFIX = re.compile(r"_[0-9a-f]{6,}$")
# In-process metric store: (platform, post_format, step, outcome) ->
# {"count", "total_ms", "max_ms"}. There is no metrics backend in this project
# (no Prometheus or StatsD); the structured log line is the durable signal and
# this counter serves tests and an in-process snapshot.
_STEP_METRICS: dict[tuple[str, str, str, str], dict[str, float]] = {}

STEP_OUTCOMES = frozenset({"ok", "pending", "continued", "timeout", "failed", "unknown", "halted"})


def step_kind(step_call: dict) -> str:
    """Low-cardinality step label: ``metric_step``, else ``action``, else the name without its fingerprint."""
    explicit = step_call.get("metric_step")
    if explicit:
        return str(explicit)
    action = (step_call.get("kwargs") or {}).get("action")
    if isinstance(action, str) and action:
        return action
    return _HEX_SUFFIX.sub("", str(step_call.get("name", "step")))


def record_step(
    *,
    platform: str,
    post_format: str,
    step: str,
    outcome: str,
    duration_seconds: float,
    campaign_id=None,
    polls: Optional[int] = None,
    error: Optional[BaseException] = None,
) -> dict:
    """Emit one structured log line and bump the ``(platform, post_format, step)`` metric.

    The payload carries only identifiers, the outcome, the duration, a poll
    count and an error CLASS name: never kwargs, refs to upload URLs, tokens,
    or exception messages (which may echo a URL).
    """
    duration_ms = int(round(max(duration_seconds, 0.0) * 1000))
    payload: dict[str, Any] = {
        "event": "publish_step",
        "platform": platform,
        "post_format": post_format,
        "step": step,
        "outcome": outcome,
        "duration_ms": duration_ms,
    }
    if campaign_id is not None:
        payload["campaign_id"] = str(campaign_id)
    if polls is not None:
        payload["polls"] = polls
    if error is not None:
        payload["error"] = type(error).__name__
        status = getattr(error, "status_code", None)
        if isinstance(status, int):
            payload["status_code"] = status
    key = (platform, post_format, step, outcome)
    bucket = _STEP_METRICS.setdefault(key, {"count": 0, "total_ms": 0, "max_ms": 0})
    bucket["count"] += 1
    bucket["total_ms"] += duration_ms
    bucket["max_ms"] = max(bucket["max_ms"], duration_ms)
    level = logging.WARNING if outcome in ("failed", "timeout", "unknown") else logging.INFO
    STEP_LOGGER.log(level, "publish_step %s", json.dumps(payload, sort_keys=True), extra={"publish_step": payload})
    return payload


def step_metrics_snapshot() -> dict[tuple[str, str, str, str], dict[str, float]]:
    return {key: dict(value) for key, value in _STEP_METRICS.items()}


def reset_step_metrics() -> None:
    _STEP_METRICS.clear()


# ---------------------------------------------------------------------------
# Status surface: per-leg publish activity for the post-formats payload.
# ---------------------------------------------------------------------------

ACTIVITY_PHASES = ("uploading", "processing", "published", "failed", "timed_out")
# A published video leg reports "published" for this long after publishing.
ACTIVITY_PUBLISHED_WINDOW_SECONDS = 24 * 60 * 60
# A continuation overdue by this much is stale (lost, awaiting recovery or a
# retry): it is still shown, but the UI stops polling for it.
ACTIVITY_STALE_AFTER_SECONDS = 30 * 60


def _is_video_pair(platform: str, post_format: str) -> bool:
    """True for a pair whose leg is always a video (a Reel).

    A Story can hold an image (Stories 28.6 and 28.7, Story 29.5), so a Story
    leg counts as a video publish only through its durable meta keys; a
    published or failed image Story never reads as "video published".
    """
    from app.services.post_formats import selection_media_types

    try:
        if selection_media_types(platform, post_format) != frozenset({"video"}):
            return False
        return video_constraints(platform, post_format) is not None
    except Exception:  # pragma: no cover - defensive
        return False


def _takes_video_pair(platform: str, post_format: str) -> bool:
    """True for a pair whose selection may hold a video and that has video rules."""
    from app.services.post_formats import takes_video

    try:
        return takes_video(platform, post_format) and video_constraints(platform, post_format) is not None
    except Exception:  # pragma: no cover - defensive
        return False


def publish_activity(row, *, selected_is_video: bool = False) -> Optional[dict]:
    """Where a leg's durable publish stands, for the Approval Gate status line.

    ``uploading`` (with ``percent`` from the chunk checkpoint), ``processing``
    (with ``next_check_at``), ``timed_out`` and ``failed`` (with the plain
    ``reason``), ``published``. None for a leg with nothing to report (no
    durable state, and not a video format that published or failed). Reads
    only the engine-owned meta keys: no token or URL can reach the payload.

    ``selected_is_video`` (Story 29.7): the caller looked up the leg's one
    selected item and found a video. A Story that takes an image or a video
    then reads as a video publish too (the 24-hour "published" line and the
    "failed" line), decided per selected item rather than per pair.
    """
    if row is None:
        return None
    meta = row.meta if isinstance(getattr(row, "meta", None), dict) else {}
    status = _value(getattr(row, "status", "") or "")
    platform = _value(getattr(row, "platform", "") or "")
    post_format = _value(getattr(row, "post_format", "") or "")
    continuation = meta.get("publish_continuation") if isinstance(meta.get("publish_continuation"), dict) else None
    checkpoint = meta.get("publish_checkpoint") if isinstance(meta.get("publish_checkpoint"), dict) else None
    timed_out = isinstance(meta.get("publish_timeout"), dict)
    failure = meta.get("publish_failure") if isinstance(meta.get("publish_failure"), dict) else {}
    is_video = _is_video_pair(platform, post_format) or (
        bool(selected_is_video) and _takes_video_pair(platform, post_format)
    )
    durable = bool(continuation or checkpoint or timed_out) or is_video

    if status == "failed":
        if not durable:
            return None
        return {
            "phase": "timed_out" if timed_out else "failed",
            "in_flight": False,
            "percent": None,
            "reason": failure.get("reason") if isinstance(failure.get("reason"), str) else None,
            "next_check_at": None,
        }
    if status == "published":
        published_at = getattr(row, "published_at", None)
        if not is_video or not isinstance(published_at, datetime):
            return None
        stamp = published_at if published_at.tzinfo else published_at.replace(tzinfo=timezone.utc)
        if wall_now() - stamp.timestamp() > ACTIVITY_PUBLISHED_WINDOW_SECONDS:
            return None
        return {"phase": "published", "in_flight": False, "percent": None, "reason": None, "next_check_at": None}
    if continuation is None:
        return None
    kind = continuation.get("kind")
    next_run = continuation.get("next_run_at")
    next_check_at = (
        datetime.fromtimestamp(float(next_run), tz=timezone.utc).isoformat().replace("+00:00", "Z")
        if isinstance(next_run, (int, float))
        else None
    )
    stale = isinstance(next_run, (int, float)) and wall_now() - float(next_run) > ACTIVITY_STALE_AFTER_SECONDS
    if kind == "uploading":
        percent = upload_percent(checkpoint)
        if percent is None and isinstance(continuation.get("percent"), int):
            percent = continuation["percent"]
        return {"phase": "uploading", "in_flight": not stale, "percent": percent, "reason": None, "next_check_at": None}
    return {
        "phase": "processing",
        "in_flight": not stale,
        "percent": continuation.get("percent") if isinstance(continuation.get("percent"), int) else None,
        "reason": None,
        "next_check_at": None if stale else next_check_at,
    }


def leg_publish_in_flight(row, *, include_attempt: bool = False, now_epoch: Optional[float] = None) -> bool:
    """True when a publish of this leg has started and not settled (Epic 29 retro FN-3).

    The one predicate behind every route that changes a leg or media a leg
    uses: the status surface says it is in flight (uploading or processing),
    a pending leg still holds a ``publish_continuation`` (even an overdue one:
    the recovery sweep resumes it), or another run holds an unexpired
    ``publish_claim``. ``include_attempt`` also counts an attempt marker (an
    unknown outcome): a format switch would otherwise drop the marker that
    stops a second post. A published or failed leg is never in flight through
    its continuation.
    """
    if row is None:
        return False
    meta = row.meta if isinstance(getattr(row, "meta", None), dict) else {}
    status = _value(getattr(row, "status", "") or "")
    activity = publish_activity(row)
    if activity and activity.get("in_flight"):
        return True
    if status == "pending" and isinstance(meta.get("publish_continuation"), dict):
        return True
    claim = meta.get("publish_claim")
    if isinstance(claim, dict):
        now = now_epoch if now_epoch is not None else wall_now()
        try:
            if float(claim.get("expires_at", 0)) > now:
                return True
        except (TypeError, ValueError):
            pass
    if include_attempt and meta.get("publish_attempt"):
        return True
    return False
