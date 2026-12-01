/**
 * Upload extracted audio parts straight to private storage (Epic 31, Story 31.2).
 *
 * Flow: declare the part plan (`upload-targets`) and receive signed URLs for
 * the parts not yet confirmed, `PUT` each part to its URL, confirm it, then
 * mark the audio ready. The server chooses every storage path.
 *
 * Resumable per part: a retry (or a return visit with the same file)
 * declares the same plan, and confirmed parts get no new target. A failed
 * `PUT` or confirm is retried with backoff; an expired signed URL is replaced
 * by asking for targets again. Cancel aborts the request in flight at once.
 */

import { APIError } from "@/lib/api";
import { ClippingError, abortedError, throwIfAborted } from "./engine";
import type { ExtractedAudio } from "./audioExtract";
import type { RecordingsApi, SourceRecording, UploadTarget } from "./recordingsApi";

export interface PutOptions {
  signal?: AbortSignal;
  /** Bytes sent so far for this request. */
  onProgress?: (loaded: number) => void;
}

/** Sends one part; resolves on 2xx, otherwise rejects with `HttpStatusError`. */
export type PutBlob = (url: string, blob: Blob, contentType: string, options: PutOptions) => Promise<void>;

export class HttpStatusError extends Error {
  constructor(readonly status: number) {
    super(`HTTP ${status}`);
    this.name = "HttpStatusError";
  }
}

/** One part is at most 20 MB: 15 minutes covers about 180 kbit/s uplinks. */
export const PUT_TIMEOUT_MS = 15 * 60 * 1000;

/** XMLHttpRequest PUT with upload progress (fetch has no upload progress). */
export const xhrPutBlob: PutBlob = (url, blob, contentType, { signal, onProgress }) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortedError());
      return;
    }
    const xhr = new XMLHttpRequest();
    const onAbort = () => xhr.abort();
    signal?.addEventListener("abort", onAbort, { once: true });
    const done = () => signal?.removeEventListener("abort", onAbort);
    xhr.open("PUT", url);
    // A stalled connection fails (and is retried) instead of hanging forever.
    xhr.timeout = PUT_TIMEOUT_MS;
    xhr.setRequestHeader("Content-Type", contentType);
    xhr.setRequestHeader("x-upsert", "true");
    xhr.upload.onprogress = (event) => onProgress?.(event.loaded);
    xhr.onload = () => {
      done();
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new HttpStatusError(xhr.status));
    };
    xhr.onerror = () => {
      done();
      reject(new HttpStatusError(0));
    };
    xhr.ontimeout = () => {
      done();
      reject(new HttpStatusError(0));
    };
    xhr.onabort = () => {
      done();
      reject(abortedError());
    };
    xhr.send(blob);
  });

export interface UploadAudioOptions {
  api: RecordingsApi;
  clientId: string;
  recordingId: string;
  audio: ExtractedAudio;
  put?: PutBlob;
  signal?: AbortSignal;
  /** Fraction 0 to 1 of the bytes this run has to send. */
  onProgress?: (fraction: number) => void;
  /** Attempts per part (PUT plus confirm). */
  maxAttempts?: number;
  /** Delay before retry n (1-based), in ms. */
  backoffMs?: (attempt: number) => number;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
}

const defaultSleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(abortedError());
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortedError());
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });

/** Signed URL statuses that mean "ask for a fresh URL" rather than "retry". */
const EXPIRED_URL_STATUSES = new Set([400, 401, 403]);

export function planFromAudio(audio: ExtractedAudio) {
  return {
    format: audio.format,
    sample_rate: audio.sampleRate,
    parts: audio.parts.map((p) => ({
      index: p.index,
      start_seconds: p.startSeconds,
      duration_seconds: p.durationSeconds,
      byte_size: p.byteSize,
    })),
  };
}

/** Upload every unconfirmed part and mark the audio ready. */
export async function uploadAudioParts(options: UploadAudioOptions): Promise<SourceRecording> {
  const {
    api,
    clientId,
    recordingId,
    audio,
    signal,
    onProgress,
    put = xhrPutBlob,
    maxAttempts = 4,
    backoffMs = (n) => Math.min(8000, 500 * 2 ** (n - 1)),
    sleep = defaultSleep,
  } = options;
  const plan = planFromAudio(audio);
  const byIndex = new Map(audio.parts.map((p) => [p.index, p]));

  throwIfAborted(signal);
  let { targets } = await api.issueUploadTargets(clientId, recordingId, plan);
  const done = new Set<number>();
  const totalBytes = targets.reduce((sum, t) => sum + (byIndex.get(t.index)?.byteSize ?? 0), 0);
  let sentBytes = 0;
  const report = (extra: number) => {
    if (totalBytes > 0) onProgress?.(Math.min(1, (sentBytes + extra) / totalBytes));
  };
  report(0);

  // Work from the latest targets: a refresh can add parts (for example after
  // the server failed a stale upload and dropped confirmations).
  for (;;) {
    const next = targets.find((t) => !done.has(t.index));
    if (!next) break;
    const index = next.index;
    const part = byIndex.get(index);
    if (!part) throw new ClippingError("upload_failed");
    let attempt = 0;
    for (;;) {
      throwIfAborted(signal);
      attempt += 1;
      const target: UploadTarget | undefined = targets.find((t) => t.index === index);
      if (!target) break; // Confirmed meanwhile.
      try {
        await put(target.upload_url, part.blob, target.content_type, {
          signal,
          onProgress: (loaded) => report(Math.min(loaded, part.byteSize)),
        });
        await api.confirmPart(clientId, recordingId, index);
        break;
      } catch (error) {
        if (signal?.aborted) throw abortedError();
        if (error instanceof ClippingError && error.code === "aborted") throw error;
        if (attempt >= maxAttempts) throw new ClippingError("upload_failed");
        // A server-side refusal of the plan itself cannot succeed on retry.
        if (error instanceof APIError && error.status === 422 && error.code !== "AUDIO_PART_INVALID") {
          throw new ClippingError("upload_failed", error.message);
        }
        await sleep(backoffMs(attempt), signal);
        const expired = error instanceof HttpStatusError && EXPIRED_URL_STATUSES.has(error.status);
        if (expired || error instanceof APIError) {
          ({ targets } = await api.issueUploadTargets(clientId, recordingId, plan));
        }
      }
    }
    done.add(index);
    sentBytes = Math.min(totalBytes, sentBytes + part.byteSize);
    report(0);
  }
  throwIfAborted(signal);
  return api.completeAudio(clientId, recordingId);
}
