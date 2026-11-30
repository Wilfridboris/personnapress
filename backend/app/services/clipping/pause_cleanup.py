"""Pause cleanup: keep-segments from word timings (Epic 31, Story 31.6).

A clip's ``keep_segments`` is ``[[start, end], ...]`` in source seconds, ordered,
non-overlapping and inside the trim range; null means continuous (cleanup off).
``pause_threshold`` is the gap in seconds the user chose; it is non-null exactly
when cleanup is on. The frontend never re-derives anything from words: it builds
its timeline from the stored segments with ``buildClipTimeline`` (CA-3), and
``shared/fixtures/clipping/pause_cleanup_cases.json`` proves both sides agree.

Algorithm (:func:`compute_keep_segments`, all arithmetic in whole microseconds,
rounded half up like the frontend's ``roundTime``):

1. Words overlapping the range, sorted by start and clamped to the range.
2. Effective word end = min(end, start + ``PAUSE_MAX_WORD_SECONDS``, next
   start), never below the start: Whisper stretches word ends into pauses.
3. Gaps: before the first word (leading), between words (next start minus
   effective end; overlapping or equal times give no gap), after the last word
   (trailing). A gap is cut when it is longer than the threshold and the part
   removed, after keeping ``PAUSE_PADDING_SECONDS`` next to speech, is at least
   ``PAUSE_MIN_CUT_SECONDS``. Edge gaps keep padding on the speech side only.
4. Segment bounds are word edges plus or minus padding, so a cut never falls
   inside a word as timed (start to effective end). Trade-off: a word really
   held longer than ``PAUSE_MAX_WORD_SECONDS`` before a long pause loses its
   tail; that is rarer than Whisper's stretched ends, which the cap fixes.
   Kept time below ``CLIP_MIN_SECONDS`` is refused.

Trim changes (Story 31.5, not built yet): after setting the new
``start_seconds`` and ``end_seconds``, the trim route must call :func:`recompute_pause_cleanup_for_trim`.
With cleanup on it recomputes the segments for the new range with the same
threshold (and raises :class:`PauseCleanupError` when that range has no words or
would be too short, so the trim is refused with a plain message); with cleanup
off it leaves ``keep_segments`` null.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import Clip, utcnow
from app.db.repositories.source_transcripts import load_transcript
from app.services.clipping.clip_time import US, effective_duration_seconds, round_time, to_micros
from app.services.clipping_limits import (
    CLIP_MIN_SECONDS,
    PAUSE_THRESHOLD_DEFAULT_SECONDS,
    PAUSE_MAX_WORD_SECONDS,
    PAUSE_MIN_CUT_SECONDS,
    PAUSE_PADDING_SECONDS,
    PAUSE_THRESHOLD_MAX_SECONDS,
    PAUSE_THRESHOLD_MIN_SECONDS,
)
from app.services.transcription.store import StoredTranscript

#: Export states that mean an export exists (an edit makes it stale).
_EXPORT_EXISTS_STATES = frozenset({"exporting", "exported"})

MESSAGES = {
    "no_words": "This clip has no transcribed words, so there are no pauses to remove.",
    "too_short": (
        f"Removing pauses would make this clip shorter than {CLIP_MIN_SECONDS:g} seconds. "
        "Choose a longer pause length or a longer clip."
    ),
    "invalid_threshold": (
        f"Choose a pause length from {PAUSE_THRESHOLD_MIN_SECONDS:g} to {PAUSE_THRESHOLD_MAX_SECONDS:g} seconds."
    ),
    "invalid_range": "This clip's start and end are not valid.",
}


class PauseCleanupError(Exception):
    """Cleanup cannot be applied; ``message`` is plain and safe to show."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.message = MESSAGES[code]
        super().__init__(self.message)


@dataclass(frozen=True)
class PauseCleanupResult:
    #: Segments in source seconds, or None when nothing could be computed (``reason`` says why).
    keep_segments: Optional[list[list[float]]]
    kept_seconds: float
    removed_seconds: float
    reason: Optional[str] = None




def _check_threshold(threshold: float) -> int:
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
        raise PauseCleanupError("invalid_threshold")
    t = to_micros(threshold)
    if t < to_micros(PAUSE_THRESHOLD_MIN_SECONDS) or t > to_micros(PAUSE_THRESHOLD_MAX_SECONDS):
        raise PauseCleanupError("invalid_threshold")
    return t


def compute_keep_segments(
    clip_start: float,
    clip_end: float,
    starts: Sequence[float],
    ends: Sequence[float],
    threshold: float,
) -> PauseCleanupResult:
    """Keep-segments for ``[clip_start, clip_end]`` from word times (pure).

    ``starts``/``ends`` may hold words outside the range (they are ignored).
    Returns ``keep_segments=None`` with ``reason="no_words"`` when no word
    overlaps the range; raises :class:`PauseCleanupError` (``too_short``,
    ``invalid_threshold``, ``invalid_range``) otherwise.
    """
    for v in (clip_start, clip_end):
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            raise PauseCleanupError("invalid_range")
    cs, ce = to_micros(clip_start), to_micros(clip_end)
    if cs < 0 or ce <= cs:
        raise PauseCleanupError("invalid_range")
    thr = _check_threshold(threshold)
    pad = to_micros(PAUSE_PADDING_SECONDS)
    min_cut = to_micros(PAUSE_MIN_CUT_SECONDS)
    max_word = to_micros(PAUSE_MAX_WORD_SECONDS)
    trim_len = ce - cs

    words: list[tuple[int, int]] = []
    for s, e in zip(starts, ends):
        if not (math.isfinite(s) and math.isfinite(e)):
            continue
        ws, we = to_micros(s), to_micros(max(s, e))
        # Overlap with the range; a zero-length word inside it counts.
        if we < cs or ws > ce or (we == cs and ws < cs) or (ws == ce and we > ce):
            continue
        words.append((max(ws, cs), min(we, ce)))
    if not words:
        return PauseCleanupResult(None, trim_len / US, 0.0, reason="no_words")
    words.sort()

    eff: list[tuple[int, int]] = []
    for i, (ws, we) in enumerate(words):
        end = min(we, ws + max_word)
        if i + 1 < len(words):
            end = min(end, words[i + 1][0])
        eff.append((ws, max(ws, end)))

    # Leading silence: trimmed to padding before the first word.
    first_start = eff[0][0]
    seg_start = cs
    lead = first_start - cs
    if lead > thr and lead - pad >= min_cut:
        seg_start = first_start - pad

    segments: list[tuple[int, int]] = []
    cursor_end = eff[0][1]  # furthest effective end of speech so far
    for i in range(1, len(eff)):
        ws, we = eff[i]
        gap = ws - cursor_end
        if gap > thr and gap - 2 * pad >= min_cut:
            segments.append((seg_start, cursor_end + pad))
            seg_start = ws - pad
        cursor_end = max(cursor_end, we)

    # Trailing silence: trimmed to padding after the last word.
    seg_end = ce
    trail = ce - cursor_end
    if trail > thr and trail - pad >= min_cut:
        seg_end = cursor_end + pad
    segments.append((seg_start, seg_end))

    kept = sum(e - s for s, e in segments)
    if kept < to_micros(CLIP_MIN_SECONDS):
        raise PauseCleanupError("too_short")
    return PauseCleanupResult(
        keep_segments=[[s / US, e / US] for s, e in segments],
        kept_seconds=kept / US,
        removed_seconds=(trim_len - kept) / US,
    )




def export_exists(clip: Clip) -> bool:
    return clip.export_state in _EXPORT_EXISTS_STATES or clip.video_media_item_id is not None


def _store(clip: Clip, keep_segments: Optional[list[list[float]]], threshold: Optional[float]) -> bool:
    """Write the cleanup fields; True when anything changed (then an export goes stale)."""
    changed = clip.keep_segments != keep_segments or clip.pause_threshold != threshold
    if changed:
        clip.keep_segments = keep_segments
        clip.pause_threshold = threshold
        if export_exists(clip):
            clip.export_stale = True
        clip.updated_at = utcnow()
    return changed


async def _transcript(
    db: AsyncSession, clip: Clip, transcript: Optional[StoredTranscript]
) -> Optional[StoredTranscript]:
    if transcript is not None:
        return transcript
    return await load_transcript(db, clip.client_id, clip.recording_id)


def _compute_for_clip(clip: Clip, transcript: Optional[StoredTranscript], threshold: float) -> list[list[float]]:
    _check_threshold(threshold)
    start, end = clip.start_seconds, clip.end_seconds
    if not (math.isfinite(start) and math.isfinite(end)) or to_micros(end) <= to_micros(start):
        raise PauseCleanupError("invalid_range")
    if transcript is None or len(transcript) == 0:
        raise PauseCleanupError("no_words")
    lo, hi = transcript.word_range(start, end)
    # word_range is half-open; the pure function also counts a zero-length word at the end.
    while hi < len(transcript) and transcript.starts[hi] <= end:
        hi += 1
    result = compute_keep_segments(
        clip.start_seconds, clip.end_seconds, transcript.starts[lo:hi], transcript.ends[lo:hi], threshold
    )
    if result.keep_segments is None:
        raise PauseCleanupError(result.reason or "no_words")
    return result.keep_segments


async def enable_pause_cleanup(
    db: AsyncSession, clip: Clip, threshold: float, *, transcript: Optional[StoredTranscript] = None
) -> bool:
    """Turn cleanup on (or change its threshold). Caller locks the clip and commits.

    Raises :class:`PauseCleanupError` and leaves the clip unchanged when it cannot apply.
    """
    segments = _compute_for_clip(clip, await _transcript(db, clip, transcript), threshold)
    return _store(clip, segments, round_time(threshold))


def disable_pause_cleanup(clip: Clip) -> bool:
    """Turn cleanup off: the clip returns to its continuous range."""
    return _store(clip, None, None)


async def recompute_pause_cleanup_for_trim(
    db: AsyncSession, clip: Clip, *, transcript: Optional[StoredTranscript] = None
) -> bool:
    """Call after a trim change (Story 31.5) with the new start and end already set.

    Cleanup on: recomputed for the new range with the same threshold; raises
    :class:`PauseCleanupError` (``no_words``, ``too_short``) so the trim route can
    refuse with a plain message and roll back. Cleanup off: ``keep_segments``
    stays null. Returns True when the cleanup fields changed.
    """
    if clip.pause_threshold is None:
        return _store(clip, None, None)
    threshold = clip.pause_threshold
    if not math.isfinite(threshold):
        threshold = PAUSE_THRESHOLD_DEFAULT_SECONDS
    # A threshold stored under older bounds is brought inside the current ones.
    threshold = round_time(min(max(threshold, PAUSE_THRESHOLD_MIN_SECONDS), PAUSE_THRESHOLD_MAX_SECONDS))
    segments = _compute_for_clip(clip, await _transcript(db, clip, transcript), threshold)
    return _store(clip, segments, threshold)
