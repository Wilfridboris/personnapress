/**
 * Audio extraction (Story 31.2): resampling, silence-aware fixed-maximum
 * parts with exact offsets, WAV output, format choice, timeline alignment,
 * cancellation, and the worker operation. Driven by fakes (no WebCodecs).
 */
import { describe, expect, it } from "vitest";
import {
  AUDIO_SAMPLE_RATE,
  PartSplitter,
  StreamingResampler,
  chooseAudioFormat,
  createWavWriter,
  extractAudio,
  quietestCut,
  wavHeader,
  type ExtractedAudioPart,
} from "@/lib/clipping/audioExtract";
import {
  ClippingError,
  type AudioEncoderSupport,
  type AudioPartWriter,
  type EngineAudioSample,
  type MediaInputHandle,
} from "@/lib/clipping/engine";
import { createDefaultOperations, createMediaWorkerHandler } from "@/lib/clipping/worker/handler";
import type { WorkerToMainMessage } from "@/lib/clipping/worker/protocol";
import { DEFAULT_RAW_PROBE } from "./fakes";

/** A fake audio block holding `samples` at `rate` Hz starting at `timestamp`. */
function block(timestamp: number, samples: Float32Array, rate = 48000): EngineAudioSample & { closed: boolean } {
  const b = {
    timestamp,
    duration: samples.length / rate,
    sampleRate: rate,
    numberOfChannels: 1,
    numberOfFrames: samples.length,
    closed: false,
    toAudioData: () => {
      throw new Error("not in jsdom");
    },
    readMono: () => samples,
    readPlanar: () => [samples],
    close: () => {
      b.closed = true;
    },
  };
  return b;
}

function constant(length: number, value = 0.5): Float32Array {
  return new Float32Array(length).fill(value);
}

function handleOf(blocks: EngineAudioSample[]): MediaInputHandle & { disposed: number } {
  const h = {
    disposed: 0,
    readProbe: async () => DEFAULT_RAW_PROBE,
    async *videoSamples() {},
    async *videoSamplesAt() {},
    async *audioSamples(start: number, end: number) {
      for (const b of blocks) if (b.timestamp < end && b.timestamp + b.duration > start) yield b;
    },
    dispose() {
      h.disposed += 1;
    },
  };
  return h;
}

/** Records written samples; finish returns a Blob of 1 byte per sample. */
function recordingWriterFactory() {
  const writers: Array<{ samples: number[]; finished: boolean; aborted: boolean }> = [];
  const create = async (): Promise<AudioPartWriter> => {
    const w = { samples: [] as number[], finished: false, aborted: false };
    writers.push(w);
    return {
      async write(s) {
        for (const v of s) w.samples.push(v);
      },
      async finish() {
        w.finished = true;
        return new Blob([new Uint8Array(w.samples.length)]);
      },
      async abort() {
        w.aborted = true;
      },
    };
  };
  return { writers, create };
}

describe("StreamingResampler", () => {
  it("produces outRate/inRate samples per input, across chunk boundaries", () => {
    const r = new StreamingResampler(48000, 16000);
    let total = 0;
    for (let i = 0; i < 10; i += 1) total += r.push(constant(4800)).length;
    // 1 s of input at 48 kHz gives 16000 samples (within one of rounding).
    expect(Math.abs(total - 16000)).toBeLessThanOrEqual(1);
  });

  it("keeps a constant signal constant and passes equal rates through", () => {
    const r = new StreamingResampler(44100, 16000);
    const out = r.push(constant(44100, 0.25));
    expect(Math.max(...out.slice(10))).toBeCloseTo(0.25, 5);
    const same = new StreamingResampler(16000, 16000).push(Float32Array.from([1, 2, 3]));
    expect(Array.from(same)).toEqual([1, 2, 3]);
  });

  it("is seamless: one big chunk equals the same data in small chunks", () => {
    const data = Float32Array.from({ length: 4800 }, (_, i) => Math.sin(i / 7));
    const whole = new StreamingResampler(48000, 16000).push(data);
    const r = new StreamingResampler(48000, 16000);
    const pieces: number[] = [];
    for (let i = 0; i < data.length; i += 333) pieces.push(...r.push(data.slice(i, i + 333)));
    expect(pieces.length).toBe(whole.length);
    pieces.forEach((v, i) => expect(v).toBeCloseTo(whole[i], 5));
  });

  it("rejects non-positive rates", () => {
    expect(() => new StreamingResampler(0, 16000)).toThrow(RangeError);
  });
});

describe("quietestCut", () => {
  it("cuts in the middle of the quietest frame, later frames winning ties", () => {
    const w = constant(1000, 0.5);
    w.fill(0, 300, 400);
    expect(quietestCut(w, 100)).toBe(350);
    expect(quietestCut(constant(1000), 100)).toBe(950);
    expect(quietestCut(constant(50), 100)).toBe(50);
  });
});

describe("PartSplitter", () => {
  it("cuts at the quietest point of the search window with exact contiguous offsets", async () => {
    const { writers, create } = recordingWriterFactory();
    const parts: ExtractedAudioPart[] = [];
    // 10 samples per "second" to keep numbers small: max 100, search 30.
    const splitter = new PartSplitter({
      sampleRate: 10,
      maxPartSeconds: 10,
      searchSeconds: 3,
      createWriter: create,
      onPart: (p) => parts.push(p),
    });
    const signal = constant(250, 0.5);
    signal.fill(0, 80, 81); // a silent frame at 8.0 s in the first part's window
    for (let i = 0; i < signal.length; i += 7) await splitter.write(signal.slice(i, i + 7));
    await splitter.finish();

    expect(parts.map((p) => p.index)).toEqual([0, 1, 2]);
    expect(parts[0].sampleCount).toBe(80);
    expect(parts[0].startSample).toBe(0);
    for (let i = 1; i < parts.length; i += 1) {
      expect(parts[i].startSample).toBe(parts[i - 1].startSample + parts[i - 1].sampleCount);
      expect(parts[i].startSeconds).toBe(parts[i].startSample / 10);
    }
    expect(parts.reduce((s, p) => s + p.sampleCount, 0)).toBe(250);
    expect(parts.every((p) => p.sampleCount <= 100)).toBe(true);
    expect(splitter.totalSamples).toBe(250);
    expect(writers.every((w) => w.finished)).toBe(true);
    // Samples reach the writers in order and none are lost or duplicated.
    expect(writers.flatMap((w) => w.samples)).toEqual(Array.from(signal));
  });

  it("aborts the open writer", async () => {
    const { writers, create } = recordingWriterFactory();
    const splitter = new PartSplitter({
      sampleRate: 10,
      maxPartSeconds: 10,
      searchSeconds: 3,
      createWriter: create,
      onPart: () => {},
    });
    await splitter.write(constant(50));
    await splitter.abort();
    expect(writers[0].aborted).toBe(true);
  });
});

describe("WAV writer", () => {
  it("writes a mono 16-bit PCM file with a correct header and clamped samples", async () => {
    const w = createWavWriter(16000);
    await w.write(Float32Array.from([0, 1, -1, 2]));
    const blob = await w.finish();
    expect(blob.type).toBe("audio/wav");
    expect(blob.size).toBe(44 + 8);
    const view = new DataView(await blob.arrayBuffer());
    const ascii = (o: number) => String.fromCharCode(...new Uint8Array(view.buffer, o, 4));
    expect(ascii(0)).toBe("RIFF");
    expect(ascii(8)).toBe("WAVE");
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(16000);
    expect(view.getUint32(40, true)).toBe(8);
    expect(view.getInt16(46, true)).toBe(32767);
    expect(view.getInt16(48, true)).toBe(-32768);
    expect(view.getInt16(50, true)).toBe(32767);
  });

  it("sizes a 600 second part under the 20 MB cap", () => {
    expect(new DataView(wavHeader(600 * 16000, 16000)).getUint32(40, true) + 44).toBeLessThan(20_000_000);
  });
});

describe("chooseAudioFormat", () => {
  const encoder = (ok: boolean): AudioEncoderSupport => ({
    canEncodeOpus: async () => ok,
    createOpusWebmWriter: async () => createWavWriter(16000),
  });

  it("prefers Opus in WebM and falls back to WAV", async () => {
    expect(await chooseAudioFormat(encoder(true))).toBe("opus-webm");
    expect(await chooseAudioFormat(encoder(false))).toBe("wav-pcm16");
    expect(await chooseAudioFormat(undefined)).toBe("wav-pcm16");
    expect(await chooseAudioFormat(encoder(true), "wav-pcm16")).toBe("wav-pcm16");
    await expect(chooseAudioFormat(encoder(false), "opus-webm")).rejects.toBeInstanceOf(ClippingError);
  });
});

describe("extractAudio", () => {
  it("aligns audio to source time: leading silence, gap fill, overlap drop", async () => {
    const rate = 16000;
    const blocks = [
      block(0.5, constant(rate), rate), // 0.5 to 1.5 s
      block(2.0, constant(rate), rate), // gap 1.5 to 2.0 s
      block(2.9, constant(rate), rate), // overlaps 0.1 s
    ];
    const result = await extractAudio(handleOf(blocks), undefined, { duration: 4, maxPartBytes: 1e9 });
    expect(result.format).toBe("wav-pcm16");
    expect(result.sampleRate).toBe(AUDIO_SAMPLE_RATE);
    expect(result.boundaries).toBe("silence-aware");
    // Audio ends at 3.9 s; the tail is padded to the 4 s duration.
    expect(result.totalSamples).toBe(4 * rate);
    const pcm = new Int16Array((await result.parts[0].blob.arrayBuffer()).slice(44));
    expect(pcm[Math.round(0.25 * rate)]).toBe(0);
    expect(pcm[Math.round(1.0 * rate)]).toBeGreaterThan(0);
    expect(pcm[Math.round(1.75 * rate)]).toBe(0);
    expect(pcm[Math.round(2.5 * rate)]).toBeGreaterThan(0);
    expect(pcm[Math.round(3.95 * rate)]).toBe(0);
    expect(blocks.every((b) => b.closed)).toBe(true);
  });

  it("splits a long recording into parts under the maximum with exact offsets", async () => {
    const rate = 8000;
    const blocks = Array.from({ length: 25 }, (_, i) => block(i, constant(rate), rate));
    const result = await extractAudio(handleOf(blocks), undefined, {
      duration: 25,
      maxPartBytes: 1e9,
      maxPartSeconds: 10,
    });
    expect(result.parts.length).toBe(3);
    let next = 0;
    for (const part of result.parts) {
      expect(part.startSample).toBe(next);
      expect(part.startSeconds).toBe(part.startSample / AUDIO_SAMPLE_RATE);
      expect(part.durationSeconds).toBeLessThanOrEqual(10);
      expect(part.byteSize).toBe(part.blob.size);
      next += part.sampleCount;
    }
    expect(next).toBe(result.totalSamples);
    expect(Math.abs(result.totalSamples - 25 * AUDIO_SAMPLE_RATE)).toBeLessThanOrEqual(2);
  });

  it("uses the Opus writer when the encoder supports it", async () => {
    const { writers, create } = recordingWriterFactory();
    const encoder: AudioEncoderSupport = { canEncodeOpus: async () => true, createOpusWebmWriter: create };
    const result = await extractAudio(handleOf([block(0, constant(16000), 16000)]), encoder, {
      duration: 1,
      maxPartBytes: 1e9,
    });
    expect(result.format).toBe("opus-webm");
    expect(result.mimeType).toBe("audio/webm");
    expect(writers.length).toBe(1);
  });

  it("fails a part over the byte cap and aborts the writer", async () => {
    await expect(
      extractAudio(handleOf([block(0, constant(16000), 16000)]), undefined, { duration: 1, maxPartBytes: 100 }),
    ).rejects.toMatchObject({ code: "unknown" });
  });

  it("stops on abort, closes blocks, and aborts the open writer", async () => {
    const { writers, create } = recordingWriterFactory();
    const encoder: AudioEncoderSupport = { canEncodeOpus: async () => true, createOpusWebmWriter: create };
    const controller = new AbortController();
    // 20 s blocks: after the third, more than the 30 s search window is buffered
    // so a writer is open when the abort lands.
    const blocks = Array.from({ length: 5 }, (_, i) => block(i * 20, constant(16000 * 20), 16000));
    const h = handleOf(blocks);
    const original = h.audioSamples;
    h.audioSamples = async function* (s: number, e: number) {
      let n = 0;
      for await (const b of original(s, e)) {
        yield b;
        if (++n === 3) controller.abort();
      }
    };
    await expect(
      extractAudio(h, encoder, { duration: 100, maxPartBytes: 1e9, signal: controller.signal }),
    ).rejects.toMatchObject({ code: "aborted" });
    expect(writers[0].aborted).toBe(true);
    expect(blocks.slice(0, 3).every((b) => b.closed)).toBe(true);
  });

  it("rejects an invalid duration and audio with nothing in it", async () => {
    await expect(extractAudio(handleOf([]), undefined, { duration: 0, maxPartBytes: 1 })).rejects.toMatchObject({
      code: "invalid_range",
    });
    await expect(extractAudio(handleOf([]), undefined, { duration: 5, maxPartBytes: 1 })).rejects.toMatchObject({
      code: "no_audio_track",
    });
  });
});

describe("extract-audio worker operation", () => {
  it("opens the file, extracts, reports progress, and disposes the handle", async () => {
    const h = handleOf([block(0, constant(16000), 16000), block(1, constant(16000), 16000)]);
    const posted: WorkerToMainMessage[] = [];
    const handle = createMediaWorkerHandler({
      operations: createDefaultOperations({ open: async () => h }),
      post: (m) => posted.push(m),
    });
    handle({
      type: "request",
      requestId: "r1",
      op: "extract-audio",
      params: { file: new Blob(["x"]), duration: 2, maxPartBytes: 1e9 },
    });
    await new Promise((r) => setTimeout(r, 20));
    const result = posted.find((m) => m.type === "result");
    expect(result).toBeDefined();
    expect(posted.some((m) => m.type === "progress" && m.fraction === 1)).toBe(true);
    expect(h.disposed).toBe(1);
  });
});

describe("extractAudio robustness (review fixes)", () => {
  it("fills a long timestamp jump in bounded silence chunks", async () => {
    const sizes: number[] = [];
    const encoder: AudioEncoderSupport = {
      canEncodeOpus: async () => true,
      createOpusWebmWriter: async () => ({
        async write(s) {
          sizes.push(s.length);
        },
        async finish() {
          return new Blob([new Uint8Array(1)]);
        },
        async abort() {},
      }),
    };
    const blocks = [block(0, constant(16000), 16000), block(120, constant(16000), 16000)];
    const result = await extractAudio(handleOf(blocks), encoder, { duration: 121, maxPartBytes: 1e9 });
    expect(result.totalSamples).toBe(121 * 16000);
    expect(Math.max(...sizes)).toBeLessThanOrEqual(30 * 16000);
  });

  it("does not drift when many blocks are each slightly short", async () => {
    // 1000 blocks of 0.01 s whose timestamps advance 0.0101 s: under the 50 ms
    // gap tolerance each, but the clock is followed, not the sample count.
    const rate = 16000;
    const blocks = Array.from({ length: 1000 }, (_, i) => block(i * 0.0101, constant(160), rate));
    const result = await extractAudio(handleOf(blocks), undefined, { duration: 10.1, maxPartBytes: 1e9 });
    expect(Math.abs(result.totalSamples - Math.round(10.1 * rate))).toBeLessThanOrEqual(1);
  });
});
