import { describe, expect, it, vi } from "vitest";
import {
  decodeAudioRange,
  decodeVideoRange,
  guardSampleStream,
  sampleVideoFrames,
} from "@/lib/clipping/decodeStream";
import { ClippingError, toClippingError } from "@/lib/clipping/engine";
import { probeMediaFile } from "@/lib/clipping/probe";
import { DEFAULT_RAW_PROBE, fakeAdapter, fakeHandle } from "./fakes";

function fakeFile(name = "talk.mp4", bytes = 1234): File {
  return new File([new Uint8Array(bytes)], name, { type: "video/mp4" });
}

describe("probeMediaFile", () => {
  it("returns the probe fields and releases the handle", async () => {
    const handle = fakeHandle();
    const result = await probeMediaFile(fakeFile(), fakeAdapter(handle));
    expect(result).toEqual({
      fileName: "talk.mp4",
      byteSize: 1234,
      container: "mp4",
      mimeType: DEFAULT_RAW_PROBE.mimeType,
      duration: 3600.5,
      width: 1920,
      height: 1080,
      rotation: 0,
      frameRate: 29.97,
      videoCodec: "avc",
      videoDecodable: true,
      hasAudio: true,
      audioCodec: "aac",
      audioDecodable: true,
      audioSampleRate: 48000,
      audioChannels: 2,
    });
    expect(handle.disposed).toBe(1);
  });

  it("reports a silent recording and rotated portrait video", async () => {
    const handle = fakeHandle({
      probe: {
        ...DEFAULT_RAW_PROBE,
        container: "mov",
        video: { ...DEFAULT_RAW_PROBE.video!, rotation: 90, displayWidth: 1080, displayHeight: 1920, frameRate: null },
        audio: null,
      },
    });
    const result = await probeMediaFile(new Blob([new Uint8Array(10)]), fakeAdapter(handle));
    expect(result).toMatchObject({
      fileName: null,
      container: "mov",
      rotation: 90,
      width: 1080,
      height: 1920,
      frameRate: null,
      hasAudio: false,
      audioCodec: null,
      audioDecodable: false,
    });
  });

  it("rejects a file without video and still releases the handle", async () => {
    const handle = fakeHandle({ probe: { ...DEFAULT_RAW_PROBE, video: null } });
    await expect(probeMediaFile(fakeFile(), fakeAdapter(handle))).rejects.toMatchObject({
      code: "no_video_track",
    });
    expect(handle.disposed).toBe(1);
  });

  it("normalises a non-finite duration to 0", async () => {
    const handle = fakeHandle({ probe: { ...DEFAULT_RAW_PROBE, duration: Number.NaN } });
    expect((await probeMediaFile(fakeFile(), fakeAdapter(handle))).duration).toBe(0);
  });
});

describe("decodeVideoRange", () => {
  it("yields frames over the range with progress, consumer closes them", async () => {
    const handle = fakeHandle({ frameDuration: 0.25 });
    const progress: number[] = [];
    const timestamps: number[] = [];
    for await (const frame of decodeVideoRange(handle, { start: 2, end: 3 }, {
      onProgress: (f) => progress.push(f),
    })) {
      timestamps.push(frame.timestamp);
      frame.close();
    }
    expect(timestamps).toEqual([2, 2.25, 2.5, 2.75]);
    expect(progress).toEqual([0.25, 0.5, 0.75, 1]);
    expect(handle.log).toEqual({ created: 4, closed: 4 });
    expect(handle.generatorsFinished).toBe(1);
  });

  it("reports completion when the media ends before the range does", async () => {
    const progress: number[] = [];
    async function* short() {
      yield { timestamp: 0, duration: 1, close: () => {} };
    }
    for await (const s of guardSampleStream(short(), {
      range: { start: 0, end: 10 },
      onProgress: (f) => progress.push(f),
    })) {
      s.close();
    }
    expect(progress).toEqual([0.1, 1]);
  });

  it("ends the underlying decoder before returning when the consumer breaks early", async () => {
    const handle = fakeHandle({ frameDuration: 0.1 });
    for await (const frame of decodeVideoRange(handle, { start: 0, end: 10 })) {
      frame.close();
      break;
    }
    // No extra tick: the decoder is shut down before the loop exits.
    expect(handle.generatorsFinished).toBe(1);
    expect(handle.log).toEqual({ created: 1, closed: 1 });
  });

  it("stops on abort, closes the undelivered frame, and throws aborted", async () => {
    const handle = fakeHandle({ frameDuration: 0.1, delayMs: 5 });
    const controller = new AbortController();
    const seen: number[] = [];
    const run = (async () => {
      for await (const frame of decodeVideoRange(handle, { start: 0, end: 10 }, {
        signal: controller.signal,
      })) {
        seen.push(frame.timestamp);
        frame.close();
        if (seen.length === 2) controller.abort();
      }
    })();
    await expect(run).rejects.toMatchObject({ code: "aborted" });
    await new Promise((r) => setTimeout(r, 20));
    expect(seen).toHaveLength(2);
    expect(handle.log.closed).toBe(handle.log.created);
  });

  it("rejects an already aborted signal before decoding", async () => {
    const handle = fakeHandle();
    const controller = new AbortController();
    controller.abort();
    const it = decodeVideoRange(handle, { start: 0, end: 1 }, { signal: controller.signal });
    await expect(it.next()).rejects.toMatchObject({ code: "aborted" });
    expect(handle.log.created).toBe(0);
  });

  it.each([
    { start: -1, end: 1 },
    { start: 2, end: 2 },
    { start: 3, end: 1 },
    { start: 0, end: Number.NaN },
  ])("rejects invalid range %j", async (range) => {
    const it = decodeVideoRange(fakeHandle(), range);
    await expect(it.next()).rejects.toMatchObject({ code: "invalid_range" });
  });
});

describe("decodeAudioRange", () => {
  it("yields audio blocks over the range", async () => {
    const handle = fakeHandle();
    const blocks: Array<[number, number]> = [];
    for await (const block of decodeAudioRange(handle, { start: 1, end: 2.25 })) {
      blocks.push([block.timestamp, block.duration]);
      block.close();
    }
    expect(blocks).toEqual([
      [1, 0.5],
      [1.5, 0.5],
      [2, 0.25],
    ]);
    expect(handle.log.closed).toBe(3);
  });
});

describe("sampleVideoFrames", () => {
  it("yields one frame or null per timestamp with progress", async () => {
    const handle = fakeHandle();
    const progress: number[] = [];
    const out: Array<number | null> = [];
    for await (const s of sampleVideoFrames(handle, [1, 50, 200], {
      onProgress: (f) => progress.push(f),
    })) {
      out.push(s ? s.timestamp : null);
      s?.close();
    }
    expect(out).toEqual([1, 50, null]);
    expect(progress.map((p) => Math.round(p * 100))).toEqual([33, 67, 100]);
  });

  it("reports completion at once for an empty list", async () => {
    const progress: number[] = [];
    const out = [];
    for await (const s of sampleVideoFrames(fakeHandle(), [], { onProgress: (f) => progress.push(f) })) {
      out.push(s);
    }
    expect(out).toEqual([]);
    expect(progress).toEqual([1]);
  });

  it("stops on abort and leaves nothing unclosed", async () => {
    const handle = fakeHandle();
    const controller = new AbortController();
    const run = (async () => {
      for await (const s of sampleVideoFrames(handle, [1, 2, 3, 4], { signal: controller.signal })) {
        s?.close();
        controller.abort();
      }
    })();
    await expect(run).rejects.toMatchObject({ code: "aborted" });
    await new Promise((r) => setTimeout(r, 0));
    expect(handle.log.closed).toBe(handle.log.created);
  });

  it("rejects negative timestamps", async () => {
    const it = sampleVideoFrames(fakeHandle(), [-1]);
    await expect(it.next()).rejects.toBeInstanceOf(ClippingError);
  });
});

describe("guardSampleStream", () => {
  it("closes a sample that arrives after the abort won the race", async () => {
    const close = vi.fn();
    let release!: () => void;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    async function* slow() {
      await gate;
      yield { timestamp: 0, duration: 1, close };
    }
    const controller = new AbortController();
    const it = guardSampleStream(slow(), { signal: controller.signal });
    const pending = it.next();
    controller.abort();
    await expect(pending).rejects.toMatchObject({ code: "aborted" });
    release();
    await new Promise((r) => setTimeout(r, 0));
    expect(close).toHaveBeenCalledTimes(1);
  });
});

describe("toClippingError", () => {
  it("keeps clipping errors, maps AbortError, and hides other details", () => {
    const own = new ClippingError("cannot_decode");
    expect(toClippingError(own)).toBe(own);
    expect(toClippingError(new DOMException("x", "AbortError")).code).toBe("aborted");
    const other = toClippingError(new Error("secret internal detail"));
    expect(other.code).toBe("unknown");
    expect(other.message).not.toContain("secret");
  });
});
