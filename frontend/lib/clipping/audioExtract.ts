/**
 * Audio extraction for transcription (Epic 31, Story 31.2). Runs in the media
 * worker (CA-2); no DOM dependency.
 *
 * Output: 16 kHz mono speech audio in parts the transcription provider
 * accepts. OpenAI `whisper-1` takes flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav,
 * or webm, up to 25 MB per file (official docs, checked 2026-11-30).
 *
 * Format: Opus in WebM at 24 kbps when the browser can encode it (about
 * 1.8 MB per 10 minutes), otherwise 16-bit PCM WAV (about 19.2 MB per 10
 * minutes, no encoder needed). Both stay under the 20 MB part cap.
 *
 * Parts: at most `AUDIO_PART_MAX_SECONDS` long. The cut is placed at the
 * quietest 100 ms frame of the last `AUDIO_PART_SEARCH_SECONDS` before that
 * maximum (silence-aware boundaries, no overlap), so words are rarely split.
 * Every part records its exact start and length in output samples; its start
 * in seconds is `startSample / 16000`, the source time of its first sample.
 * Story 31.3 adds that start to each word time to merge parts.
 *
 * Timeline: output sample n is source time n / 16000. Audio that starts after
 * 0 is preceded by silence, gaps over 50 ms (measured against the samples
 * actually written, so rounding never accumulates) are filled with silence,
 * overlaps are dropped, audio before 0 is skipped, and audio that ends before
 * the video is padded to the probed duration, so offsets stay aligned with the
 * video's clock and the parts cover the whole recording.
 *
 * Memory: decoded blocks are processed one at a time and the splitter holds
 * back at most the 30 s search window. Encoded parts are kept until the
 * worker returns them: about 1.8 MB per 10 minutes for Opus, but 19.2 MB per
 * 10 minutes in the WAV fallback (about 460 MB for a 4 hour recording); the
 * WAV writer also holds one part's PCM while it is open.
 */

import { decodeAudioRange } from "./decodeStream";
import {
  ClippingError,
  throwIfAborted,
  type AudioEncoderSupport,
  type AudioPartWriter,
  type MediaInputHandle,
} from "./engine";

export const AUDIO_SAMPLE_RATE = 16_000;
export const OPUS_BITRATE = 24_000;
export const AUDIO_PART_MAX_SECONDS = 600;
export const AUDIO_PART_SEARCH_SECONDS = 30;
/** Length of the frames compared when looking for the quietest cut point. */
export const SILENCE_FRAME_SECONDS = 0.1;
/** Gaps or overlaps in the decoded audio below this are treated as contiguous. */
export const TIMESTAMP_TOLERANCE_SECONDS = 0.05;

export type AudioFormatId = "opus-webm" | "wav-pcm16";

export interface AudioFormatInfo {
  id: AudioFormatId;
  mimeType: "audio/webm" | "audio/wav";
  extension: "webm" | "wav";
}

export const AUDIO_FORMATS: Record<AudioFormatId, AudioFormatInfo> = {
  "opus-webm": { id: "opus-webm", mimeType: "audio/webm", extension: "webm" },
  "wav-pcm16": { id: "wav-pcm16", mimeType: "audio/wav", extension: "wav" },
};

export interface ExtractedAudioPart {
  index: number;
  startSample: number;
  sampleCount: number;
  /** startSample / sampleRate. */
  startSeconds: number;
  /** sampleCount / sampleRate. */
  durationSeconds: number;
  byteSize: number;
  blob: Blob;
}

export interface ExtractedAudio {
  format: AudioFormatId;
  mimeType: string;
  sampleRate: number;
  /** How part boundaries were chosen (recorded for Story 31.3). */
  boundaries: "silence-aware";
  totalSamples: number;
  parts: ExtractedAudioPart[];
}

// ── Resampling ───────────────────────────────────────────────────────────────

/**
 * Streaming resampler: box low-pass (width = the rate ratio, rounded) then
 * linear interpolation. Good enough for speech recognition, which needs the
 * band under 8 kHz; chunk boundaries are seamless.
 */
export class StreamingResampler {
  private readonly step: number;
  private readonly boxWidth: number;
  private readonly history: number[] = [];
  private historySum = 0;
  private prev: number | null = null;
  private position = 0;

  constructor(
    readonly inputRate: number,
    readonly outputRate: number,
  ) {
    if (!(inputRate > 0) || !(outputRate > 0)) throw new RangeError("sample rates must be positive");
    this.step = inputRate / outputRate;
    this.boxWidth = this.step > 1 ? Math.max(1, Math.round(this.step)) : 1;
  }

  /** Resample one chunk; returns the output samples it completes. */
  push(input: Float32Array): Float32Array {
    if (input.length === 0) return new Float32Array(0);
    const filtered = this.lowPass(input);
    const offset = this.prev === null ? 0 : 1;
    const length = filtered.length + offset;
    const at = (i: number) => (i < offset ? (this.prev as number) : filtered[i - offset]);
    const out: number[] = [];
    while (this.position <= length - 1) {
      const i = Math.floor(this.position);
      const f = this.position - i;
      const a = at(i);
      const b = i + 1 < length ? at(i + 1) : a;
      out.push(a + (b - a) * f);
      this.position += this.step;
    }
    this.position -= length - 1;
    this.prev = at(length - 1);
    return Float32Array.from(out);
  }

  private lowPass(input: Float32Array): Float32Array {
    if (this.boxWidth === 1) return input;
    const out = new Float32Array(input.length);
    for (let i = 0; i < input.length; i += 1) {
      this.history.push(input[i]);
      this.historySum += input[i];
      if (this.history.length > this.boxWidth) this.historySum -= this.history.shift() as number;
      out[i] = this.historySum / this.history.length;
    }
    return out;
  }
}

// ── Part splitting ───────────────────────────────────────────────────────────

/** Index (within `window`) of the middle of its quietest `frame`-long frame. */
export function quietestCut(window: Float32Array, frame: number): number {
  if (window.length <= frame) return window.length;
  let best = 0;
  let bestEnergy = Infinity;
  for (let start = 0; start + frame <= window.length; start += frame) {
    let energy = 0;
    for (let i = start; i < start + frame; i += 1) energy += window[i] * window[i];
    // Later frames win ties, so parts stay as long as allowed.
    if (energy <= bestEnergy) {
      bestEnergy = energy;
      best = start;
    }
  }
  return best + Math.floor(frame / 2);
}

export type PartWriterFactory = () => Promise<AudioPartWriter>;

export interface PartSplitterOptions {
  sampleRate: number;
  maxPartSeconds?: number;
  searchSeconds?: number;
  createWriter: PartWriterFactory;
  /** Called with each finished part (in order). */
  onPart: (part: Omit<ExtractedAudioPart, "index"> & { index: number }) => void;
}

/**
 * Cuts a mono sample stream into parts with silence-aware boundaries and
 * exact sample offsets. Holds back at most the search window.
 */
export class PartSplitter {
  private readonly maxSamples: number;
  private readonly searchSamples: number;
  private readonly frame: number;
  private writer: AudioPartWriter | null = null;
  private partIndex = 0;
  private partStart = 0;
  /** Samples already handed to the current writer. */
  private written = 0;
  /** Held-back tail of the current part, as a queue of chunks (no re-copying). */
  private chunks: Float32Array[] = [];
  private heldLength = 0;
  private total = 0;

  constructor(private readonly options: PartSplitterOptions) {
    const rate = options.sampleRate;
    this.maxSamples = Math.round((options.maxPartSeconds ?? AUDIO_PART_MAX_SECONDS) * rate);
    this.searchSamples = Math.min(
      this.maxSamples,
      Math.round((options.searchSeconds ?? AUDIO_PART_SEARCH_SECONDS) * rate),
    );
    this.frame = Math.max(1, Math.round(SILENCE_FRAME_SECONDS * rate));
  }

  get totalSamples(): number {
    return this.total;
  }

  async write(samples: Float32Array): Promise<void> {
    let offset = 0;
    while (offset < samples.length) {
      const room = this.maxSamples - (this.written + this.heldLength);
      const take = Math.min(room, samples.length - offset);
      this.chunks.push(samples.slice(offset, offset + take));
      this.heldLength += take;
      offset += take;
      this.total += take;
      if (this.written + this.heldLength >= this.maxSamples) {
        // The part is full: one contiguous copy of the window per part.
        const window = concatAll(this.chunks, this.heldLength);
        const cut = quietestCut(window, this.frame);
        this.chunks = [];
        this.heldLength = 0;
        await this.writeToPart(window.subarray(0, cut));
        await this.closePart();
        if (cut < window.length) {
          this.chunks = [window.slice(cut)];
          this.heldLength = window.length - cut;
        }
      } else if (this.heldLength > this.searchSamples) {
        // Only the part's last searchSamples can hold the cut point.
        await this.flushHeld(this.heldLength - this.searchSamples);
      }
    }
  }

  async finish(): Promise<void> {
    if (this.heldLength > 0) await this.flushHeld(this.heldLength);
    if (this.written > 0) await this.closePart();
  }

  async abort(): Promise<void> {
    const writer = this.writer;
    this.writer = null;
    this.chunks = [];
    this.heldLength = 0;
    if (writer) await writer.abort();
  }

  /** Hand the first `count` held samples to the current writer. */
  private async flushHeld(count: number): Promise<void> {
    let left = count;
    while (left > 0 && this.chunks.length > 0) {
      const head = this.chunks[0];
      if (head.length <= left) {
        this.chunks.shift();
        this.heldLength -= head.length;
        left -= head.length;
        await this.writeToPart(head);
      } else {
        this.chunks[0] = head.subarray(left);
        this.heldLength -= left;
        await this.writeToPart(head.subarray(0, left));
        left = 0;
      }
    }
  }

  private async writeToPart(samples: Float32Array): Promise<void> {
    if (samples.length === 0) return;
    if (!this.writer) this.writer = await this.options.createWriter();
    await this.writer.write(samples);
    this.written += samples.length;
  }

  private async closePart(): Promise<void> {
    if (!this.writer || this.written === 0) return;
    const writer = this.writer;
    this.writer = null;
    const blob = await writer.finish();
    const rate = this.options.sampleRate;
    this.options.onPart({
      index: this.partIndex,
      startSample: this.partStart,
      sampleCount: this.written,
      startSeconds: this.partStart / rate,
      durationSeconds: this.written / rate,
      byteSize: blob.size,
      blob,
    });
    this.partIndex += 1;
    this.partStart += this.written;
    this.written = 0;
  }
}

function concatAll(chunks: Float32Array[], length: number): Float32Array {
  const out = new Float32Array(length);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.length;
  }
  return out;
}

// ── WAV writer ───────────────────────────────────────────────────────────────

/** A 16-bit PCM mono WAV writer; needs no encoder. */
export function createWavWriter(sampleRate: number): AudioPartWriter {
  const chunks: Int16Array[] = [];
  let frames = 0;
  let open = true;
  return {
    async write(samples) {
      if (!open) throw new ClippingError("unknown");
      const pcm = new Int16Array(samples.length);
      for (let i = 0; i < samples.length; i += 1) {
        const s = Math.max(-1, Math.min(1, samples[i]));
        pcm[i] = s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff);
      }
      chunks.push(pcm);
      frames += samples.length;
    },
    async finish() {
      open = false;
      const parts: BlobPart[] = [wavHeader(frames, sampleRate)];
      for (const chunk of chunks) parts.push(chunk.buffer as ArrayBuffer);
      chunks.length = 0;
      return new Blob(parts, { type: "audio/wav" });
    },
    async abort() {
      open = false;
      chunks.length = 0;
    },
  };
}

/** The 44-byte RIFF header of a mono 16-bit PCM WAV file. */
export function wavHeader(frames: number, sampleRate: number): ArrayBuffer {
  const dataBytes = frames * 2;
  const buffer = new ArrayBuffer(44);
  const view = new DataView(buffer);
  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  ascii(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  ascii(8, "WAVE");
  ascii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  ascii(36, "data");
  view.setUint32(40, dataBytes, true);
  return buffer;
}

// ── Extraction ───────────────────────────────────────────────────────────────

/** Largest silence buffer written at once (10 s), so a timestamp jump never allocates hugely. */
const SILENCE_CHUNK = 10 * AUDIO_SAMPLE_RATE;

async function writeSilence(splitter: PartSplitter, samples: number, signal?: AbortSignal): Promise<void> {
  let left = samples;
  while (left > 0) {
    throwIfAborted(signal);
    const n = Math.min(left, SILENCE_CHUNK);
    await splitter.write(new Float32Array(n));
    left -= n;
  }
}

export interface ExtractAudioOptions {
  /** Seconds of source to extract, from 0 (the probed duration). */
  duration: number;
  /** Largest allowed part in bytes (server limit). */
  maxPartBytes: number;
  /** Force WAV (diagnostics, or when Opus failed before). */
  format?: AudioFormatId | "auto";
  maxPartSeconds?: number;
  signal?: AbortSignal;
  onProgress?: (fraction: number) => void;
}

/** Opus in WebM when the browser can encode it, else WAV. */
export async function chooseAudioFormat(
  encoder: AudioEncoderSupport | undefined,
  requested: AudioFormatId | "auto" = "auto",
): Promise<AudioFormatId> {
  if (requested === "wav-pcm16") return "wav-pcm16";
  if (encoder && (await encoder.canEncodeOpus(AUDIO_SAMPLE_RATE, OPUS_BITRATE))) return "opus-webm";
  if (requested === "opus-webm") throw new ClippingError("cannot_decode", "This browser cannot prepare compressed audio.");
  return "wav-pcm16";
}

/**
 * Decode the audio track of an open recording and encode it into parts.
 * The handle stays owned by the caller.
 */
export async function extractAudio(
  handle: MediaInputHandle,
  encoder: AudioEncoderSupport | undefined,
  options: ExtractAudioOptions,
): Promise<ExtractedAudio> {
  const { signal } = options;
  if (!(options.duration > 0) || !Number.isFinite(options.duration)) {
    throw new ClippingError("invalid_range");
  }
  throwIfAborted(signal);
  const format = await chooseAudioFormat(encoder, options.format ?? "auto");
  const createWriter: PartWriterFactory =
    format === "opus-webm" && encoder
      ? () => encoder.createOpusWebmWriter(AUDIO_SAMPLE_RATE, OPUS_BITRATE)
      : async () => createWavWriter(AUDIO_SAMPLE_RATE);

  const parts: ExtractedAudioPart[] = [];
  const splitter = new PartSplitter({
    sampleRate: AUDIO_SAMPLE_RATE,
    maxPartSeconds: options.maxPartSeconds,
    createWriter,
    onPart: (part) => {
      if (part.byteSize > options.maxPartBytes) {
        throw new ClippingError("unknown", "The prepared audio is too large to send. Try again.");
      }
      parts.push(part);
    },
  });

  let resampler: StreamingResampler | null = null;
  /** Source time, in seconds, just after the last decoded frame used. */
  let expected = 0;
  let sawAudio = false;
  const tolerance = Math.round(TIMESTAMP_TOLERANCE_SECONDS * AUDIO_SAMPLE_RATE);
  try {
    for await (const block of decodeAudioRange(
      handle,
      { start: 0, end: options.duration },
      { signal, onProgress: options.onProgress },
    )) {
      try {
        if (!resampler || resampler.inputRate !== block.sampleRate) {
          resampler = new StreamingResampler(block.sampleRate, AUDIO_SAMPLE_RATE);
        }
        let mono = block.readMono();
        let start = block.timestamp;
        // Compare against what was really written, so small rounding never
        // accumulates into drift: a gap (or audio starting after 0) is filled.
        const lag = Math.round(start * AUDIO_SAMPLE_RATE) - splitter.totalSamples;
        if (lag > tolerance) {
          await writeSilence(splitter, lag, signal);
        } else if (start - expected < -TIMESTAMP_TOLERANCE_SECONDS) {
          // Overlap or audio before 0: drop what was already covered.
          const skip = Math.min(mono.length, Math.round((expected - start) * block.sampleRate));
          mono = mono.subarray(skip);
          start += skip / block.sampleRate;
        }
        if (mono.length > 0) {
          sawAudio = true;
          await splitter.write(resampler.push(mono));
          expected = start + mono.length / block.sampleRate;
        }
      } finally {
        block.close();
      }
      throwIfAborted(signal);
    }
    if (!sawAudio) throw new ClippingError("no_audio_track");
    // Audio that ends before the video: pad with silence so the parts cover
    // the whole recording (the server checks coverage).
    const tail = Math.round(options.duration * AUDIO_SAMPLE_RATE) - splitter.totalSamples;
    if (tail > 0) await writeSilence(splitter, tail, signal);
    await splitter.finish();
  } catch (error) {
    await splitter.abort();
    throw error;
  }
  if (parts.length === 0) throw new ClippingError("no_audio_track");
  return {
    format,
    mimeType: AUDIO_FORMATS[format].mimeType,
    sampleRate: AUDIO_SAMPLE_RATE,
    boundaries: "silence-aware",
    totalSamples: splitter.totalSamples,
    parts,
  };
}
