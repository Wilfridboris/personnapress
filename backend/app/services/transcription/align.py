"""Give each timed word the punctuation and casing of the sentence text (Story 31.3).

OpenAI's reference documents ``words[].word`` only as "the text content of
the word"; with ``whisper-1`` the word list carries the spoken token while
the punctuation lives in the segment text (``text: "Hello."`` with
``word: "Hello"``). Captions need readable words, so each word keeps its
``raw`` token and gains a ``text`` (display) form cut from the punctuated
text. The alignment works whichever way the provider behaves: a word that
already carries punctuation matches its token just the same.

Algorithm: split the punctuated text on whitespace into tokens; walk the
words in order; a word matches the next token whose normalised form (letters
and digits only, case folded) equals it, looking a few tokens ahead so a
stray token (a dash on its own, a dropped word) does not derail the rest.
A token that holds several words (``well-known`` against ``well`` and
``known``) is cut at each word's position inside it, so the pieces keep their
own punctuation (``well-`` and ``known.``). A word that cannot be matched
keeps its raw form as display text.
"""
from __future__ import annotations

import unicodedata
from typing import Sequence

#: How many tokens ahead a word may match (skips stray tokens).
LOOKAHEAD_TOKENS = 3


def normalise(token: str) -> str:
    """Letters and digits only, case folded (accents kept)."""
    return "".join(ch for ch in unicodedata.normalize("NFC", token).casefold() if ch.isalnum())


def display_forms(raw_words: Sequence[str], text: str) -> list[str]:
    """Return a display form for every raw word (same length, same order)."""
    tokens = text.split()
    norm_tokens = [normalise(t) for t in tokens]
    out: list[str] = []
    ti = 0  # next unused token
    wi = 0
    n = len(raw_words)
    while wi < n:
        raw = raw_words[wi]
        key = normalise(raw)
        if not key:
            out.append(raw.strip())
            wi += 1
            continue
        matched = False
        for look in range(ti, min(ti + LOOKAHEAD_TOKENS, len(tokens))):
            nt = norm_tokens[look]
            if nt == key:
                out.append(tokens[look])
                ti = look + 1
                wi += 1
                matched = True
                break
            if nt.startswith(key) and len(nt) > len(key):
                # Several words inside one token: consume words while their
                # concatenation is still a prefix of the token.
                joined = key
                end = wi + 1
                while end < n and len(joined) < len(nt):
                    nxt = normalise(raw_words[end])
                    if not nxt or not nt.startswith(joined + nxt):
                        break
                    joined += nxt
                    end += 1
                if joined == nt and end - wi > 1:
                    out.extend(_cut_token(tokens[look], raw_words[wi:end]))
                    ti = look + 1
                    wi = end
                    matched = True
                    break
        if not matched:
            out.append(raw.strip())
            wi += 1
    return out


def _cut_token(token: str, words: Sequence[str]) -> list[str]:
    """Cut ``token`` into one piece per word, each starting where its word does."""
    folded = token.casefold()
    cuts: list[int] = []
    pos = 0
    for i, word in enumerate(words):
        piece = word.strip().casefold()
        idx = folded.find(piece, pos)
        if idx < 0 or (i > 0 and idx <= cuts[-1]):
            # Fall back: the whole token on the first word, raw forms after it.
            return [token] + [w.strip() for w in words[1:]]
        cuts.append(0 if i == 0 else idx)
        pos = idx + len(piece)
    cuts.append(len(token))
    return [token[cuts[i] : cuts[i + 1]] for i in range(len(words))]
