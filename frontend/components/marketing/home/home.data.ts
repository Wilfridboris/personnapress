/**
 * Homepage copy that more than one place reads: the FAQ (rendered and in the
 * FAQPage JSON-LD) and the feature list (SoftwareApplication JSON-LD).
 * Every claim here is backed by shipped code. No em-dash, no double-dash.
 */
import { PUBLISHING_LINE, TRIAL_DAYS, TRIAL_PLAN_ID, getPlan, planLimitLines } from "@/components/marketing/plans.data";
import { UNLESS_FULL_ACCESS, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";

export const HOME_TITLE = "AI Content Creator That Writes in Your Voice | PersonPress";
/** The full exception does not fit in a search result, so this line makes no promise while it exists. */
const REVIEW_LINE = aiAgentsEnabled() ? "Review it before it goes live." : "You approve everything.";
export const HOME_DESCRIPTION =
  `Turn one idea or one recording into a blog post, social posts and video clips in your own voice. ${REVIEW_LINE} Free for ${TRIAL_DAYS} days, no card.`;

export interface HomeFaqItem {
  question: string;
  answer: string;
}

const trialPlan = getPlan(TRIAL_PLAN_ID);
const agencyClients = getPlan("agency").limits.clients;

function joinList(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** Each answer opens with one direct sentence, so answer engines can quote it. */
export const HOME_FAQ: readonly HomeFaqItem[] = [
  {
    question: "Is there an AI that creates content in my own voice?",
    answer:
      "Yes, PersonPress is an AI content creator that learns your voice and writes in it. " +
      "It reads your website, up to three writing samples and up to three reference URLs, then builds a Brand Voice Profile with your tone, your sentence rhythm and the phrases you never use. " +
      "Every blog post and social post is drafted inside that profile, and you can review and edit the profile yourself.",
  },
  {
    question: "How do I use AI to repurpose content?",
    answer:
      "Start from one piece of source material and let one tool turn it into each format you need. " +
      "In PersonPress you type an idea or a rough brain dump and get a blog post plus posts for LinkedIn, X, Instagram, Facebook and Threads. " +
      "You can also open a podcast, webinar or call recording: PersonPress suggests the moments worth clipping, captions and reframes them, and drafts the post text for each clip. " +
      `You approve every piece before it is published or scheduled${UNLESS_FULL_ACCESS}.`,
  },
  {
    question: "Does PersonPress publish without my approval?",
    answer:
      `No, nothing publishes until you approve it${UNLESS_FULL_ACCESS}. ` +
      "Every campaign stops at an approval step where you can read and edit the blog post and each social post. " +
      "Once it is approved, it can be published right away or scheduled.",
  },
  {
    question: "Which platforms can it publish to?",
    answer:
      "PersonPress publishes to WordPress, Webflow, GitHub Pages, LinkedIn, X, Instagram, Facebook, Threads and YouTube, and serves your posts through a headless blog API. " +
      "WordPress can be self-hosted or WordPress.com, LinkedIn can be your profile or a company page, and Facebook posts go to a Page. " +
      "Instagram covers feed posts, carousels, Stories and Reels. YouTube covers Shorts.",
  },
  {
    question: "Can it turn my videos into short clips?",
    answer:
      "Yes, the AI Video Clip Maker turns a long recording into short vertical clips. " +
      "Your full recording stays on your computer. Only the audio is uploaded for transcription, then deleted, and only the clips you export are uploaded. " +
      "PersonPress suggests the clips, and you caption them, reframe them to vertical with face tracking and remove pauses in desktop Chrome or Edge. A clip can go straight into a Campaign with post text in your voice.",
  },
  {
    question: "What does the free trial include?",
    answer:
      `The free trial gives you ${TRIAL_DAYS} days on ${trialPlan.name} plan limits, with no card required. ` +
      `That covers ${joinList(planLimitLines(trialPlan).map((line) => line.replace(/ per month$/, "")))}, plus publishing to every supported platform. ` +
      "When the trial ends you can choose a plan, or your account becomes read-only and your content is kept for 30 days.",
  },
  {
    question: "Who is PersonPress best for?",
    answer:
      "PersonPress is best for people whose expertise is what they sell: founders, coaches and consultants, and the agencies that write for them. " +
      "It suits you if you want to publish often in your own voice, on a blog and several social networks, without stitching several tools together. " +
      "If you only need a scheduler, or only a clip editor, a single-purpose tool may be enough.",
  },
];

/** SoftwareApplication `featureList`. Shared lines come from plans.data. */
export const HOME_FEATURE_LIST: readonly string[] = [
  "Brand Voice Profile from a website URL, up to three writing samples and three reference URLs",
  "AI blog post writing with featured images",
  "Social posts for LinkedIn, X, Instagram, Facebook and Threads",
  "Plan My Week: a week of posts for LinkedIn, X, Facebook and Instagram from one brain dump",
  "AI video clip suggestions, with captions, face-tracking reframe and pause removal done in the browser",
  PUBLISHING_LINE,
  "Headless blog API",
  "Scheduled publishing",
  `Human approval before anything publishes${UNLESS_FULL_ACCESS}`,
  "Analytics for Facebook, Instagram, Threads and LinkedIn company pages",
  `Up to ${agencyClients} client voices on the Agency plan`,
];
