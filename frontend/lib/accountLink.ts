import type { PlatformConnectionStatus } from "@/lib/types";
import { platformName } from "@/lib/publishReadiness";
import { isWebUrl } from "@/components/campaigns/ViewLiveLink";

export interface AccountLink {
  href: string;
  /** "Open @acme on X", "Open your WordPress site". */
  label: string;
}

/** One destination with two names, as on the server: a client connects one of them. */
const WORDPRESS = ["wordpress", "wordpress-com"];

/** A connection by the name the server stores results under. WordPress.com stands in the list as WordPress. */
function nameOf(connection: PlatformConnectionStatus): string {
  return connection.connected_via ?? connection.platform;
}

/**
 * The connected account a post to this platform goes to now, with its name.
 * After a switch between WordPress.com and a WordPress site of its own that is
 * the other one. Null when neither is connected.
 */
export function connectedSite(
  platform: string,
  connections: PlatformConnectionStatus[] | undefined,
): { name: string; connection: PlatformConnectionStatus } | null {
  const names = WORDPRESS.includes(platform) ? [platform, ...WORDPRESS.filter((name) => name !== platform)] : [platform];
  for (const name of names) {
    const connection = connections?.find((c) => c.connected && nameOf(c) === name);
    if (connection) return { name, connection };
  }
  return null;
}

/** Whether both names stand for the same destination. */
export function isSameDestination(a: string, b: string): boolean {
  return a === b || (WORDPRESS.includes(a) && WORDPRESS.includes(b));
}

/** The public page of an account, from its exact name. Only where a name is an address. */
const PROFILE: Record<string, { name: RegExp; href: (name: string) => string }> = {
  x: { name: /^\w{1,15}$/, href: (name) => `https://x.com/${name}` },
  instagram: { name: /^[\w.]{1,30}$/, href: (name) => `https://www.instagram.com/${name}/` },
  threads: { name: /^[\w.]{1,30}$/, href: (name) => `https://www.threads.com/@${name}` },
};

/**
 * Where a person can look whether a post is there: the connected account's own
 * page. Null when the app holds no address for it (LinkedIn, Facebook and
 * Webflow give a name or an id only), so nothing is guessed.
 */
export function accountLink(
  platform: string,
  connections: PlatformConnectionStatus[] | undefined,
): AccountLink | null {
  // The exact one: the other WordPress is not where this post may be.
  const connection = connections?.find((c) => nameOf(c) === platform);
  if (platform === "youtube") {
    if (!connection?.connected) return null;
    // The id of a channel never changes; its handle can.
    const channel = connection.channel_id?.trim() ?? "";
    if (!/^[\w-]+$/.test(channel)) return null;
    return {
      href: `https://www.youtube.com/channel/${channel}`,
      label: `Open ${connection.channel_title?.trim() || "your channel"} on YouTube`,
    };
  }
  const id = connection?.connected ? connection.account_identifier?.trim() : undefined;
  if (!id) return null;
  if (platform === "wordpress" || platform === "wordpress-com") {
    return isWebUrl(id) ? { href: id, label: "Open your WordPress site" } : null;
  }
  if (platform === "github_pages") {
    return /^[\w.-]+\/[\w.-]+$/.test(id) ? { href: `https://github.com/${id}`, label: `Open ${id} on GitHub` } : null;
  }
  const profile = PROFILE[platform];
  const name = id.replace(/^@/, "");
  if (!profile || !profile.name.test(name)) return null;
  return { href: profile.href(name), label: `Open @${name} on ${platformName(platform)}` };
}
