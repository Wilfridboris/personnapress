import { describe, expect, it } from "vitest";
import {
  buildClipTimeline,
  clipToSourceTime,
  mapSourceRangeToClip,
  roundTime,
  sourceRangesForClip,
  sourceToClipTime,
} from "@/lib/clipping/timeline";

describe("buildClipTimeline", () => {
  it("keeps the whole trim range when keep-segments are absent", () => {
    for (const segs of [undefined, null]) {
      const t = buildClipTimeline({ start: 10, end: 25 }, segs);
      expect(t.duration).toBe(15);
      expect(t.pieces).toEqual([{ sourceStart: 10, sourceEnd: 25, clipStart: 0, clipEnd: 15 }]);
    }
  });

  it("an empty keep-segment list keeps nothing", () => {
    const t = buildClipTimeline({ start: 10, end: 25 }, []);
    expect(t.duration).toBe(0);
    expect(t.pieces).toEqual([]);
  });

  it("a zero-length trim range gives an empty timeline", () => {
    const t = buildClipTimeline({ start: 5, end: 5 });
    expect(t.duration).toBe(0);
    expect(t.pieces).toEqual([]);
    expect(sourceToClipTime(t, 5)).toBeNull();
    expect(clipToSourceTime(t, 0)).toBeNull();
  });

  it("rejects invalid trim ranges and segments", () => {
    expect(() => buildClipTimeline({ start: -1, end: 4 })).toThrow(RangeError);
    expect(() => buildClipTimeline({ start: 4, end: 3 })).toThrow(RangeError);
    expect(() => buildClipTimeline({ start: Number.NaN, end: 3 })).toThrow(RangeError);
    expect(() => buildClipTimeline({ start: 0, end: Infinity })).toThrow(RangeError);
    expect(() => buildClipTimeline({ start: 0, end: 10 }, [{ start: 5, end: 4 }])).toThrow(
      RangeError,
    );
    expect(() =>
      buildClipTimeline({ start: 0, end: 10 }, [{ start: Number.NaN, end: 4 }]),
    ).toThrow(RangeError);
  });

  it("clamps segments to the trim range and drops ones outside it", () => {
    const t = buildClipTimeline({ start: 10, end: 20 }, [
      { start: 0, end: 5 },
      { start: 8, end: 12 },
      { start: 18, end: 30 },
      { start: 25, end: 40 },
    ]);
    expect(sourceRangesForClip(t)).toEqual([
      { start: 10, end: 12 },
      { start: 18, end: 20 },
    ]);
    expect(t.duration).toBe(4);
  });

  it("sorts unsorted segments and merges overlapping, contained, and adjacent ones", () => {
    const t = buildClipTimeline({ start: 0, end: 100 }, [
      { start: 50, end: 60 },
      { start: 10, end: 20 },
      { start: 20, end: 30 }, // adjacent to 10..20
      { start: 12, end: 15 }, // contained
      { start: 55, end: 70 }, // overlapping 50..60
    ]);
    expect(sourceRangesForClip(t)).toEqual([
      { start: 10, end: 30 },
      { start: 50, end: 70 },
    ]);
    expect(t.pieces[1]).toEqual({ sourceStart: 50, sourceEnd: 70, clipStart: 20, clipEnd: 40 });
    expect(t.duration).toBe(40);
  });

  it("drops zero-length segments", () => {
    const t = buildClipTimeline({ start: 0, end: 10 }, [
      { start: 3, end: 3 },
      { start: 4, end: 6 },
    ]);
    expect(sourceRangesForClip(t)).toEqual([{ start: 4, end: 6 }]);
  });

  it("rounds to microseconds so float noise never accumulates", () => {
    const segments = Array.from({ length: 10 }, (_, i) => ({
      start: i * 0.3,
      end: i * 0.3 + 0.1,
    }));
    const t = buildClipTimeline({ start: 0, end: 3 }, segments);
    expect(t.duration).toBe(1);
    expect(t.pieces[9].clipEnd).toBe(1);
    expect(t.pieces[3].sourceStart).toBe(0.9);
    expect(roundTime(0.1 + 0.2)).toBe(0.3);
    expect(roundTime(1.0000004)).toBe(1);
    expect(roundTime(1.0000006)).toBe(1.000001);
  });
});

describe("sourceToClipTime and clipToSourceTime", () => {
  // Kept: 10..12 (clip 0..2), 15..20 (clip 2..7), 30..31 (clip 7..8)
  const t = buildClipTimeline({ start: 10, end: 31 }, [
    { start: 10, end: 12 },
    { start: 15, end: 20 },
    { start: 30, end: 31 },
  ]);

  it("maps times inside pieces both ways", () => {
    expect(sourceToClipTime(t, 10)).toBe(0);
    expect(sourceToClipTime(t, 11.5)).toBe(1.5);
    expect(sourceToClipTime(t, 15)).toBe(2);
    expect(sourceToClipTime(t, 19.25)).toBe(6.25);
    expect(sourceToClipTime(t, 30.5)).toBe(7.5);
    expect(clipToSourceTime(t, 0)).toBe(10);
    expect(clipToSourceTime(t, 1.5)).toBe(11.5);
    expect(clipToSourceTime(t, 6.25)).toBe(19.25);
    expect(clipToSourceTime(t, 7.5)).toBe(30.5);
  });

  it("round-trips every kept time", () => {
    for (let s = 10; s <= 31; s += 0.125) {
      const c = sourceToClipTime(t, s);
      if (c !== null) expect(clipToSourceTime(t, c)).toBe(roundTime(s));
    }
  });

  it("returns null inside removed gaps unless snapping to the cut", () => {
    expect(sourceToClipTime(t, 12)).toBeNull(); // half-open end of a piece
    expect(sourceToClipTime(t, 13)).toBeNull();
    expect(sourceToClipTime(t, 13, true)).toBe(2);
    expect(sourceToClipTime(t, 25, true)).toBe(7);
  });

  it("returns null outside the kept range even when snapping", () => {
    expect(sourceToClipTime(t, 9.999)).toBeNull();
    expect(sourceToClipTime(t, 9.999, true)).toBeNull();
    expect(sourceToClipTime(t, 31.001, true)).toBeNull();
    expect(sourceToClipTime(t, Number.NaN)).toBeNull();
  });

  it("maps the clip end and cut boundaries predictably", () => {
    expect(sourceToClipTime(t, 31)).toBe(8); // end of the clip maps to itself
    expect(clipToSourceTime(t, 8)).toBe(31);
    expect(clipToSourceTime(t, 2)).toBe(15); // a cut continues in the next piece
    expect(clipToSourceTime(t, 7)).toBe(30);
  });

  it("returns null for clip times outside the clip", () => {
    expect(clipToSourceTime(t, -0.001)).toBeNull();
    expect(clipToSourceTime(t, 8.000001)).toBeNull();
    expect(clipToSourceTime(t, Infinity)).toBeNull();
  });

  it("handles an empty timeline", () => {
    const empty = buildClipTimeline({ start: 0, end: 10 }, []);
    expect(sourceToClipTime(empty, 5, true)).toBeNull();
    expect(clipToSourceTime(empty, 0)).toBeNull();
    expect(mapSourceRangeToClip(empty, { start: 1, end: 2 })).toEqual([]);
  });
});

describe("mapSourceRangeToClip", () => {
  const t = buildClipTimeline({ start: 10, end: 31 }, [
    { start: 10, end: 12 },
    { start: 15, end: 20 },
    { start: 30, end: 31 },
  ]);

  it("maps a range fully inside one piece", () => {
    expect(mapSourceRangeToClip(t, { start: 16, end: 17.5 })).toEqual([{ start: 3, end: 4.5 }]);
  });

  it("merges a word that straddles a removed pause into one clip range", () => {
    expect(mapSourceRangeToClip(t, { start: 11.5, end: 15.5 })).toEqual([
      { start: 1.5, end: 2.5 },
    ]);
  });

  it("clips a range that starts before the trim and ends in a gap", () => {
    expect(mapSourceRangeToClip(t, { start: 0, end: 13 })).toEqual([{ start: 0, end: 2 }]);
  });

  it("returns nothing for a range fully inside a gap or outside the trim", () => {
    expect(mapSourceRangeToClip(t, { start: 12, end: 15 })).toEqual([]);
    expect(mapSourceRangeToClip(t, { start: 40, end: 50 })).toEqual([]);
  });

  it("maps a zero-length range to an instant only when kept", () => {
    expect(mapSourceRangeToClip(t, { start: 16, end: 16 })).toEqual([{ start: 3, end: 3 }]);
    expect(mapSourceRangeToClip(t, { start: 13, end: 13 })).toEqual([]);
  });

  it("covers the whole clip for a range spanning everything", () => {
    expect(mapSourceRangeToClip(t, { start: 0, end: 100 })).toEqual([{ start: 0, end: 8 }]);
  });

  it("rejects reversed or non-finite ranges", () => {
    expect(() => mapSourceRangeToClip(t, { start: 5, end: 4 })).toThrow(RangeError);
    expect(() => mapSourceRangeToClip(t, { start: Number.NaN, end: 4 })).toThrow(RangeError);
  });
});
