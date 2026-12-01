/** Story 31.7: the analyze-reframe worker op with a fake detector and fake frames. */
import { describe, expect, it, vi } from "vitest";
import { createDefaultOperations, createMediaWorkerHandler } from "@/lib/clipping/worker/handler";
import type { WorkerToMainMessage } from "@/lib/clipping/worker/protocol";
import type { FaceDetectorLike } from "@/lib/clipping/reframe/detector";
import type { CreateAnalysisCanvas } from "@/lib/clipping/reframe/analyzeReframe";
import { DEFAULT_RAW_PROBE, fakeAdapter, fakeHandle } from "./fakes";

const until = async (check: () => boolean) => {
  for (let i = 0; i < 200 && !check(); i += 1) await new Promise((r) => setTimeout(r, 1));
};

const canvas: CreateAnalysisCanvas = () => ({
  image: {} as OffscreenCanvas,
  context: {} as OffscreenCanvasRenderingContext2D,
});

function detector(cx: (call: number) => number | null, opts: { throwOn?: number } = {}) {
  let calls = 0;
  const d: FaceDetectorLike & { closed: number; calls: () => number } = {
    id: "fake-detector@1",
    closed: 0,
    calls: () => calls,
    detect() {
      const n = calls;
      calls += 1;
      if (opts.throwOn === n) throw new Error("bad frame");
      const x = cx(n);
      return x === null ? [] : [{ cx: x, cy: 0.4, width: 0.15, height: 0.2, score: 0.95 }];
    },
    close() {
      d.closed += 1;
    },
  };
  return d;
}

function run(params: { timestamps: number[]; aspect?: "9:16" | "1:1" | "16:9" }, options: Parameters<typeof createDefaultOperations>[1], h = fakeHandle()) {
  const posted: WorkerToMainMessage[] = [];
  const handle = createMediaWorkerHandler({
    operations: createDefaultOperations(fakeAdapter(h), { createAnalysisCanvas: canvas, ...options }),
    post: (m) => posted.push(m),
  });
  handle({
    type: "request",
    requestId: "r",
    op: "analyze-reframe",
    params: { file: new Blob([]), timestamps: params.timestamps, aspect: params.aspect ?? "9:16" },
  });
  return { posted, handle, h };
}

const done = (posted: WorkerToMainMessage[]) => posted.some((m) => m.type !== "progress");
const times = Array.from({ length: 12 }, (_, i) => i / 3);

describe("analyze-reframe", () => {
  it("follows the face, reports progress, closes every frame and the detector", async () => {
    const d = detector((n) => (n < 6 ? 0.3 : 0.7));
    const { posted, h } = run({ timestamps: times }, { loadFaceDetector: async () => d });
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    expect(last.type).toBe("result");
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    const { crop, framesRead, framesWithFaces, people } = last.result;
    expect(crop.fit).toBe("crop");
    expect(crop.mode).toBe("auto");
    expect(crop.analysis).toEqual({ status: "faces", detector: "fake-detector@1" });
    expect(crop.path[0]).toEqual([0, 0.3]);
    expect(crop.path[crop.path.length - 1][1]).toBeCloseTo(0.7, 6);
    expect(framesRead).toBe(12);
    expect(framesWithFaces).toBe(12);
    expect(people).toBe("single"); // one face that moves is one person
    expect(h.log.closed).toBe(h.log.created);
    expect(d.closed).toBe(1);
    expect(h.disposed).toBe(1);
    const progress = posted.filter((m) => m.type === "progress").map((m) => (m.type === "progress" ? m.fraction : 0));
    expect(progress.length).toBeGreaterThan(2);
    expect(progress[progress.length - 1]).toBe(1);
  });

  it("falls back to a centre crop when no face is found", async () => {
    const d = detector(() => null);
    const { posted } = run({ timestamps: times }, { loadFaceDetector: async () => d });
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.crop.path).toEqual([]);
    expect(last.result.crop.analysis?.status).toBe("no_faces");
  });

  it("degrades to a centre crop when the detector cannot load", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { posted, h } = run({ timestamps: times }, { loadFaceDetector: async () => Promise.reject(new Error("404")) });
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.crop.analysis).toEqual({ status: "detector_unavailable", detector: null });
    expect(last.result.crop.path).toEqual([]);
    expect(h.log.created).toBe(0);
    warn.mockRestore();
  });

  it("treats a frame the detector fails on, and a missing frame, as gaps", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const d = detector(() => 0.4, { throwOn: 2 });
    // The fake handle yields null for timestamps over 100.
    const { posted, h } = run({ timestamps: [0, 0.5, 1, 1.5, 101] }, { loadFaceDetector: async () => d });
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.framesRead).toBe(4);
    expect(last.result.framesWithFaces).toBe(3);
    expect(last.result.crop.path).toEqual([[0, 0.4]]);
    expect(last.result.people).toBe("single");
    expect(h.log.closed).toBe(h.log.created);
    warn.mockRestore();
  });

  it("does not crop or load the detector for a source already at the aspect", async () => {
    const load = vi.fn();
    const { posted } = run({ timestamps: times, aspect: "16:9" }, { loadFaceDetector: load });
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.crop.fit).toBe("none");
    expect(last.result.crop.analysis?.status).toBe("not_needed");
    expect(load).not.toHaveBeenCalled();
  });

  it("pads a vertical source targeted to 16:9", async () => {
    const h = fakeHandle({
      probe: { ...DEFAULT_RAW_PROBE, video: { ...DEFAULT_RAW_PROBE.video!, displayWidth: 1080, displayHeight: 1920 } },
    });
    const { posted } = run({ timestamps: times, aspect: "16:9" }, {}, h);
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.crop.fit).toBe("pad");
  });

  it("works in the displayed orientation of a rotated source", async () => {
    const load = vi.fn();
    const h = fakeHandle({
      probe: { ...DEFAULT_RAW_PROBE, video: { ...DEFAULT_RAW_PROBE.video!, displayWidth: 1080, displayHeight: 1920, rotation: 90 } },
    });
    const { posted } = run({ timestamps: times, aspect: "9:16" }, { loadFaceDetector: load }, h);
    await until(() => done(posted));
    const last = posted[posted.length - 1];
    if (last.type !== "result" || !("crop" in last.result)) throw new Error("no result");
    expect(last.result.crop.fit).toBe("none");
    expect(last.result.crop.source).toEqual({ width: 1080, height: 1920 });
    expect(load).not.toHaveBeenCalled();
  });

  it("reports a file without a video size plainly", async () => {
    const h = fakeHandle({ probe: { ...DEFAULT_RAW_PROBE, video: null } as never });
    const { posted } = run({ timestamps: times }, {}, h);
    await until(() => done(posted));
    expect(posted[posted.length - 1]).toMatchObject({ type: "error", code: "no_video_track" });
  });

  it("closes a detector that finished loading after a cancel", async () => {
    const d = detector(() => 0.5);
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    const { posted, handle } = run({ timestamps: times }, { loadFaceDetector: async () => { await gate; return d; } });
    await new Promise((r) => setTimeout(r, 5));
    handle({ type: "cancel", requestId: "r" });
    release();
    await until(() => done(posted));
    expect(posted[posted.length - 1]).toEqual({ type: "cancelled", requestId: "r" });
    expect(d.closed).toBe(1);
    expect(d.calls()).toBe(0);
  });

  it("cancels, closing frames and the detector", async () => {
    const d = detector(() => 0.5);
    const h = fakeHandle({ delayMs: 2 });
    const slowHandle = { ...h, async *videoSamplesAt(ts: readonly number[]) {
      for (const t of ts) {
        await new Promise((r) => setTimeout(r, 3));
        yield* (async function* () {
          for await (const s of h.videoSamplesAt([t])) yield s;
        })();
      }
    } };
    const posted: WorkerToMainMessage[] = [];
    const handler = createMediaWorkerHandler({
      operations: createDefaultOperations(fakeAdapter(slowHandle), {
        createAnalysisCanvas: canvas,
        loadFaceDetector: async () => d,
      }),
      post: (m) => posted.push(m),
    });
    handler({
      type: "request",
      requestId: "c",
      op: "analyze-reframe",
      params: { file: new Blob([]), timestamps: Array.from({ length: 50 }, (_, i) => i / 3), aspect: "9:16" },
    });
    await until(() => d.calls() >= 2);
    handler({ type: "cancel", requestId: "c" });
    await until(() => done(posted));
    expect(posted[posted.length - 1]).toEqual({ type: "cancelled", requestId: "c" });
    expect(d.closed).toBe(1);
    expect(h.log.closed).toBe(h.log.created);
    expect(d.calls()).toBeLessThan(50);
  });
});
