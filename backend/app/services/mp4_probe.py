"""Read the facts of an MP4 or MOV file from a few byte ranges (Story 29.2).

The API host never processes video: no ffmpeg, no ffprobe, no transcoding,
and never the whole file in memory. Confirming an upload calls ``probe_mp4``
with an async range reader over the stored object. It walks the top-level
ISO BMFF / QuickTime boxes by reading small headers, finds ``ftyp`` and
``moov`` (at the start of the file or after ``mdat`` at the end), reads the
``moov`` box once, and parses in pure Python:

- ``ftyp`` major and compatible brands (the container, MP4 versus MOV);
- ``mvhd`` duration (``mdhd`` of the video track when ``mvhd`` has none);
- each ``trak``: ``tkhd`` size and rotation matrix, ``hdlr`` handler type,
  ``mdhd`` timescale, ``stsd`` first sample entry (codec four-character code),
  ``stts`` sample timing (frame rate).

Every read counts against ``PROBE_BYTE_BUDGET`` and the number of reads and
top-level boxes is bounded, so a hostile or odd file can never make the probe
read much. Anything unreadable raises ``ProbeError`` with a plain message.
"""

from __future__ import annotations

import asyncio
import math
import struct
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterator, Optional

from app.services.video_constraints import VideoMetadata, normalize_codec, normalize_container

# Total bytes one probe may read, across every range request.
PROBE_BYTE_BUDGET = 8 * 1024 * 1024
# The first read: enough for ftyp and, for a "fast start" file, the whole moov.
PROBE_HEAD_BYTES = 64 * 1024
# Upper bound on top-level boxes walked and on range requests made.
PROBE_MAX_TOP_LEVEL_BOXES = 64
PROBE_MAX_READS = 80
# Nesting guard for the in-memory moov walk.
_MAX_DEPTH = 12

RangeReader = Callable[[int, int], Awaitable[bytes]]

NOT_MP4_MESSAGE = "We could not read this file as an MP4 or MOV video. Export it again as MP4 and upload it."
NO_VIDEO_TRACK_MESSAGE = "This file has no video in it. Upload a video file with picture and sound."
TOO_COMPLEX_MESSAGE = (
    "We could not check this video because its index is unusually large. "
    "Export it again as MP4 and upload it."
)


class ProbeError(Exception):
    """The file could not be read as an MP4 or MOV video; ``message`` is plain and user-facing."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(f"{message} ({detail})" if detail else message)
        self.message = message
        self.detail = detail


@dataclass
class TrackInfo:
    handler: str = ""
    enabled: bool = True
    tkhd_width: float = 0.0
    tkhd_height: float = 0.0
    rotation: int = 0
    timescale: int = 0
    duration: int = 0
    codec: Optional[str] = None
    coded_width: int = 0
    coded_height: int = 0
    sample_count: int = 0
    sample_delta_total: int = 0


@dataclass
class ProbeResult:
    """What the probe read. ``width`` and ``height`` are the displayed size (after rotation)."""

    major_brand: str
    compatible_brands: list[str] = field(default_factory=list)
    container: Optional[str] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    coded_width: Optional[int] = None
    coded_height: Optional[int] = None
    rotation: int = 0
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    frame_rate: Optional[float] = None
    has_audio: bool = False
    moov_at_end: bool = False
    bytes_read: int = 0

    def to_metadata(self, byte_size: int) -> VideoMetadata:
        return VideoMetadata(
            duration_seconds=self.duration_seconds,
            width=self.width,
            height=self.height,
            container=self.container,
            video_codec=normalize_codec(self.video_codec),
            audio_codec=normalize_codec(self.audio_codec),
            frame_rate=self.frame_rate,
            byte_size=byte_size,
            has_audio=self.has_audio,
        )


class _BudgetReader:
    def __init__(self, read: RangeReader, size: int, budget: int):
        self._read = read
        self.size = size
        self.budget = budget
        self.used = 0
        self.reads = 0

    async def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or offset >= self.size:
            raise ProbeError(NOT_MP4_MESSAGE, "read outside the file")
        length = min(length, self.size - offset)
        if length <= 0:
            return b""
        if self.used + length > self.budget:
            raise ProbeError(TOO_COMPLEX_MESSAGE, "byte budget")
        self.reads += 1
        if self.reads > PROBE_MAX_READS:
            raise ProbeError(TOO_COMPLEX_MESSAGE, "too many reads")
        self.used += length
        data = await self._read(offset, length)
        if len(data) < length:
            raise ProbeError(NOT_MP4_MESSAGE, "short read")
        return data[:length]


def _fourcc(raw: bytes) -> str:
    return raw.decode("latin-1")


def _header(data: bytes, pos: int, end: int) -> Optional[tuple[str, int, int]]:
    """Parse a box header at ``pos``; return (type, header_len, box_size) or None when invalid."""
    if pos + 8 > end:
        return None
    size, kind = struct.unpack(">I4s", data[pos:pos + 8])
    header = 8
    if size == 1:
        if pos + 16 > end:
            return None
        size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
        header = 16
    elif size == 0:
        size = end - pos
    if size < header or pos + size > end:
        return None
    return _fourcc(kind), header, size


def _children(data: bytes, start: int, end: int) -> Iterator[tuple[str, int, int]]:
    """Yield (type, payload_start, payload_end) for each box between start and end."""
    pos = start
    while pos + 8 <= end:
        parsed = _header(data, pos, end)
        if parsed is None:
            raise ProbeError(NOT_MP4_MESSAGE, f"bad box at {pos}")
        kind, header, size = parsed
        yield kind, pos + header, pos + size
        pos += size


def _find(data: bytes, start: int, end: int, kind: str) -> Optional[tuple[int, int]]:
    for child, s, e in _children(data, start, end):
        if child == kind:
            return s, e
    return None


def _u32(data: bytes, pos: int) -> int:
    return struct.unpack(">I", data[pos:pos + 4])[0]


def _require(data: bytes, start: int, end: int, length: int) -> None:
    if start + length > end:
        raise ProbeError(NOT_MP4_MESSAGE, "truncated box")


def _parse_mvhd(data: bytes, s: int, e: int) -> tuple[int, int]:
    _require(data, s, e, 4)
    version = data[s]
    if version == 1:
        _require(data, s, e, 32)
        timescale = _u32(data, s + 20)
        duration = struct.unpack(">Q", data[s + 24:s + 32])[0]
    else:
        _require(data, s, e, 20)
        timescale = _u32(data, s + 12)
        duration = _u32(data, s + 16)
    return timescale, duration


def _fixed16(value: int) -> float:
    if value >= 0x80000000:
        value -= 0x100000000
    return value / 65536.0


def _rotation_from_matrix(a: float, b: float) -> int:
    if a == 0 and b == 0:
        return 0
    degrees = math.degrees(math.atan2(b, a)) % 360
    return int(round(degrees / 90.0)) % 4 * 90


def _parse_tkhd(data: bytes, s: int, e: int, track: TrackInfo) -> None:
    _require(data, s, e, 4)
    version = data[s]
    flags = int.from_bytes(data[s + 1:s + 4], "big")
    track.enabled = bool(flags & 1)
    body = s + 4 + (32 if version == 1 else 20)
    # reserved 8, layer 2, alternate group 2, volume 2, reserved 2, matrix 36, width 4, height 4
    matrix_at = body + 16
    _require(data, matrix_at, e, 44)
    a = _fixed16(_u32(data, matrix_at))
    b = _fixed16(_u32(data, matrix_at + 4))
    track.rotation = _rotation_from_matrix(a, b)
    track.tkhd_width = _u32(data, matrix_at + 36) / 65536.0
    track.tkhd_height = _u32(data, matrix_at + 40) / 65536.0


def _parse_mdhd(data: bytes, s: int, e: int, track: TrackInfo) -> None:
    track.timescale, track.duration = _parse_mvhd(data, s, e)


def _parse_hdlr(data: bytes, s: int, e: int, track: TrackInfo) -> None:
    _require(data, s, e, 12)
    track.handler = _fourcc(data[s + 8:s + 12])


def _parse_stsd(data: bytes, s: int, e: int, track: TrackInfo) -> None:
    _require(data, s, e, 8)
    if _u32(data, s + 4) < 1:
        return
    entry = s + 8
    parsed = _header(data, entry, e)
    if parsed is None:
        raise ProbeError(NOT_MP4_MESSAGE, "bad sample entry")
    kind, header, _size = parsed
    track.codec = kind.strip() or None
    if track.handler == "vide":
        # SampleEntry: reserved 6, data_reference_index 2; VisualSampleEntry:
        # pre_defined 2, reserved 2, pre_defined 12, width 2, height 2.
        dims = entry + header + 24
        if dims + 4 <= e:
            track.coded_width, track.coded_height = struct.unpack(">HH", data[dims:dims + 4])


def _parse_stts(data: bytes, s: int, e: int, track: TrackInfo) -> None:
    _require(data, s, e, 8)
    count = _u32(data, s + 4)
    pos = s + 8
    available = (e - pos) // 8
    if count > available:
        raise ProbeError(NOT_MP4_MESSAGE, "truncated stts")
    total_samples = 0
    total_delta = 0
    for i in range(count):
        n, delta = struct.unpack(">II", data[pos + i * 8:pos + i * 8 + 8])
        total_samples += n
        total_delta += n * delta
    track.sample_count = total_samples
    track.sample_delta_total = total_delta


def _parse_trak(data: bytes, s: int, e: int) -> TrackInfo:
    track = TrackInfo()
    tkhd = _find(data, s, e, "tkhd")
    if tkhd:
        _parse_tkhd(data, *tkhd, track)
    mdia = _find(data, s, e, "mdia")
    if not mdia:
        return track
    hdlr = _find(data, *mdia, "hdlr")
    if hdlr:
        _parse_hdlr(data, *hdlr, track)
    mdhd = _find(data, *mdia, "mdhd")
    if mdhd:
        _parse_mdhd(data, *mdhd, track)
    minf = _find(data, *mdia, "minf")
    stbl = _find(data, *minf, "stbl") if minf else None
    if stbl:
        stsd = _find(data, *stbl, "stsd")
        if stsd:
            _parse_stsd(data, *stsd, track)
        stts = _find(data, *stbl, "stts")
        if stts:
            _parse_stts(data, *stts, track)
    return track


def parse_moov(data: bytes) -> tuple[Optional[float], list[TrackInfo]]:
    """Parse a ``moov`` payload held in memory; return (movie duration seconds, tracks)."""
    duration: Optional[float] = None
    tracks: list[TrackInfo] = []
    for kind, s, e in _children(data, 0, len(data)):
        if kind == "mvhd":
            timescale, length = _parse_mvhd(data, s, e)
            if timescale > 0 and _known_length(length):
                duration = length / timescale
        elif kind == "trak":
            tracks.append(_parse_trak(data, s, e))
    return duration, tracks


_UNKNOWN_LENGTHS = (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
# Boxes an old QuickTime file may start with when it has no ftyp.
_LEGACY_QT_FIRST_BOXES = frozenset({"wide", "free", "skip", "mdat", "moov", "pnot"})


def may_be_mp4(head: bytes) -> bool:
    """True when the first bytes can start an MP4 or MOV file. ``probe_mp4`` decides whether it is one."""
    kind = _fourcc(head[4:8])
    return kind == "ftyp" or kind in _LEGACY_QT_FIRST_BOXES


def _known_length(value: int) -> bool:
    """A duration that is set: not zero and not the all-ones "unknown" value (32 or 64 bit)."""
    return value > 0 and value not in _UNKNOWN_LENGTHS


def _parse_ftyp(payload: bytes) -> tuple[str, list[str]]:
    if len(payload) < 8:
        raise ProbeError(NOT_MP4_MESSAGE, "short ftyp")
    major = _fourcc(payload[0:4])
    compatible = [_fourcc(payload[i:i + 4]) for i in range(8, len(payload) - 3, 4)]
    return major, compatible


def container_from_brands(major: str, compatible: list[str], accepted: frozenset[str]) -> Optional[str]:
    """The container named by the major brand; a compatible brand only when the major one is unknown.

    A known major brand outside ``accepted`` (``3gp4`` reads as ``3gp``) is
    returned as is, so a 3GP file listing ``isom`` is never taken for MP4.
    """
    named = normalize_container(major)
    if named in accepted:
        return named
    known = named is not None and named != major.strip().lower()
    if known:
        return named
    for brand in compatible:
        candidate = normalize_container(brand)
        if candidate in accepted:
            return candidate
    return named


def _frame_rate(track: TrackInfo) -> Optional[float]:
    if track.timescale <= 0 or track.sample_count <= 0 or track.sample_delta_total <= 0:
        return None
    return round(track.sample_count * track.timescale / track.sample_delta_total, 3)


async def probe_mp4(
    read: RangeReader,
    size: int,
    *,
    accepted_containers: frozenset[str],
    budget: int = PROBE_BYTE_BUDGET,
) -> ProbeResult:
    """Probe an MP4 or MOV file of ``size`` bytes through ``read(offset, length)``.

    Raises ``ProbeError`` when the file is not a readable MP4 or MOV video or
    the probe would read more than ``budget`` bytes.
    """
    if size < 16:
        raise ProbeError(NOT_MP4_MESSAGE, "file too small")
    reader = _BudgetReader(read, size, budget)
    head = await reader.read(0, min(PROBE_HEAD_BYTES, size))

    ftyp: Optional[tuple[str, list[str]]] = None
    moov: Optional[bytes] = None
    moov_after_media = False
    seen_mdat = False
    offset = 0
    boxes = 0
    while offset < size and (ftyp is None or moov is None):
        boxes += 1
        if boxes > PROBE_MAX_TOP_LEVEL_BOXES:
            raise ProbeError(NOT_MP4_MESSAGE, "too many top-level boxes")
        if offset + 16 <= len(head):
            raw = head[offset:offset + 16]
        else:
            raw = await reader.read(offset, min(16, size - offset))
        if len(raw) < 8:
            break
        box_size, kind_raw = struct.unpack(">I4s", raw[:8])
        kind = _fourcc(kind_raw)
        header = 8
        if box_size == 1:
            if len(raw) < 16:
                raise ProbeError(NOT_MP4_MESSAGE, "short large box header")
            box_size = struct.unpack(">Q", raw[8:16])[0]
            header = 16
        elif box_size == 0:
            box_size = size - offset
        if box_size < header or offset + box_size > size:
            raise ProbeError(NOT_MP4_MESSAGE, f"bad top-level box {kind!r}")
        if boxes == 1 and kind != "ftyp":
            if kind not in _LEGACY_QT_FIRST_BOXES:
                raise ProbeError(NOT_MP4_MESSAGE, f"first box is {kind!r}")
            # An old QuickTime movie with no ftyp box: read it as MOV.
            ftyp = ("qt  ", [])
        payload_len = box_size - header
        if kind == "ftyp":
            if payload_len > 4096:
                raise ProbeError(NOT_MP4_MESSAGE, "oversized ftyp")
            if offset + box_size <= len(head):
                payload = head[offset + header:offset + box_size]
            else:
                payload = await reader.read(offset + header, payload_len)
            ftyp = _parse_ftyp(payload)
        elif kind == "moov":
            if payload_len > budget - reader.used:
                raise ProbeError(TOO_COMPLEX_MESSAGE, "moov over budget")
            if offset + box_size <= len(head):
                moov = head[offset + header:offset + box_size]
            else:
                moov = await reader.read(offset + header, payload_len)
            moov_after_media = seen_mdat
        elif kind == "mdat":
            seen_mdat = True
        offset += box_size

    if ftyp is None or moov is None:
        raise ProbeError(NOT_MP4_MESSAGE, "missing ftyp or moov")

    major, compatible = ftyp
    # Parsing a large index is CPU work; keep it off the event loop.
    movie_duration, tracks = await asyncio.to_thread(parse_moov, moov)
    video = next((t for t in tracks if t.handler == "vide" and t.enabled), None) or next(
        (t for t in tracks if t.handler == "vide"), None
    )
    if video is None:
        raise ProbeError(NO_VIDEO_TRACK_MESSAGE, "no video track")
    audio = next((t for t in tracks if t.handler == "soun"), None)

    if round(video.tkhd_width) and round(video.tkhd_height):
        width, height = round(video.tkhd_width), round(video.tkhd_height)
    else:
        # Never mix the track header size with the coded size.
        width, height = video.coded_width or None, video.coded_height or None
    if video.rotation in (90, 270) and width and height:
        width, height = height, width

    duration = movie_duration
    if duration is None and video.timescale > 0 and _known_length(video.duration):
        duration = video.duration / video.timescale

    return ProbeResult(
        major_brand=major.strip(),
        compatible_brands=[b.strip() for b in compatible if b.strip()],
        container=container_from_brands(major, compatible, accepted_containers),
        duration_seconds=round(duration, 3) if duration is not None else None,
        width=width,
        height=height,
        coded_width=video.coded_width or None,
        coded_height=video.coded_height or None,
        rotation=video.rotation,
        video_codec=video.codec,
        audio_codec=audio.codec if audio else None,
        frame_rate=_frame_rate(video),
        has_audio=audio is not None,
        moov_at_end=moov_after_media,
        bytes_read=reader.used,
    )
