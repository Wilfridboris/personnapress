"""Merge per-part transcripts into one recording transcript (Story 31.3).

Story 31.2 cuts parts in silence with no overlap; part ``i`` starts at
``start_seconds`` (source time of its first sample) and covers
``duration_seconds``. A word's source time is ``part.start_seconds + word
time in part``. After the offset each word is clamped to its part's span and
to the recording duration, then forced monotonic and non-overlapping
(``start >= previous end``, ``end >= start``), so later stories can bisect
the list and the CA-3 timeline mapping never sees reversed ranges. Times are
rounded to whole milliseconds (Whisper reports centiseconds).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from app.services.transcription.base import TranscribedSegment, TranscribedWord

TIME_DECIMALS = 3


@dataclass(frozen=True)
class PartWords:
    """One part's stored result, as read back from ``source_transcript_parts``."""

    index: int
    start_seconds: float
    duration_seconds: float
    words: Sequence[TranscribedWord]
    segments: Sequence[TranscribedSegment] = ()
    text: str = ""
    language: Optional[str] = None


@dataclass(frozen=True)
class MergedTranscript:
    words: list[TranscribedWord]
    segments: list[TranscribedSegment]
    text: str
    language: Optional[str]


def _r(t: float) -> float:
    return round(t, TIME_DECIMALS)


def merge_parts(parts: Iterable[PartWords], recording_duration: float) -> MergedTranscript:
    """Merge parts (any order) into one ordered, non-overlapping word list."""
    ordered = sorted(parts, key=lambda p: p.index)
    limit = max(0.0, recording_duration)
    words: list[TranscribedWord] = []
    segments: list[TranscribedSegment] = []
    texts: list[str] = []
    languages: dict[str, int] = {}
    prev_end = 0.0
    for part in ordered:
        offset = part.start_seconds
        part_end = min(limit, offset + max(0.0, part.duration_seconds))
        first_index_of_part = len(words)
        index_map: dict[int, int] = {}
        for i, w in enumerate(part.words):
            if not w.raw.strip() or offset + w.start >= limit:
                continue  # blank, or starts at or after the end of the recording
            start = min(max(offset + w.start, offset, prev_end), part_end)
            end = min(max(offset + w.end, start), part_end)
            start, end = _r(start), _r(end)
            if start < prev_end:
                start = prev_end
            if end < start:
                end = start
            index_map[i] = len(words)
            words.append(TranscribedWord(start, end, w.raw.strip(), (w.text or w.raw).strip()))
            prev_end = end
        kept = sorted(index_map)
        for seg in part.segments:
            # Re-point the segment at its first surviving word (ends are fixed below).
            first = next((index_map[j] for j in kept if j >= seg.first_word), None)
            if first is None or (segments and segments[-1].first_word >= first):
                continue
            segments.append(TranscribedSegment(words[first].start, words[first].end, seg.text, first))
        if len(words) > first_index_of_part and part.text.strip():
            texts.append(part.text.strip())
        if part.language and len(words) > first_index_of_part:
            languages[part.language] = languages.get(part.language, 0) + (len(words) - first_index_of_part)
    # Segment ends: never past the next segment's first word.
    fixed: list[TranscribedSegment] = []
    for i, seg in enumerate(segments):
        nxt_first = segments[i + 1].first_word if i + 1 < len(segments) else len(words)
        last_word = max(seg.first_word, nxt_first - 1)
        fixed.append(TranscribedSegment(seg.start, words[last_word].end, seg.text, seg.first_word))
    language = max(languages, key=languages.get) if languages else (ordered[0].language if ordered else None)
    return MergedTranscript(words=words, segments=fixed, text=" ".join(texts), language=language)
