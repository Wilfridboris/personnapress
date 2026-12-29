"""One in-flight guard for every route that changes a leg or its media (Epic 29 retro FN-3).

A video publish runs across several short runs (Story 29.3): while a leg is
uploading, processing, held by a run's claim or waiting on a continuation,
changing its format, its selection or the media it uses would publish
something the user never approved, or break the upload half way. Every
mutating route calls ``refuse_if_leg_in_flight`` (or the campaign-wide
``refuse_if_media_in_flight``) before it writes; Epic 32 publishers inherit
the rule by going through the same routes.
"""

from __future__ import annotations

from typing import Iterable, Optional

from fastapi import HTTPException

from app.services.video_cover import cover_ref
from app.services.video_publish import leg_publish_in_flight

MEDIA_PUBLISH_IN_PROGRESS_CODE = "MEDIA_PUBLISH_IN_PROGRESS"
MEDIA_PUBLISH_IN_PROGRESS_MESSAGE = "This post is being published. Wait for the result before changing it."
MEDIA_IN_USE_BY_PUBLISH_MESSAGE = (
    "A post using this file is being published. Wait for the result before removing it."
)
OUTCOME_UNKNOWN_MESSAGE = (
    "This post may already be live. Check the platform first. If the post is there, choose It is live. "
    "If it is not, choose Post again anyway. You can change the post once its result is known."
)


def _value(item) -> str:
    return item.value if hasattr(item, "value") else str(item or "")


def _raise(message: str) -> None:
    raise HTTPException(
        status_code=409,
        detail={"error": {"code": MEDIA_PUBLISH_IN_PROGRESS_CODE, "message": message, "detail": {}}},
    )


VIDEO_STILL_PROCESSING_MESSAGE = "A video is still being processed. Try again when it finishes."
POST_STILL_SENDING_MESSAGE = "A post of this Campaign is still being sent. Refresh in a few minutes to see the result."


def still_publishing_message(legs) -> str:
    """Why a retry has to wait: only a video continues later, every other post is being sent right now."""
    continues = any(isinstance(leg.meta, dict) and leg.meta.get("publish_continuation") for leg in legs or [])
    return VIDEO_STILL_PROCESSING_MESSAGE if continues else POST_STILL_SENDING_MESSAGE


def refuse_if_leg_in_flight(legs, *, include_attempt: bool = False, message: Optional[str] = None) -> None:
    """409 ``MEDIA_PUBLISH_IN_PROGRESS`` when any given leg has a publish in flight.

    ``legs`` is one leg or an iterable of legs (None entries are ignored).
    ``include_attempt`` also refuses on an attempt marker (format switch, media choice).
    """
    if legs is None:
        return
    items = [legs] if not isinstance(legs, (list, tuple, set)) else list(legs)
    for leg in items:
        if leg is None:
            continue
        if leg_publish_in_flight(leg):
            _raise(message or MEDIA_PUBLISH_IN_PROGRESS_MESSAGE)
        if include_attempt and leg_publish_in_flight(leg, include_attempt=True):
            _raise(OUTCOME_UNKNOWN_MESSAGE)


def legs_using_media(legs: Iterable, media_id) -> list:
    """The legs whose ``media_refs`` hold ``media_id``, or whose video has it as its cover (Story 36-8a)."""
    wanted = str(media_id)
    return [
        leg for leg in legs or []
        if wanted in {str(ref) for ref in (leg.media_refs if isinstance(getattr(leg, "media_refs", None), list) else [])}
        or cover_ref(getattr(leg, "content", None)) == wanted
    ]


def refuse_if_media_in_flight(legs: Iterable, media_id, *, message: Optional[str] = None) -> None:
    """409 when a leg that uses ``media_id`` has a publish in flight (video or pool delete)."""
    refuse_if_leg_in_flight(legs_using_media(legs, media_id), message=message or MEDIA_IN_USE_BY_PUBLISH_MESSAGE)


def platform_legs(legs: Iterable, platform: str) -> list:
    return [leg for leg in legs or [] if _value(getattr(leg, "platform", "")) == platform]
