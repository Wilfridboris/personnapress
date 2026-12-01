/**
 * The shared timeline mapping (CA-3, Epic 31).
 *
 * ONE place converts between source time (seconds in the long recording) and
 * clip time (seconds in the finished clip) for a trim range plus an optional
 * list of keep-segments (Story 31.6 pause cleanup). Preview (31.5), captions
 * (31.8), and export (31.9, and 31.13 through the edit description) all read
 * from a `ClipTimeline` built here; nothing else may re-derive the mapping.
 *
 * Pure logic, no browser dependency.
 *
 * Conventions:
 * - All times are seconds. Internally they are rounded to whole microseconds
 *   (`TIME_RESOLUTION_US`) so repeated conversions never drift.
 * - Ranges are half-open `[start, end)`, except that the very end of the clip
 *   maps to itself so a caller can ask where the clip ends.
 * - `keepSegments` null or undefined means "no pause cleanup": the whole trim
 *   range is kept. An empty array means nothing is kept (duration 0).
 * - Segments are clamped to the trim range, sorted, and overlapping or
 *   touching segments are merged.
 */

export interface TimeRange {
  start: number;
  end: number;
}

export interface TimelinePiece {
  sourceStart: number;
  sourceEnd: number;
  clipStart: number;
  clipEnd: number;
}

export interface ClipTimeline {
  /** The normalised trim range in source time. */
  trim: TimeRange;
  /** Kept pieces in source order; clip time is contiguous across them. */
  pieces: readonly TimelinePiece[];
  /** Effective clip duration in seconds (sum of the pieces). */
  duration: number;
}

export const TIME_RESOLUTION_US = 1_000_000;

/** Round a time in seconds to the timeline resolution (one microsecond). */
export function roundTime(seconds: number): number {
  return toSeconds(toMicros(seconds));
}

function toMicros(seconds: number): number {
  return Math.round(seconds * TIME_RESOLUTION_US);
}

function toSeconds(micros: number): number {
  return micros / TIME_RESOLUTION_US;
}

function assertFiniteTime(value: number, label: string): void {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new RangeError(`${label} must be a finite number of seconds`);
  }
}

interface MicroRange {
  start: number;
  end: number;
}

/**
 * Build the clip timeline for a trim range and optional keep-segments.
 * Throws `RangeError` for a non-finite, negative, or reversed trim range and
 * for a non-finite or reversed keep-segment.
 */
export function buildClipTimeline(
  trim: TimeRange,
  keepSegments?: readonly TimeRange[] | null,
): ClipTimeline {
  assertFiniteTime(trim.start, "Trim start");
  assertFiniteTime(trim.end, "Trim end");
  const trimStart = toMicros(trim.start);
  const trimEnd = toMicros(trim.end);
  if (trimStart < 0) throw new RangeError("Trim start cannot be negative");
  if (trimEnd < trimStart) throw new RangeError("Trim end is before trim start");

  let kept: MicroRange[];
  if (keepSegments === null || keepSegments === undefined) {
    kept = trimEnd > trimStart ? [{ start: trimStart, end: trimEnd }] : [];
  } else {
    const clamped: MicroRange[] = [];
    for (const segment of keepSegments) {
      assertFiniteTime(segment.start, "Keep-segment start");
      assertFiniteTime(segment.end, "Keep-segment end");
      const start = toMicros(segment.start);
      const end = toMicros(segment.end);
      if (end < start) throw new RangeError("Keep-segment end is before its start");
      const s = Math.max(start, trimStart);
      const e = Math.min(end, trimEnd);
      if (e > s) clamped.push({ start: s, end: e });
    }
    clamped.sort((a, b) => a.start - b.start || a.end - b.end);
    kept = [];
    for (const range of clamped) {
      const last = kept[kept.length - 1];
      if (last && range.start <= last.end) {
        last.end = Math.max(last.end, range.end);
      } else {
        kept.push({ ...range });
      }
    }
  }

  const pieces: TimelinePiece[] = [];
  let clipCursor = 0;
  for (const range of kept) {
    const length = range.end - range.start;
    pieces.push({
      sourceStart: toSeconds(range.start),
      sourceEnd: toSeconds(range.end),
      clipStart: toSeconds(clipCursor),
      clipEnd: toSeconds(clipCursor + length),
    });
    clipCursor += length;
  }

  return {
    trim: { start: toSeconds(trimStart), end: toSeconds(trimEnd) },
    pieces,
    duration: toSeconds(clipCursor),
  };
}

/**
 * Map a source time to clip time. Returns null when the time is outside the
 * kept range, or inside a removed gap between two pieces. With
 * `snapToCut` true, a time inside a removed gap maps to the cut point (the
 * clip time where the next piece starts); times before the first piece or
 * after the last one still return null.
 */
export function sourceToClipTime(
  timeline: ClipTimeline,
  sourceTime: number,
  snapToCut = false,
): number | null {
  if (!Number.isFinite(sourceTime)) return null;
  const t = toMicros(sourceTime);
  const pieces = timeline.pieces;
  if (pieces.length === 0) return null;

  for (let i = 0; i < pieces.length; i += 1) {
    const piece = pieces[i];
    const start = toMicros(piece.sourceStart);
    const end = toMicros(piece.sourceEnd);
    const isLast = i === pieces.length - 1;
    if (t >= start && (t < end || (isLast && t === end))) {
      return toSeconds(toMicros(piece.clipStart) + (t - start));
    }
    if (t < start) {
      // t sits before this piece: either in the gap before it or before the clip.
      // A removed gap collapses to one instant in clip time (the cut point).
      if (i === 0) return null;
      return snapToCut ? piece.clipStart : null;
    }
  }
  return null;
}

/**
 * Map a clip time to source time. Returns null outside `[0, duration]`.
 * A clip time on a cut boundary maps to the start of the following piece
 * (playback continues there); the clip end maps to the last piece's end.
 */
export function clipToSourceTime(
  timeline: ClipTimeline,
  clipTime: number,
): number | null {
  if (!Number.isFinite(clipTime)) return null;
  const c = toMicros(clipTime);
  const pieces = timeline.pieces;
  if (pieces.length === 0 || c < 0) return null;

  for (let i = 0; i < pieces.length; i += 1) {
    const piece = pieces[i];
    const clipStart = toMicros(piece.clipStart);
    const clipEnd = toMicros(piece.clipEnd);
    const isLast = i === pieces.length - 1;
    if (c >= clipStart && (c < clipEnd || (isLast && c === clipEnd))) {
      return toSeconds(toMicros(piece.sourceStart) + (c - clipStart));
    }
  }
  return null;
}

/**
 * Map a source range (for example one word) to the clip ranges where it is
 * visible. Parts that land next to each other in clip time (a word that
 * straddles a removed pause) are merged into one range. Returns [] when no
 * part of the range is kept. Zero-length ranges map to a zero-length range
 * when the instant is kept.
 */
export function mapSourceRangeToClip(
  timeline: ClipTimeline,
  range: TimeRange,
): TimeRange[] {
  assertFiniteTime(range.start, "Range start");
  assertFiniteTime(range.end, "Range end");
  const start = toMicros(range.start);
  const end = toMicros(range.end);
  if (end < start) throw new RangeError("Range end is before its start");

  if (end === start) {
    const at = sourceToClipTime(timeline, range.start);
    return at === null ? [] : [{ start: at, end: at }];
  }

  const out: MicroRange[] = [];
  for (const piece of timeline.pieces) {
    const pieceStart = toMicros(piece.sourceStart);
    const pieceEnd = toMicros(piece.sourceEnd);
    const s = Math.max(start, pieceStart);
    const e = Math.min(end, pieceEnd);
    if (e <= s) continue;
    const offset = toMicros(piece.clipStart) - pieceStart;
    const mapped = { start: s + offset, end: e + offset };
    const last = out[out.length - 1];
    if (last && mapped.start <= last.end) {
      last.end = Math.max(last.end, mapped.end);
    } else {
      out.push(mapped);
    }
  }
  return out.map((r) => ({ start: toSeconds(r.start), end: toSeconds(r.end) }));
}

/** The source ranges to decode, in order, to render the clip (export, preview). */
export function sourceRangesForClip(timeline: ClipTimeline): TimeRange[] {
  return timeline.pieces.map((p) => ({ start: p.sourceStart, end: p.sourceEnd }));
}
