"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useClientStore } from "@/lib/stores/useClientStore";
import { roadmapsApi } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { planDisplayStatus } from "@/lib/status";
import type { RoadmapListItem } from "@/lib/types";

function getActionHref(item: RoadmapListItem): string {
  // An approved plan opens read-only on its page (with an "Open calendar" link).
  if (item.status === "failed") return "/roadmap/new";
  return `/roadmap/${item.id}/review`;
}

function getActionLabel(item: RoadmapListItem): string {
  if (item.status === "approved") return "View week plan";
  if (item.status === "failed") return "Try again";
  return "Review";
}

function formatWeekLabel(item: RoadmapListItem): string {
  if (!item.week_start_date) {
    return `Week of ${new Date(item.created_at).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}`;
  }
  const d = new Date(item.week_start_date + "T00:00:00");
  return `Week of ${d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}`;
}

export function RoadmapListClient() {
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["roadmaps", activeClientId],
    queryFn: () => roadmapsApi.list(activeClientId ?? undefined),
    staleTime: 30_000,
    enabled: !!activeClientId,
  });

  const items = data?.items ?? [];
  const noClient = isInitialized && !activeClientId;
  const isEmpty = !!activeClientId && !isLoading && !isError && items.length === 0;
  // One primary per place: the header action shows only beside a loaded list
  // with week plans. The empty and no-client states carry their own action.
  const hasPlans = isInitialized && !!activeClientId && !isLoading && !isError && items.length > 0;

  return (
    <div>
      <PageHeader
        title="Plan My Week"
        actions={hasPlans ? <Button href="/roadmap/new">Plan a new week</Button> : undefined}
      />

      {noClient && (
        <EmptyState
          title="No client selected."
          body="Choose a client in the sidebar or create one."
          action={{ href: "/clients/new", children: "New client" }}
        />
      )}

      {isError && (
        <p className="font-body text-sm text-danger" role="alert">We could not load your week plans. Try again.</p>
      )}

      {activeClientId && isLoading && (
        <div className="border border-border divide-y divide-border">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="flex items-center justify-between p-5">
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-2/5" />
                <Skeleton className="h-3 w-1/5" />
              </div>
              <div className="flex items-center gap-4 ml-4">
                <Skeleton className="h-5 w-28" />
                <Skeleton className="h-4 w-16" />
              </div>
            </div>
          ))}
        </div>
      )}

      {isEmpty && (
        <EmptyState
          title="No week plans yet."
          body="Plan a week of posts from one brief."
          action={{ href: "/roadmap/new", children: "Plan my week" }}
        />
      )}

      {activeClientId && !isLoading && !isError && items.length > 0 && (
        <div className="border border-border divide-y divide-border">
          {items.map((item) => {
            const planStatus = planDisplayStatus(item.status);
            return (
              <div key={item.id} className="flex items-center justify-between p-5 hover:bg-ink/5 transition-colors">
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-ink text-sm mb-1">{formatWeekLabel(item)}</p>
                  <p className="font-body text-xs text-graphite">
                    {item.campaign_count} post{item.campaign_count !== 1 ? "s" : ""}
                  </p>
                </div>
                <div className="flex items-center gap-4 ml-4 shrink-0">
                  <StatusBadge domain="plan" status={planStatus.key} />
                  <Link
                    href={getActionHref(item)}
                    aria-label={`${getActionLabel(item)}: ${formatWeekLabel(item)}`}
                    className="inline-flex items-center min-h-[44px] font-body text-xs text-graphite underline hover:text-ink transition-colors"
                  >
                    {getActionLabel(item)}
                  </Link>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
