/**
 * The real adapter against a mocked `mediabunny` module (jsdom has no
 * WebCodecs). Checks container mapping, error mapping, probe fields, and
 * decoder cleanup. The real library was exercised once in Chromium (story file).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  format: "mp4" as string,
  formatError: null as Error | null,
  rotation: 0,
  videoDecodable: true,
  hasAudio: true,
  disposed: 0,
  sinkReturned: 0,
  canEncode: true,
  added: [] as Array<{ timestamp: number; frames: number; rate: number }>,
  finalized: 0,
  cancelled: 0,
}));

vi.mock("mediabunny", () => {
  class UnsupportedInputFormatError extends Error {}
  const MP4 = { name: "MP4" };
  const QTFF = { name: "QTFF" };
  const MATROSKA = { name: "Matroska" };
  const WEBM = { name: "WebM" };
  const formats: Record<string, object> = { mp4: MP4, mov: QTFF, mkv: MATROSKA, webm: WEBM, other: {} };
  const videoTrack = {
    getCodec: async () => "avc",
    getDisplayWidth: async () => 1080,
    getDisplayHeight: async () => 1920,
    getRotation: async () => state.rotation,
    canDecode: async () => state.videoDecodable,
    computePacketStats: async () => ({ averagePacketRate: 29.97, averageBitrate: 1 }),
  };
  const audioTrack = {
    getCodec: async () => "opus",
    getSampleRate: async () => 48000,
    getNumberOfChannels: async () => 1,
    canDecode: async () => true,
  };
  class Input {
    async getFormat() {
      if (state.formatError) throw state.formatError;
      return formats[state.format];
    }
    async getPrimaryVideoTrack() {
      return videoTrack;
    }
    async getPrimaryAudioTrack() {
      return state.hasAudio ? audioTrack : null;
    }
    async getMimeType() {
      return "video/mp4";
    }
    async computeDuration() {
      return 12.5;
    }
    dispose() {
      state.disposed += 1;
    }
  }
  class BlobSource {
    constructor(public blob: Blob) {}
  }
  function sampleGen(start: number, end: number) {
    return (async function* () {
      try {
        for (let t = start; t < end; t += 1) {
          yield {
            timestamp: t,
            duration: 1,
            displayWidth: 1080,
            displayHeight: 1920,
            sampleRate: 48000,
            numberOfChannels: 1,
            numberOfFrames: 48000,
            close() {},
            draw: vi.fn(),
          };
        }
      } finally {
        state.sinkReturned += 1;
      }
    })();
  }
  class VideoSampleSink {
    samples(start: number, end: number) {
      return sampleGen(start, end);
    }
    samplesAtTimestamps(ts: number[]) {
      return (async function* () {
        for (const t of ts) yield t > 5 ? null : (await sampleGen(t, t + 1).next()).value;
      })();
    }
  }
  class AudioSampleSink {
    samples(start: number, end: number) {
      return sampleGen(start, end);
    }
  }
  class Quality {
    constructor(public value: unknown) {}
  }
  class BufferTarget {
    buffer: ArrayBuffer | null = null;
  }
  class WebMOutputFormat {}
  class AudioSampleSource {
    constructor(public config: unknown) {}
    async add(sample: { timestamp: number; frames: number; rate: number }) {
      state.added.push(sample);
    }
    close() {}
  }
  class AudioSample {
    timestamp: number;
    frames: number;
    rate: number;
    constructor(init: { data: Float32Array; timestamp: number; sampleRate: number }) {
      this.timestamp = init.timestamp;
      this.frames = init.data.length;
      this.rate = init.sampleRate;
    }
    close() {}
  }
  class Output {
    constructor(public options: { target: BufferTarget }) {}
    addAudioTrack() {}
    async start() {}
    async finalize() {
      state.finalized += 1;
      this.options.target.buffer = new Uint8Array([1, 2, 3]).buffer;
    }
    async cancel() {
      state.cancelled += 1;
    }
  }
  const canEncodeAudio = async () => state.canEncode;
  return {
    Quality,
    BufferTarget,
    WebMOutputFormat,
    AudioSampleSource,
    AudioSample,
    Output,
    canEncodeAudio,
    Input,
    BlobSource,
    MP4,
    QTFF,
    MATROSKA,
    WEBM,
    UnsupportedInputFormatError,
    VideoSampleSink,
    AudioSampleSink,
  };
});

import {
  createMediabunnyAdapter,
  normaliseRotation,
  readMonoFloat32,
} from "@/lib/clipping/mediabunnyAdapter";
import { probeMediaFile } from "@/lib/clipping/probe";

beforeEach(() => {
  Object.assign(state, {
    format: "mp4",
    formatError: null,
    rotation: 0,
    videoDecodable: true,
    hasAudio: true,
    disposed: 0,
    sinkReturned: 0,
    canEncode: true,
    added: [],
    finalized: 0,
    cancelled: 0,
  });
});

describe("audio extraction support (Story 31.2)", () => {
  it("averages channels into mono", () => {
    const planes = [Float32Array.from([1, 0.5]), Float32Array.from([0, -0.5])];
    const mono = readMonoFloat32({
      numberOfFrames: 2,
      numberOfChannels: 2,
      copyTo: (dest, { planeIndex }) => dest.set(planes[planeIndex]),
    });
    expect(Array.from(mono)).toEqual([0.5, 0]);
    const single = readMonoFloat32({
      numberOfFrames: 2,
      numberOfChannels: 1,
      copyTo: (dest) => dest.set(planes[0]),
    });
    expect(Array.from(single)).toEqual([1, 0.5]);
  });

  it("reports Opus support from the library", async () => {
    const encoder = createMediabunnyAdapter().audioEncoder!;
    expect(await encoder.canEncodeOpus(16000, 24000)).toBe(true);
    state.canEncode = false;
    expect(await encoder.canEncodeOpus(16000, 24000)).toBe(false);
  });

  it("writes contiguous timestamps and returns an audio/webm blob", async () => {
    const writer = await createMediabunnyAdapter().audioEncoder!.createOpusWebmWriter(16000, 24000);
    await writer.write(new Float32Array(16000));
    await writer.write(new Float32Array(8000));
    const blob = await writer.finish();
    expect(state.added.map((a) => a.timestamp)).toEqual([0, 1]);
    expect(state.added.every((a) => a.rate === 16000)).toBe(true);
    expect(blob.type).toBe("audio/webm");
    expect(blob.size).toBe(3);
    await writer.abort();
    expect(state.cancelled).toBe(0);
  });

  it("cancels the output on abort", async () => {
    const writer = await createMediabunnyAdapter().audioEncoder!.createOpusWebmWriter(16000, 24000);
    await writer.abort();
    await writer.abort();
    expect(state.cancelled).toBe(1);
  });
});

describe("createMediabunnyAdapter", () => {
  it.each([
    ["mp4", "mp4"],
    ["mov", "mov"],
    ["webm", "webm"],
    ["mkv", "mkv"],
    ["other", "other"],
  ])("maps the %s format to container %s", async (format, container) => {
    state.format = format;
    const result = await probeMediaFile(new File([], "a"), createMediabunnyAdapter());
    expect(result.container).toBe(container);
    expect(state.disposed).toBe(1);
  });

  it("returns the probe fields from the library", async () => {
    state.rotation = -90;
    const result = await probeMediaFile(new File([new Uint8Array(7)], "talk.mov"), createMediabunnyAdapter());
    expect(result).toMatchObject({
      duration: 12.5,
      width: 1080,
      height: 1920,
      rotation: 270,
      frameRate: 29.97,
      videoCodec: "avc",
      hasAudio: true,
      audioCodec: "opus",
      audioChannels: 1,
      byteSize: 7,
    });
  });

  it("maps an unsupported format to unsupported_file and disposes the input", async () => {
    const { UnsupportedInputFormatError } = (await import("mediabunny")) as unknown as {
      UnsupportedInputFormatError: new () => Error;
    };
    state.formatError = new UnsupportedInputFormatError();
    await expect(createMediabunnyAdapter().open(new Blob([]))).rejects.toMatchObject({
      code: "unsupported_file",
    });
    expect(state.disposed).toBe(1);
  });

  it("refuses to decode an undecodable track and a missing audio track", async () => {
    state.videoDecodable = false;
    state.hasAudio = false;
    const handle = await createMediabunnyAdapter().open(new Blob([]));
    await expect(handle.videoSamples(0, 1)[Symbol.asyncIterator]().next()).rejects.toMatchObject({
      code: "cannot_decode",
    });
    await expect(handle.audioSamples(0, 1)[Symbol.asyncIterator]().next()).rejects.toMatchObject({
      code: "no_audio_track",
    });
  });

  it("ends the library generator when iteration stops early", async () => {
    const handle = await createMediabunnyAdapter().open(new Blob([]));
    for await (const sample of handle.videoSamples(0, 10)) {
      sample.close();
      break;
    }
    expect(state.sinkReturned).toBe(1);
  });

  it("rejects mismatched draw sizes and use after dispose", async () => {
    const handle = await createMediabunnyAdapter().open(new Blob([]));
    const it = handle.videoSamples(0, 1)[Symbol.asyncIterator]();
    const { value } = await it.next();
    const ctx = {} as CanvasRenderingContext2D;
    expect(() => value!.draw(ctx, 0, 0, 100)).toThrow(RangeError);
    expect(() => value!.draw(ctx, 0, 0, 100, 100)).not.toThrow();
    await it.return?.(undefined);
    handle.dispose();
    handle.dispose();
    expect(state.disposed).toBe(1);
    await expect(handle.readProbe()).rejects.toMatchObject({ code: "unknown" });
  });

  it("yields null where samplesAt finds no frame", async () => {
    const handle = await createMediabunnyAdapter().open(new Blob([]));
    const out: Array<number | null> = [];
    for await (const s of handle.videoSamplesAt([1, 9])) out.push(s ? s.timestamp : null);
    expect(out).toEqual([1, null]);
  });
});

describe("normaliseRotation", () => {
  it.each([
    [0, 0],
    [90, 90],
    [-90, 270],
    [450, 90],
    [180, 180],
    [-180, 180],
    [89, 90],
    [Number.NaN, 0],
  ])("%s becomes %s", (input, expected) => {
    expect(normaliseRotation(input)).toBe(expected);
  });
});
