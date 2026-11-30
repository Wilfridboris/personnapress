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

Each phase handles at most ``BATCH_LIMIT`` rows per run. Every row is
re-selected with ``FOR UPDATE SKIP LOCKED`` (same predicate) in its own
transaction, so a row a request is changing right now is skipped, not
overwritten; one failing row is logged and the rest continue.
"""
import logging

import sentry_sdk
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.connection import async_session_factory
from app.db.repositories.models import SourceRecording, SourceRecordingStatus
from app.services.clipping_limits import AUDIO_RETENTION_HOURS, STALE_UPLOAD_HOURS
from app.services.recordings import IN_PROGRESS_STATUSES, release_recording_audio, hours_ago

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
    expired = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status == S.audio_ready.value,
            SourceRecording.audio_ready_at <= hours_ago(AUDIO_RETENTION_HOURS),
        ),
        "expired",
    )
    leftovers = await _sweep(
        db,
        select(SourceRecording).where(
            SourceRecording.status.in_([S.failed.value, S.audio_expired.value]),
            func.jsonb_array_length(SourceRecording.audio_parts) > 0,
        ),
        "deleted",
    )
    counts = {"stale_uploads": stale, "expired_audio": expired, "leftover_audio": leftovers}
    if any(counts.values()):
        logger.info("recording audio sweep: %s", counts)
    return counts


async def _sweep(db: AsyncSession, stmt, reason) -> int:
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
            await release_recording_audio(recording, reason=reason)
            await db.commit()
            handled += 1
        except Exception as exc:
            await db.rollback()
            sentry_sdk.capture_exception(exc)
            logger.error("recording sweep failed recording=%s reason=%s: %s", recording_id, reason, exc)
    return handled
