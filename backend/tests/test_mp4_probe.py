"""Story 29.2: pure-Python MP4/MOV probe over byte ranges (fixtures generated here)."""

import struct

import pytest

from app.services.mp4_probe import (
    NO_VIDEO_TRACK_MESSAGE,
    NOT_MP4_MESSAGE,
    TOO_COMPLEX_MESSAGE,
    ProbeError,
    probe_mp4,
)
from app.services.video_constraints import VIDEO_UPLOAD_CONTAINERS, validate_video

ACCEPTED = VIDEO_UPLOAD_CONTAINERS


# ── fixture builders ─────────────────────────────────────────────────────────


def box(kind: str, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind.encode("latin-1")) + payload


def large_box(kind: str, payload: bytes) -> bytes:
    return struct.pack(">I4sQ", 1, kind.encode("latin-1"), 16 + len(payload)) + payload


def full_box(kind: str, version: int, flags: int, payload: bytes) -> bytes:
    return box(kind, bytes([version]) + flags.to_bytes(3, "big") + payload)


def ftyp(major: str = "isom", compatible: tuple[str, ...] = ("isom", "avc1", "mp41")) -> bytes:
    return box("ftyp", major.encode() + struct.pack(">I", 512) + b"".join(c.encode() for c in compatible))


def fixed(value: float) -> int:
    return int(round(value * 65536)) & 0xFFFFFFFF


def matrix(rotation: int) -> bytes:
    a, b, c, d = {
        0: (1, 0, 0, 1),
        90: (0, 1, -1, 0),
        180: (-1, 0, 0, -1),
        270: (0, -1, 1, 0),
    }[rotation]
    values = [fixed(a), fixed(b), 0, fixed(c), fixed(d), 0, 0, 0, 0x40000000]
    return struct.pack(">9I", *values)


def tkhd(width: int, height: int, rotation: int = 0, version: int = 0, flags: int = 3) -> bytes:
    if version == 1:
        head = struct.pack(">QQIIQ", 0, 0, 1, 0, 0)
    else:
        head = struct.pack(">IIIII", 0, 0, 1, 0, 0)
    body = head + b"\x00" * 8 + struct.pack(">HHHH", 0, 0, 0, 0) + matrix(rotation)
    body += struct.pack(">II", fixed(width), fixed(height))
    return full_box("tkhd", version, flags, body)


def mvhd(timescale: int, duration: int, version: int = 0) -> bytes:
    if version == 1:
        body = struct.pack(">QQIQ", 0, 0, timescale, duration)
    else:
        body = struct.pack(">IIII", 0, 0, timescale, duration)
    return full_box("mvhd", version, 0, body + b"\x00" * 80)


def mdhd(timescale: int, duration: int) -> bytes:
    return full_box("mdhd", 0, 0, struct.pack(">IIII", 0, 0, timescale, duration) + b"\x00" * 4)


def hdlr(handler: str) -> bytes:
    return full_box("hdlr", 0, 0, b"\x00" * 4 + handler.encode() + b"\x00" * 12 + b"name\x00")


def visual_entry(codec: str, width: int, height: int) -> bytes:
    body = b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 16 + struct.pack(">HH", width, height)
    return box(codec, body + b"\x00" * 50)


def audio_entry(codec: str = "mp4a") -> bytes:
    return box(codec, b"\x00" * 6 + struct.pack(">H", 1) + b"\x00" * 20)


def stsd(entry: bytes) -> bytes:
    return full_box("stsd", 0, 0, struct.pack(">I", 1) + entry)


def stts(entries: list[tuple[int, int]]) -> bytes:
    body = struct.pack(">I", len(entries)) + b"".join(struct.pack(">II", n, d) for n, d in entries)
    return full_box("stts", 0, 0, body)


def video_trak(
    width=1080, height=1920, rotation=0, codec="avc1", timescale=30000, frames=900, delta=1001,
    tkhd_version=0,
) -> bytes:
    stbl = box("stbl", stsd(visual_entry(codec, width, height)) + stts([(frames, delta)]))
    minf = box("minf", stbl)
    mdia = box("mdia", mdhd(timescale, frames * delta) + hdlr("vide") + minf)
    return box("trak", tkhd(width, height, rotation, version=tkhd_version) + mdia)


def audio_trak(codec="mp4a") -> bytes:
    stbl = box("stbl", stsd(audio_entry(codec)) + stts([(100, 1024)]))
    mdia = box("mdia", mdhd(48000, 1_440_000) + hdlr("soun") + box("minf", stbl))
    return box("trak", tkhd(0, 0) + mdia)


def moov(*traks: bytes, timescale=1000, duration=30030, mvhd_version=0) -> bytes:
    return box("moov", mvhd(timescale, duration, mvhd_version) + b"".join(traks))


class SparseFile:
    """An in-memory file whose large media box is virtual (zeros), with a read log."""

    def __init__(self, segments: list[bytes | int]):
        self.segments = segments
        self.size = sum(s if isinstance(s, int) else len(s) for s in segments)
        self.reads: list[tuple[int, int]] = []

    async def read(self, offset: int, length: int) -> bytes:
        self.reads.append((offset, length))
        out = bytearray()
        pos = 0
        for seg in self.segments:
            seg_len = seg if isinstance(seg, int) else len(seg)
            start, end = max(offset, pos), min(offset + length, pos + seg_len)
            if start < end:
                out += b"\x00" * (end - start) if isinstance(seg, int) else seg[start - pos:end - pos]
            pos += seg_len
        return bytes(out)


def mdat_header(payload_len: int) -> bytes:
    return struct.pack(">I4s", 8 + payload_len, b"mdat")


async def run(data: list[bytes | int], **kw):
    f = SparseFile(data)
    return await probe_mp4(f.read, f.size, accepted_containers=ACCEPTED, **kw), f


# ── tests ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fast_start_mp4_reads_every_fact_in_one_range():
    data = [ftyp(), moov(video_trak(), audio_trak()), mdat_header(1000), 1000]
    result, f = await run(data)
    assert result.container == "mp4"
    assert result.major_brand == "isom"
    assert result.duration_seconds == pytest.approx(30.03)
    assert (result.width, result.height) == (1080, 1920)
    assert result.rotation == 0
    assert result.video_codec == "avc1"
    assert result.audio_codec == "mp4a"
    assert result.has_audio is True
    assert result.frame_rate == pytest.approx(29.97, abs=0.01)
    assert result.moov_at_end is False
    assert len(f.reads) == 1
    meta = result.to_metadata(f.size)
    assert meta.video_codec == "h264" and meta.audio_codec == "aac"
    assert validate_video("instagram", "reel", meta) == []


@pytest.mark.asyncio
async def test_moov_at_end_of_a_large_file_reads_only_headers_and_the_tail():
    big = 500_000_000
    data = [ftyp(), mdat_header(big), big, moov(video_trak(), audio_trak())]
    result, f = await run(data)
    assert result.moov_at_end is True
    assert result.bytes_read < 200_000
    assert all(length <= 64 * 1024 for _, length in f.reads)


@pytest.mark.asyncio
async def test_quicktime_brand_reads_as_mov_and_fails_mp4_only_formats():
    data = [ftyp("qt  ", ("qt  ",)), moov(video_trak(), audio_trak()), mdat_header(10), 10]
    result, f = await run(data)
    assert result.container == "mov"
    meta = result.to_metadata(f.size)
    assert any("MP4" in m for m in validate_video("linkedin", "video", meta))


@pytest.mark.asyncio
async def test_unknown_major_brand_falls_back_to_a_compatible_brand():
    data = [ftyp("XAVC", ("XAVC", "mp42", "iso2")), moov(video_trak()), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.container == "mp4"


@pytest.mark.asyncio
async def test_rotation_90_swaps_displayed_size():
    data = [ftyp(), moov(video_trak(width=1920, height=1080, rotation=90)), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.rotation == 90
    assert (result.width, result.height) == (1080, 1920)


@pytest.mark.asyncio
async def test_rotation_180_keeps_size():
    data = [ftyp(), moov(video_trak(width=1920, height=1080, rotation=180)), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.rotation == 180
    assert (result.width, result.height) == (1920, 1080)


@pytest.mark.asyncio
async def test_silent_video_and_hevc_and_version_1_boxes():
    trak = video_trak(codec="hvc1", tkhd_version=1, timescale=600, frames=600, delta=20)
    data = [ftyp(), moov(trak, timescale=600, duration=12000, mvhd_version=1), mdat_header(4), 4]
    result, f = await run(data)
    assert result.has_audio is False
    assert result.audio_codec is None
    assert result.video_codec == "hvc1"
    assert result.to_metadata(f.size).video_codec == "hevc"
    assert result.frame_rate == pytest.approx(30.0)
    assert result.duration_seconds == pytest.approx(20.0)


@pytest.mark.asyncio
async def test_mvhd_without_duration_falls_back_to_the_video_track():
    data = [ftyp(), moov(video_trak(timescale=30, frames=90, delta=1), duration=0), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.duration_seconds == pytest.approx(3.0)


@pytest.mark.asyncio
async def test_large_size_header_boxes_are_followed():
    data = [ftyp(), large_box("free", b"\x00" * 32), moov(video_trak()), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.width == 1080


@pytest.mark.asyncio
async def test_size_zero_last_box_runs_to_end_of_file():
    data = [ftyp(), moov(video_trak()), struct.pack(">I4s", 0, b"mdat"), 100]
    result, _ = await run(data)
    assert result.container == "mp4"


@pytest.mark.asyncio
async def test_no_video_track_is_refused_plainly():
    data = [ftyp(), moov(audio_trak()), mdat_header(4), 4]
    with pytest.raises(ProbeError) as exc:
        await run(data)
    assert exc.value.message == NO_VIDEO_TRACK_MESSAGE


@pytest.mark.parametrize(
    "data",
    [
        [b"\x1aE\xdf\xa3" + b"\x00" * 60],  # WEBM / Matroska
        [box("abcd", b"") + b"\x00" * 40],  # neither ftyp nor a QuickTime box first
        [ftyp(), mdat_header(40), 40],  # no moov at all
        [ftyp(), struct.pack(">I4s", 99999, b"moov") + b"\x00" * 20],  # box past end of file
        [b"\x00" * 8],  # too small
    ],
)
@pytest.mark.asyncio
async def test_non_mp4_or_broken_files_are_refused(data):
    with pytest.raises(ProbeError) as exc:
        await run(data)
    assert exc.value.message == NOT_MP4_MESSAGE


@pytest.mark.asyncio
async def test_moov_over_the_budget_is_refused_without_reading_it():
    data = [ftyp(), mdat_header(1000), 1000, box("moov", b"\x00" * 300_000)]
    f = SparseFile(data)
    with pytest.raises(ProbeError) as exc:
        await probe_mp4(f.read, f.size, accepted_containers=ACCEPTED, budget=100_000)
    assert exc.value.message == TOO_COMPLEX_MESSAGE
    assert sum(length for _, length in f.reads) <= 100_000


@pytest.mark.asyncio
async def test_many_tiny_top_level_boxes_are_bounded():
    data = [ftyp(), mdat_header(0), *[box("free", b"") for _ in range(200)] , moov(video_trak())]
    # With only 8 byte boxes everything stays in the 64 KiB head, so the box
    # count bound is what stops the walk.
    with pytest.raises(ProbeError) as exc:
        await run(data)
    assert exc.value.detail == "too many top-level boxes"


@pytest.mark.asyncio
async def test_truncated_stts_is_refused():
    bad_stts = full_box("stts", 0, 0, struct.pack(">I", 50) + b"\x00" * 8)
    stbl = box("stbl", stsd(visual_entry("avc1", 640, 360)) + bad_stts)
    mdia = box("mdia", mdhd(30, 90) + hdlr("vide") + box("minf", stbl))
    trak = box("trak", tkhd(640, 360) + mdia)
    with pytest.raises(ProbeError):
        await run([ftyp(), moov(trak), mdat_header(4), 4])


@pytest.mark.asyncio
async def test_legacy_quicktime_without_ftyp_reads_as_mov():
    data = [box("wide"), moov(video_trak(), audio_trak()), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.container == "mov"


@pytest.mark.asyncio
async def test_known_non_mp4_major_brand_is_not_taken_for_mp4():
    data = [ftyp("3gp4", ("3gp4", "isom")), moov(video_trak()), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.container == "3gp"


@pytest.mark.asyncio
async def test_unknown_64_bit_movie_duration_falls_back_to_the_track():
    trak = video_trak(timescale=30, frames=90, delta=1)
    data = [ftyp(), moov(trak, duration=0xFFFFFFFFFFFFFFFF, mvhd_version=1), mdat_header(4), 4]
    result, _ = await run(data)
    assert result.duration_seconds == pytest.approx(3.0)


@pytest.mark.asyncio
async def test_half_known_track_size_uses_the_coded_size():
    stbl = box("stbl", stsd(visual_entry("avc1", 720, 1280)) + stts([(30, 1)]))
    mdia = box("mdia", mdhd(30, 30) + hdlr("vide") + box("minf", stbl))
    trak = box("trak", tkhd(720, 0) + mdia)
    result, _ = await run([ftyp(), moov(trak), mdat_header(4), 4])
    assert (result.width, result.height) == (720, 1280)
