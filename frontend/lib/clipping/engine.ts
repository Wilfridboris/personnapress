/**
 * The media engine adapter boundary (Epic 31, Story 31.1).
 *
 * Every clipping module talks to the media library through this small typed
 * interface, never directly. The real implementation is
 * `mediabunnyAdapter.ts`; tests inject fakes (jsdom has no WebCodecs).
 */

export type ContainerName = "mp4" | "mov" | "webm" | "mkv" | "other";

export interface Closable {
  close(): void;
}

/** A decoded video frame. The receiver owns it and must call `close()`. */
export interface EngineVideoSample extends Closable {
  /** Presentation timestamp in seconds (source time). */
  timestamp: number;
  /** Duration in seconds. */
  duration: number;
  /** Display width and height in pixels (rotation applied). */
  displayWidth: number;
  displayHeight: number;
  /** A WebCodecs VideoFrame the caller must close separately. */
  toVideoFrame(): VideoFrame;
  /** Draw the frame (rotation applied) into a 2D context. */
  draw(
    context: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D,
    dx: number,
    dy: number,
    dWidth?: number,
    dHeight?: number,
  ): void;
}

/** A decoded block of audio. The receiver owns it and must call `close()`. */
export interface EngineAudioSample extends Closable {
  timestamp: number;
  duration: number;
  sampleRate: number;
  numberOfChannels: number;
  numberOfFrames: number;
  /** A WebCodecs AudioData the caller must close separately. */
  toAudioData(): AudioData;
  /**
   * The block's audio as one mono channel of 32-bit floats (the average of
   * all channels), `numberOfFrames` long, at `sampleRate` (Story 31.2).
   */
  readMono(): Float32Array;
}

/** Writes one encoded audio part from mono float samples (Story 31.2). */
export interface AudioPartWriter {
  /** Append mono samples at the writer's sample rate. */
  write(samples: Float32Array): Promise<void>;
  /** Finish the part and return the encoded file. */
  finish(): Promise<Blob>;
  /** Drop the part (after a cancel or an error). Safe to call more than once. */
  abort(): Promise<void>;
}

/** Compressed speech encoding offered by the media library (Story 31.2). */
export interface AudioEncoderSupport {
  /** True when this browser can encode mono Opus at this rate and bitrate. */
  canEncodeOpus(sampleRate: number, bitrate: number): Promise<boolean>;
  /** A writer producing one Opus-in-WebM file (`audio/webm`). */
  createOpusWebmWriter(sampleRate: number, bitrate: number): Promise<AudioPartWriter>;
}

export interface RawVideoTrackInfo {
  codec: string | null;
  displayWidth: number;
  displayHeight: number;
  rotation: 0 | 90 | 180 | 270;
  /** Average frames per second from the first packets; null if unknown. */
  frameRate: number | null;
  decodable: boolean;
}

export interface RawAudioTrackInfo {
  codec: string | null;
  sampleRate: number;
  numberOfChannels: number;
  decodable: boolean;
}

export interface RawProbe {
  container: ContainerName;
  mimeType: string | null;
  duration: number;
  video: RawVideoTrackInfo | null;
  audio: RawAudioTrackInfo | null;
}

/** One opened local file. Reads by byte ranges; never loads the whole file. */
export interface MediaInputHandle {
  readProbe(): Promise<RawProbe>;
  /** Decoded video frames whose time range intersects `[start, end)`. */
  videoSamples(start: number, end: number): AsyncIterable<EngineVideoSample>;
  /** One frame per requested timestamp (null when none is shown there). */
  videoSamplesAt(timestamps: readonly number[]): AsyncIterable<EngineVideoSample | null>;
  /** Decoded audio blocks whose time range intersects `[start, end)`. */
  audioSamples(start: number, end: number): AsyncIterable<EngineAudioSample>;
  /** Free readers and decoders. Safe to call more than once. */
  dispose(): void;
}

export interface MediaEngineAdapter {
  open(file: Blob): Promise<MediaInputHandle>;
  /** Audio encoding for extraction (Story 31.2); absent means WAV only. */
  audioEncoder?: AudioEncoderSupport;
}

export type ClippingErrorCode =
  | "unsupported_file"
  | "no_video_track"
  | "no_audio_track"
  | "cannot_decode"
  | "invalid_range"
  | "aborted"
  | "worker_failed"
  | "too_long"
  | "upload_failed"
  | "unknown";

const PLAIN_MESSAGES: Record<ClippingErrorCode, string> = {
  unsupported_file:
    "This file is not a video PersonnaPress can open. Choose an MP4, MOV, WebM, or MKV recording.",
  no_video_track: "This file has no video in it. Choose a video recording.",
  no_audio_track: "This recording has no sound, so it cannot be transcribed.",
  cannot_decode:
    "This browser cannot read the video in this file. Try an MP4 recording in H.264.",
  invalid_range: "The selected part of the recording is not valid.",
  aborted: "The task was cancelled.",
  worker_failed: "Video processing stopped unexpectedly. Reload the page and try again.",
  too_long: "This recording is longer than the current limit. Choose a shorter recording.",
  upload_failed:
    "The audio could not be uploaded. Check your connection and try again; finished parts are kept.",
  unknown: "Something went wrong while reading the video. Try again.",
};

/** A clipping failure with a stable code and a plain-language message. */
export class ClippingError extends Error {
  readonly code: ClippingErrorCode;
  constructor(code: ClippingErrorCode, message?: string) {
    super(message ?? PLAIN_MESSAGES[code]);
    this.name = "ClippingError";
    this.code = code;
  }
}

export function plainClippingMessage(code: ClippingErrorCode): string {
  return PLAIN_MESSAGES[code];
}

export function abortedError(): ClippingError {
  return new ClippingError("aborted");
}

export function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted) throw abortedError();
}

/** Normalise anything thrown into a ClippingError (unknown errors get a plain message). */
export function toClippingError(error: unknown): ClippingError {
  if (error instanceof ClippingError) return error;
  if (error instanceof DOMException && error.name === "AbortError") return abortedError();
  return new ClippingError("unknown");
}
