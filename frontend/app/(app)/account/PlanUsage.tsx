"use client";

import { useQuery } from "@tanstack/react-query";

import { StatusBadge } from "@/components/ui/StatusBadge";
import { fetchAPI } from "@/lib/api";
import { isUnlimited } from "@/lib/plans/limits";
import { subscriptionDisplayStatus } from "@/lib/status";
import type { SubscriptionInfo } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";

export const USAGE_NOT_AVAILABLE = "Not available right now.";

const PLAN_DATE = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

/** "3 Feb 2027" for a server date (naive UTC); null when missing or invalid. */
export function formatPlanDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const date = asUtcDate(iso);
  return Number.isNaN(date.getTime()) ? null : PLAN_DATE.format(date);
}

/**
 * "Renews 3 Feb 2027", "Trial ends 3 Feb 2027", "Payment due since 3 Feb 2027",
 * or null when no date applies. A plan with a failed payment never "renews".
 */
export function planDateLine(subscription: Pick<SubscriptionInfo, "status" | "billing_cycle_end">): string | null {
  const date = formatPlanDate(subscription.billing_cycle_end);
  if (!date) return null;
  switch (subscription.status) {
    case "trialing":
      return `Trial ends ${date}`;
    case "active":
      return `Renews ${date}`;
    case "past_due":
    case "unpaid":
      return `Payment due since ${date}`;
    default:
      return null;
  }
}

/** "{used} of {limit}", or "Unlimited". */
export function allowanceText(used: number, limit: number | null): string {
  if (limit === null || isUnlimited(limit)) return "Unlimited";
  return `${used} of ${limit}`;
}

function minutes(seconds: number): number {
  return Math.floor(Math.max(0, seconds) / 60 + 1e-9);
}

/**
 * The two clipping allowances from `GET /clipping/usage`. Read here directly,
 * because only the Clips area may import the clipping modules (bundle boundary).
 */
interface ClippingUsage {
  transcription: { limit_seconds: number | null; used_seconds: number; reserved_seconds: number };
  suggestions: { limit_runs: number | null; used_runs: number };
}

interface UsageRow {
  label: string;
  value: string;
}

function clippingRows(usage: ClippingUsage | undefined, failed: boolean): UsageRow[] {
  if (failed || !usage) {
    const value = failed ? USAGE_NOT_AVAILABLE : "Loading";
    return [
      { label: "Clipping transcription minutes", value },
      { label: "Clip suggestion runs", value },
    ];
  }
  const t = usage.transcription;
  const s = usage.suggestions;
  return [
    {
      label: "Clipping transcription minutes",
      value:
        t.limit_seconds === null
          ? "Unlimited"
          : allowanceText(minutes(t.used_seconds + t.reserved_seconds), minutes(t.limit_seconds)),
    },
    { label: "Clip suggestion runs", value: allowanceText(s.used_runs, s.limit_runs) },
  ];
}

function tierLabel(tier: string): string {
  return tier.charAt(0).toUpperCase() + tier.slice(1);
}

/** Plan name, status, renewal or trial end, and every allowance (s36). */
export function PlanUsage({ subscription }: { subscription: SubscriptionInfo }) {
  const clippingQuery = useQuery<ClippingUsage>({
    queryKey: ["clipping-usage"],
    queryFn: () => fetchAPI<ClippingUsage>("/clipping/usage"),
    staleTime: 60_000,
    retry: false,
  });

  // "unpaid" reads as Payment due, like past_due (kit 2.8).
  const status = subscriptionDisplayStatus(
    subscription.status === "unpaid" ? { ...subscription, status: "past_due" } : subscription,
  );
  const dateLine = planDateLine(subscription);
  const limits = subscription.plan_limits;
  const rows: UsageRow[] = [
    { label: "Campaigns", value: allowanceText(subscription.campaigns_used, limits.campaigns) },
    { label: "Clients", value: allowanceText(subscription.clients_count, limits.clients) },
    { label: "Image generations", value: allowanceText(subscription.image_gen_used, limits.image_gens) },
    { label: "Week plans", value: allowanceText(subscription.roadmaps_used, limits.roadmaps) },
    ...clippingRows(clippingQuery.data, clippingQuery.isError),
  ];

  return (
    <div className="space-y-6">
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-body text-base font-semibold text-ink">{tierLabel(subscription.plan_tier)}</span>
          <StatusBadge domain="subscription" status={status.key} detail={status.detail} />
        </div>
        {dateLine && <p className="mt-2 font-body text-sm text-graphite">{dateLine}</p>}
      </div>

      <dl className="max-w-md divide-y divide-border border-y border-border" aria-busy={clippingQuery.isPending}>
        {rows.map((row) => (
          <div key={row.label} className="flex items-baseline justify-between gap-4 py-2">
            <dt className="font-body text-sm text-graphite">{row.label}</dt>
            <dd className="font-body text-sm text-ink tabular-nums text-right">{row.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
