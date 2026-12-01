/**
 * Resumable video upload straight to Supabase Storage (Story 29.2).
 *
 * A small TUS 1.0.0 client with no dependency: create the upload, send
 * fixed-size chunks with PATCH, and after a network error or a 5xx ask the
 * server for its offset (HEAD) and continue from there. The signed token the
 * API issued for ONE object path goes in `x-signature`; the browser never
 * chooses the path. Video bytes never pass through the PersonnaPress API.
 */

import type { VideoUploadTicket } from "@/lib/types";

export const UPLOAD_MAX_ATTEMPTS = 5;

export class VideoUploadError extends Error {
  constructor(message: string, public readonly cancelled = false) {
    super(message);
    this.name = "VideoUploadError";
  }
}

export interface UploadProgress {
  sent: number;
  total: number;
  /** 1-based retry attempt while resuming after a dropped connection, else 0. */
  retry: number;
}

interface UploadOptions {
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
  /** Injected in tests. */
  fetchImpl?: typeof fetch;
  wait?: (ms: number) => Promise<void>;
}

function base64(value: string): string {
  const bytes = new TextEncoder().encode(value);
  let binary = "";
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary);
}

export function tusMetadata(ticket: VideoUploadTicket): string {
  const pairs: Record<string, string> = {
    bucketName: ticket.bucket,
    objectName: ticket.object_name,
    contentType: ticket.content_type,
    cacheControl: "3600",
  };
  return Object.entries(pairs)
    .map(([k, v]) => `${k} ${base64(v)}`)
    .join(",");
}

function baseHeaders(ticket: VideoUploadTicket): Record<string, string> {
  const headers: Record<string, string> = {
    "Tus-Resumable": "1.0.0",
    "x-signature": ticket.token,
  };
  if (ticket.api_key) headers.apikey = ticket.api_key;
  return headers;
}

const CANCELLED = "Upload cancelled.";
const FAILED = "The upload stopped and could not continue. Check your connection and try again.";

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

const EXPIRED = "The upload link expired. Upload the video again.";

function backoff(retry: number): number {
  return Math.min(1000 * 2 ** (retry - 1), 8000);
}

/** A wait that ends early (rejecting) when the upload is cancelled. */
function abortable(wait: (ms: number) => Promise<void>, ms: number, signal?: AbortSignal): Promise<void> {
  if (!signal) return wait(ms);
  if (signal.aborted) return Promise.reject(new VideoUploadError(CANCELLED, true));
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(new VideoUploadError(CANCELLED, true));
    signal.addEventListener("abort", onAbort, { once: true });
    wait(ms).then(
      () => {
        signal.removeEventListener("abort", onAbort);
        resolve();
      },
      (err) => {
        signal.removeEventListener("abort", onAbort);
        reject(err);
      },
    );
  });
}

function transient(status: number): boolean {
  return status >= 500 || status === 409 || status === 429;
}

function readOffset(res: Response): number | null {
  const raw = res.headers.get("Upload-Offset");
  if (raw === null || raw.trim() === "") return null;
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 ? value : null;
}

/** Upload `file` with the ticket; resolves when Storage holds the whole file. */
export async function uploadVideoResumable(
  file: Blob,
  ticket: VideoUploadTicket,
  { signal, onProgress, fetchImpl = fetch, wait = (ms) => new Promise((r) => setTimeout(r, ms)) }: UploadOptions = {},
): Promise<void> {
  const total = file.size;
  const chunk = ticket.chunk_size;
  if (!(chunk > 0)) throw new VideoUploadError("Storage did not accept the upload. Try again in a moment.");
  const headers = baseHeaders(ticket);
  let uploadUrl: string | null = null;

  const guard = () => {
    if (signal?.aborted) throw new VideoUploadError(CANCELLED, true);
  };

  try {
    // Create the upload, retrying a dropped connection or a transient status.
    let retry = 0;
    while (uploadUrl === null) {
      guard();
      let create: Response | null = null;
      try {
        create = await fetchImpl(ticket.endpoint, {
          method: "POST",
          headers: { ...headers, "Upload-Length": String(total), "Upload-Metadata": tusMetadata(ticket) },
          signal,
        });
      } catch (err) {
        if (isAbort(err) || signal?.aborted) throw new VideoUploadError(CANCELLED, true);
      }
      if (create) {
        const location = create.headers.get("Location");
        if (create.status === 201 && location) {
          uploadUrl = new URL(location, ticket.endpoint).toString();
          break;
        }
        if (create.status === 413) {
          throw new VideoUploadError("This video is larger than storage accepts. Choose a smaller file.");
        }
        if (create.status === 401 || create.status === 403) throw new VideoUploadError(EXPIRED);
        if (!transient(create.status)) {
          throw new VideoUploadError("Storage did not accept the upload. Try again in a moment.");
        }
      }
      retry += 1;
      if (retry >= UPLOAD_MAX_ATTEMPTS) throw new VideoUploadError(FAILED);
      onProgress?.({ sent: 0, total, retry });
      await abortable(wait, backoff(retry), signal);
    }

    let offset = 0;
    retry = 0;
    onProgress?.({ sent: 0, total, retry: 0 });
    while (offset < total) {
      guard();
      try {
        const res = await fetchImpl(uploadUrl, {
          method: "PATCH",
          headers: {
            ...headers,
            "Upload-Offset": String(offset),
            "Content-Type": "application/offset+octet-stream",
          },
          body: file.slice(offset, Math.min(offset + chunk, total)),
          signal,
        });
        if (res.status === 204) {
          // Trust the server's offset (even if it did not move); the next
          // PATCH resends from there.
          offset = readOffset(res) ?? Math.min(offset + chunk, total);
          retry = 0;
          onProgress?.({ sent: offset, total, retry: 0 });
          continue;
        }
        if (res.status === 401 || res.status === 403) throw new VideoUploadError(EXPIRED);
        if (!transient(res.status)) {
          throw new VideoUploadError("Storage refused part of the upload. Upload the video again.");
        }
      } catch (err) {
        if (err instanceof VideoUploadError) throw err;
        if (isAbort(err) || signal?.aborted) throw new VideoUploadError(CANCELLED, true);
      }
      // A dropped connection, a 5xx, a 409 offset mismatch, or a 429: resume.
      retry += 1;
      if (retry >= UPLOAD_MAX_ATTEMPTS) throw new VideoUploadError(FAILED);
      onProgress?.({ sent: offset, total, retry });
      await abortable(wait, backoff(retry), signal);
      try {
        const head = await fetchImpl(uploadUrl, { method: "HEAD", headers, signal });
        // Epic 29 retro FN-9: a 404 or 410 means the upload link expired or
        // the upload is gone; resuming cannot work, so say so plainly.
        if (head.status === 404 || head.status === 410) throw new VideoUploadError(EXPIRED);
        const serverOffset = head.ok ? readOffset(head) : null;
        if (serverOffset !== null) offset = serverOffset;
      } catch (err) {
        if (err instanceof VideoUploadError) throw err;
        if (isAbort(err) || signal?.aborted) throw new VideoUploadError(CANCELLED, true);
      }
    }
  } catch (err) {
    if (err instanceof VideoUploadError && err.cancelled && uploadUrl) {
      // TUS termination: ask Storage to drop the partial upload (best effort).
      fetchImpl(uploadUrl, { method: "DELETE", headers }).catch(() => undefined);
    }
    throw err;
  }
}

/** Read duration and size in the browser for instant feedback; null when the browser cannot decode it. */
export function readVideoFacts(file: File): Promise<{ duration: number; width: number; height: number } | null> {
  if (typeof document === "undefined" || typeof URL.createObjectURL !== "function") return Promise.resolve(null);
  return new Promise((resolve) => {
    const video = document.createElement("video");
    const url = URL.createObjectURL(file);
    let done = false;
    const finish = (value: { duration: number; width: number; height: number } | null) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      video.removeAttribute("src");
      URL.revokeObjectURL(url);
      resolve(value);
    };
    const timer = setTimeout(() => finish(null), 5000);
    video.preload = "metadata";
    video.muted = true;
    video.onloadedmetadata = () => {
      const { duration, videoWidth, videoHeight } = video;
      finish(Number.isFinite(duration) && duration > 0 ? { duration, width: videoWidth, height: videoHeight } : null);
    };
    video.onerror = () => finish(null);
    video.src = url;
  });
}
