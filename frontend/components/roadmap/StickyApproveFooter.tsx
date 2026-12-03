"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { APIError, roadmapsApi } from "@/lib/api";

const APPROVE_ERROR_COPY: Record<string, string> = {
  ALREADY_APPROVED: "This plan is already scheduled.",
  ROADMAP_NOT_READY: "This plan is not ready yet.",
};
const APPROVE_FALLBACK_ERROR = "We could not schedule this plan. Try again.";

interface StickyApproveFooterProps {
  roadmapId: string;
  removedIds: Set<string>;
  nonRemovedCount: number;
  publishedCount?: number;
  weekStartDate?: string | null;
  /** The plan is approved: show the read-only scheduled footer. */
  isScheduled?: boolean;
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
  removedIds,
  nonRemovedCount,
  publishedCount = 0,
  weekStartDate,
  isScheduled = false,
}: StickyApproveFooterProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [isApproving, setIsApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [partialResult, setPartialResult] = useState<string | null>(null);
  const approvingRef = useRef(false);

  async function handleApprove() {
    if (approvingRef.current) return;
    approvingRef.current = true;
    setIsApproving(true);
    setError(null);
    try {
      const result = await roadmapsApi.approve(roadmapId, [...removedIds]);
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

  const pendingCount = nonRemovedCount - publishedCount;

  return (
    <div className="fixed bottom-0 left-0 right-0 z-50 bg-white border-t border-[#E5E5E5] md:left-14 lg:left-60 pb-[env(safe-area-inset-bottom)]">
      <div className="max-w-7xl mx-auto px-8 lg:px-12 py-3 flex items-center justify-between gap-4 max-md:flex-col max-md:items-stretch max-md:gap-2 max-md:px-4">
        {isScheduled || partialResult ? (
          <>
            <p className="font-body text-[15px] text-graphite" role="status">
              {partialResult ?? "This plan is scheduled."}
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
            <p
              className="font-body text-[15px] text-graphite"
              aria-live="polite"
              aria-atomic="true"
            >
              {pendingCount} post{pendingCount === 1 ? "" : "s"} to schedule
              {publishedCount > 0 && (
                <span className="text-graphite/60 ml-2">
                  · {publishedCount} already published
                </span>
              )}
            </p>
            <div className="flex items-center gap-3 max-md:flex-col max-md:items-stretch max-md:gap-2">
              {error && (
                <p className="font-body text-xs text-danger" role="alert">{error}</p>
              )}
              <Button
                type="button"
                variant="primary"
                onClick={handleApprove}
                disabled={isApproving || pendingCount === 0}
                className="whitespace-nowrap max-md:w-full max-md:min-h-[44px]"
              >
                {isApproving ? "Scheduling..." : "Approve All & Schedule"}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
