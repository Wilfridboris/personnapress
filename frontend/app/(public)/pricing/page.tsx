import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2 } from "lucide-react";
import { BRAND_NAME, BRAND_OG_IMAGE, BRAND_OG_IMAGE_HEIGHT, BRAND_OG_IMAGE_WIDTH } from "@/lib/brand";
import { EmailCaptureWidget } from "@/components/marketing/EmailCaptureWidget";
import { clippingFeatureLines, trialClippingLine } from "@/lib/plans/clippingAllowances";
import {
  COMPARISON_ROWS,
  LOWEST_PRICE,
  PLANS,
  SHARED_FEATURES,
  TRIAL_DAYS,
  TRIAL_PLAN_ID,
  getPlan,
  planInheritsLine,
  planLimitLines,
  planOfferJsonLd,
  type ComparisonValue,
  type Plan,
} from "@/components/marketing/plans.data";

const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");

export const metadata: Metadata = {
  title: "AI Content Automation Pricing & Plans",
  description:
    `AI blog writer pricing starts at $${LOWEST_PRICE} per month. Three plans for individuals, growing businesses, and agencies. ${TRIAL_DAYS}-day free trial, no credit card required.`,
  robots: { index: true, follow: true },
  alternates: { canonical: `${APP_URL}/pricing` },
  openGraph: {
    title: "AI Content Automation Pricing & Plans | PersonPress",
    description:
      `AI blog writer pricing starts at $${LOWEST_PRICE} per month. Free ${TRIAL_DAYS}-day trial, no credit card required.`,
    url: `${APP_URL}/pricing`,
    type: "website",
    images: [{ url: BRAND_OG_IMAGE, width: BRAND_OG_IMAGE_WIDTH, height: BRAND_OG_IMAGE_HEIGHT, alt: BRAND_NAME }],
  },
};

const jsonLd = {
  "@context": "https://schema.org",
  "@type": "WebPage",
  name: "PersonPress Pricing",
  description: `AI blog writer pricing starting at $${LOWEST_PRICE} per month.`,
  url: `${APP_URL}/pricing`,
  breadcrumb: {
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: APP_URL },
      { "@type": "ListItem", position: 2, name: "Pricing", item: `${APP_URL}/pricing` },
    ],
  },
  offers: PLANS.map(planOfferJsonLd),
};

/** Feature lines for one plan card: limits, clipping, then shared or inherited features. */
function planCardFeatures(plan: Plan): string[] {
  const inherits = planInheritsLine(plan);
  return [
    ...planLimitLines(plan),
    ...clippingFeatureLines(plan.id),
    ...(inherits ? [inherits] : [...SHARED_FEATURES, `${TRIAL_DAYS}-day free trial`]),
  ];
}

const FAQ_ITEMS = [
  { q: "Is there a free trial?",            a: `Yes. You start with a free ${TRIAL_DAYS}-day trial on ${getPlan(TRIAL_PLAN_ID).name} plan limits. No credit card is required to begin.` },
  { q: "Can I change plans?",               a: "Yes. Upgrade or downgrade at any time from your account page. Upgrades take effect immediately. Downgrades apply at the start of your next billing cycle." },
  { q: "What happens when the trial ends?", a: "If you choose not to subscribe, your account enters read-only mode. Your content is safe for 30 days. Nothing is deleted immediately." },
  { q: "How does billing work?",            a: "All plans are billed monthly. Cancel any time from your account settings. There are no cancellation fees." },
];

function Cell({ value }: { value: ComparisonValue }) {
  if (value === true) {
    return (
      <td className="px-4 py-3 text-center">
        <CheckCircle2 className="size-4 text-ink mx-auto" role="img" aria-label="Included" />
      </td>
    );
  }
  return <td className="px-4 py-3 text-center font-body text-sm text-graphite">{value}</td>;
}

export default function PricingPage() {
  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c"),
        }}
      />

      <div className="max-w-6xl mx-auto px-6 py-16">
        {/* Hero */}
        <header className="mb-14">
          <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">Pricing</p>
          <h1 className="font-display text-4xl md:text-5xl font-bold text-ink text-balance mb-4">
            AI content automation, priced for every team
          </h1>
          <p className="font-body text-lg text-graphite text-pretty">
            Start with a free {TRIAL_DAYS}-day trial. No credit card required.
          </p>
          <p className="font-body text-sm text-graphite text-pretty mt-2">{trialClippingLine()}</p>
        </header>

        {/* Plan cards */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-px border border-[#E5E5E5] bg-[#E5E5E5]">
          {PLANS.map((plan) => (
            <article key={plan.id} className="bg-paper p-8">
              <h2 className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">
                {plan.name}
                {plan.mostPopular ? <> <span className="text-ink normal-case">Most popular</span></> : null}
              </h2>
              <p className="font-display text-4xl font-bold text-ink mb-1">${plan.price}<span className="text-base font-body font-normal text-graphite">/mo</span></p>
              <p className="font-body text-sm text-graphite mb-8">{plan.description}</p>
              <ul className="space-y-2 mb-8">
                {planCardFeatures(plan).map((feat) => (
                  <li key={feat} className="flex items-start gap-2 font-body text-sm text-graphite">
                    <CheckCircle2 className="size-4 text-ink mt-0.5 shrink-0" aria-hidden="true" />
                    {feat}
                  </li>
                ))}
              </ul>
              <Link
                href="/register"
                className="inline-flex w-full justify-center items-center bg-ink text-paper font-medium px-6 py-3 hover:bg-graphite transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                Start free trial
              </Link>
            </article>
          ))}
        </div>

        <div className="border-t border-[#E5E5E5]" />

        {/* Comparison table */}
        <section aria-labelledby="compare-heading" className="py-16">
          <h2 id="compare-heading" className="font-display text-2xl font-bold text-ink mb-8">
            Compare plans
          </h2>
          <div className="overflow-x-auto">
            <table className="w-full border border-[#E5E5E5] text-left">
              <thead>
                <tr className="border-b border-[#E5E5E5]">
                  <th className="px-4 py-3 font-body text-xs font-medium uppercase tracking-[0.08em] text-graphite w-1/2">Feature</th>
                  {PLANS.map((plan) => (
                    <th key={plan.id} className="px-4 py-3 font-body text-xs font-medium uppercase tracking-[0.08em] text-graphite text-center">{plan.name}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {COMPARISON_ROWS.map((row, i) => (
                  <tr key={row.label} className={i < COMPARISON_ROWS.length - 1 ? "border-b border-[#E5E5E5]" : ""}>
                    <td className="px-4 py-3 font-body text-sm text-graphite">{row.label}</td>
                    {PLANS.map((plan) => (
                      <Cell key={plan.id} value={row.values[plan.id]} />
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="border-t border-[#E5E5E5]" />

        {/* FAQ */}
        <section aria-labelledby="faq-heading" className="py-16">
          <h2 id="faq-heading" className="font-display text-2xl font-bold text-ink mb-8">
            Common questions
          </h2>
          <dl className="divide-y divide-[#E5E5E5] border-t border-[#E5E5E5]">
            {FAQ_ITEMS.map(({ q, a }) => (
              <div key={q} className="py-5">
                <dt className="font-body font-medium text-ink mb-2">{q}</dt>
                <dd className="font-body text-sm text-graphite text-pretty">{a}</dd>
              </div>
            ))}
          </dl>
        </section>
      </div>

      <EmailCaptureWidget source="pricing" />
    </>
  );
}
