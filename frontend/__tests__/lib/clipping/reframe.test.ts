/** Story 31.7: crop maths, subject choice, camera smoothing, origin guard. */
import { describe, expect, it, vi } from "vitest";
import {
  centreCrop,
  clampCentre,
  cropRectForCentre,
  cropWidthFraction,
  displayedSize,
  evaluateCropPath,
  fitFor,
  parseClipCrop,
  CROP_PATH_MAX_KEYFRAMES,
} from "@/lib/clipping/reframe/cropPath";
import {
  choosePrimarySubjects,
  planReframeSamples,
  smoothCropPath,
  type FaceBox,
  type FaceSample,
} from "@/lib/clipping/reframe/smoothing";
import { guardedFetch, installOriginGuard, isSameOrigin } from "@/lib/clipping/reframe/originGuard";

const face = (cx: number, size = 0.15, score = 0.9): FaceBox => ({
  cx,
  cy: 0.4,
  width: size,
  height: size,
  score,
});
const W = cropWidthFraction(1920, 1080, "9:16"); // 0.315625

describe("crop maths", () => {
  it("swaps width and height for quarter rotations", () => {
    expect(displayedSize(1920, 1080, 90)).toEqual({ width: 1080, height: 1920 });
    expect(displayedSize(1920, 1080, 270)).toEqual({ width: 1080, height: 1920 });
    expect(displayedSize(1920, 1080, 180)).toEqual({ width: 1920, height: 1080 });
    expect(displayedSize(1920, 1080, -90)).toEqual({ width: 1080, height: 1920 });
  });

  it("decides crop, pad or none", () => {
    expect(fitFor(1920, 1080, "9:16")).toBe("crop");
    expect(fitFor(1920, 1080, "16:9")).toBe("none");
    expect(fitFor(1080, 1920, "16:9")).toBe("pad");
    expect(fitFor(1080, 1920, "9:16")).toBe("none");
    expect(() => fitFor(0, 1080, "9:16")).toThrow(RangeError);
  });

  it("clamps the window inside the frame with even sizes", () => {
    expect(cropRectForCentre(1920, 1080, "9:16", 0)).toEqual({ x: 0, y: 0, width: 606, height: 1080 });
    expect(cropRectForCentre(1920, 1080, "9:16", 1)).toEqual({ x: 1314, y: 0, width: 606, height: 1080 });
    const r = cropRectForCentre(1281, 721, "1:1", 0.5);
    expect(r.width % 2).toBe(0);
    expect(r.height % 2).toBe(0);
    expect(r.x % 2).toBe(0);
    expect(r.x + r.width).toBeLessThanOrEqual(1280);
    expect(clampCentre(Number.NaN, 0.3)).toBe(0.5);
  });

  it("evaluates a path linearly with flat ends and a centre default", () => {
    const path: [number, number][] = [
      [1, 0.2],
      [2, 0.4],
      [4, 0.4],
      [5, 0.8],
    ];
    expect(evaluateCropPath([], 3)).toBe(0.5);
    expect(evaluateCropPath(path, 0)).toBe(0.2);
    expect(evaluateCropPath(path, 1.5)).toBeCloseTo(0.3, 12);
    expect(evaluateCropPath(path, 3)).toBeCloseTo(0.4, 12);
    expect(evaluateCropPath(path, 4.75)).toBeCloseTo(0.7, 12);
    expect(evaluateCropPath(path, 9)).toBe(0.8);
  });

  it("parses only version 1 crops", () => {
    expect(parseClipCrop(null)).toBeNull();
    expect(parseClipCrop({ aspect: "9:16", mode: "auto", path: [], manual_x: null })).toBeNull();
    const c = centreCrop(1920, 1080, "9:16");
    expect(parseClipCrop(JSON.parse(JSON.stringify(c)))).toEqual(c);
    expect(parseClipCrop({ ...c, path: [["a", 1]] })).toBeNull();
    expect(parseClipCrop({ ...c, path: [[2, 0.5], [1, 0.5]] })).toBeNull();
    expect(parseClipCrop({ ...c, path: [[1, 1.5]] })).toBeNull();
    expect(parseClipCrop({ ...c, mode: "manual", manual_x: null })).toBeNull();
    expect(parseClipCrop({ ...c, analysis: { status: "odd" } })?.analysis).toBeNull();
  });
});

describe("sample plan", () => {
  it("spreads samples over the kept ranges only", () => {
    const times = planReframeSamples(
      [
        { start: 10, end: 12 },
        { start: 20, end: 21 },
      ],
      2,
    );
    expect(times).toHaveLength(6);
    expect(times.every((t) => (t >= 10 && t < 12) || (t >= 20 && t < 21))).toBe(true);
    expect([...times].sort((a, b) => a - b)).toEqual(times);
  });

  it("bounds the total", () => {
    expect(planReframeSamples([{ start: 0, end: 1000 }], 3, 50)).toHaveLength(50);
    expect(planReframeSamples([], 3)).toEqual([]);
  });
});

describe("primary subject", () => {
  const at = (faces: FaceBox[] | null, t: number): FaceSample => ({ t, faces });

  it("reports no faces", () => {
    const r = choosePrimarySubjects([at([], 0), at(null, 1)]);
    expect(r.people).toBe("none");
    expect(r.centres).toEqual([null, null]);
  });

  it("ignores weak and tiny detections", () => {
    const r = choosePrimarySubjects([at([face(0.3, 0.15, 0.2), face(0.7, 0.01)], 0)]);
    expect(r.people).toBe("none");
  });

  it("follows the dominant of two speakers and says there are two", () => {
    const samples: FaceSample[] = [];
    for (let i = 0; i < 20; i += 1) {
      samples.push(at([face(0.25, 0.2), face(0.75, i % 4 === 0 ? 0.1 : 0)], i));
    }
    const r = choosePrimarySubjects(samples);
    expect(r.centres.every((c) => c === 0.25)).toBe(true);
    const two = choosePrimarySubjects(
      Array.from({ length: 10 }, (_, i) => at([face(0.25, 0.2), face(0.75, 0.12)], i)),
    );
    expect(two.people).toBe("multiple");
    expect(two.centres.every((c) => c === 0.25)).toBe(true);
  });

  it("holds instead of following a rare, unsure, large detection (a game, a poster)", () => {
    const samples: FaceSample[] = Array.from({ length: 20 }, (_, i) => at([face(0.86, 0.2, 0.75)], i));
    samples[5] = at([face(0.86, 0.2, 0.8), face(0.48, 0.35, 0.6)], 5);
    samples[6] = at([face(0.48, 0.35, 0.55)], 6);
    samples[7] = at([face(0.22, 0.6, 0.55)], 7);
    const r = choosePrimarySubjects(samples);
    expect(r.people).toBe("single");
    expect(r.centres[5]).toBe(0.86);
    expect(r.centres.slice(6, 8)).toEqual([null, null]);
    expect(r.centres.filter((c) => c === 0.86)).toHaveLength(18);
  });

  it("still follows a second person who is seen clearly, or often", () => {
    const clear: FaceSample[] = Array.from({ length: 20 }, (_, i) => at([face(0.2)], i));
    clear[9] = at([face(0.8, 0.15, 0.95)], 9);
    expect(choosePrimarySubjects(clear).centres[9]).toBe(0.8);
    const often: FaceSample[] = Array.from({ length: 20 }, (_, i) =>
      at([i % 2 ? face(0.2) : face(0.8, 0.15, 0.6)], i),
    );
    expect(choosePrimarySubjects(often).centres[0]).toBe(0.8);
  });

  it("keeps an only person whose every detection is unsure", () => {
    const r = choosePrimarySubjects([at([face(0.3, 0.2, 0.55)], 0), at([], 1), at([face(0.31, 0.2, 0.52)], 2)]);
    expect(r.centres).toEqual([0.3, null, 0.31]);
  });
});

describe("camera smoothing", () => {
  const times = (n: number, rate = 3) => Array.from({ length: n }, (_, i) => i / rate);

  it("is empty with no subject (centre crop) or no crop", () => {
    expect(smoothCropPath(times(3), [null, null, null], W)).toEqual([]);
    expect(smoothCropPath(times(2), [0.3, 0.3], 1)).toEqual([]);
  });

  it("holds inside the dead zone", () => {
    const centres = [0.5, 0.52, 0.48, 0.53, 0.47, 0.5];
    expect(smoothCropPath(times(6), centres, W)).toEqual([[0, 0.5]]);
  });

  it("ignores one stray detection", () => {
    const centres = [0.5, 0.5, 0.9, 0.5, 0.5];
    expect(smoothCropPath(times(5), centres, W)).toEqual([[0, 0.5]]);
  });

  it("moves with an eased, speed-limited move when the subject leaves the zone", () => {
    const centres = [0.4, 0.4, 0.4, 0.7, 0.7, 0.7, 0.7, 0.7, 0.7, 0.7];
    const path = smoothCropPath(times(10), centres, W, { maxSpeed: 0.5, minMoveSeconds: 0.2 });
    expect(path[0]).toEqual([0, 0.4]);
    const last = path[path.length - 1];
    expect(last[1]).toBeCloseTo(0.7, 6);
    // 0.3 of a width at 0.5 widths per second takes 0.6 s from the first outside sample (t = 1).
    expect(last[0]).toBeCloseTo(1.6, 6);
    for (let i = 1; i < path.length; i += 1) {
      expect(path[i][0]).toBeGreaterThan(path[i - 1][0]);
      const speed = Math.abs(path[i][1] - path[i - 1][1]) / (path[i][0] - path[i - 1][0]);
      expect(speed).toBeLessThanOrEqual(0.5 * 1.5 + 1e-6); // smoothstep peaks at 1.5x the mean speed
    }
  });

  it("holds the last position across gaps and starts on the first known subject", () => {
    const centres = [null, null, 0.3, null, null, null, 0.31, null];
    expect(smoothCropPath(times(8), centres, W)).toEqual([[0, 0.3]]);
  });

  it("clamps targets to the frame", () => {
    const centres = [0.02, 0.02, 0.02];
    expect(smoothCropPath(times(3), centres, W)).toEqual([[0, 0.157813]]);
  });

  it("caps the keyframe count and still covers the whole clip", () => {
    const n = 5000;
    const centres = Array.from({ length: n }, (_, i) => (Math.floor(i / 2) % 2 === 0 ? 0.2 : 0.8));
    const path = smoothCropPath(times(n, 10), centres, W, { minMoveSeconds: 0.01, maxSpeed: 100 });
    expect(path.length).toBeLessThanOrEqual(CROP_PATH_MAX_KEYFRAMES);
    expect(path[path.length - 1][0]).toBeGreaterThan(499);
    for (let i = 1; i < path.length; i += 1) expect(path[i][0]).toBeGreaterThan(path[i - 1][0]);
  });

  it("rejects mismatched inputs", () => {
    expect(() => smoothCropPath([0], [], W)).toThrow(RangeError);
  });
});

describe("origin guard", () => {
  const origin = "http://localhost:3000";

  it("recognises same-origin, relative, blob and data URLs", () => {
    expect(isSameOrigin("/vendor/x.wasm", origin)).toBe(true);
    expect(isSameOrigin(`${origin}/a`, origin)).toBe(true);
    expect(isSameOrigin("blob:http://localhost:3000/abc", origin)).toBe(true);
    expect(isSameOrigin(["https:", "", "example.org", "log"].join("/"), origin)).toBe(false);
    expect(isSameOrigin({ url: "/x" }, origin)).toBe(true);
  });

  it("refuses other origins and passes the rest", async () => {
    const inner = vi.fn(async () => new Response("ok"));
    const f = guardedFetch(inner as unknown as typeof fetch, origin);
    await expect(f(["https:", "", "elsewhere.test", "v1", "log"].join("/"))).rejects.toThrow(TypeError);
    expect(inner).not.toHaveBeenCalled();
    await f("/vendor/model.tflite");
    expect(inner).toHaveBeenCalledTimes(1);
  });

  it("guards importScripts, XMLHttpRequest, sendBeacon and removes WebSocket", () => {
    const loaded: string[] = [];
    const opened: string[] = [];
    function FakeXhr() {}
    FakeXhr.prototype.open = function (_m: string, url: string) {
      opened.push(url);
    };
    const sent: string[] = [];
    const scope = {
      fetch: vi.fn() as unknown as typeof fetch,
      importScripts: (...urls: string[]) => loaded.push(...urls),
      XMLHttpRequest: FakeXhr as unknown as { prototype: { open: unknown } },
      WebSocket: class {},
      navigator: { sendBeacon: (u: string) => (sent.push(u), true) },
    };
    installOriginGuard(scope, origin, async () => ({}));
    const other = ["https:", "", "elsewhere.test", "x"].join("/");
    scope.importScripts!("/vendor/a.js");
    expect(() => scope.importScripts!(other)).toThrow(TypeError);
    expect(loaded).toEqual(["/vendor/a.js"]);
    const xhr = new (FakeXhr as unknown as new () => { open(m: string, u: string): void })();
    xhr.open("GET", "/ok");
    expect(() => xhr.open("POST", other)).toThrow(TypeError);
    expect(opened).toEqual(["/ok"]);
    expect(scope.navigator.sendBeacon(other)).toBe(false);
    expect(sent).toEqual([]);
    expect(scope.WebSocket).toBeUndefined();
  });

  it("installs once and guards module imports", async () => {
    const inner = vi.fn(async () => new Response("ok"));
    const scope: { fetch: typeof fetch; import?: (u: string) => Promise<unknown> } = {
      fetch: inner as unknown as typeof fetch,
    };
    const importModule = vi.fn(async () => ({}));
    installOriginGuard(scope, origin, importModule);
    const first = scope.fetch;
    installOriginGuard(scope, origin, importModule);
    expect(scope.fetch).toBe(first);
    await scope.import!("/vendor/loader.js");
    expect(importModule).toHaveBeenCalledWith(`${origin}/vendor/loader.js`);
    await expect(scope.import!(["https:", "", "cdn.test", "x.js"].join("/"))).rejects.toThrow(TypeError);
  });
});

describe("worker kind", () => {
  it("tells a classic worker from a module worker", async () => {
    const { isModuleWorker } = await import("@/lib/clipping/reframe/mediapipeDetector");
    expect(isModuleWorker({ importScripts: () => {} })).toBe(false);
    expect(
      isModuleWorker({
        importScripts: () => {
          throw new TypeError("Module scripts don't support importScripts().");
        },
      }),
    ).toBe(true);
    expect(isModuleWorker({})).toBe(true);
  });
});
