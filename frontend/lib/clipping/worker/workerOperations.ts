/**
 * The operation set the real media worker runs (Stories 31.1 and 31.7), kept
 * apart from `media.worker.ts` so a test can check the production wiring.
 * The face detector module loads only when reframe runs, from this origin
 * (CA-6); a new detector is created per analysis and closed after it.
 */
import { createMediabunnyAdapter } from "../mediabunnyAdapter";
import type { MediaEngineAdapter } from "../engine";
import { createDefaultOperations, type OperationHandlers } from "./handler";
import type { FontScope } from "../captions/fonts";
import type { CaptionFontsCheck } from "./protocol";
import { ClippingError } from "../engine";

export interface WorkerScopeLike {
  fetch: typeof fetch;
  location: { origin: string };
}

/** Story 31.8: load the caption fonts into the worker scope (same files as the main thread) and measure a sample. */
export async function prepareWorkerCaptionFonts(scope: unknown): Promise<CaptionFontsCheck> {
  const { loadCaptionFonts, captionFont } = await import("../captions/fonts");
  await loadCaptionFonts(scope as FontScope);
  const Offscreen = (scope as { OffscreenCanvas?: typeof OffscreenCanvas }).OffscreenCanvas;
  if (!Offscreen) return { loaded: true, sampleWidth: null, fallbackWidth: null };
  const ctx = new Offscreen(8, 8).getContext("2d");
  if (!ctx) return { loaded: true, sampleWidth: null, fallbackWidth: null };
  const sample = "Watch this part";
  ctx.font = captionFont(900, 100);
  const sampleWidth = ctx.measureText(sample).width;
  ctx.font = "900 100px sans-serif";
  const fallbackWidth = ctx.measureText(sample).width;
  if (sampleWidth === fallbackWidth) {
    // The font set took the faces but the canvas still draws the fallback: 31.9 must not export.
    throw new ClippingError("unknown");
  }
  return { loaded: true, sampleWidth, fallbackWidth };
}

export function createWorkerOperations(
  scope: WorkerScopeLike,
  adapter: MediaEngineAdapter = createMediabunnyAdapter(),
): OperationHandlers {
  const loadFaceDetector = async () => {
    const { loadMediapipeFaceDetector } = await import("../reframe/mediapipeDetector");
    return loadMediapipeFaceDetector(scope, scope.location.origin);
  };
  return createDefaultOperations(adapter, { loadFaceDetector, prepareCaptionFonts: () => prepareWorkerCaptionFonts(scope) });
}
