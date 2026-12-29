"""What a deleted video is, for everyone who reads a video row (Story 36-9).

A Campaign video is deleted from our storage once it was posted everywhere the
Campaign was meant to go and its days are over (``video_retention`` decides
and deletes). Its ``media_items`` row stays, with ``meta.status = "removed"`` and
``meta.removed_at``, so the posts keep their history. It has no address, it is
not an upload that waits, and no post can use it again.

A leaf module: the validators, the publishers and the export read it.
"""

from __future__ import annotations

from typing import Optional

STATUS_REMOVED = "removed"

MEDIA_VIDEO_REMOVED = "MEDIA_VIDEO_REMOVED"
#: True for every deleted video, however long ago it was posted.
VIDEO_REMOVED_MESSAGE = "This video was deleted after it was posted. Upload it again to use it here."


def is_removed_meta(meta: Optional[dict]) -> bool:
    return isinstance(meta, dict) and meta.get("status") == STATUS_REMOVED


def is_removed(item) -> bool:
    return is_removed_meta(getattr(item, "meta", None))
