import type { Metadata } from "next";
import { UNLESS_FULL_ACCESS } from "@/lib/aiAgentsSwitch";
import { BRAND_NAME, BRAND_OG_IMAGE, BRAND_OG_IMAGE_HEIGHT, BRAND_OG_IMAGE_WIDTH, LEGACY_BRAND_NAME } from "@/lib/brand";
import Link from "next/link";
import {
  ArrowRight,
  AudioLines,
  Captions,
  Crop,
  FileVideo,
  Megaphone,
  Monitor,
  Scissors,
  Sparkles,
} from "lucide-react";
import { FaqAccordion } from "@/app/_components/FaqAccordion";

export const dynamic = "force-static";

const APP_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");
const PATH = "/ai-video-clip-maker";

// Feature + Action + Platform (project naming rule for feature pages).
const TITLE = "AI Video Clip Maker: Turn Recordings Into Clips for Instagram, LinkedIn and X | PersonPress";
const DESCRIPTION =
  "Turn a long podcast, webinar or call into captioned vertical clips on your own computer, then publish them as Reels, Stories and video posts with text in your voice.";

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
          alt: "PersonPress AI video clip maker: long recordings turned into vertical clips for Instagram Reels, LinkedIn and X",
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

const jsonLdSoftwareApp = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: BRAND_NAME,
  alternateName: LEGACY_BRAND_NAME,
  applicationCategory: "MultimediaApplication",
  operatingSystem: "Web (desktop Chrome or Edge for the clip editor)",
  url: `${APP_URL}${PATH}`,
  description:
    "Video clip maker that transcribes a long recording, suggests the strongest moments, and lets you trim, remove pauses, reframe to vertical with face tracking, caption and export clips in your browser, then publish them with post text in your brand voice.",
  offers: {
    "@type": "Offer",
    price: "0",
    priceCurrency: "USD",
    description: "14-day free trial, no credit card required",
  },
  featureList: [
    "Open a local video file; the recording stays on your computer",
    "Word-level transcription",
    "AI clip suggestions with titles and hooks",
    "Word-accurate trim",
    "Pause removal",
    "Vertical reframe with face tracking",
    "Captions with six styles and word corrections",
    "Export on your computer in desktop Chrome or Edge",
    "One-step Campaign with post text in your brand voice",
    "Publishing to YouTube Shorts, Instagram and Facebook Reels and Stories, X, LinkedIn and Threads",
  ],
};

const FAQ = [
  {
    question: "Does my full recording get uploaded?",
    answer:
      "No. The long recording stays on your computer. PersonPress takes the sound track out in your browser and uploads only that, so the recording can be transcribed. When you export a clip, the finished short clip is uploaded so it can be attached to a Campaign and published.",
  },
  {
    question: "How long do you keep the clips I post?",
    answer:
      "We delete the video from our storage 7 days after it is posted everywhere you chose, and the finished export of that clip goes with it, so keep your own copy. This does not change the posts on your social accounts. A clip you have not posted yet is kept.",
  },
  {
    question: "Which browsers and devices does the clip editor work on?",
    answer:
      "The editor runs in a current desktop version of Chrome or Edge on a laptop or desktop computer. It uses the video tools built into the browser to cut, reframe and caption the clip on your machine. On a phone or tablet you can still see your recordings, their status, how many clips each has, and the transcript, and the editor tells you plainly what it needs.",
  },
  {
    question: "Where can I publish the clips?",
    answer:
      `Clips publish through the Campaigns you already use: YouTube Shorts, Instagram Reels and Stories, Facebook Reels and Stories, X video posts, LinkedIn video posts and Threads video posts, on the accounts you have connected. You choose the platforms when you make the Campaign, and nothing goes out until you approve it${UNLESS_FULL_ACCESS}.`,
  },
  {
    question: "How does it find the best moments?",
    answer:
      "After transcription, PersonPress reads the transcript and suggests clips between 15 and 90 seconds, each with a title, a hook and a short reason it works. Clips start and end on whole words. You accept, discard or trim each one, or select words in the transcript to make your own.",
  },
  {
    question: "Who writes the post text for each clip?",
    answer:
      "When you make a Campaign from a clip, PersonPress drafts the post text from the words spoken in the clip, using the same Brand Voice Profile as your other Campaigns. You can edit every post before you approve it.",
  },
  {
    question: "How much transcription is included?",
    answer:
      "Each plan includes a monthly amount of transcription time and clip suggestion runs, shown on the pricing page and in the Clips area as you use them. Failed transcriptions are never counted.",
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

const STEPS = [
  {
    step: "01",
    icon: FileVideo,
    title: "Open the recording you already have",
    description:
      "Pick a podcast episode, webinar or client call from your computer. Only its sound is sent for transcription. The video never leaves your machine.",
  },
  {
    step: "02",
    icon: Sparkles,
    title: "Get clip suggestions from the transcript",
    description:
      "Every word gets a timestamp. PersonPress then suggests the moments worth sharing, each with a title, a hook and the reason it stands out.",
  },
  {
    step: "03",
    icon: Megaphone,
    title: "Edit, export and post in your voice",
    description:
      "Trim, cut pauses, reframe and caption. Export on your computer, then make a Campaign in one step with post text written in your brand voice.",
  },
];

const EDITOR_FEATURES = [
  {
    icon: Scissors,
    title: "Trim on word boundaries",
    description: "Drag or use the keyboard. Each edge snaps to a whole word, so no clip starts mid-syllable.",
  },
  {
    icon: AudioLines,
    title: "Remove pauses",
    description: "Cut the long silences inside a clip with one switch, and set how long a pause has to be before it goes.",
  },
  {
    icon: Crop,
    title: "Reframe to vertical",
    description: "Face tracking keeps the speaker in a 9:16 frame. Square and 16:9 are there too, and you can place the crop by hand.",
  },
  {
    icon: Captions,
    title: "Captions with six styles",
    description: "Burned-in captions follow the speech word by word. Fix any word without touching the transcript.",
  },
  {
    icon: Monitor,
    title: "Export on your computer",
    description: "The clip is rendered in your browser as a vertical MP4, up to 1080 by 1920, and checked against each platform's video rules.",
  },
  {
    icon: Megaphone,
    title: "One step to a Campaign",
    description: "Choose the platforms, and the clip lands in a Campaign with its post text drafted, waiting for your approval.",
  },
];

const PLATFORMS = [
  "YouTube Shorts",
  "Instagram Reels and Stories",
  "Facebook Reels and Stories",
  "X video posts",
  "LinkedIn video posts",
  "Threads video posts",
];

const LINK_FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2";

export default function AiVideoClipMakerPage() {
  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLdSoftwareApp) }} />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLdFaq) }} />

      <div className="-mt-8 -mx-4">
        {/* Hero */}
        <section className="max-w-6xl mx-auto px-6 pt-12 md:pt-20 pb-16 md:pb-20">
          <div className="max-w-3xl">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-6">Podcasts, webinars and calls</p>
            <h1 className="font-display text-4xl sm:text-5xl lg:text-6xl font-bold text-ink leading-tight tracking-tight text-balance mb-6">
              The AI Video Clip Maker That Turns Long Recordings Into Vertical Clips for{" "}
              <span className="relative">
                Instagram, LinkedIn and X
                <span className="absolute -bottom-1 left-0 w-full h-0.5 bg-highlighter" aria-hidden="true" />
              </span>
            </h1>
            <p className="text-xl text-graphite leading-relaxed text-pretty mb-10 max-w-xl">
              You recorded an hour of good material. PersonPress finds the best minute, cuts it to vertical with
              captions on your own computer, and posts it with text that sounds like you.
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
            <p className="font-mono text-xs text-graphite mt-4">
              14-day free trial. No credit card required. The editor runs in desktop Chrome or Edge.
            </p>
          </div>
        </section>
        <div className="border-t border-border" />

        {/* How it works */}
        <section id="how-it-works" className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">How It Works</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance">
              From one long recording to clips you can post
            </h2>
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
        </section>
        <div className="border-t border-border" />

        {/* Editor */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14 max-w-3xl">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">The Clip Editor</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance mb-4">
              Everything a short clip needs, and nothing it doesn&apos;t
            </h2>
            <p className="text-graphite text-pretty">
              No timeline to learn. You pick a moment, tidy it and check it in the preview. The preview skips the
              pauses you removed, so what you watch is what gets exported.
            </p>
          </header>
          <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-px border border-border bg-border">
            {EDITOR_FEATURES.map(({ icon: Icon, title, description }) => (
              <li key={title} className="bg-paper p-8">
                <Icon className="size-5 text-ink mb-5" aria-hidden="true" />
                <h3 className="font-display text-lg font-bold text-ink mb-2 text-balance">{title}</h3>
                <p className="text-sm text-graphite leading-relaxed text-pretty">{description}</p>
              </li>
            ))}
          </ul>
        </section>
        <div className="border-t border-border" />

        {/* Platforms */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 items-start">
            <header>
              <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">Where Clips Go</p>
              <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance mb-4">
                Publish to the video formats your accounts already use
              </h2>
              <p className="text-graphite text-pretty">
                A clip becomes an ordinary Campaign. You tick the platforms it goes to, PersonPress checks the video
                against each format&apos;s rules, and nothing is published until you approve it{UNLESS_FULL_ACCESS}.
              </p>
            </header>
            <ul className="border border-ink shadow-brutal bg-paper divide-y divide-border">
              {PLATFORMS.map((p) => (
                <li key={p} className="px-6 py-4 font-medium text-ink">
                  {p}
                </li>
              ))}
            </ul>
          </div>
        </section>
        <div className="border-t border-border" />

        {/* FAQ */}
        <section className="max-w-6xl mx-auto px-6 py-20">
          <header className="mb-14">
            <p className="font-mono text-xs text-graphite tracking-widest uppercase mb-4">FAQ</p>
            <h2 className="font-display text-3xl sm:text-4xl font-bold text-ink text-balance">
              Video clip questions answered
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
              Your next week of posts is already in last week&apos;s recording.
            </h2>
            <p className="text-graphite mb-8 max-w-lg text-pretty">
              Open it in PersonPress, pick the clips you like, and send them to a Campaign written in your voice.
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
                See plans and clipping allowances
              </Link>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
