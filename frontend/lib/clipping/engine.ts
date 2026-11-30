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
}

export type ClippingErrorCode =
  | "unsupported_file"
  | "no_video_track"
  | "no_audio_track"
  | "cannot_decode"
  | "invalid_range"
  | "aborted"
  | "worker_failed"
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
