/**
 * Reframe analysis maths (Epic 31, Story 31.7): which source times to sample,
 * which face is the subject, and how the virtual camera moves. Pure functions;
 * the worker op (`analyzeReframe.ts`) feeds them detector output.
 *
 * Camera rules (a stable camera, not frame-by-frame following):
 * - The camera starts on the subject's first known position and holds.
 * - It moves only when the subject stays outside a dead zone around the
 *   current position for `confirmSamples` samples in a row (one stray
 *   detection never moves it).
 * - A move eases in and out (smoothstep, written as extra keyframes so the
 *   stored path stays linear) and its speed is limited.
 * - Samples with no face (or no decoded frame) hold the last position; with
 *   no face in the whole clip the path is empty (centre crop).
 */
import { roundTime, type TimeRange } from "../timeline";
import { clampCentre, CROP_PATH_MAX_KEYFRAMES, type CropKeyframe } from "./cropPath";

/** A detected face, in fractions of the displayed frame (0 to 1). */
export interface FaceBox {
  cx: number;
  cy: number;
  width: number;
  height: number;
  /** Detector confidence, 0 to 1. */
  score: number;
}

/** Faces at one sampled source time; null when the frame could not be read. */
export interface FaceSample {
  t: number;
  faces: FaceBox[] | null;
}

export interface SmoothingOptions {
  /** Dead zone half-width as a fraction of the crop window width. */
  deadZone: number;
  /** Fastest camera move, in source widths per second. */
  maxSpeed: number;
  /** Shortest move, seconds (short moves still ease). */
  minMoveSeconds: number;
  /** Samples in a row outside the dead zone before the camera moves. */
  confirmSamples: number;
  /** Interior keyframes written per move for the ease. */
  easingSteps: number;
}

export const DEFAULT_SMOOTHING: SmoothingOptions = {
  deadZone: 0.2,
  maxSpeed: 0.5,
  minMoveSeconds: 0.6,
  confirmSamples: 2,
  easingSteps: 4,
};

/** Faces below this confidence or area (fraction of the frame) are ignored. */
export const MIN_FACE_SCORE = 0.5;
export const MIN_FACE_AREA = 0.002;
/** Faces whose centres are closer than this (source widths) are the same person. */
const SAME_PERSON_DISTANCE = 0.1;
/**
 * A person seen in fewer than this share of the frames with faces, at less than
 * this mean confidence, is taken for a false detection (a shape in a game, a
 * poster, a screen) and never followed. The best supported person always stays.
 */
const STRAY_MAX_SHARE = 0.2;
const STRAY_MAX_SCORE = 0.7;

export const DEFAULT_SAMPLE_RATE = 3;
export const MAX_REFRAME_SAMPLES = 360;

/**
 * Source times to sample across the kept ranges (trim plus pause cuts), evenly
 * spaced in clip time at `rate` per second, at most `maxSamples` in total.
 */
export function planReframeSamples(
  ranges: readonly TimeRange[],
  rate = DEFAULT_SAMPLE_RATE,
  maxSamples = MAX_REFRAME_SAMPLES,
): number[] {
  const kept = ranges.filter((r) => r.end > r.start);
  const total = kept.reduce((sum, r) => sum + (r.end - r.start), 0);
  if (total <= 0) return [];
  const count = Math.max(1, Math.min(maxSamples, Math.ceil(total * rate)));
  const spacing = total / count;
  const times: number[] = [];
  let piece = 0;
  let pieceOffset = 0;
  for (let k = 0; k < count; k += 1) {
    let along = (k + 0.5) * spacing;
    while (piece < kept.length - 1 && along - pieceOffset >= kept[piece].end - kept[piece].start) {
      pieceOffset += kept[piece].end - kept[piece].start;
      piece += 1;
    }
    along = Math.min(along - pieceOffset, kept[piece].end - kept[piece].start);
    times.push(roundTime(kept[piece].start + along));
  }
  return times;
}

function usable(face: FaceBox): boolean {
  return (
    Number.isFinite(face.cx) &&
    face.score >= MIN_FACE_SCORE &&
    face.width * face.height >= MIN_FACE_AREA
  );
}

export interface PrimarySubjects {
  /** Subject centre per sample (source width fraction), null when none. */
  centres: (number | null)[];
  /** "none": no face anywhere; "single": one person; "multiple": two or more people in the same frame in at least a fifth of the frames with faces. */
  people: "none" | "single" | "multiple";
}

/**
 * The primary subject per sample. Faces are grouped into people by horizontal
 * position; each person's weight is the sum of face area times confidence
 * over the clip, so the dominant person (largest and most present) wins. Per
 * sample the score is area x confidence x centrality x (0.5 + the person's
 * share), with a bonus for staying on the previous subject. Stray low
 * confidence detections are left out, so the camera holds instead of leaving
 * the speaker in the moments their face is not found.
 */
export function choosePrimarySubjects(samples: readonly FaceSample[]): PrimarySubjects {
  const people: { cx: number; weight: number; samples: number; scoreSum: number; detections: number }[] = [];
  const personOf = (cx: number) => {
    let best = -1;
    let bestDistance = SAME_PERSON_DISTANCE;
    people.forEach((p, i) => {
      const d = Math.abs(p.cx - cx);
      if (d <= bestDistance) {
        best = i;
        bestDistance = d;
      }
    });
    return best;
  };
  let withFaces = 0;
  for (const s of samples) {
    const faces = (s.faces ?? []).filter(usable);
    if (faces.length > 0) withFaces += 1;
    const seen = new Set<number>();
    for (const f of faces) {
      const weight = f.width * f.height * f.score;
      let i = personOf(f.cx);
      if (i < 0) {
        people.push({ cx: f.cx, weight: 0, samples: 0, scoreSum: 0, detections: 0 });
        i = people.length - 1;
      }
      const p = people[i];
      p.cx = (p.cx * p.weight + f.cx * weight) / (p.weight + weight || 1);
      p.weight += weight;
      p.scoreSum += f.score;
      p.detections += 1;
      if (!seen.has(i)) p.samples += 1;
      seen.add(i);
    }
  }
  // Support is how often and how surely a person is seen; size alone is not
  // evidence (one large false detection would outweigh a small real face).
  const top = people.reduce((best, p, i) => (p.scoreSum > (people[best]?.scoreSum ?? -1) ? i : best), 0);
  const isStray = (i: number) =>
    i !== top &&
    people[i].samples < withFaces * STRAY_MAX_SHARE &&
    people[i].scoreSum / people[i].detections < STRAY_MAX_SCORE;
  const followed = people.map((_, i) => !isStray(i));
  let together = 0;
  for (const s of samples) {
    const seen = new Set((s.faces ?? []).filter(usable).map((f) => personOf(f.cx)).filter((i) => i >= 0 && followed[i]));
    if (seen.size >= 2) together += 1;
  }
  const totalWeight = people.reduce((sum, p, i) => sum + (followed[i] ? p.weight : 0), 0);
  if (withFaces === 0 || totalWeight <= 0) {
    return { centres: samples.map(() => null), people: "none" };
  }
  // Two or more people in the same frame, often (a speaker who walks across the frame is one person).
  const multiple = together >= Math.max(1, withFaces * 0.2);

  const centres: (number | null)[] = [];
  let previous: number | null = null;
  for (const s of samples) {
    const faces = (s.faces ?? []).filter(usable);
    let best: FaceBox | null = null;
    let bestScore = -Infinity;
    for (const f of faces) {
      const i = personOf(f.cx);
      if (i >= 0 && !followed[i]) continue;
      const share = i >= 0 ? people[i].weight / totalWeight : 0;
      const centrality = 1 - 0.5 * Math.min(1, Math.abs(f.cx - 0.5) * 2);
      const stay = previous !== null && Math.abs(f.cx - previous) <= SAME_PERSON_DISTANCE ? 1.5 : 1;
      const score = f.width * f.height * f.score * centrality * (0.5 + share) * stay;
      if (score > bestScore) {
        bestScore = score;
        best = f;
      }
    }
    const centre: number | null = best ? best.cx : null;
    if (centre !== null) previous = centre;
    centres.push(centre);
  }
  return { centres, people: multiple ? "multiple" : "single" };
}

const round6 = (x: number) => Math.round(x * 1e6) / 1e6;
const smoothstep = (u: number) => u * u * (3 - 2 * u);

/**
 * The camera path for subject centres at the given source times (ascending).
 * `widthFraction` is the crop window width over the source width. Returns
 * compact keyframes `[t, x]`; empty when no centre is known (centre crop).
 */
export function smoothCropPath(
  times: readonly number[],
  centres: readonly (number | null)[],
  widthFraction: number,
  options: Partial<SmoothingOptions> = {},
): CropKeyframe[] {
  const opts = { ...DEFAULT_SMOOTHING, ...options };
  if (times.length !== centres.length) throw new RangeError("times and centres differ in length");
  const desired = centres.map((c) => (c === null ? null : clampCentre(c, widthFraction)));
  const first = desired.findIndex((c) => c !== null);
  if (first < 0 || widthFraction >= 1) return [];

  const build = (easingSteps: number): CropKeyframe[] => {
    const keys: CropKeyframe[] = [];
    const push = (t: number, x: number) => {
      const time = roundTime(t);
      const value = round6(x);
      const last = keys[keys.length - 1];
      if (last && time <= last[0]) {
        last[1] = value;
        return;
      }
      keys.push([time, value]);
    };
    let camera = desired[first] as number;
    push(times[0], camera);
    const zone = opts.deadZone * widthFraction;
    let busyUntil = -Infinity;
    let runStart = -1;
    let runSum = 0;
    let runCount = 0;
    for (let i = first; i < times.length; i += 1) {
      const d = desired[i];
      if (d === null) continue; // hold across gaps
      if (times[i] < busyUntil) continue;
      if (Math.abs(d - camera) <= zone) {
        runCount = 0;
        runSum = 0;
        continue;
      }
      if (runCount === 0) runStart = i;
      runCount += 1;
      runSum += d;
      if (runCount < opts.confirmSamples) continue;
      const target = clampCentre(runSum / runCount, widthFraction);
      const start = Math.max(times[runStart], busyUntil === -Infinity ? times[runStart] : busyUntil);
      const duration = Math.max(opts.minMoveSeconds, Math.abs(target - camera) / opts.maxSpeed);
      push(start, camera);
      for (let k = 1; k <= easingSteps; k += 1) {
        const u = k / (easingSteps + 1);
        push(start + duration * u, camera + (target - camera) * smoothstep(u));
      }
      push(start + duration, target);
      camera = target;
      busyUntil = start + duration;
      runCount = 0;
      runSum = 0;
    }
    // Drop holds in the middle of a flat stretch.
    return keys.filter(
      (k, i) => i === 0 || i === keys.length - 1 || !(keys[i - 1][1] === k[1] && keys[i + 1][1] === k[1]),
    );
  };

  const path = build(opts.easingSteps);
  if (path.length <= CROP_PATH_MAX_KEYFRAMES) return path;
  const plain = build(0);
  return plain.length <= CROP_PATH_MAX_KEYFRAMES ? plain : thin(plain, CROP_PATH_MAX_KEYFRAMES);
}

/** Evenly thins keyframes to `max`, keeping the first and the last (the whole clip stays covered). */
function thin(path: CropKeyframe[], max: number): CropKeyframe[] {
  const out: CropKeyframe[] = [];
  const step = (path.length - 1) / (max - 1);
  for (let i = 0; i < max; i += 1) out.push(path[Math.round(i * step)]);
  return out;
}
