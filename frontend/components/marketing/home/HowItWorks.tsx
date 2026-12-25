import { CheckCheck, Lightbulb, Mic } from "lucide-react";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { SectionHeader } from "./ui";

const STEPS = [
  {
    step: "01",
    icon: Mic,
    title: "Teach it your voice",
    description:
      "Give PersonPress your website URL, up to three writing samples and up to three reference URLs. It builds a Brand Voice Profile you can read and edit.",
  },
  {
    step: "02",
    icon: Lightbulb,
    title: "Start from one idea or one recording",
    description:
      "Type an idea or a rough brain dump and it drafts a blog post with posts for each network. Open a recording and it suggests the moments worth clipping, then drafts the post text for each clip.",
  },
  {
    step: "03",
    icon: CheckCheck,
    title: "Approve, then publish or schedule",
    description:
      `Edit anything you want, then publish right away or schedule it to your blog and social accounts. Nothing goes live until you approve it${UNLESS_FULL_ACCESS}.`,
  },
];

export function HowItWorks() {
  return (
    <section aria-labelledby="how-it-works-heading" id="how-it-works" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader id="how-it-works-heading" eyebrow="How it works" title="From one idea to every format in three steps" />
      <ol className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
        {STEPS.map(({ step, icon: Icon, title, description }) => (
          <li key={step} className="bg-paper p-8">
            <div className="flex items-center gap-3 mb-5">
              <span className="font-mono text-xs text-graphite">{step}</span>
              <Icon className="size-5 text-ink" aria-hidden="true" />
            </div>
            <h3 className="font-display text-xl font-bold text-ink mb-3 text-balance">{title}</h3>
            <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
