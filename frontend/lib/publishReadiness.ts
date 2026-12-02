import type { Campaign, CampaignPostFormatState, PostFormat } from "@/lib/types";
import { overLimit } from "@/lib/platformLimits";

/**
 * Publish readiness for one destination on the Campaign publish footer.
 *
 * Mirrors `dispatch_publish` in `backend/app/services/publishing.py`, so a chip
 * that is ready here is one the backend will not skip:
 * - a non-Feed leg (Reel, Carousel, Story, Video, Thread, Poll, Document,
 *   Multi-image) is judged by its own verdict, `publish_ready` and `validation`;
 * - a Feed leg, or a platform with no leg, uses the per-platform text and image
 *   fallback the backend applies before posting.
 * Feed text over the platform's hard limit (`HARD_LIMITS`) is not ready either.
 * Blog destinations (Headless Blog, WordPress, Webflow) are always ready.
 */
export interface PlatformReadiness {
  ready: boolean;
  /** Short sentence-case reason when not ready, for example "Needs post text". */
  reason: string | null;
}

export type ReadinessCampaign = Pick<
  Campaign,
  "x_post" | "linkedin_post" | "instagram_caption" | "facebook_post" | "threads_post" | "image_url"
>;

export const NOT_READY_FALLBACK = "Not ready to publish yet";
export const OVER_LIMIT_REASON = "Post text is over the limit";

const READY: PlatformReadiness = { ready: true, reason: null };

function notReady(reason: string): PlatformReadiness {
  return { ready: false, reason };
}

/** Python truthiness of an optional string, as `dispatch_publish` reads it. */
function present(value: string | null | undefined): boolean {
  return !!value;
}

/** `(a or b or "")` in `dispatch_publish`: the first non-empty value. */
function firstText(...values: (string | null | undefined)[]): string {
  return values.find((v) => !!v) ?? "";
}

function withinLimit(platform: string, text: string): PlatformReadiness {
  return overLimit(platform, text) > 0 ? notReady(OVER_LIMIT_REASON) : READY;
}

/** `(a or b or "").strip()` must be non-empty, otherwise `missing`; then the limit. */
function textReadiness(platform: string, text: string, missing: string): PlatformReadiness {
  if (!text.trim()) return notReady(missing);
  return withinLimit(platform, text);
}

export function platformReadiness(
  platform: string,
  leg: CampaignPostFormatState | null | undefined,
  campaign: ReadinessCampaign,
): PlatformReadiness {
  if (leg && leg.post_format && leg.post_format !== "feed") {
    const ready = leg.publish_ready !== false && leg.validation?.valid !== false;
    if (ready) return READY;
    return notReady(leg.validation?.messages?.[0] || NOT_READY_FALLBACK);
  }

  switch (platform) {
    case "x":
      if (!present(campaign.x_post)) return notReady("Needs post text");
      return withinLimit("x", campaign.x_post ?? "");
    case "linkedin":
      if (!present(campaign.linkedin_post)) return notReady("Needs post text");
      return withinLimit("linkedin", campaign.linkedin_post ?? "");
    case "instagram":
      if (!present(campaign.image_url)) return notReady("Needs a featured image");
      return textReadiness(
        "instagram",
        firstText(campaign.instagram_caption, campaign.linkedin_post),
        "Needs a caption",
      );
    case "facebook_page":
      return textReadiness(
        "facebook_page",
        firstText(campaign.facebook_post, campaign.linkedin_post),
        "Needs post text",
      );
    case "threads":
      return textReadiness("threads", firstText(campaign.threads_post, campaign.x_post), "Needs post text");
    default:
      // Headless Blog and the blog platforms have no per-format rule here.
      return READY;
  }
}

/** Platforms with a post section on the Campaign page (and a format). */
export const SOCIAL_PLATFORMS: ReadonlySet<string> = new Set([
  "x",
  "linkedin",
  "instagram",
  "facebook_page",
  "threads",
]);

const PLATFORM_NAMES: Record<string, string> = {
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  headless: "Headless Blog",
  wordpress: "WordPress",
  "wordpress-com": "WordPress.com",
  webflow: "Webflow",
  github_pages: "GitHub Pages",
};

/** Short display name, for example "Facebook" for `facebook_page`. */
export function platformName(platform: string): string {
  return PLATFORM_NAMES[platform] ?? platform;
}

const FORMAT_NAMES: Record<PostFormat, string> = {
  feed: "Feed",
  poll: "Poll",
  thread: "Thread",
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
  document: "Document",
  reel: "Reel",
  video: "Video",
};

/**
 * The format a social platform will publish ("Feed" with no leg); null for a
 * blog destination. A format this page does not know keeps its raw name.
 */
export function destinationFormat(
  platform: string,
  leg: CampaignPostFormatState | null | undefined,
): string | null {
  if (!SOCIAL_PLATFORMS.has(platform)) return null;
  const format = leg?.post_format ?? "feed";
  return FORMAT_NAMES[format as PostFormat] ?? String(format);
}

/** "Instagram Reel", "LinkedIn Video", or "Headless Blog". */
export function destinationLabel(
  platform: string,
  leg: CampaignPostFormatState | null | undefined,
): string {
  const format = destinationFormat(platform, leg);
  return format ? `${platformName(platform)} ${format}` : platformName(platform);
}

/** The id of a platform's post section on the Campaign page, for "Edit X post" links. */
export function postSectionId(platform: string): string {
  return platform === "facebook_page" ? "post-facebook" : `post-${platform}`;
}

/**
 * One "needs" line: "X needs post text." for a fallback reason, or
 * "Instagram: A Reel needs a video." for a leg's own validation message.
 * `label` replaces the platform name, for example an account handle.
 */
export function needsSentence(platform: string, reason: string, label?: string): string {
  const name = label || platformName(platform);
  const sentence = /^Needs /.test(reason)
    ? `${name} ${reason.charAt(0).toLowerCase()}${reason.slice(1)}`
    : `${name}: ${reason}`;
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}
