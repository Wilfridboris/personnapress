"""Sentence boundaries of a stored transcript, as word indexes.

Transcript segments are not sentences: Whisper breaks them every few seconds,
often in the middle of one. Punctuation ends a sentence; a stretch without any
(a transcript, or one part of it, that came back unpunctuated) falls back to
its segments.
"""
from __future__ import annotations

import re
from typing import Iterable

from app.services.transcription.store import StoredTranscript

#: Latin, full-width and half-width, Hindi, Urdu and Arabic, Burmese and Khmer. Thai and Lao have no such sign.
_TERMINAL = (".", "?", "!", "…", "。", "？", "！", "．", "｡", "।", "॥", "۔", "؟", "။", "។")
_OPENERS = "\"'([“‘«¿¡「『（【《"
_CLOSERS = "\"')]”’»」』）】》"
#: More words than this without a sentence end count as unpunctuated.
MAX_WORDS_WITHOUT_END = 50
#: Titles whose period is followed by a name, not by a new sentence.
_TITLES = frozenset({"mr.", "mrs.", "ms.", "dr.", "prof.", "vs."})
#: Initials and dotted abbreviations: "J.", "U.S.", "p.m.".
_INITIALS_RE = re.compile(r"(?:[^\W\d_]\.)+")

#: Characters of scripts that put no space between words: Thai, Lao, Burmese, Khmer, Japanese and Chinese, with the
#: full-width letters, digits and marks of the last two. Korean does put one.
_UNSPACED_RE = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3000-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\ua9e0-\ua9ff\uaa60-\uaa7f"
    "\uf900-\ufaff\uff00-\uff9f\U00020000-\U0003ffff]"
)


def join_words(words: Iterable[str]) -> str:
    """The words as one text. A space goes between two of them, unless both sides are written without spaces."""
    joined, last = "", None
    for word in words:
        if last is not None and not (last and word and _UNSPACED_RE.match(last[-1]) and _UNSPACED_RE.match(word)):
            joined += " "
        joined += word
        last = word
    return joined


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
