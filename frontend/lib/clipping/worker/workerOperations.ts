/**
 * The operation set the real media worker runs (Stories 31.1 and 31.7), kept
 * apart from `media.worker.ts` so a test can check the production wiring.
 * The face detector module loads only when reframe runs, from this origin
 * (CA-6); a new detector is created per analysis and closed after it.
 */
import { createMediabunnyAdapter } from "../mediabunnyAdapter";
import type { MediaEngineAdapter } from "../engine";
import { createDefaultOperations, type OperationHandlers } from "./handler";

export interface WorkerScopeLike {
  fetch: typeof fetch;
  location: { origin: string };
}

export function createWorkerOperations(
  scope: WorkerScopeLike,
  adapter: MediaEngineAdapter = createMediabunnyAdapter(),
): OperationHandlers {
  const loadFaceDetector = async () => {
    const { loadMediapipeFaceDetector } = await import("../reframe/mediapipeDetector");
    return loadMediapipeFaceDetector(scope, scope.location.origin);
  };
  return createDefaultOperations(adapter, { loadFaceDetector });
}
