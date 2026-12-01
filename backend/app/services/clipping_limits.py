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
from dataclasses import dataclass, replace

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
    #: Transcribed seconds allowed per calendar month (UTC) across the
    #: user's Clients; None means no limit. Placeholder until Story 31.11.
    monthly_transcription_seconds: int | None = None
    #: Clip suggestion runs allowed per calendar month (UTC) across the
    #: user's Clients; None means no limit. Placeholder until Story 31.11.
    monthly_suggestion_runs: int | None = None
    #: The ``CLIPPING_PLAN_LIMITS`` key these limits came from (Story 31.11).
    plan_key: str = "default"
    #: Reserved for Stories 31.13 and 31.14 (None means not available).
    monthly_cloud_export_seconds: int | None = None
    monthly_cloud_mode_seconds: int | None = None
    cloud_mode_max_recording_seconds: int | None = None


DEFAULT_CLIPPING_LIMITS = ClippingLimits(
    max_recording_seconds=4 * 60 * 60,
    max_audio_part_bytes=20_000_000,
    max_audio_parts=64,
    max_audio_part_seconds=900,
    monthly_transcription_seconds=20 * 60 * 60,
    monthly_suggestion_runs=100,
)

# ── Clip suggestions (Story 31.4) ────────────────────────────────────────────

#: Clip duration bounds in seconds, after snapping to word boundaries.
CLIP_MIN_SECONDS = 15.0
CLIP_MAX_SECONDS = 90.0
#: Input budget per window, in estimated tokens (about 4 characters each).
#: Far below every supported model's context window, which leaves a safe
#: margin for the instructions, the Brand Voice note, and the reply.
SUGGESTION_WINDOW_TOKENS = 12_000
#: Consecutive windows share this many seconds of transcript (the longest
#: clip), so a moment that crosses a window edge is whole in one window.
SUGGESTION_WINDOW_OVERLAP_SECONDS = CLIP_MAX_SECONDS
#: More windows than this fails the run (a 4 hour recording needs about 6).
SUGGESTION_MAX_WINDOWS = 24
#: Windows sent to the LLM at once.
SUGGESTION_CONCURRENCY = 3
#: Candidates asked for (and kept) per window, and kept per run overall.
SUGGESTION_MAX_PER_WINDOW = 8
SUGGESTION_MAX_CANDIDATES = 20
#: Output token budget for one window's reply.
SUGGESTION_MAX_OUTPUT_TOKENS = 4096
#: Two clips that share more than this many seconds are duplicates (the
#: higher score is kept).
CLIP_OVERLAP_TOLERANCE_SECONDS = 1.0
#: The end is extended to the end of the sentence (or segment) when that is
#: at most this many seconds further and the clip stays within bounds.
CLIP_SENTENCE_EXTEND_SECONDS = 4.0
#: Hard bound on one suggestion run; finished windows are kept for a retry.
SUGGESTION_JOB_TIMEOUT_SECONDS = 10 * 60
#: A run not finished this long after it was created is failed by the next
#: status read or start (the worker died). Above the run timeout.
SUGGESTION_STALE_MINUTES = 20
#: A pending run that never started (process restart) is replaced after this.
SUGGESTION_LOST_PENDING_MINUTES = 5
#: Clips one recording may hold (suggested plus manual).
MAX_CLIPS_PER_RECORDING = 200

# ── Pause cleanup (Story 31.6) ───────────────────────────────────────────────
# Mirrored in ``frontend/lib/clipping/clipsApi.ts`` (PAUSE_THRESHOLD_*) and in
# ``shared/fixtures/clipping/pause_cleanup_cases.json``; tests on both sides
# compare against the fixture.

#: Silences longer than the threshold (seconds) are removed; the user picks it.
PAUSE_THRESHOLD_DEFAULT_SECONDS = 0.6
PAUSE_THRESHOLD_MIN_SECONDS = 0.2
PAUSE_THRESHOLD_MAX_SECONDS = 3.0
#: Slider step in the control. The server accepts any value inside the bounds
#: (rounded to whole microseconds); the step is a UI choice kept here so the
#: mirror check covers it.
PAUSE_THRESHOLD_STEP_SECONDS = 0.1
#: Silence kept next to speech on each side of a cut, so words never clip.
PAUSE_PADDING_SECONDS = 0.08
#: Longest plausible spoken word. Whisper often stretches a word's end into
#: the pause after it; the end used for cutting is capped at start + this.
PAUSE_MAX_WORD_SECONDS = 1.2
#: A removed piece shorter than this is not cut (the segments around it stay
#: one segment), so a cut always removes something noticeable.
PAUSE_MIN_CUT_SECONDS = 0.04

# ── Transcription job (Story 31.3) ───────────────────────────────────────────

#: Parts sent to the provider at once. The API host only streams bytes (no
#: audio processing); three keeps memory under 3 x 20 MB and stays far below
#: whisper-1's rate limits.
TRANSCRIPTION_CONCURRENCY = 3
#: Attempts per part (the first try plus retries) for retryable failures.
TRANSCRIPTION_MAX_ATTEMPTS = 4
#: Backoff before retry n (1-based): base * 2 ** (n - 1), capped, plus up to
#: 25 percent jitter; a provider Retry-After is honoured up to the cap.
TRANSCRIPTION_BACKOFF_BASE_SECONDS = 2.0
TRANSCRIPTION_BACKOFF_CAP_SECONDS = 30.0
#: Hard bound on one job run; finished parts are kept for the retry.
TRANSCRIPTION_JOB_TIMEOUT_SECONDS = 45 * 60
#: A transcribing recording whose job has not finished this long after it
#: started is failed by the sweep or the next status read (the worker died).
#: Kept well above the run timeout so a live run is never reaped.
TRANSCRIPTION_STALE_MINUTES = 60
#: A job still ``pending`` this long after it was created never started
#: (the process restarted before the BackgroundTask ran): a start replaces it.
TRANSCRIPTION_LOST_PENDING_MINUTES = 5

#: Uploads that have not finished after this many hours are failed by the
#: sweep (signed upload URLs are valid for 2 hours).
STALE_UPLOAD_HOURS = 6

#: Uploaded audio that has not been transcribed is deleted after this many
#: hours. Story 31.3 deletes audio as soon as transcription completes.
AUDIO_RETENTION_HOURS = 72

#: Recordings one Client may hold (a guard against unbounded growth).
MAX_RECORDINGS_PER_CLIENT = 500

assert DEFAULT_CLIPPING_LIMITS.max_audio_part_bytes < OPENAI_TRANSCRIPTION_FILE_LIMIT_BYTES


def _minutes(value: int | None) -> int | None:
    return None if value is None else int(value) * 60


def clipping_limits_for_tier(plan_key: str) -> ClippingLimits:
    """The limits for one ``CLIPPING_PLAN_LIMITS`` key (pure; unknown keys fail closed)."""
    from app.core.constants import CLIPPING_PLAN_LIMITS

    if plan_key not in CLIPPING_PLAN_LIMITS:
        plan_key = "unverified"
    plan = CLIPPING_PLAN_LIMITS[plan_key]
    # None means "no plan cap": the technical cap of the audio pipeline applies.
    cap = DEFAULT_CLIPPING_LIMITS.max_recording_seconds
    minutes = plan["max_recording_minutes"]
    max_recording = cap if minutes is None else min(int(minutes) * 60, cap)
    return replace(
        DEFAULT_CLIPPING_LIMITS,
        max_recording_seconds=max_recording,
        monthly_transcription_seconds=_minutes(plan["transcription_minutes"]),
        monthly_suggestion_runs=plan["suggestion_runs"],
        plan_key=plan_key,
        monthly_cloud_export_seconds=_minutes(plan.get("cloud_export_minutes")),
        monthly_cloud_mode_seconds=_minutes(plan.get("cloud_mode_minutes")),
        cloud_mode_max_recording_seconds=_minutes(plan.get("cloud_mode_max_recording_minutes")),
    )


async def get_clipping_limits(db: AsyncSession, user_id: uuid.UUID) -> ClippingLimits:
    """Return the clipping limits for ``user_id``'s plan (Story 31.11).

    The tier comes from :func:`app.services.subscription_service.get_clipping_tier`
    (read live, so a plan change applies at once); a failed lookup gives the
    ``unverified`` tier, which allows no new metered work.
    """
    from app.services.subscription_service import get_clipping_tier

    return clipping_limits_for_tier(await get_clipping_tier(db, user_id))
