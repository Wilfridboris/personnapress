"use client";

import { useQuery } from "@tanstack/react-query";
import { subscriptionsApi } from "@/lib/api";
import { useHydrated } from "@/hooks/useHydrated";
import { trialDaysRemaining } from "@/lib/status";
import { planBlockedReason } from "@/lib/plans/blocked";
import type { SubscriptionInfo } from "@/lib/types";

export function useSubscription() {
  return useQuery<SubscriptionInfo>({
    queryKey: ["subscription"],
    queryFn: () => subscriptionsApi.getMe(),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
}

export function useSubscriptionStatus(): string | null {
  const { data } = useSubscription();
  return data?.status ?? null;
}

export function useTrialDaysRemaining(): number | null {
  const { data } = useSubscription();
  if (!data || data.status !== "trialing") return null;
  return trialDaysRemaining(data.billing_cycle_end);
}

/**
 * The short reason a blocked plan (trial ended, payment due, canceled) gives
 * for a disabled create, generate or publish action, or null when the plan
 * is not blocked or the subscription has not loaded.
 */
export function usePlanBlockedReason(): string | null {
  // The browser can have the subscription before the page hydrates; the server never has it.
  const hydrated = useHydrated();
  const reason = planBlockedReason(useSubscriptionStatus());
  return hydrated ? reason : null;
}
