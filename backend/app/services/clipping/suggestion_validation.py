"""Reply schema and in-code validation of clip candidates (Story 31.4).

The model is never trusted. A reply must parse as ``{"clips": [...]}``
(:class:`SuggestionReply`); each item is then checked on its own
(:class:`RawCandidate`) so one bad item never discards the rest. Every kept
candidate is re-derived from the transcript (:func:`snap_candidate`): times
inside the window, snapped to whole words, the end extended to the end of the
sentence when that is cheap, the duration bounds enforced after snapping,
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

from app.services.transcription.store import StoredTranscript

TITLE_MAX_CHARS = 80
HOOK_MAX_CHARS = 160
REASON_MAX_CHARS = 240
#: A model time may sit this far outside its window (rounding) before the item is dropped.
WINDOW_TOLERANCE_SECONDS = 1.0
#: Most items read from one reply (anything after is ignored).
MAX_REPLY_ITEMS = 50

_TERMINAL = (".", "?", "!", "…")
_CLOSERS = "\"')]”’"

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


def _is_terminal(word: str) -> bool:
    return word.rstrip(_CLOSERS).endswith(_TERMINAL)


def segment_last_words(t: StoredTranscript) -> set[int]:
    n = len(t)
    lasts = {seg.first_word - 1 for seg in t.segments if 0 < seg.first_word <= n}
    lasts.add(n - 1)
    return lasts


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
    segment_ends: Optional[set[int]] = None,
) -> tuple[Optional[Candidate], Optional[str]]:
    """Return ``(candidate, None)`` or ``(None, drop reason)``."""
    start, end = float(raw.start), float(raw.end)
    if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
        return None, "inverted"
    if start < window_start - WINDOW_TOLERANCE_SECONDS or end > window_end + WINDOW_TOLERANCE_SECONDS:
        return None, "out_of_range"
    snapped = t.snap_range(start, end)
    if snapped is None:
        return None, "no_words"
    s, e = snapped
    lo, hi = t.word_range(start, end)
    last = hi - 1
    seg_ends = segment_ends if segment_ends is not None else segment_last_words(t)

    # Extend to the end of the sentence (or segment) when cheap.
    if not _is_terminal(t.text[last]) and last not in seg_ends:
        k = last + 1
        while k < len(t) and t.ends[k] - e <= extend_seconds:
            if _is_terminal(t.text[k]) or k in seg_ends:
                if t.ends[k] - s <= max_seconds:
                    last, e = k, t.ends[k]
                break
            k += 1

    # Too long: trim back to the last sentence end that keeps the clip in bounds.
    if e - s > max_seconds:
        k = last - 1
        trimmed = False
        while k >= lo:
            length = t.ends[k] - s
            if length < min_seconds:
                break
            if length <= max_seconds and (_is_terminal(t.text[k]) or k in seg_ends):
                last, e, trimmed = k, t.ends[k], True
                break
            k -= 1
        if not trimmed:
            return None, "too_long"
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
