/**
 * Typed calls to the source recordings API (Epic 31, Story 31.2).
 * Routes live under `/clients/{clientId}/recordings` (backend
 * `app/routers/recordings.py`). Injected as `RecordingsApi` so the
 * orchestrator and component are tested without a network.
 */

import { fetchAPI } from "@/lib/api";
import type { AudioFormatId } from "./audioExtract";
import type { ContainerName } from "./engine";

export type SourceRecordingStatus =
  | "created"
  | "audio_uploading"
  | "audio_ready"
  | "audio_expired"
  | "failed"
  // Story 31.3 transcription states.
  | "transcribing"
  | "transcribed"
  | "transcription_failed";

/** Story 31.12: clip counts on the list response (discarded clips not counted). */
export interface RecordingClipCounts {
  suggested: number;
  accepted: number;
  exported: number;
  in_campaign: number;
}

/** s28: a Campaign a recording's clips are in, with its server-derived title. */
export interface RecordingCampaignLink {
  id: string;
  title: string;
}

export interface SourceRecordingPart {
  index: number;
  start_seconds: number;
  duration_seconds: number;
  byte_size: number;
  confirmed: boolean;
}

export interface SourceRecording {
  id: string;
  client_id: string;
  file_name: string;
  byte_size: number;
  duration_seconds: number;
  width: number;
  height: number;
  frame_rate: number | null;
  container: string;
  video_codec: string | null;
  audio_codec: string | null;
  has_audio: boolean;
  fingerprint: string;
  status: SourceRecordingStatus;
  failure_reason: string | null;
  audio_format: AudioFormatId | null;
  audio_sample_rate: number | null;
  audio_part_count: number | null;
  audio_parts: SourceRecordingPart[];
  audio_ready_at: string | null;
  audio_deleted_at: string | null;
  created_at: string;
  updated_at: string;
  /** Story 31.11: on create only, a warning that the recording needs more transcription than is left. */
  usage_notice?: string | null;
  /** Story 31.12: on the list response only. */
  clip_counts?: RecordingClipCounts | null;
  /** s28: on the list response only, the Campaigns this recording's clips are in (newest first, at most 3). */
  campaigns?: RecordingCampaignLink[] | null;
  /** s28: on the list response only, how many Campaigns in all ("and 2 more" when above `campaigns.length`). */
  campaign_count?: number | null;
}

export interface RecordingLimitsResponse {
  max_recording_seconds: number;
  max_audio_part_bytes: number;
  max_audio_parts: number;
  max_audio_part_seconds: number;
  sample_rate: number;
}

export interface RecordingCreatePayload {
  file_name: string;
  byte_size: number;
  duration_seconds: number;
  width: number;
  height: number;
  frame_rate: number | null;
  container: ContainerName;
  video_codec: string | null;
  audio_codec: string | null;
  has_audio: boolean;
  fingerprint: string;
}

export interface RecordingMatch {
  recording: SourceRecording | null;
  same_name: SourceRecording[];
}

export interface AudioUploadPlanPayload {
  format: AudioFormatId;
  sample_rate: number;
  parts: Array<{ index: number; start_seconds: number; duration_seconds: number; byte_size: number }>;
}

export interface UploadTarget {
  index: number;
  upload_url: string;
  content_type: string;
}

export interface UploadTargetsResponse {
  recording: SourceRecording;
  targets: UploadTarget[];
}

export interface RecordingsApi {
  getLimits(clientId: string): Promise<RecordingLimitsResponse>;
  list(clientId: string): Promise<{ items: SourceRecording[] }>;
  match(clientId: string, fingerprint: string, fileName: string): Promise<RecordingMatch>;
  create(clientId: string, payload: RecordingCreatePayload): Promise<SourceRecording>;
  get(clientId: string, recordingId: string): Promise<SourceRecording>;
  issueUploadTargets(
    clientId: string,
    recordingId: string,
    plan: AudioUploadPlanPayload,
  ): Promise<UploadTargetsResponse>;
  confirmPart(clientId: string, recordingId: string, index: number): Promise<SourceRecording>;
  completeAudio(clientId: string, recordingId: string): Promise<SourceRecording>;
  abandonAudio(clientId: string, recordingId: string): Promise<SourceRecording>;
  remove(clientId: string, recordingId: string): Promise<void>;
}

const base = (clientId: string) => `/clients/${encodeURIComponent(clientId)}/recordings`;
const one = (clientId: string, recordingId: string) =>
  `${base(clientId)}/${encodeURIComponent(recordingId)}`;

export const recordingsApi: RecordingsApi = {
  getLimits: (clientId) => fetchAPI(`${base(clientId)}/limits`),
  list: (clientId) => fetchAPI(base(clientId)),
  match: (clientId, fingerprint, fileName) => {
    const query = new URLSearchParams({ fingerprint, file_name: fileName });
    return fetchAPI(`${base(clientId)}/match?${query.toString()}`);
  },
  create: (clientId, payload) =>
    fetchAPI(base(clientId), { method: "POST", body: JSON.stringify(payload) }),
  get: (clientId, recordingId) => fetchAPI(one(clientId, recordingId)),
  issueUploadTargets: (clientId, recordingId, plan) =>
    fetchAPI(`${one(clientId, recordingId)}/audio/upload-targets`, {
      method: "POST",
      body: JSON.stringify(plan),
    }),
  confirmPart: (clientId, recordingId, index) =>
    fetchAPI(`${one(clientId, recordingId)}/audio/parts/${index}/confirm`, { method: "POST" }),
  completeAudio: (clientId, recordingId) =>
    fetchAPI(`${one(clientId, recordingId)}/audio/complete`, { method: "POST" }),
  abandonAudio: (clientId, recordingId) =>
    fetchAPI(`${one(clientId, recordingId)}/audio/abandon`, { method: "POST" }),
  remove: (clientId, recordingId) => fetchAPI(one(clientId, recordingId), { method: "DELETE" }),
};
