/**
 * Clip export routes (Epic 31, Story 31.9).
 *
 * `GET  .../clips/{clipId}/export`          the clip and, once exported, its per-format fit
 * `POST .../clips/{clipId}/export`          start: returns the export id and a signed TUS upload
 * `POST .../clips/{clipId}/export/confirm`  the server verifies the stored file; returns the fit list
 * `POST .../clips/{clipId}/export/fail`     record a plain failure reason
 * `POST .../clips/{clipId}/export/cancel`   cancel the export in flight
 */
import { fetchAPI } from "@/lib/api";
import type { VideoUploadTicket } from "@/lib/types";
import type { Clip } from "../clipsApi";
import type { ClipQuality } from "../outputSpec";

export interface ClipExportFit {
  platform: string;
  post_format: string;
  label: string;
  fits: boolean;
  messages: string[];
  blocker: unknown;
}

export interface ClipExportState {
  clip: Clip;
  fits: ClipExportFit[];
}

/** The edit the browser rendered; the server fingerprints it so an edit made while rendering marks the export stale. */
export interface ClipRenderedEdit {
  start_seconds: number;
  end_seconds: number;
  keep_segments: [number, number][] | null;
  crop: Record<string, unknown> | null;
  captions: Record<string, unknown> | null;
}

export interface ClipExportStartBody {
  target: "local";
  rendered_edit?: ClipRenderedEdit;
  quality: ClipQuality;
  byte_size: number;
  encoder?: "hardware" | "software" | null;
  duration_seconds?: number | null;
  width?: number | null;
  height?: number | null;
  frames?: number | null;
  elapsed_seconds?: number | null;
  realtime_factor?: number | null;
}

export interface ClipExportStart {
  export_id: string;
  clip: Clip;
  upload: VideoUploadTicket;
}

export type ClipExportFailCode =
  | "encoder_lost"
  | "out_of_memory"
  | "cannot_encode"
  | "aborted"
  | "upload_failed"
  | "check_failed"
  | "unknown";

export interface ClipExportApi {
  get(clientId: string, recordingId: string, clipId: string): Promise<ClipExportState>;
  start(clientId: string, recordingId: string, clipId: string, body: ClipExportStartBody): Promise<ClipExportStart>;
  confirm(clientId: string, recordingId: string, clipId: string, exportId: string): Promise<ClipExportState>;
  fail(clientId: string, recordingId: string, clipId: string, exportId: string, code: ClipExportFailCode, reason: string): Promise<Clip>;
  cancel(clientId: string, recordingId: string, clipId: string, exportId: string): Promise<Clip>;
}

const exportPath = (clientId: string, recordingId: string, clipId: string, tail = "") =>
  `/clients/${encodeURIComponent(clientId)}/recordings/${encodeURIComponent(recordingId)}/clips/${encodeURIComponent(clipId)}/export${tail}`;

export const clipExportApi: ClipExportApi = {
  get: (c, r, clip) => fetchAPI(exportPath(c, r, clip)),
  start: (c, r, clip, body) => fetchAPI(exportPath(c, r, clip), { method: "POST", body: JSON.stringify(body) }),
  confirm: (c, r, clip, exportId) =>
    fetchAPI(exportPath(c, r, clip, "/confirm"), { method: "POST", body: JSON.stringify({ export_id: exportId }) }),
  fail: (c, r, clip, exportId, code, reason) =>
    fetchAPI(exportPath(c, r, clip, "/fail"), {
      method: "POST",
      body: JSON.stringify({ export_id: exportId, code, reason: reason.slice(0, 2000) }),
    }),
  cancel: (c, r, clip, exportId) =>
    fetchAPI(exportPath(c, r, clip, "/cancel"), { method: "POST", body: JSON.stringify({ export_id: exportId }) }),
};
