---
title: 'Shared Button with variants, sizes, loading, links and disabled reasons'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: '86b17e77adb06dc19c86d285371f4de09472c2f4'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** `components/ui/Button.tsx` has three variants and no size, loading, link, icon or disabled-reason option, so about 48 primary styles with the hard 4px shadow are copied by hand, touch targets drift under 44px, and disabled buttons cannot tell keyboard users why.

**Approach:** Extend `Button` to Kit 4.1 (variants `primary|secondary|danger|quiet`, sizes `sm|md|lg`, `loading`/`loadingLabel`, `href` via Next `Link`, `iconStart`/`iconEnd`, `iconOnly`, `disabledReason`, `fullWidth`) while staying backward compatible with its 26 current call sites, then replace the hand-copied hard-shadow primary buttons and links in the story's file list with it.

## Boundaries & Constraints

**Always:**
- Kit 4.1 is the contract: heights 32/40/48px from `md` up, every size at least 44px tall below `md`; `iconOnly` is a 44x44 square at every breakpoint and must have an `aria-label` (enforce in the TypeScript type); icons are always `aria-hidden`.
- `loading`: `Loader2` before the label, `aria-busy="true"`, clicks ignored, width does not change between label and `loadingLabel`, focus is kept (use `aria-disabled`, not the native `disabled` attribute).
- `disabledReason`: `aria-disabled="true"` instead of `disabled` (stays in tab order), reason rendered as small graphite text under the button and linked by `aria-describedby` (merged with any caller `aria-describedby`), clicks ignored.
- Inert states (native `disabled`, `aria-disabled`, `loading`) get no hover inversion; disabled is 40% opacity with no shadow.
- States: primary rest = ink fill, white text, `shadow-brutal`; hover inverts (white fill, ink text, ink border); active loses the shadow and moves 2px down and right. Secondary = ink border, inverts on hover. Danger = `bg-danger` white text. Quiet = no border, ink text, underline on hover.
- Focus comes from the global `:focus-visible` outline added in s01; Button and every migrated site drop their `focus-visible:ring-*` / `focus-visible:outline-none` utilities.
- Existing props keep working: native `disabled`, `type`, `onClick`, `className` (merged with `twMerge`, so caller overrides still win), `aria-*`, `data-*`, and the three old variants. Default `md` keeps today's 40px height and 20px horizontal padding.
- Existing visible copy and accessible names are kept, except loading text drops the trailing "..." (e.g. "Removing", "Creating", "Saving"); no em-dash, double-dash, emoji or exclamation marks; tokens only, no raw hex in new classes.

**Block If:** none expected; the migration is mechanical.

**Never:**
- Touch card hover shadows (`ClientCard.tsx` article, `PostCard.tsx` card wrapper, `MetricsSummaryCards.tsx` `SummaryCard`): these are cards and move to `Card` in s08. `ClientCard.tsx` and `MetricsSummaryCards.tsx` therefore have no Button change.
- Migrate Campaign page, article editor or clipping buttons; non-hard-shadow controls (CampaignList filter tabs, pagination, mobile FAB, the mobile "Open" row link, CreateClientForm "Upgrade plan" link, "Skip for now", "Back to log in").
- Rename copy owned by glossary stories ("New Campaign", "Plan a new week", "Upgrade plan" stay as they are).
- Add Framer Motion, glassmorphism, rounded corners or new dependencies; run `npm run build`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Loading click | `loading`, `loadingLabel="Approving"`, `onClick` spy | `Loader2` shown, text "Approving", `aria-busy="true"`, `aria-disabled="true"`, spy not called, no `disabled` attr | Label and loadingLabel share one grid cell; inactive one is `invisible` so width = the wider of the two |
| Disabled with reason | `disabledReason="Connect a platform first"` | Focusable button, `aria-disabled="true"`, `aria-describedby` points at visible reason text, click ignored | Caller `aria-describedby` ids are kept and the reason id appended |
| Link | `href="/campaigns/new"` | Renders Next `Link` (`<a href>`), same variant classes | If also inert: keeps href, `aria-disabled="true"`, click `preventDefault` |
| Icon from Server Component | `iconStart={<ArrowRight />}` passed from a server page | Rendered with `aria-hidden` and size class | Accepts either a `LucideIcon` component or a React element (components cannot cross the server/client boundary) |
| Icon only | `iconOnly`, `aria-label="Why is analytics unavailable?"` | 44x44 square, name from `aria-label` | Missing `aria-label` is a type error |
| Small viewport | any `size` | `min-h-11` (44px) below `md`; `md:min-h-8`/`md:min-h-10` for sm/md; `lg` is `min-h-12` | |
| Legacy native disabled | `disabled` only | Native `disabled`, 40% opacity, no hover inversion | Unchanged behaviour for old call sites |

</intent-contract>

## Code Map

- `frontend/components/ui/Button.tsx` -- current: `"use client"`, `forwardRef<HTMLButtonElement>`, variants primary/secondary/danger, padding `px-[1.25rem] py-[0.625rem] max-md:min-h-[44px]`, ring focus utilities. Exported from `components/ui/index.ts` (also export `ButtonProps` type). 26 importers, none pass `ref`. `ConfirmModal.tsx` uses `variant="danger"`.
- `frontend/app/globals.css:138-145` -- `.shadow-brutal` (4px ink) and `.shadow-brutal-sm` exist; use `shadow-brutal` for primary. Global `:focus-visible` outline from s01 is unlayered and wins.
- `frontend/lib/utils.ts` -- `cn()` = `twMerge(clsx())`; reuse.
- `frontend/app/(app)/dashboard/page.tsx:20-26` and `frontend/app/(app)/campaigns/page.tsx:20-26` -- Server Components; "New Campaign" `Link` with `shadow-brutal` and `ArrowRight` before the label. Pass the icon as an element.
- `frontend/components/campaigns/CampaignList.tsx:120-126` -- empty-state "New Campaign" `Link` with `shadow-[4px_4px_0px_0px_var(--color-ink)]`, `ArrowRight` after the label. Only this one changes in the file. Tests in `__tests__/components/campaigns/CampaignList.test.tsx` find links by name "New Campaign" and the FAB `.sr-only`; keep both working.
- `frontend/components/clients/CreateClientForm.tsx:128-135` -- submit `<button>` with raw hex and hand shadow, text "Creating..." while `isPending`; becomes `Button type="submit" loading={isPending} loadingLabel="Creating"`; drop the redundant `aria-label`.
- `frontend/components/roadmap/PostCard.tsx:319-357` -- Restore/Edit/Remove `Button`s overriding `text-xs px-3 py-1.5 min-h-[44px]` and hand-setting `aria-busy` plus "Restoring..."/"Removing..." text; become `size="sm"` with `loading` and `loadingLabel`. Keep their `aria-label`s and `data-action`. Card wrapper shadow (line 150) stays.
- `frontend/__tests__/components/roadmap/PostCardUtc.test.tsx:135-149` -- asserts `toBeDisabled()` and text "Removing..."; update to `aria-disabled="true"`, `aria-busy="true"` and text "Removing". `RoadmapReviewClient`/`WeekGrid` pass `pending` through unchanged.
- `frontend/components/roadmap/RoadmapListClient.tsx:58-63,94-99` -- two "Plan a new week" links with `shadow-[4px_4px_0px_0px_#111111]`.
- `frontend/components/analytics/PlatformUnavailableState.tsx:106-115` -- 16px info toggle (`w-4 h-4 rounded-full`, below the 44px target); becomes `Button variant="quiet" iconOnly`; it uses `buttonRef` for focus return, so Button must forward `ref` to the `<button>`. Use negative vertical margin so the text line height does not grow. Tests in `__tests__/components/analytics/PlatformUnavailableState.test.tsx` query by name "Why is analytics unavailable?" and check `aria-expanded`.
- `frontend/app/(auth)/reset-password/ResetPasswordClient.tsx:167-172` -- "Request a new link" `Link` copying the primary classes by hand; `:192` Continue and `:266` submit `Button`s with `className="w-full"`; submit shows "Saving..." when `loading`. Becomes `fullWidth`, submit `loading loadingLabel="Saving"`. Test `__tests__/app/auth/ResetPasswordClient.test.tsx` finds the link and button by name.
- `frontend/components/clients/ClientCard.tsx`, `frontend/components/analytics/MetricsSummaryCards.tsx` -- read-only: the hard shadow is a card shadow (s08), no button to migrate.
- Tests: vitest + jsdom + Testing Library, `@` alias to `frontend/`; put new tests at `frontend/__tests__/components/ui/Button.test.tsx`. `next/link` renders a plain `<a>` in jsdom.

## Tasks & Acceptance

**Execution:**
- `frontend/components/ui/Button.tsx` -- implement Kit 4.1 per Boundaries and Matrix: discriminated props (iconOnly requires `aria-label`), `forwardRef` to the rendered `<button>` or `<a>`, label/loadingLabel stacked in one grid cell to keep width, `useId` for the reason id, wrapper `span` (inline-flex column, `w-full` when `fullWidth`) only when `disabledReason` is set, inert click guard, no ring utilities -- one Button for the app.
- `frontend/components/ui/index.ts` -- also export `type ButtonProps` -- consumers type wrappers.
- `frontend/app/(app)/dashboard/page.tsx`, `frontend/app/(app)/campaigns/page.tsx` -- header link becomes `<Button href="/campaigns/new" iconStart={<ArrowRight />} className="shrink-0">New Campaign</Button>` -- remove hand-copied primary.
- `frontend/components/campaigns/CampaignList.tsx` -- empty-state link becomes `Button href` with `iconEnd={ArrowRight}` -- same.
- `frontend/components/clients/CreateClientForm.tsx` -- submit becomes `Button` with `loading`/`loadingLabel` -- same, plus raw hex removed.
- `frontend/components/roadmap/PostCard.tsx` -- three action Buttons use `size="sm"`, `loading`, `loadingLabel`; remove overrides and manual `aria-busy` -- 44px from the size, not hand classes.
- `frontend/components/roadmap/RoadmapListClient.tsx` -- both "Plan a new week" links become `Button href` -- remove hand-copied primary.
- `frontend/components/analytics/PlatformUnavailableState.tsx` -- info toggle becomes `Button variant="quiet" iconOnly` with existing `ref`, `aria-label`, `aria-expanded`, `aria-controls`, `onClick` -- 44px touch target (Kit 7).
- `frontend/app/(auth)/reset-password/ResetPasswordClient.tsx` -- "Request a new link" becomes `Button href fullWidth`; Continue and submit use `fullWidth`; submit uses `loading`/`loadingLabel="Saving"` -- same.
- `frontend/__tests__/components/ui/Button.test.tsx` -- cover every Matrix row plus variants, sizes classes, `fullWidth`, `className` override wins, ref forwarding -- lock the contract.
- `frontend/__tests__/components/roadmap/PostCardUtc.test.tsx` -- update the Removing test for `aria-disabled`/`aria-busy` and "Removing" -- matches the new loading contract.
- `frontend/__tests__/components/ui/button-migration.test.ts` -- source scan: the dashboard page, campaigns page, `CampaignList.tsx`, `CreateClientForm.tsx`, `RoadmapListClient.tsx` and `ResetPasswordClient.tsx` contain no `shadow-[4px` and no `shadow-brutal`, and import `Button` -- guards against regrowth.

**Acceptance Criteria:**
- Given a Button with loading, when clicked, then it shows Loader2, keeps its width, sets aria-busy and ignores clicks.
- Given a Button with disabledReason, when focused by keyboard, then it is reachable and the reason is announced through aria-describedby.
- Given a viewport below 768px, when any Button size renders, then it is at least 44px tall.
- Given the dashboard, Campaigns list (empty), Plan My Week list, new Client form and reset password pages, when they render, then each former hand-styled primary is a `Button` with the same visible label and destination.
- Given the existing test suite, when vitest runs, then it passes with only the PostCard Removing assertion updated.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 13 (high 0, medium 3, low 10)
- defer: 0
- reject: 21 (high 0, medium 2, low 19)
- addressed_findings:
  - `[medium]` `[patch]` Focus lost when `disabledReason` toggles: fixed with a callback ref that refocuses the new node when the detached node had focus. An always-present `contents` wrapper was not used: it broke the Modal action-row child styles and five `parentElement` assertions in `PlatformConnectionCard.test.tsx` and `Modal.test.tsx`. Tests cover focus kept and focus not stolen.
  - `[medium]` `[patch]` Inert link: `prefetch={false}` and an `onAuxClick` guard (auxclick tested; prefetch untested).
  - `[medium]` `[patch]` PostCard and Button loading tests now assert which label layer is visible, not raw text.
  - `[low]` `[patch]` Button-only attributes stripped before rendering an anchor.
  - `[low]` `[patch]` Inert clicks call `stopPropagation`.
  - `[low]` `[patch]` Whitespace-only `disabledReason` ignored.
  - `[low]` `[patch]` `iconOnly` falls back to `iconEnd`.
  - `[low]` `[patch]` Quiet `iconOnly` gets `hover:bg-paper-deep`.
  - `[low]` `[patch]` Barrel exports `ButtonVariant`, `ButtonSize`, `ButtonIcon`.
  - `[low]` `[patch]` New tests: PostCard Restore in flight; ResetPasswordClient pending with no double submit; `CreateClientForm.test.tsx` idle name and pending state; `RoadmapListClient.test.tsx` CTA hrefs.

## Design Notes

Width-stable loading without measuring: put both contents in one grid cell and hide the inactive one with `invisible` (removed from the accessibility tree, keeps its box).

```tsx
<span className="inline-grid">
  <span className={cn("col-start-1 row-start-1 inline-flex items-center justify-center gap-2", loading && "invisible")}>{start}{children}{end}</span>
  {loadingLabel !== undefined || loading ? (
    <span className={cn("col-start-1 row-start-1 inline-flex items-center justify-center gap-2", !loading && "invisible")}>
      <Loader2 className="size-4 animate-spin" aria-hidden="true" />{loadingLabel ?? children}
    </span>) : null}
</span>
```

Icons as element or component: `isValidElement(icon) ? cloneElement(icon, { "aria-hidden": true, className: cn(iconSize, icon.props.className) }) : createElement(icon, {...})`. Server pages must pass elements because component functions cannot be serialised into a Client Component's props. Reduced motion already stops `animate-spin` globally.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/ui/Button.test.tsx __tests__/components/ui/button-migration.test.ts` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx eslint components/ui/Button.tsx "app/(app)/dashboard/page.tsx" "app/(app)/campaigns/page.tsx" components/campaigns/CampaignList.tsx components/clients/CreateClientForm.tsx components/roadmap/PostCard.tsx components/roadmap/RoadmapListClient.tsx components/analytics/PlatformUnavailableState.tsx "app/(auth)/reset-password/ResetPasswordClient.tsx" __tests__/components/ui` -- expected: no new errors versus baseline.

**Manual checks (if no CLI):**
- On the dashboard at 375px and 1280px: "New Campaign" is 44px tall on mobile, 40px on desktop, inverts on hover, presses in on click, shows the 2px ink outline on Tab.

## Auto Run Result

Status: done (changes left uncommitted in the working tree, as the caller instructed; the workflow's commit and clean-tree finalize steps were skipped on that instruction).

**Summary:** `Button` extended to Kit 4.1: variants primary, secondary, danger, quiet; sizes sm, md, lg with a 44px floor below md; `loading` with Loader2, aria-busy, aria-disabled (focus kept) and a width-stable label stack; `href` through Next `Link`; icons as Lucide component or element (server pages); `iconOnly` 44x44 with a required aria-label; `disabledReason` via aria-disabled plus aria-describedby with focus kept when the reason toggles; `fullWidth`. Hard-shadow primaries migrated in the dashboard and campaigns pages, the CampaignList empty state, CreateClientForm, RoadmapListClient and ResetPasswordClient; PostCard actions moved to `size="sm"` with `loading`; the PlatformUnavailableState info toggle is a 44px quiet iconOnly Button. ClientCard and MetricsSummaryCards are unchanged: their shadows are card shadows, owned by s08.

**Files changed (under `frontend/`):**
- `components/ui/Button.tsx` -- Kit 4.1 Button with the review fixes.
- `components/ui/index.ts` -- exports `ButtonProps`, `ButtonVariant`, `ButtonSize`, `ButtonIcon`.
- `app/(app)/dashboard/page.tsx`, `app/(app)/campaigns/page.tsx` -- "New Campaign" is a Button link.
- `components/campaigns/CampaignList.tsx` -- empty-state link is a Button.
- `components/clients/CreateClientForm.tsx` -- submit is a Button with `loading` ("Creating").
- `components/roadmap/PostCard.tsx` -- Restore, Edit, Remove use `size="sm"` and `loading`.
- `components/roadmap/RoadmapListClient.tsx` -- both "Plan a new week" links are Buttons.
- `components/analytics/PlatformUnavailableState.tsx` -- info toggle is a quiet iconOnly Button.
- `app/(auth)/reset-password/ResetPasswordClient.tsx` -- link, Continue and submit use Button (`fullWidth`, `loading` "Saving").
- `eslint-suppressions.json` -- CreateClientForm raw-hex count 7 to 6.
- Tests: new `__tests__/components/ui/Button.test.tsx`, `__tests__/components/ui/button-migration.test.ts`, `__tests__/components/clients/CreateClientForm.test.tsx`, `__tests__/components/roadmap/RoadmapListClient.test.tsx`; updated `__tests__/components/roadmap/PostCardUtc.test.tsx`, `__tests__/app/auth/ResetPasswordClient.test.tsx`.

**Review:** 13 patches applied (3 medium, 10 low), 0 deferred, 21 rejected. Follow-up review recommended: true (patched high 0, medium 3, low 10; score 3x3 + 10 = 19).

**Verification (after the fixes):**
- `npx tsc --noEmit`: pass.
- eslint on every touched source and test file: exit 0.
- `npx vitest run`: 124 files, 1773 tests pass (two clean runs). One earlier run showed 1 failure while the helper ran its own suite at the same time; most likely the s01 design-tokens probe writing a shared temp folder. It did not recur.
- `npm run build` not run (caller instruction). The manual check at 375px and 1280px was not done.

**Residual risks:**
- When the reason toggles, the button node still remounts; focus is moved to the new node, so a screen reader may announce it again.
- With `disabledReason` set, layout classes such as `mb-6` or `shrink-0` apply to the inner button, not the wrapper.
- PostCard actions are 32px tall from 768px up (Kit rule is 44px below md only).
- The 44x44 info toggle adds horizontal space inside its line of text.
- `sm` and `md` keep an extra `max-md:min-h-[44px]` class so the older MobileNav and PlatformConnectionCard touch-target tests match.
- The primary press uses `active:shadow-none!` because `.shadow-brutal` is unlayered CSS.
- CreateClientForm still has 6 raw-hex classes; three review subagents read the diff from a scratch file rather than inline.
