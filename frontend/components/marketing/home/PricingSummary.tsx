import Link from "next/link";
import { ArrowRight, CheckCircle2 } from "lucide-react";
import {
  PLANS,
  SHARED_FEATURES,
  TRIAL_DAYS,
  TRIAL_PLAN_ID,
  getPlan,
  planLimitLines,
} from "@/components/marketing/plans.data";
import { FOCUS_RING, PRIMARY_CTA_LABEL, SIGN_UP_HREF, SectionHeader } from "./ui";

export function PricingSummary() {
  return (
    <section aria-labelledby="pricing-heading" id="pricing" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader
        id="pricing-heading"
        eyebrow="Pricing"
        title={`Simple pricing, ${TRIAL_DAYS} days free`}
        intro={`Start with a free ${TRIAL_DAYS}-day trial on ${getPlan(TRIAL_PLAN_ID).name} limits. No card required.`}
      />
      <ul className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
        {PLANS.map((plan) => (
          <li key={plan.id} className="bg-paper p-8 flex flex-col">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-2 min-h-4">
              {plan.mostPopular ? "Most popular" : ""}
            </p>
            <h3 className="font-display text-2xl font-bold text-ink mb-1">{plan.name}</h3>
            <p className="font-display text-4xl font-bold text-ink mb-1">
              ${plan.price}
              <span className="font-mono text-sm font-normal text-graphite">/mo</span>
            </p>
            <p className="text-sm text-graphite mb-6 text-pretty">{plan.description}</p>
            <ul className="space-y-2 mb-8 flex-1">
              {planLimitLines(plan).map((line) => (
                <li key={line} className="flex items-start gap-2 text-sm text-graphite">
                  <CheckCircle2 className="size-4 text-ink mt-0.5 shrink-0" aria-hidden="true" />
                  {line}
                </li>
              ))}
            </ul>
            <Link
              href={SIGN_UP_HREF}
              className={`inline-flex min-h-11 w-full justify-center items-center gap-2 bg-ink text-paper font-medium px-6 py-3 hover:bg-graphite transition-colors ${FOCUS_RING}`}
            >
              {PRIMARY_CTA_LABEL}
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </li>
        ))}
      </ul>
      <div className="mt-8 flex flex-col md:flex-row md:items-start md:justify-between gap-6">
        <div>
          <p className="font-medium text-ink mb-3">Every plan includes</p>
          <ul className="flex flex-wrap gap-x-6 gap-y-2">
            {SHARED_FEATURES.map((feature) => (
              <li key={feature} className="flex items-start gap-2 text-sm text-graphite">
                <CheckCircle2 className="size-4 text-ink mt-0.5 shrink-0" aria-hidden="true" />
                {feature}
              </li>
            ))}
          </ul>
        </div>
        <Link
          href="/pricing"
          className={`inline-flex min-h-11 shrink-0 items-center gap-2 text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite transition-colors ${FOCUS_RING}`}
        >
          Compare every plan
          <ArrowRight className="size-3.5" aria-hidden="true" />
        </Link>
      </div>
    </section>
  );
}
