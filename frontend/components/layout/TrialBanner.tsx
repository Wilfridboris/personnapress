"use client";

import { TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import { planBlockedAction, planBlockedReason } from "@/lib/plans/blocked";

/**
 * The upgrade banner (s37): one full-width bar inside the shell, above the
 * page header, for a trial that ended, a payment that is due and a canceled
 * plan. "Update payment" goes to Billing when a payment is due; otherwise
 * "See plans" goes to the plan picker. It pushes the page down, cannot be dismissed and disappears as soon
 * as the subscription query reports active or trialing.
 */
export function TrialBanner() {
  const status = useSubscriptionStatus();
  const message = planBlockedReason(status, "long");

  if (!message) return null;
  const action = planBlockedAction(status);

  // A labelled landmark, not a live region: it is on every page, so it must
  // not be announced again on each route change.
  return (
    <section
      aria-label="Plan"
      data-plan-banner={status}
      className="w-full border-b border-ink bg-highlighter px-4 py-3 md:px-8 lg:px-12"
    >
      <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-4 gap-y-2">
        <TriangleAlert className="size-4 shrink-0 text-ink" aria-hidden="true" />
        <p className="min-w-0 flex-1 font-body text-sm text-ink text-pretty">{message}</p>
        <Button href={action.href} variant="secondary" size="sm" className="shrink-0">
          {action.label}
        </Button>
      </div>
    </section>
  );
}
