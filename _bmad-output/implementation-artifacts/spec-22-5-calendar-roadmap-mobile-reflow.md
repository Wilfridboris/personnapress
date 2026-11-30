---
title: 'Story 22.5: Calendar, Roadmap Mobile Reflow and Overflow Audit'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: 'a4423b6d6e8648f7880ecec9fd5338b42cd1c1e1'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-22-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-22-4-connections-client-switcher-modals-mobile.md'
warnings: [oversized]
deferred:
  - summary: >-
      Enable viewport-fit=cover so the env(safe-area-inset-bottom) padding now on every fixed mobile bar takes effect in iOS standalone mode.
    evidence: |-
      No viewport export sets viewportFit; without it iOS keeps the layout viewport clear of the home indicator and env() resolves to 0. Turning it on also needs left/right inset handling for the shell and top bar in landscape, which is shell-wide work.
    location: >-
      frontend/app/(app)/layout.tsx
    severity: low
  - summary: >-
      Body scroll locks are per-component overflow:hidden save/restore; a shared lock helper (counted, iOS-safe) would avoid clobbering when overlays nest.
    evidence: |-
      MobileDrawer, Modal, RevoiceButton, UpgradePromptModal and WeekGrid each save and restore document.body.style.overflow; overflow:hidden alone does not stop iOS Safari rubber-band scrolling.
    location: >-
      frontend/components/roadmap/WeekGrid.tsx
    severity: low
  - summary: >-
      Zero-overflow at 375px was measured in a browser only on public pages; authenticated routes (calendar, roadmap, approval gate, clients, account, settings) were audited statically and by tests because the backend was not running.
    evidence: |-
      The implementation run measured scrollWidth == clientWidth on 18 public routes with a local dev server; app routes redirect to login without the FastAPI backend.
    severity: medium
---

<intent-contract>

## Intent

**Problem:** Below `md` the Content Calendar renders a cramped 7-column month grid, the Roadmap WeekGrid forces a 1260px-wide scroller and opens a 480px side drawer, the roadmap approve footer squeezes its button, and a static audit found several surfaces that can push the page wider than 375px (long unbreakable strings, prose tables, `whitespace-pre`). Fixed mobile bottom bars also ignore `env(safe-area-inset-bottom)` (deferred from 22.1 to 22.3).

**Approach:** Use `useIsMobile` (22.4) to render a mobile-only calendar day strip with a day detail panel and a single-column WeekGrid day accordion, keep the desktop markup untouched, turn the PostEditPanel drawer into a full-screen takeover with a sticky save/cancel bar on mobile, and fix every audit finding with `max-md:` or wrap-safe utilities. Add safe-area bottom padding to fixed mobile bars.

## Boundaries & Constraints

**Always:** Paper Style (`rounded-none`, ink `#111111`, white surfaces, `#E5E5E5` dividers); lucide-react icons only; no emojis, em-dash or double-dash in copy; 44px mobile targets; WCAG AA (buttons with `aria-expanded`/`aria-controls`/`aria-pressed`, dialog `role="dialog"` labelled, Esc closes, Tab trapped via `lib/focus.ts`, focus returns to the opening card); `motion-reduce:transition-none` on new transitions; 16px inputs on mobile.

**Block If:** none expected.

**Never:** backend changes; changing calendar data mapping, roadmap save/approve logic or PostEditPanel props; restructuring approval-gate files (`ApprovalGateClient.tsx`, `approval-panel.tsx`, `BlogEditor.tsx`, `SocialPostEditors.tsx`, `ImagePanel.tsx`) beyond appending classes; `viewport-fit=cover` (see Design Notes); swipe or drag gestures.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Calendar mobile | `< md`, month loaded | Header and chevrons unchanged above a strip `overflow-x-auto snap-x snap-mandatory`; one `min-w-[56px] snap-start` 44px+ button per day of the month (weekday abbr, date, post count); selected day `aria-pressed`, ink fill; panel below lists that day's posts as 44px rows or "Nothing scheduled on this day." | Loading skeleton and error copy unchanged |
| Calendar selection | open month / chevrons | Selected day = today when in the viewed month, else day 1; strip scrolls it into view | n/a |
| Calendar desktop | `>= md` | Existing `role="grid"` month grid, unchanged | n/a |
| Roadmap mobile | `< md` | No 1260px scroller; 7 rows, each `border-b border-[#E5E5E5]` with a 44px toggle (day, date, post count, chevron); first day with posts starts expanded; expanded row shows PostCards or the existing empty copy | n/a |
| Edit takeover | `< md`, tap a PostCard edit | Panel `fixed inset-0 z-[60] bg-[#FFFFFF] overflow-y-auto`, 44px `X` top-right, Save/Cancel (or Close) in a sticky bottom bar lifted by `--kb-offset`; body scroll locked; Esc closes; focus returns | Save errors shown as today |
| Edit desktop | `>= md` | Same 480px right drawer visuals; adds dialog role, Esc and focus handling only | n/a |
| Overflow | any route at 375px | `scrollWidth <= clientWidth` | n/a |

</intent-contract>

## Code Map

- `frontend/components/calendar/ContentCalendar.tsx` -- header L208-228; grid L245-316 (wrap unchanged as the desktop branch); `CalendarEntry` L69-131; `campaignsByDate` map reused by the strip. Add `selectedKey` state reset on month change (adjust during render, like ClientSwitcher).
- `frontend/components/roadmap/WeekGrid.tsx` -- desktop scroller L81-125 (keep as desktop branch); drawer L139-176 (mobile full-screen classes, dialog semantics, Esc, focus, scroll lock, `--kb-offset`).
- `frontend/components/roadmap/PostEditPanel.tsx` -- root L128-132 add `max-md:flex-1`; textarea L147 `max-md:text-base`; footer L233 becomes the mobile sticky bar (`data-modal-actions` style classes, buttons `flex-1 min-h-[44px]`).
- `frontend/components/roadmap/StickyApproveFooter.tsx` L49-79 -- stack below md, full-width 44px button, safe-area padding. `RoadmapReviewClient.tsx` needs enough bottom padding for the taller mobile footer.
- Reuse: `hooks/useIsMobile.ts`, `hooks/useKeyboardOffset.ts`, `lib/focus.ts` (`trapTabKey`, `getFocusableElements`), Modal close classes `MODAL_CLOSE_BUTTON_CLASSES`.
- Overflow audit fixes (static audit, Explore agent): `app/(public)/headless-blog-api/docs/page.tsx` L546 and L950 inline code (`break-all`); prose tables and long URLs in `app/(public)/blog/[slug]/page.tsx` L234, `app/(app)/campaigns/[id]/ApprovalGateClient.tsx` L308, `components/campaigns/BlogEditor.tsx` L131 (append `max-md:prose-table:block max-md:prose-table:overflow-x-auto max-md:[overflow-wrap:anywhere]`); `components/campaigns/TypewriterAnimation.tsx` L57/L62 (`whitespace-pre` -> wraps on mobile); `components/campaigns/FormatDraftPreview.tsx` L102/L125 (`break-words`); `components/clients/ClientCard.tsx` L41 and `app/(app)/clients/[id]/page.tsx` L62-68 (`break-all`); `components/clients/ClientDetail.tsx` L42 (`break-words`); `app/(app)/clients/[id]/connections/page.tsx` L15 and `app/(app)/clients/new/page.tsx` L11 (`px-8` -> `max-md:px-0`); `components/publishing/GitHubConnect.tsx` L182/L195 (stack and break identifier).
- Safe-area: `components/campaigns/CampaignList.tsx` L128 FAB, `app/(app)/campaigns/new/page.tsx` L726 sticky bar, `approval-panel.tsx` fixed footers L869/L945/L1317/L1605/L1635, `components/ui/Modal.tsx` action bar, `components/layout/ClientSwitcher.tsx` sheet.
- Tests: `__tests__/components/calendar/ContentCalendar.test.tsx` (16 tests, jsdom has no matchMedia so desktop renders); add mobile cases there and a new `__tests__/components/roadmap/WeekGrid.test.tsx`.

## Tasks & Acceptance

**Execution:**
- `ContentCalendar.tsx` -- mobile strip + day panel when `useIsMobile()`; desktop grid untouched.
- `WeekGrid.tsx`, `PostEditPanel.tsx` -- mobile accordion and full-screen editor; dialog a11y on both breakpoints.
- `StickyApproveFooter.tsx`, `RoadmapReviewClient.tsx` -- mobile stacking and padding.
- Overflow audit files listed in the Code Map -- class-only fixes.
- Safe-area files listed in the Code Map -- append `env(safe-area-inset-bottom)` padding/offset.
- Tests for each I/O row (mock `window.matchMedia`).

**Acceptance Criteria:**
- Given the calendar on mobile, when a day is tapped, then the panel below shows that day's posts and the strip keeps the month header and chevrons above it.
- Given the roadmap review on mobile, when a day row is toggled, then it expands or collapses and no element is wider than the viewport.
- Given a PostCard edit on mobile, then the editor fills the screen with a 44px close and a bottom Save/Cancel bar.
- Given any listed route at 375px, then there is no horizontal page scroll.
- Given `>= md`, then calendar grid, WeekGrid columns and the editor drawer look unchanged.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 12 (high 0, medium 4, low 8)
- defer: 3 (medium 1, low 2)
- reject: 14
- addressed_findings:
  - `[medium]` `[patch]` Escape closed the editor mid-save or mid-upload (Cancel is disabled then); PostEditPanel now sets `aria-busy` and WeekGrid ignores Escape while busy or during IME composition. Test added.
  - `[medium]` `[patch]` WeekGrid accordion expansion did not reset when a different week was shown; now re-derived during render on `weekStartDate` change. Test added.
  - `[medium]` `[patch]` Mobile day rows showed "Untitled post" for Meta-only campaigns and could use a whole post as the accessible name; title falls back through facebook, instagram and threads text (and empty blog titles), labels capped at 80 chars. Test added.
  - `[medium]` `[patch]` No test distinguished the today default from the day-1 fallback; added a mid-month (July 17) test.
  - `[low]` `[patch]` Strip centering fought `snap-start`; now aligns the selected day to the strip's start edge.
  - `[low]` `[patch]` Month chevrons were about 34px on mobile; `max-md:` 44px minimum.
  - `[low]` `[patch]` Day panel content change was not announced; panel heading is `aria-live="polite"`.
  - `[low]` `[patch]` Empty days displayed "0"; count now shown only when posts exist (accessible label unchanged).
  - `[low]` `[patch]` Accordion toggles lacked heading wrappers, region semantics and inner padding; wrapped in `h3`, panels `role="region"` labelled by their toggle, `px-1`.
  - `[low]` `[patch]` Approval panel pending bar repeated the safe-area padding and changed desktop `py-4`; now a single `max-md:` class.
  - `[low]` `[patch]` RoadmapReviewClient `max-md:pb-40` could be shorter than the stacked footer plus inset; now `calc(12rem+env(safe-area-inset-bottom))`.
  - `[low]` `[patch]` `[overflow-wrap:anywhere]` on whole articles broke ordinary words; switched to `max-md:break-words` in the three prose renderers.
- Rejected (noise or by design): "Scheduled null" label (calendar only lists published or scheduled approved campaigns, so a time always exists); `bg-highlighter` token (defined in globals.css and already used by the desktop grid); hard-coded Paper hex colours (epic convention); possible SSR flash (documented design note; data skeleton renders first); duplicated title logic with desktop CalendarEntry (desktop left untouched by AC5); prose `table:block` semantics (standard responsive pattern, chosen to avoid restructuring approval-gate markup); PostEditPanel footer affecting other callers (WeekGrid is its only caller); focus on switching campaigns while open (the editor covers the cards); opener unmounted on breakpoint crossing (focus falls back to body, harmless); day strip `aria-pressed` group with one tab stop per day (valid toggle-button group pattern); tests asserting class strings (jsdom has no layout); loading test strength; Esc discarding edits (matches the existing backdrop click); untested class-only overflow fixes.

## Design Notes

- "7-day week strip": the strip holds every day of the viewed month as 56px snap columns, so about six days are visible at once and scrolling moves through weeks; the month chevrons stay the only paging control (no swipe gestures, no second pager).
- Mobile and desktop branches are chosen with `useIsMobile` instead of dual CSS-hidden markup so tests and screen readers never see duplicated posts; SSR renders desktop, which is fine because both surfaces show a skeleton until client data loads.
- Safe area: the app does not set `viewport-fit=cover`, so iOS (browser and standalone) already keeps the layout viewport clear of the home indicator and `env(safe-area-inset-bottom)` resolves to 0. Bars get the padding now so they stay correct if `cover` is enabled; enabling `cover` itself stays deferred because it also needs left/right inset handling for the shell and top bar in landscape.

## Auto Run Result

- **Summary:** Mobile calendar day strip with a day panel, mobile roadmap day accordion, full-screen PostEditPanel takeover with a sticky keyboard-aware save bar and dialog a11y on both breakpoints, stacked roadmap approve footer, static 375px overflow audit fixes, and safe-area bottom padding on every fixed mobile bar.
- **Files changed:**
  - `frontend/components/calendar/ContentCalendar.tsx` -- mobile strip and day panel; desktop grid untouched.
  - `frontend/components/roadmap/WeekGrid.tsx` -- mobile accordion, full-screen editor, Esc, focus trap and return, scroll lock.
  - `frontend/components/roadmap/PostEditPanel.tsx` -- sticky mobile action bar, 16px textarea, `aria-busy`.
  - `frontend/components/roadmap/StickyApproveFooter.tsx`, `RoadmapReviewClient.tsx` -- stacked mobile footer and matching padding.
  - Overflow fixes: `headless-blog-api/docs/page.tsx`, `blog/[slug]/page.tsx`, `ApprovalGateClient.tsx`, `BlogEditor.tsx`, `TypewriterAnimation.tsx`, `FormatDraftPreview.tsx`, `ClientCard.tsx`, `clients/[id]/page.tsx`, `ClientDetail.tsx`, `clients/[id]/connections/page.tsx`, `clients/new/page.tsx`, `GitHubConnect.tsx`.
  - Safe area: `CampaignList.tsx`, `campaigns/new/page.tsx`, `approval-panel.tsx`, `Modal.tsx`, `ClientSwitcher.tsx`.
  - Tests: `ContentCalendar.test.tsx` (7 mobile cases), new `roadmap/WeekGrid.test.tsx` (10 cases), `CampaignList.test.tsx` class update.
- **Review:** 12 patches applied, 3 deferred, 14 rejected.
- **Follow-up review:** patched counts high 0, medium 4, low 8; score 3x4 + 8 = 20, so `followup_review_recommended: true`.
- **Verification:** `npx vitest run __tests__/components/calendar __tests__/components/roadmap __tests__/components/ui __tests__/components/layout` gives 84/84 passed. `npx tsc --noEmit` reports only the 5 pre-existing fixture errors in untouched test files. ESLint on calendar and roadmap shows only pre-existing errors (ContentCalendar `hasVisibleCampaigns` memo, PlanMyWeekClient). Browser check at 375px on 18 public routes: `scrollWidth == clientWidth`.
- **Residual risks:** authenticated routes were not measured in a browser at 375px (backend not running); safe-area padding is inert until `viewport-fit=cover` is enabled.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/calendar __tests__/components/roadmap __tests__/components/ui __tests__/components/layout` -- expected: all pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors in touched non-test files.

**Manual checks:**
- At 375px, `/headless-blog-api/docs`, `/pricing`, `/blog`, `/` and other public pages: `document.documentElement.scrollWidth <= clientWidth`.
