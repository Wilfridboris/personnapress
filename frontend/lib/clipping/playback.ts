/**
 * Gap-skipping playback decisions for the clip preview (Story 31.5).
 *
 * The preview plays the long recording in a `<video>` element and jumps over
 * the pauses that cleanup removed (31.6). Every decision reads the shared
 * `ClipTimeline` (CA-3); nothing here re-derives the mapping.
 *
 * Accuracy limits (documented in the epic context):
 * - The player polls the playhead once per animation frame (or per presented
 *   frame through `requestVideoFrameCallback`), about every 16 to 33 ms, and
 *   `timeupdate` alone fires only every 250 ms or so. A piece end can
 *   therefore be overshot by about one frame: up to ~33 ms of the removed
 *   pause is heard. Cuts keep 80 ms of padding on each speech side, so a word
 *   is never clipped by this; the jump is never made before the piece end.
 * - `currentTime = t` seeks are asynchronous and land on the requested time
 *   for audio, but the picture may show the nearest decodable frame until the
 *   seek finishes. A playhead read inside a gap within `SEEK_TOLERANCE` of the
 *   next piece is left to play instead of seeking again (no seek loops).
 *
 * Pure logic, no browser dependency.
 */
import { sourceToClipTime, type ClipTimeline } from "./timeline";

/** Inside a gap, closer than this to the next piece start: just keep playing. */
export const SEEK_TOLERANCE_SECONDS = 0.05;

export type PlaybackPlan =
  | { action: "play" }
  | { action: "seek"; to: number }
  | { action: "stop"; at: number };

/**
 * What to do with the playhead at source time `t` while playing.
 * - before the clip, or inside a removed gap: seek to the next kept piece
 * - at or after the clip end: stop at the clip end
 * - otherwise keep playing
 */
export function planPlayback(timeline: ClipTimeline, t: number): PlaybackPlan {
  const pieces = timeline.pieces;
  if (pieces.length === 0) return { action: "stop", at: timeline.trim.start };
  const last = pieces[pieces.length - 1];
  if (!Number.isFinite(t) || t >= last.sourceEnd) return { action: "stop", at: last.sourceEnd };
  for (const piece of pieces) {
    if (t < piece.sourceStart) {
      return piece.sourceStart - t <= SEEK_TOLERANCE_SECONDS
        ? { action: "play" }
        : { action: "seek", to: piece.sourceStart };
    }
    if (t < piece.sourceEnd) return { action: "play" };
  }
  return { action: "stop", at: last.sourceEnd };
}

/** Where playback starts (and restarts): the first kept piece. */
export function clipStartSource(timeline: ClipTimeline): number {
  return timeline.pieces.length > 0 ? timeline.pieces[0].sourceStart : timeline.trim.start;
}

/** Clip time shown for a source playhead: gaps show the cut point, outside the clip 0 or the end. */
export function displayClipTime(timeline: ClipTimeline, t: number): number {
  const mapped = sourceToClipTime(timeline, t, true);
  if (mapped !== null) return mapped;
  const first = timeline.pieces[0];
  return first && t < first.sourceStart ? 0 : timeline.duration;
}

/** `0:07.3` style clip time (tenths). */
export function formatClipTime(seconds: number): string {
  const tenths = Math.max(0, Math.round(seconds * 10));
  const m = Math.floor(tenths / 600);
  const s = (tenths - m * 600) / 10;
  return `${m}:${s.toFixed(1).padStart(4, "0")}`;
}
