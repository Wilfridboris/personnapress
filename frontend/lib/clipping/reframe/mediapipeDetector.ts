/**
 * MediaPipe face detector (Epic 31, Story 31.7). Worker only, loaded by
 * dynamic import from `worker/media.worker.ts` the first time reframe runs.
 *
 * Library: `@mediapipe/tasks-vision` pinned at 1.2.3 (Apache-2.0). Model:
 * BlazeFace short-range, float16 (Apache-2.0, 229,746 bytes). CPU delegate:
 * frames are scaled to about 320 px wide first, where BlazeFace takes a few
 * milliseconds. Every file comes from the app's own origin and the origin
 * guard refuses anything else (CA-6).
 */
import {
  MEDIAPIPE_DETECTOR_ID,
  REFRAME_ASSETS,
  type DetectorImage,
  type FaceDetectorLike,
} from "./detector";
import { installOriginGuard } from "./originGuard";
import type { FaceBox } from "./smoothing";

/**
 * True in a module worker, where `importScripts` throws a TypeError. Turbopack
 * emits the media worker as a classic worker (MediaPipe then loads its classic
 * loader with `importScripts`); a module worker gets the ES module loader.
 */
export function isModuleWorker(scope: { importScripts?: (...urls: string[]) => void }): boolean {
  if (typeof scope.importScripts !== "function") return true;
  try {
    scope.importScripts();
    return false;
  } catch {
    return true;
  }
}

export async function loadMediapipeFaceDetector(
  scope: Parameters<typeof installOriginGuard>[0] & { importScripts?: (...urls: string[]) => void },
  origin: string,
): Promise<FaceDetectorLike> {
  installOriginGuard(scope, origin, (url) => import(/* webpackIgnore: true */ /* turbopackIgnore: true */ url));
  const vision = await import("@mediapipe/tasks-vision");
  const fileset = await vision.FilesetResolver.forVisionTasks(
    new URL(REFRAME_ASSETS.wasmBase, origin).href,
    isModuleWorker(scope),
  );
  const detector = await vision.FaceDetector.createFromOptions(fileset, {
    baseOptions: { modelAssetPath: new URL(REFRAME_ASSETS.model, origin).href, delegate: "CPU" },
    runningMode: "IMAGE",
    minDetectionConfidence: 0.5,
  });
  return {
    id: MEDIAPIPE_DETECTOR_ID,
    detect(image: DetectorImage, width: number, height: number): FaceBox[] {
      const result = detector.detect(image as unknown as Parameters<typeof detector.detect>[0]);
      const faces: FaceBox[] = [];
      for (const d of result.detections) {
        const box = d.boundingBox;
        if (!box || width <= 0 || height <= 0) continue;
        faces.push({
          cx: (box.originX + box.width / 2) / width,
          cy: (box.originY + box.height / 2) / height,
          width: box.width / width,
          height: box.height / height,
          score: d.categories[0]?.score ?? 0,
        });
      }
      return faces;
    },
    close() {
      detector.close();
    },
  };
}
