"""Sentence boundaries of a stored transcript, as word indexes.

Transcript segments are not sentences: Whisper breaks them every few seconds,
often in the middle of one. Punctuation ends a sentence; a stretch without any
(a transcript, or one part of it, that came back unpunctuated) falls back to
its segments.
"""
from __future__ import annotations

import re

from app.services.transcription.store import StoredTranscript

_TERMINAL = (".", "?", "!", "…", "。", "？", "！")
_OPENERS = "\"'([“‘«¿¡「"
_CLOSERS = "\"')]”’»」"
#: More words than this without a sentence end count as unpunctuated.
MAX_WORDS_WITHOUT_END = 50
#: Titles whose period is followed by a name, not by a new sentence.
_TITLES = frozenset({"mr.", "mrs.", "ms.", "dr.", "prof.", "vs."})
#: Initials and dotted abbreviations: "J.", "U.S.", "p.m.".
_INITIALS_RE = re.compile(r"(?:[^\W\d_]\.)+")


def is_terminal(word: str) -> bool:
    return word.rstrip(_CLOSERS).endswith(_TERMINAL)


def _starts_capitalised(word: str) -> bool:
    """"Then", "5", "iPhone"; not "then"."""
    bare = word.lstrip(_OPENERS)
    return not bare[:1].islower() or bare[1:2].isupper()


def _could_end(text: list[str], i: int) -> bool:
    word = text[i]
    if not is_terminal(word):
        return False
    if i + 1 >= len(text):
        return True
    bare = word.lstrip(_OPENERS).rstrip(_CLOSERS)
    if bare.lower() in _TITLES or (_INITIALS_RE.fullmatch(bare) and bare != "I."):
        return False
    return not (bare.lower() == "no." and text[i + 1].lstrip(_OPENERS)[:1].isdigit())


def sentence_last_words(t: StoredTranscript) -> set[int]:
    """Indexes of words that end a sentence; the last word always does."""
    n = len(t)
    if n == 0:
        return set()
    candidates = [i for i in range(n) if _could_end(t.text, i)]
    inner = [i for i in candidates if i + 1 < n]
    # Where sentences open with a capital, a lowercase word after a period
    # continues ("e.g. this", "so... yeah"). A transcript in lowercase has no such sign.
    capitals = sum(_starts_capitalised(t.text[i + 1]) for i in inner)
    if capitals * 2 >= len(inner):
        candidates = [i for i in candidates if i + 1 >= n or _starts_capitalised(t.text[i + 1])]
    ends = set(candidates)
    ends.add(n - 1)
    segment_ends = sorted({seg.first_word - 1 for seg in t.segments if 0 < seg.first_word <= n})
    previous = -1
    for end in sorted(ends):
        if end - previous > MAX_WORDS_WITHOUT_END:
            ends.update(i for i in segment_ends if previous < i < end)
        previous = end
    return ends
