"""Durable clip suggestion job (Epic 31, Story 31.4).

One ``jobs`` row per run (``job_type="clip_suggestion"``,
``result.recording_id``). Starting locks the recording row (the route does),
so starts are serialised: while the latest run is active (and neither lost
nor stale) a start returns it instead of creating another.

A run plans overlapping, token-sized windows over the timed transcript
(``suggestion_windows``), sends them to the configured LLM with bounded
concurrency (``SUGGESTION_CONCURRENCY``), and validates every reply in code
(``suggestion_validation``): one repair request for a reply that is not the
required JSON, then every candidate snapped to words, bounded, de-duplicated.
Each finished window's candidates are written to ``job.result["windows"]`` as
soon as the window ends, so a retry after a failure (same transcript and
settings, the same ``plan_key``) only sends the windows that are missing.

A provider failure fails the run (the retry resumes); a reply that is still
not readable after the repair counts as a window without candidates. On
success the previous run's untouched suggestions (``suggested`` status,
``suggested`` origin) are replaced; accepted, discarded and manual clips stay,
and no new suggestion overlaps them. If no valid candidate remains anywhere,
the run fails with ``no_valid_candidates`` and the earlier suggestions stay.

A run is bounded by ``SUGGESTION_JOB_TIMEOUT_SECONDS``; a run that dies is
failed by the next status read or start (``SUGGESTION_STALE_MINUTES``). Only
the latest run of a recording may write its clips. Nothing here logs
transcript text or model output.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections import Counter
from datetime import date, timedelta
from typing import Optional

import sentry_sdk
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.clips import kept_clip_ranges, replace_suggested_clips
from app.db.repositories.models import Client, Job, SourceRecording, SourceRecordingStatus, utcnow
from app.db.repositories.source_transcripts import load_transcript
from app.integrations.generation_prompts import (
    build_clip_suggestion_prompt,
    build_clip_voice_note,
    build_clip_suggestion_repair_prompt,
)
from app.services.clipping.sentences import sentence_last_words
from app.services.clipping.suggestion_llm import SuggestionLLM, get_suggestion_llm
from app.services.clipping.suggestion_usage import (
    check_suggestion_allowance,
    lock_user_allowance,
    record_suggestion_run,
    refund_suggestion_run,
)
from app.services.clipping.suggestion_validation import (
    HOOK_MAX_CHARS,
    TITLE_MAX_CHARS,
    Candidate,
    ReplyFormatError,
    parse_reply,
    select_candidates,
    snap_candidate,
)
from app.services.clipping.suggestion_windows import (
    SuggestionWindow,
    TooManyWindowsError,
    plan_key,
    plan_windows,
    transcript_lines,
)
from app.services.clipping.usage_limits import suggestion_limit_detail, suggestion_limit_message
from app.services.clipping_limits import (
    CLIP_MAX_SECONDS,
    CLIP_MIN_SECONDS,
    CLIP_OVERLAP_TOLERANCE_SECONDS,
    CLIP_SENTENCE_EXTEND_SECONDS,
    MAX_CLIPS_PER_RECORDING,
    SUGGESTION_CONCURRENCY,
    SUGGESTION_JOB_TIMEOUT_SECONDS,
    SUGGESTION_LOST_PENDING_MINUTES,
    SUGGESTION_MAX_CANDIDATES,
    SUGGESTION_MAX_OUTPUT_TOKENS,
    SUGGESTION_MAX_PER_WINDOW,
    SUGGESTION_MAX_WINDOWS,
    SUGGESTION_STALE_MINUTES,
    SUGGESTION_WINDOW_OVERLAP_SECONDS,
    SUGGESTION_WINDOW_TOKENS,
    get_clipping_limits,
)
from app.services.transcription.store import StoredTranscript
from app.services.transcription.usage import month_start

logger = logging.getLogger(__name__)

JOB_TYPE = "clip_suggestion"
ACTIVE_JOB_STATUSES = ("pending", "in_progress")
#: Bump when prompts or validation change in a way that makes stored window results stale.
PLAN_VERSION = 2

#: Plain-language failure reasons (stored code -> message shown to the user).
FAILURE_MESSAGES: dict[str, str] = {
    "not_configured": "Clip suggestions are not available right now. Try again later.",
    "provider_unavailable": "The suggestion service is busy or unavailable. Try again in a few minutes; finished parts are kept.",
    "no_valid_candidates": "No moment in this recording made a clear short clip. Try again, or make a clip from the transcript.",
    "transcript_missing": "This recording has no transcript yet. Transcribe it first.",
    "too_long": "This transcript is too long to search for clips in one go.",
    "clip_limit": "This recording already holds the most clips it can. Remove some clips, then try again.",
    "timed_out": "Finding clips took too long and stopped. Try again; finished parts are kept.",
    "interrupted": "Finding clips stopped before it finished. Try again; finished parts are kept.",
    "internal": "Finding clips stopped because of an error on our side. Try again in a few minutes.",
}


def plain_failure_message(code: Optional[str], *, refunded: bool = False) -> Optional[str]:
    if not code:
        return None
    message = FAILURE_MESSAGES.get(code, FAILURE_MESSAGES["internal"])
    return f"{message} This run was not counted." if refunded else message


#: Failures on our side: a retry resumes the finished windows.
RESUMABLE_FAILURES = frozenset({"provider_unavailable", "timed_out", "interrupted", "internal"})
#: Resuming retries in a row that are not counted as new runs.
FREE_RETRIES = 3
#: Runs in a row on one recording that find no clip and are given back; later ones
#: count, so an unlimited number of paid model calls is never free.
FREE_EMPTY_RUNS = 3


class SuggestionStartError(Exception):
    """A start was refused. ``code`` maps to an HTTP answer in the router."""

    def __init__(self, code: str, message: str, detail: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class WindowFailure(Exception):
    def __init__(self, code: str, *, window: int) -> None:
        super().__init__(code)
        self.code = code
        self.window = window


# ── Plan ─────────────────────────────────────────────────────────────────────


def settings_tag(provider: str = "", brand_voice_profile: Optional[dict] = None) -> str:
    """Everything that shapes a window's answer: a retry reuses windows only when all of it matches."""
    voice = hashlib.sha256(build_clip_voice_note(brand_voice_profile).encode()).hexdigest()[:16]
    return (
        f"v{PLAN_VERSION}:{CLIP_MIN_SECONDS:g}:{CLIP_MAX_SECONDS:g}:{SUGGESTION_WINDOW_TOKENS}:"
        f"{SUGGESTION_WINDOW_OVERLAP_SECONDS:g}:{SUGGESTION_MAX_PER_WINDOW}:{provider}:{voice}"
    )


def build_plan(
    transcript: StoredTranscript, *, provider: str = "", brand_voice_profile: Optional[dict] = None
) -> tuple[list[SuggestionWindow], str]:
    """Windows and their plan key. Raises :class:`TooManyWindowsError`."""
    windows = plan_windows(
        transcript_lines(transcript),
        budget_tokens=SUGGESTION_WINDOW_TOKENS,
        overlap_seconds=SUGGESTION_WINDOW_OVERLAP_SECONDS,
        max_windows=SUGGESTION_MAX_WINDOWS,
    )
    tag = settings_tag(provider, brand_voice_profile)
    return windows, plan_key(windows, word_count=len(transcript), settings_tag=tag)


async def _brand_voice(db: AsyncSession, client_id: uuid.UUID) -> Optional[dict]:
    client = (await db.execute(select(Client).where(Client.id == client_id))).scalars().first()
    bvp = client.brand_voice_profile if client is not None else None
    return bvp if isinstance(bvp, dict) else None


# ── Lookups and reaping ──────────────────────────────────────────────────────


async def get_latest_suggestion_job(
    db: AsyncSession, client_id: uuid.UUID, recording_id: uuid.UUID, *, for_update: bool = False
) -> Optional[Job]:
    """The newest run for a recording (tenant-scoped; ``for_update`` locks it before a state change)."""
    stmt = (
        select(Job)
        .where(
            Job.job_type == JOB_TYPE,
            Job.client_id == client_id,
            Job.result["recording_id"].astext == str(recording_id),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalars().first()


def is_stale(job: Job, *, now=None) -> bool:
    now = now or utcnow()
    return job.status in ACTIVE_JOB_STATUSES and job.created_at <= now - timedelta(minutes=SUGGESTION_STALE_MINUTES)


def is_lost(job: Job, *, now=None) -> bool:
    now = now or utcnow()
    return job.status == "pending" and job.created_at <= now - timedelta(minutes=SUGGESTION_LOST_PENDING_MINUTES)


def fail_job(job: Optional[Job], code: str) -> None:
    """Mark an active job failed (caller commits). Finished windows stay in ``result``."""
    if job is not None and job.status in ACTIVE_JOB_STATUSES:
        job.status = "failed"
        job.completed_at = utcnow()
        job.error_details = code
        job.result = {**(job.result or {}), "failure_code": code}


def reap_if_dead(job: Optional[Job]) -> bool:
    """Fail a run that died: stale (``timed_out``) or never started (``interrupted``). Caller commits."""
    if job is None or job.status not in ACTIVE_JOB_STATUSES:
        return False
    if is_stale(job):
        fail_job(job, "timed_out")
    elif is_lost(job):
        fail_job(job, "interrupted")
    else:
        return False
    logger.warning("clip suggestion job %s reaped (%s)", job.id, (job.result or {}).get("failure_code"))
    return True


# ── Start ────────────────────────────────────────────────────────────────────


async def start_suggestions(
    db: AsyncSession,
    recording: SourceRecording,
    user_id: uuid.UUID,
    *,
    llm: Optional[SuggestionLLM] = None,
) -> tuple[Job, bool]:
    """Create a run (or return the active one). The caller holds the recording lock and commits.

    Returns ``(job, created)``.
    """
    latest = await get_latest_suggestion_job(db, recording.client_id, recording.id, for_update=True)
    if latest is not None and latest.status in ACTIVE_JOB_STATUSES and not reap_if_dead(latest):
        return latest, False

    if recording.status != SourceRecordingStatus.transcribed.value:
        raise SuggestionStartError("TRANSCRIPT_NOT_READY", FAILURE_MESSAGES["transcript_missing"])
    transcript = await load_transcript(db, recording.client_id, recording.id)
    if transcript is None or len(transcript) == 0:
        raise SuggestionStartError("TRANSCRIPT_NOT_READY", FAILURE_MESSAGES["transcript_missing"])

    llm = llm or get_suggestion_llm()
    if not llm.is_configured():
        raise SuggestionStartError("SUGGESTIONS_UNAVAILABLE", FAILURE_MESSAGES["not_configured"])
    bvp = await _brand_voice(db, recording.client_id)
    try:
        windows, key = build_plan(transcript, provider=llm.name, brand_voice_profile=bvp)
    except TooManyWindowsError:
        raise SuggestionStartError("TRANSCRIPT_TOO_LONG", FAILURE_MESSAGES["too_long"])
    if not windows:
        raise SuggestionStartError("TRANSCRIPT_NOT_READY", FAILURE_MESSAGES["transcript_missing"])

    # A run that stopped on our side (provider, timeout, restart) resumes: its
    # finished windows are carried over, and up to FREE_RETRIES such retries in
    # a row are not counted again (the run was already counted). Any other
    # start is a new run and needs the monthly allowance.
    carried: dict = {}
    previous = (latest.result or {}) if latest is not None and latest.status == "failed" else {}
    resumable = previous.get("failure_code") in RESUMABLE_FAILURES and previous.get("plan_key") == key
    if resumable and isinstance(previous.get("windows"), dict):
        carried = {k: v for k, v in previous["windows"].items() if isinstance(v, list)}
    free_retries = int(previous.get("free_retries") or 0) if resumable else 0
    free = resumable and free_retries < FREE_RETRIES
    # What this run was counted as (a resumed run carries the count of the run
    # it continues), and how many runs in a row found nothing before it.
    charges = [c for c in (previous.get("charges") or []) if isinstance(c, str)] if resumable else []
    empty_runs = (
        int(previous.get("empty_runs") or 0)
        if resumable or previous.get("failure_code") == "no_valid_candidates"
        else 0
    )

    if not free:
        await lock_user_allowance(db, user_id)  # parallel starts cannot both pass the check
        allowance = await check_suggestion_allowance(db, user_id)
        if not allowance.allowed:
            limits = allowance.limits or await get_clipping_limits(db, user_id)
            raise SuggestionStartError(
                "SUGGESTION_LIMIT",
                suggestion_limit_message(limits, allowance.used_runs),
                suggestion_limit_detail(limits, allowance.used_runs),
            )

    job = Job(
        job_type=JOB_TYPE,
        status="pending",
        client_id=recording.client_id,
        user_id=user_id,
        result={
            "recording_id": str(recording.id),
            "plan_key": key,
            "provider": llm.name,
            "windows_total": len(windows),
            "windows_done": len(carried),
            "windows": carried,
            "clip_count": None,
            "failure_code": None,
            "resumed_from": str(latest.id) if resumable and latest is not None else None,
            "free_retries": free_retries + 1 if free else 0,
            "counted": not free,
            "charges": charges if free else [*charges, month_start().isoformat()],
            "empty_runs": empty_runs,
            "refunded": False,
        },
    )
    db.add(job)
    if not free:
        await record_suggestion_run(db, user_id=user_id, client_id=recording.client_id)
    await db.flush()
    return job, True


# ── Run ──────────────────────────────────────────────────────────────────────


async def suggest_window(
    window: SuggestionWindow,
    transcript: StoredTranscript,
    llm: SuggestionLLM,
    brand_voice_profile: Optional[dict],
    *,
    sentence_ends: Optional[set[int]] = None,
) -> list[dict]:
    """Ask for one window's candidates and validate them. Raises :class:`WindowFailure` on provider errors."""
    prompt = build_clip_suggestion_prompt(
        brand_voice_profile,
        window.transcript(),
        window_start=window.start,
        window_end=window.end,
        min_seconds=CLIP_MIN_SECONDS,
        max_seconds=CLIP_MAX_SECONDS,
        max_candidates=SUGGESTION_MAX_PER_WINDOW,
        title_max=TITLE_MAX_CHARS,
        hook_max=HOOK_MAX_CHARS,
    )
    raw = await _complete(llm, prompt, window.index)
    try:
        items, dropped = parse_reply(raw)
    except ReplyFormatError as error:
        logger.info("clip suggestion window %d: unreadable reply (%s), asking once to repair", window.index, error)
        raw = await _complete(llm, build_clip_suggestion_repair_prompt(raw, str(error)), window.index)
        try:
            items, dropped = parse_reply(raw)
        except ReplyFormatError as again:
            logger.warning("clip suggestion window %d: reply still unreadable (%s)", window.index, again)
            return []
    reasons: Counter[str] = Counter()
    if dropped:
        reasons["schema"] += dropped
    candidates: list[Candidate] = []
    ends = sentence_ends if sentence_ends is not None else sentence_last_words(transcript)
    for item in items:
        candidate, why = snap_candidate(
            transcript,
            item,
            window_start=window.start,
            window_end=window.end,
            min_seconds=CLIP_MIN_SECONDS,
            max_seconds=CLIP_MAX_SECONDS,
            extend_seconds=CLIP_SENTENCE_EXTEND_SECONDS,
            window=window.index,
            sentence_ends=ends,
        )
        if candidate is None:
            reasons[why or "invalid"] += 1
        else:
            candidates.append(candidate)
    kept = select_candidates(
        candidates, max_count=SUGGESTION_MAX_PER_WINDOW, tolerance_seconds=CLIP_OVERLAP_TOLERANCE_SECONDS
    )
    reasons["overlap_or_cap"] += len(candidates) - len(kept)
    logger.info(
        "clip suggestion window %d: %d kept, dropped %s",
        window.index, len(kept), dict((k, v) for k, v in reasons.items() if v),
    )
    return [c.to_dict() for c in kept]


async def _complete(llm: SuggestionLLM, prompt: str, window: int) -> str:
    try:
        return await llm.complete(prompt, max_tokens=SUGGESTION_MAX_OUTPUT_TOKENS)
    except Exception as exc:  # noqa: BLE001 - any provider error fails this window
        logger.warning("clip suggestion window %d: provider call failed (%s)", window, type(exc).__name__)
        raise WindowFailure("provider_unavailable", window=window) from exc


async def _load_job(db: AsyncSession, job_id: uuid.UUID, *, for_update: bool = False) -> Optional[Job]:
    stmt = select(Job).where(Job.id == job_id).execution_options(populate_existing=True)
    if for_update:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalars().first()


async def _load_recording(
    db: AsyncSession, recording_id: uuid.UUID, client_id: Optional[uuid.UUID], *, for_update: bool = False
) -> Optional[SourceRecording]:
    stmt = select(SourceRecording).where(SourceRecording.id == recording_id, SourceRecording.client_id == client_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalars().first()


async def _load_pending_job(db: AsyncSession, job_id: uuid.UUID) -> Optional[Job]:
    """Lock the job row so a duplicate dispatch cannot start the same run twice."""
    stmt = select(Job).where(Job.id == job_id).with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalars().first()


async def run_suggestion_job(
    db: AsyncSession,
    job_id: uuid.UUID,
    *,
    llm: Optional[SuggestionLLM] = None,
    timeout_seconds: float = SUGGESTION_JOB_TIMEOUT_SECONDS,
) -> str:
    """Run one job to an end state. Returns ``complete``, ``failed`` or ``skipped``."""
    job = await _load_pending_job(db, job_id)
    if job is None or job.job_type != JOB_TYPE or job.status != "pending":
        logger.warning("clip suggestion job %s skipped (status=%s)", job_id, job.status if job else "missing")
        return "skipped"
    try:
        recording_id = uuid.UUID(str((job.result or {}).get("recording_id")))
    except ValueError:
        fail_job(job, "internal")
        await db.commit()
        return "failed"
    recording = await _load_recording(db, recording_id, job.client_id)
    if recording is None:
        fail_job(job, "interrupted")
        await db.commit()
        return "failed"

    job.status = "in_progress"
    job.started_at = utcnow()
    job.attempt_count = (job.attempt_count or 0) + 1
    await db.commit()

    try:
        transcript = await load_transcript(db, recording.client_id, recording_id)
        if transcript is None or len(transcript) == 0:
            return await _finish_failed(db, job_id, "transcript_missing")
        llm = llm or get_suggestion_llm()
        if not llm.is_configured():
            return await _finish_failed(db, job_id, "not_configured")
        bvp = await _brand_voice(db, recording.client_id)
        try:
            windows, key = build_plan(transcript, provider=llm.name, brand_voice_profile=bvp)
        except TooManyWindowsError:
            return await _finish_failed(db, job_id, "too_long")
    except Exception as exc:  # noqa: BLE001 - setup errors end the job
        logger.error("clip suggestion job %s could not start (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        return await _finish_failed(db, job_id, "internal")

    result = dict(job.result or {})
    done: dict[str, list] = {}
    if result.get("plan_key") == key and isinstance(result.get("windows"), dict):
        done = {k: v for k, v in result["windows"].items() if isinstance(v, list)}
    valid_indexes = {str(w.index) for w in windows}
    done = {k: v for k, v in done.items() if k in valid_indexes}
    job.result = {**result, "plan_key": key, "windows_total": len(windows), "windows_done": len(done), "windows": done}
    await db.commit()

    todo = [w for w in windows if str(w.index) not in done]
    commits: list[asyncio.Future] = []
    code: Optional[str] = None
    try:
        await asyncio.wait_for(_run_windows(db, job, done, todo, transcript, llm, bvp, commits), timeout_seconds)
    except WindowFailure as failure:
        code = failure.code
    except asyncio.TimeoutError:
        code = "timed_out"
    except Exception as exc:  # noqa: BLE001 - the job must end in a final state
        logger.error("clip suggestion job %s failed unexpectedly (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        code = "internal"
    if code is not None:
        # A shielded window commit may still be running after the timeout: let it
        # finish before the session is used again (one operation at a time).
        await asyncio.gather(*commits, return_exceptions=True)
        return await _finish_failed(db, job_id, code)

    try:
        return await _finish_complete(db, job_id, recording_id, recording.client_id, recording.user_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("clip suggestion job %s could not store clips (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        return await _finish_failed(db, job_id, "internal")


async def _run_windows(
    db: AsyncSession,
    job: Job,
    done: dict[str, list],
    todo: list[SuggestionWindow],
    transcript: StoredTranscript,
    llm: SuggestionLLM,
    bvp: Optional[dict],
    commits: list,
) -> None:
    lock = asyncio.Lock()
    semaphore = asyncio.Semaphore(SUGGESTION_CONCURRENCY)
    stop = asyncio.Event()
    sentence_ends = sentence_last_words(transcript)

    async def one(window: SuggestionWindow) -> None:
        async with semaphore:
            if stop.is_set():
                return
            try:
                candidates = await suggest_window(window, transcript, llm, bvp, sentence_ends=sentence_ends)
            except WindowFailure:
                stop.set()  # start no more windows; running ones finish and are kept
                raise
            async with lock:
                if stop.is_set():
                    return  # a commit failed meanwhile; the session is no longer usable
                done[str(window.index)] = candidates
                job.result = {**(job.result or {}), "windows": dict(done), "windows_done": len(done)}
                try:
                    # Shielded: a run timeout never cancels a commit half way; the
                    # caller waits for it before touching the session again.
                    commit = asyncio.ensure_future(db.commit())
                    commits.append(commit)
                    await asyncio.shield(commit)
                except Exception:
                    stop.set()
                    await db.rollback()
                    raise

    outcomes = await asyncio.gather(*(one(w) for w in todo), return_exceptions=True)
    failures = [o for o in outcomes if isinstance(o, BaseException)]
    if failures:
        first = next((f for f in failures if isinstance(f, WindowFailure)), None)
        raise first if first is not None else failures[0]


async def _finish_complete(
    db: AsyncSession,
    job_id: uuid.UUID,
    recording_id: uuid.UUID,
    client_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> str:
    recording = await _load_recording(db, recording_id, client_id, for_update=True)
    job = await _load_job(db, job_id, for_update=True)
    latest = await get_latest_suggestion_job(db, client_id, recording_id)
    if recording is None or job is None or latest is None or latest.id != job_id or job.status != "in_progress":
        await db.rollback()
        return await _finish_failed(db, job_id, "interrupted")
    windows = (job.result or {}).get("windows") or {}
    candidates: list[Candidate] = []
    for items in windows.values():
        for item in items if isinstance(items, list) else []:
            try:
                candidates.append(Candidate.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
    protected = await kept_clip_ranges(db, client_id, recording_id)
    room = max(0, MAX_CLIPS_PER_RECORDING - len(protected))
    if room == 0:
        await db.rollback()
        return await _finish_failed(db, job_id, "clip_limit")
    chosen = select_candidates(
        candidates,
        max_count=min(SUGGESTION_MAX_CANDIDATES, room),
        tolerance_seconds=CLIP_OVERLAP_TOLERANCE_SECONDS,
        protected=protected,
    )
    if not chosen:
        await db.rollback()
        return await _finish_empty(db, job_id)
    chosen.sort(key=lambda c: (-c.score, c.start))
    await replace_suggested_clips(
        db,
        client_id=client_id,
        recording_id=recording_id,
        user_id=job.user_id or owner_id,
        job_id=job_id,
        candidates=[c.to_dict() for c in chosen],
    )
    job.status = "complete"
    job.completed_at = utcnow()
    job.error_details = None
    job.result = {**(job.result or {}), "clip_count": len(chosen), "failure_code": None}
    await db.commit()
    logger.info("clip suggestions complete recording=%s clips=%d", recording_id, len(chosen))
    return "complete"


async def _finish_empty(db: AsyncSession, job_id: uuid.UUID) -> str:
    """End a run that found no clip, and give its count back (see :data:`FREE_EMPTY_RUNS`).

    The count and the job's final state are one transaction under the job's row
    lock, so a run is never given back twice or after it was ended elsewhere.
    """
    try:
        job = await _load_job(db, job_id, for_update=True)
        if job is not None and job.status in ACTIVE_JOB_STATUSES:
            result = dict(job.result or {})
            empty_runs = int(result.get("empty_runs") or 0)
            refunded = False
            if empty_runs < FREE_EMPTY_RUNS and job.user_id is not None:
                for month in result.get("charges") or []:
                    refunded = (
                        await refund_suggestion_run(
                            db, user_id=job.user_id, client_id=job.client_id, month=date.fromisoformat(month)
                        )
                        or refunded
                    )
            fail_job(job, "no_valid_candidates")
            job.result = {**(job.result or {}), "empty_runs": empty_runs + 1, "refunded": refunded}
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - the run must still end
        logger.error("clip suggestion job %s could not give its run back (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        return await _finish_failed(db, job_id, "no_valid_candidates")
    logger.info("clip suggestions found nothing job=%s", job_id)
    return "failed"


async def _finish_failed(db: AsyncSession, job_id: uuid.UUID, code: str) -> str:
    try:
        await db.rollback()
        job = await _load_job(db, job_id)
        fail_job(job, code)
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.error("clip suggestion job %s could not record its failure (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
    logger.warning("clip suggestions failed job=%s code=%s", job_id, code)
    return "failed"
