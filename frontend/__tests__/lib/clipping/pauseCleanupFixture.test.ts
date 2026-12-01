/**
 * Story 31.6 cross-language agreement. The fixture is shared with
 * `backend/tests/services/test_pause_cleanup.py`: the server computes the
 * keep-segments there; here the client timeline built from those segments
 * (through the one shared mapping, CA-3) must give the same effective
 * duration and the expected source-to-clip times.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { keepSegmentsToRanges, timelineForClip } from "@/lib/clipping/clipTimeline";
import {
  PAUSE_THRESHOLD_DEFAULT,
  PAUSE_THRESHOLD_MAX,
  PAUSE_THRESHOLD_MIN,
  PAUSE_THRESHOLD_STEP,
} from "@/lib/clipping/clipsApi";
import { clipToSourceTime, roundTime, sourceToClipTime } from "@/lib/clipping/timeline";

interface FixtureCase {
  name: string;
  clip: { start: number; end: number };
  threshold: number;
  expected_keep_segments?: [number, number][];
  expected_effective_duration?: number;
  expected_removed_seconds?: number;
  expected_error?: string;
  source_to_clip: [number, number | null][];
}

const FIXTURE = join(__dirname, "..", "..", "..", "..", "shared", "fixtures", "clipping", "pause_cleanup_cases.json");
const data = JSON.parse(readFileSync(FIXTURE, "utf8")) as {
  constants: Record<string, number>;
  cases: FixtureCase[];
};
const computed = data.cases.filter((c) => c.expected_keep_segments);

describe("pause cleanup shared fixture", () => {
  it("has the same threshold bounds as the client control", () => {
    expect(data.constants.threshold_default).toBe(PAUSE_THRESHOLD_DEFAULT);
    expect(data.constants.threshold_min).toBe(PAUSE_THRESHOLD_MIN);
    expect(data.constants.threshold_max).toBe(PAUSE_THRESHOLD_MAX);
    expect(data.constants.threshold_step).toBe(PAUSE_THRESHOLD_STEP);
    expect(computed.length).toBeGreaterThanOrEqual(8);
  });

  it.each(computed.map((c) => [c.name, c] as const))("%s: the client timeline agrees", (_name, c) => {
    const timeline = timelineForClip({
      start_seconds: c.clip.start,
      end_seconds: c.clip.end,
      keep_segments: c.expected_keep_segments!,
    });
    expect(timeline.duration).toBe(c.expected_effective_duration);
    // The server's segments are already normalised: the timeline keeps them as they are.
    expect(timeline.pieces.map((p) => [p.sourceStart, p.sourceEnd])).toEqual(c.expected_keep_segments);
    expect(roundTime(timeline.trim.end - timeline.trim.start - timeline.duration)).toBe(c.expected_removed_seconds);
    for (const [source, clipTime] of c.source_to_clip) {
      expect(sourceToClipTime(timeline, source), `source ${source}`).toBe(clipTime);
      if (clipTime !== null) {
        // Round trip lands on the same instant (or the start of the next piece at a cut).
        const back = clipToSourceTime(timeline, clipTime);
        expect(back).not.toBeNull();
        expect(sourceToClipTime(timeline, back!)).toBe(clipTime);
      }
    }
  });

  it("a clip with cleanup off is continuous", () => {
    expect(keepSegmentsToRanges(null)).toBeNull();
    const t = timelineForClip({ start_seconds: 10, end_seconds: 30, keep_segments: null });
    expect(t.duration).toBe(20);
    expect(t.pieces).toHaveLength(1);
  });

  it("skips malformed stored entries like the server does", () => {
    const stored = [[0, 5], "x", [7], [8, Number.NaN], [12, 10], [10, 20]] as unknown as [number, number][];
    expect(keepSegmentsToRanges(stored)).toEqual([
      { start: 0, end: 5 },
      { start: 10, end: 20 },
    ]);
    expect(timelineForClip({ start_seconds: 0, end_seconds: 20, keep_segments: stored }).duration).toBe(15);
  });
});
