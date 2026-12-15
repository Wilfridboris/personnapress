---
title: 'PersonPress brand rollout: name, logo mark, icons and OG image'
type: 'feature'
created: '2026-12-14'
status: 'done'
baseline_commit: 'fac517e725b1df8ff88f09db572a2b8fa7681f1c'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The product moved to personpress.com and has a new identity board ("PersonPress", open-quote mark, tagline "Publish the expertise only you have."). But every user-facing surface still says "PersonnaPress", the logo is a plain serif "P" PNG, and the OG image is a 128×128 file that the metadata declares as 1200×630.

**Approach:** Add one brand constant module and one SVG mark/lockup component. Rename all user-facing text to PersonPress across the frontend, backend emails and backend errors. Regenerate the favicon, app icons and OG image from the vector mark with a committed script. Put the lockup in the public header and footer, auth pages, mobile bars and the desktop sidebar. Tell search and AI engines that PersonnaPress is the former name.

## Boundaries & Constraints

**Always:** Palette and fonts stay as-is (they already match the board). The mark uses `currentColor`, so it works ink-on-paper and paper-on-ink. No em-dash or double-dash in copy. Icons come from lucide or the new mark, never emoji. Every JSON-LD Organization/SoftwareApplication/WebSite gets `alternateName: "PersonnaPress"`.

**Ask First:** Changing anything listed under Never. Rewriting homepage hero or section copy beyond the name swap, which belongs to the deferred homepage spec.

**Never:** Rename code identifiers, browser storage keys, the IndexedDB/cache name `personnapress-media`, comparison `personnapress:` field keys, env vars (`PERSONNAPRESS_DELIVERY_TOKEN`, `GITHUB_APP_SLUG`), the caption font alias, the export filename `personnapress-export-*` (frontend and backend must match), the git branch prefix, the ingestion User-Agent, the DB name, deploy/nginx/systemd/supabase files, the old-domain redirect, `support@personnapress.com` or any email address, the `sameAs`/social/listing URLs, or JSON-LD `legalName`. Do not touch `_bmad*`, `docs/` or `.claude/worktrees`.

</frozen-after-approval>

## Code Map

- `frontend/lib/brand.ts` (new) -- `BRAND_NAME`, `LEGACY_BRAND_NAME`, `BRAND_TAGLINE`, `BRAND_OG_IMAGE`; metadata and JSON-LD import these.
- `frontend/components/brand/BrandMark.tsx` (new) -- inline SVG mark; `BrandLogo` lockup = mark + wordmark (Inter 600, `tracking-tight`).
- `frontend/app/layout.tsx:28-62` -- title template, default title/description use the tagline, `siteName`, OG/Twitter images; icons at 36-40.
- `frontend/app/page.tsx:15-120` -- metadata + 3 JSON-LD blocks (keep `sameAs`, email, `legalName`); body text hits.
- `frontend/app/(public)/**` -- about 18 pages with text, JSON-LD names, explicit `/images/PersonnaPress-opengraph.png`; `blog/[slug]` publisher at 164.
- `frontend/app/github-publisher/{page,opengraph-image}.tsx`, `frontend/app/llms.txt/route.ts`, `frontend/public/site.webmanifest` (name, short_name, `theme_color` → `#F9F9F6`).
- `frontend/components/marketing/{comparisons.data,personas.data}.ts`, `ComparisonPage.tsx`, `PersonaPage.tsx`, `TerminalDemo.tsx:5` (rename the command to `personpress`), `PublicHeader.tsx:44-52`, `PublicFooter.tsx:16,88`.
- App UI text: `(auth)/login/page.tsx:17`, `register/page.tsx:12` (h1 wordmarks → lockup with accessible name), `RegisterForm.tsx:72`, `ForgotPasswordForm.tsx:191`, `components/layout/MobileTopBar.tsx:44`, `MobileDrawer.tsx:121`, `OnboardingFlow.tsx`, `CreateChoices.tsx:140`, `ExpandedProfileReview.tsx:199`, `BrandVoicePreview.tsx:9`, `AllClientsClient.tsx:123`, `GitHubConnect.tsx:456`, `PlatformConnectionsClient.tsx:295`, `lib/connectionCard.ts`, `lib/clipping/{capabilities,engine}.ts`, `hooks/useDocumentTitle.ts:16`, `campaigns/new/media/layout.tsx:7`, `account/support/page.tsx:11-14` (subjects only).
- `frontend/components/layout/sidebar.tsx:13-22` -- no brand today; add the lockup above `ClientSwitcher` (mark only at `w-14`, lockup from `lg`), linking to `/dashboard`.
- `backend/app/integrations/email.py:96-150` -- wordmark, footer, subjects and bodies; keep the addresses and social URLs.
- Backend user-facing strings: `services/{publishing,publish_dispatch,video_constraints,platform_limits,publish_results}.py`, `integrations/twitter.py:268`, `routers/campaigns.py:232`, `main.py:42`, `routers/public_articles.py:74`, `document_pdf.py:761`, `workers/publish.py:77` (PR body), `core/config.py:64` + `backend/.env.example:70` (display name only).
- Tests asserting text: the frontend and backend files listed in the inventory (OnboardingFlow, PlatformConnectionCard, ClipsArea, RecordingPageFocus, ArticleEditor titles, test_video_constraints, the *_publish tests, test_password_reset, etc.). Storage-key and export-filename assertions stay.
- Assets: `frontend/app/{icon.svg,icon.png,apple-icon.png,favicon.ico}`, `frontend/public/web-app-manifest-{192x192,512x512}.png`, `frontend/public/images/PersonnaPress-{logo,opengraph}.png` (delete after the references move).

## Tasks & Acceptance

**Execution:**
- [x] `frontend/lib/brand.ts`, `frontend/components/brand/BrandMark.tsx` -- create the constants, mark and lockup (path in Design Notes) -- one source of truth.
- [x] `frontend/scripts/generate-brand-assets.mjs` -- sharp script that writes the vector `app/icon.svg`, `icon.png` (96), `apple-icon.png` (180, Paper background with padding), `favicon.ico` (16/32/48 PNG-in-ICO written by hand), the manifest 192/512 PNGs, and `public/images/personpress-opengraph.png` (1200×630: Ink background, Paper mark with a Highlighter second piece, wordmark, tagline in a serif stack `Playfair Display, Georgia`). Run it and commit the outputs -- reproducible icons.
- [x] Public pages, layout, metadata, JSON-LD, llms.txt, manifest -- rename, add `alternateName`, point every OG/logo reference at `BRAND_OG_IMAGE` -- consistent entity for SEO/GEO.
- [x] Header, footer, auth, mobile bars, sidebar -- render `BrandLogo`/`BrandMark` -- the identity shows in the app.
- [x] App UI, backend strings, emails, config default -- rename user-facing text only -- full rename.
- [x] Tests -- update the text assertions; add a `BrandMark` render test (accessible name "PersonPress", `currentColor` fill) and a backend email test that asserts the "PersonPress" wordmark -- guard the rename.

**Acceptance Criteria:**
- Given the built frontend, when `rg -i "personnapress" frontend/app frontend/components frontend/lib frontend/hooks frontend/public` runs, then every remaining hit is on the Never list.
- Given the same check on `backend/app`, then only identifiers, addresses, URLs, the User-Agent, the DB name and the export filename remain.
- Given any public page, when its HTML is fetched, then `og:image` resolves to a real 1200×630 PNG and the JSON-LD has `name: "PersonPress"` and `alternateName: "PersonnaPress"`.
- Given the browser tab, home screen or a link preview, when the site loads, then the favicon and app icons show the new mark.
- Given the desktop sidebar at md (collapsed) and lg, when the app loads, then the mark (md) or lockup (lg) links to `/dashboard` with the accessible name "PersonPress home".

## Design Notes

Mark (viewBox 0 0 100 100): two point-symmetric L pieces.
```svg
<path d="M0 22A22 22 0 0 1 22 0H56V22A8 8 0 0 1 48 30H36A12 12 0 0 0 24 42V62H0Z"/>
<path d="M0 22A22 22 0 0 1 22 0H56V22A8 8 0 0 1 48 30H36A12 12 0 0 0 24 42V62H0Z" transform="rotate(180 50 50)"/>
```
`BrandMark` takes `className` and `title?`. It is decorative (`aria-hidden`) inside a labelled link and has `role="img"` plus a title when it stands alone. The OG PNG is committed, not built, so the server never needs local fonts.

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx eslint . && npx vitest run` -- expected: all pass.
- `cd backend && pytest -q` -- expected: all pass.
- `cd frontend && npm run build` -- expected: success.

**Manual checks:**
- Browser preview of `/`, `/login` and `/dashboard` (desktop and 375px): the lockup renders crisply, the favicon shows the new mark, and the OG PNG looks right when opened directly.

## Suggested Review Order

**Brand source of truth**

- Start here: name, legacy name, tagline and asset paths every surface imports.
  [`brand.ts:7`](../../frontend/lib/brand.ts#L7)

- Vector mark with currentColor; decorative unless titled.
  [`BrandMark.tsx:18`](../../frontend/components/brand/BrandMark.tsx#L18)

- Lockup used by every brand placement.
  [`BrandMark.tsx:49`](../../frontend/components/brand/BrandMark.tsx#L49)

**SEO and GEO entity**

- Root metadata: tagline titles, Paper theme color, OG from constants.
  [`layout.tsx:34`](../../frontend/app/layout.tsx#L34)

- JSON-LD names PersonPress, alternateName ties the old name.
  [`page.tsx:53`](../../frontend/app/page.tsx#L53)

- Old image URLs redirect so cached previews keep working.
  [`next.config.ts:35`](../../frontend/next.config.ts#L35)

**Brand placements**

- Desktop sidebar gains a home link: mark collapsed, lockup at lg.
  [`sidebar.tsx:30`](../../frontend/components/layout/sidebar.tsx#L30)

- Public header swaps the PNG for the lockup.
  [`PublicHeader.tsx:50`](../../frontend/components/marketing/PublicHeader.tsx#L50)

- Auth h1 is the lockup, named PersonPress.
  [`login/page.tsx:18`](../../frontend/app/(auth)/login/page.tsx#L18)

- Drawer brand becomes a home link.
  [`MobileDrawer.tsx:130`](../../frontend/components/layout/MobileDrawer.tsx#L130)

**Emails and backend**

- Email header and footer wordmark, same sans stack.
  [`email.py:102`](../../backend/app/integrations/email.py#L102)

**Peripherals**

- Reproducible icons, square logo and OG image from the vector path.
  [`generate-brand-assets.mjs:12`](../../frontend/scripts/generate-brand-assets.mjs#L12)

- Guard that fails if the old name returns in app copy.
  [`glossary-copy.test.ts:39`](../../frontend/__tests__/components/ui/glossary-copy.test.ts#L39)

- Backend wordmark test.
  [`test_welcome_email.py:50`](../../backend/tests/test_welcome_email.py#L50)
