---
title: 'Story 22.4: Connections, Client Switcher, and Modals Mobile'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: 'bab87fd0d7f44a0d03cda74e3a38b7109b5755ce'
review_loop_iteration: 1
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-22-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-22-1-mobile-navigation-global-touch-targets.md'
warnings: [oversized]
deferred: ['client switcher listbox keyboard model (pre-existing)']
---

<intent-contract>

## Intent

**Problem:** On phones, connection cards squeeze their actions beside the text (the Meta card reserves a fixed `w-56` column), OAuth connect buttons are content-width, the client switcher opens a small absolute dropdown inside the nav drawer, and dialogs are centred cards with a tiny text close glyph and inline buttons that can sit under the keyboard.

**Approach:** Below `md`: stack connection card content and make OAuth/connect actions full width; render the client switcher list as a portal bottom sheet with a backdrop and `translateY` transition; make the shared `Modal` full-screen with a 44px `X` close and a fixed bottom action bar for any action row marked `data-modal-actions`; tighten the onboarding platform step. Desktop (`>= md`) keeps every existing class (only `max-md:` / `md:` additions, and desktop dropdown markup unchanged).

## Boundaries & Constraints

**Always:** Paper Style (`rounded-none`, ink `#111111`, white surfaces); lucide-react only (use `X` for close); no emojis, no em-dash or double-dash in copy; 44px mobile targets; WCAG AA (sheet is `role="dialog"` labelled, focus moves in and returns to the trigger, Esc closes, Tab stays inside); `motion-reduce:transition-none` on new transitions.

**Block If:** none expected.

**Never:** backend changes; changing modal open/close/confirm logic or `Modal`'s props contract (only additive optional behavior); restructuring caller markup beyond adding `data-modal-actions` to an existing action row div; edits to `SocialPostEditors.tsx` or format components.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Sheet open | mobile, tap switcher trigger (inside the nav drawer) | Portal to `document.body`: backdrop `fixed inset-0 bg-[#111111]/40` and sheet `fixed bottom-0 inset-x-0 max-h-[60dvh] overflow-y-auto border-t border-[#111111] bg-[#FFFFFF] rounded-none`, `translate-y-0`; z-index above the drawer (backdrop `z-[60]`, sheet `z-[70]`) because the switcher lives in the z-50 drawer; focus moves to the selected (or first) row | n/a |
| Sheet close | tap backdrop, Esc, or pick a client | Sheet `translate-y-full`, backdrop transparent and non-interactive, sheet `inert`; focus returns to trigger (not on client pick, which navigates) | n/a |
| Sheet rows | any | Each client row, "New client" and "Upgrade plan" links `min-h-[44px]` | n/a |
| Drawer interplay | sheet open inside drawer | Drawer's Esc and Tab handlers ignore events while the client sheet is open (drawer stays open); clicks inside the portal sheet do not count as outside clicks | n/a |
| Desktop switcher | `>= md` | Existing absolute dropdown, unchanged; no portal sheet rendered | n/a |
| Modal mobile | any `Modal` | Panel `max-md:fixed max-md:inset-0 max-md:overflow-y-auto max-md:bg-[#FFFFFF] max-md:border-0 max-md:shadow-none max-md:max-w-none max-md:mx-0 max-md:animate-none`, close button lucide `X` with `min-h-[44px] min-w-[44px]` top-right; element marked `data-modal-actions` becomes `fixed bottom-0 inset-x-0 border-t border-[#111111] p-4 flex gap-3 bg-[#FFFFFF]` with children `flex-1` and the panel gets bottom padding so content is not hidden | n/a |
| Modal desktop | `>= md` | Same centred card, same sizing; close icon is lucide `X` at the same visual size | n/a |

</intent-contract>

## Code Map

- `frontend/components/ui/Modal.tsx` -- shared dialog: panel classes L105-112 (`animate-fade-in-up` uses transform, so disable on mobile so fixed children position against the viewport), close button L117-123 (`&times;`, no size). Apply the mobile action-bar styles via arbitrary variants on the panel, e.g. `max-md:[&_[data-modal-actions]]:fixed`, `...:bottom-0`, `...:inset-x-0`, `...:z-10`, `...:border-t`, `...:border-[#111111]`, `...:p-4`, `...:bg-[#FFFFFF]`, `...:flex`, `...:gap-3`, `max-md:[&_[data-modal-actions]>*]:flex-1`, plus `max-md:pb-[96px]` on the panel.
- `frontend/components/ui/ConfirmModal.tsx` L55 action row -- add `data-modal-actions`. Covers voice-profile and client confirms (`ClientDetail.tsx`, `VoiceSetupPage.tsx`) and article-editor confirms.
- Add `data-modal-actions` to the action-row div of each other `Modal` usage: `components/publishing/PlatformConnectionCard.tsx` L703 (disconnect confirm), `components/publishing/PlatformConnectionsClient.tsx` (~L286 picker modal buttons), `components/publishing/DeliveryTokensCard.tsx`, `components/publishing/GitHubConnect.tsx`, `components/campaigns/BlogEditor.tsx` (link and image dialogs, ~L526), `app/(app)/blog/[id]/article-editor.tsx` L761 Modal, `app/(app)/campaigns/[id]/approval-panel.tsx` reject dialog (~L1690, one attribute only). Skip any whose buttons are not in a single row div.
- Custom dialogs not using `Modal`: `components/campaigns/RevoiceButton.tsx` L60-110 (regenerate/re-voice confirm) and `components/common/UpgradePromptModal.tsx` L65+ -- apply the same mobile full-screen panel, 44px `X` close (add one if missing, wired to the existing cancel/close handler), and fixed bottom action bar with `max-md:` classes.
- `frontend/components/layout/ClientSwitcher.tsx` -- trigger L82-111, dropdown L113-185, outside-click handler L56-75 (`containerRef`), Escape handler. Add a `useIsMobile` hook (matchMedia `(max-width: 767.98px)` via `useSyncExternalStore`, server snapshot false). On mobile render the list in a portal sheet (always mounted when mobile, toggled by `isOpen`), else the existing dropdown. Include the sheet ref in the outside-click check. Use `useId` for the sheet title id.
- `frontend/components/layout/MobileDrawer.tsx` -- `onKey` currently returns early on Escape when `panel.querySelector('[role="listbox"]')`; change to a document-level check for the open client sheet (e.g. `document.querySelector('[data-client-sheet="open"]')`) and skip Tab trapping too while it is open.
- `frontend/components/publishing/PlatformConnectionCard.tsx` -- header row L216 `flex items-start justify-between gap-4` -> add `max-md:flex-col max-md:items-stretch`; action wrapper L274 `shrink-0` -> `max-md:w-full`; OAuth anchors (L285-293, WordPress.com ~L592) and the credential "Connect" `Button` -> `max-md:w-full max-md:justify-center`. Credential fields are already label-above-input (`space-y-1` + `block` label); keep. Inputs `text-sm` -> add `max-md:text-base`.
- `frontend/components/publishing/PlatformConnectionsClient.tsx` -- Meta card L325-390: header `flex items-start justify-between gap-4` -> `max-md:flex-col`; `shrink-0 w-56` -> `max-md:w-full`; `flex flex-col items-end` -> `max-md:items-stretch`; Disconnect text link `max-md:min-h-[44px]`.
- `frontend/components/onboarding/OnboardingPlatformStep.tsx` -- already single column with full-width Continue; SkipLink is full width with a 44px floor from 22.1. Ensure Continue has `min-h-[44px]` (Button floor covers it).
- `frontend/components/onboarding/ProgressIndicator.tsx` L17-55 -- `ol` `flex items-center` can overflow at 375px; add `max-md:flex-wrap max-md:gap-y-1` (or shorter labels via `max-md:` hiding of label text with sr-only kept) so it never overflows.
- Tests: `__tests__/components/ClientDetail.test.tsx`, `__tests__/components/publishing/*` (PlatformConnectionCard has 7 pre-existing failures), `__tests__/components/layout/MobileNav.test.tsx`; add `__tests__/components/ui/Modal.test.tsx` and `__tests__/components/layout/ClientSwitcher.test.tsx`.

## Tasks & Acceptance

**Execution:**
- `Modal.tsx`, `ConfirmModal.tsx` and each Modal caller -- full-screen mobile modal and action bar.
- `RevoiceButton.tsx`, `UpgradePromptModal.tsx` -- same mobile pattern.
- `ClientSwitcher.tsx`, `MobileDrawer.tsx` -- mobile bottom sheet and drawer interplay.
- `PlatformConnectionCard.tsx`, `PlatformConnectionsClient.tsx` -- stacked cards, full-width actions, 16px inputs.
- `ProgressIndicator.tsx` -- no overflow at 375px.
- Tests for every I/O matrix row (mock `window.matchMedia` for mobile and desktop).

**Acceptance Criteria:**
- Given the Platform Connections page below 768px, then cards stack full width, every Connect and Disconnect action is at least 44px, credential fields are label-above-input, and OAuth connect buttons are full width.
- Given the client switcher on mobile, when opened, then it is a bottom sheet with backdrop that slides up via translateY, closes on backdrop tap, has 44px rows and no border radius.
- Given any modal on mobile, then it fills the screen with a 44px `X` top-right and full-width confirm/cancel buttons in a fixed bottom bar, no border radius.
- Given the onboarding platform step on mobile, then options stack in one column, Skip and Continue are full-width 44px buttons, and the step indicator does not overflow.
- Given `>= md`, then the switcher dropdown, modal sizing and connection card layout are unchanged.

## Spec Change Log

## Review Triage Log

Review iteration 1 (2026-11-30): 11 patch findings (grouped below), all applied; 1 deferred; 0 rejected.

- PATCH (high) Two switcher instances (sidebar and drawer) each mounted a portal sheet below md. Fixed: `mobileSheet` prop, only the drawer opts in, so one sheet instance exists.
- PATCH (medium) Sheet stayed open across a breakpoint crossing or a route change. Fixed: open state resets during render when `isMobile` or `pathname` changes.
- PATCH (medium) Sheet had no visible close control. Fixed: sticky header with "Switch client" title and a 44px lucide `X` button.
- PATCH (medium) Focus handling: focus now moves to the selected (or first) row on open, re-targets when the client list arrives, and returns to the trigger on every dismissal so it never sits in the inert sheet.
- PATCH (low) `useIsMobile` crashed on Safari < 14 (no `MediaQueryList.addEventListener`). Fixed: falls back to `addListener`/`removeListener`, and to `false` without `matchMedia`.
- PATCH (medium) Fixed modal action bar sat under the iOS keyboard and could cover content. Fixed: bar is now `sticky` to the bottom of the scrolling panel (`mt-auto`, `order-last`), lifted by `--kb-offset` from the new `useKeyboardOffset` hook (visualViewport), and bleeds to the panel edges (`-mx-6/-mb-6` for Modal, a `_P8` variant for the custom dialogs).
- PATCH (low) Inputs inside dialogs were 14px and triggered iOS zoom. Fixed: `max-md:` 16px for input, textarea, select.
- PATCH (medium) Page scrolled behind open dialogs. Fixed: body scroll lock in `Modal` and `RevoiceButton` (UpgradePromptModal already had one), restoring the previous value.
- PATCH (medium) Focus traps disagreed about what is reachable (the `md:hidden` close button was trapped on desktop). Fixed: shared `lib/focus.ts` (`getFocusableElements` filter for display:none, hidden, inert, aria-hidden plus `trapTabKey`) used by Modal, RevoiceButton, UpgradePromptModal, MobileDrawer and ClientSwitcher; `getVisibleFocusable` is re-exported from Modal.
- DEFER (pre-existing) Client switcher listbox has no arrow-key/Home/End keyboard model (options are plain buttons reachable by Tab). Logged in `deferred-work.md`.

## Design Notes

- The switcher lives inside the z-50 nav drawer on mobile, and the drawer panel has a transform, so a non-portal fixed sheet would be clipped to the drawer and stacked under nothing useful; hence the portal and the higher z-index (deviation from the AC's literal z-50/z-40, which assumed no drawer).
- Disabling `animate-fade-in-up` on mobile removes the transform so `data-modal-actions` can be truly viewport-fixed.

## Auto Run Result

- Outcome: done. All 11 review fixes verified in place (the last ones finished on resume: shared focus-trap helper consolidated into `lib/focus.ts`, scroll lock added to RevoiceButton). Also fixed on resume: the PlatformConnectionCard test used `afterEach` without importing it (tsc error).
- Tests: `npx vitest run __tests__/components/ui __tests__/components/layout __tests__/components/ClientDetail.test.tsx __tests__/components/publishing __tests__/components/onboarding __tests__/hooks/useIsMobile.test.ts` gives 116 passed, 18 failed; the 18 are the baseline failures (OnboardingFlow 11, PlatformConnectionCard 7), none new.
- `npx tsc --noEmit`: no errors in touched non-test files; the 5 remaining errors are pre-existing fixture typing issues in untouched test files.
- ESLint on touched files: only pre-existing findings (PlatformConnectionsClient L77, hooks/useSubscription, hooks/useVoiceTranscription, RetryPanel).

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/ui __tests__/components/layout __tests__/components/ClientDetail.test.tsx __tests__/components/publishing` -- expected: new tests pass; PlatformConnectionCard keeps only its 7 pre-existing failures.
- `cd frontend && npx tsc --noEmit` -- expected: no errors in touched non-test files.
