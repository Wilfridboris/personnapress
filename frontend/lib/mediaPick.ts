/**
 * Pure rules for a destination card's media (kit 6.3, s21): which media a
 * post's format takes, why an item cannot go in the post, and the ordering
 * helpers behind "Move earlier" and "Move later".
 *
 * Counts come from the backend `media_limits`; a video's fit comes from the
 * backend `VideoAsset.fits`, whose own message is shown, so there is one
 * source of truth for every limit.
 */
import { isSingleVideoPostFormat, takesImageOrVideo, takesMixedMedia } from "@/lib/types";
import { VIDEO_REMOVED_MESSAGE, isRemovedVideo } from "@/lib/videoAssets";
import type { MediaLimits, PostFormat, VideoAsset } from "@/lib/types";

export type PickKind = "image" | "video";

/**
 * Formats whose per-image text is published as the image's alt text:
 * Instagram Carousel and LinkedIn Multi-image. Elsewhere the per-image text
 * is not published, so the card does not ask for it.
 */
export const ALT_TEXT_FORMATS: ReadonlySet<string> = new Set(["instagram:carousel", "linkedin:multi_image"]);

export function publishesAltText(platform: string, format: string): boolean {
  return ALT_TEXT_FORMATS.has(`${platform}:${format}`);
}

/** "A Carousel", "A Multi-image post", "A Reel", "A Video post", "A Story". */
export function formatPhrase(format: PostFormat): string {
  switch (format) {
    case "carousel":
      return "A Carousel";
    case "multi_image":
      return "A Multi-image post";
    case "reel":
      return "A Reel";
    case "video":
      return "A Video post";
    case "short":
      return "A Short";
    case "story":
      return "A Story";
    default:
      return "This post";
  }
}

/** True for the formats whose card shows a Media section. */
export function usesMedia(format: PostFormat): boolean {
  return ["carousel", "multi_image", "story", "reel", "video", "short"].includes(format);
}

/** The kinds of media a format takes on a platform. */
export function acceptedKinds(platform: string, format: PostFormat): PickKind[] {
  if (isSingleVideoPostFormat(format)) return ["video"];
  if (takesImageOrVideo(platform, format) || takesMixedMedia(platform, format)) return ["image", "video"];
  return ["image"];
}

/** One item at most: a Story, a Reel, a Video post, a Short, or a format whose limit is one. */
export function isSingleItem(format: PostFormat, limits: MediaLimits | null | undefined): boolean {
  return format === "story" || isSingleVideoPostFormat(format) || limits?.max_items === 1;
}

/** The phrase inside a sentence: "a Reel", "a Carousel"; format names keep their glossary case. */
export function midSentence(phrase: string): string {
  return phrase.charAt(0).toLowerCase() + phrase.slice(1);
}

/** "images", "images or videos" or "videos", for counts and the full message. */
export function mediaNoun(kinds: PickKind[]): string {
  if (kinds.length === 2) return "images or videos";
  return kinds[0] === "video" ? "videos" : "images";
}

export interface PickContext {
  platform: string;
  format: PostFormat;
  limits: MediaLimits | null | undefined;
  /** How many items the post holds now (the picker's current choice). */
  selectedCount: number;
}

export interface PickCandidate {
  kind: PickKind;
  /** The Campaign video, for its status and its fit; absent for images. */
  video?: VideoAsset;
  /** Already in the post: it can always be taken out again. */
  selected: boolean;
}

/**
 * Why `item` cannot go in the post, or null when it can. A selected item is
 * never refused, so it can always be taken out.
 */
export function pickReason(ctx: PickContext, item: PickCandidate): string | null {
  if (item.selected) return null;
  const phrase = formatPhrase(ctx.format);
  const kinds = acceptedKinds(ctx.platform, ctx.format);
  if (!kinds.includes(item.kind)) {
    return kinds.includes("video") && !kinds.includes("image") ? `${phrase} needs a video.` : `${phrase} takes images.`;
  }
  if (item.kind === "video" && item.video) {
    if (isRemovedVideo(item.video)) return VIDEO_REMOVED_MESSAGE;
    if (item.video.status !== "ready") return "This video is still processing.";
    const fit = item.video.fits.find((f) => f.platform === ctx.platform && f.post_format === ctx.format);
    if (fit?.blocker) return fit.blocker;
    if (fit && !fit.fits) {
      return fit.messages.length > 0 ? fit.messages.join(" ") : `This video does not fit ${midSentence(phrase)}.`;
    }
  }
  // A single-item format swaps its item, so it is never full.
  if (!isSingleItem(ctx.format, ctx.limits) && ctx.limits && ctx.selectedCount >= ctx.limits.max_items) {
    return `${phrase} holds up to ${ctx.limits.max_items} ${mediaNoun(kinds)}.`;
  }
  return null;
}

/** The ids after choosing `id`: swapped in for a single-item format, else added or taken out. */
export function toggleChoice(ids: string[], id: string, single: boolean): string[] {
  if (ids.includes(id)) return ids.filter((x) => x !== id);
  return single ? [id] : [...ids, id];
}

/** `list` with the item at `index` moved one place (`delta` -1 earlier, 1 later); unchanged at an end. */
export function moveItem<T>(list: readonly T[], index: number, delta: -1 | 1): T[] {
  const target = index + delta;
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return [...list];
  const next = [...list];
  const [entry] = next.splice(index, 1);
  next.splice(target, 0, entry);
  return next;
}

/** One image or video the card and the picker can show. */
export interface PickItem {
  id: string;
  kind: PickKind;
  url: string | null;
  /** Visible name: the alt text or "Image 2"; the file name or "Video 1". */
  name: string;
  alt: string | null;
  durationSeconds: number | null;
  video?: VideoAsset;
}

/** The Campaign's images, its videos (expired uploads left out), then the videos that were deleted, as pick items. */
export function pickItems(
  images: readonly { id: string; url: string; alt: string | null }[],
  videos: readonly VideoAsset[],
  isExpired: (video: VideoAsset) => boolean,
): PickItem[] {
  const imageItems: PickItem[] = images.map((image, i) => ({
    id: image.id,
    kind: "image",
    url: image.url,
    name: image.alt?.trim() || `Image ${i + 1}`,
    alt: image.alt,
    durationSeconds: null,
  }));
  const videoItems: PickItem[] = videos
    .filter((video) => !isExpired(video))
    .map((video, i) => ({
      id: video.id,
      kind: "video",
      url: null,
      name: video.filename?.trim() || `Video ${i + 1}`,
      alt: video.filename,
      durationSeconds: video.metadata?.duration_seconds ?? null,
      video,
    }));
  return [
    ...imageItems,
    ...videoItems.filter((item) => !isRemovedVideo(item.video)),
    ...videoItems.filter((item) => isRemovedVideo(item.video)),
  ];
}

/** "Choose one video.", "Choose 2 to 10 images, in the order they show.", "Choose up to 4 images, ..." */
export function pickInstruction(platform: string, format: PostFormat, limits: MediaLimits | null | undefined): string {
  const kinds = acceptedKinds(platform, format);
  if (isSingleItem(format, limits)) {
    return kinds.length === 2 ? "Choose one image or one video." : `Choose one ${kinds[0]}.`;
  }
  const noun = mediaNoun(kinds);
  if (!limits) return `Choose ${noun}, in the order they show.`;
  const count = limits.min_items > 1 ? `${limits.min_items} to ${limits.max_items}` : `up to ${limits.max_items}`;
  return `Choose ${count} ${noun}, in the order they show.`;
}

/** True when two id lists hold the same ids in the same order. */
export function sameOrder(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((id, i) => id === b[i]);
}
