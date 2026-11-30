/**
 * Client-side word snapping for trim and transcript selection (Story 31.5).
 *
 * Mirrors the server (`StoredTranscript.snap_range` and
 * `clip_review.snap_and_bound`) so handles land where the server will put
 * them. The server stays the authority: the saved clip it returns wins.
 *
 * Words are the loaded transcript words, in order (`i` ascending, times
 * ascending and non-overlapping). Pure logic.
 */
import type { TranscriptWord } from "./transcriptionApi";

/** Mirrors `CLIP_MIN_SECONDS` and `CLIP_MAX_SECONDS` in `backend/app/services/clipping_limits.py`. */
export const CLIP_MIN_SECONDS = 15;
export const CLIP_MAX_SECONDS = 90;

/** Word steps for a modified arrow key (Shift or Page keys). */
export const LARGE_WORD_STEP = 5;

/** An inclusive range of positions in a word array. */
export interface WordSpan {
  first: number;
  last: number;
}

export type RangeProblem = "no_words" | "too_short" | "too_long" | null;

const US = 1_000_000;
const micros = (s: number) => Math.round(s * US);

/** First position whose word ends after `t` (lower bound by end). */
function firstEndingAfter(words: readonly TranscriptWord[], t: number): number {
  let lo = 0;
  let hi = words.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].end <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** First position whose word starts at or after `t`. */
function firstStartingAtOrAfter(words: readonly TranscriptWord[], t: number): number {
  let lo = 0;
  let hi = words.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].start < t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** Words overlapping the half-open source range `[start, end)`, as positions; null when none (as `snap_range`). */
export function wordSpanForRange(words: readonly TranscriptWord[], start: number, end: number): WordSpan | null {
  if (!(end > start)) return null;
  let lo = firstEndingAfter(words, start);
  while (lo > 0 && words[lo - 1].end === start && words[lo - 1].start === start) lo -= 1;
  const hi = firstStartingAtOrAfter(words, end);
  if (hi <= lo) return null;
  return { first: lo, last: hi - 1 };
}

/** Source range of an inclusive word span. */
export function spanRange(words: readonly TranscriptWord[], span: WordSpan): { start: number; end: number } {
  return { start: words[span.first].start, end: words[span.last].end };
}

/** Why a span cannot be a clip (as the server would refuse it), or null when it can. */
export function spanProblem(words: readonly TranscriptWord[], span: WordSpan | null): RangeProblem {
  if (!span || span.first < 0 || span.last >= words.length || span.last < span.first) return "no_words";
  const { start, end } = spanRange(words, span);
  const length = micros(end) - micros(start);
  if (length < micros(CLIP_MIN_SECONDS)) return "too_short";
  if (length > micros(CLIP_MAX_SECONDS)) return "too_long";
  return null;
}

export function problemMessage(problem: RangeProblem): string | null {
  switch (problem) {
    case "no_words":
      return "Choose a range with spoken words.";
    case "too_short":
      return `A clip must be at least ${CLIP_MIN_SECONDS} seconds long.`;
    case "too_long":
      return `A clip can be at most ${CLIP_MAX_SECONDS} seconds long.`;
    default:
      return null;
  }
}

/**
 * Move one handle of a span by `delta` words. The start handle never passes
 * the end handle and the reverse (a clip keeps at least one word).
 */
export function stepSpan(
  span: WordSpan,
  handle: "start" | "end",
  delta: number,
  wordCount: number,
): WordSpan {
  if (handle === "start") {
    const first = Math.min(Math.max(0, span.first + delta), span.last);
    return { ...span, first };
  }
  const last = Math.max(Math.min(wordCount - 1, span.last + delta), span.first);
  return { ...span, last };
}

/** The word position nearest to a source time for a handle: the start handle snaps to word starts, the end handle to word ends. */
export function nearestBoundary(words: readonly TranscriptWord[], t: number, handle: "start" | "end"): number {
  if (words.length === 0) return -1;
  let best = 0;
  let bestDistance = Infinity;
  // Words are sorted: search near the bisection point.
  const pivot = firstEndingAfter(words, t);
  for (let k = Math.max(0, pivot - 2); k <= Math.min(words.length - 1, pivot + 2); k += 1) {
    const edge = handle === "start" ? words[k].start : words[k].end;
    const distance = Math.abs(edge - t);
    if (distance < bestDistance) {
      best = k;
      bestDistance = distance;
    }
  }
  return best;
}

/** Position of the word being spoken at source time `t`, or -1 (between words or outside). */
export function wordAt(words: readonly TranscriptWord[], t: number): number {
  const k = firstEndingAfter(words, t);
  return k < words.length && words[k].start <= t ? k : -1;
}
