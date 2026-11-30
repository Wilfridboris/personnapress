"""Hourly sweep for source recording audio (Epic 31, Story 31.2).

Keeps the clipping state machine honest (CNFR-1) and audio short-lived:

1. Uploads still ``created`` or ``audio_uploading`` after
   ``STALE_UPLOAD_HOURS`` are failed (``upload_timed_out``) and any parts
   already stored are deleted.
2. Audio that is ``audio_ready`` but untranscribed after
   ``AUDIO_RETENTION_HOURS`` is deleted and the recording becomes
   ``audio_expired`` (re-selecting the file prepares the audio again).
   Story 31.3 deletes audio right after transcription through
   ``release_recording_audio(..., reason="transcribed")``.
3. ``failed`` rows that still list stored parts (a best-effort delete that
   did not run) are cleaned again.

Story 31.3 adds: a ``transcribing`` recording whose run has not finished
after ``TRANSCRIPTION_STALE_MINUTES`` (the worker died) becomes
``transcription_failed`` (``timed_out``) with its job failed, keeping its
audio for a retry; ``transcription_failed`` audio expires like
``audio_ready`` audio; leftover audio on ``transcribed`` rows is deleted.

Each phase handles at most ``BATCH_LIMIT`` rows per run. Every row is
re-selected with ``FOR UPDATE SKIP LOCKED`` (same predicate) in its own
transaction, so a row a request is changing right now is skipped, not
overwritten; one failing row is logged and the rest continue.
"""
import logging
from datetime import timedelta

import sentry_sdk
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import async_session_factory
from app.db.repositories.models import SourceRecording, SourceRecordingStatus, utcnow
from app.services.clipping_limits import (
    AUDIO_RETENTION_HOURS,
    STALE_UPLOAD_HOURS,
    TRANSCRIPTION_STALE_MINUTES,
)
from app.services.recordings import (
    IN_PROGRESS_STATUSES,
    RETAINED_AUDIO_STATUSES,
    release_recording_audio,
    hours_ago,
)

logger = logging.getLogger(__name__)
BATCH_LIMIT = 50

S = SourceRecordingStatus


async def recording_audio_sweep() -> None:
    """APScheduler entry point."""
    async with async_session_factory() as db:
        await sweep_recordings(db)


async def sweep_recordings(db: AsyncSession) -> dict[str, int]:
    """Run the three phases; returns how many rows each phase handled."""
    stale = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status.in_(sorted(IN_PROGRESS_STATUSES)),
            SourceRecording.updated_at <= hours_ago(STALE_UPLOAD_HOURS),
        ),
        "upload_timed_out",
    )
    stale_transcriptions = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status == S.transcribing.value,
            SourceRecording.updated_at <= utcnow() - timedelta(minutes=TRANSCRIPTION_STALE_MINUTES),
        ),
        "timed_out",
        action=_fail_stale_transcription,
    )
    expired = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status.in_(sorted(RETAINED_AUDIO_STATUSES)),
            SourceRecording.audio_ready_at <= hours_ago(AUDIO_RETENTION_HOURS),
        ),
        "expired",
    )
    leftovers = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status.in_([S.failed.value, S.audio_expired.value, S.transcribed.value]),
            func.jsonb_array_length(SourceRecording.audio_parts) > 0,
        ),
        "deleted",
    )
    counts = {
        "stale_uploads": stale,
        "stale_transcriptions": stale_transcriptions,
        "expired_audio": expired,
        "leftover_audio": leftovers,
    }
    if any(counts.values()):
        logger.info("recording audio sweep: %s", counts)
    return counts


async def _fail_stale_transcription(db: AsyncSession, recording: SourceRecording, reason: str) -> None:
    # Imported here: the transcription job imports this package's services.
    from app.services.transcription.job import fail_transcription, get_latest_transcription_job

    job = await get_latest_transcription_job(db, recording.id)
    await fail_transcription(db, recording, job, reason)


async def _release(db: AsyncSession, recording: SourceRecording, reason) -> None:
    await release_recording_audio(recording, reason=reason)


async def _sweep(db: AsyncSession, stmt, reason, *, action=_release) -> int:
    id_stmt = stmt.with_only_columns(SourceRecording.id).limit(BATCH_LIMIT)
    ids = [row[0] for row in (await db.execute(id_stmt)).all()]
    handled = 0
    for recording_id in ids:
        try:
            locked = await db.execute(
                stmt.where(SourceRecording.id == recording_id).with_for_update(skip_locked=True)
            )
            recording = locked.scalars().first()
            if recording is None:
                await db.rollback()
                continue  # Changed or locked meanwhile: the next run looks again.
            await action(db, recording, reason)
            await db.commit()
            handled += 1
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("recording sweep failed recording=%s reason=%s: %s", recording_id, reason, exc)
    return handled
