"""Source recording state machine and audio storage (Epic 31, Story 31.2).

State machine (``SourceRecording.status``)::

    created ──upload-targets──> audio_uploading ──complete──> audio_ready
       │                             │                            │
       └────── abandon / sweep ──────┴──> failed                  └─ retention sweep ─> audio_expired
    failed, audio_expired, created ──upload-targets──> audio_uploading (retry)

    audio_ready ──start──> transcribing ──> transcribed (audio deleted)
                                  └────────> transcription_failed ──retry──> transcribing
    transcription_failed ── retention sweep ──> audio_expired
    transcribing past TRANSCRIPTION_STALE_MINUTES ── sweep ──> transcription_failed

A row is never left in ``created`` or ``audio_uploading``: the cleanup sweep
fails uploads that have not finished after ``STALE_UPLOAD_HOURS``. Audio
parts live in the private ``recording-audio`` bucket under
``{client_id}/{recording_id}/part-NNN.<ext>``; the server chooses every path.

Story 31.3 calls :func:`release_recording_audio` with ``reason="transcribed"``
once the transcript is stored, which deletes the audio and keeps the status
it sets itself.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from app.db.repositories.models import SourceRecording, SourceRecordingStatus, utcnow
from app.integrations import supabase_storage

logger = logging.getLogger(__name__)

RECORDING_AUDIO_BUCKET = "recording-audio"

S = SourceRecordingStatus

#: Allowed transitions; anything else raises InvalidTransitionError (the router answers 409).
TRANSITIONS: dict[str, frozenset[str]] = {
    S.created.value: frozenset({S.audio_uploading.value, S.failed.value}),
    S.audio_uploading.value: frozenset({S.audio_uploading.value, S.audio_ready.value, S.failed.value}),
    S.audio_ready.value: frozenset({S.audio_expired.value, S.transcribing.value}),
    S.audio_expired.value: frozenset({S.audio_uploading.value}),
    S.failed.value: frozenset({S.audio_uploading.value}),
    # Story 31.3: transcription. A failed transcription keeps its audio so a
    # retry needs no re-upload, until the retention sweep expires it.
    S.transcribing.value: frozenset({S.transcribed.value, S.transcription_failed.value}),
    S.transcription_failed.value: frozenset(
        {S.transcribing.value, S.audio_expired.value, S.audio_uploading.value}
    ),
    S.transcribed.value: frozenset(),
}

#: Statuses from which a transcription may start (or be retried).
TRANSCRIBABLE_STATUSES = frozenset({S.audio_ready.value, S.transcription_failed.value})

#: Statuses whose untranscribed audio the retention sweep expires.
RETAINED_AUDIO_STATUSES = frozenset({S.audio_ready.value, S.transcription_failed.value})

#: Statuses in which an upload is in progress (swept when stale).
IN_PROGRESS_STATUSES = frozenset({S.created.value, S.audio_uploading.value})

#: Statuses from which the browser may (re)start uploading audio.
UPLOADABLE_STATUSES = frozenset(
    {
        S.created.value,
        S.audio_uploading.value,
        S.failed.value,
        S.audio_expired.value,
        # A failed transcription whose audio is missing or unreadable is
        # prepared again (stored part results are keyed to the old upload).
        S.transcription_failed.value,
    }
)


class InvalidTransitionError(ValueError):
    pass


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def transition(recording: SourceRecording, target: str, *, reason: str | None = None) -> None:
    """Move ``recording`` to ``target`` or raise :class:`InvalidTransitionError`."""
    if not can_transition(recording.status, target):
        raise InvalidTransitionError(f"{recording.status} -> {target}")
    recording.status = target
    recording.failure_reason = (
        reason if target in (S.failed.value, S.transcription_failed.value) else None
    )
    if target == S.audio_ready.value:
        recording.audio_ready_at = utcnow()
    recording.updated_at = utcnow()


def audio_prefix(client_id: uuid.UUID, recording_id: uuid.UUID) -> str:
    return f"{client_id}/{recording_id}"


def part_object_path(client_id: uuid.UUID, recording_id: uuid.UUID, index: int, extension: str) -> str:
    return f"{audio_prefix(client_id, recording_id)}/part-{index:03d}.{extension}"


async def delete_audio_objects(client_id: uuid.UUID, recording_id: uuid.UUID) -> bool:
    """Delete every stored audio part of one recording (best effort, logged).

    Returns True when the prefix is empty afterwards (or storage is not
    configured, so nothing can be stored), False when objects may remain.
    """
    if not supabase_storage.storage_configured():
        return True
    prefix = audio_prefix(client_id, recording_id)
    try:
        await supabase_storage.delete_prefix(RECORDING_AUDIO_BUCKET, prefix)
        remaining = await supabase_storage.list_files(RECORDING_AUDIO_BUCKET, prefix)
    except Exception as exc:
        logger.warning("recording audio delete failed recording=%s: %s", recording_id, exc)
        return False
    left = [e for e in remaining if isinstance(e, dict) and e.get("id") is not None]
    if left:
        logger.warning("recording audio delete left %d objects recording=%s", len(left), recording_id)
    return not left


ReleaseReason = Literal["transcribed", "expired", "cancelled", "upload_timed_out", "deleted"]


async def release_recording_audio(recording: SourceRecording, *, reason: ReleaseReason) -> None:
    """Delete the recording's audio and update its bookkeeping (caller commits).

    ``expired`` moves ``audio_ready`` or ``transcription_failed`` to
    ``audio_expired``; ``cancelled`` and
    ``upload_timed_out`` move an unfinished upload to ``failed``;
    ``transcribed`` and ``deleted`` leave the status alone.
    """
    clean = await delete_audio_objects(recording.client_id, recording.id)
    had_parts = bool(recording.audio_parts)
    if clean:
        recording.audio_parts = []
    else:
        # Keep the bookkeeping, unconfirmed, so the cleanup sweep retries the
        # delete and nothing can be completed against missing objects.
        recording.audio_parts = [
            {**p, "confirmed_at": None} for p in recording.audio_parts or [] if isinstance(p, dict)
        ]
    if had_parts or recording.audio_ready_at:
        recording.audio_deleted_at = utcnow()
    if reason == "expired" and recording.status in RETAINED_AUDIO_STATUSES:
        transition(recording, S.audio_expired.value)
    elif reason in ("cancelled", "upload_timed_out") and recording.status in IN_PROGRESS_STATUSES:
        transition(recording, S.failed.value, reason=reason)
    recording.updated_at = utcnow()


def hours_ago(hours: int) -> datetime:
    """Naive UTC time ``hours`` ago (the columns store naive UTC)."""
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(tzinfo=None)
