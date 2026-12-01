"""Clip time arithmetic shared by pause cleanup and the clip schema (Story 31.6).

Dependency free on purpose (no database, no services) so response models can
use it. Times are rounded to whole microseconds exactly like the frontend
``roundTime`` in ``frontend/lib/clipping/timeline.ts``.
"""
from __future__ import annotations

import math
from typing import Any, Optional, Sequence

US = 1_000_000


def to_micros(seconds: float) -> int:
    """Whole microseconds, rounded half up: the same as ``Math.round(seconds * 1e6)``."""
    n = seconds * US
    f = math.floor(n)
    return int(f) + 1 if n - f >= 0.5 else int(f)


def round_time(seconds: float) -> float:
    """Round to whole microseconds exactly like the frontend ``roundTime``."""
    return to_micros(seconds) / US


def trim_duration_seconds(start: float, end: float) -> float:
    """Trim length at microsecond resolution (0 when reversed)."""
    return max(0, to_micros(end) - to_micros(start)) / US


def effective_duration_seconds(start: float, end: float, keep_segments: Optional[Sequence[Any]]) -> float:
    """Clip length after cuts, normalised like ``buildClipTimeline`` (clamp, sort, merge).

    Null segments mean continuous (the trim length). Malformed entries are ignored.
    """
    cs, ce = to_micros(start), to_micros(end)
    if ce <= cs:
        return 0.0
    if keep_segments is None:
        return (ce - cs) / US
    ranges: list[tuple[int, int]] = []
    for seg in keep_segments:
        try:
            s, e = float(seg[0]), float(seg[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not (math.isfinite(s) and math.isfinite(e)):
            continue
        a, b = max(to_micros(s), cs), min(to_micros(e), ce)
        if b > a:
            ranges.append((a, b))
    ranges.sort()
    total, cur_s, cur_e = 0, 0, None
    for a, b in ranges:
        if cur_e is not None and a <= cur_e:
            cur_e = max(cur_e, b)
            continue
        if cur_e is not None:
            total += cur_e - cur_s
        cur_s, cur_e = a, b
    if cur_e is not None:
        total += cur_e - cur_s
    return total / US
