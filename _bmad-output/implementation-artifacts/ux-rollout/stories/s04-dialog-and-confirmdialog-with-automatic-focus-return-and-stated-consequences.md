---
title: 'Dialog and ConfirmDialog with automatic focus return and stated consequences'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: '49ffa33e4d03b327ce572af7a3ee47bf6cc52e03'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** Focus is lost after closing the blog editor, video panel, media manager, tokens and connections dialogs (only callers that wire `triggerRef` get it back); two hand-built dialogs (`RevoiceButton`, `UpgradePromptModal`) copy the focus trap; destructive dialogs do not list what they remove, Revoke token is not styled as dangerous, one place uses native `window.confirm`, and the two re-analyze dialogs contradict each other ("cannot be undone" vs "previous profile will be kept").

**Approach:** Build Kit 4.4: `components/ui/Dialog.tsx` (automatic focus return, `size`, `variant`, a stack so nested dialogs work) and `components/ui/ConfirmDialog.tsx` (`consequences`, `irreversible`, `confirmLabel`, `tone`, `typeToConfirm`); `Modal.tsx` and `ConfirmModal.tsx` become alias re-exports. Migrate the story's named files onto them.

## Boundaries & Constraints

**Always:**
- Dialog keeps today's Modal behaviour: `role="dialog"`, `aria-modal`, `aria-labelledby` (+ `aria-describedby`), Esc closes, Tab trapped via `lib/focus.ts` `trapTabKey`, body scroll lock restoring the previous value, backdrop click closes, close X (`aria-label="Close dialog"`), `useKeyboardOffset` `--kb-offset`, mobile full-screen classes and the `data-modal-actions` contract, `initialFocusRef` else first visible focusable. Title `h2` uses `font-display` (not `font-heading`).
- Focus return (Kit 4.4): when a dialog opens, remember `document.activeElement`. When it closes or unmounts while open, pick the target: `triggerRef.current` if connected, else the remembered element if connected. Only move focus if the caller has not already moved it: `document.activeElement` is `body`/null or inside the closing panel. If no target is connected, after a microtask, focus the first `h1` (add `tabindex="-1"` if it is not focusable) only if `document.activeElement` is still `body`/null.
- Nested dialogs: a module-level stack; only the top dialog handles Esc and Tab. Render a nested dialog as a sibling, never inside another dialog's panel (the panel has a transform, which breaks `fixed`).
- `size`: `sm` 400px, `md` 512px (default, today's `max-w-lg`), `lg` 720px. `variant`: `dialog` (centred, default) or `sheet` (full height from the right on desktop, width by size, left ink border; full screen below `md` like the dialog). Motion: 150 ms open only, already off under reduced motion.
- ConfirmDialog (Kit 4.4 table): optional `description`; `consequences: string[]` as a `ul`; `irreversible` appends the paragraph "This cannot be undone." in `text-ink` (description in `text-graphite`) as the last line of the described block (`aria-describedby` points at the whole block). `tone: "default" | "danger"` (legacy `confirmVariant` maps primary to default, danger to danger; `tone` wins). Danger uses `Button variant="danger"` and focuses Cancel first unless `initialFocusRef`; default focuses confirm. `typeToConfirm`: a labelled input ("Type {value} to confirm"), confirm disabled until the trimmed input equals the value exactly; resets on reopen. Loading uses Button `loading` with `loadingLabel` (default: the confirm label); Cancel disabled while loading. Keep `children`, `error` (`role="alert"`), `confirmDisabled`, `triggerRef`, `initialFocusRef`.
- Exports: `Dialog`, `ConfirmDialog` and aliases `Modal`, `ConfirmModal` (plus their prop types) from `components/ui/index.ts`; `Modal.tsx` / `ConfirmModal.tsx` re-export from the new files, including `MODAL_MOBILE_PANEL_CLASSES`, `MODAL_CLOSE_BUTTON_CLASSES`, `getVisibleFocusable` (WeekGrid imports one). Drop `MODAL_MOBILE_PANEL_CLASSES_P8` once unused.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji; "Brand voice" / "Update brand voice" per glossary; upgrade action reads "See plans" to `CHOOSE_PLAN_HREF`; never "draft" for articles. Tokens only in touched markup (no new raw hex; prune stale suppressions for touched files with `npx eslint --prune-suppressions <files>`).

**Block If:** none expected.

**Never:**
- ClientSwitcher sheet, WeekGrid drawer, MobileDrawer (s13, s39); delete-client dialog copy (s31); Account delete moving to `typeToConfirm`; other callers' copy beyond what is listed.
- A portal, Radix, Framer Motion or any new dependency; `npm run build`; backend changes.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Esc close | Dialog opened from a button, no `triggerRef` | Focus returns to that button | |
| Caller moved focus | Confirm handler focuses an editor, then closes | Focus stays on the editor | |
| Trigger gone | Opener removed while open (revoked token row) | First `h1` focused | Only if nothing else took focus |
| Nested | ConfirmDialog sibling opens over an open Dialog; Esc | Only the top one closes; focus returns into the lower dialog | Closing both at once ends on the lower dialog's opener |
| Danger | `tone="danger"`, `irreversible` | Cancel focused; last described line "This cannot be undone." | |
| Type to confirm | `typeToConfirm="Acme"`, input "acme" then " Acme " | Disabled, then enabled | Click while disabled does nothing |
| Close then open | One dialog closes as another opens in the same render | New dialog keeps focus inside; closing it returns to the first opener | |

</intent-contract>

## Code Map

- `frontend/components/ui/Modal.tsx` -- current Modal: mobile class constants (`MOBILE_PANEL_BASE`, `MODAL_MOBILE_PANEL_CLASSES`, `_P8`), `MODAL_CLOSE_BUTTON_CLASSES`, `getVisibleFocusable`; focus return only via `triggerRef` (effect on `isOpen`); keydown on `document` with no stack. Move the body to `Dialog.tsx`.
- `frontend/components/ui/ConfirmModal.tsx` -- current: `confirmVariant`, `confirmDisabled`, `loadingLabel` default "Please wait...", confirm first then Cancel in `data-modal-actions`, `useId` ids. Move to `ConfirmDialog.tsx`.
- `frontend/lib/focus.ts` -- `getFocusableElements`, `trapTabKey`; reuse.
- `frontend/components/ui/Button.tsx` -- `loading`/`loadingLabel` (aria-busy + aria-disabled, label layer swap), `href` renders Link, forwards refs for both; variants include `danger`.
- `frontend/app/globals.css:65-158` -- keyframes and `.animate-*` utilities; add a 150 ms `slide-in-right` for the sheet.
- `frontend/components/campaigns/RevoiceButton.tsx` -- hand-built `RevoiceConfirmModal` (own trap, scroll lock, Cancel-first focus, Esc blocked while loading, raw hex, "Create a re-voiced draft?", "Creating..."). Replace with `ConfirmDialog`: title "Re-voice this Campaign?", description = campaign title, consequences "A new Campaign is written with the current brand voice.", "The original Campaign does not change.", "The new Campaign needs review before it publishes.", confirm "Create re-voiced Campaign", loading "Creating"; fallback error "Could not create the re-voiced Campaign. Try again."; `onClose` ignored while loading. Trigger button raw hex to tokens.
- `frontend/components/common/UpgradePromptModal.tsx` -- hand-built, store-driven (`useUIStore` `upgradePromptMessage`, `hideUpgradePrompt`), "Subscribe" via `window.location.href`. Becomes `Dialog size="sm"` title "Subscription required", body the message, `Button href={CHOOSE_PLAN_HREF} onClick={hide}` "See plans" (initial focus) and secondary "Cancel". Mounted once in `components/layout/AppShell.tsx:72`.
- `frontend/components/publishing/DeliveryTokensCard.tsx:250-300` -- reveal modal `onClose` uses `window.confirm`; "Done" closes without the check; "Copied!" label; revoke modal uses a primary button and inline "This cannot be undone."; create modal says "hidden drafts". Route every reveal close (X, Esc, backdrop, Done) through one handler: copied closes, otherwise opens a sibling `ConfirmDialog` "Close without copying the token?", consequences "You will not be able to see this token again.", confirm "Close anyway", tone danger; confirm closes both. Revoke becomes `ConfirmDialog` tone danger, title "Revoke {name}?", consequences "Any application using this token loses access immediately.", irreversible, confirm "Revoke token", loading "Revoking". "Copied!" to "Copied"; "hidden drafts" to "hidden articles".
- `frontend/components/clients/ClientDetail.tsx:188-202,253-307,452-470,522-560` -- URL-change dialog (`showReAnalyzeModal`, PATCH with `confirm_url_change`; backend `routers/clients.py:271` sets `brand_voice_profile=None`, so the voice is removed now) and refresh dialog (`clientsApi.ingest`; backend keeps the old profile until the new one is ready and merges, `services/ingestion.py:403-440`). Refresh dialog becomes the shared `UpdateBrandVoiceDialog`; trigger label "Refresh voice profile" to "Update brand voice"; error fallback "Could not start the brand voice update. Try again.". URL-change dialog: title "Change the website and rebuild the brand voice?", consequences "The current brand voice is removed now.", "A new brand voice is built from {domain}.", irreversible, tone danger, confirm "Save and update brand voice". Delete dialog untouched (alias).
- `frontend/components/clients/VoiceSetupPage.tsx:263-273,384-397,451-463` -- second refresh dialog ("previous profile will be kept"); same shared dialog, trigger label "Update brand voice", same error fallback.
- Alias consumers checked, unchanged source: `app/(app)/blog/[id]/article-editor.tsx`, `components/campaigns/BlogEditor.tsx` (handlers call `editor.chain().focus()` before closing: must keep editor focus), `CampaignVideoPanel.tsx`, `MediaItemsManager.tsx`, `approval-panel.tsx`, `PlatformConnectionCard.tsx`, `PlatformConnectionsClient.tsx`, `GitHubConnect.tsx`, `AccountClient.tsx`, `components/roadmap/WeekGrid.tsx` (imports `MODAL_CLOSE_BUTTON_CLASSES`).
- Tests to update: `__tests__/components/ui/Modal.test.tsx` (188-266 cover Revoice/Upgrade md:hidden close and `-mx-8`), `__tests__/components/ui/ConfirmModal.test.tsx` (loading uses `toBeDisabled`, "Please wait..."), `__tests__/components/ClientDetail.test.tsx:100-165` ("Re-analyze voice profile?", `/^re-analyze$/`), `__tests__/components/clients/VoiceSetupPage.test.tsx`, `__tests__/app/clients/VoicePage.test.tsx`, `__tests__/app/account/AccountClient.test.tsx`, `__tests__/components/MediaItemsManager.test.tsx`, `__tests__/components/CampaignVideoPanel.test.tsx`. Vitest + jsdom, `@` alias to `frontend/`.

## Tasks & Acceptance

**Execution:**
- `frontend/components/ui/Dialog.tsx` -- new: Dialog per Boundaries -- one focus-safe dialog.
- `frontend/components/ui/ConfirmDialog.tsx` -- new: ConfirmDialog per Boundaries -- stated consequences.
- `frontend/components/ui/Modal.tsx`, `frontend/components/ui/ConfirmModal.tsx`, `frontend/components/ui/index.ts` -- alias re-exports and new exports -- callers migrate gradually.
- `frontend/app/globals.css` -- `slide-in-right` keyframe and `.animate-slide-in-right` (150 ms) -- sheet open.
- `frontend/components/clients/UpdateBrandVoiceDialog.tsx` -- new: ConfirmDialog with title "Update brand voice?", description "Read {clientName}'s website and uploaded files again and rebuild the brand voice.", consequences "The current brand voice stays until the new one is ready." and "Uploaded files are kept.", confirm "Update brand voice", loading "Starting", tone default -- one dialog for both callers.
- `frontend/components/campaigns/RevoiceButton.tsx`, `frontend/components/common/UpgradePromptModal.tsx`, `frontend/components/publishing/DeliveryTokensCard.tsx`, `frontend/components/clients/ClientDetail.tsx`, `frontend/components/clients/VoiceSetupPage.tsx` -- migrate per Code Map.
- `frontend/__tests__/components/ui/Dialog.test.tsx` -- new: every Matrix row, sizes, sheet classes, stack, H1 fallback, StrictMode open (focus still inside, still returns).
- `frontend/__tests__/components/ui/ConfirmDialog.test.tsx` -- new (fold in the old ConfirmModal cases): consequences list, irreversible last line and colour, tone focus, legacy `confirmVariant`, `typeToConfirm`, loading.
- `frontend/__tests__/components/publishing/DeliveryTokensCard.test.tsx` -- new: revoke is danger with consequences and focus returns to "New Token" or `h1`; uncopied close (Esc and Done) opens the confirm, Cancel keeps the token dialog, "Close anyway" closes both and focus lands on the opener; copied closes directly.
- `frontend/__tests__/components/campaigns/RevoiceButton.test.tsx`, `frontend/__tests__/components/common/UpgradePromptModal.test.tsx` -- new: copy, focus on open, Esc returns focus to the opener; "See plans" links to `/account#choose-plan`.
- `frontend/__tests__/components/ui/dialog-migration.test.ts` -- new source scan of `app`, `components`, `hooks`, `lib`: no `window.confirm`; `role="dialog"`/`aria-modal` only in `components/ui/Dialog.tsx`, `ClientSwitcher.tsx`, `MobileDrawer.tsx`, `WeekGrid.tsx`; no "Re-analyze voice profile" text (build searched strings from parts).
- Existing tests in the Code Map -- update to new copy and behaviour.

**Acceptance Criteria:**
- Given any Dialog opened from a button, when closed with Esc, then focus returns to that button.
- Given a danger ConfirmDialog, when it opens, then focus is on Cancel and the last line reads "This cannot be undone." when irreversible.
- Given grep for window.confirm in frontend/, when run, then there are no matches.
- Given a Client with a brand voice, when "Update brand voice" is chosen on the Client page or the voice page, then the same dialog shows "The current brand voice stays until the new one is ready."
- Given the token reveal dialog before copying, when the user closes it any way, then "Close without copying the token?" appears and Cancel keeps the token visible.
- Given a refused action raises the upgrade prompt, when it shows, then its action reads "See plans" and goes to `/account#choose-plan`.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 12 (high 0, medium 3, low 9)
- defer: 0
- reject: 14 (high 0, medium 0, low 14)
- addressed_findings:
  - `[medium]` `[patch]` ConfirmDialog could be closed with Esc, backdrop or X while loading: Dialog `dismissible` prop, ConfirmDialog passes `!isLoading`; tested.
  - `[medium]` `[patch]` Late revoke success could close another token's dialog: target cleared only if it is the revoked token.
  - `[medium]` `[patch]` Website-change dialog showed no error: `reAnalyzeError` shown inside the dialog; tested.
  - `[low]` `[patch]` Refresh cleared hasVoiceProfile, contradicting "stays until the new one is ready": no longer cleared; failed job now says the previous profile was kept; tested.
  - `[low]` `[patch]` typeToConfirm trims both sides, quotes the value in the label; focus-in-field test.
  - `[low]` `[patch]` Esc ignores defaultPrevented events; focus history capped at 5 and pruned of detached nodes.
  - `[low]` `[patch]` Index keys for consequences; blank description renders nothing.
  - `[low]` `[patch]` DeliveryTokensCard sentence-case titles, "Revoke the token {name}?", useId for the name field.
  - `[low]` `[patch]` Migration guard regex covers every quoting of role dialog/alertdialog and aria-modal.
  - `[low]` `[patch]` UpgradePromptModal test imports CHOOSE_PLAN_HREF.
  - `[low]` `[patch]` ClientDetail fallback error text tested.
  - `[low]` `[patch]` Focus-return tests at MediaItemsManager, CampaignVideoPanel, PlatformConnectionCard and BlogEditor (real TipTap).

## Design Notes

Focus return lives in its own effect keyed only on `isOpen`, declared before the initial-focus effect, so StrictMode's cleanup-then-setup re-stores the opener and React's all-cleanups-before-setups order handles one dialog closing as another opens.

```ts
useEffect(() => {
  if (!isOpen) return;
  const opener = document.activeElement as HTMLElement | null;
  const panel = panelRef.current;
  return () => {
    const active = document.activeElement;
    if (active && active !== document.body && !panel?.contains(active)) return; // caller moved focus
    const target = [triggerRefRef.current?.current, opener].find((el) => el?.isConnected);
    if (target) target.focus(); else queueMicrotask(focusH1IfNothingFocused);
  };
}, [isOpen]);
```

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/ui __tests__/components/publishing __tests__/components/campaigns __tests__/components/common __tests__/components/ClientDetail.test.tsx __tests__/components/clients __tests__/app/clients` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes (run alone).
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx eslint components/ui components/campaigns/RevoiceButton.tsx components/common components/publishing/DeliveryTokensCard.tsx components/clients __tests__/components/ui` -- expected: no new errors versus baseline.
- `cd frontend && grep -rn "window.confirm" . --include=*.ts --include=*.tsx --exclude-dir=node_modules --exclude-dir=.next` -- expected: no matches.

## Auto Run Result

Status: done. Changes are uncommitted in the working tree, as the caller instructed, so the workflow's commit and clean-tree steps were skipped.

**Summary:** Kit 4.4 Dialog and ConfirmDialog. Focus returns automatically when a dialog closes. Dialogs stack, have sizes sm, md and lg, and have a sheet variant. ConfirmDialog states consequences, marks irreversible actions, has a danger tone that focuses Cancel first, and supports type-to-confirm. Modal and ConfirmModal are kept as aliases. RevoiceButton, UpgradePromptModal (now "See plans"), DeliveryTokensCard (`window.confirm` removed, revoke is a danger dialog) and the two re-analyze dialogs (now one shared "Update brand voice" dialog) were migrated.

**Files (frontend/):**
- New: `components/ui/Dialog.tsx`, `components/ui/ConfirmDialog.tsx`, `components/clients/UpdateBrandVoiceDialog.tsx`.
- Aliases: `components/ui/Modal.tsx`, `components/ui/ConfirmModal.tsx`, `components/ui/index.ts`.
- `app/globals.css`: `slide-in-right` keyframe for the sheet.
- Migrated: `components/campaigns/RevoiceButton.tsx`, `components/common/UpgradePromptModal.tsx`, `components/publishing/DeliveryTokensCard.tsx`, `components/clients/ClientDetail.tsx`, `components/clients/VoiceSetupPage.tsx`, and `components/clients/ExpandedProfileReview.tsx` (its "Update brand voice" buttons).
- `eslint-suppressions.json`: pruned.
- Tests:
  - New: Dialog, ConfirmDialog, dialog-migration, DeliveryTokensCard, RevoiceButton, UpgradePromptModal and BlogEditorLinkFocus.
  - Removed: ConfirmModal.test.tsx; its cases moved into the ConfirmDialog tests.
  - Updated: Modal, ClientDetail, VoiceSetupPage, AccountClient, MediaItemsManager, CampaignVideoPanel and PlatformConnectionCard.

**Review:** 12 patches applied (high 0, medium 3, low 9), 0 deferred, 14 rejected. Follow-up review recommended: true (score 3x3 + 9 = 18).

**Verification:**
- `npx tsc --noEmit`: clean.
- `npx vitest run` (full suite, run alone): 1934 tests pass.
- `window.confirm` grep over `frontend/`: no matches.
- eslint on touched files: the implementer reports no new errors; the remaining errors were already on the baseline.
- `npm run build` was not run (caller instruction). No browser check.

**Residual risks:**
- Existing danger dialogs (article slug change, media delete, client delete, video remove) now open with focus on Cancel.
- `typeToConfirm`, the sheet variant and the lg size have no production caller yet.
- The deletion of `ConfirmModal.test.tsx` is unstaged.
- The BlogEditor focus test shows the editor ends up focused one animation frame after the dialog has already returned focus.
