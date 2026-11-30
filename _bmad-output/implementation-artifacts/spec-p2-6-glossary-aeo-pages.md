---
title: 'P2.6 Definitional / glossary pages for AEO'
type: 'feature'
created: '2026-09-18'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/docs/seo-aeo-geo-audit.md', '{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Audit section 6 (AEO score 6/10) flags a content gap: PersonnaPress has no answer-first definitional pages, so answer engines (Google AI Overviews, ChatGPT, Perplexity) have nothing clean to extract or cite for "what is..." queries in its domain.

**Approach:** Add four static marketing pages under a `/glossary` cluster: the `/glossary` hub plus three nested answer-first definition pages (`/glossary/what-is-brand-voice`, `/glossary/what-is-a-headless-blog-api`, `/glossary/what-is-ai-content-that-ranks`). Nesting is deliberate: a glossary is a hub-and-spoke cluster, so the `/glossary/` path segment reinforces the DefinedTermSet-to-DefinedTerm hierarchy at the URL level and matches the breadcrumb. Each definition leads with a 40-to-60-word direct answer, then depth, FAQ, and related links, and carries `DefinedTerm` + `FAQPage` + `BreadcrumbList` JSON-LD. The hub carries `DefinedTermSet` + `BreadcrumbList`. Mirror the existing persona-page architecture (data module + shared render component + thin route files).

## Boundaries & Constraints

**Always:** Follow the persona-page pattern (`personas.data.ts` + `PersonaPage.tsx` + thin `page.tsx` with `export const dynamic = "force-static"`). Reuse `FaqAccordion`, the Paper Style tokens/classes, and lucide-react icons only. Answer paragraph MUST be 40-60 words. Brand is `PersonnaPress` (double-n). Base URL fallback string is `https://www.personnapress.com`. JSON-LD serialized with `.replace(/</g, "\\u003c")`.

**Ask First:** Adding glossary terms beyond the three named here; changing the URL scheme away from nested question-style slugs under `/glossary/`.

**Never:** No em-dashes (`—`) or double-dashes (`--`) in any user-facing copy or JSON-LD text. No emojis. No new dependencies. Do not modify existing marketing pages' bodies, the auth/app routes, or backend. Do not put data fetching in these server components.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Visit `/glossary/what-is-brand-voice` | GET, static | H1 question, 40-60 word answer first, depth sections, FAQ, related links, CTA; three JSON-LD blocks (DefinedTerm, FAQPage, BreadcrumbList) | N/A |
| Visit `/glossary` | GET, static | Hub H1, intro, list of 3 term cards linking to each page; DefinedTermSet + BreadcrumbList JSON-LD | N/A |
| Crawler reads `/sitemap.xml` and `/llms.txt` | GET | Both include the 4 new URLs / a Definitions section | N/A |
| `NEXT_PUBLIC_APP_URL` unset | build/runtime | All canonical, OG, and JSON-LD URLs fall back to `https://www.personnapress.com` | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/marketing/personas.data.ts` -- pattern to mirror: typed data records + `buildPersonaJsonLd`. Copy the `metadata`/`faqItems`/`relatedLinks` shape and the JSON-LD `.replace` serialization.
- `frontend/components/marketing/PersonaPage.tsx` -- layout/styling reference (hero `-mt-8 -mx-4`, `font-display`, `text-ink`/`text-graphite`, `shadow-brutal` CTA, section dividers, related-links block, `bg-highlighter` CTA banner).
- `frontend/app/(public)/ai-blog-writer-for-saas-founders/page.tsx` -- thin route pattern: `dynamic = "force-static"`, `generateMetadata`, JSON-LD `<script>` blocks, render component.
- `frontend/app/_components/FaqAccordion.tsx` -- reuse as-is (`"use client"`, takes `{question, answer}[]`).
- `frontend/app/sitemap.ts` -- add 4 entries (`/glossary` priority 0.7, nested terms 0.6) following existing literal-array style.
- `frontend/components/marketing/PublicFooter.tsx` -- Resources column (lines 51-64); add a `/glossary` link.
- `frontend/app/llms.txt/route.ts` -- add a `## Definitions` section listing hub + 3 terms, matching existing bullet format.
- `frontend/app/(public)/layout.tsx` -- confirms `<main>` wrapper; pages use `-mt-8 -mx-4` to bleed like other marketing pages.

## Tasks & Acceptance

**Execution:**
- [ ] `frontend/components/marketing/glossary.data.ts` -- create: export `GlossaryTerm` type ({ slug, term, question, shortAnswer (40-60 words), metadata {title, description, canonicalPath}, breadcrumbLabel, sections: {heading, body}[], faqItems, relatedLinks }), a `GLOSSARY_TERMS` record for the 3 terms (canonicalPath values nested, e.g. `/glossary/what-is-brand-voice`), hub metadata, and `buildGlossaryTermJsonLd(term, appUrl)` (DefinedTerm + FAQPage + BreadcrumbList Home>Glossary>term) and `buildGlossarySetJsonLd(appUrl)` (DefinedTermSet with hasDefinedTerm + BreadcrumbList Home>Glossary). Author real copy for all three terms; no placeholders.
- [ ] `frontend/components/marketing/GlossaryTermPage.tsx` -- create: server component rendering answer-first layout (H1 question, prominent short-answer block, CTA row, mapped depth sections, FaqAccordion, related links, CTA banner). Reuse Paper Style classes from PersonaPage.
- [ ] `frontend/components/marketing/GlossaryIndex.tsx` -- create: hub component (H1, intro, grid of term cards linking to each definition, CTA banner).
- [ ] `frontend/app/(public)/glossary/page.tsx` -- create: thin route, `force-static`, metadata, DefinedTermSet + BreadcrumbList JSON-LD, renders GlossaryIndex.
- [ ] `frontend/app/(public)/glossary/what-is-brand-voice/page.tsx` -- create: thin route for term `brand-voice`.
- [ ] `frontend/app/(public)/glossary/what-is-a-headless-blog-api/page.tsx` -- create: thin route for term `headless-blog-api`.
- [ ] `frontend/app/(public)/glossary/what-is-ai-content-that-ranks/page.tsx` -- create: thin route for term `ai-content-that-ranks`.
- [ ] `frontend/app/sitemap.ts` -- edit: add `/glossary`, `/glossary/what-is-brand-voice`, `/glossary/what-is-a-headless-blog-api`, `/glossary/what-is-ai-content-that-ranks`.
- [ ] `frontend/components/marketing/PublicFooter.tsx` -- edit: add a `Glossary` link (to `/glossary`) in the Resources column.
- [ ] `frontend/app/llms.txt/route.ts` -- edit: add a `## Definitions` section listing the hub and 3 term pages.

**Acceptance Criteria:**
- Given any of the three term pages, when rendered, then the first text after the H1 is a single 40-to-60-word answer paragraph, and exactly three JSON-LD blocks are present (DefinedTerm, FAQPage, BreadcrumbList) with valid types.
- Given `/glossary`, when rendered, then it links to all three term pages and emits DefinedTermSet JSON-LD whose `hasDefinedTerm` lists all three.
- Given the four new routes, when built, then each has a self-referential canonical, OG, and Twitter metadata, and all four appear in `/sitemap.xml` and are referenced from `/llms.txt`.
- Given all new copy and JSON-LD text, when reviewed, then it contains no em-dash, no double-dash, no emoji, and spells the brand `PersonnaPress`.

## Design Notes

Question-style H1s ("What is brand voice?") are the correct AEO pattern for definitional pages and are an intentional exception to the `[Feature] + [Action] + [Platform]` feature-page naming rule (which governs product/feature pages, not glossary entries).

Short-answer block example (visually distinct, snippet-targeted):
```tsx
<p className="text-xl text-graphite leading-relaxed text-pretty mb-10 max-w-2xl border-l-2 border-ink pl-6">
  {term.shortAnswer}
</p>
```
DefinedTerm shape:
```ts
{ "@context": "https://schema.org", "@type": "DefinedTerm", name: term.term,
  description: term.shortAnswer, url: `${appUrl}${term.metadata.canonicalPath}`,
  inDefinedTermSet: `${appUrl}/glossary` }
```

## Verification

**Commands:**
- `cd frontend && npm run lint` -- expected: no new errors for the added files.
- `cd frontend && npx tsc --noEmit` -- expected: no type errors (glossary data/components type-check).
- `cd frontend && npm run build` -- expected: build succeeds; the 4 new routes are emitted as static.

**Manual checks:**
- View source of each term page: short answer is 40-60 words and first after H1; three JSON-LD blocks present and valid (paste into a schema validator).
- `/glossary` links to all three; footer shows the Glossary link; `/llms.txt` lists the Definitions section.
