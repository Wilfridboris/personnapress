---
title: 'Batch 15: WCAG 2.2 AA pass (s43)'
type: 'feature'
created: '2026-12-12'
status: 'done'
baseline_revision: 'c76a664'
baseline_commit: 'c76a664'
review_loop_iteration: 0
stories: ['34-43']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md'
warnings: ['one new dev dependency approved by Boris: axe-core 4.12.1 (already in node_modules through eslint-plugin-jsx-a11y)', 'two implementers in parallel on disjoint pages; kit and global CSS fixes owned by A', 'contrast and keyboard pass in the browser pane against local servers; ask Boris before starting Docker or servers', 'screen-reader pass is Boris sign-off']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Batches 1 to 14 moved the app onto the kit, but nobody has checked the main pages against WCAG 2.2 AA as a whole: automated rule violations, keyboard reach, visible focus, focus hidden under sticky bars, and colour contrast.

**Approach:** A committed axe check (axe-core in Vitest, jsdom) renders each of the ten main pages in their main states and fails on any serious or critical violation. A keyboard and contrast pass in the browser pane against the local app covers what jsdom cannot (contrast, real focus and sticky overlap). Every failure is fixed in the kit component or the page, never with a page-level patch over a kit component. Focus is never hidden by a sticky bar (WCAG 2.4.11).

## Boundaries & Constraints

**Always:**
- Pages: Dashboard, Content, Campaign page, Create (dialog and new Campaign flow), Blog, article editor, Clips (library and recording page), Plan My Week (form and week plan review), Client tabs (Profile, Brand voice, Connections), Account.
- axe runs with WCAG 2.0, 2.1 and 2.2 A and AA tags; fails on `serious` and `critical`; `color-contrast` is disabled in jsdom only (checked in the browser pass). No rule is disabled to make a page pass; a genuine false positive is documented in the test with the reason.
- Fixes use kit components (Button, Field, InlineAlert, Dialog, Tabs, ChoiceGroup, StatusBadge, MediaThumb, PageHeader). Copy rules: no em-dash or double dash, no exclamation marks, no emoji, sentence case, lucide-react icons only, brand PersonnaPress, never "draft" for an article.
- Sticky bars (approve footer, publish bar, file-needed banner, app header) never cover the focused element: a shared scroll-padding or scroll-margin rule driven by CSS variables, plus a test that each sticky bar sets its variable.
- Boundary test stays green: nothing outside the Clips area mentions `lib/clipping` or `components/clipping`; the Clips a11y test lives under `__tests__/components/clipping/`.
- Add `axe-core` `4.12.1` as an exact devDependency (Boris approved); no other dependency, no `npm run build`, no git stash, no backend change expected. Never print or grep `backend/.env`.

**Ask First:** any backend change; any change of a kit component's public props; starting Docker, Supabase or local servers for the browser pass.

**Never:** disabling axe rules to pass; public marketing pages; Playwright.

### Shared helper (orchestrator, before implementers start)

- `frontend/__tests__/a11y/axe.ts`: `expectNoSeriousViolations(container, { disable?: string[], reason?: string })` running axe-core with the tags above, printing each violation's id, impact, help and target nodes on failure.

### Pages A (implementer A)

- Dashboard, Content, Campaign page, Create, Blog, article editor: one a11y test file per page (`__tests__/a11y/<page>.a11y.test.tsx`) rendering the page's client component in its main states (loaded with data, empty, error; Campaign page with an article and with destination cards; article editor open) with the mocks the existing page tests use.
- Owns every fix in those pages and all fixes in `frontend/components/ui/**` and `frontend/app/globals.css` (including the sticky focus rule and the variables the sticky bars set).

### Pages B (implementer B)

- Clips (library and recording page at steps 1, 2, 3 and 4), Plan My Week (form, generating, ready review with the edit sheet open), Client tabs (each tab), Account (each section): one a11y test file per page; the Clips file under `__tests__/components/clipping/`.
- Owns fixes in those pages' components. Any fix needed in `components/ui/**` or `globals.css` is reported to the orchestrator for A, not made by B. The sticky bars in B's pages (approve footer, file-needed banner) set the CSS variable A defines.

### Browser pass (orchestrator, after both implementers)

- With the local app running, in the browser pane: axe with `color-contrast` on each page, a keyboard-only walk (every action reachable, focus always visible, never under a sticky bar), at 1280 px and 375 px. Findings go back to A or B by ownership; fixed findings get a test where jsdom can express it.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| axe on a listed page | main states rendered | no serious or critical violation | failure lists id, impact, nodes |
| Contrast | browser pass | no contrast violation on listed pages | fixed in tokens or component |
| Tab through a page | keyboard only | every action reachable in a sensible order | N/A |
| Focus next to a sticky bar | Tab into content under the footer | focused element scrolls clear of the bar | N/A |
| Open and close a dialog or sheet | keyboard | focus moves in, Esc closes, focus returns | N/A |

</frozen-after-approval>

## Code Map

- `frontend/vitest.config.ts` (jsdom) and existing page tests under `frontend/__tests__/` for mocks.
- Kit: `frontend/components/ui/*`; global styles `frontend/app/globals.css`.
- Sticky bars: `components/roadmap/StickyApproveFooter.tsx`, the Campaign `PublishBar`, `components/clipping/FileNeededBanner.tsx`, the app header in `components/layout/`.

## Tasks & Acceptance

**Execution:**
- [x] Orchestrator: devDependency and shared helper.
- [x] A: six page a11y tests, fixes, sticky focus rule and variables, tests.
- [x] B: four page a11y tests, fixes in its pages, sticky variables in its bars, tests.
- [ ] Orchestrator: browser contrast and keyboard pass; findings fixed by owner.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**File ownership:** A owns the six A pages' components, `components/ui/**`, `app/globals.css`, `components/layout/**` and its tests. B owns the Clips, Plan My Week, Client and Account components (`components/clipping/**`, `components/roadmap/**`, `components/clients/**`, `components/publishing/**`, `app/(app)/account/**`, `app/(app)/clients/**`, `app/(app)/roadmap/**`) and its tests. Shared helper and `package.json` by the orchestrator.

**Acceptance Criteria:**
- Given the axe check runs on the listed pages, when it completes, then it reports no serious or critical violations.
- Given keyboard only, when a user walks each listed page, then every action is reachable, focus is always visible and never hidden by a sticky bar.

## Design Notes

- **Tooling** (Boris): axe-core in Vitest for the committed check, plus one browser pass for contrast and real focus; no Playwright.
- **Screen reader** (Boris): the NVDA or VoiceOver walk of the ten pages is his sign-off.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/a11y __tests__/components/clipping` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- only if a backend file changes.

**Manual checks (Boris sign-off):**
- NVDA or VoiceOver walk of the ten pages.

## Design Notes (build)

- axe in jsdom found no serious or critical violation on any of the ten pages before fixes; the fixes came from manual review: unlabelled Create keyword and audience fields, contrast of light hints and placeholders, an unannounced Create start failure, heading order on Client cards and the Help page, focus loss after a writing-sample delete, the file banner under the mobile header, tab and menu outlines clipped by their scroll box.
- Sticky focus (WCAG 2.4.11): `--sticky-top`, `--sticky-bottom` set by `useStickyBar` (sum of visible bars that are stuck, measured with IntersectionObserver and ResizeObserver), `--app-header-height` in CSS; `html:has(#main-content)` scroll padding so public pages are unaffected; controls inside a stuck bar get a matching scroll-margin so focusing them never jumps. Dialog and the BlogEditor toolbar measure their sticky bars into `--modal-actions-height` and `--editor-toolbar-height`.
- Skip link "Skip to content" focuses `main` without a hash; not shown while the mobile drawer is open.

## Review Triage Log

Three reviews. About 30 findings patched, 0 deferred, 3 rejected (best-practice axe tags, outside WCAG AA scope; lighter placeholders, would fail contrast; finishing the hex and uppercase style migration, styling not accessibility). The browser pass is deferred to Boris's sign-off (he declined starting the local stack in this session).

## Verification Results

- `npx tsc --noEmit`: clean.
- `npx vitest run`: 218 files, 3210 tests passed (axe tests on all ten pages included).
- eslint on touched source files: only react-hooks errors that exist at baseline (fewer than baseline overall).
- Copy scan of added strings: clean.
- Backend unchanged.
- Not done, Boris sign-off: browser contrast and keyboard pass at 1280 and 375 px, NVDA or VoiceOver walk, and the browser-only criteria (1.4.3, 1.4.11, 2.4.7, 2.4.11 real layout, 2.4.1 skip link, 2.5.8 target size, 2.5.7 dragging, 1.4.10 reflow, 1.4.13, 4.1.3 announcements).

## Browser Pass (2026-12-14)

Run on the local stack (Supabase, API on 8000, Next dev on 3000) with axe-core 4.12.1 injected into the page, colour contrast on, tags wcag2a to wcag22aa, at 1280 and 375 px, plus a script that focuses every control and checks with `elementFromPoint` that no sticky or fixed bar covers it.

- axe, contrast included: no violations on Dashboard, Content, Campaign page (needs review and published), Create, Blog list, article editor, Clips library, Plan My Week form and review, Client Profile and Connections tabs, Account, Help. Brand voice tab had one serious violation (below).
- Fixed: Campaign page at 375 px. With five destinations the publish bar wraps to 289px, but the page kept a fixed 96px (`pb-24`) clearance, so the last controls (the X card's Connect) stayed under the bar at maximum scroll (2.4.11). The clearance now follows the measured bar: `pb-[max(6rem,calc(var(--sticky-bottom,0px)+2rem))]`. Same pattern on the Plan My Week review page for the approve footer (122px today, fixed 12rem clearance before). Tests in `ApprovalGateClient.test.tsx` and `RoadmapReviewClient.test.tsx`.
- Fixed: Brand voice tab, `aria-hidden-focus` (serious). The hidden file input behind "Upload content files" could take focus; it now has `tabIndex={-1}`. Test in `FileUploadPanel.test.tsx`.
- Keyboard: skip link shows on the first Tab, Enter moves focus to main with no hash, the next Tab lands on the first content control with a 2px outline. The delete account dialog takes focus on Cancel, keeps Tab inside, and Escape returns focus to the opener. Client tabs move with arrow keys and End, with the inset outline visible. The Create submit bar sets `--sticky-bottom` 69px only while stuck, 0 when in flow.
- Not covered: the Clips recording page returned 404 in the dev server from a working list link (route matched, global not-found rendered, no API call), so the clip studio steps were not walked. The same tab later showed the recording page loaded (title "twitch_test.mp4"), so this looks like a dev-server compile glitch, not a product bug; recheck at sign-off. Screen reader walk, 320px reflow, 200% zoom and dragging alternatives remain on Boris's sign-off.
- Out of scope, noted: the public `/blog` index has five `text-graphite/50` uppercase labels at 2.28:1 contrast (public pages are on this story's Never list). Dev-only hydration warnings on the Campaign page, Plan My Week form and Account page.

## Sign-off Walk (2026-12-14, second round)

Same local stack and helpers, plus a heading, landmark and live-region read of each page (a stand-in for a screen reader, not NVDA or VoiceOver) and a WCAG 1.4.12 text-spacing override. Real posts were not made; nothing was published.

- Clip studio: recording step 3 and the clip edit tabs (Trim, Clean up, Reframe, Captions) are axe clean with no covered control. Trim's start and end are `role=slider` and Reframe has a "Crop position" range, so dragging has single-pointer and keyboard alternatives (2.5.7). Discard shows Restore, a toast "... discarded." with Undo, and focus stays on the clip; Undo announces "... is kept." and returns focus. A reload on Edit returns to step 4 with the chosen clip and the "Choose the file" banner (Reopen only appears where the browser remembered the file).
- Fixed: on a phone or an unsupported browser a transcribed recording showed "Loading the clips." forever. The step waited for a clip count that only the editor workspace reports, and the gate never mounts it there, so the "The clip editor needs a computer" message and the transcript stayed hidden. The step now resolves to Pick clips when the gate reports no editor. Test in `RecordingPageSteps.test.tsx`; checked at 375 px.
- Reflow at 320 px: no horizontal overflow on the recording studio, Dashboard, Content, the Campaign page, Create, the article editor, Plan My Week review, Calendar, Client Connections, Account, onboarding and Post my media. At 640 px (200% zoom) with text-spacing overrides nothing is clipped; the flagged Content thumbnail duration badge is an `sr-only` span.
- Structure read: one H1 per page (the article editor's second H1 is the article's own heading inside the editor), no skipped heading levels, `lang="en"`, labelled navigation and status regions. Fixed: the auth pages (log in, sign up, verify email, password reset) and onboarding had no `main` landmark; both layouts now render `main`. Test `layoutLandmarks.test.tsx`.
- Fixed: Post my media's tab title had no "| PersonnaPress" suffix, because the parent `campaigns/new` layout's plain title passes no template down. The media layout now sets an absolute title. Test `PostMyMediaTitle.test.ts`.
- Fixed: on the Campaign page an empty Facebook or Instagram Post read "Ready: Post." over an empty field, while the publisher sends the LinkedIn text (Threads sends the X text). The field now says "Empty, so the LinkedIn post text is published." (b07 spec: "An added platform shows its current text or fallback"). Test in `SocialPostEditors.test.tsx`.
- Calendar item 18: the "Waiting for review" list shows the Needs review Campaigns (built in batch 9).
- Known, not fixed: the FileNeededBanner on the clip studio becomes sticky only after the scroll that sticks it, so the first focus into the 1368px Captions panel lands with its top edge under the banner; most of the panel stays visible, so 2.4.11 holds.
