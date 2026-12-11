/**
 * Video asset helpers shared by the Media tray, the leg video picker and the
 * fit lines (Stories 29.2 and 34-18). Moved here from the retired Campaign
 * video panel.
 */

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

/** Epic 29 retro FN-8: what Replace did to the posts that used the earlier video. */
export const REPLACE_DONE_NOTICE = "Posts that used the earlier video now use this one.";
export const REPLACE_KEPT_NOTICE =
  "The earlier video is part of a published post or one being published, so it was kept. Other posts now use this one.";
