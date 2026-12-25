import { AudioLines, CreditCard, ShieldCheck } from "lucide-react";
import { TRIAL_DAYS, TRIAL_PLAN_ID, getPlan } from "@/components/marketing/plans.data";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { SectionHeader } from "./ui";

const TRUST_POINTS = [
  {
    icon: ShieldCheck,
    title: `Nothing publishes without your approval${UNLESS_FULL_ACCESS}`,
    description:
      "Every campaign waits at an approval step, where you can read it, edit it and approve it.",
  },
  {
    icon: AudioLines,
    title: "Your full recording stays on your computer",
    description:
      "Only the audio is uploaded for transcription, then deleted. Only the clips you export are uploaded.",
  },
  {
    icon: CreditCard,
    title: "No card to start",
    description: `The ${TRIAL_DAYS}-day trial runs on ${getPlan(TRIAL_PLAN_ID).name} plan limits. You do not enter a card to begin.`,
  },
];

export function TrustSection() {
  return (
    <section aria-labelledby="trust-heading" id="trust" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader id="trust-heading" eyebrow="You stay in control" title="Your name is on it, so the decision is yours" />
      <ul className="grid grid-cols-1 md:grid-cols-3 gap-10">
        {TRUST_POINTS.map(({ icon: Icon, title, description }) => (
          <li key={title} className="border-t-2 border-ink pt-6">
            <Icon className="size-5 text-ink mb-4" aria-hidden="true" />
            <h3 className="font-display text-xl font-bold text-ink mb-3 text-balance">{title}</h3>
            <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
