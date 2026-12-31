/**
 * Pure rules behind the Campaign page's destination cards (kit 6.3, s20):
 * card order, names, the account line, the format lock reason and the line
 * for platforms the Client has not connected.
 */
import { connectionAccountLine } from "@/lib/connectionCard";
import type { CampaignPostFormatState, PlatformConnectionStatus } from "@/lib/types";

/** The social platforms that get a card, in card order. */
export const DESTINATION_PLATFORMS = ["x", "linkedin", "instagram", "facebook_page", "threads", "youtube"] as const;
export type DestinationPlatform = (typeof DESTINATION_PLATFORMS)[number];

/** The `data-social-section` keys, in page order. Facebook is "facebook", not "facebook_page". */
export const SOCIAL_SECTION_KEYS = ["x", "linkedin", "instagram", "facebook", "threads", "youtube"] as const;
export type SocialSectionKey = (typeof SOCIAL_SECTION_KEYS)[number];

export const DESTINATION_NAMES: Record<DestinationPlatform, string> = {
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  youtube: "YouTube",
};

export function sectionKeyFor(platform: DestinationPlatform): SocialSectionKey {
  return platform === "facebook_page" ? "facebook" : platform;
}

export function platformForSection(key: SocialSectionKey): DestinationPlatform {
  return key === "facebook" ? "facebook_page" : key;
}

/** The account a card posts as: the handle, "{org} page" for a LinkedIn organization, or "Acme Studio, @acmestudio". */
export function accountLine(connection: PlatformConnectionStatus | undefined): string | null {
  if (!connection || !connection.connected) return null;
  if (connection.platform === "linkedin" && connection.linkedin_target === "organization" && connection.linkedin_org_name) {
    return `${connection.linkedin_org_name} page`;
  }
  if (connection.platform === "youtube") return connectionAccountLine(connection);
  return connection.account_identifier || null;
}

/** "Facebook", "Facebook or Threads", "Instagram, Facebook or Threads". */
export function joinWithOr(names: string[]): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}`;
}

/**
 * The platforms with no card, in card order, given the post-format states.
 * YouTube only counts where the server can connect it.
 */
export function missingPlatforms(states: CampaignPostFormatState[], youtubeAvailable = false): DestinationPlatform[] {
  const present = new Set(states.map((s) => s.platform));
  return DESTINATION_PLATFORMS.filter((p) => !present.has(p) && (p !== "youtube" || youtubeAvailable));
}

export interface FormatLockInput {
  /** The post is published: the whole card is read-only. */
  published: boolean;
  /** The post is publishing (a publish run or a video leg in flight). */
  publishing: boolean;
  /** A video chosen for the post is still uploading or processing. */
  videoProcessing: boolean;
  /** Nobody knows whether the post went out: another format would drop the media it may have sent (Story 36-9). */
  resultUnknown?: boolean;
}

/** Why the format cannot change now, or undefined when it can. */
export function formatLockReason({ published, publishing, videoProcessing, resultUnknown }: FormatLockInput): string | undefined {
  if (published) return "Format cannot change after publishing.";
  if (publishing) return "Format is locked while the post is publishing.";
  if (resultUnknown) return "This post may already be live. Its format can change once you have answered above.";
  if (videoProcessing) return "Format is locked while the video is processing.";
  return undefined;
}
