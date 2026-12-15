import { CircleSlash, Files, Video } from "lucide-react";
import { SectionHeader } from "./ui";

const PAINS = [
  {
    icon: CircleSlash,
    title: "Drafts that sound like nobody",
    description:
      "A general AI writer gives you smooth, generic text. Your readers follow you for how you think, and that is the part that goes missing.",
  },
  {
    icon: Files,
    title: "The same idea, rewritten five times",
    description:
      "The blog post is one job. The LinkedIn post, the X thread, the Instagram caption and the Facebook post are four more, each with its own rules.",
  },
  {
    icon: Video,
    title: "Recordings that never get used",
    description:
      "The webinar or podcast you recorded holds your best answers, but cutting it into clips takes an afternoon you do not have.",
  },
];

export function ProblemSection() {
  return (
    <section aria-labelledby="problem-heading" id="problem" className="max-w-6xl mx-auto px-6 py-20">
      <SectionHeader
        id="problem-heading"
        eyebrow="The problem"
        title="You have the expertise. Turning it into content takes a stack of tools."
        intro="Writing, repurposing, clipping and scheduling are usually four separate jobs in four separate tools, and each one waters down your voice a little more."
      />
      <ul className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
        {PAINS.map(({ icon: Icon, title, description }) => (
          <li key={title} className="bg-paper p-8">
            <Icon className="size-5 text-ink mb-5" aria-hidden="true" />
            <h3 className="font-display text-xl font-bold text-ink mb-3 text-balance">{title}</h3>
            <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
