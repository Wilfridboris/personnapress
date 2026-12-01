"""Story 31.4: transcript lines, windowing, reply parsing, snapping, bounds,
sanitising, de-duplication, and that prompts carry no em dash or double hyphen.
"""
import json

import pytest

from app.integrations.generation_prompts import (
    build_clip_suggestion_prompt,
    build_clip_suggestion_repair_prompt,
    build_clip_voice_note,
)
from app.services.clipping.sentences import sentence_last_words
from app.services.clipping.suggestion_validation import (
    Candidate,
    RawCandidate,
    ReplyFormatError,
    one_sentence,
    parse_reply,
    sanitize_text,
    select_candidates,
    snap_candidate,
)
from app.services.clipping.suggestion_windows import (
    SuggestionWindow,
    TooManyWindowsError,
    TranscriptLine,
    estimate_tokens,
    format_line,
    plan_key,
    plan_windows,
    transcript_lines,
)
from app.services.transcription.base import TranscribedSegment
from app.services.transcription.store import StoredTranscript


def make_transcript(n_sentences=20, words_per=10, word_len=0.4, gap=0.1, pause=0.6, segments=True):
    """Sentences of ``words_per`` words; the last word of each ends with a period."""
    starts, ends, raw, text, segs = [], [], [], [], []
    t = 0.0
    for s in range(n_sentences):
        first = len(starts)
        for w in range(words_per):
            starts.append(round(t, 3))
            ends.append(round(t + word_len, 3))
            word = f"w{s}x{w}"
            raw.append(word)
            text.append(word + ("." if w == words_per - 1 else ""))
            t += word_len + gap
        t += pause
        segs.append(TranscribedSegment(starts[first], ends[-1], " ".join(text[first:]), first))
    return StoredTranscript(starts, ends, raw, text, segs if segments else [])


def raw(start, end, score=50, title="A title", hook="A hook", reason="Because it works. Extra."):
    return RawCandidate(start=start, end=end, score=score, title=title, hook=hook, reason=reason)


SNAP = dict(min_seconds=15.0, max_seconds=90.0, extend_seconds=4.0)


# ── Lines and windows ────────────────────────────────────────────────────────


def test_lines_follow_sentences_with_word_times():
    t = make_transcript(3)
    lines = transcript_lines(t)
    assert len(lines) == 3
    assert lines[0].start == t.starts[0] and lines[0].end == t.ends[9]
    assert format_line(lines[0]).startswith("[0.00-4.90] w0x0")


def test_long_segments_and_unsegmented_transcripts_become_short_word_lines():
    t = make_transcript(2, words_per=60)  # 30 s segments
    lines = transcript_lines(t)
    assert len(lines) > 2 and all(line.end - line.start <= 12.0 for line in lines)
    flat = transcript_lines(make_transcript(2, segments=False))
    assert flat and all(line.end - line.start <= 12.0 for line in flat)


def test_single_window_when_transcript_fits():
    lines = transcript_lines(make_transcript(5))
    windows = plan_windows(lines, budget_tokens=10_000, overlap_seconds=90, max_windows=4)
    assert len(windows) == 1 and windows[0].lines == tuple(lines)


def test_windows_respect_budget_overlap_and_cover_everything():
    lines = [TranscriptLine(i * 5.0, i * 5.0 + 4.5, "word " * 20) for i in range(200)]
    cost = estimate_tokens(format_line(lines[0]))
    windows = plan_windows(lines, budget_tokens=cost * 40, overlap_seconds=60, max_windows=50)
    assert len(windows) > 4
    for w in windows:
        assert sum(estimate_tokens(format_line(x)) for x in w.lines) <= cost * 40
    for a, b in zip(windows, windows[1:]):
        assert b.start > a.start  # always moves forward
        assert a.end - b.start >= 60 - 5  # shares about the overlap
    assert windows[0].start == lines[0].start and windows[-1].end == lines[-1].end


def test_oversized_single_line_is_its_own_window_and_progress_is_guaranteed():
    lines = [TranscriptLine(0, 5, "x" * 400), TranscriptLine(5, 10, "y" * 400)]
    windows = plan_windows(lines, budget_tokens=10, overlap_seconds=1000, max_windows=5)
    assert [len(w.lines) for w in windows] == [1, 1]


def test_too_many_windows_raises():
    lines = [TranscriptLine(i, i + 1, "x" * 100) for i in range(10)]
    with pytest.raises(TooManyWindowsError):
        plan_windows(lines, budget_tokens=30, overlap_seconds=0, max_windows=3)


def test_plan_key_changes_with_transcript_or_settings():
    w = [SuggestionWindow(0, 0.0, 10.0, ())]
    assert plan_key(w, word_count=5, settings_tag="a") == plan_key(w, word_count=5, settings_tag="a")
    assert plan_key(w, word_count=6, settings_tag="a") != plan_key(w, word_count=5, settings_tag="a")
    assert plan_key(w, word_count=5, settings_tag="b") != plan_key(w, word_count=5, settings_tag="a")


# ── Reply parsing and repair inputs ──────────────────────────────────────────


def test_parse_reply_accepts_fenced_json_and_drops_bad_items():
    reply = "```json\n" + json.dumps({"clips": [
        {"start": 1, "end": 20, "title": "ok", "hook": "h", "score": 70, "reason": "r"},
        {"start": 1, "end": 20, "title": "too high", "score": 120},
        {"start": "x", "end": 20, "title": "bad", "score": 5},
        {"end": 20, "title": "missing start", "score": 5},
        "not an object",
    ]}) + "\n```"
    items, dropped = parse_reply(reply)
    assert [i.title for i in items] == ["ok"] and dropped == 4


@pytest.mark.parametrize("bad", ["", "no json here", "{\"clips\": [", "{\"other\": []}", "{\"clips\": 3}"])
def test_parse_reply_rejects_unreadable_shapes(bad):
    with pytest.raises(ReplyFormatError):
        parse_reply(bad)


def test_parse_reply_with_prose_around_json():
    items, _ = parse_reply('Sure! {"clips": [{"start": 0, "end": 30, "title": "t", "score": 10}]} Hope it helps')
    assert len(items) == 1


# ── Text ─────────────────────────────────────────────────────────────────────


def test_sanitize_strips_dashes_emoji_hashtags_and_caps_at_word_boundary():
    assert sanitize_text("Big idea — small team -- fast \U0001F680 #growth", 200) == "Big idea, small team, fast growth"
    assert "—" not in sanitize_text("a—b", 50) and "--" not in sanitize_text("a---b", 50)
    capped = sanitize_text("word " * 40, 30)
    assert len(capped) <= 30 and not capped.endswith(" ")
    assert sanitize_text('"Quoted title"', 50) == "Quoted title"
    assert sanitize_text("line\nbreak\ttab", 50) == "line break tab"


def test_one_sentence_reason():
    assert one_sentence("It lands. Then more text.") == "It lands."
    assert one_sentence("") == ""


# ── Snapping and bounds ──────────────────────────────────────────────────────


def test_snap_to_word_boundaries_and_extend_to_sentence_end():
    t = make_transcript(20)
    # Sentences are 5.6 s apart (10 words x 0.5 s plus a 0.6 s pause). Start mid word, end mid sentence.
    c, why = snap_candidate(t, raw(0.2, 20.0), window_start=0, window_end=200, **SNAP)
    assert why is None
    assert c.start == 0.0  # the word that holds 0.2 starts at 0
    last = max(i for i in range(len(t)) if t.starts[i] < 20.0)
    assert c.end >= t.ends[last]
    assert t.text[t.ends.index(c.end)].endswith(".")  # extended to the sentence end


def test_extension_never_breaks_max_bound():
    t = make_transcript(30)
    c, why = snap_candidate(t, raw(0.0, 89.9), window_start=0, window_end=500, **SNAP)
    assert why is None and c.end - c.start <= 90.0


def test_too_long_trims_back_to_a_sentence_end_or_drops():
    t = make_transcript(40)
    c, why = snap_candidate(t, raw(0.0, 120.0), window_start=0, window_end=500, **SNAP)
    assert why is None and 15.0 <= c.end - c.start <= 90.0
    assert t.text[t.ends.index(c.end)].endswith(".")
    # No sentence end in bounds (one 200-word sentence): dropped.
    long = make_transcript(1, words_per=400, pause=0)
    c, why = snap_candidate(long, raw(0.0, 150.0), window_start=0, window_end=500, **SNAP)
    assert c is None and why == "too_long"


@pytest.mark.parametrize(
    "start,end,reason",
    [
        (30.0, 20.0, "inverted"),
        (10.0, 10.0, "inverted"),
        (0.0, 5.0, "too_short"),
        (300.0, 330.0, "out_of_range"),
        (-5.0, 30.0, "out_of_range"),
    ],
)
def test_bad_candidates_are_dropped(start, end, reason):
    t = make_transcript(20)
    item = RawCandidate.model_construct(start=start, end=end, title="t", hook="", score=50, reason="")
    c, why = snap_candidate(t, item, window_start=0, window_end=100, **SNAP)
    assert c is None and why == reason


def test_range_in_silence_has_no_words():
    t = StoredTranscript([0.0, 100.0], [0.5, 100.5], ["a", "b"], ["a.", "b."], [])
    c, why = snap_candidate(t, raw(10.0, 60.0), window_start=0, window_end=200, **SNAP)
    assert c is None and why == "no_words"


def test_score_title_and_hook_are_normalised():
    t = make_transcript(20)
    c, _ = snap_candidate(
        t, raw(0.0, 30.0, score=87.6, title="\U0001F525 — ", hook="   ", reason="Works well. More."),
        window_start=0, window_end=200, **SNAP,
    )
    assert c.score == 88
    assert c.title.startswith("w0x0")  # empty title falls back to the clip's first words
    assert c.hook is None and c.reason == "Works well."


SPOKEN = (
    "Welcome back to the show. Today I want to talk about the biggest mistake I made when I started my company. "
    "I hired too fast. In our first year we went from three people to nineteen, and I was proud of that number. "
    "I put it in every slide deck. Here is the part nobody tells you. Every new person adds conversations."
)


def spoken(text=SPOKEN, per_word=0.4, segment_words=7):
    """Words on an even clock; segments break every few words, not at sentences."""
    words = text.split()
    starts = [round(i * per_word, 3) for i in range(len(words))]
    ends = [round(s + per_word, 3) for s in starts]
    segs = [
        TranscribedSegment(starts[i], ends[min(i + segment_words, len(words)) - 1], "", i)
        for i in range(0, len(words), segment_words)
    ]
    return StoredTranscript(starts, ends, words, words, segs)


def snap(t, a, b, **over):
    return snap_candidate(t, raw(a, b), window_start=0, window_end=200, **{**SNAP, **over})


def first_word(t, c):
    return t.text[t.starts.index(c.start)]


def test_sentences_come_from_punctuation_not_from_segments():
    t = spoken()
    ends = sentence_last_words(t)
    assert [t.text[i] for i in sorted(ends)] == [
        "show.", "company.", "fast.", "number.", "deck.", "you.", "conversations.",
    ]


@pytest.mark.parametrize("text,last_words", [
    ("We use tools, e.g. this one. It works.", ["one.", "works."]),
    ("Ask Dr. Smith about it. He knows.", ["it.", "knows."]),
    ("So... yeah it is fine. Done.", ["fine.", "Done."]),
    ('He said "stop." Then he left.', ['"stop."', "left."]),
    ("all lower case. second sentence. third", ["case.", "sentence.", "third"]),
    ("we met Bob there. it was fine. we left. he stayed", ["there.", "fine.", "left.", "stayed"]),
    ("The U.S. Senate voted. We met at 5 p.m. Tuesday.", ["voted.", "Tuesday."]),
    ("She reads J. K. Rowling books. Page no. 5 is torn.", ["books.", "torn."]),
    ("I love it. iPhone sales rose. eBay bought it.", ["it.", "rose.", "it."]),
    ("I live on Main St. We moved there. So did he.", ["St.", "there.", "he."]),
])
def test_sentence_end_cases(text, last_words):
    t = spoken(text)
    assert [t.text[i] for i in sorted(sentence_last_words(t))] == last_words


def test_transcript_without_punctuation_uses_segments():
    t = spoken("word " * 60)
    assert {6, 13, 59} <= sentence_last_words(t)
    assert sentence_last_words(StoredTranscript([], [], [], [], [])) == set()


def test_an_unpunctuated_stretch_falls_back_to_its_segments_only_there():
    t = spoken(SPOKEN + " " + "word " * 120)
    ends = sentence_last_words(t)
    spoken_words = len(SPOKEN.split())
    first = t.text.index("show.")
    assert first in ends and not any(i in ends for i in range(first + 1, t.text.index("company.")))
    assert len([i for i in ends if i >= spoken_words]) > 10


def test_moving_the_start_back_never_makes_a_valid_clip_too_long():
    words = ["Hi."] + ["a"] * 25 + ["b."] + ["C"] + ["d"] * 201 + ["e."]
    t = spoken(" ".join(words))
    start, end = t.starts[9], t.ends[-1]
    assert 80 < end - start <= 90
    c, why = snap(t, start, end)
    assert why is None and c.end == end and c.end - c.start <= 90.0


def test_rounded_times_do_not_pull_in_the_neighbouring_sentence():
    t = spoken("Yes. We " + "w " * 45 + "end. Next " + "w " * 8 + "stop.")
    shift = 112.004
    t = StoredTranscript([x + shift for x in t.starts], [x + shift for x in t.ends], t.raw, t.text, [])
    last = t.text.index("end.")
    c, why = snap_candidate(
        t, raw(round(t.starts[1], 2), round(t.ends[last] + 0.004, 2)), window_start=100, window_end=300, **SNAP
    )
    assert why is None and c.start == t.starts[1] and c.end == t.ends[last]


def test_lines_are_sentences():
    lines = transcript_lines(spoken())
    assert [line.text for line in lines][:3] == [
        "Welcome back to the show.",
        "Today I want to talk about the biggest mistake I made when I started my company.",
        "I hired too fast.",
    ]


def test_start_in_a_sentence_moves_to_the_nearest_sentence_start():
    t = spoken()
    my = t.text.index("my")  # the last words of a long sentence: the next one is nearer
    c, why = snap(t, t.starts[my], t.ends[-1])
    assert why is None and c.start == t.starts[my + 2] and first_word(t, c) == "I"
    want = t.text.index("want")  # near the front of it: go back
    c, _ = snap(t, t.starts[want], t.ends[-1])
    assert first_word(t, c) == "Today"


def test_start_does_not_move_forward_below_the_minimum_length():
    t = spoken()
    my = t.text.index("my")
    end = t.ends[-1]
    c, why = snap(t, t.starts[my], end, min_seconds=end - t.starts[my] - 0.2)
    # Forward is too short and the sentence start is too far back: kept as chosen.
    assert why is None and c.start == t.starts[my]


def test_start_stays_when_no_sentence_start_is_near():
    t = spoken("word " * 59 + "end. " + "Next " * 60, segment_words=1000)
    c, why = snap(t, 10.0, 40.0)
    assert why is None and c.start == 10.0


def test_a_slightly_short_moment_grows_by_whole_sentences():
    t = spoken()
    start = t.text.index("hired") - 1  # "I hired too fast. ... that number." is 9.6 s
    c, why = snap(t, t.starts[start], t.ends[t.text.index("number.")])
    assert why is None and c.start == t.starts[start]  # the opening line is kept
    assert c.end - c.start >= 15.0 and t.text[t.ends.index(c.end)] in ("you.", "conversations.")


def test_a_short_moment_at_the_end_grows_backwards():
    t = spoken()
    start = t.text.index("Here")
    c, why = snap(t, t.starts[start - 7], t.ends[-1], min_seconds=12.0)
    assert why is None and c.end == t.ends[-1] and c.end - c.start >= 12.0
    assert first_word(t, c) in ("In", "I")


def test_a_much_too_short_moment_is_still_dropped():
    t = spoken()
    start = t.text.index("hired") - 1
    assert snap(t, t.starts[start], t.ends[start + 3]) == (None, "too_short")


def test_growth_stops_at_a_long_silence_and_at_the_window():
    t = spoken()
    start, stop = t.text.index("hired") - 1, t.text.index("number.")
    paused = StoredTranscript(
        [x if i <= stop else x + 5 for i, x in enumerate(t.starts)],
        [x if i <= stop else x + 5 for i, x in enumerate(t.ends)],
        t.raw, t.text, [],
    )
    c, why = snap(paused, paused.starts[start], paused.ends[stop])
    assert why is None and c.end == paused.ends[stop] and c.start < paused.starts[start]  # grew back instead
    c, why = snap_candidate(
        t, raw(t.starts[start], t.ends[stop]), window_start=t.starts[start], window_end=t.ends[stop], **SNAP
    )
    assert c is None and why == "too_short"


def test_unfinished_tail_is_dropped_when_the_sentence_end_is_too_far():
    t = spoken()
    nineteen = t.text.index("In")
    # Ends one word into a long sentence: cut back to the previous sentence end.
    c, why = snap(t, 0.0, t.ends[nineteen], min_seconds=5.0, extend_seconds=2.0)
    assert why is None and t.text[t.ends.index(c.end)] == "fast."


# ── De-duplication ───────────────────────────────────────────────────────────


def cand(start, end, score):
    return Candidate(start=start, end=end, title="t", hook=None, score=score, reason=None)


def test_overlap_keeps_higher_score_and_tolerates_small_touches():
    kept = select_candidates(
        [cand(0, 30, 50), cand(10, 40, 80), cand(39.5, 70, 60), cand(100, 130, 10)],
        max_count=10, tolerance_seconds=1.0,
    )
    assert [(c.start, c.score) for c in kept] == [(10, 80), (39.5, 60), (100, 10)]


def test_exact_duplicates_from_overlapping_windows_collapse():
    kept = select_candidates([cand(0, 30, 70), cand(0, 30, 70), cand(0.0, 30.0, 65)], max_count=10, tolerance_seconds=1.0)
    assert len(kept) == 1


def test_cap_and_protected_ranges():
    many = [cand(i * 40, i * 40 + 30, i) for i in range(10)]
    assert len(select_candidates(many, max_count=3, tolerance_seconds=1.0)) == 3
    kept = select_candidates(many, max_count=10, tolerance_seconds=1.0, protected=[(0, 35), (120, 150)])
    assert all(c.start not in (0, 120) for c in kept) and len(kept) == 8


# ── Prompts ──────────────────────────────────────────────────────────────────


def test_prompt_rules_and_no_dashes():
    voice = {"voice_brief": "Warm — direct -- plain. Second sentence. Third.", "banned_words": ["synergy"]}
    prompt = build_clip_suggestion_prompt(
        voice, "[0.00-4.90] hello -- world — x", window_start=0, window_end=4.9,
        min_seconds=15, max_seconds=90, max_candidates=8,
    )
    assert "—" not in prompt and "--" not in prompt
    for phrase in ("complete thought", "first sentence", "has not seen the rest", "between 15 and 90 seconds",
                   "Copy times exactly", "Never invent", "at most 8 clips", '"clips"'):
        assert phrase in prompt
    repair = build_clip_suggestion_repair_prompt("garbage -- —", "invalid JSON")
    assert "—" not in repair and "--" not in repair and '{"clips": []}' in repair


def test_voice_note_falls_back_to_default_and_is_bounded():
    assert build_clip_voice_note(None)
    assert len(build_clip_voice_note({"voice_brief": "word " * 500})) <= 600


def test_words_before_the_first_segment_reach_the_model():
    t = make_transcript(3)
    t.segments = t.segments[1:]  # first segment missing: its words come before segment 0
    lines = transcript_lines(t)
    assert lines[0].start == 0.0 and "w0x0" in lines[0].text


def test_overlong_title_is_truncated_not_dropped():
    t = make_transcript(20)
    items, dropped = parse_reply(json.dumps({"clips": [{"start": 0, "end": 30, "title": "word " * 200, "score": 50}]}))
    assert dropped == 0
    c, why = snap_candidate(t, items[0], window_start=0, window_end=200, **SNAP)
    assert why is None and 0 < len(c.title) <= 80
