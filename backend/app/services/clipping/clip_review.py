"""Clip review rules (Story 31.5): status changes, trim snapping and bounds, text edits.

Pure functions; the routes in ``app/routers/clips.py`` lock the clip, call
these, then commit.

Status machine (``clips.status``)::

    accept   suggested -> accepted, accepted -> accepted (no change)
             discarded -> refused (restore first)
    discard  suggested | accepted -> discarded, discarded -> discarded (no change)
    restore  discarded -> accepted (default); any other status is returned unchanged
             discarded -> suggested with ``to="suggested"`` (Undo, suggested clips only)

Restore keeps the clip (accepted): restoring is a choice to keep it, and a
clip put back to ``suggested`` would be deleted by the next suggestion run,
losing any trim or title made before it was discarded.

Undo (batch 14) is different: it returns a just-discarded clip to the status
it had before, so the frontend sends ``to`` with the previous status. Only a
discarded clip moves; Undo never demotes a clip that is not discarded. A later
Restore from the Discarded group still keeps the clip (accepted).

``to="suggested"`` is honoured only for an untouched suggestion
(``is_untouched_suggestion``); any other clip comes back accepted, because a
``suggested`` clip is deleted by the next "Find clips again" run and the
user's work would go with it. There is no column for "edited" (and no
migration in batch 14), so the signal is the row itself:

- ``updated_at == created_at``. A run writes both from one ``now``, and every
  user change stamps ``updated_at``: trim, title and hook (here), pause
  cleanup, crop, captions and making a Campaign. Discarding an untouched
  suggestion (and its Undo) deliberately leaves ``updated_at`` alone so the
  marker survives the round trip; every other status change still stamps it.
  Keep stamps it too, so a kept clip never reads as untouched.
- And, belt and braces for paths that might not stamp ``updated_at``: no
  pause cleanup (``keep_segments``, ``pause_threshold``), no ``crop``, no
  ``captions``, no export (``export_state``, ``export``,
  ``video_media_item_id``) and no ``campaign_id``.

A row that fails any check (including clips discarded before this change,
whose ``updated_at`` was stamped) restores as accepted: the safe default.

Editing a ``suggested`` clip (trim, title, hook) accepts it: a later "Find
clips again" run replaces only untouched suggestions (31.4), so the user's
work is never deleted. A discarded clip is read-only until restored.

Overlap: accepted and manual clips may overlap each other and suggestions (a
user can cut two versions of one moment). 31.4's rule is unchanged: a new
suggestion run never overlaps accepted, discarded or manual clips.
"""
from __future__ import annotations

import math
from typing import Literal, Optional

from app.db.repositories.models import Clip, ClipOrigin, ClipStatus, utcnow
from app.services.clipping.clip_time import round_time, to_micros
from app.services.clipping.pause_cleanup import export_exists
from app.services.clipping.sentences import join_words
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


def is_untouched_suggestion(clip: Clip) -> bool:
    """True when a run made this clip and the user never changed it (see the module docstring)."""
    return (
        clip.origin == ClipOrigin.suggested.value
        and clip.created_at is not None
        and clip.updated_at == clip.created_at
        and clip.keep_segments is None
        and clip.pause_threshold is None
        and clip.crop is None
        and clip.captions is None
        and clip.export_state is None
        and clip.export is None
        and clip.video_media_item_id is None
        and clip.campaign_id is None
    )


def discard_clip(clip: Clip) -> bool:
    if clip.status == ClipStatus.discarded.value:
        return False
    # An untouched suggestion keeps ``updated_at == created_at`` so an Undo can
    # tell it apart from a clip holding the user's work.
    untouched = clip.status == ClipStatus.suggested.value and is_untouched_suggestion(clip)
    clip.status = ClipStatus.discarded.value
    if not untouched:
        _touch(clip)
    return True


RestoreTarget = Literal["suggested", "accepted"]
_RESTORE_TARGETS = (ClipStatus.suggested.value, ClipStatus.accepted.value)


def restore_clip(clip: Clip, to: RestoreTarget = "accepted") -> bool:
    """Bring a discarded clip back. Returns True when the status changed.

    ``to="accepted"`` (default, Restore) keeps the clip whatever its origin.
    ``to="suggested"`` (Undo of a discard from "To review") returns the clip to
    review only when it is an untouched suggestion; otherwise it comes back
    accepted so a later run cannot delete the user's work. A clip that is not
    discarded is never changed. Any other ``to`` raises ``ValueError``.
    """
    if to not in _RESTORE_TARGETS:
        raise ValueError(f"restore target must be 'suggested' or 'accepted', not {to!r}")
    if clip.status != ClipStatus.discarded.value:
        return False
    if to == ClipStatus.suggested.value and is_untouched_suggestion(clip):
        # No stamp: the clip stays recognisably untouched for a later Undo.
        clip.status = ClipStatus.suggested.value
    else:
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
    return sanitize_text(join_words(words), TITLE_MAX_CHARS) or "Untitled clip"
