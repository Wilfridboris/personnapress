import { describe, expect, it } from "vitest";
import { buildClipTimeline } from "@/lib/clipping/timeline";
import { createFramePicker, frameCountFor, pickFrames, planOutputFrames } from "@/lib/clipping/export/schedule";
import {
  createPieceResampler,
  fadeGain,
  pieceSampleRanges,
  totalOutputSamples,
} from "@/lib/clipping/export/audioMapping";

describe("planOutputFrames", () => {
  it("plans a continuous clip at 30 fps from the trim start", () => {
    const plan = planOutputFrames(buildClipTimeline({ start: 10, end: 12 }), 30);
    expect(plan.frameCount).toBe(60);
    expect(plan.duration).toBe(2);
    expect(plan.pieces).toHaveLength(1);
    expect(plan.pieces[0].sourceTimes[0]).toBe(10);
    expect(plan.pieces[0].sourceTimes[59]).toBeCloseTo(10 + 59 / 30, 6);
    expect(plan.pieces[0].clipTimes[30]).toBe(1);
  });

  it("rounds the frame count half up and keeps at least one frame", () => {
    expect(frameCountFor(1.0166, 30)).toBe(30);
    expect(frameCountFor(1.0167, 30)).toBe(31);
    expect(frameCountFor(0.001, 30)).toBe(1);
    expect(frameCountFor(0, 30)).toBe(0);
  });

  it("maps frames across pause cuts with the shared timeline", () => {
    // Keep [0,1) and [3,4): clip time 1.0 is source 3.0.
    const timeline = buildClipTimeline({ start: 0, end: 4 }, [
      { start: 0, end: 1 },
      { start: 3, end: 4 },
    ]);
    const plan = planOutputFrames(timeline, 30);
    expect(plan.frameCount).toBe(60);
    expect(plan.pieces.map((p) => p.sourceTimes.length)).toEqual([30, 30]);
    expect(plan.pieces[1].firstFrame).toBe(30);
    expect(plan.pieces[1].sourceTimes[0]).toBe(3);
    expect(plan.pieces[1].clipTimes[0]).toBe(1);
    expect(plan.pieces[0].sourceTimes[29]).toBeCloseTo(29 / 30, 6);
  });

  it("assigns a frame on a fractional cut to the piece holding its clip time", () => {
    const timeline = buildClipTimeline({ start: 0, end: 3 }, [
      { start: 0, end: 0.51 },
      { start: 2, end: 3 },
    ]);
    const plan = planOutputFrames(timeline, 30);
    // 0.51 s holds frames 0..15 (15/30 = 0.5 < 0.51); frame 16 (0.5333) is in piece 2.
    expect(plan.pieces[0].sourceTimes).toHaveLength(16);
    expect(plan.pieces[1].sourceTimes[0]).toBeCloseTo(2 + (16 / 30 - 0.51), 6);
  });

  it("rejects a non-positive frame rate", () => {
    expect(() => planOutputFrames(buildClipTimeline({ start: 0, end: 1 }), 0)).toThrow(RangeError);
  });
});

describe("pickFrames", () => {
  const targets = Array.from({ length: 6 }, (_, n) => n / 30);

  it("takes every other frame of a 60 fps source", () => {
    const ts = Array.from({ length: 12 }, (_, i) => i / 60);
    expect(pickFrames(targets, ts)).toEqual([0, 2, 4, 6, 8, 10]);
  });

  it("repeats frames of a 15 fps source", () => {
    const ts = Array.from({ length: 3 }, (_, i) => i / 15);
    expect(pickFrames(targets, ts)).toEqual([0, 0, 1, 1, 2, 2]);
  });

  it("is deterministic with variable frame rate and float noise", () => {
    const ts = [0, 0.0333334, 0.05, 0.11, 0.17];
    // targets 0, .0333, .0667, .1, .1333, .1667
    expect(pickFrames(targets, ts)).toEqual([0, 1, 2, 2, 3, 3]);
  });

  it("uses the first frame when the source starts late and holds the last one at the end", () => {
    expect(pickFrames(targets, [0.05])).toEqual([0, 0, 0, 0, 0, 0]);
    expect(pickFrames(targets, [])).toEqual([-1, -1, -1, -1, -1, -1]);
  });

  it("reports done once every target is assigned", () => {
    const picker = createFramePicker([0, 0.1]);
    expect(picker.before(0)).toEqual([]);
    expect(picker.before(0.05)).toEqual([0]);
    expect(picker.done()).toBe(false);
    expect(picker.before(0.2)).toEqual([1]);
    expect(picker.done()).toBe(true);
    expect(picker.rest()).toEqual([]);
  });
});

function ramp(start: number, count: number): Float32Array {
  return Float32Array.from({ length: count }, (_, i) => start + i);
}

describe("audio mapping", () => {
  it("splits the clip into contiguous sample ranges that sum to the total", () => {
    const timeline = buildClipTimeline({ start: 0, end: 4 }, [
      { start: 0, end: 1.00001 },
      { start: 3, end: 4 },
    ]);
    const pieces = pieceSampleRanges(timeline, 48000);
    expect(pieces[0].outStart).toBe(0);
    expect(pieces[0].outEnd).toBe(pieces[1].outStart);
    expect(pieces[1].outEnd).toBe(totalOutputSamples(timeline, 48000));
  });

  it("keeps audio in sync with video across a cut: sample m and frame n read the same source time", () => {
    const timeline = buildClipTimeline({ start: 0, end: 4 }, [
      { start: 0, end: 1 },
      { start: 3, end: 4 },
    ]);
    const plan = planOutputFrames(timeline, 30);
    const audio = pieceSampleRanges(timeline, 48000);
    // Frame 45 is clip 1.5 s, source 3.5 s; sample 72000 is clip 1.5 s.
    const frameSource = plan.pieces[1].sourceTimes[45 - plan.pieces[1].firstFrame];
    const a = audio[1];
    const sampleSource = a.sourceStart + (72000 / 48000 - a.clipStart);
    expect(frameSource).toBeCloseTo(3.5, 6);
    expect(sampleSource).toBeCloseTo(frameSource, 6);
  });

  it("fades in and out over the fade length", () => {
    expect(fadeGain(0, 0, 1000, 240)).toBeCloseTo(0.5 / 240, 6);
    expect(fadeGain(500, 0, 1000, 240)).toBe(1);
    expect(fadeGain(999, 0, 1000, 240)).toBeCloseTo(0.5 / 240, 6);
    expect(fadeGain(10, 0, 1000, 0)).toBe(1);
  });

  it("passes 48 kHz input through unchanged inside the piece (no fade)", () => {
    const [piece] = pieceSampleRanges(buildClipTimeline({ start: 1, end: 1.01 }), 48000);
    const r = createPieceResampler(piece, { outRate: 48000, fadeSamples: 0 });
    const chunk = r.push({ timestamp: 1, sampleRate: 48000, planes: [ramp(0, 600)] });
    const rest = r.finish();
    const all = [...(chunk?.planes[0] ?? []), ...(rest?.planes[0] ?? [])];
    expect(all).toHaveLength(480);
    expect(all[0]).toBe(0);
    expect(all[479]).toBe(479);
    // Mono is copied to both channels.
    expect(chunk?.planes[1][10]).toBe(chunk?.planes[0][10]);
    expect(r.done).toBe(true);
  });

  it("resamples 44.1 kHz by linear interpolation and fills a late start with silence", () => {
    const [piece] = pieceSampleRanges(buildClipTimeline({ start: 0, end: 0.01 }), 48000);
    const r = createPieceResampler(piece, { outRate: 48000, fadeSamples: 0 });
    // Input starts 1 ms late: 44.1 samples of silence first.
    const out = r.push({ timestamp: 0.001, sampleRate: 44100, planes: [new Float32Array(441).fill(1), new Float32Array(441).fill(-1)] });
    const end = r.finish();
    const left = [...(out?.planes[0] ?? []), ...(end?.planes[0] ?? [])];
    const right = [...(out?.planes[1] ?? []), ...(end?.planes[1] ?? [])];
    expect(left).toHaveLength(480);
    expect(left[0]).toBe(0);
    // 44 silent input samples (1 ms at 44.1 kHz): output 46 reads input 42.26 (silence), 47 reads 43.18 (edge).
    expect(left[46]).toBe(0);
    expect(left[47]).toBeCloseTo(0.18125, 4);
    expect(left[100]).toBe(1);
    expect(right[100]).toBe(-1);
  });

  it("drops overlapping input and pads missing audio at the end", () => {
    const [piece] = pieceSampleRanges(buildClipTimeline({ start: 0, end: 0.01 }), 48000);
    const r = createPieceResampler(piece, { outRate: 48000, fadeSamples: 0 });
    r.push({ timestamp: 0, sampleRate: 48000, planes: [new Float32Array(100).fill(1)] });
    r.push({ timestamp: 0.001, sampleRate: 48000, planes: [new Float32Array(100).fill(2)] });
    const end = r.finish();
    expect(r.position).toBe(480);
    const tail = end?.planes[0] ?? new Float32Array();
    expect(tail[tail.length - 1]).toBe(0);
  });

  it("applies fades at both ends of a piece", () => {
    const [piece] = pieceSampleRanges(buildClipTimeline({ start: 0, end: 0.1 }), 48000);
    const r = createPieceResampler(piece, { outRate: 48000 });
    r.push({ timestamp: 0, sampleRate: 48000, planes: [new Float32Array(6000).fill(1)] });
    const end = r.finish();
    expect(end).toBeNull();
    const r2 = createPieceResampler(piece, { outRate: 48000 });
    const c = r2.push({ timestamp: 0, sampleRate: 48000, planes: [new Float32Array(6000).fill(1)] });
    expect(c?.planes[0][0]).toBeLessThan(0.01);
    expect(c?.planes[0][2400]).toBe(1);
    expect(c?.planes[0][4799]).toBeLessThan(0.01);
  });
});
