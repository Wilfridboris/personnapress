/**
 * Typed calls to the clips and clip suggestion API (Epic 31, Story 31.4).
 * Routes live under `/clients/{clientId}/recordings/{recordingId}` (backend
 * `app/routers/clips.py`). Injected as `ClipsApi` so components are tested
 * without a network. Story 31.5 adds accept, discard, trim and manual clips.
 * Pause cleanup (31.6) is `pauseCleanupApi` below.
 */

import { fetchAPI } from "@/lib/api";

export type ClipStatus = "suggested" | "accepted" | "discarded";
export type ClipOrigin = "suggested" | "manual";
export type SuggestionJobStatus = "pending" | "in_progress" | "complete" | "failed";

/** One clip. Times are source (video) seconds, snapped to word boundaries. */
export interface Clip {
  id: string;
  recording_id: string;
  status: ClipStatus;
  origin: ClipOrigin;
  start_seconds: number;
  end_seconds: number;
  /** Length of the trim range (`end_seconds - start_seconds`). */
  duration_seconds: number;
  /** Length after pause cuts (31.6); equals `duration_seconds` when cleanup is off. */
  effective_duration_seconds: number;
  /** Pause time removed by cleanup (31.6); 0 when cleanup is off. */
  removed_seconds: number;
  title: string;
  hook: string | null;
  /** 0 to 100 for suggested clips; null for manual clips. */
  score: number | null;
  reason: string | null;
  /** `[[start, end], ...]` source seconds kept inside the range (31.6), or null for continuous. */
  keep_segments: [number, number][] | null;
  /** Pause length in seconds used by cleanup; null means cleanup is off. */
  pause_threshold: number | null;
  crop: Record<string, unknown> | null;
  captions: Record<string, unknown> | null;
  export_state: string | null;
  export_stale: boolean;
  export: Record<string, unknown> | null;
  video_media_item_id: string | null;
  campaign_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ClipList {
  recording_id: string;
  clips: Clip[];
}

export interface SuggestionStatus {
  recording_id: string;
  transcript_available: boolean;
  /** A run can start: a transcript exists and the suggestion service is configured. */
  suggestions_available: boolean;
  job_id: string | null;
  job_status: SuggestionJobStatus | null;
  windows_done: number;
  windows_total: number;
  /** Clips still waiting for review on this recording. */
  suggested_count: number;
  failure_code: string | null;
  /** Plain-language reason, safe to show as is. */
  failure_message: string | null;
  runs_used: number;
  /** Monthly limit; null is unlimited. */
  runs_limit: number | null;
}

export interface ClipsApi {
  startSuggestions(clientId: string, recordingId: string): Promise<SuggestionStatus>;
  suggestionStatus(clientId: string, recordingId: string): Promise<SuggestionStatus>;
  listClips(clientId: string, recordingId: string, statuses?: ClipStatus[]): Promise<ClipList>;
  getClip(clientId: string, recordingId: string, clipId: string): Promise<Clip>;
}

const one = (clientId: string, recordingId: string) =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}`;

export const clipsApi: ClipsApi = {
  startSuggestions: (clientId, recordingId) =>
    fetchAPI(`${one(clientId, recordingId)}/clip-suggestions`, { method: "POST", body: "{}" }),
  suggestionStatus: (clientId, recordingId) => fetchAPI(`${one(clientId, recordingId)}/clip-suggestions`),
  listClips: (clientId, recordingId, statuses) => {
    const params = new URLSearchParams();
    for (const s of statuses ?? []) params.append("status", s);
    const qs = params.toString();
    return fetchAPI(`${one(clientId, recordingId)}/clips${qs ? `?${qs}` : ""}`);
  },
  getClip: (clientId, recordingId, clipId) =>
    fetchAPI(`${one(clientId, recordingId)}/clips/${encodeURIComponent(clipId)}`),
};

/**
 * Pause cleanup bounds in seconds. Mirrors `backend/app/services/clipping_limits.py`
 * (`PAUSE_THRESHOLD_*`); both sides are checked against
 * `shared/fixtures/clipping/pause_cleanup_cases.json`.
 */
export const PAUSE_THRESHOLD_DEFAULT = 0.6;
export const PAUSE_THRESHOLD_MIN = 0.2;
export const PAUSE_THRESHOLD_MAX = 3.0;
/** Slider step; mirrors `PAUSE_THRESHOLD_STEP_SECONDS` (the server accepts any value in bounds). */
export const PAUSE_THRESHOLD_STEP = 0.1;

/** Pause cleanup calls (Story 31.6). Refusals are `APIError`s with a plain message. */
export interface PauseCleanupApi {
  /** Turn cleanup on, or change the pause length; returns the updated clip. */
  enablePauseCleanup(clientId: string, recordingId: string, clipId: string, thresholdSeconds: number): Promise<Clip>;
  /** Turn cleanup off; the clip returns to its continuous range. */
  disablePauseCleanup(clientId: string, recordingId: string, clipId: string): Promise<Clip>;
}

const cleanupPath = (clientId: string, recordingId: string, clipId: string) =>
  `${one(clientId, recordingId)}/clips/${encodeURIComponent(clipId)}/pause-cleanup`;

export const pauseCleanupApi: PauseCleanupApi = {
  enablePauseCleanup: (clientId, recordingId, clipId, thresholdSeconds) =>
    fetchAPI(cleanupPath(clientId, recordingId, clipId), {
      method: "PUT",
      body: JSON.stringify({ threshold_seconds: thresholdSeconds }),
    }),
  disablePauseCleanup: (clientId, recordingId, clipId) =>
    fetchAPI(cleanupPath(clientId, recordingId, clipId), { method: "DELETE" }),
};

/** A run is active and the status should be polled. */
export function isSuggestionRunning(status: SuggestionStatus | null): boolean {
  return status?.job_status === "pending" || status?.job_status === "in_progress";
}

/** One short, bounded line for the live status region (never a spinner). */
export function suggestionLine(status: SuggestionStatus | null): string {
  if (!status) return "Checking clip suggestions.";
  if (!status.transcript_available) return "Clip suggestions need a transcript first.";
  if (!status.suggestions_available && !isSuggestionRunning(status) && status.job_status !== "complete") {
    return "Clip suggestions are not available right now.";
  }
  switch (status.job_status) {
    case "pending":
      return "Finding clips: starting.";
    case "in_progress":
      return status.windows_total > 1
        ? `Finding clips: ${status.windows_done} of ${status.windows_total} parts read.`
        : "Finding clips.";
    case "complete":
      if (status.suggested_count === 0) return "No suggested clips left to review.";
      return status.suggested_count === 1
        ? "1 suggested clip to review."
        : `${status.suggested_count} suggested clips to review.`;
    case "failed":
      return "Finding clips stopped.";
    default:
      return "Ready to find clips in this recording.";
  }
}
