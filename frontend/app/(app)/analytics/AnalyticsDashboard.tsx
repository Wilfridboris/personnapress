"use client";

import { ConnectionAlerts } from "@/components/analytics/ConnectionAlerts";
import { PostsSkeleton, SummarySkeleton } from "@/components/analytics/AnalyticsSkeleton";
import { MetricsSummaryCards } from "@/components/analytics/MetricsSummaryCards";
import { PostMetricsTable } from "@/components/analytics/PostMetricsTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SkeletonGroup } from "@/components/ui/Skeleton";
import { useNow } from "@/hooks/useNow";
import { useAnalyticsSummary, usePostMetrics } from "@/hooks/usePostMetrics";
import { NO_NUMBERS_NOTE } from "@/lib/postMetrics";
import { useClientStore } from "@/lib/stores/useClientStore";
import { asUtcDate } from "@/lib/utcDate";

/** "just now", "10 minutes ago", "1 hour ago", "2 days ago". */
function timeAgo(iso: string, now: number): string {
  const minutes = Math.floor((now - asUtcDate(iso).getTime()) / 60_000);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  const ago = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"} ago`;
  if (days > 0) return ago(days, "day");
  if (hours > 0) return ago(hours, "hour");
  if (minutes > 0) return ago(minutes, "minute");
  return "just now";
}

/** The second part only when it says something else. */
function freshnessLine(newest: string | null, checked: string | null, now: number): string | null {
  const numbers = newest && timeAgo(newest, now);
  const check = checked && timeAgo(checked, now);
  const parts = [
    numbers && `Newest numbers from ${numbers}.`,
    check && check !== numbers && `Last checked ${check}.`,
  ].filter(Boolean);
  return parts.length ? parts.join(" ") : null;
}

const CHECK_CONNECTION = "Check your connection, then try again.";

/** The numbers of the active Client: the totals, then every post. */
export function AnalyticsDashboard() {
  const savedClientId = useClientStore((s) => s.activeClientId);
  const clients = useClientStore((s) => s.clients);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const clientsFailed = useClientStore((s) => s.loadFailed);
  // As on the Dashboard: once the Client list has loaded, a saved id it does
  // not hold (a deleted Client) is no Client, and no request is made for it.
  const activeClientId =
    savedClientId && isInitialized && !clientsFailed && !clients.some((c) => c.id === savedClientId)
      ? null
      : savedClientId;

  const totals = useAnalyticsSummary(activeClientId);
  const posts = usePostMetrics(activeClientId);
  const now = useNow();

  if (!activeClientId && clientsFailed) {
    return <InlineAlert tone="danger">Analytics did not load. Refresh the page to try again.</InlineAlert>;
  }
  if (!activeClientId && isInitialized) {
    return (
      <EmptyState
        title="No client selected."
        body="Choose a client in the sidebar or create one."
        action={{ href: "/clients/new", children: "New client" }}
      />
    );
  }

  // Without data and without an error a request still runs, waits for a
  // connection, or waits for the Client: isPending is true for all of them.
  if (!activeClientId || (totals.isPending && posts.isPending)) {
    return (
      <SkeletonGroup label="Analytics" className="flex flex-col gap-10">
        <SummarySkeleton />
        <PostsSkeleton />
      </SkeletonGroup>
    );
  }

  const tryAgain = {
    children: "Try again",
    onClick: () => {
      for (const query of [totals, posts]) if (query.isError) void query.refetch();
    },
  };

  if (totals.isError && !totals.data && posts.isError && !posts.data) {
    return (
      <InlineAlert tone="danger" title="The numbers could not be loaded." action={tryAgain}>
        {CHECK_CONNECTION}
      </InlineAlert>
    );
  }

  // The list holds every published post, so without one there are no totals either.
  if (posts.data?.items.length === 0) {
    return (
      <EmptyState
        title="No numbers yet."
        body={`Publish a post to Instagram, Facebook, Threads or LinkedIn, and its numbers appear here. ${NO_NUMBERS_NOTE}`}
        action={{ href: "/campaigns", children: "Go to Content" }}
      />
    );
  }

  const isStale = (totals.isError && !!totals.data) || (posts.isError && !!posts.data);
  const freshness = freshnessLine(
    totals.data?.freshest_captured_at ?? posts.data?.freshest_captured_at ?? null,
    totals.data?.last_checked_at ?? posts.data?.last_checked_at ?? null,
    now,
  );

  return (
    <div className="flex flex-col gap-10">
      <div className="flex flex-col gap-4 empty:hidden">
        {isStale && (
          <InlineAlert tone="danger" action={{ ...tryAgain, loading: totals.isFetching || posts.isFetching }}>
            The latest numbers did not load.
          </InlineAlert>
        )}
        {freshness && <p className="font-body text-xs text-graphite">{freshness}</p>}
        {posts.data && <ConnectionAlerts posts={posts.data.items} now={now} />}
      </div>

      {totals.data ? (
        <MetricsSummaryCards summary={totals.data} posts={posts.data?.items} now={now} />
      ) : totals.isError ? (
        <InlineAlert tone="danger" title="The totals could not be loaded." action={tryAgain}>
          {CHECK_CONNECTION}
        </InlineAlert>
      ) : (
        <SkeletonGroup label="Analytics">
          <SummarySkeleton />
        </SkeletonGroup>
      )}

      {posts.data ? (
        <PostMetricsTable items={posts.data.items} now={now} />
      ) : posts.isError ? (
        <InlineAlert tone="danger" title="The posts could not be loaded." action={tryAgain}>
          {CHECK_CONNECTION}
        </InlineAlert>
      ) : (
        <SkeletonGroup label="Analytics">
          <PostsSkeleton />
        </SkeletonGroup>
      )}
    </div>
  );
}
