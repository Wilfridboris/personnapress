/**
 * Video asset helpers shared by the Media tray, the leg video picker and the
 * fit lines (Stories 29.2 and 34-18). Moved here from the retired Campaign
 * video panel.
 */

import { asUtcDate } from "@/lib/utcDate";
import type { VideoAsset, VideoTargetFormat, VideoUploadLimits } from "@/lib/types";

/** Decimal units, the way platforms state their limits. */
export function formatBytes(bytes: number): string {
  if (bytes >= 1_000_000_000) return `${trim(bytes / 1_000_000_000)} GB`;
  if (bytes >= 1_000_000) return `${trim(bytes / 1_000_000)} MB`;
  if (bytes >= 1_000) return `${trim(bytes / 1_000)} KB`;
  return `${bytes} bytes`;
}

function trim(value: number): string {
  return value >= 100 ? String(Math.round(value)) : String(Math.round(value * 10) / 10);
}

export function formatLength(seconds: number): string {
  const total = Math.round(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  const parts: string[] = [];
  if (m) parts.push(`${m} minute${m === 1 ? "" : "s"}`);
  if (s || !m) parts.push(`${s} second${s === 1 ? "" : "s"}`);
  return parts.join(" ");
}

/** "0:24", "1:05", "1:02:03": a short clock for a duration strip. */
export function formatClock(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

/** Instant browser check against the server's upload rules; the server stays the authority. */
export function uploadProblem(file: File, limits: VideoUploadLimits): string | null {
  const name = file.name.toLowerCase();
  const ext = limits.extensions.find((e) => name.endsWith(e));
  if (!ext || (file.type && !limits.mime_types.includes(file.type))) {
    return `Upload an ${limits.container_summary} file. Other video types are not accepted yet.`;
  }
  if (file.size <= 0) return "This file is empty. Choose a video file.";
  if (file.size > limits.max_bytes) {
    return `This video is ${formatBytes(file.size)}. Videos can be at most ${formatBytes(limits.max_bytes)}.`;
  }
  return null;
}

/** A pending upload past its expiry (the server no longer counts it). */
export function isExpired(item: VideoAsset, now: number = Date.now()): boolean {
  if (item.status !== "pending") return false;
  if (!item.expires_at) return true;
  const expires = Date.parse(item.expires_at);
  return Number.isNaN(expires) || expires <= now;
}

const DAY_MS = 24 * 60 * 60 * 1000;

/**
 * Whole days left before a pending upload expires, when that is within 3 days
 * (0 means today). Null for ready videos, expired uploads and later expiries.
 */
export function expiresInDays(item: VideoAsset, now: number = Date.now()): number | null {
  if (item.status !== "pending" || !item.expires_at || isExpired(item, now)) return null;
  const left = Date.parse(item.expires_at) - now;
  if (left > 3 * DAY_MS) return null;
  return Math.floor(left / DAY_MS);
}

/**
 * Instant length feedback from the browser: a note when no connected format
 * with known rules accepts this length. The server check after upload stays
 * the authority, so this never blocks the upload.
 */
export function lengthWarning(duration: number, formats: VideoTargetFormat[]): string | null {
  const ruled = formats.filter((f) => !f.blocker);
  if (!ruled.length || !(duration > 0)) return null;
  const fitsOne = ruled.some((f) => {
    const { min_duration_seconds: min, max_duration_seconds: max } = f.limits;
    return (min === null || duration >= min) && (max === null || duration <= max);
  });
  if (fitsOne) return null;
  return `It is ${formatLength(duration)} long, which none of your connected video formats accepts.`;
}

/** Some browsers leave File.type empty for .mov; map the extension to an accepted type. */
export function uploadTypeFor(name: string, limits: VideoUploadLimits): string {
  const lower = name.toLowerCase();
  const byExt = lower.endsWith(".mov") ? "video/quicktime" : "video/mp4";
  return limits.mime_types.includes(byExt) ? byExt : limits.mime_types[0];
}

const REACH_WAIT_MS = 10_000;

/**
 * Why a video element failed. A browser says "source not supported" (code 4)
 * for a file it cannot decode and also for one it could not get, so the
 * address is asked for one byte: only a file that answers is unplayable.
 */
export async function videoFailure(url: string, code: number | undefined): Promise<"unplayable" | "unreachable"> {
  // MEDIA_ERR_NETWORK (2): the file could not be fetched, not a codec problem.
  if (code === 2) return "unreachable";
  if (code !== 4) return "unplayable";
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), REACH_WAIT_MS);
  try {
    const response = await fetch(url, { headers: { Range: "bytes=0-0" }, cache: "no-store", signal: stop.signal });
    return response.ok ? "unplayable" : "unreachable";
  } catch {
    return "unreachable";
  } finally {
    clearTimeout(timer);
    // The status is enough: a server that ignores the range must not send the whole file.
    stop.abort();
  }
}

/** Next to every place a customer uploads a video for a post (Story 36-9). */
export const VIDEO_KEPT_NOTICE = "We delete videos 7 days after they are posted. Keep your own copy.";
/** Why a deleted video cannot go in a post: the server says the same (`MEDIA_VIDEO_REMOVED`). */
export const VIDEO_REMOVED_MESSAGE =
  "This video was deleted after it was posted. Upload it again to use it here.";

/** True for a video whose file was deleted after it was posted. Its row stays, for the posts that used it. */
export function isRemovedVideo(video: Pick<VideoAsset, "status"> | null | undefined): boolean {
  return video?.status === "removed";
}

const SHORT_MONTH = new Intl.DateTimeFormat("en-US", { month: "short" });

/** "26 Dec 2026", or null without a date that can be read. */
export function videoDay(iso: string | null | undefined): string | null {
  const at = iso ? asUtcDate(iso) : null;
  if (!at || Number.isNaN(at.getTime())) return null;
  return `${at.getDate()} ${SHORT_MONTH.format(at)} ${at.getFullYear()}`;
}

/** "Deleted on 26 Dec 2026.", or "Deleted." without a date that can be read. */
export function videoDeletedLine(removedAt: string | null | undefined): string {
  const day = videoDay(removedAt);
  return day ? `Deleted on ${day}.` : "Deleted.";
}

/** "Will be deleted on 4 Jan 2027." for a video no post needs any more; null while there is no date. */
export function videoDeletesLine(deletesAt: string | null | undefined): string | null {
  const day = videoDay(deletesAt);
  return day ? `Will be deleted on ${day}.` : null;
}

/** How a Campaign video's thumbnail shows its status. */
export function videoThumbState(status: string): "ready" | "removed" | "processing" {
  return status === "ready" || status === "removed" ? status : "processing";
}

/** Epic 29 retro FN-8: what Replace did to the posts that used the earlier video. */
export const REPLACE_DONE_NOTICE = "Posts that used the earlier video now use this one.";
/** The same after Replace on a video that was deleted: its row stays for the published posts. */
export const REPLACE_DELETED_NOTICE = "Posts that still had the deleted video now use this one.";
export const REPLACE_KEPT_NOTICE =
  "The earlier video is part of a published post or one being published, so it was kept. Other posts now use this one.";
