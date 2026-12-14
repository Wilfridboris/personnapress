"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useStickyFooter } from "@/hooks/useStickyFooter";
import { APIError, roadmapsApi } from "@/lib/api";
import { getPlatformInfo } from "./PostCard";
import { dateFromKey, formatClockTime, formatDayLabel, isSchedulable, localDateKey, postTime } from "./planDates";
import { willBeLeftOut } from "./postFormat";
import type { RoadmapApproveResponse, RoadmapCampaignSummary, RoadmapUnscheduledPost } from "@/lib/types";

const APPROVE_ERROR_COPY: Record<string, string> = {
  ALREADY_APPROVED: "This week plan is already scheduled.",
  ROADMAP_NOT_READY: "This week plan is not ready yet.",
};
const APPROVE_FALLBACK_ERROR = "We could not schedule this week plan. Try again.";

interface StickyApproveFooterProps {
  roadmapId: string;
  /** Every post of the plan, as the server preview returns them. */
  campaigns: RoadmapCampaignSummary[];
  weekStartDate?: string | null;
  /** The plan is approved: show the read-only scheduled footer. */
  isScheduled?: boolean;
  /** A remove or restore is in flight: the count may be about to change. */
  busy?: boolean;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "5 LinkedIn, 7 X": counts per platform in a fixed order. */
function platformBreakdown(posts: RoadmapCampaignSummary[]): string {
  const counts = new Map<string, number>();
  for (const post of posts) {
    const label = getPlatformInfo(post).label;
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return PLATFORM_ORDER.filter((label) => counts.has(label))
    .map((label) => {
      const n = counts.get(label)!;
      return label === "Blog" ? plural(n, "blog article", "blog articles") : `${n} ${label}`;
    })
    .join(", ");
}

const PLATFORM_ORDER = ["Blog", "LinkedIn", "X", "Facebook", "Instagram"];

/** "Mon 7 Dec to Fri 11 Dec", or one day when they share it. */
function dayRange(times: Date[]): string {
  const first = times[0];
  const last = times[times.length - 1];
  const a = formatDayLabel(first);
  const b = formatDayLabel(last);
  return a === b ? a : `${a} to ${b}`;
}

const DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/**
 * "Mon to Fri" from the first to the last day, or one day ("Wed"). When the
 * days span more than 6 days, or the first and last share a weekday, day
 * names alone would mislead: "Mon 14 Dec to Mon 21 Dec".
 */
function dayNameRange(times: Date[]): string {
  const firstKey = localDateKey(times[0]);
  const lastKey = localDateKey(times[times.length - 1]);
  if (firstKey === lastKey) return DAY_NAMES[times[0].getDay()];
  const spanDays = Math.round((dateFromKey(lastKey).getTime() - dateFromKey(firstKey).getTime()) / 86_400_000);
  const first = times[0];
  const last = times[times.length - 1];
  if (spanDays > 6 || first.getDay() === last.getDay()) {
    return `${formatDayLabel(first)} to ${formatDayLabel(last)}`;
  }
  return `${DAY_NAMES[first.getDay()]} to ${DAY_NAMES[last.getDay()]}`;
}

/** "9:00 AM" when every post shares the time, else "9:00 AM to 5:00 PM" (local). */
function timeRange(times: Date[]): string {
  const minutes = times.map((t) => t.getHours() * 60 + t.getMinutes());
  const earliest = times[minutes.indexOf(Math.min(...minutes))];
  const latest = times[minutes.indexOf(Math.max(...minutes))];
  const a = formatClockTime(earliest);
  const b = formatClockTime(latest);
  return a === b ? a : `${a} to ${b}`;
}

function sortedTimes(posts: RoadmapCampaignSummary[]): Date[] {
  return posts
    .map(postTime)
    .filter((t): t is Date => t !== null)
    .sort((x, y) => x.getTime() - y.getTime());
}

export const CONNECT_TO_SCHEDULE_COPY = "Connect an account or blog to schedule these posts.";
export const NOTHING_TO_SCHEDULE_COPY = "Nothing left to schedule.";

/** "1 post is not ready and will not be scheduled." */
export function notReadyLine(n: number): string | null {
  if (n <= 0) return null;
  return n === 1
    ? "1 post is not ready and will not be scheduled."
    : `${n} posts are not ready and will not be scheduled.`;
}

/**
 * The ready plan's summary: "12 posts: 5 LinkedIn, 7 X, Mon to Fri, 9:00 AM",
 * plus "2 not scheduled." for schedulable posts with no time. Counts only the
 * posts approve would schedule now: a timed post whose format takes a video
 * that is missing, processing or unfit (`willBeLeftOut`) is left out of the
 * count and the summary, and `notReady` says how many there are.
 */
export function scheduleSummary(campaigns: RoadmapCampaignSummary[]): {
  text: string;
  count: number;
  /** "1 post is not ready and will not be scheduled.", or null. */
  notReady: string | null;
} {
  const waiting = campaigns.filter(isSchedulable);
  const withTime = waiting.filter((c) => c.scheduled_for);
  const timed = withTime.filter((c) => !willBeLeftOut(c));
  const notReady = notReadyLine(withTime.length - timed.length);
  const gaps = waiting.length - withTime.length;
  if (timed.length === 0) {
    const text =
      withTime.length > 0 || waiting.length === 0 ? NOTHING_TO_SCHEDULE_COPY : CONNECT_TO_SCHEDULE_COPY;
    return { text, count: 0, notReady };
  }
  const times = sortedTimes(timed);
  let text = [
    `${plural(timed.length, "post", "posts")}: ${platformBreakdown(timed)}`,
    dayNameRange(times),
    timeRange(times),
  ].join(", ");
  if (gaps > 0) text += `. ${gaps} not scheduled.`;
  return { text, count: timed.length, notReady };
}

/** The approved plan's line: "Scheduled. 12 posts go out Mon 7 Dec to Fri 11 Dec." */
export function scheduledSummary(campaigns: RoadmapCampaignSummary[]): string {
  const going = campaigns.filter((c) => c.scheduled_for && c.status === "approved");
  if (going.length === 0) return "Scheduled.";
  const verb = going.length === 1 ? "goes out" : "go out";
  return `Scheduled. ${plural(going.length, "post", "posts")} ${verb} ${dayRange(sortedTimes(going))}.`;
}

/** The footer line after an approve that left posts without a job. */
export function unscheduledMessage(scheduled: number, unscheduled: number): string {
  const done = `${scheduled} post${scheduled === 1 ? "" : "s"} scheduled.`;
  const left =
    unscheduled === 1
      ? "1 post was not scheduled because its account or blog is not connected."
      : `${unscheduled} posts were not scheduled because their account or blog is not connected.`;
  return `${done} ${left}`;
}

/** What approve left out, shown in the footer until the page is left. */
export interface ApproveResult {
  /** Posts approve scheduled. */
  scheduled: number;
  /** One line per post with a reason: "Instagram, Wed: Reels need a vertical video (9:16)." Links to its Campaign. */
  items: { id: string; text: string; where: string | null }[];
  /** Posts left out with no reason given: their account or blog is not connected. */
  unconnected: number;
}

/** "Instagram, Wed", from the post as the page showed it before approve. */
function unscheduledWhere(post: RoadmapCampaignSummary | undefined): string | null {
  if (!post) return null;
  const time = postTime(post);
  return time ? `${getPlatformInfo(post).label}, ${DAY_NAMES[time.getDay()]}` : getPlatformInfo(post).label;
}

/**
 * The approve response's left-out posts. The `unscheduled` list carries a
 * reason per post (a video that is missing, not ready or does not fit);
 * `unscheduled_count` counts the other ones, with no connected account or
 * blog. The two never overlap.
 */
export function approveResult(
  result: Pick<RoadmapApproveResponse, "scheduled_count" | "unscheduled_count"> & {
    unscheduled?: RoadmapUnscheduledPost[];
  },
  campaigns: RoadmapCampaignSummary[]
): ApproveResult | null {
  const list = result.unscheduled ?? [];
  const unconnected = Math.max(0, result.unscheduled_count ?? 0);
  if (list.length === 0 && unconnected === 0) return null;
  const byId = new Map(campaigns.map((c) => [c.id, c]));
  const scheduled = result.scheduled_count ?? 0;
  return {
    scheduled,
    items: list.map((u) => {
      const where = unscheduledWhere(byId.get(u.campaign_id));
      const reason = u.reason?.trim() || "It could not be scheduled.";
      return { id: u.campaign_id, where, text: where ? `${where}: ${reason}` : reason };
    }),
    unconnected,
  };
}

/** "3 posts were not scheduled." */
export function notScheduledTitle(n: number): string {
  return n === 1 ? "1 post was not scheduled." : `${n} posts were not scheduled.`;
}

function calendarHref(weekStartDate?: string | null): string {
  const month = weekStartDate?.slice(0, 7);
  return month ? `/calendar?month=${month}` : "/calendar";
}

function CalendarLink({ weekStartDate }: { weekStartDate?: string | null }) {
  return (
    <Link
      href={calendarHref(weekStartDate)}
      className="inline-flex shrink-0 items-center justify-center font-body text-sm text-ink underline underline-offset-2 hover:text-graphite transition-colors min-h-[44px]"
    >
      Open calendar
    </Link>
  );
}

/** After approve: what was scheduled, then each post left out and why. */
function LeftOutSummary({ result }: { result: ApproveResult }) {
  if (result.items.length === 0) {
    return (
      <p className="font-body text-[15px] text-graphite" role="status">
        {unscheduledMessage(result.scheduled, result.unconnected)}
      </p>
    );
  }
  const total = result.items.length + result.unconnected;
  return (
    <div className="min-w-0 flex-1 flex flex-col gap-2">
      <p className="font-body text-[15px] text-graphite">{`${plural(result.scheduled, "post", "posts")} scheduled.`}</p>
      <InlineAlert tone="act" title={notScheduledTitle(total)} live>
        <ul className="m-0 p-0 list-none flex flex-col gap-1 max-h-[30vh] overflow-y-auto">
          {result.items.map((item) => (
            <li key={item.id} className="flex flex-wrap items-baseline gap-x-3">
              <span>{item.text}</span>
              <Link
                href={`/campaigns/${item.id}`}
                aria-label={item.where ? `Open ${item.where} post` : "Open post"}
                className="inline-flex items-center min-h-[44px] md:min-h-0 font-body text-sm text-ink underline underline-offset-2 hover:text-graphite"
              >
                Open
              </Link>
            </li>
          ))}
          {result.unconnected > 0 && (
            <li>
              {result.unconnected === 1
                ? "1 more: its account or blog is not connected."
                : `${result.unconnected} more: their account or blog is not connected.`}
            </li>
          )}
        </ul>
      </InlineAlert>
    </div>
  );
}

export function StickyApproveFooter({
  roadmapId,
  campaigns,
  weekStartDate,
  isScheduled = false,
  busy = false,
}: StickyApproveFooterProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [isApproving, setIsApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [partialResult, setPartialResult] = useState<ApproveResult | null>(null);
  const approvingRef = useRef(false);
  // Toasts sit above this fixed bar while it is on screen.
  const barRef = useStickyFooter();

  async function handleApprove() {
    if (approvingRef.current) return;
    approvingRef.current = true;
    setIsApproving(true);
    setError(null);
    try {
      // The posts as shown before approve: the left-out list names their platform and day.
      const shown = campaigns;
      // Removed posts are already rejected on the server: nothing to exclude.
      const result = await roadmapsApi.approve(roadmapId, []);
      void queryClient.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
      // Approving schedules the week's Campaigns: the Dashboard and Content list change.
      void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      const leftOut = approveResult(result, shown);
      if (leftOut) {
        // Stay on the page so the user sees what was left out.
        setPartialResult(leftOut);
        return;
      }
      router.push(calendarHref(weekStartDate));
    } catch (err: unknown) {
      const code = err instanceof APIError ? err.code : "";
      setError(
        APPROVE_ERROR_COPY[code] ??
          (err instanceof APIError && err.message ? err.message : APPROVE_FALLBACK_ERROR)
      );
      if (code === "ALREADY_APPROVED" || code === "ROADMAP_NOT_READY") {
        // The plan changed under this page: show its current state.
        void queryClient.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
      }
      approvingRef.current = false;
      setIsApproving(false);
    }
  }

  const summary = scheduleSummary(campaigns);
  const count = summary.count;

  // z-40: under the kit Dialog (z-50), so the post editor sheet covers this bar.
  return (
    <div
      ref={barRef}
      data-sticky-bar="bottom"
      className="fixed bottom-0 left-0 right-0 z-40 bg-white border-t border-border md:left-14 lg:left-60 pb-[env(safe-area-inset-bottom)]"
    >
      <div className="max-w-7xl mx-auto px-8 lg:px-12 py-3 flex items-center justify-between gap-4 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:px-4">
        {partialResult ? (
          <>
            <LeftOutSummary result={partialResult} />
            <CalendarLink weekStartDate={weekStartDate} />
          </>
        ) : isScheduled ? (
          <>
            <p className="font-body text-[15px] text-graphite" role="status">
              {scheduledSummary(campaigns)}
            </p>
            <CalendarLink weekStartDate={weekStartDate} />
          </>
        ) : (
          <>
            <p className="font-body text-[15px] text-graphite" role="status" aria-atomic="true">
              {summary.text}
              {summary.notReady && <span className="block">{summary.notReady}</span>}
            </p>
            <div className="flex flex-col items-end gap-2 max-md:items-stretch">
              {error && (
                <InlineAlert tone="danger" className="py-2">
                  {error}
                </InlineAlert>
              )}
              <Button
                type="button"
                variant="primary"
                onClick={handleApprove}
                loading={isApproving}
                loadingLabel="Scheduling"
                disabled={busy || count === 0}
                className="whitespace-nowrap min-h-[44px] max-md:w-full"
              >
                {count === 0 ? "Schedule" : `Schedule ${count} post${count === 1 ? "" : "s"}`}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
