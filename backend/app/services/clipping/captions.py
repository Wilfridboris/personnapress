"""Clip caption storage rules (Epic 31, Story 31.8).

Caption layout and drawing happen in the browser (``frontend/lib/clipping/captions/``)
and, later, in the cloud renderer (31.13); the server validates the stored
settings (``app.schemas.clip.ClipCaptionsRequest``) and that every corrected
word lies inside the clip's trim range. Any change sets ``export_stale`` when
an export exists, like trim, pause cleanup and crop. An unchanged save changes
nothing. The caller locks the clip row and commits.
"""
from typing import Optional

from app.db.repositories.models import Clip, utcnow
from app.services.clipping.pause_cleanup import export_exists


def out_of_range_corrections(corrections: dict[int, str], word_range: tuple[int, int]) -> list[int]:
    """Word indexes outside the half-open ``word_range`` of the clip, ascending."""
    lo, hi = word_range
    return sorted(i for i in corrections if not (lo <= i < hi))


def _drawn(captions: Optional[dict]) -> Optional[dict]:
    """What an export draws: None when captions are off or nothing is stored."""
    if not captions or not captions.get("enabled"):
        return None
    return captions


def store_captions(clip: Clip, captions: Optional[dict]) -> bool:
    """Write ``clips.captions`` (None clears it); True when anything changed.

    The export is marked stale only when what it draws changes: edits made
    while captions are off, and off versus nothing stored, keep it fresh.
    """
    if clip.captions == captions:
        return False
    drawn_changed = _drawn(clip.captions) != _drawn(captions)
    clip.captions = captions
    if drawn_changed and export_exists(clip):
        clip.export_stale = True
    clip.updated_at = utcnow()
    return True
