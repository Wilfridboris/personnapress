---
title: 'Batch 2: page frame (s07, s08, s09)'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: '614f3ce129dd43fe3f95f3d6e3a8ba0e3b7b9f6f'
baseline_commit: '614f3ce129dd43fe3f95f3d6e3a8ba0e3b7b9f6f'
review_loop_iteration: 0
stories: ['34-7', '34-8', '34-9']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['oversized: batch of three stories, built one implementer per story in the order below']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Every page draws its own H1 (sizes, fonts, raw hex), back links read "Back to campaigns", "My Blog", "All recordings" or "Back to plans", several routes have no document title, and focus is left behind on client navigation. Empty lists use twelve different boxes and copy, some with no action; `Card` has no callers. Only one section has a `loading.tsx`, none has an `error.tsx`, and 24 hand-made `animate-pulse` placeholders remain.

**Approach:** Build kit 4.5 `PageHeader`, 4.3 `EmptyState`, 4.6 `Card` and 4.9 skeleton variants plus `ErrorState`, and move the pages onto them, in three stories built in this order: **s07** PageHeader on every app page; **s08** EmptyState and Card; **s09** skeletons, `loading.tsx` and `error.tsx`.

## Boundaries & Constraints

**Always:**
- Kit sections 0, 3, 4.3, 4.5, 4.6 and 4.9 are the design of record (props, layout, copy, sizes). Tokens only in touched markup, the global focus outline, 44px targets, motion behind `motion-safe`. Copy: sentence case, no em-dash, double-dash, exclamation marks or emoji; never "draft" for articles. New components exported with prop types from `components/ui/index.ts`.
- s07 `PageHeader`: one `h1` in `font-display` with `tabIndex={-1}`; optional `subtitle`, `back {href,label}` (ArrowLeft, own line), `status`, `actions`, `meta`; title wraps, never truncates. Focus moves to the H1 after a client-side navigation, not on the first page load and not while a dialog is open. Keep today's H1 wording except where this spec renames it (glossary renames are s14/s15). Back links read "Back to Content" (campaigns/new, campaigns/[id]), "Back to Blog" (article editor), "Back to Clips" (recording page), "Back to Plan My Week" (PlanMyWeekClient, RoadmapReviewClient), "Back to Client" (voice page).
- s07 document titles: every app route renders "{H1 text} | PersonnaPress" through the root `title.template` (server `metadata`/`generateMetadata`; a segment `layout.tsx` for client-only pages; a client effect only where the title is known only on the client, as RecordingPage does today).
- s08 `EmptyState`: `variant` page (dashed 1px border box, 48px padding, centred, title as heading) or inline (one graphite line plus a quiet action); `headingLevel` 2 or 3; icon `aria-hidden`; not a live region. Kit 4.3 copy table is used verbatim where a row exists; other empty states keep their meaning, rewritten to sentence case ending in a period.
- s08 `Card`: kit 4.6 `as`, `tone`, `interactive` (one stretched title link, hover and focus-within hard shadow, nested controls `relative z-10`), `padding` sm/md/lg. Replaces the unused `variant` prop.
- s09: `SkeletonText`, `SkeletonRow`, `SkeletonCard` in `components/ui/Skeleton.tsx`; containers `aria-busy="true"` with one visually hidden "Loading {section}"; blocks `aria-hidden`. `components/ui/ErrorState.tsx` renders H2 "This page did not load.", an optional plain line, "Try again" and "Go to Dashboard" (to `/dashboard`); never a stack trace or raw message. Section `error.tsx` files are client components that pass Next 16.2's `unstable_retry` to "Try again".
- After the batch, `animate-pulse` appears only in `components/ui/Skeleton.tsx`.

**Ask First:** any backend change; renaming routes; changing what a page fetches.

**Never:** Campaign page header and its H1 in `ApprovalGateClient.tsx` (s17); onboarding (s35); Create dialog and the inline create cards in empty states (s12); Dashboard content and its "Nothing needs review" list (s16); Content list rows (s26); connection cards (s32); sidebar (s13); new dependencies; `npm run build`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Client navigation | Link from Dashboard to Calendar | Focus on the Calendar H1; title "Content Calendar \| PersonnaPress" | |
| First load | Open `/calendar` directly | Focus not moved | |
| Dialog open | Route re-renders with a Dialog open | Focus stays in the dialog | |
| Empty Blog | No articles | Dashed box, H2 "No articles yet.", body and "New article" from the table | |
| Analytics filter | Filter shows nothing | Inline "No posts match this filter." with "Clear filters" resetting to all | |
| Interactive Card | Keyboard focus on the title link | Whole card shows the hard shadow; one accessible name | Nested buttons still work |
| Section throws | Server render of `/roadmap` fails | ErrorState with "Try again" and "Go to Dashboard", no stack | "Try again" retries the segment |
| Loading | Navigating to `/analytics` | Skeleton shaped like the page, one "Loading Analytics" for screen readers | |

</frozen-after-approval>

## Code Map

All paths under `frontend/`. Server (S) or client (C).

- `app/layout.tsx:26-29` -- root `title: { default, template: "%s | PersonnaPress" }`; keep. Next 16.2.9 (`node_modules/next/dist/docs/01-app/03-api-reference/04-functions/generate-metadata.md:241-345`): templates apply to child segments, `metadata` only in Server Components.
- `components/layout/AppShell.tsx:26-28,73` -- `usePathname` used only to close the drawer; good place to record that a client navigation happened (PageHeader reads it). Next's built-in route announcer already reads `document.title`.
- `components/ui/Dialog.tsx:167-171` -- focus fallback to `document.querySelector("h1")`; works with PageHeader's `tabIndex={-1}` (tests `Dialog.test.tsx:182-184,223`).
- s07 H1s to replace (line, S/C, current text, nearby):
  - `app/(app)/dashboard/page.tsx:17` S "Dashboard", Button "New Campaign" as actions.
  - `app/(app)/campaigns/page.tsx:17` S "Campaigns", same Button.
  - `app/(app)/campaigns/new/page.tsx:367` C "Brain Dump", eyebrow :363, back link :355-361; add `campaigns/new/layout.tsx` with metadata.
  - `app/(app)/campaigns/[id]/page.tsx:99-105` S back link only: text "Back to Content" (header itself is s17).
  - `app/(app)/blog/blog-list.tsx:86` C "Article Manager" (rendered by `articles/page.tsx`, which needs metadata).
  - `app/(app)/blog/[id]/article-editor.tsx:333-339` C has no h1; back "My Blog". Add PageHeader: H1 = saved article title (fallback "Untitled article"), back "Back to Blog"; error state :320-322 already says "Back to Blog". `articles/[id]` needs a title (generateMetadata or client effect).
  - `app/(app)/calendar/page.tsx:15` S "Content Calendar"; `app/(app)/analytics/page.tsx:13` S "Post Performance Analytics" (metadata says "Analytics": make them match the H1).
  - `app/(app)/account/AccountClient.tsx:271` C "Account"; `app/(app)/account/support/page.tsx:19` S "Help & Support".
  - `app/(app)/clients/[id]/page.tsx:61` S client name; `components/clients/CreateClientForm.tsx:72` C "New client" (inside a form; PageHeader above the fields); `components/clients/VoiceSetupPage.tsx:416` C "Brand Voice" with back :409-412.
  - `components/clipping/library/ClipsLibrary.tsx:95` C "Clips" (eyebrow :92); `components/clipping/library/RecordingPage.tsx:144,159,196` C three conditional h1s, back :134-137, title effect :126-129.
  - `components/publishing/PlatformConnectionsClient.tsx:185` C "Platform Connections" (`clients/[id]/connections` needs a title).
  - `components/roadmap/RoadmapListClient.tsx:48` C "Plan My Week", Button "Plan a new week"; `components/roadmap/PlanMyWeekClient.tsx:349-356` C, back "Back to plans"; `components/roadmap/RoadmapReviewClient.tsx:103-121` C local `BackLink` and `PageHeader` functions, h1 already `tabIndex={-1}` (`roadmap`, `roadmap/[id]/review` need titles).
  - `components/clients/ClientsRedirectClient.tsx:48` C error-only h1: PageHeader too.
- s08 empty states (current copy):
  - `components/campaigns/CampaignList.tsx:119-127` solid box "No campaigns yet." Button "New Campaign" (mobile FAB :131-139 stays) -> table row Content, action "Create" linking to `/campaigns/new` until s12.
  - `app/(app)/blog/blog-list.tsx:53-70` local `EmptyState` (rename collision), "No articles yet" -> table row Blog, "New article" to `/campaigns/new?type=blog_full`.
  - `components/clipping/library/ClipsLibrary.tsx:148-154` -> table row Clips, "Open a recording" moves focus to the open-recording control above.
  - `components/calendar/ContentCalendar.tsx:515-519` month -> table row Calendar, "Go to Content" to `/campaigns`; `:421-424` day panel inline.
  - `components/roadmap/RoadmapListClient.tsx:79-86` -> table row Plan My Week, "Plan my week" to `/roadmap/new`.
  - `components/analytics/PostMetricsTable.tsx:176-179` -> inline, "Clear filters" calls `setFilter("all")` (state :131).
  - Inline, keep meaning: `ClipReviewWorkspace.tsx:338-342`, `WeekGrid.tsx:228` "No posts", `DeliveryTokensCard.tsx:148` (raw hex), `RoadmapReviewClient.tsx:369-378` (page variant, "Start a new plan").
  - `app/(app)/dashboard/DashboardEmptyState.tsx` is unused: delete it.
- s08 cards: `components/ui/Card.tsx` (zero callers, `variant`); `components/clients/ClientCard.tsx` (unused today, `article role="button"`, pulse :18) -> interactive Card with a title link to `/clients/{id}`, kept for s31; `components/roadmap/PostCard.tsx:141-152` `role="group"` with up to four inner controls -> non-interactive Card (`as` div, keep `role="group"`, `aria-label`, `data-card-id`).
- s09: `components/ui/Skeleton.tsx` (`Skeleton({className})`, aria-hidden). `animate-pulse` outside it: `blog-list.tsx:14` (local `SkeletonRow`), `article-editor.tsx:310-312`, `approval-panel.tsx:1433-1434`, `ApprovalGateClient.tsx:474`, `clients/loading.tsx:7-8`, `ImagePanel.tsx:119`, `ClientCardSkeleton.tsx:3`, `SidebarSkeleton.tsx:7` (unused: delete), `DeliveryTokensCard.tsx:144`, `GitHubConnect.tsx:241`, `PlatformConnectionCard.tsx:683`; text pulses `TypewriterAnimation.tsx:58,65`, `ClientCard.tsx:18`, `ClientDetail.tsx:423`, `VoiceSetupPage.tsx:286`, `OnboardingFlow.tsx:263` become static text (the typewriter caret uses a new `motion-safe` caret blink keyframe in `app/globals.css`, not `animate-pulse`).
- s09 sections (all under `app/(app)/`, add `loading.tsx` and `error.tsx`): `dashboard`, `campaigns`, `campaigns/[id]`, `articles`, `calendar`, `clients/[id]`, `clients/[id]/clips`, `roadmap`, `analytics`, `account`. Next 16.2.9 (`node_modules/next/dist/docs/.../error.md`, `loading.md`): error files are `'use client'`, props `error` and `unstable_retry`; loading files take no props.
- Tests to update: H1 text `ClipsArea.test.tsx:200,332`, `PlanMyWeekClient.test.tsx:250-251`, `RoadmapReviewClient.test.tsx:296-297`; empty copy `CampaignList.test.tsx:119-143,454-456`, `ContentCalendar.test.tsx:134,152,374`, `ClipReview.test.tsx:384`, `ClipsArea.test.tsx:214,240,254`, `RoadmapListClient.test.tsx:39-47`, `RoadmapReviewClient.test.tsx:199,304`, `WeekGrid.test.tsx:144`; pulses `CampaignList.test.tsx:93`, `PlatformConnectionCard.test.tsx:42-45`; cards `CampaignList.test.tsx:424`, `PostCardUtc.test.tsx`. Guard pattern: `__tests__/components/ui/choice-migration.test.ts` (walk `app`, `components`, `hooks`, `lib`; allow list; strings built from parts).

## Tasks & Acceptance

**Execution:**
- [x] s07: `components/ui/PageHeader.tsx` -- new, kit 4.5 -- one header. Migrate every H1 in the Code Map; add the missing titles (`campaigns/new/layout.tsx`, `articles`, `articles/[id]`, `roadmap`, `roadmap/[id]/review`, `clients/[id]/connections`) and align `analytics`. Tests: `__tests__/components/ui/PageHeader.test.tsx` (props, focus after client navigation only, not with a dialog open); new guard `__tests__/components/ui/page-header-migration.test.ts`: no `<h1` in `app` or `components` outside `components/ui/PageHeader.tsx`, allow list `ApprovalGateClient.tsx` (s17) and `OnboardingFlow.tsx` (s35); update the H1 and back-link tests.
- [x] s08: `components/ui/EmptyState.tsx` -- new, kit 4.3; `components/ui/Card.tsx` -- kit 4.6. Migrate the empty states and cards in the Code Map; delete `DashboardEmptyState.tsx`. Tests: `EmptyState.test.tsx`, `Card.test.tsx` (stretched link, one accessible name, nested control clickable); update the empty-copy and card tests.
- [x] s09: `components/ui/Skeleton.tsx` variants, `components/ui/ErrorState.tsx`, the 20 section files, all pulse replacements in the Code Map; delete `SidebarSkeleton.tsx`. Tests: `Skeleton.test.tsx`, `ErrorState.test.tsx` (retry called, Dashboard link, no error message text), one `loading.tsx` and one `error.tsx` render test; guard `__tests__/components/ui/skeleton-migration.test.ts`: `animate-pulse` only in `components/ui/Skeleton.tsx`, and every listed section has both files; update the pulse tests.

**Acceptance Criteria:**
- Given any app page in the Code Map, when it renders, then it has exactly one h1, rendered by PageHeader (except the Campaign page and onboarding).
- Given client-side navigation to a page, when it completes, then focus is on the H1 and the document title is "{H1} | PersonnaPress".
- Given an empty Blog, when the page loads, then it shows "No articles yet." with the table body and action in a dashed box.
- Given an interactive Card, when focused by keyboard, then it shows the hard shadow and has one accessible name.
- Given a section whose server render throws, when the page loads, then the error screen shows "Try again" and no stack trace.
- Given grep for animate-pulse outside components/ui/Skeleton.tsx, when run, then there are no matches.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 38 (high 0, medium 8, low 30)
- defer: 3 (two primary actions on empty lists, for s12; back-link names against old H1s, for s14 and s15; pre-existing ContentCalendar compiler lint error)
- reject: 6 (Brand Voice tab title without the client name, since the title follows the H1; `?type=blog_full` unread until s12; PostCard hover shadow, kit gives it to clickable cards only; fixed 2.25rem H1 size, kit value; text selection under a stretched card link; "No Campaigns yet." capitalisation, kit table verbatim)
- medium patches: navigation focus lost on loading-to-loaded headers (RecordingPage, RoadmapReviewClient); stale navigation mark; hand-set tab titles overwriting the next route's title; error screen not announced; no-client empty states; wrong-shaped skeletons on child routes; missing catch-all error boundary; long-running work no longer shown as in progress.

## Design Notes

Every implementer loads the `bmad-agent-ux-designer` skill (Sally) and the `frontend-design:frontend-design` skill before writing UI; not `web-uiux-architect`. Kit and this spec win any conflict. Read the Next 16 docs named in the Code Map before writing metadata, `loading.tsx` or `error.tsx` (AGENTS.md).

Implementers run one story each, in order s07, s08, s09, each starting from the previous story's working tree. After each story: `npx tsc --noEmit` and that story's tests. The full suite runs once at the end of the batch.

Focus after navigation, sketch: AppShell marks "navigated" in an effect on pathname change after the first render; PageHeader focuses its H1 in an effect when that mark is set and no `[aria-modal="true"]` is open.

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run __tests__/components __tests__/app` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes (run alone, once per batch).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors; prune suppressions for touched files.
- `cd frontend && grep -rn "animate-pulse" app components --include=*.tsx` -- expected: only `components/ui/Skeleton.tsx`.

## Suggested Review Order

**Page header and focus (s07)**

- Entry point: one PageHeader with H1, back link, actions and meta; it takes focus after a client navigation.
  [`PageHeader.tsx:47`](../../../../frontend/components/ui/PageHeader.tsx#L47)

- Navigation mark with a 10 s lifetime, matched to the pathname so a stale mark never steals focus.
  [`navigation-focus.ts:24`](../../../../frontend/lib/navigation-focus.ts#L24)

- Focus is taken only when no modal is open, including ancestors hidden by a dialog.
  [`Dialog.tsx:185`](../../../../frontend/components/ui/Dialog.tsx#L185)

- AppShell marks the navigation when the pathname changes.
  [`AppShell.tsx:9`](../../../../frontend/components/layout/AppShell.tsx#L9)

- Tab titles: the root template plus a hook for client pages, so a page never overwrites the next route's title.
  [`useDocumentTitle.ts:12`](../../../../frontend/hooks/useDocumentTitle.ts#L12)


**Empty states and cards (s08)**

- EmptyState with one primary action and an optional secondary.
  [`EmptyState.tsx:48`](../../../../frontend/components/ui/EmptyState.tsx#L48)

- "No client selected." empty state on the lists that need a client.
  [`CampaignList.tsx:115`](../../../../frontend/components/campaigns/CampaignList.tsx#L115)

- CardLink stretches one link over the card; only clickable cards lift on hover.
  [`Card.tsx:88`](../../../../frontend/components/ui/Card.tsx#L88)


**Loading and errors (s09)**

- SectionError: announced, focuses its H2, offers retry and a way out.
  [`ErrorState.tsx:119`](../../../../frontend/components/ui/ErrorState.tsx#L119)

- Catch-all error boundary for routes without their own.
  [`error.tsx:6`](../../../../frontend/app/(app)/error.tsx#L6)

- Skeleton variants shaped like the page they stand in for; the only animate-pulse in the app.
  [`Skeleton.tsx:83`](../../../../frontend/components/ui/Skeleton.tsx#L83)

- Page-shaped loading screen per section.
  [`loading.tsx:3`](../../../../frontend/app/(app)/campaigns/loading.tsx#L3)

- Long-running work keeps a status spinner instead of a skeleton.
  [`approval-panel.tsx:1135`](../../../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L1135)
