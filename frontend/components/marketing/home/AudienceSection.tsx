import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { getPlan } from "@/components/marketing/plans.data";
import { FOCUS_RING, SectionHeader } from "./ui";

const AGENCY_CLIENTS = getPlan("agency").limits.clients;

const AUDIENCES = [
  {
    title: "Founders",
    description:
      "Turn what you know about your market into a weekly blog post and the posts that go with it, without writing every word yourself.",
    href: "/ai-blog-writer-for-saas-founders",
    linkLabel: "PersonPress for SaaS founders",
  },
  {
    title: "Coaches and consultants",
    description:
      "Plan a full week of posts from one brain dump, in the voice your clients already know, and clip your sessions and webinars.",
    href: "/ai-content-for-coaches",
    linkLabel: "PersonPress for coaches",
  },
  {
    title: "Agencies",
    description: `Keep up to ${AGENCY_CLIENTS} client voices apart on the Agency plan, each with its own profile, connections and approval step.`,
    href: "/white-label-content-for-agencies",
    linkLabel: "PersonPress for agencies",
  },
];

export function AudienceSection() {
  return (
    <section aria-labelledby="audience-heading" id="who-its-for" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader
        id="audience-heading"
        eyebrow="Who it is for"
        title="Built for people whose expertise is the product"
      />
      <ul className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
        {AUDIENCES.map(({ title, description, href, linkLabel }) => (
          <li key={title} className="bg-paper p-8 flex flex-col">
            <h3 className="font-display text-xl font-bold text-ink mb-3">{title}</h3>
            <p className="text-sm text-graphite leading-relaxed text-pretty flex-1">{description}</p>
            <Link
              href={href}
              className={`mt-6 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite transition-colors ${FOCUS_RING}`}
            >
              {linkLabel}
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
