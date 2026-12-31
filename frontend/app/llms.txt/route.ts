import { appLabel } from "@/lib/aiApps";
import { BRAND_NAME, LEGACY_BRAND_NAME } from "@/lib/brand";
import { APP_PLANS_LINE } from "@/components/marketing/mcp/mcp.data";
import { LOWEST_PRICE, TRIAL_DAYS } from "@/components/marketing/plans.data";
import { MCP_GUIDE_HREF, MCP_PAGE_HREF, UNLESS_FULL_ACCESS, aiAgentsEnabled } from "@/lib/aiAgentsSwitch";

const BASE_URL = (process.env.NEXT_PUBLIC_APP_URL ?? "https://www.personpress.com").replace(/\/$/, "");

export const dynamic = "force-static";

const MCP_LINES = `
- [MCP server](${BASE_URL}${MCP_PAGE_HREF}): Lets an AI app such as ${appLabel("claude")} or ${appLabel("chatgpt")} write Campaigns and plan the week in a PersonPress account, in the brand voice. By default the work waits for a person's review. With Full access an agent can publish on its own.
- [MCP server setup guide](${BASE_URL}${MCP_GUIDE_HREF}): Steps for each AI app, everything an agent can do, the limits, and how to stop access. ${APP_PLANS_LINE}`;

// Plain-text summary of PersonPress for generative AI crawlers, following the
// llms.txt convention (https://llmstxt.org/). Curates the main public routes; the
// full URL set (including blog posts) lives in sitemap.xml, linked below.
function buildLlmsTxt(): string {
  return `# PersonPress

> PersonPress is an AI content creator that writes in your voice. It learns your brand voice and turns one idea or one recording into a blog post, social posts and short video clips that sound like you, not generic AI. You approve everything before it publishes to WordPress, Webflow, GitHub Pages, LinkedIn, X, Facebook, Instagram, Threads and YouTube${UNLESS_FULL_ACCESS}.

${BRAND_NAME} was formerly called ${LEGACY_BRAND_NAME}. It is the same product, now at ${new URL(BASE_URL).host}.

PersonPress is built for SaaS founders, business coaches, and marketing agencies who need consistent, on-brand publishing without writing everything themselves. It extracts your voice from existing content, structures every article for SEO, and runs the full idea-to-published loop after a single review.

## Core pages

- [Home](${BASE_URL}): AI content creator that writes in your voice. One idea or one recording becomes a blog post, posts for LinkedIn, X, Instagram, Facebook and Threads, and short video clips, all approved by you before they publish${UNLESS_FULL_ACCESS}.
- [Pricing](${BASE_URL}/pricing): Plans from $${LOWEST_PRICE} per month for individuals, growing businesses, and agencies. ${TRIAL_DAYS}-day free trial, no credit card required.
- [About the founder](${BASE_URL}/about): Boris Kwayep, founder of PersonPress, and why he built it.
- [Blog](${BASE_URL}/blog): Insights on AI writing, brand voice, and content strategy.

## Product

- [Brand Voice Generator](${BASE_URL}/brand-voice-generator): Extracts your brand voice from existing content and applies it to every blog post and social update automatically.
- [AI Video Clip Maker](${BASE_URL}/ai-video-clip-maker): Turns a long local recording into captioned vertical clips (transcription, AI clip suggestions, trim, pause removal, face-tracked reframe, captions) exported in desktop Chrome or Edge, then published as YouTube Shorts, Instagram and Facebook Reels and Stories, X, LinkedIn and Threads video posts with text in your brand voice.
- [AI Social Media Content Planner](${BASE_URL}/social-media-content-planner): Plan My Week turns one brain dump into a week of posts for LinkedIn, X, Facebook and Instagram (0 to 14 each), with an optional blog post and images. Times are set in the client's timezone, every post can be edited before approval, and nothing is scheduled until you approve${UNLESS_FULL_ACCESS}.
- [GitHub Pages publisher](${BASE_URL}/github-publisher): Auto-publishes AI-written posts to Jekyll, Astro, Hugo, Next.js, or Eleventy repos with no config.
- [Headless Blog API](${BASE_URL}/headless-blog-api): Store blog content in PersonPress and fetch it on your own site through one API. A Contentful alternative built for blogs, with SEO data included.
- [Headless Blog API reference](${BASE_URL}/headless-blog-api/docs): Delivery token auth, all endpoints, parameters, error codes, and code examples.${aiAgentsEnabled() ? MCP_LINES : ""}

## Comparisons and alternatives

- [Best AI blog writers](${BASE_URL}/best-ai-blog-writers): Honest 2026 ranking of PersonPress, Writesonic, Jasper, and Copy.ai by publishing depth, voice fidelity, and price.
- [Jasper alternatives](${BASE_URL}/jasper-alternatives): PersonPress vs Jasper on voice fidelity, autonomous publishing, and price.
- [Copy.ai alternatives](${BASE_URL}/copy-ai-alternatives): PersonPress vs Copy.ai on blog publishing, voice fidelity, and price.
- [Writesonic alternatives](${BASE_URL}/writesonic-alternatives): PersonPress vs Writesonic on voice fidelity, social publishing, and price.

## By role

- [AI blog writer for SaaS founders](${BASE_URL}/ai-blog-writer-for-saas-founders): Learns your voice, writes SEO-structured articles, and publishes to your blog and social channels automatically.
- [AI content for coaches](${BASE_URL}/ai-content-for-coaches): Generates articles and social posts in your coaching voice so you stay visible without ghostwriters.
- [White-label content for agencies](${BASE_URL}/white-label-content-for-agencies): One workspace per client, each with its own brand voice, publishing to the client's channels.

## Contact

- Support email: support@personnapress.com

## Optional

- [Sitemap](${BASE_URL}/sitemap.xml): Full list of public URLs, including individual blog posts.
- [Privacy Policy](${BASE_URL}/privacy): How PersonPress handles your data.
- [Terms of Service](${BASE_URL}/terms): Terms for using PersonPress.
`;
}

export function GET(): Response {
  return new Response(buildLlmsTxt(), {
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}
