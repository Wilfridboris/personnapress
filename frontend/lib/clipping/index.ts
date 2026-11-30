/**
 * Public surface of the browser media engine (Epic 31, Story 31.1).
 *
 * Pure modules (timeline, outputSpec, capabilities decision) are safe
 * anywhere. The worker client is NOT re-exported here: import
 * `@/lib/clipping/client` lazily from the Clips area only. Mediabunny is only
 * ever loaded inside the media worker.
 */

export * from "./timeline";
export * from "./clipTimeline";
export * from "./outputSpec";
export * from "./capabilities";
export * from "./engine";
export type { ProbeResult } from "./probe";
export * from "./fingerprint";
export * from "./openDecision";
export type { AudioFormatId, ExtractedAudio, ExtractedAudioPart } from "./audioExtract";
export type {
  DecodeSummaryParams,
  DecodeSummaryResult,
  ExtractAudioParams,
  MediaWorkerOp,
  MediaWorkerOperations,
} from "./worker/protocol";
