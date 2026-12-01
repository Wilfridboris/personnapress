/** Story 31.9: the local export orchestration with a fake worker, API and upload. */
import { describe, expect, it, vi } from "vitest";
import type { Clip } from "@/lib/clipping/clipsApi";
import { ClippingError, abortedError } from "@/lib/clipping/engine";
import type { ClipExportApi } from "@/lib/clipping/export/exportApi";
import { ClipExportRunError, runClipExport, transcriptInClip, type ExportPhase } from "@/lib/clipping/export/runExport";
import { VideoUploadError } from "@/lib/videoUpload";

const CLIP = {
  id: "c1",
  recording_id: "r1",
  status: "accepted",
  start_seconds: 10,
  end_seconds: 40,
  keep_segments: null,
  crop: null,
  captions: { v: 1, enabled: true, style: "bold_outline", position: "bottom", size: "medium", uppercase: false, corrections: {} },
} as unknown as Clip;

const WORDS = [
  { i: 1, start: 5, end: 6, text: "before", raw: "before" },
  { i: 2, start: 9.8, end: 10.2, text: "edge", raw: "edge" },
  { i: 3, start: 20, end: 21, text: "inside", raw: "inside" },
  { i: 4, start: 41, end: 42, text: "after", raw: "after" },
];
const SEGMENTS = [
  { start: 0, end: 8, text: "a", first_word: 1 },
  { start: 9, end: 30, text: "b", first_word: 2 },
];

const RENDER = {
  blob: new Blob(["x".repeat(100)], { type: "video/mp4" }),
  mimeType: "video/mp4",
  byteSize: 100,
  aspect: "9:16",
  quality: "1080p",
  width: 1080,
  height: 1920,
  frameRate: 30,
  frames: 900,
  audioSamples: 1,
  durationSeconds: 30,
  hasSourceAudio: true,
  encoder: "hardware",
  elapsedSeconds: 14,
  realtimeFactor: 2.1,
};

function setup(over: { run?: (op: string, params: unknown, opts: { signal?: AbortSignal; onProgress?: (f: number) => void }) => Promise<unknown>; upload?: () => Promise<void>; confirm?: () => Promise<unknown> } = {}) {
  const calls: string[] = [];
  const worker = {
    run: vi.fn(
      over.run ??
        (async (op: string, _params: unknown, opts: { onProgress?: (f: number) => void }) => {
          calls.push(`worker:${op}`);
          if (op === "export-clip") {
            opts.onProgress?.(0.5);
            return RENDER;
          }
          return { container: "mp4", duration: 30, width: 1080, height: 1920 };
        }),
    ),
  };
  const api: ClipExportApi = {
    get: vi.fn(),
    start: vi.fn(async () => {
      calls.push("start");
      return { export_id: "e1", clip: CLIP, upload: { endpoint: "u", bucket: "b", object_name: "o", token: "t", content_type: "video/mp4", chunk_size: 6, expires_at: "", api_key: null } };
    }),
    confirm: vi.fn(over.confirm ?? (async () => {
      calls.push("confirm");
      return { clip: { ...CLIP, export_state: "exported" }, fits: [] };
    })) as ClipExportApi["confirm"],
    fail: vi.fn(async () => {
      calls.push("fail");
      return CLIP;
    }),
    cancel: vi.fn(async () => {
      calls.push("cancel");
      return CLIP;
    }),
  };
  const upload = vi.fn(over.upload ?? (async (_b: Blob, _t: unknown, o?: { onProgress?: (p: { sent: number; total: number; retry: number }) => void }) => {
    calls.push("upload");
    o?.onProgress?.({ sent: 50, total: 100, retry: 0 });
  }));
  return { calls, worker, api, upload };
}

function run(s: ReturnType<typeof setup>, signal = new AbortController().signal, onProgress?: (p: ExportPhase, f: number) => void) {
  return runClipExport({
    clientId: "cl",
    recordingId: "r1",
    clip: CLIP,
    file: new Blob(["src"]),
    quality: "1080p",
    words: WORDS,
    segments: SEGMENTS,
    worker: s.worker as never,
    api: s.api,
    upload: s.upload as never,
    signal,
    onProgress,
  });
}

describe("runClipExport", () => {
  it("runs export, probe, start, upload and confirm in order and reports every phase", async () => {
    const s = setup();
    const phases: ExportPhase[] = [];
    const out = await run(s, undefined, (p) => {
      if (phases[phases.length - 1] !== p) phases.push(p);
    });
    expect(s.calls).toEqual(["worker:export-clip", "worker:probe", "start", "upload", "confirm"]);
    expect(phases).toEqual(["preparing", "exporting", "checking", "uploading", "confirming"]);
    expect(out.clip.export_state).toBe("exported");
    expect(s.api.start).toHaveBeenCalledWith("cl", "r1", "c1", expect.objectContaining({ byte_size: 100, quality: "1080p", encoder: "hardware" }));
  });

  it("passes only the words and segments inside the trim to the worker", async () => {
    const s = setup();
    await run(s);
    const params = s.worker.run.mock.calls[0][1] as { words: { i: number }[]; segments: unknown[] };
    expect(params.words.map((w) => w.i)).toEqual([2, 3]);
    expect(params.segments).toHaveLength(1);
    expect(transcriptInClip(CLIP, WORDS, SEGMENTS).words).toHaveLength(2);
  });

  it("cancel during export aborts the worker op and calls nothing on the server", async () => {
    const controller = new AbortController();
    const s = setup({
      run: (op, _p, opts) =>
        new Promise((_, reject) => {
          opts.signal?.addEventListener("abort", () => reject(abortedError()));
          controller.abort();
        }),
    });
    await expect(run(s, controller.signal)).rejects.toMatchObject({ cancelled: true });
    expect(s.api.start).not.toHaveBeenCalled();
    expect(s.api.cancel).not.toHaveBeenCalled();
  });

  it("cancel during upload calls cancel with the export id", async () => {
    const controller = new AbortController();
    const s = setup({
      upload: async () => {
        controller.abort();
        throw new VideoUploadError("Upload cancelled.", true);
      },
    });
    await expect(run(s, controller.signal)).rejects.toMatchObject({ cancelled: true });
    expect(s.api.cancel).toHaveBeenCalledWith("cl", "r1", "c1", "e1");
    expect(s.api.fail).not.toHaveBeenCalled();
  });

  it("cancel during confirm calls cancel", async () => {
    const controller = new AbortController();
    const s = setup({
      confirm: async () => {
        controller.abort();
        throw new Error("aborted");
      },
    });
    await expect(run(s, controller.signal)).rejects.toMatchObject({ cancelled: true });
    expect(s.api.cancel).toHaveBeenCalled();
  });

  it("an encoder failure before start reports a plain message and no server call", async () => {
    const s = setup({ run: async () => { throw new ClippingError("encoder_lost"); } });
    const err = await run(s).catch((e) => e);
    expect(err).toBeInstanceOf(ClipExportRunError);
    expect(err.code).toBe("encoder_lost");
    expect(err.message.length).toBeGreaterThan(5);
    expect(s.api.start).not.toHaveBeenCalled();
  });

  it("a probe that does not match the render is check_failed", async () => {
    const s = setup({
      run: async (op) => (op === "export-clip" ? RENDER : { container: "mp4", duration: 30, width: 720, height: 1280 }),
    });
    await expect(run(s)).rejects.toMatchObject({ code: "check_failed" });
    expect(s.api.start).not.toHaveBeenCalled();
  });

  it("an upload failure after start calls fail with a plain reason", async () => {
    const s = setup({ upload: async () => { throw new VideoUploadError("The upload stopped."); } });
    await expect(run(s)).rejects.toMatchObject({ code: "upload_failed", message: "The upload stopped." });
    expect(s.api.fail).toHaveBeenCalledWith("cl", "r1", "c1", "e1", "upload_failed", "The upload stopped.");
  });

  it("a confirm refusal calls fail and keeps the server message", async () => {
    const { APIError } = await import("@/lib/api");
    const s = setup({ confirm: async () => { throw new APIError("The upload did not finish.", "VIDEO_SIZE_MISMATCH", 422); } });
    await expect(run(s)).rejects.toMatchObject({ message: "The upload did not finish." });
    expect(s.api.fail).toHaveBeenCalled();
  });

  it("returns the stale flag from the server untouched", async () => {
    const s = setup({ confirm: async () => ({ clip: { ...CLIP, export_state: "exported", export_stale: true }, fits: [] }) });
    const out = await run(s);
    expect(out.clip.export_stale).toBe(true);
  });
});

describe("runClipExport review fixes", () => {
  it("sends the edit it rendered so an edit while rendering is caught", async () => {
    const s = setup();
    await run(s);
    expect(s.api.start).toHaveBeenCalledWith(
      "cl",
      "r1",
      "c1",
      expect.objectContaining({ rendered_edit: { start_seconds: 10, end_seconds: 40, keep_segments: null, crop: null, captions: CLIP.captions } }),
    );
  });

  it("retries confirm after a 503 and never fails the export for it", async () => {
    const { APIError } = await import("@/lib/api");
    let calls = 0;
    const s = setup({
      confirm: async () => {
        calls += 1;
        if (calls < 2) throw new APIError("Try again.", "STORAGE_UNAVAILABLE", 503);
        return { clip: { ...CLIP, export_state: "exported" }, fits: [] };
      },
    });
    const out = await runClipExport({
      clientId: "cl", recordingId: "r1", clip: CLIP, file: new Blob(["s"]), quality: "1080p", words: [], segments: [],
      worker: s.worker as never, api: s.api, upload: s.upload as never, signal: new AbortController().signal, wait: async () => {},
    });
    expect(out.clip.export_state).toBe("exported");
    expect(calls).toBe(2);
    expect(s.api.fail).not.toHaveBeenCalled();
  });

  it("leaves the export in flight when storage stays unavailable", async () => {
    const { APIError } = await import("@/lib/api");
    const s = setup({ confirm: async () => { throw new APIError("Try again.", "STORAGE_UNAVAILABLE", 503); } });
    const err = await runClipExport({
      clientId: "cl", recordingId: "r1", clip: CLIP, file: new Blob(["s"]), quality: "1080p", words: [], segments: [],
      worker: s.worker as never, api: s.api, upload: s.upload as never, signal: new AbortController().signal, wait: async () => {},
    }).catch((e) => e);
    expect(err).toBeInstanceOf(ClipExportRunError);
    expect(s.api.confirm).toHaveBeenCalledTimes(3);
    expect(s.api.fail).not.toHaveBeenCalled();
    expect(s.api.cancel).not.toHaveBeenCalled();
  });
});
