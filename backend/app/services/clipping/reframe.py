"""Clip crop storage rules (Epic 31, Story 31.7).

The crop path itself is computed in the browser (face analysis in the media
worker); the server validates its shape (``app.schemas.clip.ClipCropRequest``)
and stores it on the clip. Any change sets ``export_stale`` when an export
exists, like trim and pause cleanup. An unchanged save changes nothing. The
caller locks the clip row and commits.
"""
from typing import Optional

from app.db.repositories.models import Clip, utcnow
from app.services.clipping.pause_cleanup import export_exists


def store_crop(clip: Clip, crop: Optional[dict]) -> bool:
    """Write ``clips.crop`` (None clears it); True when anything changed."""
    if clip.crop == crop:
        return False
    clip.crop = crop
    if export_exists(clip):
        clip.export_stale = True
    clip.updated_at = utcnow()
    return True
