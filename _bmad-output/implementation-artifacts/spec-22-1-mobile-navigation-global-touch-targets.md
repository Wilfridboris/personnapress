---
title: 'Story 22.1: Mobile Navigation and Global Touch Targets'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '96270074c9e3b9312727a0625613062cd8b6b504'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-22-context.md'
warnings: []
deferred:
  - summary: >-
      Fixed mobile chrome (top bar, pt-14 main, full-height drawer) ignores env(safe-area-inset-*) on notched iPhones in standalone mode.
    evidence: |-
      MobileTopBar is fixed top-0 h-14 and the drawer is fixed inset-0; neither pads for safe-area insets and the root layout sets no viewport-fit=cover. Pre-existing shell behaviour, not introduced by this story.
    location: >-
      frontend/components/layout/MobileTopBar.tsx
    severity: low
---

<intent-contract>

## Intent

**Problem:** On phones the app shell shows a 280px side drawer opened from a top-right hamburger, the drawer stays focusable while hidden, and many interactive elements (shared `Button`, client tab triggers, destination chips, connection card text actions, onboarding text buttons) render under 44px tall.

**Approach:** Rework the existing `MobileTopBar` + `MobileDrawer` so that below `md` the hamburger sits top-left and opens a full-screen white overlay drawer (CSS `translateX` transition, backdrop, Esc, focus in/out, auto-close on route change), and hide that mobile chrome from `md` up. Apply a mobile-only 44px floor (`max-md:min-h-[44px]`) to the shared `Button` and the listed components so desktop rendering is untouched.

## Boundaries & Constraints

**Always:** Paper Style (`rounded-none`, monochrome ink/paper, serif headings via the project serif token `font-heading`, `font-mono` nav labels in the drawer); lucide-react icons only; no emojis; no em-dash or double-dash in copy; mobile-only utilities use `max-md:` or `md:hidden` so `>= md` output is unchanged except the removed tablet top bar (AC5 defines `>= md` as desktop: hamburger hidden there); CSS transitions only with `motion-reduce:transition-none`.

**Block If:** none expected.

**Never:** Framer Motion for the drawer; new CSS files; backend changes; reformatting or reordering unrelated code in `approval-panel.tsx` (concurrent work): only the `DestinationChip` class string changes there.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Open drawer | < md, tap hamburger (top-left) | Drawer slides in (`translate-x-0`), focus moves to close button, body scroll locked | n/a |
| Close via X / backdrop / Esc | drawer open | Drawer translates out, focus returns to hamburger | n/a |
| Tap nav link | drawer open | Route changes and drawer closes | n/a |
| Closed drawer | drawer closed | Drawer is `inert` and `aria-hidden`, links not tabbable | n/a |
| Tab at end of drawer | focus on last element | Focus cycles to first focusable element in drawer | n/a |
| >= md | any page | Top bar and drawer not rendered visible (`md:hidden`), main has no top padding at md | n/a |

</intent-contract>

## Code Map

- `frontend/components/layout/AppShell.tsx` -- renders Sidebar, MobileTopBar, MobileDrawer; closes drawer on pathname change (keep); `main` uses `pt-14 lg:pt-0`, change to `pt-14 md:pt-0`.
- `frontend/components/layout/MobileTopBar.tsx` -- currently `lg:hidden`, hamburger at right, "PP" at left. Move hamburger left (min 44x44), brand after it, `md:hidden`; expose trigger for focus return (id `mobile-nav-trigger`).
- `frontend/components/layout/MobileDrawer.tsx` -- currently `lg:hidden`, `w-[280px]`, `bg-[#F9F9F6]`, `border-r`, duration-200, no focus management, focusable when closed. Change to `md:hidden fixed inset-0 z-50 bg-[#FFFFFF] border-r-0 rounded-none`, `duration-300`, backdrop `fixed inset-0 z-40 bg-[#111111]/40`; add focus-in, focus-return, Tab trap, `inert` when closed; add serif section headings ("Workspace", "Account") and pass `labelClassName="font-mono"` to NavItems.
- `frontend/components/layout/NavItem.tsx` -- add optional `labelClassName` prop applied to the label span.
- `frontend/components/layout/sidebar.tsx` -- `hidden md:flex` desktop/tablet sidebar; read-only.
- `frontend/lib/stores/useUIStore.ts` -- `isMobileDrawerOpen/open/close`; reuse, no change.
- `frontend/components/ui/Button.tsx` -- shared button; add `max-md:min-h-[44px]` to base classes (twMerge keeps caller overrides).
- `frontend/components/clients/ClientDetailTabs.tsx` -- tab triggers `py-3 text-xs` (~40px); add `max-md:min-h-[44px]`.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` L125-162 `DestinationChip` -- `py-1.5` chip; add `max-md:min-h-[44px]` to its class string only.
- `frontend/components/publishing/PlatformConnectionCard.tsx` -- underlined text actions (Disconnect L276-279, Change L311-313, Cancel/Back L468, L503-509, L579-585, retry L240/L391) and connect anchors (L288, L595); add `max-md:min-h-[44px]` (+ `inline-flex items-center` where inline).
- `frontend/components/onboarding/SkipLink.tsx`, `frontend/components/onboarding/OnboardingFlow.tsx` L828-842 (Restore/Dismiss), L941 (Try again) -- add `max-md:min-h-[44px]`; other onboarding step buttons use shared `Button`.
- `frontend/components/ui/TagChip.tsx` -- remove button; add `max-md:min-h-[44px] max-md:min-w-[44px] inline-flex items-center justify-center`.

## Tasks & Acceptance

**Execution:**
- `frontend/components/layout/NavItem.tsx` -- add `labelClassName` prop -- drawer needs mono labels without altering sidebar.
- `frontend/components/layout/MobileTopBar.tsx` -- hamburger top-left, `md:hidden`, id for focus return -- AC1, AC5.
- `frontend/components/layout/MobileDrawer.tsx` -- full-screen overlay drawer, `duration-300` translateX, backdrop, focus trap/return, inert when closed, serif headings, mono labels -- AC1, AC2, AC6.
- `frontend/components/layout/AppShell.tsx` -- `md:pt-0` -- AC5.
- `frontend/components/ui/Button.tsx`, `ClientDetailTabs.tsx`, `approval-panel.tsx` (DestinationChip only), `PlatformConnectionCard.tsx`, `SkipLink.tsx`, `OnboardingFlow.tsx`, `TagChip.tsx` -- mobile-only 44px floor -- AC4.
- `frontend/__tests__/components/layout/MobileNav.test.tsx` -- new tests for the I/O matrix (open/close/Esc/backdrop/link click/inert/focus) and class assertions (`md:hidden`, `inset-0`, `duration-300`, `min-h-[44px]`).

**Acceptance Criteria:**
- Given viewport < 768px, when an app page loads, then the sidebar is hidden, a 44x44 `Menu` hamburger is top-left, and tapping it opens a `fixed inset-0 z-50 bg-[#FFFFFF]` drawer whose links are each `min-h-[44px]`.
- Given the drawer is open, when X or the backdrop is tapped, then it closes with `transition-transform duration-300` on translateX.
- Given a drawer link is tapped, when the route changes, then the drawer closes.
- Given a mobile viewport, when the listed components render, then each tappable element is at least 44px tall.
- Given >= 768px, when any page renders, then the hamburger/top bar is hidden and sidebar/desktop layout is unchanged.
- Given the drawer renders, then it is `rounded-none`, uses serif section headings and mono nav labels, `border-r-0`, no emojis or em-dashes.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 14 (high 1, medium 2, low 11)
- defer: 1 (low 1)
- reject: 14
- addressed_findings:
  - `[high]` `[patch]` Full-screen drawer covered the z-40 backdrop so it could never be tapped; drawer now `inset-0 right-14`, leaving a 56px tappable backdrop strip.
  - `[medium]` `[patch]` Drawer stayed open with body scroll locked after resizing past md; matchMedia listener now closes it.
  - `[medium]` `[patch]` Focus jumped to the hamburger after every nav-link tap; focus return now only follows explicit dismissals (X, backdrop, Esc).
  - `[low]` `[patch]` Escape with the in-drawer client listbox open closed the whole drawer; drawer now yields Escape while a listbox is open.
  - `[low]` `[patch]` Scroll lock reset overflow to "" instead of the previous value; now restores it.
  - `[low]` `[patch]` Focus-trap selector ignored hidden/inert elements and missed summary/contenteditable; exported, extended and filtered.
  - `[low]` `[patch]` Drawer id literal duplicated across components; ids now shared constants in nav-items.ts.
  - `[low]` `[patch]` Dialog and nav shared the accessible name "Navigation"; nav renamed "Main navigation" to match the sidebar.
  - `[low]` `[patch]` Main content stayed reachable behind the open dialog; `main` is now `inert` while the drawer is open.
  - `[low]` `[patch]` Inline in-sentence links grew lines to 44px; replaced with an invisible after: hit area (no layout change).
  - `[low]` `[patch]` TagChip remove button changed desktop layout; flex classes now `max-md:` only. "Try again" got width floor and centering.
  - `[low]` `[patch]` Mobile content padding px-8 left ~311px at 375px; now px-4 below md (md:px-8 unchanged). Brand in the top bar is now a 44px link to the dashboard; drawer has overscroll-contain.
  - `[low]` `[patch]` Test gaps: middle-element Tab, Tab from outside, Escape with listbox, overflow restore, resize close, inert main, shared selector, overflow reset in beforeEach, route-change test reuses one QueryClient.

## Design Notes

- `font-serif` in the epic maps to the project serif token `font-heading` (Playfair); Tailwind's default `font-serif` stack would bypass the brand font.
- AC1 (inset-0 drawer) and AC2 (tap backdrop) conflict at full width; the drawer keeps `inset-0` but adds `right-14` so a 56px backdrop strip stays visible and tappable.
- Focus returns to the hamburger only after explicit dismissal; closes from navigation, route change or resize leave focus with the page.
- `max-md:` keeps desktop CSS byte-identical rather than resetting with `md:min-h-0`.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/layout` -- expected: all pass.
- `cd frontend && npx vitest run` -- expected: no failures beyond the 41 pre-existing baseline failures in 7 files.
- `cd frontend && npx tsc --noEmit` -- expected: no new errors in touched files.

**Manual checks (if no CLI):**
- At 375px, hamburger top-left, drawer fills screen; at 768px no top bar.

## Auto Run Result

Status: done

**Summary:** Mobile (< md) app shell now has a top-left 44px hamburger and a full-height white overlay drawer (CSS translateX 300ms, tappable backdrop strip, Esc, focus trap and return, inert when closed, closes on route change and on resize past md). Mobile top bar and drawer are hidden from md up. A mobile-only 44px floor (`max-md:`) was applied to the shared Button and the listed components.

**Files changed:**
- `frontend/components/layout/MobileDrawer.tsx` -- full-screen drawer, a11y, focus, scroll lock, resize close.
- `frontend/components/layout/MobileTopBar.tsx` -- hamburger left, md:hidden, brand link.
- `frontend/components/layout/AppShell.tsx` -- md:pt-0, px-4 below md, inert main while drawer open.
- `frontend/components/layout/NavItem.tsx` -- labelClassName prop.
- `frontend/components/layout/nav-items.ts` -- shared mobile nav ids.
- `frontend/components/ui/Button.tsx`, `frontend/components/ui/TagChip.tsx` -- 44px mobile floor.
- `frontend/components/clients/ClientDetailTabs.tsx`, `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` (DestinationChip class only), `frontend/components/publishing/PlatformConnectionCard.tsx`, `frontend/components/onboarding/SkipLink.tsx`, `frontend/components/onboarding/OnboardingFlow.tsx` -- 44px mobile floor.
- `frontend/__tests__/components/layout/MobileNav.test.tsx` -- 20 tests.

**Review findings:** 14 patches applied (1 high, 2 medium, 11 low), 1 deferred (safe-area insets), 14 rejected (class-name test brittleness, hex vs tokens, pointer-coarse vs max-md, Button floor on all variants, AC5 tablet change is per AC, white vs paper bg is per AC, others scheduled in 22.4/22.5).

**Follow-up review recommendation:** true (a high-severity patch was applied; score 3x2 + 11 = 17).

**Verification:** `npx vitest run __tests__/components/layout` 20/20 pass; full suite failures unchanged from the 41-failure / 7-file baseline; `tsc --noEmit` shows only pre-existing test-file errors; eslint clean on touched files except pre-existing BlogHtmlRenderer/Input issues.

**Residual risks:** jsdom tests assert classes, not rendered geometry; 375px visual check pending the epic-end browser pass. The 768-1023px band no longer shows the mobile top bar (per AC5).
