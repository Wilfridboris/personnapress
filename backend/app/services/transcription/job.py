"""Durable transcription job for a source recording (Epic 31, Story 31.3).

One ``jobs`` row (``job_type="recording_transcription"``,
``result.recording_id``) per run. The recording row is the dedup lock: a
start locks it, and only ``audio_ready`` or ``transcription_failed`` move to
``transcribing``; while it is ``transcribing`` a start returns the active job.

The runner sends the parts that have no stored result in bounded parallel
(``TRANSCRIPTION_CONCURRENCY``), re-checks each part's stored size and type
before sending (a confirmed part can be overwritten while its signed upload
URL is valid), retries retryable failures with capped exponential backoff and
jitter, and writes each part's result to ``source_transcript_parts`` as soon
as it finishes, so a retry or a resumed run never sends a finished part
again. When every part is done the words are merged (part offsets, clamped,
monotonic), stored in ``source_transcripts``, usage is recorded, the status
becomes ``transcribed``, and the audio is released. On failure the status
becomes ``transcription_failed`` with a plain reason and the audio is kept
for the retry (until the retention sweep). A run is bounded by
``TRANSCRIPTION_JOB_TIMEOUT_SECONDS``; a run that dies is failed by the
sweep or the next status read (``TRANSCRIPTION_STALE_MINUTES``).

Nothing here logs or stores a key, token, or signed URL.
"""
from __future__ import annotations

import asyncio
import logging
import random
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Awaitable, Callable, Optional

import httpx
import sentry_sdk
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import (
    Job,
    SourceRecording,
    SourceRecordingStatus,
    SourceTranscript,
    SourceTranscriptPart,
    utcnow,
)
from app.integrations import supabase_storage
from app.services.clipping_limits import (
    AUDIO_FORMATS,
    OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES,
    TRANSCRIPTION_BACKOFF_BASE_SECONDS,
    TRANSCRIPTION_BACKOFF_CAP_SECONDS,
    TRANSCRIPTION_CONCURRENCY,
    TRANSCRIPTION_JOB_TIMEOUT_SECONDS,
    TRANSCRIPTION_LOST_PENDING_MINUTES,
    TRANSCRIPTION_MAX_ATTEMPTS,
    TRANSCRIPTION_STALE_MINUTES,
)
from app.services.recordings import (
    RECORDING_AUDIO_BUCKET,
    TRANSCRIBABLE_STATUSES,
    release_recording_audio,
    transition,
)
from app.services.transcription import get_transcription_provider
from app.services.transcription.base import TranscriptionProvider, TranscriptionProviderError
from app.services.transcription.merge import PartWords, merge_parts
from app.services.transcription.store import decode_segments, decode_words, encode_segments, encode_words
from app.services.clipping.suggestion_usage import lock_user_allowance
from app.services.clipping.usage_limits import transcription_limit_detail, transcription_limit_message
from app.services.clipping_limits import get_clipping_limits
from app.services.transcription.usage import (
    RESERVED_SECONDS_KEY,
    check_transcription_allowance,
    record_transcription_usage,
)

logger = logging.getLogger(__name__)

JOB_TYPE = "recording_transcription"
ACTIVE_JOB_STATUSES = ("pending", "in_progress")
S = SourceRecordingStatus

#: Plain-language failure reasons (stored codes -> message shown to the user).
FAILURE_MESSAGES: dict[str, str] = {
    "provider_unavailable": "The transcription service is busy or unavailable. Try again in a few minutes.",
    "provider_rejected": "The transcription service could not read this audio. Open the recording again to prepare its sound.",
    "not_configured": "Transcription is not available right now. Try again later.",
    "audio_missing": "Part of the prepared sound is missing. Open the recording again to prepare its sound.",
    "audio_changed": "Part of the prepared sound changed after it was uploaded. Open the recording again to prepare its sound.",
    "storage_unavailable": "The prepared sound could not be read right now. Try again in a few minutes.",
    "timed_out": "Transcription took too long and stopped. Try again; finished parts are kept.",
    "interrupted": "Transcription stopped before it finished. Try again; finished parts are kept.",
    "internal": "Transcription stopped because of an error on our side. Try again in a few minutes.",
}

_PROVIDER_CODE_TO_FAILURE = {
    "rate_limited": "provider_unavailable",
    "provider_unavailable": "provider_unavailable",
    "network": "provider_unavailable",
    "bad_response": "provider_unavailable",
    "not_configured": "not_configured",
    "provider_rejected": "provider_rejected",
}


def plain_failure_message(code: Optional[str]) -> Optional[str]:
    if not code:
        return None
    return FAILURE_MESSAGES.get(code, FAILURE_MESSAGES["internal"])


class TranscriptionStartError(Exception):
    """A start was refused. ``code`` maps to an HTTP answer in the router."""

    def __init__(self, code: str, message: str, detail: Optional[dict] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class PartFailure(Exception):
    def __init__(self, code: str, *, part_index: int) -> None:
        super().__init__(code)
        self.code = code
        self.part_index = part_index


# ── Lookups ──────────────────────────────────────────────────────────────────


def _recording_filter(recording_id: uuid.UUID):
    return Job.result["recording_id"].astext == str(recording_id)


async def get_latest_transcription_job(db: AsyncSession, recording_id: uuid.UUID) -> Optional[Job]:
    result = await db.execute(
        select(Job)
        .where(Job.job_type == JOB_TYPE, _recording_filter(recording_id))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return result.scalars().first()


async def count_done_parts(db: AsyncSession, recording: SourceRecording) -> int:
    keys = {p["index"]: part_key(p) for p in recording.audio_parts or [] if isinstance(p, dict)}
    result = await db.execute(
        select(SourceTranscriptPart.part_index, SourceTranscriptPart.part_key).where(
            SourceTranscriptPart.recording_id == recording.id
        )
    )
    return sum(1 for index, key in result.all() if keys.get(index) == key)


def part_key(part: dict) -> str:
    """Identity of one uploaded part; a different plan never reuses a stale result."""
    return (
        f"{part.get('object_path')}|{part.get('byte_size')}|"
        f"{float(part.get('start_seconds', 0.0)):.6f}|{part.get('confirmed_at')}"
    )


def is_stale(recording: SourceRecording, *, now=None) -> bool:
    now = now or utcnow()
    started = recording.updated_at or recording.created_at
    return recording.status == S.transcribing.value and started <= now - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES)


async def fail_transcription(
    db: AsyncSession, recording: SourceRecording, job: Optional[Job], code: str
) -> None:
    """Mark the recording and its job failed (caller commits). Audio is kept."""
    if recording.status == S.transcribing.value:
        transition(recording, S.transcription_failed.value, reason=code)
    _fail_job(job, code)


def _fail_job(job: Optional[Job], code: str) -> None:
    if job is not None and job.status in ACTIVE_JOB_STATUSES:
        job.status = "failed"
        job.completed_at = utcnow()
        job.error_details = code
        job.result = {**(job.result or {}), "failure_code": code}


async def fail_run(db: AsyncSession, recording: Optional[SourceRecording], job: Optional[Job], code: str) -> None:
    """End one run (caller locks the recording, then the job, and commits). An older run never changes the recording."""
    if job is not None and recording is not None and await _owns_recording(db, recording.id, job.id):
        await fail_transcription(db, recording, job, code)
    else:
        _fail_job(job, code)  # superseded or deleted: leave the recording to its owner


async def lock_recording_of(db: AsyncSession, job_id: uuid.UUID) -> Optional[SourceRecording]:
    """The recording a run is for, under its row lock."""
    job = await _load_job(db, job_id)
    try:
        recording_id = uuid.UUID(str((job.result or {}).get("recording_id"))) if job is not None else None
    except ValueError:
        return None
    return await _load_recording(db, recording_id, for_update=True) if recording_id else None


async def reap_if_stale(db: AsyncSession, recording: SourceRecording) -> bool:
    """Fail a ``transcribing`` recording whose run died (caller commits). True if reaped."""
    if not is_stale(recording):
        return False
    job = await get_latest_transcription_job(db, recording.id)
    await fail_transcription(db, recording, job, "timed_out")
    logger.warning("transcription reaped as stale recording=%s", recording.id)
    return True


# ── Start ────────────────────────────────────────────────────────────────────


async def start_transcription(
    db: AsyncSession,
    recording: SourceRecording,
    user_id: uuid.UUID,
    *,
    language: Optional[str] = None,
    provider: Optional[TranscriptionProvider] = None,
) -> tuple[Job, bool]:
    """Create the job (or return the active one). The caller holds the row lock and commits.

    Returns ``(job, created)``; ``created`` is False when a run is already active.
    """
    if recording.status == S.transcribing.value:
        if not await reap_if_stale(db, recording):
            job = await get_latest_transcription_job(db, recording.id)
            lost = (
                job is not None
                and job.status == "pending"
                and job.created_at <= utcnow() - timedelta(minutes=TRANSCRIPTION_LOST_PENDING_MINUTES)
            )
            if job is not None and job.status in ACTIVE_JOB_STATUSES and not lost:
                return job, False
            # No live job behind the status (it was lost): fail it so it can restart.
            await fail_transcription(db, recording, job, "interrupted")
    if recording.status == S.transcribed.value:
        raise TranscriptionStartError("ALREADY_TRANSCRIBED", "This recording is already transcribed.")
    if recording.status not in TRANSCRIBABLE_STATUSES:
        raise TranscriptionStartError(
            "AUDIO_NOT_READY", "The sound for this recording is not ready. Open the recording to prepare it."
        )
    parts = [p for p in recording.audio_parts or [] if isinstance(p, dict)]
    if not parts or len(parts) != recording.audio_part_count or not all(p.get("confirmed_at") for p in parts):
        raise TranscriptionStartError(
            "AUDIO_NOT_READY", "The sound for this recording is not ready. Open the recording to prepare it."
        )

    provider = provider or get_transcription_provider()
    if not provider.is_configured():
        raise TranscriptionStartError("TRANSCRIPTION_UNAVAILABLE", FAILURE_MESSAGES["not_configured"])

    needed = min(recording.duration_seconds, sum(float(p.get("duration_seconds", 0.0)) for p in parts))
    # Story 31.11: check and reserve under the per-user lock, so two starts
    # (two recordings, two tabs) cannot both pass when only one fits. The
    # reservation is the job's ``reserved_seconds``, created below in this
    # same transaction; it ends when the job completes (charged) or fails
    # (not charged).
    await lock_user_allowance(db, user_id)
    allowance = await check_transcription_allowance(db, user_id, needed)
    if not allowance.allowed:
        limits = allowance.limits or await get_clipping_limits(db, user_id)
        raise TranscriptionStartError(
            "TRANSCRIPTION_LIMIT",
            transcription_limit_message(limits, allowance),
            transcription_limit_detail(limits, allowance),
        )

    done = await count_done_parts(db, recording)
    job = Job(
        job_type=JOB_TYPE,
        status="pending",
        client_id=recording.client_id,
        user_id=user_id,
        result={
            "recording_id": str(recording.id),
            "parts_total": len(parts),
            "parts_done": done,
            "language": language,
            "provider": provider.name,
            RESERVED_SECONDS_KEY: round(needed, 3),
        },
    )
    db.add(job)
    transition(recording, S.transcribing.value)
    await db.flush()
    return job, True


# ── Run ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Part:
    index: int
    start_seconds: float
    duration_seconds: float
    byte_size: int
    content_type: str
    object_path: str
    key: str


def backoff_seconds(attempt: int, retry_after: Optional[float] = None, *, rng: Callable[[], float] = random.random) -> float:
    """Delay before retry ``attempt`` (1-based), capped; Retry-After wins up to the cap."""
    base = min(TRANSCRIPTION_BACKOFF_CAP_SECONDS, TRANSCRIPTION_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
    delay = base * (1.0 + 0.25 * rng())
    if retry_after is not None:
        delay = max(delay, retry_after)
    return min(TRANSCRIPTION_BACKOFF_CAP_SECONDS, delay)


def _extension(content_type: str) -> str:
    for ct, ext in AUDIO_FORMATS.values():
        if ct == content_type:
            return ext
    return "webm"


async def _transcribe_part(
    part: _Part,
    provider: TranscriptionProvider,
    language: Optional[str],
    sleep: Callable[[float], Awaitable[Any]],
):
    for attempt in range(1, TRANSCRIPTION_MAX_ATTEMPTS + 1):
        retry_after: Optional[float] = None
        try:
            info = await supabase_storage.object_info(RECORDING_AUDIO_BUCKET, part.object_path)
            if info is None:
                raise PartFailure("audio_missing", part_index=part.index)
            content_type = (info.get("content_type") or "").split(";")[0].strip().lower()
            if part.byte_size > OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES:
                raise PartFailure("provider_rejected", part_index=part.index)
            if info.get("size") != part.byte_size or content_type != part.content_type:
                raise PartFailure("audio_changed", part_index=part.index)
            audio = await supabase_storage.download_file(RECORDING_AUDIO_BUCKET, part.object_path)
            if len(audio) != part.byte_size:
                raise PartFailure("audio_changed", part_index=part.index)
            return await provider.transcribe(
                audio,
                content_type=part.content_type,
                filename=f"part-{part.index:03d}.{_extension(part.content_type)}",
                language=language,
            )
        except PartFailure:
            raise
        except TranscriptionProviderError as exc:
            logger.warning(
                "transcription part %d attempt %d/%d failed: %s (retryable=%s)",
                part.index, attempt, TRANSCRIPTION_MAX_ATTEMPTS, exc.code, exc.retryable,
            )
            if not exc.retryable or attempt == TRANSCRIPTION_MAX_ATTEMPTS:
                raise PartFailure(_PROVIDER_CODE_TO_FAILURE.get(exc.code, "provider_unavailable"), part_index=part.index)
            retry_after = exc.retry_after
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            logger.warning("transcription part %d storage read failed (%d)", part.index, status)
            if status in (400, 404):
                raise PartFailure("audio_missing", part_index=part.index)
            if attempt == TRANSCRIPTION_MAX_ATTEMPTS:
                raise PartFailure("storage_unavailable", part_index=part.index)
        except (httpx.RequestError, supabase_storage.StorageNotConfiguredError) as exc:
            logger.warning("transcription part %d storage read failed (%s)", part.index, type(exc).__name__)
            if attempt == TRANSCRIPTION_MAX_ATTEMPTS or isinstance(exc, supabase_storage.StorageNotConfiguredError):
                raise PartFailure("storage_unavailable", part_index=part.index)
        await sleep(backoff_seconds(attempt, retry_after))
    raise PartFailure("provider_unavailable", part_index=part.index)  # pragma: no cover


async def _load_recording(db: AsyncSession, recording_id: uuid.UUID, *, for_update: bool = False) -> Optional[SourceRecording]:
    stmt = select(SourceRecording).where(SourceRecording.id == recording_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalars().first()


async def _load_job(db: AsyncSession, job_id: uuid.UUID) -> Optional[Job]:
    stmt = select(Job).where(Job.id == job_id).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalars().first()


async def _owns_recording(db: AsyncSession, recording_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    """Only the latest run may change the recording (an older, reaped run never does)."""
    latest = await get_latest_transcription_job(db, recording_id)
    return latest is not None and latest.id == job_id


async def run_transcription_job(
    db: AsyncSession,
    job_id: uuid.UUID,
    *,
    provider: Optional[TranscriptionProvider] = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    timeout_seconds: float = TRANSCRIPTION_JOB_TIMEOUT_SECONDS,
) -> str:
    """Run one job to an end state. Returns ``complete``, ``failed`` or ``skipped``."""
    job = (await db.execute(select(Job).where(Job.id == job_id))).scalars().first()
    if job is None or job.job_type != JOB_TYPE or job.status != "pending":
        logger.warning("transcription job %s skipped (status=%s)", job_id, job.status if job else "missing")
        return "skipped"
    result = dict(job.result or {})
    try:
        recording_id = uuid.UUID(str(result.get("recording_id")))
    except ValueError:
        _fail_job(job, "internal")
        await db.commit()
        return "failed"
    recording = await _load_recording(db, recording_id)
    if recording is None or recording.status != S.transcribing.value:
        _fail_job(job, "interrupted")
        await db.commit()
        return "failed"

    job.status = "in_progress"
    job.started_at = utcnow()
    job.attempt_count = (job.attempt_count or 0) + 1
    await db.commit()

    try:
        parts = _parts_of(recording)
        language = result.get("language") or None
        provider = provider or get_transcription_provider()
    except Exception as exc:  # noqa: BLE001 - bad bookkeeping or provider setup
        logger.error("transcription job %s could not start (%s)", job_id, type(exc).__name__)
        return await _finish_failed(db, job_id, recording_id, "internal")

    try:
        await asyncio.wait_for(
            _run_parts(db, job, result, recording_id, parts, provider, language, sleep), timeout_seconds
        )
    except PartFailure as failure:
        return await _finish_failed(db, job_id, recording_id, failure.code)
    except asyncio.TimeoutError:
        return await _finish_failed(db, job_id, recording_id, "timed_out")
    except Exception as exc:  # noqa: BLE001 - the job must end in a final state
        logger.error("transcription job %s failed unexpectedly (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        return await _finish_failed(db, job_id, recording_id, "internal")

    try:
        return await _finish_complete(db, job_id, recording_id, parts, provider)
    except Exception as exc:  # noqa: BLE001
        logger.error("transcription job %s could not store the transcript (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
        return await _finish_failed(db, job_id, recording_id, "internal")


def _parts_of(recording: SourceRecording) -> list[_Part]:
    return [
        _Part(
            index=int(p["index"]),
            start_seconds=float(p["start_seconds"]),
            duration_seconds=float(p["duration_seconds"]),
            byte_size=int(p["byte_size"]),
            content_type=str(p["content_type"]),
            object_path=str(p["object_path"]),
            key=part_key(p),
        )
        for p in sorted(recording.audio_parts or [], key=lambda x: x["index"])
    ]


async def _run_parts(
    db: AsyncSession,
    job: Job,
    result: dict,
    recording_id: uuid.UUID,
    parts: list[_Part],
    provider: TranscriptionProvider,
    language: Optional[str],
    sleep: Callable[[float], Awaitable[Any]],
) -> None:
    rows = (
        await db.execute(select(SourceTranscriptPart).where(SourceTranscriptPart.recording_id == recording_id))
    ).scalars().all()
    by_index = {p.index: p for p in parts}
    done: set[int] = set()
    for row in rows:
        part = by_index.get(row.part_index)
        if part is not None and row.part_key == part.key:
            done.add(row.part_index)
        else:
            await db.delete(row)  # a result for audio that is no longer there
    todo = [p for p in parts if p.index not in done]
    progress = {**result, "parts_total": len(parts), "parts_done": len(done)}
    job.result = progress
    await db.commit()

    lock = asyncio.Lock()
    semaphore = asyncio.Semaphore(TRANSCRIPTION_CONCURRENCY)
    stop = asyncio.Event()

    async def one(part: _Part) -> None:
        async with semaphore:
            if stop.is_set():
                return
            try:
                transcript = await _transcribe_part(part, provider, language, sleep)
            except PartFailure:
                stop.set()  # do not start more parts; running ones finish and are kept
                raise
            async with lock:
                db.add(
                    SourceTranscriptPart(
                        recording_id=recording_id,
                        part_index=part.index,
                        part_key=part.key,
                        language=transcript.language,
                        duration_seconds=transcript.duration or part.duration_seconds,
                        words=encode_words(transcript.words),
                        segments=encode_segments(transcript.segments),
                        text=transcript.text,
                    )
                )
                progress["parts_done"] = progress["parts_done"] + 1
                job.result = dict(progress)
                try:
                    # Shielded: a run timeout never cancels a commit half way.
                    await asyncio.shield(db.commit())
                except Exception:
                    stop.set()
                    await db.rollback()
                    raise

    outcomes = await asyncio.gather(*(one(p) for p in todo), return_exceptions=True)
    failures = [o for o in outcomes if isinstance(o, BaseException)]
    if failures:
        first = next((f for f in failures if isinstance(f, PartFailure)), None)
        if first is not None:
            raise first
        raise failures[0]


async def _finish_complete(
    db: AsyncSession,
    job_id: uuid.UUID,
    recording_id: uuid.UUID,
    parts: list[_Part],
    provider: TranscriptionProvider,
) -> str:
    recording = await _load_recording(db, recording_id, for_update=True)
    job = await _load_job(db, job_id)
    if (
        recording is None
        or recording.status not in (S.transcribing.value, S.transcription_failed.value)
        or not await _owns_recording(db, recording_id, job_id)
    ):
        await db.rollback()
        return await _finish_failed(db, job_id, recording_id, "interrupted")
    rows = (
        await db.execute(
            select(SourceTranscriptPart)
            .where(SourceTranscriptPart.recording_id == recording_id)
            .order_by(SourceTranscriptPart.part_index)
        )
    ).scalars().all()
    by_index = {p.index: p for p in parts}
    part_words = []
    for row in rows:
        part = by_index.get(row.part_index)
        if part is None or row.part_key != part.key:
            continue
        part_words.append(
            PartWords(
                index=part.index,
                start_seconds=part.start_seconds,
                duration_seconds=part.duration_seconds,
                words=decode_words(row.words),
                segments=decode_segments(row.segments),
                text=row.text,
                language=row.language,
            )
        )
    if len(part_words) != len(parts):
        await db.rollback()
        return await _finish_failed(db, job_id, recording_id, "interrupted")

    merged = merge_parts(part_words, recording.duration_seconds)
    await db.execute(delete(SourceTranscript).where(SourceTranscript.recording_id == recording_id))
    db.add(
        SourceTranscript(
            recording_id=recording_id,
            client_id=recording.client_id,
            provider=provider.name,
            model=provider.model,
            language=merged.language,
            duration_seconds=recording.duration_seconds,
            word_count=len(merged.words),
            words=encode_words(merged.words),
            segments=encode_segments(merged.segments),
            text=merged.text,
        )
    )
    await db.execute(delete(SourceTranscriptPart).where(SourceTranscriptPart.recording_id == recording_id))
    seconds = min(recording.duration_seconds, sum(p.duration_seconds for p in parts))
    await record_transcription_usage(
        db,
        user_id=(job.user_id if job is not None and job.user_id else recording.user_id),
        client_id=recording.client_id,
        seconds=seconds,
    )
    if recording.status == S.transcription_failed.value:
        # The sweep failed it while the last part was finishing: the work is done, keep it.
        transition(recording, S.transcribing.value)
    transition(recording, S.transcribed.value)
    if job is not None:
        job.status = "complete"
        job.completed_at = utcnow()
        job.error_details = None
        job.result = {
            **(job.result or {}),
            "parts_done": len(parts),
            "word_count": len(merged.words),
            "language": merged.language,
            "transcribed_seconds": seconds,
            "failure_code": None,
        }
    await db.commit()

    try:
        await release_recording_audio(recording, reason="transcribed")
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - the sweep deletes leftovers on transcribed rows
        await db.rollback()
        logger.warning("transcribed audio release failed recording=%s (%s)", recording_id, type(exc).__name__)
    logger.info("transcription complete recording=%s words=%d", recording_id, len(merged.words))
    return "complete"


async def _finish_failed(db: AsyncSession, job_id: uuid.UUID, recording_id: uuid.UUID, code: str) -> str:
    try:
        await db.rollback()
        recording = await _load_recording(db, recording_id, for_update=True)
        job = await _load_job(db, job_id)
        await fail_run(db, recording, job, code)
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.error("transcription job %s could not record its failure (%s)", job_id, type(exc).__name__)
        sentry_sdk.capture_exception(exc)
    logger.warning("transcription failed recording=%s code=%s", recording_id, code)
    return "failed"
