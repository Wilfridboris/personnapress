import Link from "next/link";
import { ArrowRight, BarChart3, CalendarDays, Code2, FileText, MessageSquareText, Scissors, Fingerprint } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { FOCUS_RING, SectionHeader } from "./ui";

interface FeatureCard {
  icon: LucideIcon;
  /** [Feature] + [Action] + [Platform]. */
  title: string;
  description: string;
  link?: { href: string; label: string };
}

const FEATURES: FeatureCard[] = [
  {
    icon: Fingerprint,
    title: "Brand Voice Generator learns your voice from your website and samples",
    description:
      "Your tone, your sentence rhythm and the phrases you never use, kept in one profile that every draft is written inside.",
    link: { href: "/brand-voice-generator", label: "How the Brand Voice Generator works" },
  },
  {
    icon: FileText,
    title: "AI Blog Writer drafts and publishes posts to WordPress, Webflow and GitHub Pages",
    description:
      "SEO-structured blog posts with a featured image, written in your voice and published to the site you already run.",
    link: { href: "/ai-blog-writer-for-saas-founders", label: "The AI blog writer for SaaS founders" },
  },
  {
    icon: MessageSquareText,
    title: "Social Post Generator writes for LinkedIn, X, Instagram, Facebook and Threads",
    description:
      "Posts, threads, polls and carousels from the same idea, each shaped for its network and kept in your voice. Add your own photos or video for Stories and Reels.",
  },
  {
    icon: CalendarDays,
    title: "Plan My Week builds a week of posts for LinkedIn, X, Facebook and Instagram",
    description: "Write one brain dump about your week. PersonPress turns it into a planned week of posts for you to review.",
    link: { href: "/social-media-content-planner", label: "See the Social Media Content Planner" },
  },
  {
    icon: Scissors,
    title: "AI Video Clip Maker turns recordings into clips for Instagram, LinkedIn and X",
    description:
      "AI clip suggestions, then captions, face-tracking reframe and pause cleanup in your browser, and a Campaign with post text for each clip.",
    link: { href: "/ai-video-clip-maker", label: "See the AI Video Clip Maker" },
  },
  {
    icon: Code2,
    title: "Headless Blog API serves your posts to any website",
    description: "Run your own front end and pull approved posts from PersonPress, with no CMS to maintain.",
    link: { href: "/headless-blog-api", label: "Read about the Headless Blog API" },
  },
  {
    icon: BarChart3,
    title: "Post Analytics reports results from Facebook, Instagram, Threads and LinkedIn pages",
    description: "See how published posts perform on Facebook, Instagram, Threads and LinkedIn company pages, next to the content that made them.",
  },
];

export function OneIdeaEveryFormat() {
  return (
    <section aria-labelledby="features-heading" id="features" className="max-w-6xl mx-auto px-6 py-20 scroll-mt-16">
      <SectionHeader
        id="features-heading"
        eyebrow="What you get"
        title="One idea, every format, in your voice"
        intro="Write, repurpose, clip, schedule and publish from one place, all from the same Brand Voice Profile."
      />
      <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-px border border-border bg-border">
        {FEATURES.map(({ icon: Icon, title, description, link }) => (
          <li key={title} className="bg-paper p-8 flex flex-col">
            <Icon className="size-5 text-ink mb-5" aria-hidden="true" />
            <h3 className="font-display text-lg font-bold text-ink mb-3 text-balance">{title}</h3>
            <p className="text-sm text-graphite leading-relaxed text-pretty flex-1">{description}</p>
            {link ? (
              <Link
                href={link.href}
                className={`mt-6 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-ink underline underline-offset-4 hover:text-graphite transition-colors ${FOCUS_RING}`}
              >
                {link.label}
                <ArrowRight className="size-3.5" aria-hidden="true" />
              </Link>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
