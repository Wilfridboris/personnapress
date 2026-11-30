"""Stored transcript format and read helpers (Story 31.3; used by 31.4 to 31.8).

``source_transcripts.words`` is columnar JSON, one array per field, so a
40,000 word (4 hour) transcript is about 1.3 MB without repeating keys::

    {"v": 1,
     "start": [0.0, 0.42, ...],      # source seconds, ms precision, ascending
     "end":   [0.38, 0.9, ...],      # end >= start, end <= next start
     "raw":   ["hello", "world"],    # the provider's token (matching, search)
     "text":  ["Hello,", "world."]}  # display form with punctuation (captions)

``source_transcripts.segments`` uses the same layout with ``start``, ``end``,
``text`` and ``first_word`` (index of the segment's first word): sentence or
phrase boundaries for suggestions (31.4) and caption line breaks (31.8).

Times are source (video) seconds. Words are monotonic and non-overlapping, so
:meth:`StoredTranscript.word_range` bisects. Readers:

- 31.4 suggestions: :meth:`StoredTranscript.plain_text_with_times` or
  ``segments`` for the whole recording, then :meth:`snap_range`.
- 31.5 review and trim: :meth:`snap_range` and :meth:`words_between`.
- 31.6 pause cleanup: :meth:`words_between` (gaps are ``start[i+1] - end[i]``).
- 31.8 captions: :meth:`words_between` (``text`` for display), segment breaks.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from app.services.transcription.base import TranscribedSegment, TranscribedWord

FORMAT_VERSION = 1


def encode_words(words: Sequence[TranscribedWord]) -> dict[str, Any]:
    return {
        "v": FORMAT_VERSION,
        "start": [w.start for w in words],
        "end": [w.end for w in words],
        "raw": [w.raw for w in words],
        "text": [w.text for w in words],
    }


def encode_segments(segments: Sequence[TranscribedSegment]) -> dict[str, Any]:
    return {
        "v": FORMAT_VERSION,
        "start": [s.start for s in segments],
        "end": [s.end for s in segments],
        "text": [s.text for s in segments],
        "first_word": [s.first_word for s in segments],
    }


def decode_words(data: Any) -> list[TranscribedWord]:
    if not isinstance(data, dict):
        return []
    starts, ends = data.get("start") or [], data.get("end") or []
    raws, texts = data.get("raw") or [], data.get("text") or []
    n = min(len(starts), len(ends), len(raws), len(texts))
    return [TranscribedWord(float(starts[i]), float(ends[i]), raws[i], texts[i]) for i in range(n)]


def decode_segments(data: Any) -> list[TranscribedSegment]:
    if not isinstance(data, dict):
        return []
    starts, ends = data.get("start") or [], data.get("end") or []
    texts, firsts = data.get("text") or [], data.get("first_word") or []
    n = min(len(starts), len(ends), len(texts), len(firsts))
    return [TranscribedSegment(float(starts[i]), float(ends[i]), texts[i], int(firsts[i])) for i in range(n)]


@dataclass
class StoredTranscript:
    """A decoded transcript with ranged reads (all times in source seconds)."""

    starts: list[float]
    ends: list[float]
    raw: list[str]
    text: list[str]
    segments: list[TranscribedSegment]
    language: Optional[str] = None
    duration_seconds: float = 0.0

    @classmethod
    def from_columns(
        cls, words: Any, segments: Any = None, *, language: Optional[str] = None, duration_seconds: float = 0.0
    ) -> "StoredTranscript":
        decoded = decode_words(words)
        return cls(
            starts=[w.start for w in decoded],
            ends=[w.end for w in decoded],
            raw=[w.raw for w in decoded],
            text=[w.text for w in decoded],
            segments=decode_segments(segments),
            language=language,
            duration_seconds=duration_seconds,
        )

    def __len__(self) -> int:
        return len(self.starts)

    def word(self, i: int) -> TranscribedWord:
        return TranscribedWord(self.starts[i], self.ends[i], self.raw[i], self.text[i])

    def word_range(self, start: float, end: float) -> tuple[int, int]:
        """Half-open index range of words that overlap ``[start, end)``."""
        if end <= start:
            return (0, 0)
        lo = bisect.bisect_right(self.ends, start)
        # Zero-length words exactly at ``start`` still belong to the range.
        while lo > 0 and self.ends[lo - 1] == start and self.starts[lo - 1] == start:
            lo -= 1
        hi = bisect.bisect_left(self.starts, end)
        return (lo, max(lo, hi))

    def words_between(self, start: float, end: float) -> list[TranscribedWord]:
        lo, hi = self.word_range(start, end)
        return [self.word(i) for i in range(lo, hi)]

    def snap_range(self, start: float, end: float) -> Optional[tuple[float, float]]:
        """Widen ``[start, end)`` to whole words: start of the first, end of the last.

        Returns None when no word overlaps the range.
        """
        lo, hi = self.word_range(start, end)
        if hi <= lo:
            return None
        return (self.starts[lo], self.ends[hi - 1])

    def plain_text(self) -> str:
        return " ".join(self.text)

    def plain_text_with_times(self) -> list[tuple[float, float, str]]:
        """Segment lines ``(start, end, text)``, or one line per word when unsegmented."""
        if self.segments:
            return [(s.start, s.end, s.text) for s in self.segments]
        return [(self.starts[i], self.ends[i], self.text[i]) for i in range(len(self))]
