import { describe, expect, it, vi } from "vitest";
import {
  nearestBoundary,
  spanProblem,
  spanRange,
  stepSpan,
  wordAt,
  wordSpanForRange,
} from "@/lib/clipping/clipRange";
import { clipReviewApi, groupClipsForReview, sortClipsByGroup, sortClipsForReview, type Clip } from "@/lib/clipping/clipsApi";
import { buildClipTimeline } from "@/lib/clipping/timeline";
import { displayClipTime, formatClipTime, planPlayback, SEEK_TOLERANCE_SECONDS } from "@/lib/clipping/playback";
import { fetchAPI } from "@/lib/api";
import type { TranscriptWord } from "@/lib/clipping/transcriptionApi";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

/** Words every 0.5 s, 0.4 s long, like the backend route tests. */
function makeWords(n = 240): TranscriptWord[] {
  return Array.from({ length: n }, (_, k) => ({
    i: k,
    start: Math.round(k * 0.5 * 1e6) / 1e6,
    end: Math.round((k * 0.5 + 0.4) * 1e6) / 1e6,
    text: `w${k}`,
    raw: `w${k}`,
  }));
}

describe("client snapping mirrors snap_range", () => {
  const words = makeWords();
  it("widens a mid-word range to whole words (half-open end)", () => {
    expect(spanRange(words, wordSpanForRange(words, 10.2, 30.3)!)).toEqual({ start: 10, end: 30.4 });
    expect(spanRange(words, wordSpanForRange(words, 0, 15)!)).toEqual({ start: 0, end: 14.9 });
    expect(wordSpanForRange(words, 130, 160)).toBeNull();
    expect(wordSpanForRange(words, 5, 5)).toBeNull();
  });

  it("reports the same bound problems as the server", () => {
    expect(spanProblem(words, { first: 20, last: 60 })).toBeNull();
    expect(spanProblem(words, { first: 10, last: 20 })).toBe("too_short");
    expect(spanProblem(words, { first: 0, last: 239 })).toBe("too_long");
    expect(spanProblem(words, null)).toBe("no_words");
  });

  it("steps handles by words without crossing", () => {
    expect(stepSpan({ first: 20, last: 60 }, "start", -1, 240)).toEqual({ first: 19, last: 60 });
    expect(stepSpan({ first: 20, last: 60 }, "end", 5, 240)).toEqual({ first: 20, last: 65 });
    expect(stepSpan({ first: 20, last: 21 }, "start", 5, 240)).toEqual({ first: 21, last: 21 });
    expect(stepSpan({ first: 0, last: 21 }, "start", -5, 240)).toEqual({ first: 0, last: 21 });
    expect(stepSpan({ first: 0, last: 238 }, "end", 5, 240)).toEqual({ first: 0, last: 239 });
  });

  it("finds the nearest boundary and the spoken word", () => {
    expect(nearestBoundary(words, 10.2, "start")).toBe(20); // 10.0 is nearer than 10.5
    expect(nearestBoundary(words, 10.3, "end")).toBe(20); // end 10.4
    expect(wordAt(words, 10.1)).toBe(20);
    expect(wordAt(words, 10.45)).toBe(-1); // between words
  });
});

describe("gap-skipping playback plan", () => {
  const timeline = buildClipTimeline({ start: 10, end: 40 }, [
    { start: 10, end: 20 },
    { start: 25, end: 40 },
  ]);

  it("plays inside a piece, seeks over a gap, stops at the end", () => {
    expect(planPlayback(timeline, 15)).toEqual({ action: "play" });
    expect(planPlayback(timeline, 20)).toEqual({ action: "seek", to: 25 });
    expect(planPlayback(timeline, 22)).toEqual({ action: "seek", to: 25 });
    expect(planPlayback(timeline, 5)).toEqual({ action: "seek", to: 10 });
    expect(planPlayback(timeline, 40)).toEqual({ action: "stop", at: 40 });
    expect(planPlayback(timeline, 99)).toEqual({ action: "stop", at: 40 });
  });

  it("never seeks again when a seek landed just short of the next piece", () => {
    expect(planPlayback(timeline, 25 - SEEK_TOLERANCE_SECONDS / 2)).toEqual({ action: "play" });
  });

  it("shows clip time, with gaps at the cut point", () => {
    expect(displayClipTime(timeline, 15)).toBe(5);
    expect(displayClipTime(timeline, 22)).toBe(10);
    expect(displayClipTime(timeline, 30)).toBe(15);
    expect(displayClipTime(timeline, 2)).toBe(0);
    expect(displayClipTime(timeline, 50)).toBe(25);
    expect(formatClipTime(65.34)).toBe("1:05.3");
  });
});

describe("review API", () => {
  it("calls the 31.5 routes", async () => {
    await clipReviewApi.accept("c", "r", "x");
    await clipReviewApi.trim("c", "r", "x", 1, 20);
    await clipReviewApi.updateText("c", "r", "x", { hook: "" });
    await clipReviewApi.createClip("c", "r", { first_word: 1, last_word: 40 });
    const calls = vi.mocked(fetchAPI).mock.calls.map(([path, init]) => [path, init?.method, init?.body]);
    expect(calls).toEqual([
      ["/clients/c/recordings/r/clips/x/accept", "POST", "{}"],
      ["/clients/c/recordings/r/clips/x/range", "PUT", JSON.stringify({ start_seconds: 1, end_seconds: 20 })],
      ["/clients/c/recordings/r/clips/x", "PATCH", JSON.stringify({ hook: "" })],
      ["/clients/c/recordings/r/clips", "POST", JSON.stringify({ first_word: 1, last_word: 40 })],
    ]);
  });

  it("sorts best score first and manual clips last", () => {
    const c = (id: string, score: number | null, start: number) =>
      ({ id, score, start_seconds: start, created_at: "2026-11-30" }) as Clip;
    expect(sortClipsForReview([c("m", null, 0), c("a", 50, 9), c("b", 90, 5), c("d", 50, 1)]).map((x) => x.id)).toEqual(
      ["b", "d", "a", "m"],
    );
  });

  it("restores to Kept by default and to To review for the Undo path", async () => {
    vi.mocked(fetchAPI).mockClear();
    await clipReviewApi.restore("c", "r", "x");
    await clipReviewApi.restore("c", "r", "x", "suggested");
    await clipReviewApi.restore("c", "r", "x", "accepted");
    const calls = vi.mocked(fetchAPI).mock.calls.map(([path, init]) => [path, init?.method, init?.body]);
    expect(calls).toEqual([
      ["/clients/c/recordings/r/clips/x/restore", "POST", "{}"],
      ["/clients/c/recordings/r/clips/x/restore", "POST", JSON.stringify({ to: "suggested" })],
      ["/clients/c/recordings/r/clips/x/restore", "POST", JSON.stringify({ to: "accepted" })],
    ]);
  });

  it("groups Kept first, then To review, then Discarded, each in review order", () => {
    const c = (id: string, status: Clip["status"], score: number | null, start: number) =>
      ({ id, status, score, start_seconds: start, created_at: "2026-11-30" }) as Clip;
    const clips = [
      c("s-low", "suggested", 40, 0),
      c("d", "discarded", 99, 1),
      c("k-man", "accepted", null, 2),
      c("s-high", "suggested", 90, 3),
      c("k", "accepted", 70, 4),
    ];
    const groups = groupClipsForReview(clips);
    expect(groups.map((g) => [g.status, g.clips.map((x) => x.id)])).toEqual([
      ["accepted", ["k", "k-man"]],
      ["suggested", ["s-high", "s-low"]],
      ["discarded", ["d"]],
    ]);
    expect(sortClipsByGroup(clips).map((x) => x.id)).toEqual(["k", "k-man", "s-high", "s-low", "d"]);
    // An unknown status lands in a last "other" group instead of vanishing.
    const odd = c("z", "archived" as Clip["status"], 10, 0);
    expect(groupClipsForReview([odd, ...clips]).map((g) => g.status)).toEqual([
      "accepted",
      "suggested",
      "discarded",
      "other",
    ]);
    // Empty groups are left out.
    expect(groupClipsForReview([c("only", "suggested", 1, 0)]).map((g) => g.status)).toEqual(["suggested"]);
  });
});
