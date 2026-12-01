"""Reply schema and in-code validation of clip candidates (Story 31.4).

The model is never trusted. A reply must parse as ``{"clips": [...]}``
(:class:`SuggestionReply`); each item is then checked on its own
(:class:`RawCandidate`) so one bad item never discards the rest. Every kept
candidate is re-derived from the transcript (:func:`snap_candidate`): times
inside the window, snapped to whole words, the start and the end moved to
sentence edges when that is cheap, a slightly short moment grown by whole
sentences, the duration bounds enforced after snapping,
text sanitised. :func:`select_candidates` then drops overlapping duplicates
(the higher score wins) and caps the count.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.clipping.sentences import sentence_last_words
from app.services.transcription.store import StoredTranscript

TITLE_MAX_CHARS = 80
HOOK_MAX_CHARS = 160
REASON_MAX_CHARS = 240
#: A model time may sit this far outside its window (rounding) before the item is dropped.
WINDOW_TOLERANCE_SECONDS = 1.0
#: Slack for times printed with two decimals.
TIME_ROUNDING_SECONDS = 0.01
#: Most items read from one reply (anything after is ignored).
MAX_REPLY_ITEMS = 50

#: A moment at least this share of the minimum length grows to it; a shorter one is dropped.
GROW_MIN_SHARE = 0.5
#: A silence this long between two sentences stops the growth (likely another topic).
GROW_MAX_PAUSE_SECONDS = 2.0

_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # pictographs, emoticons, transport, symbols
    "\U0001F1E6-\U0001F1FF"  # regional indicators
    "☀-➿"          # misc symbols and dingbats
    "⬀-⯿"          # arrows and stars used as emoji
    "︀-️"          # variation selectors
    "‍"                 # zero-width joiner
    "⃣"                 # keycap
    "]+"
)
_CONTROL_RE = re.compile(r"[\u0000-\u001F\u007F-\u009F​  ]")


class ReplyFormatError(ValueError):
    """The reply is not the required JSON shape (one repair attempt follows)."""


class RawCandidate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    # Generous bounds only against runaway output; sanitising caps the stored text.
    title: str = Field(min_length=1, max_length=5000)
    hook: str = Field(default="", max_length=5000)
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    reason: str = Field(default="", max_length=5000)


class SuggestionReply(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clips: list[Any]


@dataclass
class Candidate:
    """A validated, word-snapped candidate (source seconds)."""

    start: float
    end: float
    title: str
    hook: Optional[str]
    score: int
    reason: Optional[str]
    window: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Candidate":
        return cls(
            start=float(data["start"]),
            end=float(data["end"]),
            title=str(data["title"]),
            hook=data.get("hook"),
            score=int(data["score"]),
            reason=data.get("reason"),
            window=int(data.get("window", 0)),
        )


# ── Reply parsing ────────────────────────────────────────────────────────────


def _json_text(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
    first, last = text.find("{"), text.rfind("}")
    if first == -1 or last <= first:
        raise ReplyFormatError("no JSON object")
    return text[first : last + 1]


def parse_reply(raw: str) -> tuple[list[RawCandidate], int]:
    """Parse one reply. Returns ``(valid items, dropped item count)``; raises :class:`ReplyFormatError`."""
    try:
        data = json.loads(_json_text(raw))
    except json.JSONDecodeError as exc:
        raise ReplyFormatError(f"invalid JSON at position {exc.pos}") from exc
    try:
        reply = SuggestionReply.model_validate(data)
    except ValidationError as exc:
        raise ReplyFormatError("missing a clips list") from exc
    valid: list[RawCandidate] = []
    dropped = 0
    for item in reply.clips[:MAX_REPLY_ITEMS]:
        try:
            valid.append(RawCandidate.model_validate(item))
        except ValidationError:
            dropped += 1
    return valid, dropped + max(0, len(reply.clips) - MAX_REPLY_ITEMS)


# ── Text ─────────────────────────────────────────────────────────────────────


def sanitize_text(value: Optional[str], max_chars: int) -> str:
    """Plain single-line text: no emoji, no em-dash or double hyphen, capped at a word boundary."""
    text = value or ""
    text = _CONTROL_RE.sub(" ", text)
    text = _EMOJI_RE.sub("", text)
    text = text.replace("—", ", ").replace("―", ", ").replace("–", "-")
    text = re.sub(r"\s*-{2,}\s*", ", ", text)
    text = re.sub(r"#(\w)", r"\1", text)  # no hashtags
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r",(\s*,)+", ",", text)
    text = text.strip(" ,;:")
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if len(text) > max_chars:
        cut = text[:max_chars]
        space = cut.rfind(" ")
        if space >= max_chars // 2:
            cut = cut[:space]
        text = cut.rstrip(" ,;:-")
    return text


def one_sentence(value: Optional[str], max_chars: int = REASON_MAX_CHARS) -> str:
    text = sanitize_text(value, 10_000)
    match = re.search(r"[.!?](\s|$)", text)
    if match:
        text = text[: match.start() + 1]
    return sanitize_text(text, max_chars)


# ── Snapping and bounds ──────────────────────────────────────────────────────


def _grow(
    t: StoredTranscript, lo: int, last: int, ends: set[int], *, min_seconds: float, max_seconds: float,
    window_start: float, window_end: float,
) -> tuple[int, int]:
    """Add whole sentences until the range is ``min_seconds`` long: after it first, then before it.

    The sentences after a moment usually finish its thought and keep its
    opening line. Returns the range unchanged when it cannot reach the minimum.
    """
    first, final = lo, last
    while t.ends[final] - t.starts[first] < min_seconds and final + 1 < len(t):
        k = final + 1
        while k not in ends:
            k += 1
        if (
            t.starts[final + 1] - t.ends[final] > GROW_MAX_PAUSE_SECONDS
            or t.ends[k] > window_end + WINDOW_TOLERANCE_SECONDS
            or t.ends[k] - t.starts[first] > max_seconds
        ):
            break
        final = k
    while t.ends[final] - t.starts[first] < min_seconds and first > 0:
        k = first - 1
        while k > 0 and k - 1 not in ends:
            k -= 1
        if (
            t.starts[first] - t.ends[first - 1] > GROW_MAX_PAUSE_SECONDS
            or t.starts[k] < window_start - WINDOW_TOLERANCE_SECONDS
            or t.ends[final] - t.starts[k] > max_seconds
        ):
            break
        first = k
    return (first, final) if t.ends[final] - t.starts[first] >= min_seconds else (lo, last)


def _sentence_start(
    t: StoredTranscript, lo: int, last: int, ends: set[int], *, reach: float, min_seconds: float, max_seconds: float
) -> int:
    """The sentence start nearest to word ``lo`` within ``reach`` seconds, or ``lo`` itself.

    Moving forward drops the tail of a sentence the clip would open with, so it
    is taken only when the clip stays at least ``min_seconds`` long; moving back
    only when it stays within ``max_seconds``. A tie goes back, which keeps
    every word that was chosen.
    """
    if lo == 0 or lo - 1 in ends:
        return lo
    back = lo - 1
    while back > 0 and back - 1 not in ends and t.starts[lo] - t.starts[back] <= reach:
        back -= 1
    ahead = lo + 1
    while ahead <= last and ahead - 1 not in ends and t.starts[ahead] - t.starts[lo] <= reach:
        ahead += 1
    options = []
    length = t.ends[last] - t.starts[lo]
    too_long = length <= max_seconds < t.ends[last] - t.starts[back]
    if t.starts[lo] - t.starts[back] <= reach and not too_long:
        options.append((t.starts[lo] - t.starts[back], back))
    if ahead <= last and t.starts[ahead] - t.starts[lo] <= reach and t.ends[last] - t.starts[ahead] >= min_seconds:
        options.append((t.starts[ahead] - t.starts[lo], ahead))
    return min(options, key=lambda option: option[0])[1] if options else lo


def snap_candidate(
    t: StoredTranscript,
    raw: RawCandidate,
    *,
    window_start: float,
    window_end: float,
    min_seconds: float,
    max_seconds: float,
    extend_seconds: float,
    window: int = 0,
    sentence_ends: Optional[set[int]] = None,
) -> tuple[Optional[Candidate], Optional[str]]:
    """Return ``(candidate, None)`` or ``(None, drop reason)``."""
    start, end = float(raw.start), float(raw.end)
    if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
        return None, "inverted"
    if start < window_start - WINDOW_TOLERANCE_SECONDS or end > window_end + WINDOW_TOLERANCE_SECONDS:
        return None, "out_of_range"
    # The model copies times printed with two decimals: without this slack a
    # rounded edge would pull in the word on the other side of it.
    if end - start > 4 * TIME_ROUNDING_SECONDS:
        start, end = start + TIME_ROUNDING_SECONDS, end - TIME_ROUNDING_SECONDS
    snapped = t.snap_range(start, end)
    if snapped is None:
        return None, "no_words"
    s, e = snapped
    lo, hi = t.word_range(start, end)
    last = hi - 1
    ends = sentence_ends if sentence_ends is not None else sentence_last_words(t)

    # Open on a sentence, not in the middle of one, when that is cheap.
    start_word = _sentence_start(t, lo, last, ends, reach=extend_seconds, min_seconds=min_seconds, max_seconds=max_seconds)
    if start_word != lo:
        lo, s = start_word, t.starts[start_word]

    # Extend to the end of the sentence when cheap; else drop a short unfinished tail.
    if last not in ends:
        extended = False
        k = last + 1
        while k < len(t) and t.ends[k] - e <= extend_seconds:
            if k in ends:
                if t.ends[k] - s <= max_seconds:
                    last, e, extended = k, t.ends[k], True
                break
            k += 1
        if not extended:
            k = last - 1
            while k >= lo and e - t.ends[k] <= extend_seconds:
                if k in ends:
                    if t.ends[k] - s >= min_seconds:
                        last, e = k, t.ends[k]
                    break
                k -= 1

    # Too long: trim back to the last sentence end that keeps the clip in bounds.
    if e - s > max_seconds:
        k = last - 1
        trimmed = False
        while k >= lo:
            length = t.ends[k] - s
            if length < min_seconds:
                break
            if length <= max_seconds and k in ends:
                last, e, trimmed = k, t.ends[k], True
                break
            k -= 1
        if not trimmed:
            return None, "too_long"
    # The model often proposes a moment a little under the minimum.
    if min_seconds * GROW_MIN_SHARE <= e - s < min_seconds:
        lo, last = _grow(
            t, lo, last, ends, min_seconds=min_seconds, max_seconds=max_seconds,
            window_start=window_start, window_end=window_end,
        )
        s, e = t.starts[lo], t.ends[last]
    if e - s < min_seconds:
        return None, "too_short"

    words = t.text[lo : last + 1]
    title = sanitize_text(raw.title, TITLE_MAX_CHARS) or sanitize_text(" ".join(words[:8]), TITLE_MAX_CHARS)
    if not title:
        return None, "no_title"
    hook = sanitize_text(raw.hook, HOOK_MAX_CHARS) or None
    reason = one_sentence(raw.reason) or None
    score = max(0, min(100, int(round(raw.score))))
    return Candidate(start=s, end=e, title=title, hook=hook, score=score, reason=reason, window=window), None


def overlap_seconds(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def select_candidates(
    candidates: Iterable[Candidate],
    *,
    max_count: int,
    tolerance_seconds: float,
    protected: Iterable[tuple[float, float]] = (),
) -> list[Candidate]:
    """Best first; drop a candidate that overlaps a kept one (or a protected range) by more than the tolerance."""
    kept: list[Candidate] = []
    blocked = list(protected)
    for c in sorted(candidates, key=lambda c: (-c.score, c.start, c.end)):
        if len(kept) >= max_count:
            break
        if any(overlap_seconds(c.start, c.end, s, e) > tolerance_seconds for s, e in blocked):
            continue
        if any(overlap_seconds(c.start, c.end, k.start, k.end) > tolerance_seconds for k in kept):
            continue
        kept.append(c)
    return kept
