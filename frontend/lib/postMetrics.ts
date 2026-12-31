/**
 * Words and small rules for the Analytics page: what a post is called, which of
 * its numbers it has, and why a number is missing (Story 36-5c).
 *
 * The reasons are those of the backend: `integrations/*metric*.py` and
 * `services/analytics.py`. A new code there needs its text here, and
 * `backend/tests/test_metric_reason_parity.py` fails until it has one.
 */
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { BRAND_NAME } from "@/lib/brand";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { fmt } from "@/lib/formatters";
import { platformName } from "@/lib/publishReadiness";
import { formatScheduledDetail } from "@/lib/status";
import type { PostFormat } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;
/** The backend reads a post for this long (`READING_WINDOW`). */
const READING_DAYS = 90;

function formatLabel(format: string | null | undefined): string | undefined {
  return format && Object.hasOwn(FORMAT_LABELS, format) ? FORMAT_LABELS[format as PostFormat] : undefined;
}

/** "Instagram Reel", "LinkedIn Document"; only the platform for a format this page does not know. */
export function postKind(platform: string, format: string | null | undefined): string {
  const label = formatLabel(format);
  return label ? `${platformName(platform)} ${label}` : platformName(platform);
}

interface PublishedPost {
  post_format?: string | null;
  published_at?: string | null;
}

/** Whether the post went out at least `ms` ago; false when we do not know when it did. */
function isOlderThan(ms: number, post: PublishedPost, now: number): boolean {
  return !!post.published_at && now - asUtcDate(post.published_at).getTime() >= ms;
}

/** A Story is up for 24 hours. After that its link leads nowhere and it gets no new numbers. */
export function isStoryOver(post: PublishedPost, now: number = Date.now()): boolean {
  return post.post_format === "story" && isOlderThan(DAY_MS, post, now);
}

/** "12K impressions", "1 like". Null means "not given" and gives no text; 0 is a real 0. */
export function counted(n: number | null | undefined, one: string, many: string): string | null {
  return n == null ? null : `${fmt(n)} ${n === 1 ? one : many}`;
}

/** The parts of the engagements that the platform gave, in the platform's own words. */
export function engagementParts(post: PostMetricItem): string[] {
  const isThreads = post.platform === "threads";
  return [
    counted(post.latest_likes, "like", "likes"),
    isThreads || post.post_format === "story"
      ? counted(post.latest_comments, "reply", "replies")
      : counted(post.latest_comments, "comment", "comments"),
    // On Threads the API adds the two together.
    isThreads
      ? counted(post.latest_shares, "repost or share", "reposts and shares")
      : counted(post.latest_shares, "share", "shares"),
  ].filter((part): part is string => part !== null);
}

/**
 * The engagements to show as the headline above their parts. Null when the
 * platform's total is lower than the parts it gave: the two would contradict
 * each other, and the parts say more.
 */
export function engagementTotal(total: number | null | undefined, parts: (number | null | undefined)[]): number | null {
  const sum = parts.reduce<number>((all, part) => all + (part ?? 0), 0);
  return total == null || total < sum ? null : total;
}

/** "4.2 s average watch time", "1 min 12 s average watch time". */
export function averageWatch(ms: number | null | undefined): string | null {
  if (ms == null) return null;
  const tenths = Math.round(ms / 100) / 10;
  if (tenths < 60) return `${tenths} s average watch time`;
  const seconds = Math.round(ms / 1000);
  const rest = seconds % 60;
  return `${Math.floor(seconds / 60)} min${rest ? ` ${rest} s` : ""} average watch time`;
}

export function hasNumbers(post: PostMetricItem): boolean {
  return [
    post.latest_impressions,
    post.latest_engagements,
    post.latest_likes,
    post.latest_comments,
    post.latest_shares,
    post.latest_reach,
    post.latest_avg_watch_ms,
  ].some((n) => n != null);
}

/** The API lists no X and no YouTube posts, so the page says it once, for all of them. */
export const NO_NUMBERS_NOTE = `${BRAND_NAME} does not show numbers for X and YouTube posts yet.`;
export const NOT_LISTED_NOTE = `X and YouTube posts are not in this list. ${BRAND_NAME} does not show their numbers yet.`;

interface About {
  /** The platform's display name. */
  p: string;
  /** "Reel", "Story" or "post". */
  kind: string;
  post: PostMetricItem;
  now: number;
}
type Say = (about: About) => string;

interface Reason {
  /** Without any numbers. */
  text: Say;
  /** Next to numbers, where "no numbers" would be wrong. Null for a reason that only a post without a reading has. */
  beside: Say | null;
  /** The link to Connections, for what the reader can fix there. */
  link?: (about: About) => string | null;
  /** Connecting the account again brings new numbers (`FIXED_BY_RECONNECT` in the backend). */
  reconnect?: true;
}

/** The numbers are from an earlier reading than the last one, which gave none. */
export function isFromEarlier({ captured_at: captured, last_checked_at: checked }: PostMetricItem): boolean {
  return !!captured && !!checked && asUtcDate(captured).getTime() < asUtcDate(checked).getTime();
}

const notShared: Say = ({ p, kind }) => `${p} does not share numbers for this ${kind} with ${BRAND_NAME}.`;
const noNewShared: Say = ({ p, kind, post }) =>
  isFromEarlier(post)
    ? `${p} did not share new numbers for this ${kind} with ${BRAND_NAME}.`
    : `${p} did not share every number of this ${kind} with ${BRAND_NAME}.`;
const UNDER_100_OR_DELETED = "That can happen when the Page has fewer than 100 likes, or when the post was deleted.";

/** A reason that a reconnect fixes: the same sentence with numbers and without. */
function fixedByReconnect(text: Say): Reason {
  return {
    text,
    beside: (about) => `${text(about)}${isFromEarlier(about.post) ? "" : " The numbers here may be incomplete."}`,
    link: ({ p }) => `Reconnect ${p}`,
    reconnect: true,
  };
}

/** What kept a finished Story from getting numbers, when it says more than "it ended". */
function storyCause({ post }: About): Reason | null {
  const code = post.last_reason;
  if (!code || !Object.hasOwn(REASONS, code)) return null;
  return REASONS[code].reconnect || code === "not_enough_viewers" ? REASONS[code] : null;
}

export const REASONS: Record<string, Reason> = {
  // The connection: something the reader can fix.
  permission_missing: fixedByReconnect(({ p }) => `${BRAND_NAME} has no permission to read ${p} numbers.`),
  token_expired: fixedByReconnect(({ p }) => `The ${p} connection has expired.`),
  scope_missing: fixedByReconnect(
    ({ p }) =>
      `${BRAND_NAME} is not allowed to read the numbers of this ${p} Company Page. An admin of the page has to reconnect it.`,
  ),
  member_scope_missing: fixedByReconnect(
    ({ p }) => `${p} asks for a new permission before it shares the numbers of personal posts.`,
  ),
  consent_revoked: fixedByReconnect(({ p }) => `${p} does not let ${BRAND_NAME} read the numbers of this account.`),
  not_connected: {
    text: ({ p, kind }) => `${p} is not connected, so ${BRAND_NAME} cannot read the numbers of this ${kind}.`,
    beside: ({ p }) => `${p} is not connected. These are the last numbers.`,
    link: ({ p }) => `Connect ${p}`,
    reconnect: true,
  },
  // Waiting: the numbers can still come.
  no_snapshot: {
    text: ({ p, kind, post, now }) =>
      `This ${kind} has not been checked yet. ` +
      (isNotChecked(post, now) ? `Check that ${p} is connected.` : "The first check comes within about an hour."),
    beside: null,
    link: ({ post, now }) => (isNotChecked(post, now) ? "Open Connections" : null),
  },
  no_data_yet: {
    text: ({ p, kind, post, now }) =>
      isOlderThan(DAY_MS, post, now)
        ? `${p} had no numbers for this ${kind} at the last check. They can still come.`
        : `${p} has no numbers for this ${kind} yet. They can take a few hours.`,
    beside: ({ p, kind }) => `${p} did not give every number of this ${kind} at the last check.`,
  },
  not_enough_viewers: {
    text: ({ p, post, now }) =>
      `${p} gives the numbers of a Story only when at least 5 people have seen it.` +
      (isStoryOver(post, now) ? "" : " They can still come while the Story is up."),
    beside: ({ p }) => `${p} gives all the numbers of a Story only when at least 5 people have seen it.`,
  },
  unknown: {
    text: ({ p }) => `${BRAND_NAME} could not read the numbers from ${p} at the last check. It tries again by itself.`,
    beside: ({ p, post }) =>
      `${BRAND_NAME} could not read ${isFromEarlier(post) ? "new numbers" : "every number"} from ${p} at the last check. It tries again by itself.`,
  },
  // The platform does not give them.
  page_under_100_likes: {
    text: ({ p, kind }) => `${p} gives no numbers for this ${kind}. ${UNDER_100_OR_DELETED}`,
    beside: ({ p, kind }) => `${p} did not give every number of this ${kind} at the last check. ${UNDER_100_OR_DELETED}`,
  },
  reel_stats_unsupported: { text: notShared, beside: noNewShared },
  post_stats_unsupported: { text: notShared, beside: noNewShared },
  metric_unsupported: { text: notShared, beside: noNewShared },
  org_total_only: {
    text: ({ p }) => `${p} gave only the total of the whole page, not the numbers of this post.`,
    beside: ({ p }) => `At the last check ${p} gave only the total of the whole page, not the numbers of this post.`,
  },
  member_metrics_disabled: {
    text: ({ p }) => `${BRAND_NAME} does not read the numbers of personal ${p} posts yet.`,
    beside: ({ p }) => `${BRAND_NAME} does not read new numbers of personal ${p} posts right now.`,
  },
  // Only in readings from before Story 25.2.
  member_post_unsupported: {
    text: ({ p }) => `${p} gave no numbers for this personal post.`,
    beside: ({ p }) => `${p} gave no new numbers for this personal post at the last check.`,
  },
  // Final: there will be no new ones.
  story_ended: {
    text: (about) => {
      const cause = storyCause(about);
      return `This Story ended before its numbers were ready.${cause ? ` ${cause.text(about)}` : ""}`;
    },
    beside: () => "These are the last numbers of this Story.",
    // The next Story fails the same way until this is fixed.
    link: (about) => storyCause(about)?.link?.(about) ?? null,
  },
  post_unknown: {
    text: ({ p, kind }) => `${BRAND_NAME} did not get the details of this ${kind} from ${p}, so it cannot read its numbers.`,
    beside: null,
  },
  too_old: {
    text: () => `${BRAND_NAME} reads a post for ${READING_DAYS} days. This one is older, and it has no numbers.`,
    beside: () => `These are the last numbers. ${BRAND_NAME} reads a post for ${READING_DAYS} days.`,
  },
};

// For no reason at all, and for a code from a newer backend.
const noNumbersNow: Say = ({ p, kind }) => `There are no ${p} numbers for this ${kind} right now.`;
const noNewNumbersNow: Say = ({ p, kind }) => `There are no new ${p} numbers for this ${kind} right now.`;
const OTHER_REASON: Reason = { text: noNumbersNow, beside: noNewNumbersNow };

/** After about an hour every connected post has its first reading; two hours without one is a problem. */
function isNotChecked(post: PostMetricItem, now: number): boolean {
  return !post.published_at || isOlderThan(2 * HOUR_MS, post, now);
}

const WAITING = new Set(["no_snapshot", "no_data_yet", "unknown"]);
/** Their texts say "the last numbers", so no date is added. */
const LAST_NUMBERS = new Set(["story_ended", "too_old", "not_connected"]);

/**
 * The reason to explain. A Story that is over and a post past the reading
 * window get no new numbers, so waiting or connecting again does not help them.
 */
function reasonCode(post: PostMetricItem, now: number): string | null {
  const code = post.unavailable_reason;
  const last = isStoryOver(post, now)
    ? "story_ended"
    : isOlderThan(READING_DAYS * DAY_MS, post, now)
      ? "too_old"
      : null;
  if (!last) return code;
  if (!code) return hasNumbers(post) ? null : last;
  return WAITING.has(code) || (Object.hasOwn(REASONS, code) && REASONS[code].reconnect) ? last : code;
}

/** The number that Facebook never gives us for this format, next to the ones it gave. */
function facebookGap({ p, post }: About): string | null {
  if (post.platform !== "facebook_page") return null;
  if (post.post_format === "reel" && post.latest_impressions == null) {
    return `${p} does not give ${BRAND_NAME} the impressions of this Reel.`;
  }
  if (post.post_format === "story" && post.latest_impressions != null && post.latest_engagements == null) {
    return `${BRAND_NAME} reads only the impressions of ${p} Stories.`;
  }
  return null;
}

function about(post: PostMetricItem, now: number): About {
  const kind = post.post_format === "reel" || post.post_format === "story" ? FORMAT_LABELS[post.post_format] : "post";
  return { p: platformName(post.platform), kind, post, now };
}

/**
 * What to say about a post's missing, old or incomplete numbers, and the link
 * to Connections when that fixes it. Null when there is nothing to explain.
 */
export function numbersNote(post: PostMetricItem, now: number = Date.now()): { text: string; link: string | null } | null {
  const it = about(post, now);
  const code = reasonCode(post, now);
  const reason = code === null ? null : Object.hasOwn(REASONS, code) ? REASONS[code] : OTHER_REASON;

  if (!hasNumbers(post)) return { text: (reason?.text ?? noNumbersNow)(it), link: reason?.link?.(it) ?? null };

  const gap = facebookGap(it);
  if (!code || !reason) {
    const noImpressions =
      post.platform === "facebook_page" && post.latest_engagements != null && post.latest_impressions == null;
    const text = gap ?? (noImpressions ? `${it.p} gave no impressions for this ${it.kind}.` : null);
    return text ? { text, link: null } : null;
  }

  // The gap is there on every reading, so it explains more than what went wrong
  // on the last one, except when the numbers stopped for good or until a reconnect.
  const isLast = LAST_NUMBERS.has(code);
  const lines = [
    gap && !reason.reconnect && !isLast ? null : (reason.beside ?? noNewNumbersNow)(it),
    !isLast && isFromEarlier(post) ? `The numbers here are from ${formatScheduledDetail(post.captured_at)}.` : null,
    gap,
  ];
  return { text: lines.filter(Boolean).join(" "), link: reason.link?.(it) ?? null };
}

export interface ConnectionProblem {
  platform: string;
  text: string;
  /** Said to a reader who has just fixed it, while the old reading still shows. */
  after: string;
  link: string;
}

/**
 * One for each platform whose posts get no new numbers until it is connected
 * again. `posts` come newest first, so the newest post names the problem.
 * A platform that is not connected is left out: somebody disconnected it, so
 * only its rows say so.
 */
export function connectionProblems(posts: PostMetricItem[], now: number = Date.now()): ConnectionProblem[] {
  const problems = new Map<string, ConnectionProblem>();
  for (const post of posts) {
    const code = reasonCode(post, now);
    if (!code || code === "not_connected" || problems.has(post.platform) || !Object.hasOwn(REASONS, code) || !REASONS[code].reconnect) continue;
    const it = about(post, now);
    const link = REASONS[code].link?.(it) ?? "Open Connections";
    problems.set(post.platform, {
      platform: post.platform,
      link,
      after: "Already reconnected? New numbers come within about an hour.",
      text: `${REASONS[code].text(it)} New numbers stop until you reconnect.`,
    });
  }
  return [...problems.values()];
}
