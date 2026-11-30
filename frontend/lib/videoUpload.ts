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

  const guard = () => {
    if (signal?.aborted) throw new VideoUploadError(CANCELLED, true);
  };

  let create: Response;
  try {
    guard();
    create = await fetchImpl(ticket.endpoint, {
      method: "POST",
      headers: { ...headers, "Upload-Length": String(total), "Upload-Metadata": tusMetadata(ticket) },
      signal,
    });
  } catch (err) {
    if (isAbort(err) || signal?.aborted) throw new VideoUploadError(CANCELLED, true);
    throw new VideoUploadError(FAILED);
  }
  const location = create.headers.get("Location");
  if (create.status !== 201 || !location) {
    throw new VideoUploadError(
      create.status === 413
        ? "This video is larger than storage accepts. Choose a smaller file."
        : "Storage did not accept the upload. Try again in a moment.",
    );
  }
  const uploadUrl = new URL(location, ticket.endpoint).toString();

  let offset = 0;
  let retry = 0;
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
        const next = Number(res.headers.get("Upload-Offset"));
        offset = Number.isFinite(next) && next > offset ? next : Math.min(offset + chunk, total);
        retry = 0;
        onProgress?.({ sent: offset, total, retry: 0 });
        continue;
      }
      if (res.status < 500 && res.status !== 409 && res.status !== 429) {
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
    await wait(Math.min(1000 * 2 ** (retry - 1), 8000));
    guard();
    try {
      const head = await fetchImpl(uploadUrl, { method: "HEAD", headers, signal });
      const serverOffset = Number(head.headers.get("Upload-Offset"));
      if (head.ok && Number.isFinite(serverOffset) && serverOffset >= 0) offset = serverOffset;
    } catch (err) {
      if (isAbort(err) || signal?.aborted) throw new VideoUploadError(CANCELLED, true);
    }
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
