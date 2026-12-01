/**
 * Local export orchestration (Epic 31, Story 31.9).
 *
 * preparing -> exporting (worker `export-clip`) -> checking (worker `probe`
 * of the result) -> uploading (start, then the resumable upload on the MAIN
 * thread: the media worker refuses cross-origin requests) -> confirming.
 *
 * Once the server has an export id, any failure calls `fail` with a plain
 * reason and a cancel calls `cancel`; aborting the signal also stops the
 * worker op and the upload. The finished MP4 stays in memory as a Blob (the
 * caller offers it for download).
 */

import { APIError } from "@/lib/api";
import { uploadVideoResumable, VideoUploadError } from "@/lib/videoUpload";
import type { MediaWorkerOperations } from "../worker/protocol";
import type { Clip } from "../clipsApi";
import { ClippingError } from "../engine";
import type { ExportClipResult } from "./exportClip";
import type { ClipQuality } from "../outputSpec";
import { parseClipCrop } from "../reframe/cropPath";
import { parseClipCaptions } from "../captions/model";
import type { TranscriptSegment, TranscriptWord } from "../transcriptionApi";
import type { ClipExportApi, ClipExportFailCode, ClipExportFit, ClipExportState } from "./exportApi";

/** The slice of the media worker client the export uses (structural: `client.ts` is only loaded lazily). */
export interface ExportWorker {
  run<K extends "export-clip" | "probe">(
    op: K,
    params: MediaWorkerOperations[K]["params"],
    options?: { signal?: AbortSignal; onProgress?: (fraction: number) => void },
  ): Promise<MediaWorkerOperations[K]["result"]>;
}

export type ExportPhase = "preparing" | "exporting" | "checking" | "uploading" | "confirming";

export const PHASE_LABELS: Record<ExportPhase, string> = {
  preparing: "Preparing",
  exporting: "Exporting",
  checking: "Checking",
  uploading: "Uploading",
  confirming: "Confirming",
};

export interface RunClipExportOptions {
  clientId: string;
  recordingId: string;
  clip: Clip;
  file: Blob;
  quality: ClipQuality;
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  worker: ExportWorker;
  api: ClipExportApi;
  upload?: typeof uploadVideoResumable;
  signal: AbortSignal;
  /** Wait between confirm attempts after a temporary storage error (tests pass a fake). */
  wait?: (ms: number) => Promise<void>;
  /** Phase and fraction (0 to 1) of that phase. */
  onProgress?: (phase: ExportPhase, fraction: number) => void;
}

export interface RunClipExportResult {
  clip: Clip;
  fits: ClipExportFit[];
  render: ExportClipResult;
}

export class ClipExportRunError extends Error {
  constructor(
    message: string,
    readonly code: ClipExportFailCode,
    readonly cancelled = false,
  ) {
    super(message);
    this.name = "ClipExportRunError";
  }
}

const CHECK_FAILED = "The exported file could not be read back. Export the clip again.";
const CONFIRM_LATER = "The video was uploaded, but we could not check it yet. Try again in a few minutes.";
/** Confirm attempts after a temporary (503) storage error; the server keeps the export in flight meanwhile. */
export const CONFIRM_ATTEMPTS = 3;

/** A confirm that failed only because storage was briefly unavailable: never reported as a failure. */
class ConfirmPending extends Error {}
const GENERIC = "The export did not finish. Try again.";

/** Words and segments overlapping the clip trim (all the caption layout needs). */
export function transcriptInClip(
  clip: Pick<Clip, "start_seconds" | "end_seconds">,
  words: readonly TranscriptWord[],
  segments: readonly TranscriptSegment[],
): { words: TranscriptWord[]; segments: TranscriptSegment[] } {
  const inside = (s: number, e: number) => e > clip.start_seconds && s < clip.end_seconds;
  return {
    words: words.filter((w) => inside(w.start, w.end)),
    segments: segments.filter((s) => inside(s.start, s.end)),
  };
}

function failCode(err: unknown): ClipExportFailCode {
  if (err instanceof ClipExportRunError) return err.code;
  if (err instanceof VideoUploadError) return err.cancelled ? "aborted" : "upload_failed";
  if (err instanceof ClippingError) {
    if (err.code === "encoder_lost" || err.code === "out_of_memory" || err.code === "cannot_encode" || err.code === "aborted") {
      return err.code;
    }
    return "unknown";
  }
  return "unknown";
}

function plainMessage(err: unknown): string {
  if (err instanceof ClipExportRunError || err instanceof VideoUploadError || err instanceof ClippingError) return err.message;
  if (err instanceof APIError) return err.message || GENERIC;
  return GENERIC;
}

function isCancel(err: unknown, signal: AbortSignal): boolean {
  if (signal.aborted) return true;
  if (err instanceof VideoUploadError) return err.cancelled;
  if (err instanceof ClippingError) return err.code === "aborted";
  return false;
}

export async function runClipExport(options: RunClipExportOptions): Promise<RunClipExportResult> {
  const { clientId, recordingId, clip, file, quality, worker, api, signal } = options;
  const upload = options.upload ?? uploadVideoResumable;
  const wait = options.wait ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  // Snapshot of what is rendered, taken before the render starts.
  const renderedEdit = {
    start_seconds: clip.start_seconds,
    end_seconds: clip.end_seconds,
    keep_segments: clip.keep_segments,
    crop: clip.crop,
    captions: clip.captions,
  };
  const report = (phase: ExportPhase, fraction: number) => options.onProgress?.(phase, Math.max(0, Math.min(1, fraction)));
  let exportId: string | null = null;

  try {
    report("preparing", 0);
    if (signal.aborted) throw new ClipExportRunError("Export cancelled.", "aborted", true);
    const transcript = transcriptInClip(clip, options.words, options.segments);
    const captions = parseClipCaptions(clip.captions);

    report("exporting", 0);
    const render = await worker.run(
      "export-clip",
      {
        file,
        clip: { start_seconds: clip.start_seconds, end_seconds: clip.end_seconds, keep_segments: clip.keep_segments },
        crop: parseClipCrop(clip.crop),
        quality,
        captions,
        words: captions?.enabled ? transcript.words : [],
        segments: captions?.enabled ? transcript.segments : [],
      },
      { signal, onProgress: (f) => report("exporting", f) },
    );

    report("checking", 0);
    let probed;
    try {
      probed = await worker.run("probe", { file: render.blob }, { signal });
    } catch (err) {
      if (isCancel(err, signal)) throw err;
      throw new ClipExportRunError(CHECK_FAILED, "check_failed");
    }
    if (probed.container !== "mp4" || !(probed.duration > 0) || probed.width !== render.width || probed.height !== render.height) {
      throw new ClipExportRunError(CHECK_FAILED, "check_failed");
    }
    report("checking", 1);

    report("uploading", 0);
    const started = await api.start(clientId, recordingId, clip.id, {
      target: "local",
      quality,
      rendered_edit: renderedEdit,
      byte_size: render.byteSize,
      encoder: render.encoder,
      duration_seconds: render.durationSeconds,
      width: render.width,
      height: render.height,
      frames: render.frames,
      elapsed_seconds: render.elapsedSeconds,
      realtime_factor: render.realtimeFactor,
    });
    exportId = started.export_id;
    if (signal.aborted) throw new ClipExportRunError("Export cancelled.", "aborted", true);
    await upload(render.blob, started.upload, {
      signal,
      onProgress: (p) => report("uploading", p.total > 0 ? p.sent / p.total : 0),
    });

    report("confirming", 0);
    let confirmed: ClipExportState | null = null;
    for (let attempt = 1; confirmed === null; attempt += 1) {
      try {
        confirmed = await api.confirm(clientId, recordingId, clip.id, exportId);
      } catch (err) {
        const temporary = err instanceof APIError && err.status === 503;
        if (!temporary || signal.aborted) throw err;
        if (attempt >= CONFIRM_ATTEMPTS) throw new ConfirmPending(CONFIRM_LATER);
        await wait(2000 * attempt);
      }
    }
    report("confirming", 1);
    return { clip: confirmed.clip, fits: confirmed.fits, render };
  } catch (err) {
    if (err instanceof ConfirmPending) {
      // The upload is stored and the export stays in flight; the sweep fails it if never confirmed.
      throw new ClipExportRunError(err.message, "check_failed");
    }
    const cancelled = isCancel(err, signal);
    if (exportId) {
      const id = exportId;
      try {
        if (cancelled) await api.cancel(clientId, recordingId, clip.id, id);
        else await api.fail(clientId, recordingId, clip.id, id, failCode(err), plainMessage(err));
      } catch {
        // The hourly sweep fails an export left in flight.
      }
    }
    if (cancelled) throw new ClipExportRunError("Export cancelled.", "aborted", true);
    throw new ClipExportRunError(plainMessage(err), failCode(err));
  }
}
