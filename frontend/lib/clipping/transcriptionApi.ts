/**
 * Typed calls to the recording transcription API (Epic 31, Story 31.3).
 * Routes live under `/clients/{clientId}/recordings/{recordingId}` (backend
 * `app/routers/recordings.py`). Injected as `TranscriptionApi` so components
 * are tested without a network.
 */

import { fetchAPI } from "@/lib/api";

export type TranscriptionJobStatus = "pending" | "in_progress" | "complete" | "failed";

export interface TranscriptionStatus {
  recording_id: string;
  /** Recording status: `transcribing`, `transcribed`, `transcription_failed`, `audio_ready`, ... */
  recording_status: string;
  job_id: string | null;
  job_status: TranscriptionJobStatus | null;
  parts_done: number;
  parts_total: number;
  failure_code: string | null;
  /** Plain-language reason, safe to show as is. */
  failure_message: string | null;
  transcript_available: boolean;
  word_count: number | null;
  language: string | null;
}

export interface TranscriptWord {
  /** Index in the whole transcript. */
  i: number;
  /** Source (video) seconds. */
  start: number;
  end: number;
  /** Display form with punctuation and casing. */
  text: string;
  /** Provider token without punctuation. */
  raw: string;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
  first_word: number;
}

export interface TranscriptPage {
  recording_id: string;
  provider: string;
  model: string;
  language: string | null;
  duration_seconds: number;
  word_count: number;
  offset: number;
  next_offset: number | null;
  words: TranscriptWord[];
  segments: TranscriptSegment[];
}

export interface TranscriptQuery {
  startSeconds?: number;
  endSeconds?: number;
  offset?: number;
  limit?: number;
}

export interface TranscriptionApi {
  start(clientId: string, recordingId: string, language?: string): Promise<TranscriptionStatus>;
  status(clientId: string, recordingId: string): Promise<TranscriptionStatus>;
  transcript(clientId: string, recordingId: string, query?: TranscriptQuery): Promise<TranscriptPage>;
}

const one = (clientId: string, recordingId: string) =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}`;

export const transcriptionApi: TranscriptionApi = {
  start: (clientId, recordingId, language) =>
    fetchAPI(`${one(clientId, recordingId)}/transcription`, {
      method: "POST",
      body: JSON.stringify(language ? { language } : {}),
    }),
  status: (clientId, recordingId) => fetchAPI(`${one(clientId, recordingId)}/transcription`),
  transcript: (clientId, recordingId, query = {}) => {
    const params = new URLSearchParams();
    if (query.startSeconds !== undefined) params.set("start_seconds", String(query.startSeconds));
    if (query.endSeconds !== undefined) params.set("end_seconds", String(query.endSeconds));
    if (query.offset !== undefined) params.set("offset", String(query.offset));
    if (query.limit !== undefined) params.set("limit", String(query.limit));
    const qs = params.toString();
    return fetchAPI(`${one(clientId, recordingId)}/transcript${qs ? `?${qs}` : ""}`);
  },
};

/** States in which the job is still running and the status should be polled. */
export function isTranscriptionRunning(status: TranscriptionStatus | null): boolean {
  return status?.recording_status === "transcribing";
}

/** One short, bounded line for the live status region (never a spinner). */
export function transcriptionLine(status: TranscriptionStatus | null): string {
  if (!status) return "Checking the transcription.";
  switch (status.recording_status) {
    case "transcribing":
      return status.parts_total > 0
        ? `Transcribing: ${status.parts_done} of ${status.parts_total} parts done.`
        : "Transcribing.";
    case "transcribed":
      return status.word_count !== null
        ? `Transcript ready: ${status.word_count.toLocaleString("en-US")} words.`
        : "Transcript ready.";
    case "transcription_failed":
      return "Transcription stopped.";
    case "audio_ready":
      return "The sound is ready for transcription.";
    case "audio_expired":
      return "The prepared sound was removed. Open the recording again to prepare it.";
    default:
      return "The sound for this recording is not ready yet.";
  }
}

/** `m:ss` or `h:mm:ss` for a time in seconds. */
export function formatTimestamp(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}
