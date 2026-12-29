/**
 * What a scheduled article waits for, and what became of a lost time. The
 * publishing card, the Blog list, the Calendar and the Campaign page share it.
 */
import { formatScheduledDetail } from "@/lib/status";
import type { Article, UnscheduledReason } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

/** The server publishes due articles every minute: after this long, something is wrong. */
export const LATE_AFTER_MS = 10 * 60_000;

/**
 * Whether its Campaign lets an article go out: `free` (or it has none),
 * held until it is approved, stopped because it was rejected, or not known.
 */
export type ArticleGate = "free" | "needs_review" | "rejected" | "unknown";

export function articleGate(article: Pick<Article, "campaign_id" | "campaign_status">): ArticleGate {
  if (!article.campaign_id || article.campaign_status === null) return "free";
  switch (article.campaign_status) {
    case undefined:
      return "unknown";
    case "pending_approval":
      return "needs_review";
    case "rejected":
      return "rejected";
    default:
      return "free";
  }
}

/** Where a server time stands: still ahead, just reached, or well past. Null for a missing or invalid one. */
export function timeState(iso: string | null | undefined, now: number): "ahead" | "due" | "late" | null {
  const left = iso ? asUtcDate(iso).getTime() - now : NaN;
  if (Number.isNaN(left)) return null;
  if (left > 0) return "ahead";
  return -left > LATE_AFTER_MS ? "late" : "due";
}

/** The server looks for what is due every minute; ask soon after the time. */
const DUE_POLL_MS = 15_000;
/** What is late waits for something else: ask less often. */
const LATE_POLL_MS = 60_000;
const MAX_POLL_MS = 5 * 60_000;

/** How long an open page waits before asking whether what was due at this time went out; false without a time. */
export function nextLookDelay(iso: string | null | undefined, now: number): number | false {
  switch (timeState(iso, now)) {
    case "ahead":
      return Math.min(asUtcDate(iso!).getTime() - now + 5_000, MAX_POLL_MS);
    case "due":
      return DUE_POLL_MS;
    case "late":
      return LATE_POLL_MS;
    default:
      return false;
  }
}

const LOST_TIME: Record<Exclude<UnscheduledReason, "by_hand">, { article: string; campaign: string }> = {
  time_passed: {
    article: "Its time passed before its Campaign was approved, so it did not go out. Choose a new time or publish it.",
    campaign: "The Blog did not go out: its time passed before you approved. Choose a new time or publish it.",
  },
  campaign_rejected: {
    article: "It lost its time because its Campaign was rejected.",
    campaign: "The Blog lost its time because this Campaign was rejected.",
  },
  blog_removed: {
    article: "It lost its time because the blog was removed from its Campaign.",
    campaign: "The Blog lost its time because the article was removed from this Campaign.",
  },
  empty: {
    article: "It was empty when its time came, so it did not go out. Write something, then publish or schedule it.",
    campaign: "The Blog was empty when its time came, so it did not go out.",
  },
};

/** One sentence on why a time was lost; null when somebody took it away by hand, or nothing was lost. */
export function lostTimeText(
  reason: string | null | undefined,
  subject: "article" | "campaign",
): string | null {
  return reason && Object.hasOwn(LOST_TIME, reason) ? LOST_TIME[reason as keyof typeof LOST_TIME][subject] : null;
}

/** Whether two server times are the same moment. */
export function isSameTime(a: string | null | undefined, b: string | null | undefined): boolean {
  return !!a && !!b && asUtcDate(a).getTime() === asUtcDate(b).getTime();
}

/**
 * What approving a held Campaign does with its times. A time that is still
 * ahead stays; one that has passed is removed, and nothing is published late.
 * `several`: the posts have more than one time, and `postsAt` is the first.
 */
export function heldTimesText(
  { postsAt, blogAt, several = false }: { postsAt: string | null; blogAt: string | null; several?: boolean },
  now: number = Date.now(),
): string | null {
  if (postsAt && several) {
    const first = [postsAt, blogAt].filter((at): at is string => !!at).sort((a, b) => asUtcDate(a).getTime() - asUtcDate(b).getTime())[0];
    return timeState(first, now) === "ahead"
      ? `Everything keeps its time, the first ${formatScheduledDetail(first)}. Nothing goes out until you approve.`
      : `Its first time, ${formatScheduledDetail(first)}, has passed. Approving does not publish what is late: choose a new time for it after you approve.`;
  }
  const together = isSameTime(postsAt, blogAt);
  const waits = [
    postsAt && { what: "The posts", stays: "stay", at: postsAt },
    blogAt && !together && { what: "The Blog", stays: "stays", at: blogAt },
  ].filter((w): w is { what: string; stays: string; at: string } => !!w);
  const ahead = waits.filter((w) => timeState(w.at, now) === "ahead");
  const passed = waits.filter((w) => !ahead.includes(w));
  if (waits.length === 0) return null;
  if (waits.length === 1) {
    const at = formatScheduledDetail(waits[0].at);
    const blogOnly = !postsAt;
    return ahead.length === 1
      ? `${blogOnly ? "The Blog" : "It"} stays scheduled for ${at}, but will not go out until you approve ${blogOnly ? "this Campaign" : "it"}.`
      : `${blogOnly ? "The Blog's" : "Its"} time, ${at}, has passed. Approving now does not publish it: choose a new time after you approve.`;
  }
  const kept = ahead.map((w) => `${w.what} ${w.stays} scheduled for ${formatScheduledDetail(w.at)}`);
  return [
    kept.length > 0 && `${kept.join(". ")}. Nothing goes out until you approve.`,
    passed.length === 2
      ? "Both times have passed. Approving now does not publish anything: choose a new time after you approve."
      : passed.length === 1 &&
        `${passed[0].what} missed the time, ${formatScheduledDetail(passed[0].at)}: approving does not publish ${
          passed[0].stays === "stay" ? "them" : "it"
        }, so choose a new time after you approve.`,
  ]
    .filter(Boolean)
    .join(" ");
}
