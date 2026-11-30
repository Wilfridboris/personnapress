---
title: 'Story 22.2: Campaign Dashboard and Brain Dump Mobile UX'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '58d450ac587661b43f963cd72b74a967235f1efb'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-22-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-22-1-mobile-navigation-global-touch-targets.md'
warnings: []
deferred:
  - summary: >-
      Campaign rows are clickable divs with no keyboard focus or role; desktop keyboard and screen-reader users have no link to open a campaign.
    evidence: |-
      CampaignList renders each row as a div with onClick router.push and cursor-pointer; this predates Story 22.2. Mobile now has a real Open link, desktop still relies on the div.
    location: >-
      frontend/components/campaigns/CampaignList.tsx
    severity: medium
  - summary: >-
      Mobile FAB and sticky Brain Dump submit area do not offset for env(safe-area-inset-bottom).
    evidence: |-
      bottom-6 / bottom-0 fixed and sticky elements sit near the iOS home indicator; app has no viewport-fit=cover. Same root cause as the 22.1 safe-area deferral.
    location: >-
      frontend/components/campaigns/CampaignList.tsx
    severity: low
---

<intent-contract>

## Intent

**Problem:** On phones the campaign list is a dense bordered row list whose only "open" affordance is a hover-only arrow, the empty state uses 64px padding, filter and pagination controls are under 44px, and the Brain Dump page uses 14px inputs (iOS zooms on focus) with a submit button that the virtual keyboard can hide.

**Approach:** Below `md`, render campaigns as a stacked card list where each card ends in a bottom strip (status badges left, a visible 44px "Open" or "Retry" primary action right), add a mobile-only floating "New Campaign" button to the empty state, and make the Brain Dump page a `min-h-[100dvh]` flex column with 16px inputs and a sticky submit area. All changes are `max-md:` / `md:hidden` so `>= md` is unchanged.

## Boundaries & Constraints

**Always:** Paper Style (`rounded-none`, ink/paper/`#E5E5E5`), lucide-react icons only, no emojis, no em-dash or double-dash in copy, 44px mobile touch targets, `>= md` rendering unchanged, reuse the shared `Button` (already has the 44px mobile floor from 22.1).

**Block If:** none expected.

**Never:** backend changes; changing campaign data, filters, or submit logic; changing the textarea auto-resize algorithm; new CSS files.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| List on mobile | campaigns present | Each card has a bottom strip `max-md:border-t max-md:border-[#E5E5E5] max-md:pt-2 max-md:mt-2 justify-between items-center` with a visible `md:hidden` "Open" link (44px) to `/campaigns/{id}` | n/a |
| Failed campaign | status failed | Strip primary action is the existing Retry link (44px on mobile); no duplicate Open link | n/a |
| Empty list | 0 campaigns | Empty state centred with `p-8 md:p-16`; FAB `md:hidden fixed bottom-6 right-4 z-40` 44x44 ink, `Plus` icon, `sr-only` "New Campaign", links to `/campaigns/new` | n/a |
| Brain Dump input | mobile | textarea and text inputs `max-md:text-base` (16px); outer container `max-md:min-h-[100dvh] max-md:flex max-md:flex-col`; submit area `max-md:sticky max-md:bottom-0 max-md:mt-auto` on paper background; char counter stays rendered under the textarea | n/a |

</intent-contract>

## Code Map

- `frontend/components/campaigns/CampaignList.tsx` -- shared by `/campaigns` and `/dashboard` (`basePath`). Filter tabs L64-83 (`py-2`), rows L120-206 (`sm:flex-row`; meta div L129 holds badges and the hover-only `ArrowRight` L203), empty state L101-116 (`p-16`), pagination L211-235. Restructure the meta div into a left badge group plus right primary action; switch row breakpoint from `sm:` to `md:` (only affects 640-767px, which is mobile); card stack via `max-md:` border/gap utilities on the list container and rows.
- `frontend/app/(app)/campaigns/page.tsx` -- header with "New Campaign" link (`px-5 py-2.5`); add `max-md:min-h-[44px]` only.
- `frontend/app/(app)/campaigns/new/page.tsx` -- Brain Dump page. Container L320 `max-w-2xl mx-auto`; textarea L516-532 (`text-sm`, `min-h-[200px]`, auto-resize to `MAX_TEXTAREA_HEIGHT` 480 via `resizeTextarea` L69, keep); counter L533-541; text inputs L636, L651, L671 (`text-sm`); submit `Button` L702-716 plus tip L717-721; back link L321-327.
- `frontend/app/(app)/layout.tsx` -- server layout; add `export const viewport: Viewport = { width: "device-width", initialScale: 1, interactiveWidget: "resizes-content" }` so Android Chrome shrinks the layout viewport (and `dvh`) above the keyboard (see `frontend/node_modules/next/dist/docs/01-app/03-api-reference/04-functions/generate-viewport.md`).
- `frontend/components/campaigns/RevoiceButton.tsx` -- rendered inside the strip; read-only.
- Tests: `frontend/__tests__/components/campaigns/CampaignList.test.tsx`, `frontend/__tests__/app/campaigns/NewCampaignPage.test.tsx` (both pass at baseline; extend, keep existing expectations).

## Tasks & Acceptance

**Execution:**
- `frontend/components/campaigns/CampaignList.tsx` -- mobile card stack, bottom strip with Open/Retry primary action, filter tabs and pagination `max-md:min-h-[44px]`, empty state `p-8 md:p-16`, mobile FAB -- AC1, AC2.
- `frontend/app/(app)/campaigns/page.tsx` -- header link mobile 44px floor -- touch targets.
- `frontend/app/(app)/campaigns/new/page.tsx` -- dvh flex column, 16px inputs on mobile, sticky submit area, back link 44px on mobile -- AC3, AC4.
- `frontend/app/(app)/layout.tsx` -- viewport `interactiveWidget` -- AC3.
- Tests -- add cases for every I/O matrix row (class and DOM assertions in jsdom).

**Acceptance Criteria:**
- Given the campaign list below 768px, when it renders, then campaigns are a single-column full-width card stack with the status badge and primary action in a bottom strip and nothing overflows at 375px.
- Given no campaigns on mobile, when the empty state renders, then it is centred without horizontal scroll and a 44x44 ink FAB with a `Plus` icon and sr-only "New Campaign" is pinned bottom-right.
- Given the Brain Dump page on mobile, when the keyboard opens, then the textarea (16px) and submit stay reachable: container `min-h-[100dvh]` flex column, sticky submit area.
- Given typing in the Brain Dump textarea on mobile, then it grows with content, the character count stays visible beneath it, and the submit button is reachable by scrolling.
- Given `>= md`, when these pages render, then the list grid, empty state, and Brain Dump layout are unchanged.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 10 (high 0, medium 3, low 7)
- defer: 2 (medium 1, low 1)
- reject: 12
- addressed_findings:
  - `[medium]` `[patch]` `min-h-[100dvh]` inside the shell (56px top bar + py-8) made the page always taller than the screen; now `min-h-[calc(100dvh-7.5rem)]`.
  - `[medium]` `[patch]` iOS ignores interactive-widget so the keyboard hid the sticky submit; a visualViewport listener now lifts the sticky area by the keyboard overlap (`bottom-[var(--kb-offset)]`).
  - `[medium]` `[patch]` FAB showed for filtered or out-of-range empty results; now only on the unfiltered first page.
  - `[low]` `[patch]` FAB (z-40) floated undimmed over the open mobile drawer strip; hidden while the drawer is open.
  - `[low]` `[patch]` Strip stopPropagation made empty strip space dead; now only clicks on links and buttons are stopped.
  - `[low]` `[patch]` "Cmd+Enter" tip took sticky bar space on touch screens; hidden below md.
  - `[low]` `[patch]` Submit button and page header still switched at sm; now md (desktop unchanged).
  - `[low]` `[patch]` Roadmap chip stretched to 44px tall; now an invisible 44px hit area with no layout change.
  - `[low]` `[patch]` No tap feedback on the FAB and Open button; added active state.
  - `[low]` `[patch]` Em-dash in "Select a client first" copy on the Brain Dump page; reworded without a dash. Tests: hard-coded input count replaced, FAB guard and strip tap tests added.

## Design Notes

- The FAB is `md:hidden` and only in the unfiltered empty state (AC2 scope), hidden while the nav drawer is open; the header "New Campaign" link remains for non-empty lists.
- AC3 names `min-h-[100dvh]`; inside the app shell (56px top bar + 64px vertical padding) that always overflows, so the container uses `min-h-[calc(100dvh-7.5rem)]`, which fills exactly one screen.
- iOS Safari ignores `interactive-widget`; a `visualViewport` listener sets `--kb-offset` so the sticky submit area rises above the keyboard.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/campaigns/CampaignList.test.tsx __tests__/app/campaigns/NewCampaignPage.test.tsx` -- expected: all pass.
- `cd frontend && npx vitest run` -- expected: failures limited to the 41-failure / 7-file baseline.
- `cd frontend && npx tsc --noEmit` -- expected: no errors in touched non-test files.

## Auto Run Result

Status: done

**Summary:** Below md the campaign list (on /campaigns and /dashboard) is a stacked card list; each card ends in a bottom strip with status badges and a visible 44px Open (or Retry) action. The unfiltered empty state has mobile padding and a 44x44 ink FAB. The Brain Dump page is a one-screen flex column with 16px inputs and a sticky submit area that rises above the keyboard (interactive-widget on Android, visualViewport offset on iOS).

**Files changed:**
- `frontend/components/campaigns/CampaignList.tsx` -- card stack, strip, Open link, FAB, 44px floors.
- `frontend/app/(app)/campaigns/page.tsx` -- header CTA 44px floor, md breakpoint.
- `frontend/app/(app)/campaigns/new/page.tsx` -- dvh column, 16px inputs, sticky submit with keyboard offset, copy fix.
- `frontend/app/(app)/layout.tsx` -- viewport interactiveWidget resizes-content.
- `frontend/__tests__/components/campaigns/CampaignList.test.tsx`, `frontend/__tests__/app/campaigns/NewCampaignPage.test.tsx` -- new mobile cases.

**Review findings:** 10 patches (3 medium, 7 low), 2 deferred, 12 rejected (px-8 gutter claim already fixed by 22.1, hex border per AC literal, three CTAs per AC, viewport app-wide is intended, RevoiceButton already 44px, class-name test brittleness, z-10 layering speculative).

**Follow-up review recommendation:** true (score 3x3 + 7 = 16).

**Verification:** story tests 30/30 pass. Full suite under parallel load is flaky (files intermittently report 0 tests); failing files match the baseline set, and re-running the touched-area files in isolation shows only the pre-existing OnboardingFlow failures. tsc: no errors in non-test files.

**Residual risks:** jsdom cannot verify media queries, sticky, dvh or keyboard behavior; device check pending.
