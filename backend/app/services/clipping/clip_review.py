"""Clip review rules (Story 31.5): status changes, trim snapping and bounds, text edits.

Pure functions; the routes in ``app/routers/clips.py`` lock the clip, call
these, then commit.

Status machine (``clips.status``)::

    accept   suggested -> accepted, accepted -> accepted (no change)
             discarded -> refused (restore first)
    discard  suggested | accepted -> discarded, discarded -> discarded (no change)
    restore  discarded -> accepted; any other status is returned unchanged

Restore keeps the clip (accepted): restoring is a choice to keep it, and a
clip put back to ``suggested`` would be deleted by the next suggestion run,
losing any trim or title made before it was discarded.

Editing a ``suggested`` clip (trim, title, hook) accepts it: a later "Find
clips again" run replaces only untouched suggestions (31.4), so the user's
work is never deleted. A discarded clip is read-only until restored.

Overlap: accepted and manual clips may overlap each other and suggestions (a
user can cut two versions of one moment). 31.4's rule is unchanged: a new
suggestion run never overlaps accepted, discarded or manual clips.
"""
from __future__ import annotations

import math
from typing import Optional

from app.db.repositories.models import Clip, ClipStatus, utcnow
from app.services.clipping.clip_time import round_time, to_micros
from app.services.clipping.pause_cleanup import export_exists
from app.services.clipping.suggestion_validation import HOOK_MAX_CHARS, TITLE_MAX_CHARS, sanitize_text
from app.services.clipping_limits import CLIP_MAX_SECONDS, CLIP_MIN_SECONDS
from app.services.transcription.store import StoredTranscript

#: Words used for the title of a manual clip that has none.
FALLBACK_TITLE_WORDS = 8

REVIEW_MESSAGES = {
    "RANGE_NO_WORDS": "There are no spoken words in this range. Choose a range with speech.",
    "CLIP_TOO_SHORT": f"A clip must be at least {int(CLIP_MIN_SECONDS)} seconds long.",
    "CLIP_TOO_LONG": f"A clip can be at most {int(CLIP_MAX_SECONDS)} seconds long.",
    "INVALID_RANGE": "The start must come before the end, inside the recording.",
    "TITLE_REQUIRED": "Give the clip a title.",
    "TRANSCRIPT_NOT_READY": "This recording needs a transcript before clips can be changed.",
    "CLIP_LIMIT": "This recording has the most clips allowed. Discarded clips still count.",
}


class ClipReviewError(Exception):
    """A refused review change, with a code and a plain message safe to show."""

    def __init__(self, code: str, message: Optional[str] = None) -> None:
        self.code = code
        self.message = message or REVIEW_MESSAGES.get(code, "This change could not be saved.")
        super().__init__(code)


def _touch(clip: Clip) -> None:
    clip.updated_at = utcnow()


def accept_clip(clip: Clip) -> bool:
    """Accept a suggested clip. Returns True when the status changed."""
    if clip.status == ClipStatus.discarded.value:
        raise ClipReviewError("CLIP_DISCARDED", "This clip was discarded. Restore it before accepting it.")
    if clip.status == ClipStatus.accepted.value:
        return False
    clip.status = ClipStatus.accepted.value
    _touch(clip)
    return True


def discard_clip(clip: Clip) -> bool:
    if clip.status == ClipStatus.discarded.value:
        return False
    clip.status = ClipStatus.discarded.value
    _touch(clip)
    return True


def restore_clip(clip: Clip) -> bool:
    """Bring a discarded clip back as accepted (kept), whatever its origin."""
    if clip.status != ClipStatus.discarded.value:
        return False
    clip.status = ClipStatus.accepted.value
    _touch(clip)
    return True


def _accept_on_edit(clip: Clip) -> None:
    if clip.status == ClipStatus.suggested.value:
        clip.status = ClipStatus.accepted.value


def snap_and_bound(transcript: Optional[StoredTranscript], start: float, end: float) -> tuple[float, float]:
    """Snap a requested source range to whole words and enforce the clip length bounds.

    Same snapping as 31.4 suggestions (``snap_range``: start of the first word
    overlapping the range, end of the last). The bounds apply after snapping.
    """
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or to_micros(end) <= to_micros(start):
        raise ClipReviewError("INVALID_RANGE")
    if transcript is None or len(transcript) == 0:
        raise ClipReviewError("RANGE_NO_WORDS")
    snapped = transcript.snap_range(start, end)
    if snapped is None:
        raise ClipReviewError("RANGE_NO_WORDS")
    s, e = round_time(snapped[0]), round_time(snapped[1])
    length = to_micros(e) - to_micros(s)
    if length < to_micros(CLIP_MIN_SECONDS):
        raise ClipReviewError("CLIP_TOO_SHORT")
    if length > to_micros(CLIP_MAX_SECONDS):
        raise ClipReviewError("CLIP_TOO_LONG")
    return s, e


def range_for_words(transcript: Optional[StoredTranscript], first_word: int, last_word: int) -> tuple[float, float]:
    """Source range of a word index range (inclusive), checked against the transcript."""
    if transcript is None or len(transcript) == 0:
        raise ClipReviewError("RANGE_NO_WORDS")
    if first_word < 0 or last_word < first_word or last_word >= len(transcript):
        raise ClipReviewError("INVALID_RANGE")
    return transcript.starts[first_word], transcript.ends[last_word]


def set_range(clip: Clip, start: float, end: float) -> bool:
    """Write a snapped range. Returns True when it changed (then an export goes stale)."""
    if to_micros(clip.start_seconds) == to_micros(start) and to_micros(clip.end_seconds) == to_micros(end):
        return False
    clip.start_seconds = start
    clip.end_seconds = end
    _accept_on_edit(clip)
    if export_exists(clip):
        clip.export_stale = True
    _touch(clip)
    return True


def clean_title(value: Optional[str]) -> str:
    title = sanitize_text(value, TITLE_MAX_CHARS)
    if not title:
        raise ClipReviewError("TITLE_REQUIRED")
    return title


def clean_hook(value: Optional[str]) -> Optional[str]:
    return sanitize_text(value, HOOK_MAX_CHARS) or None


def set_text(clip: Clip, *, title: Optional[str] = None, hook: Optional[str] = None, hook_set: bool = False) -> bool:
    """Update title and/or hook (already cleaned). Text is not in the video, so an export stays fresh."""
    changed = False
    if title is not None and title != clip.title:
        clip.title = title
        changed = True
    if hook_set and hook != clip.hook:
        clip.hook = hook
        changed = True
    if changed:
        _accept_on_edit(clip)
        _touch(clip)
    return changed


def manual_title(value: Optional[str], transcript: StoredTranscript, start: float, end: float) -> str:
    """The given title cleaned, or the clip's first words when nothing is left after cleaning."""
    return sanitize_text(value, TITLE_MAX_CHARS) or first_words_title(transcript, start, end)


def first_words_title(transcript: StoredTranscript, start: float, end: float) -> str:
    """A title from the clip's first words (as 31.4 does for an empty suggested title)."""
    words = [w.text for w in transcript.words_between(start, end)[:FALLBACK_TITLE_WORDS]]
    return sanitize_text(" ".join(words), TITLE_MAX_CHARS) or "Untitled clip"
