"use client";

import { useEffect, useState } from "react";
import { queryOptions, useQuery } from "@tanstack/react-query";
import { nextAccessChange } from "@/lib/aiAgents";
import { agentTokensApi } from "@/lib/api";
import type { AgentToken, AgentTokenListResponse } from "@/lib/types";

export const AGENT_TOKENS_KEY = ["agent-tokens"] as const;

export const agentTokensQuery = queryOptions<AgentTokenListResponse>({
  queryKey: AGENT_TOKENS_KEY,
  queryFn: () => agentTokensApi.list(),
  // Tokens end and agents use them while the page is closed.
  staleTime: 0,
  retry: false,
  // Offline, fail and say so. The default waits without an end.
  networkMode: "always",
});

/**
 * TanStack Query only notices a hidden tab. Coming back from a terminal or an
 * editor next to the browser is a plain focus event.
 */
export function useRefetchOnFocus(refetch: (options: { cancelRefetch: boolean }) => unknown) {
  useEffect(() => {
    const onFocus = () => void refetch({ cancelRefetch: false });
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refetch]);
}

/** Every access token of the account, newest first, expired and revoked ones included. */
export function useAgentTokens() {
  const query = useQuery({ ...agentTokensQuery, refetchOnWindowFocus: true, refetchOnReconnect: true });
  useRefetchOnFocus(query.refetch);

  const now = useAccessClock(query.data?.items, Math.max(query.dataUpdatedAt, query.errorUpdatedAt));
  return { query, now };
}

// setTimeout runs at once when the delay is over 2^31 - 1 ms (24.8 days).
const MAX_TIMEOUT_MS = 2_147_483_647;

/** The time to judge the tokens by. Moves when they are read and when the next one changes status. */
function useAccessClock(tokens: AgentToken[] | undefined, readAt: number): Date {
  const [tick, setTick] = useState(0);
  const nowMs = Math.max(tick, readAt);

  useEffect(() => {
    const next = tokens && nextAccessChange(tokens, new Date(nowMs));
    if (!next) return;
    // A few ms late, so the token is over its date when the page looks.
    const delay = Math.max(next.getTime() - Date.now(), 0) + 5;
    const timer = setTimeout(() => setTick(Date.now()), Math.min(delay, MAX_TIMEOUT_MS));
    return () => clearTimeout(timer);
  }, [tokens, nowMs]);

  return new Date(nowMs);
}
