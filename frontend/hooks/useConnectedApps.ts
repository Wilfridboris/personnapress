"use client";

import { queryOptions, useQuery } from "@tanstack/react-query";
import { useRefetchOnFocus } from "@/hooks/useAgentTokens";
import { connectedAppsApi } from "@/lib/api";
import type { ConnectedAppListResponse } from "@/lib/types";

export const CONNECTED_APPS_KEY = ["connected-apps"] as const;

const connectedAppsQuery = queryOptions<ConnectedAppListResponse>({
  queryKey: CONNECTED_APPS_KEY,
  queryFn: () => connectedAppsApi.list(),
  // People connect an app in another window and come back here to look.
  staleTime: 0,
  retry: false,
  // Offline, fail and say so. The default waits without an end.
  networkMode: "always",
});

/** Every AI app that signed in and was not disconnected, newest first, expired ones included. */
export function useConnectedApps() {
  const query = useQuery({ ...connectedAppsQuery, refetchOnWindowFocus: true, refetchOnReconnect: true });
  useRefetchOnFocus(query.refetch);
  return query;
}
