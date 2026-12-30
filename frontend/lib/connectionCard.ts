/**
 * Copy and status helpers for the connection card (s32, s33; kit 2.7 and 4.6).
 * One place for the platform names, the account line, the health status and
 * the lines that explain it, so every card says the same thing.
 */
import type { ConnectionReconnectReason, PlatformConnectionStatus } from "@/lib/types";

export type ConnectionPlatform = PlatformConnectionStatus["platform"];

/** Glossary display names (kit 1). */
export const PLATFORM_LABELS: Record<ConnectionPlatform, string> = {
  wordpress: "WordPress",
  webflow: "Webflow",
  x: "X",
  linkedin: "LinkedIn",
  github_pages: "GitHub Pages",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  youtube: "YouTube",
};

export function platformLabel(platform: string): string {
  return (PLATFORM_LABELS as Record<string, string>)[platform] ?? platform;
}

/**
 * Whether posts can go to a connected platform. YouTube can be connected before it takes posts. Story 32-5
 * removes this together with NOT_PUBLISHED_YET in backend/app/services/post_formats.py, the same rule there.
 */
export function takesPosts(platform: string): boolean {
  return platform !== "youtube";
}

/** The Meta platforms: Instagram and Facebook share one sign-in, Threads has its own. */
export const META_PLATFORMS: ReadonlySet<string> = new Set(["instagram", "facebook_page", "threads"]);

/** Display key for `StatusBadge domain="connection"`. */
export type ConnectionDisplayStatus = "connected" | "reconnect_needed" | "missing_permission" | "not_connected";

export function connectionDisplayStatus(connection: PlatformConnectionStatus): ConnectionDisplayStatus {
  if (!connection.connected) return "not_connected";
  return connection.health ?? "connected";
}

function withAt(handle: string): string {
  return handle.startsWith("@") ? handle : `@${handle}`;
}

function hostOf(url: string): string {
  try {
    return new URL(url).host || url;
  } catch {
    return url.replace(/^https?:\/\//i, "").replace(/\/+$/, "");
  }
}

/**
 * Where a connected platform posts, after the platform name: "LinkedIn,
 * FastiAds page", "X, @fastiads", "WordPress, blog.example.com". Just the
 * platform name when nothing more is known or it is not connected. YouTube reads
 * "Acme Studio, @acmestudio": its card shows this under the heading.
 */
export function connectionAccountLine(connection: PlatformConnectionStatus): string {
  const label = platformLabel(connection.platform);
  if (!connection.connected) return label;
  const id = connection.account_identifier?.trim();
  if (connection.platform === "youtube") {
    const handle = connection.channel_handle?.trim();
    return [connection.channel_title?.trim() || id, handle ? withAt(handle) : undefined].filter(Boolean).join(", ") || label;
  }
  let where: string | undefined;
  switch (connection.platform) {
    case "linkedin": {
      const org = connection.linkedin_org_name?.trim();
      where =
        connection.linkedin_target === "organization" && org
          ? /\bpage$/i.test(org)
            ? org
            : `${org} page`
          : id;
      break;
    }
    case "x":
    case "instagram":
    case "threads":
      where = id ? withAt(id) : undefined;
      break;
    case "facebook_page":
      // "Acme" reads "Acme page"; "Acme Page" stays as it is.
      where = id ? (/\bpage$/i.test(id) ? id : `${id} page`) : undefined;
      break;
    case "wordpress":
      where = id ? hostOf(id) : undefined;
      break;
    case "webflow":
      where = id ? `collection ${id}` : undefined;
      break;
    case "github_pages":
      // The repository, or the account while none is chosen.
      where = id || connection.github_account?.trim();
      break;
    default:
      where = id;
  }
  return where ? `${label}, ${where}` : label;
}

/** The line under "Reconnect needed", from the stored reason. */
export function reconnectReasonLine(reason: ConnectionReconnectReason | null | undefined, label: string): string {
  switch (reason) {
    case "expired":
      return "The sign-in expired.";
    case "refresh_failed":
      return "PersonPress could not renew the sign-in.";
    case "signed_out":
      return `${label} signed PersonPress out.`;
    default:
      return `Sign in to ${label} again to keep posting.`;
  }
}

/** The line under "Missing permission", naming what was not allowed. */
export function missingPermissionLine(missing: string[] | undefined): string {
  const names = (missing ?? []).filter((name) => name.trim().length > 0);
  if (names.length === 0) return "A permission PersonPress needs was not allowed.";
  return `Not allowed yet: ${names.join(", ")}.`;
}

export const OTHER_YOUTUBE_MAY_RECONNECT =
  "If another client uses the same Google account, its YouTube connection may need reconnecting.";

/** Ending this connection ends its access at Google while another client of this person has YouTube too. */
export function endsAccessBesideOtherClient(connection: PlatformConnectionStatus): boolean {
  return (
    connection.platform === "youtube" &&
    connection.connected &&
    !!connection.youtube_on_other_client &&
    !connection.channel_shared
  );
}

/** What a disconnect removes, for the ConfirmDialog consequences list. */
export function disconnectConsequences(connection: PlatformConnectionStatus): string[] {
  const label = platformLabel(connection.platform);
  if (connection.platform === "youtube") {
    return [
      "Scheduled posts to YouTube will not go out.",
      connection.channel_shared
        ? "Another client uses this channel, so PersonPress keeps its access at Google for that client."
        : "PersonPress gives up its access at Google at once, and deletes the access token, the channel name and your made for kids answer.",
      "Shorts already on YouTube stay there.",
      ...(endsAccessBesideOtherClient(connection) ? [OTHER_YOUTUBE_MAY_RECONNECT] : []),
    ];
  }
  const credential =
    connection.platform === "wordpress" && connection.connected_via !== "wordpress-com"
      ? "The application password is deleted from PersonPress."
      : connection.platform === "webflow"
        ? "The API token is deleted from PersonPress."
        : "The access token is deleted from PersonPress.";
  const lines = [`Scheduled posts to ${label} will not go out.`, credential];
  if (connection.platform === "github_pages") {
    lines.push("The PersonPress app stays installed on GitHub until you remove it there.");
  }
  return lines;
}

/** A sign-in that ends within this many days gets a warning on its card. */
export const EXPIRY_WARNING_DAYS = 14;

/**
 * The day a healthy sign-in expires ("3 Feb"), when that is within
 * EXPIRY_WARNING_DAYS from `now`; null when it is further off, past, or unknown.
 */
export function expiryWarningDate(tokenExpiresAt: string | null | undefined, now: Date = new Date()): string | null {
  if (!tokenExpiresAt) return null;
  const expires = new Date(tokenExpiresAt);
  const ms = expires.getTime() - now.getTime();
  if (Number.isNaN(ms) || ms <= 0 || ms > EXPIRY_WARNING_DAYS * 24 * 60 * 60 * 1000) return null;
  return expires.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}
