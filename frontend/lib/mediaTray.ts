/**
 * Pure helpers for the Campaign Media tray (kit 6.2, Stories 34-18 and 34-19):
 * which items it shows and in what order, and which posts use each item.
 */

import { FORMAT_LABELS } from "@/lib/formatHint";
import { platformName } from "@/lib/publishReadiness";
import { expiresInDays, isExpired, isRemovedVideo, videoDeletedLine, videoDeletesLine } from "@/lib/videoAssets";
import type { CampaignPostFormatState, MediaItem, PostFormat, VideoAsset } from "@/lib/types";
import type { MediaThumbState } from "@/components/ui/MediaThumb";

export type TrayKind = "image" | "video";

/** An upload started in this page, until the server lists the item. */
export interface LocalUpload {
  key: string;
  kind: TrayKind;
  file: File;
  state: "uploading" | "processing" | "failed";
  /** Percent for videos; null for images (no progress events). */
  progress: number | null;
  error: string | null;
  /** The tray item this upload replaces, when it is a Replace. */
  replaces: TrayItem | null;
  /** The server id of a video upload once it is signed. */
  serverId: string | null;
  /**
   * Set when the upload finished: the server item's id (and image url). The
   * entry stays until the server list shows the item, so the tile never
   * blinks out or flashes a stale state between the two.
   */
  doneId?: string | null;
  doneUrl?: string | null;
}

export interface TrayItem {
  key: string;
  kind: TrayKind;
  /** Pool or video id; null for a featured image with no pool item, or a local upload. */
  id: string | null;
  url: string | null;
  alt: string | null;
  filename: string | null;
  featured: boolean;
  state: MediaThumbState;
  progress: number | null;
  durationSeconds: number | null;
  /** Days left on a pending video upload within 3 days of expiring; 0 is today. */
  expiresInDays: number | null;
  /** True for a pending video upload that was never checked (Retry checks it). */
  unconfirmed: boolean;
  /** "Will be deleted on 4 Jan 2027.", then "Deleted on 4 Jan 2027." for a video that was posted (Story 36-9). */
  deletedLine: string | null;
  error: string | null;
  local: LocalUpload | null;
}

interface BuildArgs {
  images: MediaItem[];
  videos: VideoAsset[];
  featuredUrl: string | null;
  featuredAlt: string | null;
  uploads: LocalUpload[];
  now?: number;
}

/**
 * Featured image first (even with no pool item), then the other images, the
 * videos, the uploads still in progress or failed, and last the videos that
 * were deleted after they were posted. A video the page is uploading right
 * now shows once, as its upload.
 */
export function buildTrayItems({ images, videos, featuredUrl, featuredAlt, uploads, now = Date.now() }: BuildArgs): TrayItem[] {
  const pool = images.filter((i) => i.media_type === "image");
  const featuredItem = featuredUrl ? pool.find((i) => i.url === featuredUrl) : undefined;
  const base = { progress: null, durationSeconds: null, expiresInDays: null, unconfirmed: false, deletedLine: null, error: null, local: null };
  const out: TrayItem[] = [];
  const deleted: TrayItem[] = [];

  if (featuredUrl) {
    out.push({
      ...base,
      key: featuredItem ? `image-${featuredItem.id}` : "featured",
      kind: "image",
      id: featuredItem?.id ?? null,
      url: featuredUrl,
      alt: featuredItem ? featuredItem.alt : featuredAlt,
      filename: null,
      featured: true,
      state: "ready",
    });
  }
  for (const item of pool) {
    if (item === featuredItem) continue;
    out.push({ ...base, key: `image-${item.id}`, kind: "image", id: item.id, url: item.url, alt: item.alt, filename: null, featured: false, state: "ready" });
  }
  // A video this page is uploading shows as its upload, until the list has it ready.
  const uploading = new Set(
    uploads.filter((u) => !isUploadListed(u, images, videos)).flatMap((u) => [u.serverId, u.doneId]).filter(Boolean),
  );
  for (const video of videos) {
    if (uploading.has(video.id)) continue;
    const expired = isExpired(video, now);
    const pending = video.status === "pending" && !expired;
    const removed = isRemovedVideo(video);
    (removed ? deleted : out).push({
      ...base,
      key: `video-${video.id}`,
      kind: "video",
      id: video.id,
      url: video.url,
      alt: null,
      filename: video.filename,
      featured: false,
      state: removed ? "removed" : expired ? "expired" : pending ? "failed" : "ready",
      durationSeconds: video.metadata?.duration_seconds ?? null,
      expiresInDays: expiresInDays(video, now),
      unconfirmed: pending,
      deletedLine: removed ? videoDeletedLine(video.removed_at) : videoDeletesLine(video.deletes_at),
      error: expired ? EXPIRED_LINE : pending ? NOT_FINISHED_LINE : null,
    });
  }
  for (const upload of uploads) {
    if (isUploadListed(upload, images, videos) || (upload.doneUrl && upload.doneUrl === featuredUrl)) continue;
    out.push({
      ...base,
      key: upload.key,
      kind: upload.kind,
      id: null,
      url: null,
      alt: null,
      filename: upload.file.name,
      featured: false,
      state: upload.state,
      progress: upload.progress,
      error: upload.state === "failed" ? FAILED_LINE : null,
      local: upload,
    });
  }
  return [...out, ...deleted];
}

export const FAILED_LINE = "Upload failed.";
/** A pending video upload the server holds but never checked, not yet expired. */
export const NOT_FINISHED_LINE = "Upload not finished.";
export const EXPIRED_LINE = "Expired. Upload again.";

/**
 * True once the server list shows a finished upload's item: an image in the
 * pool, a video as ready. Until then the upload's own tile stands in.
 */
export function isUploadListed(upload: LocalUpload, images: MediaItem[], videos: VideoAsset[]): boolean {
  if (!upload.doneId) return false;
  return upload.kind === "image"
    ? images.some((i) => i.id === upload.doneId)
    : videos.some((v) => v.id === upload.doneId && v.status === "ready");
}

/**
 * True when a leg of this format publishes its media_refs: the media
 * selection formats and the LinkedIn Document (backend `format_uses_media`).
 * A feed, poll or thread leg can hold stale refs that never publish.
 */
const MEDIA_FORMATS: ReadonlySet<PostFormat> = new Set<PostFormat>([
  "carousel",
  "multi_image",
  "story",
  "reel",
  "video",
  "short",
  "document",
]);
export function formatUsesMedia(postFormat: PostFormat): boolean {
  return MEDIA_FORMATS.has(postFormat);
}

/** The selection formats the media PUT accepts (backend `is_media_selection_format`). */
export function isMediaSelectionFormat(postFormat: PostFormat): boolean {
  return postFormat !== "document" && MEDIA_FORMATS.has(postFormat);
}

/** "LinkedIn" for a feed post, "Instagram Reel" for any other format. */
export function legName(platform: string, postFormat: PostFormat): string {
  const name = platformName(platform);
  return postFormat === "feed" ? name : `${name} ${FORMAT_LABELS[postFormat] ?? postFormat}`;
}

export interface ItemUse {
  platform: string;
  postFormat: PostFormat;
  name: string;
  published: boolean;
  /** The item is the cover of the post's video, not one of its images (Story 36-8). */
  cover?: boolean;
}

/**
 * The posts that use an item: a leg whose format publishes media and whose
 * media_refs hold its id, a leg whose video has it as its cover (its own
 * entry), and, for the featured image, the feed leg of each platform shown on the page (feed posts
 * publish the featured image). The legs come from the post-formats list, which holds connected platforms
 * only. Sorted by name, as the kit's examples read ("Instagram Reel, LinkedIn").
 */
export function usesOf(
  item: Pick<TrayItem, "id" | "featured">,
  legs: CampaignPostFormatState[],
  includedPlatforms?: readonly string[] | null,
): ItemUse[] {
  const included = (platform: string) => !includedPlatforms || includedPlatforms.includes(platform);
  return legs
    .flatMap((leg): ItemUse[] => {
      const use = {
        platform: leg.platform,
        postFormat: leg.post_format,
        name: legName(leg.platform, leg.post_format),
        published: leg.status === "published",
      };
      const inPost =
        (!!item.id && formatUsesMedia(leg.post_format) && (leg.media_refs ?? []).includes(item.id)) ||
        (item.featured && leg.post_format === "feed" && included(leg.platform));
      return [
        ...(inPost ? [use] : []),
        ...(item.id && isCoverOf(leg, item.id) ? [{ ...use, name: `${use.name} cover`, cover: true }] : []),
      ];
    })
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** True when the image is the cover of this post's video, and went (or will go) out with it. */
function isCoverOf(leg: CampaignPostFormatState, id: string): boolean {
  return leg.cover_media_id === id && !!leg.takes_cover && !leg.cover_left_out;
}

/** True when a published post holds the item, in its media or as its cover: the server keeps it then. */
export function heldByPublishedPost(id: string | null, legs: CampaignPostFormatState[]): boolean {
  return (
    !!id &&
    legs.some(
      (leg) =>
        leg.status === "published" &&
        formatUsesMedia(leg.post_format) &&
        ((leg.media_refs ?? []).includes(id) || leg.cover_media_id === id),
    )
  );
}

/** How the posts that can still change use an image: in their media, as a cover, or both. */
export function openUses(legs: CampaignPostFormatState[], id: string): { asMedia: boolean; asCover: boolean } {
  const swapped = legsToSwap(legs, id);
  return {
    asMedia: swapped.some((leg) => (leg.media_refs ?? []).includes(id)),
    asCover: swapped.some((leg) => isCoverOf(leg, id)),
  };
}

/** "A", "A and B", "A, B and C". */
export function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** "Used in: Instagram Reel, LinkedIn" or "Not used yet". */
export function usedInLine(uses: ItemUse[]): string {
  return uses.length ? `Used in: ${uses.map((u) => u.name).join(", ")}` : "Not used yet";
}

/** "Expires in 2 days", "Expires in 1 day" or "Expires today". */
export function expiryLine(days: number): string {
  if (days <= 0) return "Expires today";
  return `Expires in ${days} day${days === 1 ? "" : "s"}`;
}

/** The name in a menu button: alt text, file name, or "untitled". */
export function itemName(item: Pick<TrayItem, "alt" | "filename">): string {
  return item.alt?.trim() || item.filename?.trim() || "untitled";
}

/**
 * Refs for an unpublished leg after an image is replaced: the new id takes
 * the old one's place and keeps its per-image text.
 */
export function swappedSelection(
  leg: CampaignPostFormatState,
  oldId: string,
  newId: string,
): { media_item_id: string; caption: string | null }[] {
  const slides = (leg.content as { slides?: { caption?: string | null }[] | null } | null | undefined)?.slides ?? [];
  return (leg.media_refs ?? []).map((ref, i) => ({
    media_item_id: ref === oldId ? newId : ref,
    caption: slides[i]?.caption ?? null,
  }));
}

/** True when a leg uses an image, in its media or as its video's cover. */
function usesImage(leg: CampaignPostFormatState, id: string): boolean {
  return (leg.media_refs ?? []).includes(id) || isCoverOf(leg, id);
}

/**
 * The legs an image Replace rewrites: per platform the one leg the media
 * PUT writes to (the backend's active leg: a published one wins, otherwise
 * the first listed), when it is unpublished, holds a selection format and
 * uses the old image, in its media or as its cover. One PUT per platform,
 * never one per stale row.
 */
export function legsToSwap(legs: CampaignPostFormatState[], oldId: string): CampaignPostFormatState[] {
  const byPlatform = new Map<string, CampaignPostFormatState>();
  for (const leg of legs) {
    const current = byPlatform.get(leg.platform);
    if (!current || (current.status !== "published" && leg.status === "published")) byPlatform.set(leg.platform, leg);
  }
  return [...byPlatform.values()].filter(
    (leg) =>
      leg.status !== "published" && isMediaSelectionFormat(leg.post_format) && usesImage(leg, oldId),
  );
}
