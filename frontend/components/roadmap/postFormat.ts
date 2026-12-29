import { FORMAT_LABELS } from "@/lib/formatHint";
import { NOT_READY_VIDEO_DELETED } from "@/lib/readyLine";
import type {
  PostFormat,
  RoadmapCampaignSummary,
  RoadmapPostVideo,
  RoadmapPostVideoFit,
  VideoFormatFit,
} from "@/lib/types";

/*
 * Format and video of one week plan post (s40), read from the summary fields
 * `GET /roadmaps/{id}` returns (`platform`, `post_format`, `video`, `fit`,
 * `video_formats`).
 */

export type RoadmapPost = RoadmapCampaignSummary;
export type { RoadmapPostVideo, RoadmapPostVideoFit as RoadmapPostFit };

/** Week plans offer only Post, Reel and Video (spec: never Carousel, Story, and the rest). */
const WEEK_PLAN_FORMATS = new Set(["feed", "reel", "video"]);

export function lanePlatform(post: RoadmapPost): string {
  if (post.platform) return post.platform;
  if (post.platform_hint === "blog_full") return "blog";
  return post.platform_hint || "x";
}

export function activeFormat(post: RoadmapPost): string {
  return post.post_format || "feed";
}

export function takesVideo(format: string): boolean {
  return format === "reel" || format === "video";
}

/** "Post", "Reel" or "Video" (glossary D2: feed reads "Post"). */
export function formatName(format: string): string {
  return FORMAT_LABELS[format as PostFormat] ?? "Post";
}

/** The formats offered in the edit panel, in the backend's order. */
export function videoFormatsOf(post: RoadmapPost): PostFormat[] {
  const list = (post.video_formats ?? []).filter((f) => WEEK_PLAN_FORMATS.has(f)) as PostFormat[];
  return list.length > 0 ? list : ["feed"];
}

/** Card header: "LinkedIn, Video", "Instagram, Reel", "X, Post"; the blog reads "Blog". */
export function postHeader(post: RoadmapPost, platformLabel: string): string {
  if (lanePlatform(post) === "blog") return platformLabel;
  return `${platformLabel}, ${formatName(activeFormat(post))}`;
}

export type NotReadyKind = "missing" | "processing" | "unfit" | "dead";

export interface NotReady {
  kind: NotReadyKind;
  text: string;
}

/**
 * Why a post whose format takes a video is not ready, or null. Fit reasons
 * are the backend's own sentences (`fit`), never recomputed here.
 * - missing: no video chosen;
 * - processing: the video is still being checked (`pending`);
 * - dead: deleted after it was posted, or any other video status (failed, expired): choose another one;
 * - unfit: the backend says the video does not fit, or the format is blocked.
 */
export function notReadyReason(post: RoadmapPost): NotReady | null {
  if (post.status === "published" || post.status === "rejected") return null;
  const format = activeFormat(post);
  if (!takesVideo(format)) return null;
  const name = formatName(format);
  const video = post.video;
  if (!video) return { kind: "missing", text: `Not ready: choose a video for this ${name}.` };
  if (video.status === "pending") return { kind: "processing", text: "Not ready: the video is still processing." };
  if (video.status === "removed") return { kind: "dead", text: NOT_READY_VIDEO_DELETED };
  if (video.status !== "ready") return { kind: "dead", text: `Not ready: choose another video for this ${name}.` };
  const fit = post.fit;
  if (!fit) return null;
  if (fit.blocker) return { kind: "unfit", text: `Not ready: ${fit.blocker}` };
  if (!fit.fits) {
    const why = fit.messages.join(" ").trim();
    return { kind: "unfit", text: `Not ready: ${why || `this video does not fit this ${name}.`}` };
  }
  return null;
}

/**
 * True when approve would leave this post unscheduled: its format takes a
 * video and the video is missing, processing, gone or unfit (the backend's
 * approve rule, so the footer can say so before scheduling).
 */
export function willBeLeftOut(post: RoadmapPost): boolean {
  return notReadyReason(post) !== null;
}

/** "Video for this LinkedIn post", or the video's stored alt text when it has one. */
export function videoAlt(post: RoadmapPost, platformLabel: string): string {
  const stored = (post.video as { alt?: string | null } | null | undefined)?.alt?.trim();
  return stored || `Video for this ${platformLabel} post`;
}

/**
 * Whether the format and video can change. Mirrors the backend's
 * `refuse_if_plan_post_locked`: any post while the plan is Needs review
 * (`ready`); after approve, only a post left unscheduled.
 */
export function canChangeMedia(post: RoadmapPost, planStatus?: string | null): boolean {
  if (post.status === "published" || post.status === "rejected") return false;
  if (planStatus === "ready") return true;
  // A plan still being written (or failed) changes nothing.
  if (planStatus && planStatus !== "approved") return false;
  // Once approved, only a post left unscheduled (waiting, no time) may change.
  return (post.status === "pending_approval" || post.status === "approved") && !post.scheduled_for;
}

/** Why the format and video cannot change (shown under the Format choice). */
export function mediaLockedReason(post: RoadmapPost, planStatus?: string | null): string {
  if (post.status === "published") return "Published posts keep their format.";
  if (planStatus && planStatus !== "ready" && planStatus !== "approved") {
    return "The format and video can change once the week plan is written.";
  }
  if (post.scheduled_for) return "This post is scheduled, so its format and video are fixed.";
  return "The format and video cannot change now.";
}

/** The summary's fit in the shape `FitLine` reads. */
export function asFormatFit(fit: RoadmapPostVideoFit | null | undefined, platform: string, format: string): VideoFormatFit | undefined {
  if (!fit) return undefined;
  return { platform, post_format: format, label: formatName(format), fits: fit.fits, messages: fit.messages, blocker: fit.blocker };
}
