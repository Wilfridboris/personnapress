"use client";

import Link from "next/link";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";

export function TrialBanner() {
  const status = useSubscriptionStatus();

  if (status !== "trial_expired") return null;

  return (
    <section
      aria-label="Trial expired, upgrade required"
      className="w-full bg-[#111111] px-4 py-3 text-white flex flex-wrap items-center justify-center gap-x-4 gap-y-2"
    >
      <p className="text-sm">
        Your trial has ended. Subscribe to continue publishing.
      </p>
      <Link
        href={CHOOSE_PLAN_HREF}
        className="shrink-0 border border-white px-4 py-1.5 text-sm font-medium transition-colors hover:bg-white hover:text-[#111111] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-[#111111]"
      >
        Subscribe
      </Link>
    </section>
  );
}
