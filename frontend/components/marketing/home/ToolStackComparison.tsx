import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { SectionHeader } from "./ui";

/** Compared by job against generic tool types. No brand names on the homepage. */
const ROWS = [
  {
    job: "Write the blog post",
    stack: "A general writing assistant",
    personpress: "Drafted inside your Brand Voice Profile",
  },
  {
    job: "Adapt it for each network",
    stack: "Prompt again, or rewrite by hand, for each one",
    personpress: "Posts for LinkedIn, X, Instagram, Facebook and Threads from the same idea",
  },
  {
    job: "Turn a recording into clips",
    stack: "A separate clip tool",
    personpress: "AI clip suggestions, then captions, vertical reframe and export in your browser",
  },
  {
    job: "Schedule and publish",
    stack: "A separate scheduler",
    personpress: "Publish right away or schedule to your blog and social accounts",
  },
  {
    job: "Keep it sounding like you",
    stack: "Paste a style guide into every tool",
    personpress: "One voice profile applied to every draft",
  },
  {
    job: "Check it before it goes live",
    stack: "Different in every tool",
    personpress: `Nothing publishes until you approve it${UNLESS_FULL_ACCESS}`,
  },
];

export function ToolStackComparison() {
  return (
    <section aria-labelledby="compare-heading" id="compare" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader
        id="compare-heading"
        eyebrow="One tool, not a stack"
        title="Replace the writing tool, the clip tool and the scheduler"
        intro="Here is the same week of content done the usual way, and done in PersonPress."
      />
      <table className="w-full table-fixed border border-border text-left">
        <caption className="sr-only">PersonPress compared with a stack of separate tools, job by job</caption>
        <thead>
          <tr className="border-b border-ink">
            <th scope="col" className="w-[28%] px-3 sm:px-5 py-3 font-mono text-[11px] sm:text-xs uppercase tracking-widest text-graphite font-normal">
              Job
            </th>
            <th scope="col" className="px-3 sm:px-5 py-3 font-mono text-[11px] sm:text-xs uppercase tracking-widest text-graphite font-normal">
              The usual stack
            </th>
            <th scope="col" className="px-3 sm:px-5 py-3 font-mono text-[11px] sm:text-xs uppercase tracking-widest text-ink font-normal bg-highlighter">
              PersonPress
            </th>
          </tr>
        </thead>
        <tbody>
          {ROWS.map(({ job, stack, personpress }) => (
            <tr key={job} className="border-b border-border last:border-0 align-top">
              <th scope="row" className="px-3 sm:px-5 py-4 text-sm font-medium text-ink break-words">
                {job}
              </th>
              <td className="px-3 sm:px-5 py-4 text-sm text-graphite break-words">{stack}</td>
              <td className="px-3 sm:px-5 py-4 text-sm text-ink break-words">{personpress}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
