---
title: 'Homepage restructure for SEO, AEO, GEO and conversion'
type: 'feature'
created: '2026-12-14'
status: 'done'
baseline_commit: '5968672377c95921fda7bf04904339cf8fe4b402'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/planning-artifacts/keyword-research-homepage-2026-12-14.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The homepage describes the product as it was at launch: WordPress, Webflow, LinkedIn and X only, no video clips, no Instagram, Facebook or Threads, no Plan My Week, no analytics. Eight of its claims are now wrong (FLUX.1, "Priority support", "full access" in the trial, platform lists). It targets no researched keyword, its FAQ answers are not written to be quoted by answer engines, and every CTA sends visitors to `/dashboard`, not to sign-up.

**Approach:** Rebuild `/` as a problem-to-value narrative around the positioning the research found unowned: one idea or one recording becomes a blog post, social posts for five networks and video clips, all in the user's voice, approved before anything publishes. Target "AI content creator" and "AI content creation tool", and answer the AI Overview questions in quotable form. Put a demo slot in the hero that shows a product screenshot now and takes the demo video later. Fix every stale claim from one shared plans module.

## Boundaries & Constraints

**Always:** Every claim must be backed by shipped code (the inventory in Design Notes). Use brand constants from `lib/brand.ts`. No em-dash, no double-dash, no emoji, icons from lucide only. No banned AI-trope words ("elevate", "delve", "unlock", "seamless", "supercharge", "game-changer"). Sentence-case headings in Playfair. Every FAQ answer opens with a direct one-sentence answer. Feature names follow [Feature] + [Action] + [Platform] wherever a name is given.

**Ask First:** Any testimonial, customer count, rating or logo wall (none exist). Showing clipping hour limits on the homepage (the backend marks them as placeholders). Changing pricing or plan limits.

**Never:** Inventing social proof or competitor facts. Naming competitors on the homepage (comparison pages already do that). Touching persona, comparison or other public pages beyond the shared CTA target. Building the demo video itself (deferred spec). Claiming TikTok, YouTube, X analytics, white-label output, recurring posts or cloud clip export.

</frozen-after-approval>

## Code Map

- `frontend/app/page.tsx` -- current 564-line homepage; metadata at 15-40, JSON-LD at 42-150, stale arrays `PLATFORMS`/`ROI_ITEMS`/`*_FEATURES`/`FAQ_ITEMS` at 145-230, sections 252-559. Rewrite it as a thin composition of section components.
- `frontend/app/_components/FaqAccordion.tsx` -- reuse for the FAQ.
- `frontend/app/(public)/pricing/page.tsx:40-62` -- plan offers and `COMPARISON_ROWS`; the source of truth for prices and limits ($29 / $49 / $149; 2/5/20 clients; 10/30/unlimited campaigns; 1/4/unlimited roadmaps; 10/30/100 images). Its rows "X and LinkedIn" and "Priority support" are stale too.
- `frontend/components/marketing/PublicHeader.tsx`, `PublicFooter.tsx:77` -- "Start Free Trial" and "Sign up" link to `/dashboard`; `NAV_LINKS` anchors must match the new section ids.
- `frontend/components/ui/PlatformIcon.tsx` -- platform icons for the platforms strip.
- `frontend/public/images/landing/*.png` -- existing real screenshots (approval gate, voice profile, plan-my-week, connections, dashboard) for the sections and the hero demo poster.
- Existing pages to link from feature cards: `/brand-voice-generator`, `/ai-video-clip-maker`, `/headless-blog-api`, `/ai-blog-writer-for-saas-founders`, `/ai-content-for-coaches`, `/white-label-content-for-agencies`, `/pricing`, `/blog`.
- `frontend/__tests__/app/brandJsonLd.test.tsx` -- existing home JSON-LD test to extend.

## Tasks & Acceptance

**Execution:**
- [x] `frontend/components/marketing/plans.data.ts` (new) -- plan names, prices, descriptions and per-plan limits plus shared feature lines; homepage and `/pricing` both import it; drop "Priority support", replace "X and LinkedIn" and "WordPress publishing" rows with an accurate "Publishing to WordPress, Webflow, GitHub Pages, LinkedIn, X, Instagram, Facebook and Threads" row -- one source, no drift.
- [x] `frontend/components/marketing/home/*.tsx` (new) -- sections in this order: `Hero` (tagline eyebrow, keyword H1, subhead, primary CTA, secondary "See how it works", `HeroDemo`), `ProblemSection`, `HowItWorks` (3 steps), `OneIdeaEveryFormat` (feature cards linking to the pages above), `PlatformsStrip` (platform + formats from Design Notes), `AudienceSection` (founders, coaches and consultants, agencies), `ToolStackComparison` (PersonPress vs a generic writing assistant, clip tool and scheduler, by job, no brand names), `TrustSection` (approval gate, audio-only upload deleted after transcription, no card), `PricingSummary` (from plans.data), `HomeFaq`, `FinalCta` -- each a server component, client only where interaction needs it.
- [x] `frontend/components/marketing/home/HeroDemo.tsx` (new) -- framed 16:9 media slot with optional `videoSrc`/`posterSrc` props; with no video it renders the poster screenshot via `next/image` with descriptive alt; with a video it renders muted, looping, `playsInline` autoplay that respects `prefers-reduced-motion` (poster only) -- the deferred video drops in by passing props.
- [x] `frontend/app/page.tsx` -- new metadata (Design Notes), JSON-LD: WebSite, Organization (unchanged facts), SoftwareApplication with the accurate `featureList` and an `AggregateOffer` 29 to 149 USD, FAQPage built from the same FAQ data; compose the sections; keep `EmailCaptureWidget`.
- [x] Sign-up CTAs on the homepage, `PublicHeader` and `PublicFooter` "Sign up" go to `/register`; update header `NAV_LINKS` to the new anchors (`#how-it-works`, `#features`, `#pricing`, `#faq`).
- [x] Tests -- homepage renders one h1 and the section headings in order; every CTA links to `/register`; FAQPage JSON-LD matches the visible FAQ; SoftwareApplication `featureList` and offers match `plans.data`; no forbidden claims render (FLUX, "Priority support", "TikTok", "YouTube"); `HeroDemo` renders an img without a video and a muted looping video with one, and the poster only under reduced motion; `/pricing` still renders from plans.data.

**Acceptance Criteria:**
- Given the built homepage, when its HTML is fetched, then the title is the target title, there is exactly one h1, and the JSON-LD parses with WebSite, Organization, SoftwareApplication and FAQPage.
- Given a visitor at 375px and 1280px, when they scroll the page, then every section is readable with no horizontal scroll and the primary CTA is visible in the first viewport.
- Given the homepage and `/pricing`, when their plan prices and limits are compared, then they are identical.
- Given axe on the homepage, when it runs, then there are no violations.

## Design Notes

Metadata: title "AI Content Creator That Writes in Your Voice | PersonPress" (about 58 characters). Description, max 155 characters: "Turn one idea or one recording into a blog post, social posts and video clips in your own voice. You approve everything. Free for 14 days, no card."

Hero: eyebrow line above the H1 is the tagline `BRAND_TAGLINE` ("Publish the expertise only you have."), styled small, not a heading. H1 carries the head keyword and matches the title tag: "The AI content creator that writes in your voice." Subhead covers the repurposing terms: "One idea or one recording becomes a blog post, posts for LinkedIn, X, Instagram, Facebook and Threads, and short video clips. You approve everything before it goes live." Primary CTA "Start free for 14 days", micro-copy "No card required".

Shipped facts the copy may use: publishing to WordPress (self-hosted and .com), Webflow, GitHub Pages, a headless blog API, X (posts, threads, polls, images, video), LinkedIn (profile or company page; posts, images, polls, document carousels, video), Instagram (feed, carousel, Story, Reel), Facebook Page (feed, Story, Reel), Threads (posts, carousels, video). Brand voice from a website URL, up to three samples and three reference URLs. Plan My Week builds a week of posts for LinkedIn, X, Facebook and Instagram from one brain dump. Clipping runs in the browser; only the audio is uploaded, for transcription, then deleted. AI clip suggestions, captions, face-tracking reframe, pause cleanup, clip to Campaign. Analytics for Facebook, Instagram, Threads and LinkedIn company pages. Up to 20 client voices on Agency. Trial: 14 days on Growth limits, no card.

FAQ (each starts with a direct answer): Is there an AI that creates content in my own voice? How do I use AI to repurpose content? Does PersonPress publish without my approval? Which platforms can it publish to? Can it turn my videos into short clips? What does the free trial include? Who is PersonPress best for?

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass.
- `cd frontend && npx eslint app/page.tsx components/marketing app/(public)/pricing` -- expected: no findings.
- `cd frontend && npm run build` -- expected: success.

**Manual checks:**
- Browser preview of `/` at 1280px and 375px: hero, demo poster, platform strip and pricing render; run axe; check the page source for one h1 and valid JSON-LD.

## Suggested Review Order

1. `frontend/components/marketing/plans.data.ts` -- single source for prices, limits, trial and JSON-LD offers.
2. `frontend/app/page.tsx` and `frontend/components/marketing/home/home.data.ts` -- metadata, JSON-LD, FAQ and featureList.
3. `frontend/components/marketing/home/Hero.tsx`, `HeroDemo.tsx`, `HeroDemoVideo.tsx` -- keyword H1, demo slot, pause control.
4. Remaining sections in `frontend/components/marketing/home/` in page order.
5. `frontend/app/(public)/pricing/page.tsx`, `frontend/app/(app)/account/PlanPickerClient.tsx` -- now read plans.data.
6. `frontend/components/marketing/PublicHeader.tsx`, `PublicFooter.tsx`, `frontend/app/_components/FaqAccordion.tsx` -- CTA targets, nav, hidden-until-found answers.
7. Tests: `frontend/__tests__/app/HomePage.test.tsx`, `PricingPage.test.tsx`, `components/marketing/HeroDemo.test.tsx`, `PublicHeader.test.tsx`, `components/FaqAccordion.test.tsx`.
