"""Limits for the Video Clipping Studio (Epic 31, Story 31.2).

Every server-side clipping limit comes from this one module. Story 31.11 makes
the recording duration (and monthly transcription minutes) depend on the
subscription tier: it replaces the body of :func:`get_clipping_limits`, which
every route already calls, so no route changes.

Audio part sizing (verified 2026-11-30 against OpenAI's official docs): the
speech-to-text guide says "Files can be up to 25 MB" and the create
transcription reference accepts flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav, or
webm. ``whisper-1`` word timestamps need ``response_format=verbose_json`` with
``timestamp_granularities[]=word``. Parts are capped well below that limit
(``max_audio_part_bytes``) so container overhead or a provider rounding of
"MB" never pushes a part over.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

#: OpenAI's documented per-file transcription upload limit (25 MB, decimal).
OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES = 25_000_000

#: Audio formats the browser may upload, by id, with their content type and
#: file extension. Both are accepted by OpenAI transcription.
AUDIO_FORMATS: dict[str, tuple[str, str]] = {
    "opus-webm": ("audio/webm", "webm"),
    "wav-pcm16": ("audio/wav", "wav"),
}

#: The only sample rate the browser extracts at (16 kHz mono speech).
AUDIO_SAMPLE_RATE = 16_000


@dataclass(frozen=True)
class ClippingLimits:
    """Server-enforced limits for one user."""

    #: Longest recording that may be opened, in seconds.
    max_recording_seconds: int
    #: Largest single audio part, in bytes (below the provider limit).
    max_audio_part_bytes: int
    #: Most audio parts one recording may have.
    max_audio_parts: int
    #: Longest single audio part, in seconds.
    max_audio_part_seconds: int


DEFAULT_CLIPPING_LIMITS = ClippingLimits(
    max_recording_seconds=4 * 60 * 60,
    max_audio_part_bytes=20_000_000,
    max_audio_parts=64,
    max_audio_part_seconds=900,
)

#: Uploads that have not finished after this many hours are failed by the
#: sweep (signed upload URLs are valid for 2 hours).
STALE_UPLOAD_HOURS = 6

#: Uploaded audio that has not been transcribed is deleted after this many
#: hours. Story 31.3 deletes audio as soon as transcription completes.
AUDIO_RETENTION_HOURS = 72

#: Recordings one Client may hold (a guard against unbounded growth).
MAX_RECORDINGS_PER_CLIENT = 500

assert DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes < OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES


async def get_clipping_limits(db: AsyncSession, user_id: uuid.UUID) -> ClippingLimits:
    """Return the clipping limits for ``user_id``.

    Plan-aware limits are Story 31.11; until then every user gets the default.
    ``db`` is accepted now so 31.11 can read the subscription without changing
    any caller.
    """
    del db, user_id
    return DEFAULT_CLIPPING_LIMITS
