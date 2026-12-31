import type { CampaignPostFormatState, PostFormat } from "@/lib/types";

/**
 * Names for the Campaign publish bar (s22): which destinations have a post
 * section, and how a destination and its format read ("Instagram Reel").
 * Whether a post is ready comes only from the backend validation, through
 * `lib/readyLine.ts`.
 */

/** Platforms with a post section on the Campaign page (and a format). */
export const SOCIAL_PLATFORMS: ReadonlySet<string> = new Set([
  "x",
  "linkedin",
  "instagram",
  "facebook_page",
  "threads",
  "youtube",
]);

const PLATFORM_NAMES: Record<string, string> = {
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  youtube: "YouTube",
  headless: "Blog",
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
  feed: "Post",
  poll: "Poll",
  thread: "Thread",
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
  document: "Document",
  reel: "Reel",
  video: "Video",
  short: "Short",
};

/**
 * The format a social platform will publish ("Post" with no leg, and "Short" on
 * YouTube, which has no Post); null for a blog destination. A format this page does not know keeps its raw name.
 */
export function destinationFormat(
  platform: string,
  leg: CampaignPostFormatState | null | undefined,
): string | null {
  if (!SOCIAL_PLATFORMS.has(platform)) return null;
  const format = leg?.post_format ?? (platform === "youtube" ? "short" : "feed");
  return FORMAT_NAMES[format as PostFormat] ?? String(format);
}

/** "Instagram Reel", "LinkedIn Video", or "Blog". */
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

/** Names one post of one Campaign for a toast's `about`, so newer news about the post replaces it. */
export function postToastKey(campaignId: string, platform: string): string {
  return `${campaignId}:${platform}`;
}

/** The Campaign page, at the platform's own post when it has one there (not a blog destination). */
export function postHref(campaignId: string, platform: string): string {
  return `/campaigns/${campaignId}${SOCIAL_PLATFORMS.has(platform) ? `#${postSectionId(platform)}` : ""}`;
}
