/**
 * Face detector interface for reframe (Epic 31, Story 31.7).
 *
 * One small interface so the detector can be swapped. The only implementation
 * is MediaPipe Tasks Vision with the BlazeFace short-range model
 * (`mediapipeDetector.ts`), loaded lazily inside the media worker the first
 * time reframe runs. Every file it needs is served from the app's own origin
 * (CA-6): see `REFRAME_ASSETS`.
 */
import type { FaceBox } from "./smoothing";

/** Anything a 2D canvas can draw from, in the worker. */
export type DetectorImage = OffscreenCanvas | ImageBitmap | VideoFrame;

export interface FaceDetectorLike {
  /** Detector name and version, stored with the analysis. */
  readonly id: string;
  /** Faces in fractions of the image size. */
  detect(image: DetectorImage, width: number, height: number): Promise<FaceBox[]> | FaceBox[];
  close(): void;
}

/** Loads a detector; rejects when it cannot (the analysis then falls back to a centre crop). */
export type FaceDetectorLoader = () => Promise<FaceDetectorLike>;

export const MEDIAPIPE_TASKS_VISION_VERSION = "1.2.3";

/**
 * Same-origin paths of the self-hosted detector files. The WASM pair is copied
 * from `node_modules/@mediapipe/tasks-vision/wasm` by
 * `scripts/copy-reframe-assets.mjs` (run before dev and build; gitignored);
 * the model file is committed.
 */
export const REFRAME_ASSETS = {
  wasmBase: `/vendor/mediapipe/tasks-vision-${MEDIAPIPE_TASKS_VISION_VERSION}`,
  model: "/vendor/mediapipe/models/blaze_face_short_range.tflite",
} as const;

export const MEDIAPIPE_DETECTOR_ID = `mediapipe-blazeface-short-range@${MEDIAPIPE_TASKS_VISION_VERSION}`;
