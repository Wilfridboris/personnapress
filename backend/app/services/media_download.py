"""Downloads one image or video from a public link to a temporary file, and checks that it is one (Story 35-3).

Only through ``public_web_client``, with limits on the time, the speed and the
bytes that really arrive. What the file is comes from its content, and a wrong
or cut file is refused here, before anything is stored.

A temporary file and not a direct stream, because Storage must be told the
exact size and many links do not give one. The file has no name on disk (or
goes with its last handle, on Windows), so it is gone when the process ends,
however it ends.

The link can hold a secret. It is in no log line, error report or file name.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import os
import shutil
import tempfile
import time
from contextlib import aclosing
from dataclasses import dataclass
from typing import Awaitable, BinaryIO, Callable, Optional

import httpx

from app.core.config import settings
from app.core.public_fetch import TOO_LARGE, PublicFetchError, iter_capped, public_web_client
from app.core.sentry import unrecorded_requests
from app.services import video_assets
from app.services.image_uploads import image_ext, is_whole_image, max_image_bytes
from app.services.mp4_probe import NO_VIDEO_TRACK_MESSAGE, TOO_COMPLEX_MESSAGE, ProbeError, may_be_mp4, probe_mp4
from app.services.video_constraints import VIDEO_UPLOAD_CONTAINERS, format_bytes

logger = logging.getLogger(__name__)

#: Connect, redirects and the answer's headers.
OPEN_SECONDS = 60.0
#: All of it, with the whole body.
DOWNLOAD_SECONDS = 15 * 60.0
#: The slowest a server may send: this many bytes in each window of this many seconds.
SLOWEST_BYTES = 1_000_000
SPEED_SECONDS = 60.0
#: What must stay free on the disk while a file is being imported.
LARGE_FILE_MARGIN_BYTES = 1024**3
IMAGE_MARGIN_BYTES = 100 * 1024**2
#: Enough to tell a web page from a file.
_HEAD_BYTES = 1024
_WRITE_BYTES = 1024 * 1024
#: More parts than a real video has. A recording in fragments has some thousands.
MAX_FILE_PARTS = 20_000

_HEADERS = {"Accept-Encoding": "identity", "User-Agent": "PersonPress/1.0 (+https://www.personpress.com/bot)"}
#: Phone photos and other stills in the same kind of container as MP4.
_STILL_BRANDS = (b"hei", b"hev", b"mif", b"msf", b"avi")

# One text for every link that did not open, so it never tells whether an
# internal name exists or what it points to.
NOT_OPENED = (
    "PersonPress could not open that link. It must be a normal web address, and it may need to be made public so that "
    "it opens without signing in."
)
WEB_PAGE = "That link opens a web page, not the file. Use a link that downloads the file directly."
UNFINISHED = "The download did not finish."
TOO_SLOW = "The website behind that link sends the file too slowly, so the download was stopped."
COMPRESSED = "The website behind that link sends the file compressed, and PersonPress takes only the file itself. Use another link."
EMPTY = "That link gives an empty file."
NOT_ACCEPTED = "PersonPress cannot use this type of file. Images must be PNG, JPG or WEBP, and videos MP4 or MOV."
NOT_READABLE = "PersonPress could not read this file as an MP4 or MOV video. Export it again as MP4 and import the new file."
NO_PICTURE = "This file has no video in it. Import a video file with picture and sound."
TOO_COMPLEX = (
    "PersonPress could not check this video because it is built in an unusual way. Export it again as MP4 and import "
    "the new file."
)
NO_ROOM = "PersonPress has no room for this file right now. Try again later."

_PROBE_TEXTS = {NO_VIDEO_TRACK_MESSAGE: NO_PICTURE, TOO_COMPLEX_MESSAGE: TOO_COMPLEX}


class ImportFailed(Exception):
    """The import cannot go on. The text is the plain reason.

    ``alarm`` is for us: trouble on our side, which the worker logs as an error
    once no request is unrecorded any more, so that it reaches the error reports.
    """

    def __init__(self, reason: str, alarm: Optional[str] = None):
        super().__init__(reason)
        self.alarm = alarm


def too_large() -> str:
    videos, images = format_bytes(video_assets.max_upload_bytes()), max_image_bytes() // 1024**2
    return f"This file is too large. Videos can be at most {videos} and images at most {images} MB."


# ── The temporary file ───────────────────────────────────────────────────────


def work_folder() -> str:
    """Where the temporary files go: a real disk.

    Not Python's default, ``/tmp``: many Linux systems keep it in memory, and
    a video would fill that. ``/var/tmp`` never is.
    """
    if settings.MEDIA_IMPORT_DIR:
        return settings.MEDIA_IMPORT_DIR
    return "/var/tmp" if os.path.isdir("/var/tmp") else tempfile.gettempdir()


def temporary_file() -> BinaryIO:
    try:
        return tempfile.TemporaryFile(dir=work_folder())
    except OSError as exc:
        raise _disk_trouble(exc) from None


def _disk_trouble(exc: OSError) -> ImportFailed:
    kind = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
    return ImportFailed(NO_ROOM, alarm=f"no temporary file can be written in {work_folder()} ({kind})")


def _require_room(is_image: bool, more: int = 0) -> None:
    margin = IMAGE_MARGIN_BYTES if is_image else LARGE_FILE_MARGIN_BYTES
    try:
        free = shutil.disk_usage(work_folder()).free
    except OSError as exc:
        raise _disk_trouble(exc) from None
    if free - more < margin:
        raise ImportFailed(NO_ROOM, alarm=f"the disk of {work_folder()} is nearly full ({format_bytes(free)} free)")


def read_at(file: BinaryIO, offset: int, length: int) -> bytes:
    file.seek(offset)
    return file.read(length)


# ── The download ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Found:
    """A downloaded file. ``ext`` is an image's, None for what looks like a video."""

    size: int
    ext: Optional[str]

    @property
    def kind(self) -> str:
        return "image" if self.ext else "video"


#: Called with the image's extension, or None for a video, before the rest is downloaded. It may refuse.
OnType = Callable[[Optional[str]], Awaitable[None]]


async def download(link: str, file: BinaryIO, on_type: Optional[OnType] = None) -> Found:
    """The file behind ``link``, whole and of a type we take, or ``ImportFailed``."""
    opened = False
    try:
        with unrecorded_requests():
            async with (
                asyncio.timeout(DOWNLOAD_SECONDS),
                public_web_client(timeout=httpx.Timeout(30.0, connect=10.0), headers=_HEADERS) as client,
            ):
                try:
                    request = client.build_request("GET", link)
                except ValueError:  # what a malformed address can raise besides InvalidURL
                    raise ImportFailed(NOT_OPENED) from None
                async with asyncio.timeout(OPEN_SECONDS):
                    response = await client.send(request, stream=True)
                try:
                    if response.status_code != 200:
                        raise ImportFailed(NOT_OPENED)
                    opened = True
                    found = await _receive(response, file, on_type)
                finally:
                    await response.aclose()
    except PublicFetchError as exc:
        if exc.kind == TOO_LARGE:
            raise ImportFailed(too_large()) from None
        raise ImportFailed(UNFINISHED if opened else NOT_OPENED) from None
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError, TimeoutError):
        raise ImportFailed(UNFINISHED if opened else NOT_OPENED) from None
    return found


async def _receive(response: httpx.Response, file: BinaryIO, on_type: Optional[OnType]) -> Found:
    if response.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
        # We asked for the file as it is. Unpacking would let a small answer grow without end.
        raise ImportFailed(COMPRESSED)
    length = response.headers.get("content-length", "")
    declared = int(length) if length.isascii() and length.isdigit() else 0
    buffer, size, known, ext = bytearray(), 0, False, None
    window, window_size = time.monotonic(), 0

    async def learn(head: bytes) -> Optional[str]:
        kind = _what_is(head)
        if kind and declared > max_image_bytes():
            raise ImportFailed(too_large())
        _require_room(kind is not None, declared)
        if on_type:
            await on_type(kind)
        return kind

    async def flush() -> None:
        _require_room(ext is not None)
        try:
            await asyncio.to_thread(_write, file, bytes(buffer))
        except OSError as exc:
            raise _disk_trouble(exc) from None
        buffer.clear()

    async with aclosing(iter_capped(response, video_assets.max_upload_bytes())) as pieces:
        async for piece in pieces:
            size += len(piece)
            buffer += piece
            if (now := time.monotonic()) - window >= SPEED_SECONDS:
                if size - window_size < SLOWEST_BYTES:
                    raise ImportFailed(TOO_SLOW)
                window, window_size = now, size
            if not known and size >= _HEAD_BYTES:
                known, ext = True, await learn(bytes(buffer[:_HEAD_BYTES]))
            if ext and size > max_image_bytes():
                raise ImportFailed(too_large())
            if known and len(buffer) >= _WRITE_BYTES:
                await flush()
    if not size:
        raise ImportFailed(EMPTY)
    if not known:
        ext = await learn(bytes(buffer))
    await flush()
    return Found(size, ext)


def _write(file: BinaryIO, data: bytes) -> None:
    file.write(data)
    # Now, and not at some later read: a full disk is told here.
    file.flush()


def _what_is(head: bytes) -> Optional[str]:
    """The extension of an image, None for a possible video. Raises for anything else."""
    ext = image_ext(head)
    if ext:
        return ext
    if may_be_mp4(head) and not (head[4:8] == b"ftyp" and head[8:11] in _STILL_BRANDS):
        return None
    text = head.lower()
    if b"<html" in text or b"<!doctype html" in text:
        raise ImportFailed(WEB_PAGE)
    raise ImportFailed(NOT_ACCEPTED)


# ── What was downloaded ──────────────────────────────────────────────────────


async def read_image(file: BinaryIO, found: Found) -> bytes:
    """The image, if it is whole. A cut transfer can look complete: the size that was told may be wrong or missing."""

    def read() -> Optional[bytes]:
        data = read_at(file, 0, found.size)
        return data if is_whole_image(found.ext, data) else None

    data = await asyncio.to_thread(read)
    if data is None:
        raise ImportFailed(UNFINISHED)
    return data


async def video_container(file: BinaryIO, size: int) -> str:
    """``mp4`` or ``mov``, read from the file itself, if the video is whole."""

    async def read(offset: int, length: int) -> bytes:
        return await asyncio.to_thread(read_at, file, offset, length)

    try:
        probe = await probe_mp4(read, size, accepted_containers=VIDEO_UPLOAD_CONTAINERS)
    except ProbeError as exc:
        # A part that runs past the end of the file.
        if exc.detail.startswith("bad top-level box"):
            raise ImportFailed(UNFINISHED) from None
        raise ImportFailed(_PROBE_TEXTS.get(exc.message, NOT_READABLE)) from None
    if probe.container not in VIDEO_UPLOAD_CONTAINERS:
        raise ImportFailed(NOT_ACCEPTED)
    if not await asyncio.to_thread(_has_all_media, file, size):
        raise ImportFailed(UNFINISHED)
    return probe.container


def _has_all_media(file: BinaryIO, size: int) -> bool:
    """Whether the pictures and the sound end inside the file.

    The facts of a video often stand at its start, so a cut one still reads
    as good. A file of very many tiny parts is refused: each costs a read.
    """
    offset = 0
    for _ in range(MAX_FILE_PARTS):
        if offset + 8 > size:
            return True
        header = read_at(file, offset, 16)
        length, kind = int.from_bytes(header[:4], "big"), header[4:8]
        if length == 1:
            length = int.from_bytes(header[8:], "big")
        if length < 8:
            return True  # the last part, which runs to the end, or bytes after the last part
        offset += length
        if kind == b"mdat" and offset > size:
            return False
    raise ImportFailed(TOO_COMPLEX)
