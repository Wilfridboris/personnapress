import type { Metadata } from "next";
import type { ReactNode } from "react";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { BRAND_NAME, BRAND_OG_IMAGE, BRAND_OG_IMAGE_HEIGHT, BRAND_OG_IMAGE_WIDTH, LEGACY_BRAND_NAME } from "@/lib/brand";
import Image from "next/image";
import Link from "next/link";
import {
  ArrowRight,
  BarChart3,
  CalendarDays,
  CalendarRange,
  CheckCircle2,
  Clock,
  FileText,
  ImageIcon,
  ListChecks,
  NotebookPen,
  ShieldCheck,
} from "lucide-react";
import { FaqAccordion } from "@/app/_components/FaqAccordion";

export const dynamic = "force-static";

const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");
const PATH = "/social-media-content-planner";
const PAGE_NAME = "AI Social Media Content Planner";

// Feature + Action + Platform (project naming rule for feature pages).
const TITLE = `${PAGE_NAME}: Write and Schedule Your Week on LinkedIn, X, Facebook and Instagram | ${BRAND_NAME}`;
const DESCRIPTION =
  "Turn one brain dump into a week of posts for LinkedIn, X, Facebook and Instagram, written in your voice and scheduled in your client's timezone once you approve them.";
const OG_ALT = `${BRAND_NAME} AI social media content planner: one brain dump turned into a scheduled week of posts for LinkedIn, X, Facebook and Instagram`;

export async function generateMetadata(): Promise<Metadata> {
  return {
    title: { absolute: TITLE },
    description: DESCRIPTION,
    alternates: { canonical: `${APP_URL}${PATH}` },
    openGraph: {
      title: TITLE,
      description: DESCRIPTION,
      type: "website",
      url: `${APP_URL}${PATH}`,
      images: [
        {
          url: BRAND_OG_IMAGE,
          width: BRAND_OG_IMAGE_WIDTH,
          height: BRAND_OG_IMAGE_HEIGHT,
          alt: OG_ALT,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title: TITLE,
      description: DESCRIPTION,
      images: [`${APP_URL}${BRAND_OG_IMAGE}`],
    },
  };
}

/** "a", "a and b", "a, b and c". */
function joinList(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

// Campaign formats per platform (backend/app/services/post_formats.py). One source for the list and the FAQ.
const FORMATS: Array<{ platform: string; formats: string[] }> = [
  { platform: "Instagram", formats: ["feed posts", "Reels", "Stories", "carousels"] },
  { platform: "Facebook Pages", formats: ["posts", "Reels", "Stories"] },
  { platform: "X", formats: ["posts", "threads", "polls", "multi-image posts", "video"] },
  { platform: "LinkedIn", formats: ["posts", "multi-image posts", "polls", "documents", "video"] },
  { platform: "Threads", formats: ["posts", "carousels", "video"] },
  { platform: "YouTube", formats: ["Shorts"] },
];

const FORMATS_SENTENCE = FORMATS.map(({ platform, formats }) => `${joinList(formats)} on ${platform}`).join("; ");

const jsonLdSoftwareApp = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  applicationCategory: "BusinessApplication",
  operatingSystem: "Web",
  url: `${APP_URL}${PATH}`,
  description:
    "AI social media content planner that turns one brain dump into a week of text posts for LinkedIn, X, Facebook and Instagram, with an optional blog post and images, and schedules them once you approve.",
  offers: {
    "@type": "Offer",
    price: "0",
    priceCurrency: "USD",
    description: "14-day free trial, no credit card required",
  },
  featureList: [
    "One brain dump becomes a week of AI-written posts",
    "0 to 14 posts per platform for LinkedIn, X, Facebook and Instagram",
    "Optional blog post for a connected WordPress or Webflow blog",
    "Optional images",
    "Posting times assigned automatically in the client's timezone",
    "Edit text, replace images or remove posts before approval",
    "Scheduled only after approval",
    "Campaign scheduling with reschedule and cancel",
    "Server-side publishing with catch-up after downtime",
    "Native scheduling of Reels, Stories, carousels, polls, documents, threads and video",
    "Month calendar filtered by platform",
    "Analytics for Facebook, Instagram, Threads and LinkedIn company pages",
  ],
};

const FAQ = [
  {
    question: "What does an AI social media content planner do?",
    answer: `It turns your raw notes into a planned week of posts. In ${BRAND_NAME}, Plan My Week reads one brain dump and writes text posts for LinkedIn, X, Facebook and Instagram in your brand voice, with optional images and an optional blog post, spreads them across the week and schedules them once you approve the plan.`,
  },
  {
    question: "How many posts does Plan My Week write?",
    answer:
      "You choose between 0 and 14 posts for each of LinkedIn, X, Facebook and Instagram. You can also add a blog post and ask for images to go with the posts. Both are optional.",
  },
  {
    question: "Can I edit the posts before I approve?",
    answer:
      "Yes. Before you approve the week you can edit the text of any post, replace its image or upload your own, and remove a post from the week.",
  },
  {
    question: "Does it pick the best time to post?",
    answer:
      "No. Plan My Week spreads posts across the week at set default hours per platform in your client's timezone. Once scheduled, you can reschedule or cancel any post from its Campaign.",
  },
  {
    question: "Does anything publish without my approval?",
    answer:
      `No. Nothing is scheduled until you approve the week${UNLESS_FULL_ACCESS}. After approval, each post becomes a Campaign you can still reschedule or cancel before it goes out.`,
  },
  {
    question: "Can I schedule Instagram Reels and other formats?",
    answer: `Yes, through Campaigns. You can schedule ${FORMATS_SENTENCE}. Each one publishes natively on its platform. Plan My Week itself writes text posts with optional images; Reels, Stories, Shorts, video, documents and Threads posts are Campaigns you build from your own media.`,
  },
  {
    question: "Is it an AI social media manager that posts for me?",
    answer: `It handles the writing and the automated social media posting, and you keep the final say${UNLESS_FULL_ACCESS}. Once the week is approved, ${BRAND_NAME} publishes each post from its servers at the scheduled time, so your computer can be off. If the service is down at a scheduled time, it catches up and publishes when it is back.`,
  },
  {
    question: "Which networks does it support?",
    answer:
      "Plan My Week writes for LinkedIn, X, Facebook and Instagram, and Campaigns can also publish to Threads and YouTube Shorts, with one account per network for each client. TikTok and Pinterest are not supported.",
  },
];

const jsonLdFaq = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: FAQ.map(({ question, answer }) => ({
    "@type": "Question",
    name: question,
    acceptedAnswer: { "@type": "Answer", text: answer },
  })),
};

const jsonLdBreadcrumb = {
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  itemListElement: [
    { "@type": "ListItem", position: 1, name: "Home", item: APP_URL },
    { "@type": "ListItem", position: 2, name: PAGE_NAME, item: `${APP_URL}${PATH}` },
  ],
};

const LINK_FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2";
const INLINE_LINK = `underline underline-offset-4 text-ink hover:text-graphite transition-colors ${LINK_FOCUS}`;

const STEPS: Array<{ step: string; icon: typeof NotebookPen; title: string; description: ReactNode }> = [
  {
    step: "01",
    icon: NotebookPen,
    title: "Write one brain dump",
    description:
      "Put down what is on your mind this week: ideas, client wins, opinions, half-finished thoughts. Choose how many posts each platform gets.",
  },
  {
    step: "02",
    icon: ListChecks,
    title: "Review the week",
    description: (
      <>
        Plan My Week writes every post in your{" "}
        <Link href="/brand-voice-generator" className={INLINE_LINK}>
          brand voice
        </Link>{" "}
        and lays them out with times already set. Edit any post&apos;s text, replace its image or upload your own, and
        remove posts you do not want.
      </>
    ),
  },
  {
    step: "03",
    icon: CheckCircle2,
    title: "Approve and it schedules",
    description:
      "Once the plan is approved, each post becomes a scheduled Campaign. Until then, nothing is booked and nothing goes out.",
  },
];

const PLANNED = [
  {
    icon: CalendarRange,
    title: "0 to 14 posts per platform",
    description: "Set a number for LinkedIn, X, Facebook and Instagram. Leave a platform at zero to skip it this week.",
  },
  {
    icon: FileText,
    title: "An optional blog post",
    description:
      "Add a full blog post written from the same brain dump. It publishes to your connected WordPress or Webflow blog at its scheduled time.",
  },
  {
    icon: ImageIcon,
    title: "Optional images",
    description:
      "Ask for images to go with the posts. Instagram posts need an image, so keep images on or upload your own for Instagram.",
  },
  {
    icon: Clock,
    title: "Timing in your client's timezone",
    description: `Each brand you write for is a client in ${BRAND_NAME}, with its own voice, timezone and connected accounts. Posts are spread across the week at set hours per platform in that timezone.`,
  },
  {
    icon: ShieldCheck,
    title: "An approval gate",
    description: `Nothing publishes without your approval${UNLESS_FULL_ACCESS}. You can read the whole week before a single post is scheduled.`,
  },
  {
    icon: CalendarDays,
    title: "A month calendar",
    description: "See every scheduled post on a month calendar and filter it by platform to check one feed at a time.",
  },
];

function ldScript(data: object) {
  return { __html: JSON.stringify(data).replace(/</g, "\\u003c") };
}

export default function SocialMediaContentPlannerPage() {
  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={ldScript(jsonLdSoftwareApp)} />
      <script type="application/ld+json" dangerouslySetInnerHTML={ldScript(jsonLdBreadcrumb)} />
      <script type="application/ld+json" dangerouslySetInnerHTML={ldScript(jsonLdFaq)} />

      <div className="-mt-8 -mx-4">
        {/* Hero */}
        <section className="max-w-6xl mx-auto px-6 pt-12 md:pt-20 pb-16 md:pb-20">
          <div className="max-w-3xl">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-6">Plan My Week</p>
            <h1 className="font-display text-4xl sm:text-5xl lg:text-6xl font-bold text-ink leading-tight tracking-tight text-balance break-words mb-6">
              The {PAGE_NAME} That Writes and Schedules Your Week on{" "}
              <span className="underline decoration-highlighter decoration-2 underline-offset-8 box-decoration-clone">
                LinkedIn, X, Facebook and Instagram
              </span>
            </h1>
            <p className="text-xl text-graphite leading-relaxed text-pretty mb-10 max-w-xl">
              Write down what is on your mind once. {BRAND_NAME} turns it into a week of posts in your voice, sets the
              times, and schedules everything the moment you approve.
            </p>
            <div className="flex items-center gap-4 flex-wrap">
              <Link
                href="/register"
                className={`inline-flex min-h-11 items-center gap-2 bg-ink text-paper font-medium px-8 py-4 shadow-brutal hover:shadow-none hover:translate-x-1 hover:translate-y-1 transition-all ${LINK_FOCUS}`}
              >
                Start Free Trial
                <ArrowRight className="size-4" aria-hidden="true" />
              </Link>
              <a
                href="#how-it-works"
                className={`inline-flex min-h-11 items-center text-sm text-graphite underline underline-offset-4 hover:text-ink transition-colors ${LINK_FOCUS}`}
              >
                See how it works
              </a>
            </div>
            <p className="font-mono text-xs text-graphite mt-4">14-day free trial. No credit card required.</p>
          </div>
        </section>
        <div className="border-t border-border" />

        {/* How it works */}
        <section id="how-it-works" className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14 max-w-3xl">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">How Plan My Week Works</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance mb-4">
              From one brain dump to a scheduled week
            </h2>
            <p className="text-graphite text-pretty">
              Plan My Week writes text posts, with optional images, for LinkedIn, X, Facebook and Instagram, plus an
              optional blog post.
            </p>
          </header>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-px border border-border bg-border">
            {STEPS.map(({ step, icon: Icon, title, description }) => (
              <div key={step} className="bg-paper p-8">
                <div className="flex items-start justify-between mb-6">
                  <span className="font-mono text-xs text-graphite">{step}</span>
                  <Icon className="size-5 text-graphite" aria-hidden="true" />
                </div>
                <h3 className="font-display text-xl font-bold text-ink mb-3 text-balance">{title}</h3>
                <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
              </div>
            ))}
          </div>
          <div className="mt-12 max-w-3xl border border-border overflow-hidden">
            <Image
              src="/images/landing/plan-my-week.png"
              alt="Plan My Week screen showing a week of planned posts across a blog and social platforms"
              width={640}
              height={400}
              sizes="(max-width: 768px) 100vw, 768px"
              loading="lazy"
              className="w-full h-auto"
            />
          </div>
        </section>
        <div className="border-t border-border" />

        {/* What gets planned */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14 max-w-3xl">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">What Gets Planned</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance mb-4">
              What one plan covers
            </h2>
            <p className="text-graphite text-pretty">
              Think of it as an AI social media manager for the drafting and the timing. You decide what goes out{UNLESS_FULL_ACCESS}.
            </p>
          </header>
          <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-px border border-border bg-border">
            {PLANNED.map(({ icon: Icon, title, description }) => (
              <li key={title} className="bg-paper p-8">
                <Icon className="size-5 text-ink mb-5" aria-hidden="true" />
                <h3 className="font-display text-lg font-bold text-ink mb-2 text-balance">{title}</h3>
                <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
              </li>
            ))}
          </ul>
        </section>
        <div className="border-t border-border" />

        {/* Formats */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 items-start">
            <header>
              <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">Schedule Every Format</p>
              <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance mb-4">
                Schedule Instagram Reels and every other format natively
              </h2>
              <p className="text-graphite text-pretty mb-4">
                Beyond the weekly plan, any Campaign can be scheduled in the formats each platform supports, listed
                here. Reels, Stories, Shorts, video, documents and Threads posts come from your own media, not from Plan
                My Week. Every Campaign can be rescheduled or cancelled until it goes out.
              </p>
              <p className="text-graphite text-pretty mb-4">
                Social media automation runs on our servers, not in your browser, so your computer can be off. If the
                service is ever down at a scheduled time, it catches up and publishes when it is back.
              </p>
              <p className="text-graphite text-pretty">
                Make Reels from a long recording with the{" "}
                <Link href="/ai-video-clip-maker" className={INLINE_LINK}>
                  AI Video Clip Maker
                </Link>
                .
              </p>
            </header>
            <ul className="border border-ink shadow-brutal bg-paper divide-y divide-border">
              {FORMATS.map(({ platform, formats }) => (
                <li key={platform} className="px-6 py-4 text-ink">
                  <span className="font-medium">{platform}:</span> {joinList(formats)}
                </li>
              ))}
            </ul>
          </div>
        </section>
        <div className="border-t border-border" />

        {/* Analytics */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <div className="flex flex-col sm:flex-row gap-6 items-start max-w-3xl">
            <BarChart3 className="size-6 text-ink shrink-0" aria-hidden="true" />
            <div>
              <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">After It Publishes</p>
              <h2 className="font-display text-2xl sm:text-3xl font-bold text-ink text-balance mb-4">
                See how the week performed
              </h2>
              <p className="text-graphite text-pretty">
                Analytics are available for Facebook, Instagram, Threads and LinkedIn company pages. X analytics are
                not included.
              </p>
            </div>
          </div>
        </section>
        <div className="border-t border-border" />

        {/* FAQ */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">FAQ</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance">
              Content planner questions answered
            </h2>
          </header>
          <FaqAccordion items={FAQ} />
        </section>
        <div className="border-t border-border" />

        {/* CTA */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <div className="border border-ink p-8 sm:p-12 shadow-brutal">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">Get Started</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink mb-4 text-balance">
              Plan next week from one page of notes.
            </h2>
            <p className="text-graphite mb-8 max-w-lg text-pretty">
              Bring your notes. {BRAND_NAME} writes the week, sets the times and waits for your approval.
            </p>
            <div className="flex flex-wrap items-center gap-4">
              <Link
                href="/register"
                className={`inline-flex min-h-11 items-center gap-2 bg-ink text-paper font-medium px-8 py-4 hover:bg-graphite transition-colors ${LINK_FOCUS}`}
              >
                Start Your Free Trial
                <ArrowRight className="size-4" aria-hidden="true" />
              </Link>
              <Link
                href="/pricing"
                className={`inline-flex min-h-11 items-center text-sm text-graphite underline underline-offset-4 hover:text-ink transition-colors ${LINK_FOCUS}`}
              >
                See plans and pricing
              </Link>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
