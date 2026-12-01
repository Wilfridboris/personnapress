/**
 * Media worker request handling (Epic 31, Story 31.1).
 *
 * Pure of worker globals: `media.worker.ts` wires it to `self`, tests drive it
 * directly with a fake adapter and a recording `post` function.
 */

import { extractAudio } from "../audioExtract";
import { decodeAudioRange, decodeVideoRange } from "../decodeStream";
import {
  ClippingError,
  throwIfAborted,
  toClippingError,
  type MediaEngineAdapter,
} from "../engine";
import { probeHandle } from "../probe";
import { analyzeReframe } from "../reframe/analyzeReframe";
import type { CreateAnalysisCanvas } from "../reframe/analyzeReframe";
import type { FaceDetectorLoader } from "../reframe/detector";
import { parseClipCrop } from "../reframe/cropPath";
import { timelineForClip } from "../clipTimeline";
import { layoutForClip } from "../captions/clipCaptions";
import { createCanvasMeasurer } from "../captions/render";
import { exportClip, type ExportCanvas } from "../export/exportClip";
import {
  isMainToWorkerMessage,
  type MediaWorkerOp,
  type CaptionFontsCheck,
  type MediaWorkerOperations,
  type WorkerToMainMessage,
} from "./protocol";

export interface OperationContext {
  signal: AbortSignal;
  progress: (fraction: number) => void;
}

export type OperationHandlers = {
  [K in MediaWorkerOp]: (
    params: MediaWorkerOperations[K]["params"],
    context: OperationContext,
  ) => Promise<MediaWorkerOperations[K]["result"]>;
};

/** Progress messages are throttled to at most one per this many fraction points. */
const PROGRESS_STEP = 0.01;

export interface DefaultOperationOptions {
  /** Story 31.7: loads the face detector lazily, the first time reframe runs. */
  loadFaceDetector?: FaceDetectorLoader;
  /** Tests replace the OffscreenCanvas the frames are scaled onto. */
  createAnalysisCanvas?: CreateAnalysisCanvas;
  /** Story 31.8: loads the caption fonts into the worker scope and measures a sample. */
  prepareCaptionFonts?: () => Promise<CaptionFontsCheck>;
  /** Story 31.9: the output canvas for export (default: OffscreenCanvas). */
  createExportCanvas?: (width: number, height: number) => ExportCanvas;
  now?: () => number;
}

function defaultExportCanvas(width: number, height: number): ExportCanvas {
  if (typeof OffscreenCanvas === "undefined") throw new ClippingError("cannot_encode");
  return new OffscreenCanvas(width, height);
}

export function createDefaultOperations(
  adapter: MediaEngineAdapter,
  { loadFaceDetector, createAnalysisCanvas, prepareCaptionFonts, createExportCanvas, now }: DefaultOperationOptions = {},
): OperationHandlers {
  return {
    "export-clip": async ({ file, clip, crop, quality, captions, words, segments }, { signal, progress }) => {
      throwIfAborted(signal);
      if (!adapter.clipWriter) throw new ClippingError("cannot_encode");
      const timeline = timelineForClip(clip);
      const handle = await adapter.open(file);
      try {
        return await exportClip(handle, {
          timeline,
          crop: crop ? parseClipCrop(crop) : null,
          quality,
          writer: adapter.clipWriter,
          createCanvas: createExportCanvas ?? defaultExportCanvas,
          signal,
          progress,
          now,
          layoutCaptions: async (ctx, aspect) => {
            if (!captions || !captions.enabled) return null;
            // Never export with the fallback font (Story 31.8 rule).
            if (!prepareCaptionFonts) throw new ClippingError("unknown");
            const fonts = await prepareCaptionFonts();
            // The fonts reported loaded, but text still measures like the fallback: refuse.
            if (fonts.sampleWidth !== null && fonts.sampleWidth === fonts.fallbackWidth) {
              throw new ClippingError("unknown", "The caption font did not load. Try the export again.");
            }
            return layoutForClip({
              clip,
              captions,
              words,
              segments,
              aspect,
              quality,
              measure: createCanvasMeasurer(ctx),
            });
          },
        });
      } finally {
        handle.dispose();
      }
    },
    "caption-fonts": async (_params, { signal, progress }) => {
      throwIfAborted(signal);
      if (!prepareCaptionFonts) throw new ClippingError("unknown");
      const result = await prepareCaptionFonts();
      progress(1);
      return result;
    },
    probe: async ({ file }, { signal, progress }) => {
      throwIfAborted(signal);
      const handle = await adapter.open(file);
      try {
        throwIfAborted(signal);
        const result = await probeHandle(handle, file);
        throwIfAborted(signal);
        progress(1);
        return result;
      } finally {
        handle.dispose();
      }
    },
    "decode-summary": async ({ file, track, range, maxSamples }, { signal, progress }) => {
      throwIfAborted(signal);
      const handle = await adapter.open(file);
      try {
        throwIfAborted(signal);
        let samples = 0;
        let firstTimestamp: number | null = null;
        let lastTimestamp: number | null = null;
        let width: number | null = null;
        let height: number | null = null;
        const limit = maxSamples !== undefined && maxSamples > 0 ? maxSamples : Infinity;
        const options = { signal, onProgress: progress };
        const stream =
          track === "video"
            ? decodeVideoRange(handle, range, options)
            : decodeAudioRange(handle, range, options);
        for await (const sample of stream) {
          try {
            samples += 1;
            if (firstTimestamp === null) firstTimestamp = sample.timestamp;
            lastTimestamp = sample.timestamp;
            if (width === null && "displayWidth" in sample) {
              width = sample.displayWidth;
              height = sample.displayHeight;
            }
          } finally {
            sample.close();
          }
          if (samples >= limit) break;
        }
        return { track, samples, firstTimestamp, lastTimestamp, width, height };
      } finally {
        handle.dispose();
      }
    },
    "extract-audio": async (
      { file, duration, maxPartBytes, format, maxPartSeconds },
      { signal, progress },
    ) => {
      throwIfAborted(signal);
      const handle = await adapter.open(file);
      try {
        throwIfAborted(signal);
        const result = await extractAudio(handle, adapter.audioEncoder, {
          duration,
          maxPartBytes,
          format,
          maxPartSeconds,
          signal,
          onProgress: progress,
        });
        progress(1);
        return result;
      } finally {
        handle.dispose();
      }
    },
    "analyze-reframe": async ({ file, timestamps, aspect }, { signal, progress }) => {
      throwIfAborted(signal);
      const handle = await adapter.open(file);
      try {
        return await analyzeReframe(
          handle,
          { timestamps, aspect },
          { signal, progress, loadDetector: loadFaceDetector, createCanvas: createAnalysisCanvas },
        );
      } finally {
        handle.dispose();
      }
    },
  };
}

export interface MediaWorkerHandlerOptions {
  operations: OperationHandlers;
  post: (message: WorkerToMainMessage) => void;
}

/** Returns the `onmessage` data handler for the media worker. */
export function createMediaWorkerHandler({ operations, post }: MediaWorkerHandlerOptions) {
  const inFlight = new Map<string, AbortController>();

  async function run(requestId: string, op: MediaWorkerOp, params: unknown) {
    const controller = new AbortController();
    inFlight.set(requestId, controller);
    let lastSent = -1;
    const progress = (fraction: number) => {
      if (controller.signal.aborted) return;
      const clamped = Math.min(1, Math.max(0, fraction));
      if (clamped === 1 || clamped - lastSent >= PROGRESS_STEP) {
        lastSent = clamped;
        post({ type: "progress", requestId, fraction: clamped });
      }
    };
    try {
      const handler = operations[op] as (
        p: unknown,
        c: OperationContext,
      ) => Promise<MediaWorkerOperations[MediaWorkerOp]["result"]>;
      const result = await handler(params, { signal: controller.signal, progress });
      if (controller.signal.aborted) {
        post({ type: "cancelled", requestId });
      } else {
        post({ type: "result", requestId, result });
      }
    } catch (error) {
      const clippingError = toClippingError(error);
      if (!(error instanceof ClippingError)) {
        // Unexpected failures keep their detail in the worker console only.
        console.error(`[clipping worker] ${op} failed`, error);
      }
      if (controller.signal.aborted || clippingError.code === "aborted") {
        post({ type: "cancelled", requestId });
      } else {
        post({
          type: "error",
          requestId,
          code: clippingError.code,
          message: clippingError.message,
        });
      }
    } finally {
      inFlight.delete(requestId);
    }
  }

  return function handleMessage(data: unknown): void {
    if (!isMainToWorkerMessage(data)) return;
    if (data.type === "cancel") {
      inFlight.get(data.requestId)?.abort();
      return;
    }
    // A duplicate id is ignored: answering it would settle the live request.
    if (inFlight.has(data.requestId)) return;
    void run(data.requestId, data.op, data.params);
  };
}
