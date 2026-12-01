/**
 * Typed message protocol between the main thread and the media worker
 * (Epic 31, Story 31.1).
 *
 * Every request carries a `requestId`; the worker answers with zero or more
 * `progress` messages, then exactly one of `result`, `error`, or `cancelled`.
 * Later stories add operations by extending `MediaWorkerOperations` (for
 * example `extract-audio` in 31.2, `export-clip` in 31.9) and registering a
 * handler in `handler.ts`.
 */

import type { AudioFormatId, ExtractedAudio } from "../audioExtract";
import type { ClippingErrorCode } from "../engine";
import type { ProbeResult } from "../probe";
import type { AnalyzeReframeParams, AnalyzeReframeResult } from "../reframe/analyzeReframe";
import type { TimeRange } from "../timeline";
import type { StoredClipEdit } from "../clipTimeline";
import type { ClipCrop } from "../reframe/cropPath";
import type { ClipQuality } from "../outputSpec";
import type { ClipCaptions } from "../captions/model";
import type { TranscriptSegment, TranscriptWord } from "../transcriptionApi";
import type { ExportClipResult } from "../export/exportClip";

export interface DecodeSummaryParams {
  file: Blob;
  track: "video" | "audio";
  range: TimeRange;
  /** Stop after this many samples (diagnostics and smoke checks). */
  maxSamples?: number;
}

export interface DecodeSummaryResult {
  track: "video" | "audio";
  samples: number;
  firstTimestamp: number | null;
  lastTimestamp: number | null;
  /** Display size of the first video frame; null for audio. */
  width: number | null;
  height: number | null;
}

export interface ExtractAudioParams {
  file: Blob;
  /** Seconds to extract from 0: the probed duration. */
  duration: number;
  /** Largest allowed part in bytes (from the server limits). */
  maxPartBytes: number;
  format?: AudioFormatId | "auto";
  maxPartSeconds?: number;
}

/** Operation name to params and result. */
export interface MediaWorkerOperations {
  probe: { params: { file: Blob }; result: ProbeResult };
  "decode-summary": { params: DecodeSummaryParams; result: DecodeSummaryResult };
  "extract-audio": { params: ExtractAudioParams; result: ExtractedAudio };
  /** Story 31.7: face analysis and the smoothed crop path for one clip. */
  "analyze-reframe": { params: AnalyzeReframeParams; result: AnalyzeReframeResult };
  /**
   * Story 31.8: load the bundled caption fonts in the worker (31.9 runs it
   * before the first export frame) and report a measured sample line. Fails
   * when the sample measures the same as the plain sans-serif fallback (the
   * caption font is not in use), so an export never draws with the fallback.
   */
  "caption-fonts": { params: Record<string, never>; result: CaptionFontsCheck };
  /** Story 31.9: render one clip to a fast-start MP4 (H.264, AAC) in the worker. */
  "export-clip": { params: ExportClipParams; result: ExportClipResult };
}

export interface ExportClipParams {
  file: Blob;
  clip: StoredClipEdit;
  crop: ClipCrop | null;
  quality: ClipQuality;
  /** Null or disabled means no captions. */
  captions: ClipCaptions | null;
  /** Transcript words overlapping the clip trim (only needed with captions). */
  words: TranscriptWord[];
  segments: TranscriptSegment[];
}

export interface CaptionFontsCheck {
  loaded: true;
  /** Width of the sample line in the caption font and in plain sans-serif, or null without OffscreenCanvas. */
  sampleWidth: number | null;
  fallbackWidth: number | null;
}

export type MediaWorkerOp = keyof MediaWorkerOperations;

export type MediaWorkerRequest = {
  [K in MediaWorkerOp]: {
    type: "request";
    requestId: string;
    op: K;
    params: MediaWorkerOperations[K]["params"];
  };
}[MediaWorkerOp];

export interface MediaWorkerCancel {
  type: "cancel";
  requestId: string;
}

export type MainToWorkerMessage = MediaWorkerRequest | MediaWorkerCancel;

export interface MediaWorkerProgress {
  type: "progress";
  requestId: string;
  /** 0 to 1. */
  fraction: number;
}

export interface MediaWorkerResult {
  type: "result";
  requestId: string;
  result: MediaWorkerOperations[MediaWorkerOp]["result"];
}

export interface MediaWorkerError {
  type: "error";
  requestId: string;
  code: ClippingErrorCode;
  /** Plain-language message, safe to show. */
  message: string;
}

export interface MediaWorkerCancelled {
  type: "cancelled";
  requestId: string;
}

export type WorkerToMainMessage =
  | MediaWorkerProgress
  | MediaWorkerResult
  | MediaWorkerError
  | MediaWorkerCancelled;

const OPS: readonly MediaWorkerOp[] = ["probe", "decode-summary", "extract-audio", "analyze-reframe", "caption-fonts", "export-clip"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** Runtime guard for messages arriving in the worker. */
export function isMainToWorkerMessage(value: unknown): value is MainToWorkerMessage {
  if (!isRecord(value) || typeof value.requestId !== "string" || value.requestId === "") {
    return false;
  }
  if (value.type === "cancel") return true;
  return (
    value.type === "request" &&
    typeof value.op === "string" &&
    (OPS as readonly string[]).includes(value.op) &&
    isRecord(value.params)
  );
}

/** Runtime guard for messages arriving on the main thread. */
export function isWorkerToMainMessage(value: unknown): value is WorkerToMainMessage {
  if (!isRecord(value) || typeof value.requestId !== "string") return false;
  switch (value.type) {
    case "progress":
      return typeof value.fraction === "number";
    case "result":
      return "result" in value;
    case "error":
      return typeof value.code === "string" && typeof value.message === "string";
    case "cancelled":
      return true;
    default:
      return false;
  }
}
