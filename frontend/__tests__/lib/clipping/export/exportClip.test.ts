import { describe, expect, it, vi } from "vitest";
import { buildClipTimeline } from "@/lib/clipping/timeline";
import { ClippingError, type ClipMp4Writer, type ClipWriterSupport, type VideoEncodeMode } from "@/lib/clipping/engine";
import { exportClip, toExportError, type ExportCanvas } from "@/lib/clipping/export/exportClip";
import { createDefaultOperations } from "@/lib/clipping/worker/handler";
import { DEFAULT_RAW_PROBE, fakeAdapter, fakeHandle } from "../fakes";

interface WriterLog {
  calls: string[];
  videoTimestamps: number[];
  audioSamples: number;
  audioTimestamps: number[];
  aborted: number;
  finished: number;
  options: { hardware: boolean; withAudio: boolean } | null;
}

function fakeWriter(
  opts: { mode?: VideoEncodeMode; failAtFrame?: number; error?: unknown; onFrame?: (n: number) => void } = {},
): { support: ClipWriterSupport; log: WriterLog } {
  const log: WriterLog = { calls: [], videoTimestamps: [], audioSamples: 0, audioTimestamps: [], aborted: 0, finished: 0, options: null };
  const support: ClipWriterSupport = {
    videoEncodeMode: async () => opts.mode ?? "hardware",
    createMp4Writer: async (_canvas, _spec, options): Promise<ClipMp4Writer> => {
      log.options = options;
      return {
        addVideoFrame: async (t) => {
          if (opts.failAtFrame !== undefined && log.videoTimestamps.length === opts.failAtFrame) throw opts.error;
          log.calls.push("v");
          log.videoTimestamps.push(t);
          opts.onFrame?.(log.videoTimestamps.length);
        },
        addAudio: async (planes, t) => {
          log.calls.push("a");
          log.audioSamples += planes[0].length;
          log.audioTimestamps.push(t);
        },
        finish: async () => {
          log.finished += 1;
          return new Blob([new Uint8Array(1234)], { type: "video/mp4" });
        },
        abort: async () => {
          log.aborted += 1;
        },
      };
    },
  };
  return { support, log };
}

function fakeCanvas(): { canvas: ExportCanvas; draws: number; fills: number } {
  const state = { draws: 0, fills: 0, canvas: null as unknown as ExportCanvas };
  const ctx = {
    fillRect: () => {
      state.fills += 1;
    },
    font: "",
    fillStyle: "",
    strokeStyle: "",
    measureText: (t: string) => ({ width: t.length * 10 }),
  };
  state.canvas = { width: 0, height: 0, getContext: () => ctx };
  return state;
}

const twoPieces = buildClipTimeline({ start: 0, end: 4 }, [
  { start: 0, end: 1 },
  { start: 3, end: 4 },
]);

describe("exportClip", () => {
  it("encodes every output frame and all audio, interleaved, and closes every sample", async () => {
    const handle = fakeHandle({ frameDuration: 1 / 60 });
    const { support, log } = fakeWriter();
    const progress: number[] = [];
    let t = 0;
    const result = await exportClip(handle, {
      timeline: twoPieces,
      crop: null,
      quality: "720p",
      writer: support,
      createCanvas: () => fakeCanvas().canvas,
      signal: new AbortController().signal,
      progress: (f) => progress.push(f),
      now: () => (t += 500),
    });
    expect(result.frames).toBe(60);
    expect(log.videoTimestamps).toHaveLength(60);
    expect(log.videoTimestamps[30]).toBe(1);
    // Timestamps strictly ascending.
    expect(log.videoTimestamps.every((v, i, a) => i === 0 || v > a[i - 1])).toBe(true);
    expect(log.audioSamples).toBe(96000);
    expect(log.audioTimestamps[0]).toBe(0);
    // Interleaved: audio arrives before the last video frame.
    expect(log.calls.indexOf("a")).toBeLessThan(log.calls.lastIndexOf("v"));
    expect(result).toMatchObject({ width: 720, height: 1280, aspect: "9:16", encoder: "hardware", hasSourceAudio: true, durationSeconds: 2 });
    expect(log.options).toEqual({ hardware: true, withAudio: true });
    expect(handle.log.created).toBe(handle.log.closed);
    expect(progress.at(-1)).toBe(1);
    expect(result.realtimeFactor).toBeCloseTo(2 / 0.5, 3);
  });

  it("skips audio when the source has none and uses the software encoder when that is all there is", async () => {
    const handle = fakeHandle({ probe: { ...DEFAULT_RAW_PROBE, audio: null } });
    const { support, log } = fakeWriter({ mode: "software" });
    const result = await exportClip(handle, {
      timeline: buildClipTimeline({ start: 0, end: 1 }),
      crop: null,
      quality: "1080p",
      writer: support,
      createCanvas: () => fakeCanvas().canvas,
      signal: new AbortController().signal,
      progress: () => {},
    });
    expect(result.encoder).toBe("software");
    expect(result.hasSourceAudio).toBe(false);
    expect(log.audioSamples).toBe(0);
    expect(log.options).toEqual({ hardware: false, withAudio: false });
  });

  it("refuses when no encoder exists", async () => {
    const { support } = fakeWriter({ mode: "unsupported" });
    await expect(
      exportClip(fakeHandle(), {
        timeline: buildClipTimeline({ start: 0, end: 1 }),
        crop: null,
        quality: "1080p",
        writer: support,
        createCanvas: () => fakeCanvas().canvas,
        signal: new AbortController().signal,
        progress: () => {},
      }),
    ).rejects.toMatchObject({ code: "cannot_encode" });
  });

  it("cancels mid-export: aborts the writer and closes every frame", async () => {
    const handle = fakeHandle();
    const controller = new AbortController();
    const { support, log } = fakeWriter({ onFrame: (n) => n === 10 && controller.abort() });
    await expect(
      exportClip(handle, {
        timeline: twoPieces,
        crop: null,
        quality: "720p",
        writer: support,
        createCanvas: () => fakeCanvas().canvas,
        signal: controller.signal,
        progress: () => {},
      }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(log.aborted).toBe(1);
    expect(log.finished).toBe(0);
    expect(handle.log.created).toBe(handle.log.closed);
  });

  it("cancels before the writer is created", async () => {
    const controller = new AbortController();
    controller.abort();
    const { support, log } = fakeWriter();
    await expect(
      exportClip(fakeHandle(), {
        timeline: twoPieces,
        crop: null,
        quality: "720p",
        writer: support,
        createCanvas: () => fakeCanvas().canvas,
        signal: controller.signal,
        progress: () => {},
      }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(log.options).toBeNull();
  });

  it.each([
    [new DOMException("gpu gone", "EncodingError"), "encoder_lost"],
    [new DOMException("quota", "QuotaExceededError"), "out_of_memory"],
    [new DOMException("no", "NotSupportedError"), "cannot_encode"],
    [new Error("boom"), "unknown"],
  ])("maps encoder failure %s to %s and closes everything", async (error, code) => {
    const handle = fakeHandle();
    const { support, log } = fakeWriter({ failAtFrame: 5, error });
    await expect(
      exportClip(handle, {
        timeline: twoPieces,
        crop: null,
        quality: "720p",
        writer: support,
        createCanvas: () => fakeCanvas().canvas,
        signal: new AbortController().signal,
        progress: () => {},
      }),
    ).rejects.toMatchObject({ code });
    expect(log.aborted).toBe(1);
    expect(handle.log.created).toBe(handle.log.closed);
  });

  it("keeps ClippingErrors as they are", () => {
    expect(toExportError(new ClippingError("cannot_decode")).code).toBe("cannot_decode");
    expect(toExportError(new RangeError("Array buffer allocation failed")).code).toBe("out_of_memory");
  });

  it("draws a pad fit without a crop path and lays captions out once", async () => {
    const handle = fakeHandle();
    const { support } = fakeWriter();
    const layout = vi.fn((_ctx: unknown, _aspect: string) => null);
    await exportClip(handle, {
      timeline: buildClipTimeline({ start: 0, end: 0.5 }),
      crop: {
        v: 1,
        aspect: "16:9",
        fit: "none",
        mode: "auto",
        source: { width: 1920, height: 1080 },
        path: [],
        manual_x: null,
        analysis: null,
      },
      quality: "720p",
      writer: support,
      createCanvas: () => fakeCanvas().canvas,
      signal: new AbortController().signal,
      progress: () => {},
      layoutCaptions: layout,
    });
    expect(layout).toHaveBeenCalledTimes(1);
    expect(layout.mock.calls[0][1]).toBe("16:9");
  });
});

describe("export-clip worker op", () => {
  it("runs through the default operations and disposes the handle", async () => {
    const handle = fakeHandle();
    const { support, log } = fakeWriter();
    const ops = createDefaultOperations(
      { ...fakeAdapter(handle), clipWriter: support },
      { createExportCanvas: () => fakeCanvas().canvas },
    );
    const result = await ops["export-clip"](
      {
        file: new Blob([]),
        clip: { start_seconds: 0, end_seconds: 1, keep_segments: null },
        crop: null,
        quality: "720p",
        captions: null,
        words: [],
        segments: [],
      },
      { signal: new AbortController().signal, progress: () => {} },
    );
    expect(result.frames).toBe(30);
    expect(log.finished).toBe(1);
    expect(handle.disposed).toBe(1);
  });

  it("refuses with cannot_encode when the adapter has no writer", async () => {
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()));
    await expect(
      ops["export-clip"](
        { file: new Blob([]), clip: { start_seconds: 0, end_seconds: 1, keep_segments: null }, crop: null, quality: "720p", captions: null, words: [], segments: [] },
        { signal: new AbortController().signal, progress: () => {} },
      ),
    ).rejects.toMatchObject({ code: "cannot_encode" });
  });

  it("never exports captions without the caption font loader", async () => {
    const { support } = fakeWriter();
    const ops = createDefaultOperations({ ...fakeAdapter(fakeHandle()), clipWriter: support }, { createExportCanvas: () => fakeCanvas().canvas });
    await expect(
      ops["export-clip"](
        {
          file: new Blob([]),
          clip: { start_seconds: 0, end_seconds: 1, keep_segments: null },
          crop: null,
          quality: "720p",
          captions: { v: 1, enabled: true, style: "clean", position: "bottom", size: "medium", uppercase: false, corrections: {} },
          words: [],
          segments: [],
        },
        { signal: new AbortController().signal, progress: () => {} },
      ),
    ).rejects.toMatchObject({ code: "unknown" });
  });
});
