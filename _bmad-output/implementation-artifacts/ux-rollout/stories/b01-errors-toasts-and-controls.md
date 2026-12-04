---
title: 'Batch 1: errors, toasts and controls (s05, s06, s11, s10)'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: '56cd76a5209fc1feda4a5d93bd855c19b95178f5'
baseline_commit: '56cd76a5209fc1feda4a5d93bd855c19b95178f5'
review_loop_iteration: 0
stories: ['34-5', '34-6', '34-11', '34-10']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['oversized: batch of four stories, built one implementer per story in the order below']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Errors render five different ways and are not tied to their controls; error toasts auto-close after 5 s and toasts can cover the Campaign page publish bars; the trial reminder is a separate black box returning every session; radio groups are drawn as buttons, cards or native radios with different keyboard rules (the LinkedIn target and Meta page picker have no arrow keys); steppers and expanders are hand-built, and the tips panel is read aloud while collapsed.

**Approach:** Build kit 4.7, 4.8, 4.10, 4.11 and 4.12 in `components/ui/` and move the named callers onto them, in four stories built in this order: **s05** Field, FieldError, InlineAlert; **s06** toast timing, `useStickyFooter`, trial toast; **s11** NumberStepper, Tooltip, Disclosure; **s10** ChoiceGroup.

## Boundaries & Constraints

**Always:**
- Kit document sections 4.7 to 4.12 and section 0 are the design of record for props, copy, sizes and states. Tokens only (`danger`, `danger-muted`, `highlighter`, `ink`, `paper`, `graphite`); no raw hex or `red-*` in touched markup; global `:focus-visible` outline, no extra focus rings; 44px targets; motion 150 ms behind `motion-safe`.
- Copy: sentence case, no em-dash, double-dash, exclamation marks or emoji; upgrade actions read "See plans" and go to `CHOOSE_PLAN_HREF`.
- Every new component is exported with its prop types from `components/ui/index.ts`.
- s05: `Field` wires `aria-describedby` (hint, counter, error), `aria-invalid`, `aria-required`, "(required)" in label text; counter turns danger at `warnAt` (default 95%) and says "N characters over" past the max. `FieldError` is not a live region. `InlineAlert` tones `danger | info | act`, `live` defaults true for danger (`role="alert"`), optional `title` and `action` (Button props).
- s06: info and success toasts 6 s; errors persist until dismissed; a toast with an Undo action lasts 10 s; hover and focus still pause. Toast `action` accepts `href` (renders a link) as well as `onClick`. `useStickyFooter()` returns a callback ref; while the element is mounted it keeps `--toast-bottom` on `documentElement` at its height plus 16px and clears it on unmount; it works when the ref moves between conditionally rendered bars.
- s06 trial reminder: a normal info toast through the store, "See plans" action, shown at most once per calendar day (localStorage, date key), same day thresholds and copy meaning as today but ending in a period, not "Subscribe".
- s11: `NumberStepper` is a labelled `input type="number" inputMode="numeric"` with min and max, plus 44x44 Minus and Plus buttons named "Fewer {thing}" / "More {thing}", disabled at the limits, a visible label and a hint "{min} to {max}"; typed values clamp on blur. `Tooltip` opens on hover and focus, stays while hovered, closes on Esc and blur. `Disclosure` button has `aria-expanded`, `aria-controls`, `ChevronDown` rotating 180°, and the closed panel is `hidden`.
- s10: `ChoiceGroup` generalises FormatSelector: `role="radiogroup"` with a visible label linked by `aria-labelledby`, roving tabindex, arrows move focus only, Enter, Space or click chooses; `layout` segmented or cards; per-option `hint`, `icon`, `badge`, `disabledReason` (text under the option, linked by `aria-describedby`, 40% opacity); group `disabled` and `disabledReason`; `multiple` renders a checkbox group with the same visuals. Selected: 2px ink border plus highlighter fill.
- FormatSelector keeps its props, its `FORMAT_LABELS` export and its publishing hints.

**Ask First:** any backend change; changing what a choice saves or when it saves.

**Never:** Campaign page readiness errors (s22); sign-up, onboarding and account forms (s34 to s36); `PlatformConnectionCard` red text outside the LinkedIn target (s32); new Undo flows (s39, s42); collapsed sidebar (s13); destination-card format layout (s20); new dependencies (Radix, Framer Motion); `npm run build`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Field error | PostEditPanel saved with empty title | Title Field shows "Enter a title.", `aria-invalid`, focus moves to the title | |
| Counter over | 2,212 characters, max 2,200 | Counter danger, reads "12 characters over" | Save still validated as today |
| Approve fails | StickyApproveFooter approve rejects | InlineAlert danger with `role="alert"` above the button | |
| Error toast | `addToast(msg, "error")` | Stays until dismissed | |
| Undo toast | Toast with action "Undo" | Closes after 10 s unless hovered or focused | |
| Two bars | Campaign page moves from approved to scheduled bar | `--toast-bottom` follows the new bar; cleared on leaving the page | |
| Trial day 10 | Two page loads the same day | One info toast with "See plans" | Next day shows again |
| Stepper limits | X at 14, max 14 | "More X posts" disabled; typed 20 clamps to 14 on blur | |
| Arrow keys | Focus in any ChoiceGroup, press ArrowRight | Focus moves, `onChange` not called | |
| Disabled option | Option with `disabledReason` | Focusable by arrows, not choosable, reason read via `aria-describedby` | |
| Tips closed | Notes page tips collapsed | Panel `hidden`, not in the accessibility tree | |

</frozen-after-approval>

## Code Map

All paths under `frontend/`.

- `components/ui/Input.tsx` -- plain styled input, no label or aria; Field wraps it (and textareas, selects) via `cloneElement` of `children`. Do not change Input's API.
- `components/ui/Button.tsx` -- variants, `iconOnly` (needs aria-label), `disabledReason`, `href`; reuse for InlineAlert actions and stepper buttons.
- `app/globals.css:4-29` -- tokens; no `info` token: info tone uses paper with ink border. `:116` global focus-visible.
- `components/roadmap/PlanMyWeekClient.tsx` -- :404-411 plan limit (danger box, "Upgrade" link) to InlineAlert act with "See plans"; :641-645 settings save error and :681-685 submit error to InlineAlert danger; :599 and :624 hex warnings to InlineAlert act (keep `role=status` meaning on :624 via `live={false}` plus polite status if needed); `Spinner` :109-152 and usage :465-561 to NumberStepper (min 1, max 7, X max 14; label "{Platform} posts per week"; platform toggle off stays as is); settings chevron :435-452 to Disclosure (icon-only, `aria-label="Plan settings"`).
- `components/roadmap/StickyApproveFooter.tsx` -- :133-146 hand-written ResizeObserver for `--toast-bottom` becomes `useStickyFooter()`; :205-207 error to InlineAlert danger. Rendered by `RoadmapReviewClient.tsx:392`; this is the "Plan My Week footer".
- `components/roadmap/PostEditPanel.tsx` -- :170 title input and :190 textarea to Field (label sentence case, counter `{value, max}` replacing :205-214); errors :72-140 route to the field they belong to (title, image, body) via FieldError; generic save failure :277-279 to InlineAlert danger; focus first invalid field.
- `components/publishing/PlatformConnectionsClient.tsx:225-303` -- Meta page picker Modal: `text-red-600` error :284-286 to InlineAlert danger; button radiogroup :239 to ChoiceGroup cards.
- `components/ui/Toast.tsx` -- fixed `bottom-[var(--toast-bottom,1rem)]`, alert and status regions, hover pause :56-113, action :123-135 (add `href`); `lib/stores/useUIStore.ts:23` `DEFAULT_TOAST_DURATION = 5000`, `addToast(message, type, {action, duration})`: errors default to no auto-close, info and success 6000, action labelled "Undo" 10000.
- `app/(app)/campaigns/[id]/approval-panel.tsx` -- five `fixed bottom-0` bars at :1322, :1415, :1690, :1878, :1908; attach the one `useStickyFooter` ref to each.
- `components/layout/TrialNudgeToast.tsx` (mounted `AppShell.tsx:71`) -- sessionStorage `trial_nudge_dismissed`, `useTrialDaysRemaining() <= 4`; becomes a renderless effect calling `addToast` once per day.
- `app/(app)/campaigns/new/page.tsx` -- :461-523 native campaign-type radios to ChoiceGroup segmented, labels "Article and posts" / "Posts only" (values unchanged); :586-632 tips toggle to Disclosure; :640-644 `aria-hidden` wrapper around Length and Template becomes `hidden` or `inert` when posts only.
- `components/campaigns/FormatSelector.tsx` -- reference roving tabindex :61-81; reimplement on ChoiceGroup, used by `SocialPostEditors.tsx:503,633`.
- `components/campaigns/GenerationModeSelector.tsx`, `LengthSelector.tsx`, `TemplateSelector.tsx` -- native radios to ChoiceGroup (cards for Length and Template); Template's CSS `role="tooltip"` outline popover becomes `Tooltip`.
- `components/publishing/PlatformConnectionCard.tsx:334-370` -- Personal Account / Company Page buttons to ChoiceGroup cards; choosing Company still calls `handleSelectCompanyPage`, nothing saves until "Save" :433. The Company Page `title` reason is already removed (c7b2c28): nothing to do.
- `components/clipping/export/ClipCampaignAction.tsx:201-227,286-330` -- checkbox fieldset to ChoiceGroup `multiple`, reasons as `disabledReason`.
- Tests (Vitest, jsdom, `__tests__/` mirrors source): `components/ui/Toast.test.tsx` (:29, :67), `TrialNudgeToast.test.tsx`, `roadmap/PlanMyWeekClient.test.tsx` (:118, :128, :180, :197), `roadmap/RoadmapReviewClient.test.tsx` (:204-263), `roadmap/PostEditPanel.test.tsx` (:67, :77), `publishing/PlatformConnectionCard.test.tsx` (:404-483), `FormatSelector.test.tsx`, `GenerationModeSelector.test.tsx`, `app/campaigns/NewCampaignPage.test.tsx` (:70-118), `clipping/ClipCampaignAction.test.tsx` (:173, :195), `SocialPostEditors.test.tsx`. Guard-test pattern: `__tests__/components/ui/dialog-migration.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] s05: `components/ui/Field.tsx`, `FieldError.tsx`, `InlineAlert.tsx` -- new -- kit 4.7. Migrate PlanMyWeekClient errors and warnings, StickyApproveFooter error, PostEditPanel fields and errors, Meta picker error. Tests: `__tests__/components/ui/Field.test.tsx`, `InlineAlert.test.tsx`; update roadmap tests; new `__tests__/components/publishing/PlatformConnectionsClient.test.tsx` for the picker error.
- [x] s06: `Toast.tsx`, `useUIStore.ts`, new `hooks/useStickyFooter.ts`, `StickyApproveFooter.tsx`, `approval-panel.tsx`, `TrialNudgeToast.tsx` -- timings, href action, shared footer offset, daily trial toast -- kit 4.8. Tests: update Toast and TrialNudgeToast tests; new `__tests__/hooks/useStickyFooter.test.tsx`.
- [x] s11: `components/ui/NumberStepper.tsx`, `Tooltip.tsx`, `Disclosure.tsx` -- new -- kit 4.11, 4.12. Migrate PlanMyWeekClient steppers and chevron, the notes page tips toggle. Tests for each component; update PlanMyWeekClient and NewCampaignPage tests.
- [x] s10: `components/ui/ChoiceGroup.tsx` -- new -- kit 4.10. Migrate FormatSelector, campaign type, GenerationMode, Length, Template (with Tooltip), LinkedIn target, Meta page picker, ClipCampaignAction. Tests: `__tests__/components/ui/ChoiceGroup.test.tsx`; update the listed tests; new guard `__tests__/components/ui/choice-migration.test.ts`: no `type="radio"` and no `role="radio"` outside `components/ui/ChoiceGroup.tsx` in `app` and `components`, and no `text-red-` / `bg-red-` in the files this batch touched.

**Acceptance Criteria:**
- Given a Field with an error, when a screen reader focuses the control, then the error is read with it and `aria-invalid` is true.
- Given Plan My Week approval fails, when the error appears, then it is announced through an InlineAlert with `role="alert"`.
- Given a page with a sticky footer, when a toast shows, then it sits above the footer.
- Given the Plan My Week stepper, when read by a screen reader, then the buttons are "Fewer LinkedIn posts" / "More LinkedIn posts", 44px, with the label "LinkedIn posts per week".
- Given the notes page, when the user picks the content type, then the choices read "Article and posts" and "Posts only" and arrows only move focus.
- Given the LinkedIn connection card, when arrows move between Personal Account and Company Page, then no org fetch starts until Enter, Space or click.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 30 (high 0, medium 6, low 24)
- defer: 2 (ClientSwitcher sheet under toasts, for s13; pre-existing set-state-in-effect lint errors)
- reject: 3 (untouched hex lines in approval-panel and PlatformConnectionCard; Intl number format mismatch; Template outline read as option description, by design)
- Noted deviation, accepted: the radio guard keeps an annotated allow list for seven files owned by later stories (approval-panel GitHub mode, LegVideoPicker, StoryMediaChooser, CaptionControl, ClipExportPanel, ReframeControl, DeliveryTokensCard). The guard fails when a listed file stops drawing radios, so the list only shrinks.
- medium patches: useStickyFooter ownership across instances; error toast dedupe and cap; fully disabled ChoiceGroup unreachable by keyboard; Tooltip Esc closing an enclosing Dialog; NumberStepper value not announced; sticky offset untested on its real consumers.

## Design Notes

Every implementer loads the `bmad-agent-ux-designer` skill (Sally) and the `frontend-design:frontend-design` skill before writing UI. Do not use `web-uiux-architect`, even where a story's `invoke_dev_with` in `stories.yaml` still names it. The kit document stays the design of record: where a skill's advice conflicts with it (tokens, copy, no Framer Motion or Radix), the kit and this spec win.

Implementers run one story each, in order s05, s06, s11, s10, each starting from the previous story's working tree. After each story: `npx tsc --noEmit` and that story's tests. The full suite runs once at the end of the batch.

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run __tests__/components/ui __tests__/components/roadmap __tests__/components/publishing __tests__/components/clipping __tests__/hooks __tests__/app/campaigns __tests__/components/FormatSelector.test.tsx __tests__/components/GenerationModeSelector.test.tsx __tests__/components/SocialPostEditors.test.tsx __tests__/components/TrialNudgeToast.test.tsx` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes (run alone, once per batch).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors; prune suppressions for touched files.

## Suggested Review Order

**Choice groups (s10)**

- Entry point: one radio pattern; arrows move focus, only Enter, Space or click chooses.
  [`ChoiceGroup.tsx:93`](../../../../frontend/components/ui/ChoiceGroup.tsx#L93)

- Activation skips the already chosen option and keeps ticked disabled options untickable.
  [`ChoiceGroup.tsx:145`](../../../../frontend/components/ui/ChoiceGroup.tsx#L145)

- FormatSelector keeps its API on top of the kit; saves only on a real change.
  [`FormatSelector.tsx:78`](../../../../frontend/components/campaigns/FormatSelector.tsx#L78)

- LinkedIn target and Page list: arrows no longer start the Page fetch.
  [`PlatformConnectionCard.tsx:330`](../../../../frontend/components/publishing/PlatformConnectionCard.tsx#L330)

- Content type as cards with "Article and posts" and "Posts only".
  [`page.tsx:474`](../../../../frontend/app/(app)/campaigns/new/page.tsx#L474)

- Meta page picker with restored platform marks and no "@null" hint.
  [`PlatformConnectionsClient.tsx:245`](../../../../frontend/components/publishing/PlatformConnectionsClient.tsx#L245)

- Clip platforms as a multiple ChoiceGroup with reasons on blocked platforms.
  [`ClipCampaignAction.tsx:215`](../../../../frontend/components/clipping/export/ClipCampaignAction.tsx#L215)

**Toasts and sticky bars (s06)**

- Module registry: the offset follows the newest mounted bar, cleared only when none remain.
  [`useStickyFooter.ts:15`](../../../../frontend/hooks/useStickyFooter.ts#L15)

- Durations: errors persist, undo kind 10 s, others 6 s.
  [`useUIStore.ts:44`](../../../../frontend/lib/stores/useUIStore.ts#L44)

- Same-message replacement and a cap of three stop error pile-ups.
  [`useUIStore.ts:82`](../../../../frontend/lib/stores/useUIStore.ts#L82)

- One ref shared by the five Campaign page bars.
  [`approval-panel.tsx:474`](../../../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L474)

- Daily trial toast; marked only after it shows, ended persists.
  [`TrialNudgeToast.tsx:68`](../../../../frontend/components/layout/TrialNudgeToast.tsx#L68)

**Errors tied to their controls (s05)**

- Field wires describedby, invalid, required and the over-limit counter.
  [`Field.tsx:47`](../../../../frontend/components/ui/Field.tsx#L47)

- InlineAlert tones; only danger is announced by default.
  [`InlineAlert.tsx:35`](../../../../frontend/components/ui/InlineAlert.tsx#L35)

- Post editor errors routed to their field, friendly copy for non-API failures.
  [`PostEditPanel.tsx:233`](../../../../frontend/components/roadmap/PostEditPanel.tsx#L233)

**Stepper, tooltip and disclosure (s11)**

- Commit on blur or Enter, aria-disabled limits, polite announcements.
  [`NumberStepper.tsx:73`](../../../../frontend/components/ui/NumberStepper.tsx#L73)

- Esc closes only the tooltip, even inside a Dialog.
  [`Tooltip.tsx:52`](../../../../frontend/components/ui/Tooltip.tsx#L52)

- Plan My Week moved onto the kit: alerts, settings disclosure, steppers.
  [`PlanMyWeekClient.tsx:392`](../../../../frontend/components/roadmap/PlanMyWeekClient.tsx#L392)

**Guards and tests**

- Radio and red-class guard with an allow list that can only shrink.
  [`choice-migration.test.ts:10`](../../../../frontend/__tests__/components/ui/choice-migration.test.ts#L10)
