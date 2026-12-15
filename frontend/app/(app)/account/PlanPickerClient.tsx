"use client";

import { useState } from "react";
import { CheckCircle2 } from "lucide-react";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { subscriptionsApi } from "@/lib/api";
import type { PlanTier } from "@/lib/types";
import { clippingFeatureLines } from "@/lib/plans/clippingAllowances";
import { PLANS, SHARED_FEATURES, planInheritsLine, planLimitLines } from "@/components/marketing/plans.data";

/** Plan cards built from the shared plans module, so names, prices and limits match `/pricing`. */
const PLAN_CARDS: ReadonlyArray<{
  key: PlanTier;
  name: string;
  price: string;
  tagline: string;
  features: string[];
  popular: boolean;
}> = PLANS.map((plan) => {
  const inherits = planInheritsLine(plan);
  return {
    key: plan.id,
    name: plan.name,
    price: `$${plan.price}`,
    tagline: plan.description,
    features: [
      ...planLimitLines(plan),
      ...clippingFeatureLines(plan.id),
      ...(inherits ? [inherits] : SHARED_FEATURES),
    ],
    popular: plan.mostPopular === true,
  };
});

interface PlanPickerClientProps {
  /** The trial tier to mark, or null when there is no current trial (a cancelled plan). */
  currentTier: PlanTier | null;
  /** The trial has ended: the marked tier reads "Trial ended". */
  trialEnded?: boolean;
}

export function PlanPickerClient({ currentTier, trialEnded = false }: PlanPickerClientProps) {
  const [loadingPlan, setLoadingPlan] = useState<PlanTier | null>(null);
  const [error, setError] = useState("");

  async function handleSubscribe(plan: PlanTier) {
    setLoadingPlan(plan);
    setError("");
    try {
      const data = await subscriptionsApi.createCheckout(plan);
      window.location.assign(data.checkout_url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setLoadingPlan(null);
    }
  }

  return (
    // The #choose-plan anchor is the Account page's "Plan and usage" section around this picker.
    <section aria-labelledby="plan-picker-heading">
      <h3 id="plan-picker-heading" className="mb-4 font-body text-base font-semibold text-ink">
        Choose your plan
      </h3>

      {error && (
        <InlineAlert tone="danger" className="mb-4">
          {error}
        </InlineAlert>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
        {PLAN_CARDS.map((plan) => {
          const isCurrent = plan.key === currentTier;
          const isLoading = loadingPlan === plan.key;
          const isDisabled = loadingPlan !== null;

          return (
            <article key={plan.key} className="bg-paper p-6 flex flex-col">
              {plan.popular && (
                <p className="font-body text-label text-graphite mb-1">
                  Most popular
                </p>
              )}
              {isCurrent && (
                <p className="font-body text-label text-graphite mb-1">
                  {trialEnded ? "Trial ended" : "Current trial"}
                </p>
              )}

              <h4 className="font-display text-xl font-bold text-ink mb-1">
                {plan.name}
              </h4>
              <p className="font-display text-3xl font-bold text-ink mb-1">
                {plan.price}
                <span className="font-mono text-xs text-graphite">/mo</span>
              </p>
              <p className="font-body text-sm text-graphite mb-4">{plan.tagline}</p>

              <ul
                className="space-y-1.5 mb-6 flex-1"
                aria-label={`${plan.name} plan features`}
              >
                {plan.features.map((f) => (
                  <li key={f} className="flex items-start gap-2 text-sm text-graphite">
                    <CheckCircle2
                      className="size-4 text-ink mt-0.5 shrink-0"
                      aria-hidden="true"
                    />
                    {f}
                  </li>
                ))}
              </ul>

              <button
                onClick={() => handleSubscribe(plan.key)}
                disabled={isDisabled}
                className="inline-flex w-full items-center justify-center bg-ink text-paper font-medium text-sm px-5 py-2.5 hover:bg-graphite transition-colors disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                {isLoading ? "Processing..." : `Subscribe to ${plan.name}`}
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}
