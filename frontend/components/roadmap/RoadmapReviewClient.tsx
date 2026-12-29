"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2 } from "lucide-react";
import Link from "next/link";
import { APIError, campaignsApi, clientsApi, roadmapsApi } from "@/lib/api";
import { removeToast, useUIStore } from "@/lib/stores/useUIStore";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { planDisplayStatus } from "@/lib/status";
import { unknownPlatformOf } from "./PostCard";
import { WeekGrid } from "./WeekGrid";
import { StickyApproveFooter } from "./StickyApproveFooter";
import type {
  RoadmapCampaignSummary,
  RoadmapConfig,
  RoadmapStatusResponse,
} from "@/lib/types";

interface RoadmapReviewClientProps {
  roadmapId: string;
}

type PendingAction = "removing" | "restoring";

export interface ProgressLine {
  label: string;
  done: boolean;
}

const PLAN_SCHEDULED_COPY = "This week plan is already scheduled.";
const PLAN_NOT_READY_COPY = "This week plan is not ready yet.";
const REMOVE_ERROR_COPY = "We could not remove this post. Try again.";
const RESTORE_ERROR_COPY = "We could not restore this post. Try again.";
const LOAD_ERROR_COPY = "We could not load your week plan. Try again.";
export const REMOVED_TOAST_COPY = "Removed from this week plan.";

/** The copy of a PLAN_NOT_EDITABLE refusal: the server message, or by plan state. */
function planNotEditableCopy(err: APIError): string {
  if (err.message === PLAN_SCHEDULED_COPY || err.message === PLAN_NOT_READY_COPY) return err.message;
  return err.detail?.plan_status === "approved" ? PLAN_SCHEDULED_COPY : PLAN_NOT_READY_COPY;
}

function isPlanNotEditable(err: unknown): err is APIError {
  return err instanceof APIError && err.code === "PLAN_NOT_EDITABLE";
}

function hasText(value: string | null | undefined): boolean {
  return !!value && value.trim().length > 0;
}

function writingLine(count: number, platform: string, written: number): ProgressLine {
  return {
    label: `Writing ${count} ${platform} post${count === 1 ? "" : "s"}`,
    done: written >= count,
  };
}

// Lanes in the footer's order: the config count, the row hint and its text field.
const SOCIAL_LANES: {
  platform: string;
  hint: string;
  count: (c: RoadmapConfig) => number;
  text: (c: RoadmapCampaignSummary) => string | null | undefined;
}[] = [
  { platform: "LinkedIn", hint: "linkedin", count: (c) => c.linkedin_count, text: (c) => c.linkedin_post },
  { platform: "X", hint: "x", count: (c) => c.twitter_count, text: (c) => c.x_post },
  { platform: "Facebook", hint: "facebook_page", count: (c) => c.facebook_count, text: (c) => c.facebook_post },
  { platform: "Instagram", hint: "instagram", count: (c) => c.instagram_count, text: (c) => c.instagram_caption },
];

/**
 * The progress lines of a plan being written, from its settings: one line per
 * lane that has posts, checked once that lane has that many posts with text.
 * A row is saved before its text, so only rows of the lane with text count.
 */
export function buildProgressLines(
  roadmap: Pick<RoadmapStatusResponse, "skip_blog" | "generate_images" | "campaigns">,
  config: RoadmapConfig | null | undefined
): ProgressLine[] {
  const posts = roadmap.campaigns;
  const lines: ProgressLine[] = [];
  if (!roadmap.skip_blog) {
    lines.push({
      label: "Writing your blog article",
      done: posts.some((c) => c.platform_hint === "blog_full" && hasText(c.blog_title)),
    });
  }
  if (!config) {
    lines.push({ label: "Writing your posts", done: false });
    return lines;
  }
  for (const lane of SOCIAL_LANES) {
    const wanted = lane.count(config);
    if (wanted <= 0) continue;
    const written = posts.filter((c) => c.platform_hint === lane.hint && hasText(lane.text(c))).length;
    lines.push(writingLine(wanted, lane.platform, written));
  }
  if (roadmap.generate_images && config.images_enabled) {
    // Images come last and the plan opens when they are done.
    lines.push({ label: "Making images", done: false });
  }
  return lines;
}

/**
 * The count line next to an Approved week plan: "12 posts scheduled, 3
 * published, 2 need review, 1 failed". Parts with no posts are left out;
 * null when every part is 0. A post sent with no answer counts as "may be
 * live", never as failed.
 */
export function planCountLine(campaigns: RoadmapCampaignSummary[]): string | null {
  const mayBeLive = campaigns.filter(unknownPlatformOf);
  const settled = campaigns.filter((c) => !unknownPlatformOf(c));
  const count = (test: (c: RoadmapCampaignSummary) => boolean) => settled.filter(test).length;
  const parts: [number, string, string][] = [
    [count((c) => c.status === "approved" && !!c.scheduled_for), "scheduled", "scheduled"],
    [count((c) => c.status === "published"), "published", "published"],
    [count((c) => c.status === "pending_approval"), "needs review", "need review"],
    [mayBeLive.length, "may be live", "may be live"],
    [count((c) => c.status === "partially_published"), "partly published", "partly published"],
    [count((c) => c.status === "failed"), "failed", "failed"],
  ];
  const shown = parts.filter(([n]) => n > 0);
  if (shown.length === 0) return null;
  return shown
    .map(([n, one, many], i) =>
      i === 0 ? `${n} ${n === 1 ? "post" : "posts"} ${n === 1 ? one : many}` : `${n} ${n === 1 ? one : many}`
    )
    .join(", ");
}

const HEADING_ID = "review-week-heading";

// Every state (writing, failed, loaded) renders ReviewHeader as the first child
// of its top-level div, so React keeps the same H1 element across states and
// the focus it takes after a navigation stays on it when the plan loads.
function ReviewHeader({ roadmap }: { roadmap?: RoadmapStatusResponse }) {
  const countLine = roadmap?.status === "approved" ? planCountLine(roadmap.campaigns) : null;
  // The H1 also takes focus when a post it was on goes away.
  return (
    <PageHeader
      title="Review your week"
      titleId={HEADING_ID}
      back={{ href: "/roadmap", label: "Back to Plan My Week" }}
      status={
        roadmap ? (
          <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
            <StatusBadge domain="plan" status={planDisplayStatus(roadmap.status).key} size="md" />
            {countLine && <span className="font-body text-sm text-graphite">{countLine}</span>}
          </span>
        ) : undefined
      }
    />
  );
}

function ProgressList({ lines }: { lines: ProgressLine[] }) {
  const current = lines.findIndex((l) => !l.done);
  return (
    <div role="status" aria-live="polite" aria-atomic="false">
      <ul className="flex flex-col gap-3 list-none m-0 p-0">
        {lines.map((line, i) => (
          <li key={line.label} className="flex items-center gap-3 font-body text-[15px]">
            {line.done ? (
              <Check className="size-4 text-success shrink-0" aria-hidden="true" />
            ) : i === current ? (
              <Loader2 className="size-4 text-ink shrink-0 motion-safe:animate-spin" aria-hidden="true" />
            ) : (
              <span className="size-4 shrink-0" aria-hidden="true" />
            )}
            <span className={line.done || i === current ? "text-ink" : "text-graphite"}>
              {line.label}
            </span>
            <span className="sr-only">
              {line.done ? "Done" : i === current ? "In progress" : "Waiting"}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function RoadmapReviewClient({ roadmapId }: RoadmapReviewClientProps) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);
  // Posts with a remove or restore in flight.
  const [pending, setPending] = useState<ReadonlyMap<string, PendingAction>>(new Map());
  const pendingRef = useRef(new Set<string>());
  // The Undo toast of each removed post.
  const undoToastsRef = useRef(new Map<string, string>());
  // A restored post whose card takes focus once the refetch shows it back.
  const focusIdRef = useRef<string | null>(null);
  const queryKey = ["roadmap", roadmapId];

  const planQuery = useQuery({
    queryKey,
    queryFn: () => roadmapsApi.get(roadmapId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "ready" || status === "approved" || status === "failed" ? false : 2000;
    },
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
  const roadmap = planQuery.data;

  const isGenerating = !roadmap || roadmap.status === "pending" || roadmap.status === "generating";
  const planClientId = roadmap?.client_id;

  const clientQuery = useQuery({
    queryKey: ["client", planClientId],
    queryFn: () => clientsApi.get(planClientId!),
    enabled: !!planClientId && isGenerating,
    staleTime: 5 * 60_000,
  });

  useEffect(() => {
    const focusId = focusIdRef.current;
    if (!focusId || !roadmap) return;
    const post = roadmap.campaigns.find((c) => c.id === focusId);
    if (!post) {
      focusIdRef.current = null;
      return;
    }
    if (post.status === "rejected") return;
    focusIdRef.current = null;
    document.querySelector<HTMLElement>(`[data-card-id="${focusId}"]`)?.focus();
  }, [roadmap]);

  // Leaving the page closes its Undo toasts: Undo would act on a page that is gone.
  useEffect(() => {
    const toasts = undoToastsRef.current;
    return () => {
      for (const toastId of toasts.values()) removeToast(toastId);
      toasts.clear();
    };
  }, []);

  const campaigns = roadmap?.campaigns ?? [];

  function refetchPlan() {
    return queryClient.invalidateQueries({ queryKey });
  }

  function setPostPending(id: string, action: PendingAction | null) {
    if (action) pendingRef.current.add(id);
    else pendingRef.current.delete(id);
    setPending((prev) => {
      const next = new Map(prev);
      if (action) next.set(id, action);
      else next.delete(id);
      return next;
    });
  }

  function dismissUndo(id: string) {
    const toastId = undoToastsRef.current.get(id);
    if (toastId) removeToast(toastId);
    undoToastsRef.current.delete(id);
  }

  function showRefusal(err: unknown, fallback: string) {
    if (isPlanNotEditable(err)) {
      addToast(planNotEditableCopy(err), "error");
      void refetchPlan();
    } else {
      addToast(fallback, "error");
    }
  }

  async function handleRestore(id: string, fromUndo = false) {
    if (pendingRef.current.has(id)) return;
    if (!fromUndo) dismissUndo(id);
    undoToastsRef.current.delete(id);
    setPostPending(id, "restoring");
    try {
      await campaignsApi.restore(id);
    } catch (err: unknown) {
      setPostPending(id, null);
      showRefusal(err, RESTORE_ERROR_COPY);
      if (fromUndo) {
        // The toast that had focus is gone: land on this post's Restore, or the page heading.
        requestAnimationFrame(() => {
          const restore = document.querySelector<HTMLElement>(
            `[data-card-id="${id}"] [data-action="restore"]`
          );
          (restore ?? document.getElementById(HEADING_ID))?.focus();
        });
      }
      return;
    }
    focusIdRef.current = id;
    await refetchPlan();
    setPostPending(id, null);
  }

  async function handleRemove(id: string, fromKeyboard: boolean) {
    if (pendingRef.current.has(id)) return;
    setPostPending(id, "removing");
    try {
      await campaignsApi.reject(id);
    } catch (err: unknown) {
      setPostPending(id, null);
      showRefusal(err, REMOVE_ERROR_COPY);
      return;
    }
    await refetchPlan();
    setPostPending(id, null);
    dismissUndo(id);
    // kind "undo": the toast store keeps it 10 s.
    const toastId = addToast(REMOVED_TOAST_COPY, "info", {
      action: { label: "Undo", kind: "undo", onClick: () => void handleRestore(id, true) },
    });
    undoToastsRef.current.set(id, toastId);
    requestAnimationFrame(() => {
      if (fromKeyboard) {
        // The Remove button is gone: a keyboard user lands on Undo.
        document
          .querySelector<HTMLElement>(`[data-toast-id="${toastId}"] [data-toast-action]`)
          ?.focus();
      } else {
        // A click leaves focus on the post itself, now under Removed.
        document.querySelector<HTMLElement>(`[data-card-id="${id}"]`)?.focus();
      }
    });
  }

  function handleUpdateCampaign(id: string, updates: Partial<RoadmapCampaignSummary>) {
    queryClient.setQueryData<RoadmapStatusResponse>(queryKey, (prev) =>
      prev
        ? { ...prev, campaigns: prev.campaigns.map((c) => (c.id === id ? { ...c, ...updates } : c)) }
        : prev
    );
  }

  if (isGenerating) {
    const loadFailed = planQuery.isError || clientQuery.isError;
    const lines = roadmap
      ? buildProgressLines(roadmap, clientQuery.data?.roadmap_config)
      : [{ label: "Getting your week plan ready", done: false }];
    return (
      <div className="max-w-3xl mx-auto">
        <ReviewHeader roadmap={roadmap} />
        {loadFailed ? (
          <div className="border border-danger px-6 py-5" role="alert">
            <p className="font-body text-sm text-danger mb-3">{LOAD_ERROR_COPY}</p>
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                void planQuery.refetch();
                if (planClientId) void clientQuery.refetch();
              }}
              className="min-h-[44px]"
            >
              Retry
            </Button>
          </div>
        ) : (
          <ProgressList lines={lines} />
        )}
      </div>
    );
  }
  if (roadmap.status === "failed") {
    return (
      <div className="max-w-3xl mx-auto">
        <ReviewHeader roadmap={roadmap} />
        <div className="border border-danger px-6 py-5" role="alert">
          <p className="font-body text-sm text-danger font-medium mb-2">
            We could not write this week plan.
          </p>
          {roadmap.error_message && (
            <p className="font-body text-sm text-danger mb-4">{roadmap.error_message}</p>
          )}
          <Link
            href="/roadmap/new"
            className="inline-flex items-center min-h-[44px] font-body text-sm text-ink underline hover:text-graphite transition-colors"
          >
            Try again
          </Link>
        </div>
      </div>
    );
  }

  const editable = roadmap.status === "ready";

  return (
    <>
      {/* Room for the fixed approve footer: its measured height (--sticky-bottom) plus
          a gap, never less than the old minimums, so a wrapped footer cannot cover the
          last cards (WCAG 2.4.11). */}
      <div className="min-w-0 pb-[max(6rem,calc(var(--sticky-bottom,0px)+2rem))] max-md:pb-[max(calc(12rem+env(safe-area-inset-bottom)),calc(var(--sticky-bottom,0px)+2rem))]">
        <ReviewHeader roadmap={roadmap} />

        {campaigns.length === 0 ? (
          <EmptyState
            title="No posts were written for this week plan."
            action={{ href: "/roadmap/new", children: "Start a new week plan" }}
          />
        ) : (
          <WeekGrid
            campaigns={campaigns}
            weekStartDate={roadmap.week_start_date}
            onRemove={editable ? (id, fromKeyboard) => void handleRemove(id, fromKeyboard) : undefined}
            onRestore={editable ? (id) => void handleRestore(id) : undefined}
            pending={pending}
            onUpdateCampaign={handleUpdateCampaign}
            planStatus={roadmap.status}
          />
        )}
      </div>

      <StickyApproveFooter
        roadmapId={roadmapId}
        campaigns={campaigns}
        weekStartDate={roadmap.week_start_date ?? null}
        isScheduled={roadmap.status === "approved"}
        busy={pending.size > 0}
      />
    </>
  );
}
