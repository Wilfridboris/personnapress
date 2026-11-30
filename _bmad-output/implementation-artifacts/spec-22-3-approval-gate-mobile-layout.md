---
title: 'Story 22.3: Approval Gate Mobile Layout'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '8a9cc1fed3c68bad27bb9ba92beef8a3fc887776'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-22-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-22-1-mobile-navigation-global-touch-targets.md'
warnings: []
deferred:
  - summary: >-
      Fixed Approval Gate footers do not pad for env(safe-area-inset-bottom), so Approve and Reject sit near the iOS home indicator.
    evidence: |-
      Same root cause as the 22.1 and 22.2 safe-area items (no viewport-fit=cover); handle together.
    location: >-
      frontend/app/(app)/campaigns/[id]/approval-panel.tsx
    severity: low
---

<intent-contract>

## Intent

**Problem:** On phones the Approval Gate stacks the blog editor, image panel and every social editor into one very long page; the TipTap toolbar can overflow, the pending Approve/Reject footer uses desktop padding and sub-44px buttons.

**Approach:** Below `md`, add a tab strip (Blog, X, LinkedIn, Image) to `ApprovalGateClient` that shows one pane at a time by toggling `max-md:hidden` on the existing panes (desktop markup and order unchanged), make the blog editor a bounded scroll area with a horizontally scrollable toolbar, and turn the pending footer into a full-width two-button bar on mobile. All approval-gate edits are layout-only and minimal because a concurrent branch is editing these files.

## Boundaries & Constraints

**Always:** `>= md` rendering unchanged (only `max-md:` / `md:hidden` utilities, plus inert `data-*` attributes); Paper Style (`rounded-none`, ink `#111111`, white bar); lucide-react only; no emojis or em-dashes in copy; 44px mobile touch targets; keep every editor mounted (tabs hide with CSS, never unmount, so unsaved edits and refs survive tab switches).

**Block If:** none expected.

**Never:** reformat, reorder, or rename unrelated code in `approval-panel.tsx`, `SocialPostEditors.tsx`, `ImagePanel.tsx`, `BlogEditor.tsx` (concurrent work); change approve/reject/publish logic; change props or the `SocialPostEditorsHandle` API; backend changes.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Default tab | full campaign, mobile | Tab strip `md:hidden grid grid-cols-4 border-b border-[#111111]`, Blog selected, only blog pane visible on mobile | n/a |
| Switch to X | tap X | Social pane visible with only the X section shown (other `data-social-section` blocks hidden on mobile); blog and image panes `max-md:hidden` | n/a |
| Switch to LinkedIn | tap LinkedIn | Social pane visible with the X section hidden; LinkedIn and Meta sections (Instagram, Facebook, Threads) and the Save button visible | n/a |
| Switch to Image | tap Image | Image pane visible, others hidden on mobile | n/a |
| Social-only campaign | `hideBlogSection` true | Blog tab omitted, grid columns match tab count, first available tab selected | n/a |
| Roadmap social post | `isRoadmapSocialPost` true | Image tab omitted (ImagePanel is not rendered) | n/a |
| X section absent | `hideBlogSection && !x_post` | X tab omitted | n/a |
| Keyboard | ArrowLeft/ArrowRight/Home/End on a tab | Moves selection and focus with wraparound; roving tabIndex | n/a |
| Pending footer | status pending_approval, mobile | Footer has `max-md:p-4 max-md:gap-3 max-md:z-40 max-md:border-[#111111] max-md:bg-[#FFFFFF]`; Approve and Reject `max-md:flex-1 max-md:min-h-[44px] max-md:justify-center` | n/a |

</intent-contract>

## Code Map

- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- owns layout. Content grid L153-244 (`grid-cols-1 lg:grid-cols-5`, `pb-24` = 96px clears the fixed footer, satisfying the 80px bottom padding): blog `<section>` L159, `ImagePanel` L210 (inside `<aside>`), social container `<div className="border border-border">` L220-240 wrapping `SocialPostEditors`. Add `mobileTab` state, compute available tabs from `hideBlogSection`, `isRoadmapSocialPost`, X visibility (`hideBlogSection ? !!campaign.x_post : true`); render tab strip before the grid; add `id`s and conditional `max-md:hidden` to the blog section, an ImagePanel wrapper div, and the social container; on the social container add arbitrary-variant classes: X tab `max-md:[&_[data-social-section]:not([data-social-section=x])]:hidden`, LinkedIn tab `max-md:[&_[data-social-section=x]]:hidden`. Wrap `BlogEditor` in `<div className="max-md:max-h-[60dvh] max-md:overflow-y-auto">`. Note: the `<aside>` stays; when the Blog tab is active on mobile both aside children are hidden, so give the aside `max-md:space-y-0` only if needed for empty spacing.
- `frontend/components/campaigns/SocialPostEditors.tsx` -- section wrapper divs: X L306 `{showXSectionEffective && (<div>`, LinkedIn L416, Instagram ~L453, Facebook ~L497, Threads ~L535. Add only `data-social-section="x|linkedin|instagram|facebook|threads"` to each wrapper `<div>`; touch nothing else.
- `frontend/components/campaigns/BlogEditor.tsx` -- toolbar div L329 `flex items-center gap-1 px-4 py-2 border-b border-border`: add `max-md:overflow-x-auto` and make toolbar buttons not shrink on mobile (add `max-md:shrink-0` to the toolbar container children via `max-md:[&>*]:shrink-0`). Editor `editorProps.attributes.class` L130-137 `min-h-[300px]`: add `max-md:min-h-[200px]`.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` L1635 pending footer div and its two buttons L1636-1666: class-string additions only.
- `frontend/components/layout/AppShell.tsx` -- move `<MobileDrawer />` after `<main>` so its z-40 backdrop paints above page-level z-40 bars (equal z-index, later DOM wins). No other change.
- `frontend/components/campaigns/ImagePanel.tsx` -- already full-width `object-cover` image (aspect 1200/630 inline style), alt input and full-width buttons stacked, buttons get the 22.1 44px floor via `Button`. Only add `max-md:text-base` to the alt input (L245) to stop iOS zoom. Keep the inline aspect ratio (desktop unchanged).
- Tests: `frontend/__tests__/app/campaigns/ApprovalGateClient.test.tsx`, `frontend/__tests__/app/campaigns/ApprovalPanel.test.tsx` (pass at baseline; extend).

## Tasks & Acceptance

**Execution:**
- `ApprovalGateClient.tsx` -- mobile tab strip (role tablist, tabs with `aria-selected`, `aria-controls`, roving `tabIndex`, arrow keys, `min-h-[44px]`, `font-mono` uppercase labels, active tab `bg-[#111111] text-white` or underline in Paper Style), pane toggling, blog scroll wrapper.
- `SocialPostEditors.tsx` -- five `data-social-section` attributes.
- `BlogEditor.tsx` -- toolbar overflow and editor min height on mobile.
- `approval-panel.tsx` -- pending footer mobile bar classes.
- `AppShell.tsx` -- render order.
- `ImagePanel.tsx` -- alt input 16px on mobile.
- Tests for each I/O matrix row.

**Acceptance Criteria:**
- Given the Approval Gate below 768px, when it renders, then a full-width 4-column tab strip (Blog, X, LinkedIn, Image) with `border-b border-[#111111]` appears and one pane shows at a time.
- Given the Blog tab on mobile, then the editor scrolls inside `max-h-[60dvh]`, the toolbar scrolls horizontally, and the editing area is at least 200px tall.
- Given the X or LinkedIn tab on mobile, then the textarea is full width with its counter below and nothing overflows at 375px.
- Given the Image tab on mobile, then the image is full width `object-cover` and the regenerate button and alt input stack below it, each button at least 44px.
- Given any tab on mobile, then a fixed white bottom bar with a `#111111` top border holds Approve and Reject as equal-width 44px buttons and content clears it.
- Given `>= md`, then the multi-column layout and footer are unchanged and the tab strip is hidden.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 8 (high 1, medium 1, low 6)
- defer: 1 (low 1)
- reject: 12
- addressed_findings:
  - `[high]` `[patch]` LinkedIn tab hid the X section even when no X tab existed, stranding non-feed X thread/poll drafts on social-only campaigns; X is now hidden on the LinkedIn tab only when an X tab exists.
  - `[medium]` `[patch]` LinkedIn tab label was shown for campaigns with no LinkedIn section; it is labelled "Social" in that case.
  - `[low]` `[patch]` Panes lacked tabpanel semantics; added `role="tabpanel"` and `aria-labelledby` (social pane follows the active social tab).
  - `[low]` `[patch]` Tab strip scrolled away on long panes; now sticky under the 56px top bar.
  - `[low]` `[patch]` BlogEditor toolbar scrolled out of the 60dvh area; toolbar is sticky inside it on mobile.
  - `[low]` `[patch]` Social textareas and the TipTap editor were 14px (iOS zoom); 16px below md.
  - `[low]` `[patch]` `KeyboardEvent` type import shadowed the DOM type; aliased.
  - `[low]` `[patch]` Drawer-after-main render order unpinned; added a document-order test. Tests added for the X-reachability and Social label rules.

## Design Notes

- Panes are hidden with CSS rather than unmounted so TipTap and textarea state, dirty flags, and imperative refs used by `ApprovalPanel` stay intact.
- The LinkedIn tab also carries the Meta sections and the "Save social posts" button; the story's four tabs predate Meta channels and adding tabs would exceed the AC. It is labelled "Social" when the campaign has no LinkedIn section, and it only hides the X section when X has its own tab.
- ImagePanel keeps its 1200/630 aspect (close to 16:9) to avoid desktop change and conflicts with the concurrent media work.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/app/campaigns` -- expected: all pass.
- `cd frontend && npx vitest run __tests__/components/SocialPostEditors.test.tsx __tests__/components/BlogEditor.test.tsx __tests__/components/layout` -- expected: pass (SocialPostEditors may show 1 known flaky/pre-existing failure noted in deferred-work).
- `cd frontend && npx tsc --noEmit` -- expected: no errors in touched non-test files.

## Auto Run Result

Status: done

**Summary:** Below md the Approval Gate shows a sticky tab strip (Blog, X, LinkedIn, Image, adapted to campaign type) with one pane visible at a time via CSS (editors stay mounted). The blog editor scrolls inside 60dvh with a sticky, horizontally scrollable toolbar and a 200px minimum; social textareas and the editor use 16px text; the pending footer becomes a full-width white bar with equal 44px Approve and Reject buttons. Desktop markup and classes are unchanged.

**Files changed:**
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- tab strip, pane toggling, tabpanel semantics, blog scroll wrapper.
- `frontend/components/campaigns/SocialPostEditors.tsx` -- five `data-social-section` attributes only.
- `frontend/components/campaigns/BlogEditor.tsx` -- mobile toolbar overflow and stickiness, editor min height and 16px text.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` -- pending footer and its two buttons, class additions only.
- `frontend/components/campaigns/ImagePanel.tsx` -- alt input 16px on mobile.
- `frontend/components/layout/AppShell.tsx` -- MobileDrawer rendered after main.
- Tests: `ApprovalGateClient.test.tsx`, `ApprovalPanel.test.tsx`, `SocialPostEditors.test.tsx`, `MobileNav.test.tsx`.

**Review findings:** 8 patches (1 high, 1 medium, 6 low), 1 deferred (safe area), 12 rejected (ImagePanel 1200/630 aspect kept to avoid desktop change and media-manager conflicts, existing pb-24 already exceeds 80px, AC-literal hex colors, other footer states out of AC5 scope, shared roadmap image under X tab acceptable, read-only renderer not in AC2, validation-in-hidden-pane speculative, stale tab state already falls back, class-name test brittleness).

**Follow-up review recommendation:** true (a high-severity patch was applied).

**Verification:** campaigns, layout, SocialPostEditors and BlogEditor suites 169/169 pass; tsc clean for non-test files; Tailwind 4.3.2 compiles the arbitrary variants into width < 48rem rules (checked by the implementer).

**Residual risks:** jsdom tests check classes, not rendered layout. Merge-conflict risk with the concurrent approval-gate branch in `SocialPostEditors.tsx` (five attribute lines), `approval-panel.tsx` (pending footer lines) and `ApprovalGateClient.tsx` (content grid region).
