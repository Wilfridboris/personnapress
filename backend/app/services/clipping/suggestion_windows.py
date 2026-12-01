"""Timed transcript lines and overlapping windows for clip suggestions (Story 31.4).

The LLM sees the transcript as lines ``[12.40-18.95] text`` (source seconds),
one per Whisper segment. Segments longer than :data:`MAX_LINE_SECONDS` (or a
transcript without segments) are cut into word groups so the model always has
fine enough times to copy.

A transcript larger than one window's token budget is split into windows of
whole lines; consecutive windows share at least ``overlap_seconds`` of
transcript, so a moment that crosses a window edge is whole in one of them.
Tokens are estimated from characters (about 4 per token, rounded up), which
over-counts for English and keeps a margin below the real context window.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from app.services.transcription.store import StoredTranscript

#: Longest line shown to the model, in seconds.
MAX_LINE_SECONDS = 12.0
#: Most words on one line built from words.
MAX_LINE_WORDS = 40
#: Estimated characters per token.
CHARS_PER_TOKEN = 4


class TooManyWindowsError(Exception):
    """The transcript needs more windows than the configured maximum."""


@dataclass(frozen=True)
class TranscriptLine:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class SuggestionWindow:
    index: int
    start: float
    end: float
    lines: tuple[TranscriptLine, ...]

    def transcript(self) -> str:
        return "\n".join(format_line(line) for line in self.lines)


def format_line(line: TranscriptLine) -> str:
    return f"[{line.start:.2f}-{line.end:.2f}] {line.text}"


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN) + 1


def _word_lines(t: StoredTranscript, lo: int, hi: int) -> list[TranscriptLine]:
    lines: list[TranscriptLine] = []
    i = lo
    while i < hi:
        j = i + 1
        while j < hi and j - i < MAX_LINE_WORDS and t.ends[j] - t.starts[i] <= MAX_LINE_SECONDS:
            j += 1
        lines.append(TranscriptLine(t.starts[i], t.ends[j - 1], " ".join(t.text[i:j]).strip()))
        i = j
    return lines


def transcript_lines(t: StoredTranscript) -> list[TranscriptLine]:
    """Timed lines in order; empty-text lines are skipped."""
    n = len(t)
    if not t.segments:
        lines = _word_lines(t, 0, n)
    else:
        segs = t.segments
        # Words before the first segment (if any) still reach the model.
        lines = _word_lines(t, 0, max(0, min(n, segs[0].first_word)))
        for k, seg in enumerate(segs):
            lo = max(0, min(n, seg.first_word))
            hi = max(lo, min(n, segs[k + 1].first_word if k + 1 < len(segs) else n))
            if hi > lo and t.ends[hi - 1] - t.starts[lo] > MAX_LINE_SECONDS:
                lines.extend(_word_lines(t, lo, hi))
            elif hi > lo:
                # Times from the words, so a line never claims silence it does not hold.
                lines.append(TranscriptLine(t.starts[lo], t.ends[hi - 1], (seg.text or " ".join(t.text[lo:hi])).strip()))
    return [line for line in lines if line.text]


def plan_windows(
    lines: list[TranscriptLine],
    *,
    budget_tokens: int,
    overlap_seconds: float,
    max_windows: int,
) -> list[SuggestionWindow]:
    """Split ``lines`` into windows of at most ``budget_tokens`` (a single longer line is its own window)."""
    windows: list[SuggestionWindow] = []
    n = len(lines)
    i = 0
    costs = [estimate_tokens(format_line(line)) for line in lines]
    while i < n:
        tokens, j = 0, i
        while j < n and (j == i or tokens + costs[j] <= budget_tokens):
            tokens += costs[j]
            j += 1
        if len(windows) >= max_windows:
            raise TooManyWindowsError(f"more than {max_windows} windows")
        windows.append(SuggestionWindow(len(windows), lines[i].start, lines[j - 1].end, tuple(lines[i:j])))
        if j >= n:
            break
        # Step back so the next window repeats the last ``overlap_seconds``,
        # but always move forward by at least one line.
        cut = lines[j - 1].end - overlap_seconds
        k = j
        while k - 1 > i and lines[k - 1].start >= cut:
            k -= 1
        i = max(k, i + 1)
    return windows


def plan_key(windows: list[SuggestionWindow], *, word_count: int, settings_tag: str) -> str:
    """Identity of a window plan: a resumed run reuses finished windows only when it matches."""
    h = hashlib.sha256()
    h.update(f"{word_count}|{settings_tag}".encode())
    for w in windows:
        h.update(f"|{w.index}:{w.start:.3f}:{w.end:.3f}:{len(w.lines)}".encode())
    return h.hexdigest()[:32]
