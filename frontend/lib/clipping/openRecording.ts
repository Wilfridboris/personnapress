/**
 * Open a local recording for a Client (Epic 31, Story 31.2).
 *
 * Steps: fingerprint the file (sampled bytes, main thread, cheap), probe it in
 * the worker, decide per file whether it can be opened, match the
 * fingerprint against this Client's recordings, create a row from metadata
 * only when there is no match, then extract the audio in the worker and
 * upload the parts. A recording whose audio is already prepared, or that is
 * already transcribed, is reopened without extracting again. The video itself never leaves the browser.
 *
 * Cancel (the signal) stops the worker step or the upload at once; an upload
 * already started is then abandoned on the server so nothing stays
 * "uploading".
 */

import { APIError } from "@/lib/api";
import { AUDIO_PART_MAX_SECONDS, type ExtractedAudio } from "./audioExtract";
import { uploadAudioParts, type PutBlob } from "./audioUpload";
import { ClippingError, abortedError, throwIfAborted, toClippingError } from "./engine";
import { computeFileFingerprint } from "./fingerprint";
import { decideRecordingOpen } from "./openDecision";
import type { ProbeResult } from "./probe";
import type { RecordingsApi, SourceRecording } from "./recordingsApi";
import type { MediaWorkerOp, MediaWorkerOperations } from "./worker/protocol";

/** The slice of the worker client used here (see `client.ts`). */
export interface MediaRunner {
  run<K extends MediaWorkerOp>(
    op: K,
    params: MediaWorkerOperations[K]["params"],
    options?: { signal?: AbortSignal; onProgress?: (fraction: number) => void },
  ): Promise<MediaWorkerOperations[K]["result"]>;
}

export type OpenStage =
  | { stage: "fingerprinting" }
  | { stage: "probing" }
  | { stage: "matching" }
  | { stage: "extracting"; fraction: number }
  | { stage: "uploading"; fraction: number }
  | { stage: "done" };

export interface OpenRecordingResult {
  recording: SourceRecording;
  probe: ProbeResult;
  /** True when an existing recording for this file was found. */
  reopened: boolean;
  /** Plain note when a recording with this file name exists but the content differs. */
  notice: string | null;
  /** Story 31.11: the server's warning that this recording needs more transcription than is left this month. */
  usageNotice?: string | null;
}

export interface OpenRecordingOptions {
  file: File;
  clientId: string;
  worker: MediaRunner;
  api: RecordingsApi;
  signal?: AbortSignal;
  onStage?: (stage: OpenStage) => void;
  fingerprint?: (file: Blob) => Promise<string>;
  put?: PutBlob;
}

/**
 * Statuses whose sound is already on the server (or already transcribed): the
 * file reopens as it is, and the server refuses a second upload.
 */
const SOUND_PREPARED: ReadonlySet<SourceRecording["status"]> = new Set([
  "audio_ready",
  "transcribing",
  "transcribed",
  "transcription_failed",
]);

/** The server keeps names up to 255 characters; keep the extension when shortening. */
export function recordingFileName(name: string): string {
  const clean = name.trim() || "recording";
  if (clean.length <= 255) return clean;
  const dot = clean.lastIndexOf(".");
  const ext = dot > 0 && clean.length - dot <= 10 ? clean.slice(dot) : "";
  return clean.slice(0, 255 - ext.length) + ext;
}

/** Plain-language message for any failure of the open flow. */
export function openErrorMessage(error: unknown): string {
  if (error instanceof APIError) return error.message;
  return toClippingError(error).message;
}

export async function openRecording(options: OpenRecordingOptions): Promise<OpenRecordingResult> {
  const { file, clientId, worker, api, signal, onStage } = options;
  const fingerprintOf = options.fingerprint ?? ((f: Blob) => computeFileFingerprint(f));

  onStage?.({ stage: "fingerprinting" });
  const [fingerprint, limits] = await Promise.all([fingerprintOf(file), api.getLimits(clientId)]);
  throwIfAborted(signal);

  onStage?.({ stage: "probing" });
  const probe = await worker.run("probe", { file }, { signal });
  const decision = decideRecordingOpen(probe, {
    maxRecordingSeconds: limits.max_recording_seconds,
    maxAudioPartBytes: limits.max_audio_part_bytes,
  });
  const fileName = recordingFileName(file.name);
  let early: Awaited<ReturnType<RecordingsApi["match"]>> | null = null;
  if (!decision.ok) {
    // Story 31.11: the plan's maximum applies to new recordings only; one that
    // was accepted before a plan change still reopens.
    if (decision.code !== "too_long") throw new ClippingError(decision.code, decision.message);
    throwIfAborted(signal);
    onStage?.({ stage: "matching" });
    early = await api.match(clientId, fingerprint, fileName);
    if (!early.recording) throw new ClippingError(decision.code, decision.message);
  }
  throwIfAborted(signal);

  onStage?.({ stage: "matching" });
  const match = early ?? (await api.match(clientId, fingerprint, fileName));
  let recording = match.recording;
  const reopened = recording !== null;
  let notice: string | null = null;
  if (!recording) {
    if (match.same_name.length > 0) {
      notice = `A recording named ${fileName} was opened before, but this file is different, so it is opened as a new recording.`;
    }
    recording = await api.create(clientId, {
      file_name: fileName,
      byte_size: file.size,
      duration_seconds: probe.duration,
      width: probe.width,
      height: probe.height,
      frame_rate: probe.frameRate,
      container: probe.container,
      video_codec: probe.videoCodec,
      audio_codec: probe.audioCodec,
      has_audio: probe.hasAudio,
      fingerprint,
    });
  }
  const usageNotice = recording.usage_notice ?? null;
  if (SOUND_PREPARED.has(recording.status)) {
    onStage?.({ stage: "done" });
    return { recording, probe, reopened, notice, usageNotice };
  }

  const recordingId = recording.id;
  let uploadStarted = false;
  try {
    throwIfAborted(signal);
    onStage?.({ stage: "extracting", fraction: 0 });
    const audio: ExtractedAudio = await worker.run(
      "extract-audio",
      {
        file,
        duration: probe.duration,
        maxPartBytes: limits.max_audio_part_bytes,
        maxPartSeconds: Math.min(AUDIO_PART_MAX_SECONDS, limits.max_audio_part_seconds),
      },
      { signal, onProgress: (fraction) => onStage?.({ stage: "extracting", fraction }) },
    );
    throwIfAborted(signal);

    onStage?.({ stage: "uploading", fraction: 0 });
    uploadStarted = true;
    const ready = await uploadAudioParts({
      api,
      clientId,
      recordingId,
      audio,
      put: options.put,
      signal,
      onProgress: (fraction) => onStage?.({ stage: "uploading", fraction }),
    });
    onStage?.({ stage: "done" });
    return { recording: ready, probe, reopened, notice, usageNotice };
  } catch (error) {
    const cancelled = signal?.aborted || (error instanceof ClippingError && error.code === "aborted");
    if (cancelled || !uploadStarted) {
      // Never leave the row in progress after a cancel or a failed
      // extraction (a failed row restarts when the file is selected again).
      await api.abandonAudio(clientId, recordingId).catch(() => undefined);
      if (cancelled) throw abortedError();
      throw error;
    }
    // A failed upload keeps its confirmed parts so selecting the file again
    // resumes; the cleanup sweep fails it if it is never resumed.
    // A plain refusal from the server keeps its own message.
    if (error instanceof APIError) throw new ClippingError("upload_failed", error.message);
    if (!(error instanceof ClippingError)) throw new ClippingError("upload_failed");
    throw error;
  }
}
