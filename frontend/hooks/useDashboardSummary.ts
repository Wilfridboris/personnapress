"use client";

import { useQuery } from "@tanstack/react-query";
import { APIError, dashboardApi } from "@/lib/api";

/**
 * Query options for the Dashboard summary. A 404 (the Client is gone or not
 * the caller's) is final, so it is not retried; other errors get one retry.
 * The summary refetches every minute and on focus, so past schedules drop off
 * and new Campaigns appear on an open page.
 */
export function dashboardSummaryOptions(clientId: string | null) {
  return {
    queryKey: ["campaigns", clientId, "dashboard"] as const,
    queryFn: () => dashboardApi.get(clientId as string),
    enabled: !!clientId,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    retry: (failureCount: number, error: Error) => {
      if (error instanceof APIError && error.status === 404) return false;
      return failureCount < 1;
    },
  };
}

/**
 * The Dashboard summary for the active Client. The key starts with
 * ["campaigns", clientId], so every Campaign invalidation refreshes it too.
 */
export function useDashboardSummary(clientId: string | null) {
  return useQuery(dashboardSummaryOptions(clientId));
}
