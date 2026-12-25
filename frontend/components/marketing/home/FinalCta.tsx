import { TRIAL_DAYS, TRIAL_PLAN_ID, getPlan } from "@/components/marketing/plans.data";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { PrimaryCta } from "./ui";

export function FinalCta() {
  return (
    <section aria-labelledby="final-cta-heading" className="max-w-6xl mx-auto px-6 py-20">
      <div className="border border-ink p-8 sm:p-12 shadow-brutal">
        <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">Get started</p>
        <h2 id="final-cta-heading" className="font-display text-3xl sm:text-4xl font-bold text-ink mb-4 text-balance">
          Your next week of content, from one idea
        </h2>
        <p className="text-graphite mb-8 max-w-xl text-pretty">
          {`Try PersonPress free for ${TRIAL_DAYS} days on ${getPlan(TRIAL_PLAN_ID).name} plan limits. No card required, and nothing goes live until you approve it${UNLESS_FULL_ACCESS}.`}
        </p>
        <PrimaryCta />
      </div>
    </section>
  );
}
