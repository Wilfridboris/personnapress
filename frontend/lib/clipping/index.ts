/**
 * Public surface of the browser media engine (Epic 31, Story 31.1).
 *
 * Pure modules (timeline, outputSpec, capabilities decision) are safe
 * anywhere. The worker client is NOT re-exported here: import
 * `@/lib/clipping/client` lazily from the Clips area only. Mediabunny is only
 * ever loaded inside the media worker.
 */

export * from "./timeline";
export * from "./outputSpec";
export * from "./capabilities";
export * from "./engine";
export type { ProbeResult } from "./probe";
export type {
  DecodeSummaryParams,
  DecodeSummaryResult,
  MediaWorkerOp,
  MediaWorkerOperations,
} from "./worker/protocol";
