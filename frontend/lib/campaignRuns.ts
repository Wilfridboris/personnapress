/**
 * When the posts of a Campaign go out: all at one time, or each at its own
 * (Story 36-6b). The Blog has its own time on its article and is named next to
 * the posts, never inside a run.
 */
import { platformName, SOCIAL_PLATFORMS } from "@/lib/publishReadiness";
import { formatScheduledDetail } from "@/lib/status";
import { isBeingSent, isPublishJobOpen } from "@/lib/publishJob";
import type { APIError } from "@/lib/api";
import type { Campaign, ScheduleRun } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

/** The Blog as a publish destination. */
export const BLOG = "headless";

/** Two times in the same minute are one time, as on the server. */
function minuteOf(iso: string): number {
  return Math.floor(asUtcDate(iso).getTime() / 60_000);
}

export function isSameMinute(a: string | null | undefined, b: string | null | undefined): boolean {
  return !!a && !!b && minuteOf(a) === minuteOf(b);
}

/** The times at which posts still go out, the next first. An older server names only the first one. */
export function scheduleRuns(
  campaign: Pick<Campaign, "scheduled_at" | "scheduled_platforms" | "schedule_runs">,
): ScheduleRun[] {
  if (campaign.schedule_runs && campaign.schedule_runs.length > 0) return campaign.schedule_runs;
  return campaign.scheduled_at
    ? [{ scheduled_at: campaign.scheduled_at, platforms: campaign.scheduled_platforms ?? null }]
    : [];
}

/** False when nobody knows which posts go out at one of the times. */
export function runsAreKnown(runs: ScheduleRun[]): boolean {
  return runs.every((run) => run.platforms !== null);
}

/** The time a post still goes out at; null when it does not wait for one. */
export function waitingTime(runs: ScheduleRun[], platform: string): string | null {
  const run = runs.find(({ platforms }) => platforms?.length === 0 || platforms?.includes(platform));
  return run?.scheduled_at ?? null;
}

/**
 * Whether a post still waits for its time; undefined when nobody knows which
 * posts do. The page and the post cards ask it before they offer a retry.
 */
export function postWaits(runs: ScheduleRun[] | undefined, platform: string): boolean | undefined {
  return runs && runsAreKnown(runs) ? waitingTime(runs, platform) !== null : undefined;
}

/** Key for "every connected platform", which has no names. */
const ALL = "*";

/** The times as the person last saw them. */
export interface KnownTimes {
  /** The time of each post that waits, and of the Blog. */
  times: Readonly<Record<string, string>>;
  /** The posts that were out, had failed or had no answer by then: that explains no time that goes later. */
  settled: readonly string[];
}

export const NO_TIMES: KnownTimes = { times: {}, settled: [] };

export function knownTimes(campaign: Campaign): KnownTimes {
  const posts = scheduleRuns(campaign).flatMap(({ scheduled_at, platforms }) =>
    (platforms?.length ? platforms : [ALL]).map((p) => [p, scheduled_at] as const),
  );
  const blogAt = campaign.article_scheduled_at;
  return {
    times: Object.fromEntries([...posts, ...(blogAt ? [[BLOG, blogAt] as const] : [])]),
    settled: [
      ...(campaign.published_platforms ?? []),
      ...(campaign.failed_platforms ?? []),
      ...(campaign.unknown_result_platforms ?? []),
    ],
  };
}

/** A publish runs, and nobody says for which posts: an older server, or one for "every platform". */
function sendsUnnamed(campaign: Campaign): boolean {
  return !campaign.publishing_platforms?.length && isPublishJobOpen(campaign.publish_job);
}

/**
 * Whose time somebody else changed since `known` was read. A post that went
 * out, or is being sent, lost its time by itself: that is no change.
 */
export function changedTimes(known: KnownTimes, campaign: Campaign): string[] {
  const now = knownTimes(campaign);
  const sent = new Set([
    ...(campaign.publishing_platforms ?? []),
    ...now.settled.filter((p) => !known.settled.includes(p)),
    ...(campaign.article_status === "published" ? [BLOG] : []),
  ]);
  const unnamed = sendsUnnamed(campaign);
  const timeIn = (times: KnownTimes["times"], p: string) => times[p] ?? (p === BLOG ? undefined : times[ALL]);
  return [...new Set([...Object.keys(known.times), ...Object.keys(now.times)])].filter((p) => {
    const at = timeIn(now.times, p);
    if (at) return !isSameMinute(timeIn(known.times, p), at);
    return !sent.has(p) && (p === BLOG || !(unnamed || (p === ALL && sent.size > 0)));
  });
}

export function timesChanged(known: KnownTimes, campaign: Campaign): boolean {
  return changedTimes(known, campaign).length > 0;
}

/** What those posts have now: "LinkedIn Post is now set for Wed 30 Dec 2026, 6:00 PM. The Blog has no time any more." */
export function changedText(changed: string[], campaign: Campaign, nameOf: (platform: string) => string): string {
  const { times } = knownTimes(campaign);
  const posts = changed.filter((p) => p !== BLOG);
  const setFor = (platforms: string[], at: string) =>
    `${listNames(platforms.map(nameOf))} ${platforms.length > 1 ? "are" : "is"} now set for ${formatScheduledDetail(at)}.`;
  const sentences: string[] = [];
  if (posts.length > 0 && times[ALL]) {
    sentences.push(`All connected platforms are now set for ${formatScheduledDetail(times[ALL])}.`);
  } else if (posts.includes(ALL)) {
    // It was every platform: only the ones that are named still have a time.
    const runs = scheduleRuns(campaign).map(({ scheduled_at, platforms }) => ({ at: scheduled_at, platforms: platforms ?? [] }));
    if (runs.length === 0) sentences.push("The posts have no time any more.");
    else if (runs.length === 1) {
      const [{ at, platforms }] = runs;
      const names = listNames(platforms.map(nameOf));
      sentences.push(`Now only ${names} ${platforms.length > 1 ? "are" : "is"} set, for ${formatScheduledDetail(at)}.`);
    } else sentences.push(...runs.map(({ at, platforms }) => setFor(platforms, at)));
  } else {
    const moved = scheduleRuns(campaign)
      .map(({ scheduled_at, platforms }) => ({ at: scheduled_at, platforms: (platforms ?? []).filter((p) => posts.includes(p)) }))
      .filter(({ platforms }) => platforms.length > 0);
    sentences.push(...moved.map(({ at, platforms }) => setFor(platforms, at)));
    const lost = posts.filter((p) => !times[p]);
    if (lost.length > 0) {
      sentences.push(`${listNames(lost.map(nameOf))} ${lost.length > 1 ? "have" : "has"} no time any more.`);
    }
  }
  if (changed.includes(BLOG)) {
    sentences.push(times[BLOG] ? `The Blog is now set for ${formatScheduledDetail(times[BLOG])}.` : "The Blog has no time any more.");
  }
  return sentences.join(" ");
}

/** What became of the times the person was changing, once nothing waits any more. */
export function goneText(known: KnownTimes, campaign: Campaign, nameOf: (platform: string) => string): string {
  const posts = Object.keys(known.times).filter((p) => p !== BLOG);
  const sending = (campaign.publishing_platforms ?? []).filter((p) => posts.includes(p) || posts.includes(ALL));
  const settled = knownTimes(campaign).settled.filter((p) => !known.settled.includes(p));
  const live = settled.filter((p) => campaign.published_platforms?.includes(p));
  const blogIsLive = campaign.article_status === "published";
  const unnamed = sendsUnnamed(campaign);
  const lost = [
    ...posts
      .filter((p) => !unnamed && !sending.includes(p) && !settled.includes(p) && !(p === ALL && sending.length > 0))
      .map((p) => (p === ALL ? "The posts" : nameOf(p))),
    ...(known.times[BLOG] && !campaign.article_scheduled_at && !blogIsLive ? ["the Blog"] : []),
  ];
  const names = listNames(lost);
  return (
    [
      sending.length > 0 ? goingOutText(sending.map(nameOf)) : unnamed ? "A post is going out now." : null,
      publishedText(live),
      lost.length > 0
        ? `${names.charAt(0).toUpperCase()}${names.slice(1)} ${lost.length > 1 || lost[0] === "The posts" ? "were" : "was"} unscheduled somewhere else.`
        : null,
      known.times[BLOG] && blogIsLive ? BLOG_IS_LIVE : null,
    ]
      .filter(Boolean)
      .join(" ") || "Nothing waits for a time any more."
  );
}

export const BLOG_IS_LIVE = "The Blog is live already.";

/** What goes out at one time. */
export interface TimeGroup {
  at: string;
  /** Named posts; empty for `all` and `unknown`. */
  platforms: string[];
  /** Whether the posts are named, are every connected platform, or are not known. */
  scope: "named" | "all" | "unknown";
  blog: boolean;
}

/** Every time something goes out, in order, with the Blog at the posts it shares a minute with. */
export function timeGroups(runs: ScheduleRun[], blogAt: string | null | undefined): TimeGroup[] {
  const groups: TimeGroup[] = runs.map(({ scheduled_at, platforms }) => ({
    at: scheduled_at,
    platforms: platforms ?? [],
    scope: platforms === null ? "unknown" : platforms.length === 0 ? "all" : "named",
    blog: false,
  }));
  if (blogAt) {
    const together = groups.find((group) => isSameMinute(group.at, blogAt));
    if (together) together.blog = true;
    else groups.push({ at: blogAt, platforms: [], scope: "named", blog: true });
  }
  return groups.sort((a, b) => asUtcDate(a.at).getTime() - asUtcDate(b.at).getTime());
}

/** "X", "X and LinkedIn", "X, LinkedIn and Threads". */
export function listNames(names: string[]): string {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The subject of a sentence, and whether it takes a plural verb: "The X and LinkedIn posts", "The Blog". */
function subject(platforms: string[], blog: boolean): { text: string; many: boolean } {
  const posts = platforms.filter((p) => SOCIAL_PLATFORMS.has(p)).map(platformName);
  const parts = [
    ...(posts.length > 0 ? [`the ${listNames(posts)} ${posts.length === 1 ? "post" : "posts"}`] : []),
    // A blog on a site of its own is the site: "WordPress".
    ...platforms.filter((p) => !SOCIAL_PLATFORMS.has(p) && p !== BLOG).map(platformName),
    ...(blog || platforms.includes(BLOG) ? ["the Blog"] : []),
  ];
  const text = listNames(parts);
  return { text: text.charAt(0).toUpperCase() + text.slice(1), many: posts.length > 1 || parts.length > 1 };
}

/** "The X post is published.", "The X and LinkedIn posts are published." */
export function publishedText(platforms: string[], blog = false): string | null {
  if (platforms.length === 0 && !blog) return null;
  const { text, many } = subject(platforms, blog);
  return `${text} ${many ? "are" : "is"} published.`;
}

/**
 * Where a Campaign stands when part of it is out and the rest still goes out:
 * "The X post is published. The Instagram post goes out next, Tue 29 Dec 2026,
 * 6:00 PM." Null while nothing went out and nothing failed: the badge says it.
 */
export function progressText(
  { published, failed, blogIsLive, groups }: {
    published: string[];
    failed: string[];
    blogIsLive: boolean;
    groups: TimeGroup[];
  },
  now: number = Date.now(),
): string | null {
  const next = groups[0];
  if (!next && failed.length === 0) return null;
  const out = publishedText(published, blogIsLive);
  if (!out && failed.length === 0) return null;
  const sentences = [out, failed.length > 0 && `${subject(failed, false).text} failed.`];
  if (next) {
    const { text, many } =
      next.scope === "named" ? subject(next.platforms, next.blog) : { text: "The other posts", many: true };
    const at = formatScheduledDetail(next.at);
    sentences.push(
      asUtcDate(next.at).getTime() > now
        ? `${text} ${many ? "go" : "goes"} out next, ${at}.`
        : `${text} ${many ? "were" : "was"} due ${at} and ${many ? "have" : "has"} not gone out yet.`,
    );
  }
  return sentences.filter(Boolean).join(" ");
}

/** "Instagram Reel, Threads Post and Blog lose their times and will not go out." Null when nothing does. */
export function losesTimeText(names: string[]): string | null {
  if (names.length === 0) return null;
  return names.length > 1
    ? `${listNames(names)} lose their times and will not go out.`
    : `${names[0]} loses its time and will not go out.`;
}

/** "The LinkedIn and X posts stay published." */
export function staysPublishedText(platforms: string[], blog = false): string | null {
  if (platforms.length === 0 && !blog) return null;
  const { text, many } = subject(platforms, blog);
  return `${text} ${many ? "stay" : "stays"} published.`;
}

/** What Unschedule can still do for a Campaign, and what it says before it does. */
export interface UnscheduleOutlook {
  /** Something still waits for its time. */
  waits: boolean;
  /** Only the Blog does. */
  blogAlone: boolean;
  /** A post is being sent now. */
  isSending: boolean;
  /** Part is out or on its way: the person is asked first. */
  asks: boolean;
  /** What stays, what cannot be stopped, and what loses its time. */
  text: string;
}

export function unscheduleOutlook(campaign: Campaign, nameOf: (platform: string) => string): UnscheduleOutlook {
  const unknown = campaign.unknown_result_platforms ?? [];
  const blogAt = campaign.article_scheduled_at ?? null;
  const isSending = isBeingSent(campaign);
  // A time a run has gone out at stays as a record, and an older server keeps the time of the one it sends.
  const runs =
    (campaign.status !== "approved" && campaign.status !== "pending_approval") ||
    (isSending && !campaign.schedule_runs?.length)
      ? []
      : scheduleRuns(campaign);
  const stays = staysPublishedText(
    (campaign.published_platforms ?? []).filter((p) => !unknown.includes(p)),
    campaign.article_status === "published",
  );
  const sending = campaign.publishing_platforms ?? [];
  const cannotStop = !isSending
    ? null
    : sending.length > 0
      ? `${listNames(sending.map(nameOf))} ${sending.length === 1 ? "is" : "are"} being sent now and cannot be stopped.`
      : "A post is being sent now and cannot be stopped.";
  const groups = timeGroups(runs, blogAt);
  const loses = groups.some((group) => group.scope !== "named")
    ? `The other posts${blogAt ? " and the Blog" : ""} lose their times and will not go out.`
    : losesTimeText([...groups.flatMap((group) => group.platforms.map(nameOf)), ...(blogAt ? ["Blog"] : [])]);
  return {
    waits: groups.length > 0,
    blogAlone: !!blogAt && runs.length === 0,
    isSending,
    asks: groups.length > 0 && (!!stays || isSending),
    text: [stays, cannotStop, loses].filter(Boolean).join(" "),
  };
}

/** "LinkedIn Post is going out now, so its time stays." */
export function goingOutText(names: string[]): string {
  return names.length > 1
    ? `${listNames(names)} are going out now, so their times stay.`
    : `${names[0]} is going out now, so its time stays.`;
}

/**
 * What the server says about each post when it refuses a schedule; empty when
 * the refusal is not about a post.
 */
export function refusalsByPost(err: APIError): Record<string, string> {
  const { violations, platforms } = err.detail ?? {};
  if (Array.isArray(violations)) {
    return Object.fromEntries(
      (violations as { platform?: unknown; messages?: unknown }[])
        .filter((v) => typeof v?.platform === "string")
        .map((v) => [v.platform as string, Array.isArray(v.messages) ? v.messages.join(" ") : err.message]),
    );
  }
  if (!Array.isArray(platforms)) return {};
  const named = platforms.filter((p): p is string => typeof p === "string");
  // One text for several posts holds the same sentences for each, in this order.
  const sentences = err.message.match(/[^.]+\.(?:\s|$)/g)?.map((s) => s.trim()) ?? [];
  const each = sentences.length / named.length;
  return Object.fromEntries(
    named.map((platform, i) => {
      const own = Number.isInteger(each) ? sentences.slice(i * each, (i + 1) * each).join(" ") : "";
      return [platform, own.includes(platformName(platform)) ? own : err.message];
    }),
  );
}

/** Nothing waits any more: the error code the bar itself gives, with a text that says it all. */
export const TIMES_GONE = "TIMES_GONE";

/** The panel in the publish bar where times are changed. */
export const SCHEDULE_PANEL_ID = "campaign-change-times";
