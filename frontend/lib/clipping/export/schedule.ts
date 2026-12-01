/**
 * Output frame scheduling for clip export (Story 31.9). Pure, no browser
 * dependency; the cloud renderer (31.13) mirrors these rules.
 *
 * Rules:
 * - The output has `frameCount = max(1, roundHalfUp(duration * fps))` frames.
 *   Frame n is shown at clip time `n / fps` (rounded to the timeline's
 *   microsecond resolution) and lasts `1 / fps`.
 * - Frame n belongs to the timeline piece whose half-open clip range holds its
 *   clip time; its source time is `sourceStart + (clipTime - clipStart)`, so
 *   video and audio come from the SAME mapping (CA-3) and stay in sync across
 *   cuts.
 * - Each output frame shows the latest decoded source frame whose timestamp is
 *   at or before its source time (plus `FRAME_PICK_EPSILON`), and the first
 *   decoded frame when none is that early. This handles variable frame rate
 *   and sources above 30 fps (extra frames are skipped) deterministically; a
 *   source below 30 fps repeats frames.
 */
import { roundTime, type ClipTimeline } from "../timeline";

/** Tolerance for float noise when comparing a frame timestamp with a target time. */
export const FRAME_PICK_EPSILON = 1e-4;

export interface PieceFrames {
  /** Index of the piece in `timeline.pieces`. */
  piece: number;
  sourceStart: number;
  sourceEnd: number;
  /** First output frame index of this piece. */
  firstFrame: number;
  /** Source time of each output frame of this piece, ascending. */
  sourceTimes: number[];
  /** Clip time of each output frame of this piece, ascending. */
  clipTimes: number[];
}

export interface FramePlan {
  frameRate: number;
  frameCount: number;
  /** Seconds of output video: frameCount / frameRate. */
  duration: number;
  pieces: PieceFrames[];
}

export function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}

export function frameCountFor(duration: number, frameRate: number): number {
  if (!(duration > 0) || !(frameRate > 0)) return 0;
  return Math.max(1, roundHalfUp(duration * frameRate));
}

/** Plan every output frame of a clip timeline at a frame rate. */
export function planOutputFrames(timeline: ClipTimeline, frameRate: number): FramePlan {
  if (!(frameRate > 0) || !Number.isFinite(frameRate)) throw new RangeError("frameRate must be positive");
  const frameCount = frameCountFor(timeline.duration, frameRate);
  const pieces: PieceFrames[] = timeline.pieces.map((p, i) => ({
    piece: i,
    sourceStart: p.sourceStart,
    sourceEnd: p.sourceEnd,
    firstFrame: -1,
    sourceTimes: [],
    clipTimes: [],
  }));
  let k = 0;
  for (let n = 0; n < frameCount; n += 1) {
    const c = roundTime(n / frameRate);
    // Advance to the piece whose [clipStart, clipEnd) holds c; frames past the
    // last piece end (rounding up of the count) stay on the last piece.
    while (k < timeline.pieces.length - 1 && c >= timeline.pieces[k].clipEnd) k += 1;
    const p = timeline.pieces[k];
    if (!p) break;
    const target = pieces[k];
    if (target.firstFrame < 0) target.firstFrame = n;
    const s = roundTime(Math.min(p.sourceEnd, p.sourceStart + (c - p.clipStart)));
    target.sourceTimes.push(s);
    target.clipTimes.push(c);
  }
  return {
    frameRate,
    frameCount,
    duration: frameCount / frameRate,
    pieces: pieces.filter((p) => p.sourceTimes.length > 0),
  };
}

/**
 * Streaming picker for one piece. Feed decoded frame timestamps in order:
 * `before(ts)` returns the target indexes that must show the frame held
 * BEFORE this one (or this one, when nothing is held yet); `rest()` returns
 * the targets left at the end of the stream (they show the last held frame).
 */
export interface FramePicker {
  before(timestamp: number): number[];
  rest(): number[];
  /** True when every target has been assigned. */
  done(): boolean;
}

export function createFramePicker(targets: readonly number[]): FramePicker {
  let next = 0;
  return {
    before(timestamp) {
      const out: number[] = [];
      while (next < targets.length && targets[next] < timestamp - FRAME_PICK_EPSILON) {
        out.push(next);
        next += 1;
      }
      return out;
    },
    rest() {
      const out: number[] = [];
      while (next < targets.length) {
        out.push(next);
        next += 1;
      }
      return out;
    },
    done: () => next >= targets.length,
  };
}

/**
 * Which decoded frame (by index into `timestamps`) each target shows, using
 * the same streaming rule as the export. -1 when there is no frame at all.
 * For tests and the cloud mirror.
 */
export function pickFrames(targets: readonly number[], timestamps: readonly number[]): number[] {
  const picker = createFramePicker(targets);
  const chosen = new Array<number>(targets.length).fill(-1);
  let held = -1;
  for (let i = 0; i < timestamps.length; i += 1) {
    for (const t of picker.before(timestamps[i])) chosen[t] = held >= 0 ? held : i;
    held = i;
    if (picker.done()) break;
  }
  for (const t of picker.rest()) chosen[t] = held;
  return chosen;
}
