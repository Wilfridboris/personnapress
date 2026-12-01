/**
 * The timeline of a stored clip (Story 31.6).
 *
 * Turns a clip's trim range and its stored keep-segments (pause cleanup) into
 * a `ClipTimeline` through the shared `buildClipTimeline` (CA-3). This adds no
 * mapping of its own: preview (31.5), captions (31.8), and export (31.9) call
 * this, then read through `sourceToClipTime`, `clipToSourceTime`,
 * `mapSourceRangeToClip`, and `sourceRangesForClip`.
 *
 * Pure logic, no browser dependency.
 */
import type { Clip } from "./clipsApi";
import { buildClipTimeline, type ClipTimeline, type TimeRange } from "./timeline";

export type StoredClipEdit = Pick<Clip, "start_seconds" | "end_seconds" | "keep_segments">;

/**
 * Stored `[[start, end], ...]` keep-segments as time ranges; null stays null
 * (continuous). Malformed entries are skipped, as the server does when it
 * computes the effective duration, so both report the same length.
 */
export function keepSegmentsToRanges(keepSegments: StoredClipEdit["keep_segments"]): TimeRange[] | null {
  if (keepSegments === null || keepSegments === undefined) return null;
  const ranges: TimeRange[] = [];
  for (const entry of keepSegments as unknown[]) {
    if (!Array.isArray(entry) || entry.length < 2) continue;
    const [start, end] = entry as unknown[];
    if (typeof start !== "number" || typeof end !== "number") continue;
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) continue;
    ranges.push({ start, end });
  }
  return ranges;
}

/** The clip timeline: trim plus pause cuts. Throws `RangeError` for invalid stored times. */
export function timelineForClip(clip: StoredClipEdit): ClipTimeline {
  return buildClipTimeline(
    { start: clip.start_seconds, end: clip.end_seconds },
    keepSegmentsToRanges(clip.keep_segments),
  );
}
