import { describe, expect, it, vi } from "vitest";
import { createMediaWorkerClient, type WorkerLike } from "@/lib/clipping/client";
import { ClippingError } from "@/lib/clipping/engine";
import {
  createDefaultOperations,
  createMediaWorkerHandler,
  type OperationHandlers,
} from "@/lib/clipping/worker/handler";
import {
  isMainToWorkerMessage,
  isWorkerToMainMessage,
  type MainToWorkerMessage,
  type WorkerToMainMessage,
} from "@/lib/clipping/worker/protocol";
import { fakeAdapter, fakeHandle } from "./fakes";

const tick = () => new Promise((r) => setTimeout(r, 0));

function harness(operations: OperationHandlers) {
  const posted: WorkerToMainMessage[] = [];
  const handle = createMediaWorkerHandler({ operations, post: (m) => posted.push(m) });
  return { posted, handle };
}

describe("protocol guards", () => {
  it("accepts well-formed messages and rejects others", () => {
    const file = new Blob([]);
    expect(isMainToWorkerMessage({ type: "request", requestId: "1", op: "probe", params: { file } })).toBe(true);
    expect(isMainToWorkerMessage({ type: "cancel", requestId: "1" })).toBe(true);
    expect(isMainToWorkerMessage({ type: "request", requestId: "1", op: "nope", params: {} })).toBe(false);
    expect(isMainToWorkerMessage({ type: "request", requestId: "", op: "probe", params: {} })).toBe(false);
    expect(isMainToWorkerMessage(null)).toBe(false);
    expect(isWorkerToMainMessage({ type: "progress", requestId: "1", fraction: 0.5 })).toBe(true);
    expect(isWorkerToMainMessage({ type: "error", requestId: "1", code: "unknown" })).toBe(false);
    expect(isWorkerToMainMessage({ type: "other", requestId: "1" })).toBe(false);
  });
});

describe("media worker handler", () => {
  it("answers a probe with progress then the result", async () => {
    const h = fakeHandle();
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({ type: "request", requestId: "a", op: "probe", params: { file: new File([], "x.mp4") } });
    await tick();
    expect(posted.map((m) => m.type)).toEqual(["progress", "result"]);
    const result = posted[1];
    expect(result.type === "result" && result.result).toMatchObject({ width: 1920, hasAudio: true });
    expect(h.disposed).toBe(1);
  });

  it("decode-summary decodes a range, closes every frame, and honours maxSamples", async () => {
    const h = fakeHandle({ frameDuration: 0.5 });
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({
      type: "request",
      requestId: "b",
      op: "decode-summary",
      params: { file: new Blob([]), track: "video", range: { start: 0, end: 10 }, maxSamples: 3 },
    });
    await tick();
    await tick();
    const last = posted[posted.length - 1];
    expect(last).toEqual({
      type: "result",
      requestId: "b",
      result: { track: "video", samples: 3, firstTimestamp: 0, lastTimestamp: 1, width: 1920, height: 1080 },
    });
    expect(h.log.closed).toBe(h.log.created);
    expect(h.disposed).toBe(1);
    const progress = posted.filter((m) => m.type === "progress");
    expect(progress.length).toBeGreaterThan(0);
  });

  it("decode-summary over audio reports no frame size", async () => {
    const h = fakeHandle();
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({
      type: "request",
      requestId: "c",
      op: "decode-summary",
      params: { file: new Blob([]), track: "audio", range: { start: 0, end: 1 } },
    });
    await vi.waitFor(() => expect(posted.at(-1)?.type).toBe("result"));
    expect(posted.at(-1)).toMatchObject({ result: { track: "audio", samples: 2, width: null } });
  });

  it("cancels an in-flight request and reports cancelled", async () => {
    const h = fakeHandle({ frameDuration: 0.1, delayMs: 2 });
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({
      type: "request",
      requestId: "d",
      op: "decode-summary",
      params: { file: new Blob([]), track: "video", range: { start: 0, end: 100 } },
    });
    await new Promise((r) => setTimeout(r, 10));
    handle({ type: "cancel", requestId: "d" });
    await vi.waitFor(() => expect(posted.at(-1)?.type).toBe("cancelled"));
    expect(h.disposed).toBe(1);
  });

  it("maps failures to a plain error message", async () => {
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()));
    const { posted, handle } = harness({
      ...ops,
      probe: async () => {
        throw new Error("internal stack detail");
      },
    });
    handle({ type: "request", requestId: "e", op: "probe", params: { file: new Blob([]) } });
    await tick();
    expect(posted).toEqual([
      expect.objectContaining({ type: "error", requestId: "e", code: "unknown" }),
    ]);
    expect(JSON.stringify(posted)).not.toContain("internal stack detail");
  });

  it("passes clipping error codes through", async () => {
    const h = fakeHandle({ probe: { container: "mp4", mimeType: null, duration: 1, video: null, audio: null } });
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({ type: "request", requestId: "f", op: "probe", params: { file: new Blob([]) } });
    await tick();
    expect(posted.at(-1)).toMatchObject({ type: "error", code: "no_video_track" });
  });

  it("ignores a duplicate in-flight request id and malformed messages", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const ops = createDefaultOperations(fakeAdapter(() => fakeHandle()));
    const probe = vi.fn(async (...args: Parameters<typeof ops.probe>) => {
      await gate;
      return ops.probe(...args);
    });
    const { posted, handle } = harness({ ...ops, probe });
    handle({ type: "request", requestId: "g", op: "probe", params: { file: new Blob([]) } });
    handle({ type: "request", requestId: "g", op: "probe", params: { file: new Blob([]) } });
    handle({ garbage: true });
    await tick();
    expect(posted).toEqual([]);
    release();
    await vi.waitFor(() => expect(posted.at(-1)?.type).toBe("result"));
    expect(probe).toHaveBeenCalledTimes(1);
  });

  it("throttles progress to about one message per percent", async () => {
    const h = fakeHandle({ frameDuration: 0.01 });
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({
      type: "request",
      requestId: "t",
      op: "decode-summary",
      params: { file: new Blob([]), track: "video", range: { start: 0, end: 50 } },
    });
    await vi.waitFor(() => expect(posted.at(-1)?.type).toBe("result"), { timeout: 5000 });
    const fractions = posted.flatMap((m) => (m.type === "progress" ? [m.fraction] : []));
    expect(h.log.created).toBe(5000);
    expect(fractions.length).toBeLessThanOrEqual(101);
    expect(fractions.at(-1)).toBe(1);
    for (let i = 1; i < fractions.length - 1; i += 1) {
      expect(fractions[i] - fractions[i - 1]).toBeGreaterThanOrEqual(0.01 - 1e-9);
    }
  });

  it("probe checks the abort signal before reading", async () => {
    const h = fakeHandle();
    const { posted, handle } = harness(createDefaultOperations(fakeAdapter(h)));
    handle({ type: "request", requestId: "p", op: "probe", params: { file: new Blob([]) } });
    handle({ type: "cancel", requestId: "p" });
    await vi.waitFor(() => expect(posted.at(-1)?.type).toBe("cancelled"));
    expect(h.disposed).toBe(1);
  });
});

/** A fake Worker that runs the real handler in-process. */
class LoopbackWorker implements WorkerLike {
  private messageListeners: Array<(e: MessageEvent<unknown>) => void> = [];
  private errorListeners: Array<(e: Event) => void> = [];
  terminated = false;
  sent: MainToWorkerMessage[] = [];
  private handle: (data: unknown) => void;

  constructor(operations: OperationHandlers) {
    this.handle = createMediaWorkerHandler({
      operations,
      post: (message) => {
        for (const l of this.messageListeners) l({ data: message } as MessageEvent<unknown>);
      },
    });
  }

  postMessage(message: MainToWorkerMessage): void {
    this.sent.push(message);
    this.handle(message);
  }

  private messageErrorListeners: Array<(e: Event) => void> = [];

  addEventListener(type: "message" | "error" | "messageerror", listener: never): void {
    if (type === "message") this.messageListeners.push(listener);
    else if (type === "error") this.errorListeners.push(listener);
    else this.messageErrorListeners.push(listener);
  }

  crash(): void {
    for (const l of this.errorListeners) l(new Event("error"));
  }

  garble(): void {
    for (const l of this.messageErrorListeners) l(new Event("messageerror"));
  }

  terminate(): void {
    this.terminated = true;
  }
}

describe("media worker client", () => {
  it("runs a typed request and reports progress", async () => {
    const worker = new LoopbackWorker(createDefaultOperations(fakeAdapter(fakeHandle({ frameDuration: 0.25 }))));
    const client = createMediaWorkerClient(() => worker);
    const progress: number[] = [];
    const summary = await client.run(
      "decode-summary",
      { file: new Blob([]), track: "video", range: { start: 0, end: 1 } },
      { onProgress: (f) => progress.push(f) },
    );
    expect(summary.samples).toBe(4);
    expect(progress.at(-1)).toBe(1);
  });

  it("creates the worker lazily, once", async () => {
    const factory = vi.fn(() => new LoopbackWorker(createDefaultOperations(fakeAdapter(() => fakeHandle()))));
    const client = createMediaWorkerClient(factory);
    expect(factory).not.toHaveBeenCalled();
    await client.run("probe", { file: new Blob([]) });
    await client.run("probe", { file: new Blob([]) });
    expect(factory).toHaveBeenCalledTimes(1);
  });

  it("aborting sends cancel and rejects with aborted", async () => {
    const worker = new LoopbackWorker(
      createDefaultOperations(fakeAdapter(fakeHandle({ frameDuration: 0.1, delayMs: 2 }))),
    );
    const client = createMediaWorkerClient(() => worker);
    const controller = new AbortController();
    const run = client.run(
      "decode-summary",
      { file: new Blob([]), track: "video", range: { start: 0, end: 100 } },
      { signal: controller.signal },
    );
    setTimeout(() => controller.abort(), 5);
    await expect(run).rejects.toMatchObject({ code: "aborted" });
    expect(worker.sent.some((m) => m.type === "cancel")).toBe(true);
  });

  it("an already aborted signal rejects without posting", async () => {
    const worker = new LoopbackWorker(createDefaultOperations(fakeAdapter(fakeHandle())));
    const client = createMediaWorkerClient(() => worker);
    const controller = new AbortController();
    controller.abort();
    await expect(client.run("probe", { file: new Blob([]) }, { signal: controller.signal })).rejects.toBeInstanceOf(
      ClippingError,
    );
    expect(worker.sent).toEqual([]);
  });

  it("surfaces worker errors with their code and plain message", async () => {
    const h = fakeHandle({ probe: { container: "mp4", mimeType: null, duration: 1, video: null, audio: null } });
    const client = createMediaWorkerClient(() => new LoopbackWorker(createDefaultOperations(fakeAdapter(h))));
    await expect(client.run("probe", { file: new Blob([]) })).rejects.toMatchObject({
      code: "no_video_track",
      message: "This file has no video in it. Choose a video recording.",
    });
  });

  it("a worker crash rejects pending requests and a new worker is started next time", async () => {
    const never = () => new Promise<never>(() => {});
    const workers: LoopbackWorker[] = [];
    const client = createMediaWorkerClient(() => {
      const ops = createDefaultOperations(fakeAdapter(() => fakeHandle()));
      const w = new LoopbackWorker(workers.length === 0 ? { ...ops, probe: never } : ops);
      workers.push(w);
      return w;
    });
    const pending = client.run("probe", { file: new Blob([]) });
    workers[0].crash();
    await expect(pending).rejects.toMatchObject({ code: "worker_failed" });
    expect(workers[0].terminated).toBe(true);
    await expect(client.run("probe", { file: new Blob([]) })).resolves.toMatchObject({ width: 1920 });
    expect(workers).toHaveLength(2);
  });

  it("a messageerror rejects pending requests with worker_failed", async () => {
    const never = () => new Promise<never>(() => {});
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()));
    const worker = new LoopbackWorker({ ...ops, probe: never });
    const client = createMediaWorkerClient(() => worker);
    const pending = client.run("probe", { file: new Blob([]) });
    worker.garble();
    await expect(pending).rejects.toMatchObject({ code: "worker_failed" });
  });

  it("rejects with worker_failed when the worker cannot be created", async () => {
    const client = createMediaWorkerClient(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    await expect(client.run("probe", { file: new Blob([]) })).rejects.toMatchObject({
      code: "worker_failed",
    });
  });

  it("rejects with worker_failed and keeps nothing pending when postMessage throws", async () => {
    const worker = new LoopbackWorker(createDefaultOperations(fakeAdapter(fakeHandle())));
    worker.postMessage = () => {
      throw new DOMException("cannot clone", "DataCloneError");
    };
    const client = createMediaWorkerClient(() => worker);
    const controller = new AbortController();
    await expect(
      client.run("probe", { file: new Blob([]) }, { signal: controller.signal }),
    ).rejects.toMatchObject({ code: "worker_failed" });
    expect(() => controller.abort()).not.toThrow();
    client.terminate();
  });

  it("terminate rejects pending work and stops the worker", async () => {
    const never = () => new Promise<never>(() => {});
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()));
    const worker = new LoopbackWorker({ ...ops, probe: never });
    const client = createMediaWorkerClient(() => worker);
    const pending = client.run("probe", { file: new Blob([]) });
    client.terminate();
    await expect(pending).rejects.toMatchObject({ code: "aborted" });
    expect(worker.terminated).toBe(true);
  });
});
