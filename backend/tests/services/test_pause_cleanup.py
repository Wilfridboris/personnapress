"""Story 31.6 pause cleanup: the pure keep-segment computation, the shared
fixture (also read by the frontend timeline test), storing on a clip, export
staleness, and the trim recompute that Story 31.5 calls.
"""
import json
import uuid
from pathlib import Path

import pytest

from app.db.repositories.models import Clip, utcnow
from app.services import clipping_limits as L
from app.services.clipping.pause_cleanup import (
    PauseCleanupError,
    compute_keep_segments,
    disable_pause_cleanup,
    effective_duration_seconds,
    enable_pause_cleanup,
    recompute_pause_cleanup_for_trim,
    round_time,
    to_micros,
)
from app.services.transcription.store import StoredTranscript

FIXTURE = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "clipping" / "pause_cleanup_cases.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _words(n, t0=0.0, step=0.5, dur=0.4):
    return [(round(t0 + step * k, 6), round(t0 + step * k + dur, 6)) for k in range(n)]


def _compute(start, end, words, threshold=0.6):
    return compute_keep_segments(start, end, [w[0] for w in words], [w[1] for w in words], threshold)


def test_fixture_constants_match_the_server():
    c = DATA["constants"]
    assert c == {
        "threshold_default": L.PAUSE_THRESHOLD_DEFAULT_SECONDS,
        "threshold_min": L.PAUSE_THRESHOLD_MIN_SECONDS,
        "threshold_max": L.PAUSE_THRESHOLD_MAX_SECONDS,
        "threshold_step": L.PAUSE_THRESHOLD_STEP_SECONDS,
        "padding": L.PAUSE_PADDING_SECONDS,
        "max_word": L.PAUSE_MAX_WORD_SECONDS,
        "min_cut": L.PAUSE_MIN_CUT_SECONDS,
        "clip_min": L.CLIP_MIN_SECONDS,
    }


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["name"] for c in DATA["cases"]])
def test_shared_fixture_case(case):
    clip, words = case["clip"], case["words"]
    starts, ends = [w[0] for w in words], [w[1] for w in words]
    if "expected_error" in case:
        if case["expected_error"] == "no_words":
            res = compute_keep_segments(clip["start"], clip["end"], starts, ends, case["threshold"])
            assert res.keep_segments is None and res.reason == "no_words" and res.removed_seconds == 0
        else:
            with pytest.raises(PauseCleanupError) as exc:
                compute_keep_segments(clip["start"], clip["end"], starts, ends, case["threshold"])
            assert exc.value.code == case["expected_error"]
        return
    res = compute_keep_segments(clip["start"], clip["end"], starts, ends, case["threshold"])
    assert res.keep_segments == case["expected_keep_segments"]
    assert res.kept_seconds == case["expected_effective_duration"]
    assert res.removed_seconds == case["expected_removed_seconds"]
    assert effective_duration_seconds(clip["start"], clip["end"], res.keep_segments) == case["expected_effective_duration"]
    # Ordered, non-overlapping, inside the (rounded) trim, already at microsecond resolution.
    segs = res.keep_segments
    assert all(round_time(v) == v for s in segs for v in s)
    assert all(a[1] < b[0] for a, b in zip(segs, segs[1:]))
    assert segs[0][0] >= round_time(clip["start"]) and segs[-1][1] <= round_time(clip["end"])
    # Never inside a word: every cut lies in silence between two words.
    for a, b in zip(segs, segs[1:]):
        for s, e in words:
            assert not (a[1] < s < b[0])  # no word starts in a removed piece
            if s <= a[1]:  # a word before the cut ends (after the stretch cap) before it
                assert min(e, s + L.PAUSE_MAX_WORD_SECONDS) <= a[1]


def test_rounding_is_half_up_like_math_round():
    assert to_micros(0.0000005) == 1
    assert to_micros(8.4000005) == 8400001
    assert to_micros(0.0000004999) == 0  # below half stays down
    assert to_micros(-0.0000005) == 0  # Math.round(-0.5) is -0
    assert round_time(1.23456749) == 1.234567 and round_time(1.2345675) == 1.234568


@pytest.mark.parametrize("threshold", [0.19, 3.01, float("nan"), float("inf"), -1])
def test_threshold_out_of_bounds_is_refused(threshold):
    with pytest.raises(PauseCleanupError) as exc:
        _compute(0, 20, _words(40), threshold)
    assert exc.value.code == "invalid_threshold" and "—" not in exc.value.message and "--" not in exc.value.message


@pytest.mark.parametrize("threshold", [L.PAUSE_THRESHOLD_MIN_SECONDS, L.PAUSE_THRESHOLD_MAX_SECONDS])
def test_threshold_bounds_are_accepted(threshold):
    assert _compute(0, 20, _words(40), threshold).keep_segments == [[0.0, 20.0]]


@pytest.mark.parametrize("start,end", [(5, 5), (5, 4), (-1, 20), (float("nan"), 20)])
def test_invalid_range_is_refused(start, end):
    with pytest.raises(PauseCleanupError) as exc:
        _compute(start, end, _words(40))
    assert exc.value.code == "invalid_range"


def test_words_outside_the_range_and_unsorted_input_are_handled():
    words = list(reversed(_words(17) + _words(19, t0=10.4))) + [(25.0, 25.5), (-3.0, -2.0)]
    res = _compute(0, 20, words)
    assert res.keep_segments == [[0.0, 8.48], [10.32, 20.0]]


def test_word_straddling_the_clip_edges_is_clamped_and_never_cut():
    words = [(-0.3, 0.2)] + _words(39, t0=0.5) + [(19.9, 20.6)]
    res = _compute(0.0, 20.0, words)
    assert res.keep_segments == [[0.0, 20.0]]


def test_one_long_pause_inside_a_single_word_run_is_cut_once():
    res = _compute(0, 20, _words(17) + _words(19, t0=10.4))
    assert res.keep_segments == [[0.0, 8.48], [10.32, 20.0]]
    assert res.removed_seconds == pytest.approx(1.84)


def test_messages_are_plain():
    for code in ("no_words", "too_short", "invalid_threshold", "invalid_range"):
        msg = PauseCleanupError(code).message
        assert msg and "—" not in msg and "--" not in msg and "!" not in msg


def test_effective_duration_normalises_like_the_timeline():
    assert effective_duration_seconds(10, 20, None) == 10
    assert effective_duration_seconds(10, 20, []) == 0
    # Clamped, sorted, overlapping and touching merged, malformed ignored.
    assert effective_duration_seconds(10, 20, [[15, 25], [5, 12], [11, 13], [13, 14], "x", [None, 1]]) == 9
    assert effective_duration_seconds(10, 10, [[10, 20]]) == 0


# ── Storing on a clip ────────────────────────────────────────────────────────


def _clip(start=0.0, end=20.0, **kw):
    now = utcnow()
    return Clip(
        id=uuid.uuid4(), recording_id=uuid.uuid4(), client_id=uuid.uuid4(), user_id=uuid.uuid4(),
        status="accepted", origin="suggested", start_seconds=start, end_seconds=end, title="A moment",
        created_at=now, updated_at=now, **kw,
    )


def _transcript(words):
    return StoredTranscript(
        starts=[w[0] for w in words], ends=[w[1] for w in words], raw=["w"] * len(words),
        text=["w"] * len(words), segments=[],
    )


PAUSED = _transcript(_words(17) + _words(19, t0=10.4) + _words(40, t0=21.0))


async def test_enable_stores_segments_and_threshold():
    clip = _clip()
    assert await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED) is True
    assert clip.keep_segments == [[0.0, 8.48], [10.32, 20.0]] and clip.pause_threshold == 0.6
    assert clip.export_stale is False  # no export yet
    assert await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED) is False  # no change


@pytest.mark.parametrize(
    "state,media,stale",
    [("exported", None, True), ("exporting", None, True), ("failed", None, False), (None, uuid.uuid4(), True)],
)
async def test_change_after_export_marks_it_stale(state, media, stale):
    clip = _clip(export_state=state, video_media_item_id=media, export_stale=False)
    await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED)
    assert clip.export_stale is stale
    clip.export_stale = False
    disable_pause_cleanup(clip)
    assert clip.export_stale is stale and clip.keep_segments is None and clip.pause_threshold is None


async def test_disable_without_cleanup_changes_nothing():
    clip = _clip(export_state="exported", export_stale=False)
    assert disable_pause_cleanup(clip) is False and clip.export_stale is False


async def test_refusals_leave_the_clip_unchanged():
    clip = _clip(keep_segments=[[0.0, 20.0]], pause_threshold=0.6)
    with pytest.raises(PauseCleanupError) as exc:
        await enable_pause_cleanup(None, clip, 0.6, transcript=_transcript([]))
    assert exc.value.code == "no_words"
    short = _transcript(_words(12) + _words(10, t0=15.0))
    with pytest.raises(PauseCleanupError) as exc:
        await enable_pause_cleanup(None, clip, 0.6, transcript=short)
    assert exc.value.code == "too_short"
    with pytest.raises(PauseCleanupError):
        await enable_pause_cleanup(None, clip, 5.0, transcript=PAUSED)
    assert clip.keep_segments == [[0.0, 20.0]] and clip.pause_threshold == 0.6


async def test_enable_loads_the_transcript_tenant_scoped(monkeypatch):
    clip = _clip()
    seen = {}

    async def fake_load(db, client_id, recording_id):
        seen["args"] = (db, client_id, recording_id)
        return PAUSED

    monkeypatch.setattr("app.services.clipping.pause_cleanup.load_transcript", fake_load)
    await enable_pause_cleanup("db", clip, 0.6)
    assert seen["args"] == ("db", clip.client_id, clip.recording_id)

    async def none_load(*_):
        return None

    monkeypatch.setattr("app.services.clipping.pause_cleanup.load_transcript", none_load)
    with pytest.raises(PauseCleanupError):
        await enable_pause_cleanup("db", _clip(), 0.6)


# ── Trim change (the function Story 31.5 calls) ──────────────────────────────


async def test_recompute_on_trim_uses_the_same_threshold_for_the_new_range():
    clip = _clip()
    await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED)
    clip.export_state, clip.export_stale = "exported", False
    clip.start_seconds, clip.end_seconds = 5.0, 30.0
    assert await recompute_pause_cleanup_for_trim(None, clip, transcript=PAUSED) is True
    # Pauses at 8.4 to 10.4 and 19.8 to 21.0 inside the new range.
    assert clip.keep_segments == [[5.0, 8.48], [10.32, 19.88], [20.92, 30.0]]
    assert clip.pause_threshold == 0.6 and clip.export_stale is True


async def test_recompute_on_trim_with_cleanup_off_keeps_null():
    clip = _clip()
    clip.start_seconds, clip.end_seconds = 5.0, 30.0
    assert await recompute_pause_cleanup_for_trim(None, clip, transcript=PAUSED) is False
    assert clip.keep_segments is None and clip.pause_threshold is None


async def test_recompute_on_trim_refuses_a_range_too_short_after_cleanup():
    clip = _clip()
    await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED)
    before = list(clip.keep_segments)
    clip.start_seconds, clip.end_seconds = 0.0, 16.0  # 16 s with a 2 s pause leaves under 15 s
    with pytest.raises(PauseCleanupError) as exc:
        await recompute_pause_cleanup_for_trim(None, clip, transcript=PAUSED)
    assert exc.value.code == "too_short" and clip.keep_segments == before


def test_a_removed_piece_below_the_minimum_cut_is_not_cut(monkeypatch):
    # With the shipped constants every gap above the 0.2 s minimum threshold removes
    # more than PAUSE_MIN_CUT_SECONDS; raise the minimum to exercise the merge.
    monkeypatch.setattr("app.services.clipping.pause_cleanup.PAUSE_MIN_CUT_SECONDS", 0.1)
    words = _words(17) + _words(19, t0=8.65)  # 0.25 s gap: 0.09 s would be removed
    assert _compute(0, 18, words, 0.2).keep_segments == [[0.0, 18.0]]
    words = _words(17) + _words(19, t0=8.7)  # 0.3 s gap: 0.14 s removed
    assert _compute(0, 18, words, 0.2).keep_segments == [[0.0, 8.48], [8.62, 18.0]]


async def test_an_unchanged_enable_keeps_updated_at():
    clip = _clip()
    await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED)
    stamp = clip.updated_at
    assert await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED) is False
    assert clip.updated_at == stamp


async def test_a_reversed_range_is_invalid_not_wordless():
    clip = _clip(start=10.0, end=10.0)
    with pytest.raises(PauseCleanupError) as exc:
        await enable_pause_cleanup(None, clip, 0.6, transcript=PAUSED)
    assert exc.value.code == "invalid_range"


async def test_a_zero_length_word_at_the_clip_end_counts_in_the_service_path():
    # 15 s of speech then a 4.6 s pause and a zero-length word exactly at the end.
    words = _words(31) + [(20.0, 20.0)]
    clip = _clip(0.0, 20.0)
    await enable_pause_cleanup(None, clip, 0.6, transcript=_transcript(words))
    assert clip.keep_segments == compute_keep_segments(
        0.0, 20.0, [w[0] for w in words], [w[1] for w in words], 0.6
    ).keep_segments


async def test_recompute_brings_an_out_of_bounds_stored_threshold_inside():
    clip = _clip(keep_segments=[[0.0, 20.0]], pause_threshold=5.0)
    await recompute_pause_cleanup_for_trim(None, clip, transcript=PAUSED)
    assert clip.pause_threshold == L.PAUSE_THRESHOLD_MAX_SECONDS


def test_removed_seconds_has_no_rounding_residue():
    from app.schemas.clip import ClipResponse

    clip = _clip(start=1.0000004, end=21.0000004)
    res = ClipResponse.model_validate(clip)
    assert res.removed_seconds == 0.0 and res.effective_duration_seconds == 20.0
