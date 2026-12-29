"""The cover image of a video post (Story 36-8a).

A cover is a JPEG of the Campaign's image pool. ``content.cover_media_id`` names
it and ``content.cover_offset_ms`` is the video frame it came from. Which
platform takes one is ``post_formats.takes_cover``.

A cover never blocks, repeats or fails a post. When it cannot be used the post
goes out without it, and the publish steps themselves record that: a cover step
with an empty ref, or a step of the plan built without the cover (its name
carries ``NO_COVER_MARK``). ``cover_left_out`` reads both, so no extra stored
state is needed. Publishers drop the records of any other plan before a new
run. Only a second build without the cover keeps the records of the refused
first one beside its own, and ``NO_COVER_MARK`` decides there.
"""
import logging
import re
from typing import Any, Iterable, Optional

from app.core.safe_fetch import TOO_LARGE, MediaFetchError, fetch_media

logger = logging.getLogger(__name__)

# X takes images up to 5 MB, LinkedIn and Instagram more: one limit for all.
COVER_MAX_BYTES = 5 * 1024 * 1024

COVER_KEYS: tuple[str, ...] = ("cover_media_id", "cover_offset_ms")

# In the name of every step of a plan built without a cover the user chose.
NO_COVER_MARK = "nocover_"
X_VIDEO_COVER_PREFIX = "x_video_cover_"
LINKEDIN_VIDEO_COVER_PREFIX = "li_video_cover_"
_COVER_STEP_PREFIXES = (X_VIDEO_COVER_PREFIX, LINKEDIN_VIDEO_COVER_PREFIX)

COVER_NOT_JPEG = "COVER_NOT_JPEG"
COVER_TOO_LARGE = "COVER_TOO_LARGE"
COVER_NOT_READABLE = "COVER_NOT_READABLE"
_FILE_MESSAGES = {
    COVER_NOT_JPEG: "The cover must be a JPEG image. Choose another image.",
    COVER_TOO_LARGE: "The cover image is over 5 MB. Choose a smaller one.",
    COVER_NOT_READABLE: "The cover image could not be read. Try again, or choose another image.",
}


class CoverFileError(Exception):
    """A cover file that cannot be used; ``message`` is already plain language."""

    def __init__(self, code: str):
        self.code = code
        self.message = _FILE_MESSAGES[code]
        super().__init__(code)


def cover_ref(content) -> Optional[str]:
    """The pool image id of the cover in a post's stored content, or None."""
    value = content.get("cover_media_id") if isinstance(content, dict) else None
    return str(value) if value else None


# The alt texts the cover screen gives its images (``frameName`` and
# ``ownImageName`` in frontend/lib/videoCover.ts): "Frame at 0:04.2 of a.mp4",
# "Cover for a.mp4", "Cover for the video". A person can write "Cover for our
# spring guide" about an ordinary image, so that form needs a video's file name.
_COVER_NAME = re.compile(
    r"Frame at \d[\d:]*\.\d of .+|Cover for (?:the video|.+\.(?i:mp4|mov|m4v|webm))", re.DOTALL
)


def cover_only_ids(images: Iterable[Any], posts: Iterable[Any], featured_url: Optional[str]) -> set[str]:
    """Ids of the pool images that only serve as a video's cover, so not as a picture of the Campaign.

    An image a post uses as a cover, or one that still has the name the cover
    screen gave it (a replaced cover, which no post names any more). Never the
    featured image, nor an image any post uses as its media.
    """
    covers: set[str] = set()
    media: set[str] = set()
    for post in posts:
        cover = cover_ref(getattr(post, "content", None))
        if cover:
            covers.add(cover)
        refs = getattr(post, "media_refs", None)
        media.update(str(ref) for ref in (refs if isinstance(refs, list) else []))
    return {
        str(image.id) for image in images
        if str(image.id) not in media
        and not (featured_url and image.url == featured_url)
        and (str(image.id) in covers or _COVER_NAME.fullmatch((image.alt or "").strip()))
    }


def without_cover(content: Optional[dict]) -> dict:
    """A copy of ``content`` with no cover and no frame."""
    return {key: value for key, value in (content or {}).items() if key not in COVER_KEYS}


def without_failed_cover(progress: list) -> list:
    """The records without a cover step that could not send its image, so a new run tries it again."""
    return [
        record for record in progress
        if record.get("ref") or not str(record.get("step", "")).startswith(_COVER_STEP_PREFIXES)
    ]


def cover_left_out(meta) -> bool:
    """True when the recorded publish steps show the post went out without its chosen cover."""
    progress = meta.get("publish_progress") if isinstance(meta, dict) else None
    for record in progress if isinstance(progress, list) else []:
        if not isinstance(record, dict):
            continue
        step = str(record.get("step", ""))
        if NO_COVER_MARK in step or (step.startswith(_COVER_STEP_PREFIXES) and not record.get("ref")):
            return True
    return False


async def load_cover(url: Optional[str]) -> bytes:
    """Read a cover from PersonPress storage; raise ``CoverFileError`` when it cannot be a cover."""
    try:
        fetched = await fetch_media(url or "", max_bytes=COVER_MAX_BYTES)
    except MediaFetchError as exc:
        raise CoverFileError(COVER_TOO_LARGE if exc.kind == TOO_LARGE else COVER_NOT_READABLE) from exc
    if not fetched.data:
        raise CoverFileError(COVER_NOT_READABLE)
    # The first bytes decide, not the declared type or the file name.
    if not fetched.data.startswith(b"\xff\xd8\xff"):
        raise CoverFileError(COVER_NOT_JPEG)
    return fetched.data
