/**
 * The ready line at the foot of each destination card (kit 6.3, s22), and the
 * same sentence on the publish bar chip. Built only from the post state the
 * backend returns (`validation`, `post_format`, `media_refs`) plus the media
 * tray's kinds, durations and video status: the backend `validation` is the
 * one gate, so the card, the chip and Publish now cannot disagree.
 */
import { FORMAT_LABELS } from "@/lib/formatHint";
import { formatClock } from "@/lib/videoAssets";
import type { CampaignPostFormatState, DocumentContent, PollContent, ShortContent, ThreadContent } from "@/lib/types";

export type ReadyTone = "ready" | "not_ready" | "waiting";

export interface ReadyLine {
  tone: ReadyTone;
  /** The whole sentence, for example "Ready: Reel with a 0:24 video." */
  text: string;
}

/** What the tray knows about one media item the post uses. */
export interface ReadyLineMedia {
  kind: "image" | "video";
  /** Video length in seconds, when known. */
  durationSeconds?: number | null;
  /** False while a video is still uploading or processing. */
  ready?: boolean;
  /** True for a video that was deleted after it was posted (Story 36-9). */
  removed?: boolean;
}

export interface ReadyLineContext {
  /** The tray's item for a media id; undefined when the tray does not list it. */
  media?: (id: string) => ReadyLineMedia | undefined;
  /** The Campaign has a featured image, which a Post publishes with its text. */
  hasFeaturedImage?: boolean;
}

export const WAITING_FOR_VIDEO = "Waiting for the video to finish processing.";
/** A post that would send a video that was deleted after it was posted (Story 36-9). */
export const NOT_READY_VIDEO_DELETED =
  "Not ready: this video was deleted after it was posted. Upload it again or choose another.";
/** A refused post whose backend gave no message (a format with no publisher yet). */
export const NOT_READY_FALLBACK = "this format cannot publish yet";

/** In place of the reason why YouTube refused the video of a Short. */
const ANOTHER_VIDEO = "Choose another video.";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Names that keep their capital at the start of a clause (glossary and platform names). */
const KEPT_NAMES = new Set<string>([
  // "Post text is over the limit" reads "post text"; the other formats stay ("Reel").
  ...Object.values(FORMAT_LABELS).filter((label) => label !== "Post"),
  "Campaign",
  "Media",
  "Blog",
  "Instagram",
  "Facebook",
  "Threads",
  "TikTok",
  "YouTube",
  "Pinterest",
  "WordPress",
  "Webflow",
  "GitHub",
]);

/**
 * A backend sentence as a clause after "Not ready: " or "; ": no closing
 * period, and a lowercase first letter unless the first word is a name
 * ("Add a caption" reads "add a caption", "A Reel" reads "a Reel";
 * "LinkedIn", "X", "Instagram" and "Reel" stay).
 */
function sentenceBody(message: string): string {
  const body = message.trim().replace(/[.\s]+$/, "");
  const [first, second] = body;
  if (!first || first === first.toLowerCase()) return body;
  const word = body.split(/[\s,.:;]/, 1)[0];
  // A known name, or a word with a capital inside ("LinkedIn", "PersonPress").
  if (KEPT_NAMES.has(word) || word.slice(1) !== word.slice(1).toLowerCase()) return body;
  const wordGoesOn = !!second && second === second.toLowerCase() && second !== second.toUpperCase();
  // The article "A" is the one capital worth lowering on its own ("X" is a platform).
  const article = first === "A" && second === " ";
  return wordGoesOn || article ? first.toLowerCase() + body.slice(1) : body;
}

/** "Not ready: " plus the backend messages joined with "; ". */
export function notReadyText(messages: readonly string[]): string {
  const parts = messages.map(sentenceBody).filter(Boolean);
  return `Not ready: ${(parts.length > 0 ? parts : [NOT_READY_FALLBACK]).join("; ")}.`;
}

function contentOf<T>(state: CampaignPostFormatState): Partial<T> {
  return (state.content ?? {}) as Partial<T>;
}

/** "a 0:24 video", "a video", "an image". */
function oneItem(item: ReadyLineMedia | undefined): string {
  if (item?.kind === "video") {
    const seconds = item.durationSeconds;
    return typeof seconds === "number" && seconds > 0 ? `a ${formatClock(seconds)} video` : "a video";
  }
  return "an image";
}

/** "3 images", "2 videos", "3 items" for a mix. */
function itemCount(items: (ReadyLineMedia | undefined)[]): string {
  const kinds = new Set(items.map((item) => item?.kind ?? "image"));
  if (kinds.size > 1) return plural(items.length, "item", "items");
  return kinds.has("video") ? plural(items.length, "video", "videos") : plural(items.length, "image", "images");
}

/** What the ready post holds, after "Ready: ". */
function readySummary(state: CampaignPostFormatState, context: ReadyLineContext): string {
  const format = state.post_format ?? "feed";
  const label = FORMAT_LABELS[format] ?? String(format);
  const refs = state.media_refs ?? [];
  const items = refs.map((id) => context.media?.(id));
  switch (format) {
    case "feed":
      return context.hasFeaturedImage ? "Post with an image" : "Post";
    case "reel":
    case "video": {
      const kind = state.trial ? "Trial Reel" : label;
      return refs.length > 0 ? `${kind} with ${oneItem(items[0] ?? { kind: "video" })}` : kind;
    }
    case "short": {
      // Who can see it is part of what goes out, so the line says it (UX B2).
      const { visibility = "public" } = contentOf<ShortContent>(state);
      return `${label} with ${oneItem(items[0] ?? { kind: "video" })}. It will be ${visibility}`;
    }
    case "story":
      return refs.length > 0 ? `${label} with ${oneItem(items[0])}` : label;
    case "carousel":
    case "multi_image":
      return refs.length > 0 ? `${label} with ${itemCount(items)}` : label;
    case "thread": {
      const posts = contentOf<ThreadContent>(state).posts;
      const count = Array.isArray(posts) ? posts.length : 0;
      return count > 0 ? `${label} with ${plural(count, "part", "parts")}` : label;
    }
    case "poll": {
      const options = contentOf<PollContent>(state).options;
      const count = Array.isArray(options) ? options.length : 0;
      return count > 0 ? `${label} with ${plural(count, "choice", "choices")}` : label;
    }
    case "document": {
      const slides = contentOf<DocumentContent>(state).slides;
      const count = Array.isArray(slides) ? slides.length : 0;
      return count > 0 ? `${label} with ${plural(count, "slide", "slides")}` : label;
    }
    default:
      return label;
  }
}

/** True while a video the post uses is still uploading or processing. */
export function waitsForVideo(state: CampaignPostFormatState, context: ReadyLineContext): boolean {
  return (state.media_refs ?? []).some((id) => {
    const item = context.media?.(id);
    return item?.kind === "video" && item.ready === false;
  });
}

/** True when the backend would publish this post now. */
export function isPostReady(state: CampaignPostFormatState): boolean {
  return state.validation?.valid !== false && state.publish_ready !== false;
}

/**
 * The card's ready line: waiting while a chosen video processes, else
 * "Not ready: ..." with the backend messages, else "Ready: ...". A post with
 * a deleted video never reads ready, also when its check is older than that.
 */
export function readyLine(state: CampaignPostFormatState, context: ReadyLineContext = {}): ReadyLine {
  if (waitsForVideo(state, context)) return { tone: "waiting", text: WAITING_FOR_VIDEO };
  if (!isPostReady(state)) {
    // The card's alert says why YouTube refused the video: here only what to do.
    const refused = state.refused_video?.on_post ? state.refused_video.reason : null;
    const messages = (state.validation?.messages ?? []).map((message) => (message === refused ? ANOTHER_VIDEO : message));
    return { tone: "not_ready", text: notReadyText(messages) };
  }
  if ((state.media_refs ?? []).some((id) => context.media?.(id)?.removed)) {
    return { tone: "not_ready", text: NOT_READY_VIDEO_DELETED };
  }
  return { tone: "ready", text: `Ready: ${readySummary(state, context)}.` };
}
