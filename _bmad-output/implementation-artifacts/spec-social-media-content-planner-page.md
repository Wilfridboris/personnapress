---
title: 'Public landing page for Plan My Week: social media content planner'
type: 'feature'
created: '2026-12-14'
status: 'done'
baseline_commit: '5968672377c95921fda7bf04904339cf8fe4b402'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** PersonPress has no public page for Plan My Week, its strongest scheduling feature, so it cannot rank for the honest scheduling terms (content planner 1,300/mo KD 17, social media content planner 720, ai social media manager 720, social media automation tool 390, automated social media posting 320, ai social media posting 170, schedule instagram reels 140, ai social media scheduler 40 rising). "Social media scheduler" is off-limits because the product has no queues, slots or multi-account support.

**Approach:** Add a static feature page at `/social-media-content-planner` (exact-match slug for the 720 term that contains the 1,300 head term) built on the existing feature-page pattern, list it in the sitemap and llms.txt, and cover it with a page test.

## Boundaries & Constraints

**Always:**
- Head keyword "Content Planner" in H1 and title; both follow [Feature] + [Action] + [Platform], e.g. H1 "The AI Social Media Content Planner That Writes and Schedules Your Week on LinkedIn, X, Facebook and Instagram".
- Secondary terms appear naturally in H2s, body or FAQ: AI social media manager, social media automation, automated social media posting, schedule Instagram Reels, AI social media scheduler.
- Only these claims: one brain dump becomes a week of AI-written posts for LinkedIn, X, Facebook and Instagram (0 to 14 per platform), an optional blog post and optional images; times assigned automatically in the client's timezone; scheduled on approval. Campaign scheduling with reschedule and cancel, run on the server with catch-up after downtime. Native scheduling of Reels, Stories, carousels, polls, documents, threads and video on X, LinkedIn, Instagram, Facebook Pages and Threads. Month calendar filtered by platform. Nothing publishes without approval. Analytics for Facebook, Instagram, Threads and LinkedIn company pages.
- Brand via `@/lib/brand` constants; CTAs to `/register`; lucide-react icons only.

**Ask First:** changing the slug again; touching the homepage (the parent session is restructuring it in uncommitted work).

**Never:** queues or posting slots, best-time suggestions or "optimal times" (times are fixed defaults), drag-and-drop, week or day view, per-platform times on one Campaign, multiple accounts per network, bulk or CSV upload, failure alerts, team roles, TikTok, YouTube, Pinterest, X analytics, "social media scheduler" as the product category, Buffer/Hootsuite/Later comparisons. No em-dash, en-dash, double-dash, exclamation marks, emoji, AI-trope words (elevate, unlock, supercharge, unleash, delve, seamless, ultimate, transformative, game-changer, effortless). Visible copy never shows "PersonnaPress".

</frozen-after-approval>

## Code Map

- `frontend/app/(public)/ai-video-clip-maker/page.tsx` -- golden pattern: `force-static`, `APP_URL`/`PATH`, `generateMetadata` with `title.absolute`, canonical, OG image with width/height, twitter image absolute URL, SoftwareApplication + FAQPage JSON-LD, `FaqAccordion`, `LINK_FOCUS`, Paper Style classes (`shadow-brutal`, `font-display`, `text-graphite`, `bg-highlighter`).
- `frontend/app/(public)/copy-ai-alternatives/page.tsx:84-111` -- BreadcrumbList JSON-LD shape and `.replace(/</g, "\\u003c")` escaping.
- `frontend/app/(public)/layout.tsx` -- already renders PublicHeader/PublicFooter; the page must not add them again.
- `frontend/lib/brand.ts` -- BRAND_NAME, LEGACY_BRAND_NAME, BRAND_OG_IMAGE, BRAND_OG_IMAGE_WIDTH/HEIGHT.
- `frontend/app/sitemap.ts` -- static entry list; add next to `/ai-video-clip-maker`.
- `frontend/app/llms.txt/route.ts` -- "## Product" list.
- `frontend/__tests__/app/AiVideoClipMakerPage.test.tsx` -- test pattern (FaqAccordion mock, BANNED/TROPES regexes, sitemap check).
- `backend/app/routers/roadmaps.py:105-110` -- evidence: per-platform counts 0 to 14, `generate_images`.
- `backend/app/services/roadmap.py:304-339` -- evidence: fixed default hours per lane, timezone-aware slotting.

## Tasks & Acceptance

**Execution:**
- [x] `frontend/app/(public)/social-media-content-planner/page.tsx` -- create the page: hero (H1, subhead, Start Free Trial to `/register`, trial line), "How Plan My Week works" 3 steps (brain dump, review the week, approve and it schedules), "What gets planned" grid (posts per platform 0 to 14, optional blog, optional images, timezone timing, approval gate, month calendar), "Schedule every format" list (Reels, Stories, carousels, polls, documents, threads, video across X, LinkedIn, Instagram, Facebook Pages, Threads; reschedule/cancel; server-side with catch-up), analytics note, FAQ (6 to 8 items answering keyword questions honestly, including "Does it pick the best time to post?" answered truthfully), final CTA to `/register` plus `/pricing` link. JSON-LD: SoftwareApplication (name BRAND_NAME, alternateName LEGACY_BRAND_NAME, applicationCategory BusinessApplication, featureList, free-trial Offer), BreadcrumbList (Home, page), FAQPage from the same FAQ array.
- [x] `frontend/app/sitemap.ts` -- add the URL, priority 0.9, monthly.
- [x] `frontend/app/llms.txt/route.ts` -- add a Product line describing Plan My Week with the allowed claims.
- [x] `frontend/__tests__/app/SocialMediaContentPlannerPage.test.tsx` -- tests: H1 and title contain "Content Planner" and the four platforms; canonical ends with the slug; JSON-LD types are SoftwareApplication, BreadcrumbList, FAQPage with alternateName set; every "Start" CTA links to `/register`; visible copy has no BANNED chars, tropes, forbidden claims regex (queue|posting slot|best time to post suggestion|drag|tiktok|youtube|pinterest|hootsuite|buffer|later alternative|bulk|csv) except where the FAQ truthfully denies them, which the test must handle by scoping; no "PersonnaPress" in visible text; page is in sitemap and llms.txt.

**Acceptance Criteria:**
- Given a visitor at `/social-media-content-planner`, when the page renders, then one H1 carries "AI Social Media Content Planner" and LinkedIn, X, Facebook and Instagram, and every primary CTA goes to `/register`.
- Given a crawler, when it reads the page, then it finds canonical, OG and twitter images and three valid JSON-LD blocks.
- Given the claim rules, when copy is read, then no Never-list capability is asserted.

## Design Notes

FAQ about best times must be honest: "No. Plan My Week spreads posts across the week at set default hours per platform in your client's timezone. Once scheduled, you can reschedule or cancel any post from its Campaign." Never say times can be edited inside the plan before approval. Keep FAQ text identical between visible accordion and FAQPage JSON-LD (same array).

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors
- `cd frontend && npx vitest run __tests__/app/SocialMediaContentPlannerPage.test.tsx` -- expected: pass
- `cd frontend && npx vitest run` -- expected: no new failures
- `cd frontend && npm run build` -- expected: route listed as static

**Manual checks:**
- Browser at 1280px and 375px: no overflow, H1 wraps cleanly, CTAs reachable.

## Spec Change Log

- Review loop 1 (patch only, no loopback): reviewers found scope blur between Plan My Week and general Campaign scheduling, a misattributed formats sentence, the unexplained "client" term, no mention of editing before approval, an Instagram text-only claim that is false (Instagram needs an image), an analytics sentence implying a feedback loop, missing internal links and footer link, a wrap-unsafe H1 underline, and fragile test guards. All patched in code. Implementation also had to add the route to `frontend/proxy.ts` public allowlist (not in Code Map); future feature-page specs must list `proxy.ts`. Deferred: Offer `price: "0"` across all feature pages.

## Suggested Review Order

**Claims and copy (the risk in this change)**

- Single format source feeds both the list and the Reels FAQ, so they cannot drift.
  [`page.tsx:68`](../../frontend/app/(public)/social-media-content-planner/page.tsx#L68)

- FAQ array drives the accordion and FAQPage JSON-LD; check every answer against the allowed claims.
  [`page.tsx:110`](../../frontend/app/(public)/social-media-content-planner/page.tsx#L110)

- H1 carries head keyword and four platforms; underline now survives wrapping.
  [`page.tsx:256`](../../frontend/app/(public)/social-media-content-planner/page.tsx#L256)

- Title follows Feature + Action + Platform.
  [`page.tsx:28`](../../frontend/app/(public)/social-media-content-planner/page.tsx#L28)

**Structured data and discovery**

- SoftwareApplication with alternateName; breadcrumb and FAQ blocks follow.
  [`page.tsx:78`](../../frontend/app/(public)/social-media-content-planner/page.tsx#L78)

- Signed-out visitors would be redirected to /login without this allowlist entry.
  [`proxy.ts:29`](../../frontend/proxy.ts#L29)

- Sitemap, llms.txt and footer entries.
  [`sitemap.ts:68`](../../frontend/app/sitemap.ts#L68)
  [`route.ts:30`](../../frontend/app/llms.txt/route.ts#L30)
  [`PublicFooter.tsx:44`](../../frontend/components/marketing/PublicFooter.tsx#L44)

**Tests**

- Copy rules, JSON-LD, CTA targets, proxy pass-through, sitemap and llms.txt.
  [`SocialMediaContentPlannerPage.test.tsx:59`](../../frontend/__tests__/app/SocialMediaContentPlannerPage.test.tsx#L59)
