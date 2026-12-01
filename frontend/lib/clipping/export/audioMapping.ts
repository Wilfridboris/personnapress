/**
 * Audio mapping for clip export (Story 31.9). Pure, no browser dependency.
 *
 * Output sample m (at `outRate`) is at clip time `m / outRate`. A timeline
 * piece owns the output samples `[roundHalfUp(clipStart * outRate),
 * roundHalfUp(clipEnd * outRate))`, so pieces are contiguous and the total is
 * `roundHalfUp(duration * outRate)`. Sample m of a piece reads source time
 * `sourceStart + (m / outRate - clipStart)`: the same mapping as the video
 * frames (`schedule.ts`), so sync holds across cuts.
 *
 * Resampling is linear interpolation per channel (good enough for speech at
 * 44.1 or 48 kHz into 48 kHz). Mono is copied to both channels; more than two
 * channels keep the first two. Input gaps are filled with silence, overlapping
 * input is dropped, and audio missing at the end is silence. Every piece fades
 * in and out over `fadeSamples` (5 ms by default) so cuts do not click.
 */
import type { ClipTimeline } from "../timeline";
import { roundHalfUp } from "./schedule";

export const DEFAULT_FADE_SECONDS = 0.005;

export interface PieceSamples {
  piece: number;
  sourceStart: number;
  sourceEnd: number;
  clipStart: number;
  /** Absolute output sample range [outStart, outEnd). */
  outStart: number;
  outEnd: number;
}

export function totalOutputSamples(timeline: ClipTimeline, outRate: number): number {
  return roundHalfUp(timeline.duration * outRate);
}

export function pieceSampleRanges(timeline: ClipTimeline, outRate: number): PieceSamples[] {
  return timeline.pieces
    .map((p, i) => ({
      piece: i,
      sourceStart: p.sourceStart,
      sourceEnd: p.sourceEnd,
      clipStart: p.clipStart,
      outStart: roundHalfUp(p.clipStart * outRate),
      outEnd: roundHalfUp(p.clipEnd * outRate),
    }))
    .filter((p) => p.outEnd > p.outStart);
}

export interface AudioBlockInput {
  /** Source time of the first frame, seconds. */
  timestamp: number;
  sampleRate: number;
  /** One Float32Array per channel, equal lengths. */
  planes: readonly Float32Array[];
}

export interface AudioChunk {
  /** Absolute output sample index of the first frame. */
  start: number;
  /** Exactly `channels` planes of equal length. */
  planes: Float32Array[];
}

export interface PieceResampler {
  push(block: AudioBlockInput): AudioChunk | null;
  /** Emit the rest of the piece (silence where input is missing). */
  finish(): AudioChunk | null;
  /** Next output sample index to produce. */
  readonly position: number;
  /** True when the whole piece has been produced. */
  readonly done: boolean;
}

/** Gain for output sample m of a piece: linear ramps of `fade` samples at both ends. */
export function fadeGain(m: number, outStart: number, outEnd: number, fade: number): number {
  if (fade <= 0) return 1;
  const fromStart = (m - outStart + 0.5) / fade;
  const fromEnd = (outEnd - m - 0.5) / fade;
  return Math.max(0, Math.min(1, fromStart, fromEnd));
}

export function createPieceResampler(
  piece: PieceSamples,
  { outRate, channels = 2, fadeSamples }: { outRate: number; channels?: number; fadeSamples?: number },
): PieceResampler {
  const fade = Math.max(0, Math.round(fadeSamples ?? DEFAULT_FADE_SECONDS * outRate));
  let inRate = 0;
  // Input buffer: absolute input index `bufStart` is buffer index 0.
  let buf: Float32Array[] = Array.from({ length: channels }, () => new Float32Array(0));
  let bufStart = 0;
  let written = 0; // input samples appended so far (absolute count from sourceStart)
  let next = piece.outStart;

  const append = (planes: Float32Array[], count: number) => {
    const keep = written - bufStart;
    buf = buf.map((old, c) => {
      const grown = new Float32Array(keep + count);
      grown.set(old.subarray(0, keep));
      grown.set(planes[c].subarray(0, count), keep);
      return grown;
    });
    written += count;
  };

  const inputPos = (m: number) => (m / outRate - piece.clipStart) * inRate;

  const produce = (final: boolean): AudioChunk | null => {
    if (next >= piece.outEnd) return null;
    if (!inRate) {
      if (!final) return null;
      inRate = outRate;
    }
    let end = next;
    while (end < piece.outEnd) {
      const i0 = Math.floor(inputPos(end));
      if (!final && i0 + 1 >= written) break;
      end += 1;
    }
    if (end === next) return null;
    const planes = Array.from({ length: channels }, () => new Float32Array(end - next));
    for (let m = next; m < end; m += 1) {
      const p = inputPos(m);
      const i0 = Math.floor(p);
      const frac = p - i0;
      const gain = fadeGain(m, piece.outStart, piece.outEnd, fade);
      for (let c = 0; c < channels; c += 1) {
        const a = sampleAt(buf[c], i0 - bufStart, i0, written);
        const b = sampleAt(buf[c], i0 + 1 - bufStart, i0 + 1, written);
        planes[c][m - next] = (a + (b - a) * frac) * gain;
      }
    }
    next = end;
    // Drop input no later output needs.
    const keepFrom = Math.max(bufStart, Math.floor(inputPos(next)) - 1);
    if (keepFrom > bufStart) {
      const drop = Math.min(keepFrom, written) - bufStart;
      buf = buf.map((b) => b.slice(drop));
      bufStart += drop;
    }
    return { start: end - planes[0].length, planes };
  };

  return {
    push(block) {
      const frames = block.planes[0]?.length ?? 0;
      if (frames === 0) return null;
      if (!inRate) inRate = block.sampleRate;
      const stereo = toChannels(block.planes, channels);
      // Where this block starts in the input stream, in input samples.
      const expected = Math.round((block.timestamp - piece.sourceStart) * inRate);
      let skip = 0;
      if (expected > written) {
        const gap = expected - written;
        append(Array.from({ length: channels }, () => new Float32Array(gap)), gap);
      } else if (expected < written) {
        skip = Math.min(frames, written - expected);
      }
      if (skip < frames) {
        append(
          stereo.map((p) => p.subarray(skip)),
          frames - skip,
        );
      }
      return produce(false);
    },
    finish() {
      return produce(true);
    },
    get position() {
      return next;
    },
    get done() {
      return next >= piece.outEnd;
    },
  };
}

function sampleAt(buffer: Float32Array, local: number, absolute: number, written: number): number {
  if (absolute < 0 || absolute >= written || local < 0 || local >= buffer.length) return 0;
  return buffer[local];
}

function toChannels(planes: readonly Float32Array[], channels: number): Float32Array[] {
  const out: Float32Array[] = [];
  for (let c = 0; c < channels; c += 1) {
    out.push(planes[Math.min(c, planes.length - 1)]);
  }
  return out;
}
