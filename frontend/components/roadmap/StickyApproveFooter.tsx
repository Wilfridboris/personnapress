"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { APIError, roadmapsApi } from "@/lib/api";
import { getPlatformInfo } from "./PostCard";
import { formatClockTime, formatDayLabel, isSchedulable, postTime } from "./planDates";
import type { RoadmapCampaignSummary } from "@/lib/types";

const APPROVE_ERROR_COPY: Record<string, string> = {
  ALREADY_APPROVED: "This plan is already scheduled.",
  ROADMAP_NOT_READY: "This plan is not ready yet.",
};
const APPROVE_FALLBACK_ERROR = "We could not schedule this plan. Try again.";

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

function sortedTimes(posts: RoadmapCampaignSummary[]): Date[] {
  return posts
    .map(postTime)
    .filter((t): t is Date => t !== null)
    .sort((x, y) => x.getTime() - y.getTime());
}

export const CONNECT_TO_SCHEDULE_COPY = "Connect an account or blog to schedule these posts.";
export const NOTHING_TO_SCHEDULE_COPY = "Nothing left to schedule.";

/**
 * The ready plan's summary: "12 posts: 5 LinkedIn, 7 X. Mon 7 Dec to Fri 11
 * Dec, first at 10:00 AM." plus "2 not scheduled." for schedulable posts with
 * no time. Counts only the posts approve would schedule now.
 */
export function scheduleSummary(campaigns: RoadmapCampaignSummary[]): {
  text: string;
  count: number;
} {
  const waiting = campaigns.filter(isSchedulable);
  const timed = waiting.filter((c) => c.scheduled_for);
  const gaps = waiting.length - timed.length;
  if (timed.length === 0) {
    return { text: waiting.length > 0 ? CONNECT_TO_SCHEDULE_COPY : NOTHING_TO_SCHEDULE_COPY, count: 0 };
  }
  const times = sortedTimes(timed);
  const when =
    timed.length === 1
      ? `${formatDayLabel(times[0])} at ${formatClockTime(times[0])}`
      : `${dayRange(times)}, first at ${formatClockTime(times[0])}`;
  let text = `${plural(timed.length, "post", "posts")}: ${platformBreakdown(timed)}. ${when}.`;
  if (gaps > 0) text += ` ${gaps} not scheduled.`;
  return { text, count: timed.length };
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

function calendarHref(weekStartDate?: string | null): string {
  const month = weekStartDate?.slice(0, 7);
  return month ? `/calendar?month=${month}` : "/calendar";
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
  const [partialResult, setPartialResult] = useState<string | null>(null);
  const approvingRef = useRef(false);
  const barRef = useRef<HTMLDivElement>(null);

  // Toasts sit above this fixed bar while it is on screen.
  useEffect(() => {
    const bar = barRef.current;
    const root = document.documentElement;
    if (!bar) return;
    const update = () => root.style.setProperty("--toast-bottom", `${bar.offsetHeight + 16}px`);
    update();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    observer?.observe(bar);
    return () => {
      observer?.disconnect();
      root.style.removeProperty("--toast-bottom");
    };
  }, []);

  async function handleApprove() {
    if (approvingRef.current) return;
    approvingRef.current = true;
    setIsApproving(true);
    setError(null);
    try {
      // Removed posts are already rejected on the server: nothing to exclude.
      const result = await roadmapsApi.approve(roadmapId, []);
      void queryClient.invalidateQueries({ queryKey: ["roadmap", roadmapId] });
      if (result.unscheduled_count > 0) {
        // Stay on the page so the user sees what was left out.
        setPartialResult(unscheduledMessage(result.scheduled_count, result.unscheduled_count));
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

  return (
    <div
      ref={barRef}
      className="fixed bottom-0 left-0 right-0 z-50 bg-white border-t border-[#E5E5E5] md:left-14 lg:left-60 pb-[env(safe-area-inset-bottom)]"
    >
      <div className="max-w-7xl mx-auto px-8 lg:px-12 py-3 flex items-center justify-between gap-4 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:px-4">
        {isScheduled || partialResult ? (
          <>
            <p className="font-body text-[15px] text-graphite" role="status">
              {partialResult ?? scheduledSummary(campaigns)}
            </p>
            <Link
              href={calendarHref(weekStartDate)}
              className="inline-flex items-center justify-center font-body text-sm text-ink underline underline-offset-2 hover:text-graphite transition-colors min-h-[44px]"
            >
              Open calendar
            </Link>
          </>
        ) : (
          <>
            <p className="font-body text-[15px] text-graphite" role="status" aria-atomic="true">
              {summary.text}
            </p>
            <div className="flex items-center gap-3 max-md:flex-col max-md:items-stretch max-md:gap-2">
              {error && (
                <p className="font-body text-xs text-danger" role="alert">{error}</p>
              )}
              <Button
                type="button"
                variant="primary"
                onClick={handleApprove}
                disabled={isApproving || busy || count === 0}
                className="whitespace-nowrap min-h-[44px] max-md:w-full"
              >
                {isApproving
                  ? "Scheduling..."
                  : count === 0
                    ? "Schedule"
                    : `Schedule ${count} post${count === 1 ? "" : "s"}`}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
