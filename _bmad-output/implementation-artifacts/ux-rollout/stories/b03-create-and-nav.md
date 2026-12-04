---
title: 'Batch 3: create and nav (s12, s13)'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: '8689c3d2576eb82bd4f9a8b93e5915a502b5e733'
baseline_commit: '8689c3d2576eb82bd4f9a8b93e5915a502b5e733'
review_loop_iteration: 0
stories: ['34-12', '34-13']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['oversized: batch of two stories, built one implementer per story in the order below']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** There is no single way to start new work: Dashboard and Content show a header "New Campaign" plus an empty-state "Create" plus a mobile FAB, Blog has no "New article" button outside its empty state, and limits only surface as errors after submitting. The sidebar, collapsed sidebar and mobile drawer hard-code different items ("Clients", "My Blog", "Connections", no Content), the collapsed tooltips show on hover only, and the client switcher has no arrow keys and a sheet that ties with toasts on z-index.

**Approach:** **s12** builds a Create dialog and the same choice cards inline on the empty Dashboard and Content lists, with every limit state shown before the user starts; Blog gets "New article"; the notes page reads `?type`. **s13** rebuilds the sidebar, collapsed sidebar and drawer from `nav-items.ts`, adds the Create buttons that open the dialog, and turns the client switcher into an arrow-key menu with a kit `Dialog` sheet on mobile.

## Boundaries & Constraints

**Always:**
- Kit sections 3, 4.4, 4.6, 4.7, 4.12, 5.1, 5.2 and 5.4 are the design of record (order, icons, copy, sizes). Tokens only in touched markup, the global focus outline, 44px targets, motion behind `motion-safe`. Copy: sentence case, no em-dash, double-dash, exclamation marks or emoji; never "draft" for articles. lucide-react icons only.
- s12 choices (no "Post my media", that is s29): "Write from my notes" (PenLine) to `/campaigns/new`; "Make clips from a recording" (Scissors) to `/clients/{id}/clips?open=1`, which focuses the existing open-recording control (focus only, never a programmatic file-picker click) and then drops the param; "Plan my week" (CalendarRange) to `/roadmap/new`. Descriptions from kit 5.2. Each card is a link with its title as accessible name and description plus any reason linked by `aria-describedby`; a disabled card is `aria-disabled`, focusable, does not navigate.
- s12 dialog: kit `Dialog` size md, title "Create", graphite line "For {active client name}"; choosing a card closes it and navigates; focus returns to the opener on close. Opened from one place in state (a store flag), mounted once in `AppShell`.
- s12 states, from `useSubscription()` and the client store: no client -> only "Create a Client first. Everything you make belongs to one." and "New client"; `trial_expired` or `canceled` -> all cards disabled, `InlineAlert` act "Your trial has ended. Your work is still here; subscribe to create more." (`canceled`: "Your subscription has ended. ...") with "See plans"; `past_due` -> all cards disabled, "Your last payment did not go through. Your work is still here; update your payment to create more." with "See plans"; `campaigns_used >= plan_limits.campaigns` -> "Write from my notes" disabled with "You have used {n} of {n} Campaigns this month. Resets on {billing_cycle_end as '1 Jan'}."; `roadmaps_used >= plan_limits.roadmaps` -> "Plan my week" disabled with "You have used all week plans for this month."; usage line "{used} of {limit} Campaigns used this month." when the limit is below 999,999. Loading or failed subscription: cards enabled, no line. "See plans" goes to `CHOOSE_PLAN_HREF`.
- s12 one primary action per place: Dashboard and Content headers lose "New Campaign" and the mobile FAB goes (the sidebar and top-bar Create replace them); the empty list shows the EmptyState title and body with the inline cards instead of its action. Blog header gets primary "New article" (Plus) to `/campaigns/new?type=blog_full`, hidden while the empty state shows its own. Plan My Week hides its header "Plan a new week" while the list is empty. The notes page limit box becomes an `InlineAlert` act with "See plans".
- s13 order: Create; Dashboard (LayoutDashboard), Content `/campaigns` (Files), Calendar (CalendarDays), Clips (Scissors), Blog `/articles` (BookOpen), Plan My Week (CalendarRange), Analytics (BarChart3); group label = active client name, Client `/clients/{id}` (Building2); footer Help (CircleHelp), Account (UserRound). No client: Clips and the client group are hidden. `aria-current="page"` plus highlighter fill and 2px ink left border from tokens; Client is current on `/clients/{id}/*` except Clips; Content on `/campaigns/*`.
- s13 collapsed (768 to 1023px): icon links with `aria-label`, kit `Tooltip` on hover and focus, Esc hides, no second announcement of the same text; Create is a 44px square ink icon button with the same tooltip. Mobile: drawer lists the same items in the same order with sans labels; the top bar gets a 44px Create icon button (`Plus`, `aria-label="Create"`) beside the hamburger; Create from the drawer closes the drawer first.
- s13 switcher: `role="menu"`; clients as `menuitemradio` with `aria-checked`, then "New client" (`/clients/new`) or, at the client limit, "{n} of {limit} clients. See plans"; Up, Down, Home, End move focus and wrap; Enter and Space choose; Esc closes and returns focus to the trigger. Below 768px the menu sits in a kit `Dialog` sheet that keeps `data-client-sheet` (the drawer trap steps aside) and is not covered by toasts.

**Ask First:** any backend change; renaming routes; changing what a page fetches beyond reading `useSubscription()`.

**Never:** "Post my media" card and route (s29); "All clients" and the `/clients` list (s31, which builds the page; `/clients` still redirects today); Client page tabs (s31); Dashboard content (s16); Campaign page (s17); onboarding (s35); trial banner placement; new dependencies; `npm run build`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Create, normal | Active client, within limits | Dialog "Create", "For Acme", three card links, usage line | |
| Trial ended | `trial_expired` | Cards `aria-disabled` and focusable, InlineAlert "See plans" | Click does nothing |
| Campaign limit | 10 of 10 used | Notes card disabled with reason and reset date; others enabled | No reset date if the field is missing |
| No client | No clients | Message and "New client" only | |
| Clips choice | Card chosen | Clips page, open-recording control focused, `?open` removed | Unsupported browser: page's own gate |
| Blog | "New article" | Notes page with "Article and posts" selected | Unknown `type` falls back to the default |
| Collapsed nav | Tab onto an icon | Tooltip with its label; Esc hides it | |
| Switcher | Arrow keys | Focus moves through clients and "New client", wraps | Esc returns focus to the trigger |

</frozen-after-approval>

## Code Map

All paths under `frontend/`.

- Kit: `components/ui/Dialog.tsx:12-36` (`isOpen,onClose,title,descriptionId,triggerRef,size,variant "sheet"`, overlay z-50, focus returns to the opener :248-251); `Card.tsx:78-88` `CardLink {href,children,className}` (add a disabled form: focusable, `aria-disabled`, no href, plus `aria-describedby`); `Tooltip.tsx:50-72` (Esc handled; add an option so the nav does not get a duplicate `aria-describedby`); `InlineAlert`, `Button` (`href`, `iconOnly` + `aria-label`, `fullWidth`), `EmptyState` (no children slot: render the cards after it, or add one). Toasts `Toast.tsx:32` z-[70] with `hooks/useStickyFooter.ts`.
- Data: `hooks/useSubscription.ts` (`useSubscription`, key `["subscription"]`); `lib/types.ts:674-742` (`plan_limits`, `*_used`, `status`, `billing_cycle_end`); unlimited is 999,999 (`AccountClient.tsx:22`); `lib/status.ts:270-276` statuses; `lib/plans/links.ts:7` `CHOOSE_PLAN_HREF`; `useClientStore` (`activeClientId`, clients, plan info; loaded in `AppShell.tsx:52-75`). Reuse pattern: `PlanMyWeekClient.tsx:258-260,350-357`.
- s12 files: new `components/create/CreateDialog.tsx`, `components/create/CreateChoices.tsx` (shared by the dialog and the inline list), store flag in `lib/stores/useUIStore.ts`; `components/layout/AppShell.tsx` mounts the dialog; `app/(app)/dashboard/page.tsx:16-27` and `app/(app)/campaigns/page.tsx:16-27` drop the header Button; `components/campaigns/CampaignList.tsx:122-128` empty state, `:129-140` FAB and its comment removed; `app/(app)/dashboard/NudgeCard.tsx` is unused: delete it; `app/(app)/blog/blog-list.tsx:62,71-76`; `components/roadmap/RoadmapListClient.tsx` header action; `app/(app)/campaigns/new/page.tsx:106` (init from `useSearchParams().get("type")`; check Next 16 docs `use-search-params.md` for the Suspense rule, `campaigns/new/loading.tsx` exists) and `:446-456` red box; `components/clipping/library/ClipsLibrary.tsx:96-116,128-145` (reuse the focus part of `openRecordingFromEmptyState` for `?open=1`).
- s13 files: `components/layout/nav-items.ts` (today `NAV_ITEMS` :10-16 Dashboard, Clients, Plan My Week, Calendar, Analytics; `ACCOUNT_NAV_ITEM` :18; keep `MOBILE_NAV_*` :25-26, `OPEN_CLIENT_SHEET_SELECTOR` :29, `clientSectionHrefs` :35); `sidebar.tsx:10-56` (calendar split, hand-added My Blog :29, Connections :36, Clips :43); `NavItem.tsx:20-61` (`isNavActive`, raw hex active style, hover-only tooltip span); `MobileDrawer.tsx:30-33,148-216` (duplicate list, "Workspace" and "Account" headings, own trap :91); `MobileTopBar.tsx:15-33`; `ClientSwitcher.tsx` (listbox :171-191, Esc only :290-294, sheet portal z-[60]/z-[70] :251-264, limit row :212-237, `getTargetPath` :19-38 keep).
- Tests to update: `__tests__/components/layout/MobileNav.test.tsx`, `ClientSwitcher.test.tsx`, `ClipsNav.test.tsx`; `__tests__/components/campaigns/CampaignList.test.tsx:122-141,411,460`; `__tests__/app/blog/BlogList.test.tsx:50-61`; `__tests__/app/campaigns/NewCampaignPage.test.tsx:9-11` (mock lacks `useSearchParams`); `__tests__/components/roadmap/RoadmapListClient.test.tsx`; guards `__tests__/components/ui/dialog-migration.test.ts:9-13` (drop ClientSwitcher from the allow list), `button-migration.test.ts:6-13`, `page-header-migration.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] s12: `components/create/CreateChoices.tsx`, `CreateDialog.tsx`, the store flag and `AppShell` mount; `CardLink` disabled form; the Dashboard, Content, Blog, Plan My Week, notes page and Clips changes in the Code Map. Until s13 lands, nothing opens the dialog except tests. Tests: `__tests__/components/create/CreateDialog.test.tsx` (three card links with descriptions, each state in the matrix, focus return, card click closes and navigates), `CreateChoices` inline render in the CampaignList test, notes page `?type`, Clips `?open=1` focus, Blog header action; update the tests listed.
- [x] s13: `nav-items.ts` as the one source; `sidebar.tsx`, `NavItem.tsx`, `MobileDrawer.tsx`, `MobileTopBar.tsx` built from it with the Create buttons; `ClientSwitcher.tsx` menu and Dialog sheet. Tests: sidebar order and no "My Blog", "Connections" or "Clients"; collapsed tooltip on focus and Esc; top-bar Create opens the dialog; drawer Create closes the drawer then opens it; switcher arrow keys, Home, End, wrap, Esc focus return, limit row; Client and Clips `aria-current` on `/clients/{id}/clips` vs `/clients/{id}/voice`; update the tests listed.

**Acceptance Criteria:**
- Given an active client within limits, when the Create dialog opens, then it lists the three choices as focusable card links with descriptions linked by `aria-describedby`.
- Given the trial has ended, when the dialog opens, then every card is `aria-disabled` and focusable and an InlineAlert offers "See plans".
- Given the Blog page, when "New article" is clicked, then the notes page opens with "Article and posts" selected.
- Given an empty Content list, when it renders, then it shows the inline choices and no other primary action.
- Given desktop, when the sidebar renders, then it shows the kit section 3 order and no "My Blog" or "Connections" entry.
- Given the collapsed sidebar, when an icon is focused by keyboard, then its label tooltip shows and Esc hides it.
- Given the client switcher open, when arrow keys are pressed, then focus moves through the clients and "New client".

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 20 (high 0, medium 6, low 14)
- defer: 2 (past-due alert asks to update payment while its only action is "See plans"; Create clips card does not reflect the clip allowance)
- reject: 12 (no "All clients" path, s31 by spec; disabled card overlay, Card is always positioned; disabled card focus, the card draws the outline; other subscription statuses, the backend has only five; en-GB reset date, kit copy; no week plan usage line, spec; "media" in the empty copy, kit verbatim until s29; notes page limit pre-check, spec Ask First; nav names against old H1s, s14 and s15; switcher type-ahead, not in spec; Connections nav entry, it is the Client page's Connections tab; sheet padding offset)
- medium patches: filtered or paged empty Content list showing the create choices; focus race between Dialog return, PageHeader H1 and the Clips open control; Clips `?open=1` effect that can stop for good; "Create a Client first" before the client store loads; collapsed sidebar that cannot scroll; Tab leaving focus on body in the switcher.

## Design Notes

Every implementer loads the `bmad-agent-ux-designer` skill (Sally) and the `frontend-design:frontend-design` skill before writing UI; not `web-uiux-architect`. Kit and this spec win any conflict. Read the Next 16 docs for `useSearchParams` before touching the notes page (AGENTS.md).

Implementers run one story each, s12 then s13, s13 starting from s12's working tree. After each story: `npx tsc --noEmit` and that story's tests. The full suite runs once at the end of the batch.

The deferred items this batch closes: two primary actions on empty lists (b02) and the client sheet under toasts (b01).

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run __tests__/components __tests__/app` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes (run alone, once per batch).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors; prune suppressions for touched files.
- `cd frontend && grep -rn "My Blog\|New Campaign" app components --include=*.tsx` -- expected: no matches.

## Suggested Review Order

**Create choices and their states (s12)**

- Entry point: one choice list shared by the dialog and the empty lists.
  [`CreateChoices.tsx:90`](../../../../frontend/components/create/CreateChoices.tsx#L90)

- Blocked statuses map to one alert; every card disabled but focusable.
  [`CreateChoices.tsx:45`](../../../../frontend/components/create/CreateChoices.tsx#L45)

- Campaign limit reason, reset date only when it is in the future.
  [`CreateChoices.tsx:58`](../../../../frontend/components/create/CreateChoices.tsx#L58)

- Disabled CardLink: focusable, aria-disabled, no href.
  [`Card.tsx:86`](../../../../frontend/components/ui/Card.tsx#L86)

- Unlimited sentinel shared with Account.
  [`limits.ts:5`](../../../../frontend/lib/plans/limits.ts#L5)


**Create dialog and focus (s12)**

- Dialog driven by a store flag, mounted once in the shell.
  [`CreateDialog.tsx:16`](../../../../frontend/components/create/CreateDialog.tsx#L16)

- A chosen card closes without returning focus; Esc still returns it.
  [`CreateDialog.tsx:54`](../../../../frontend/components/create/CreateDialog.tsx#L54)

- New Dialog option to skip focus return on a navigating close.
  [`Dialog.tsx:40`](../../../../frontend/components/ui/Dialog.tsx#L40)

- Clips takes the navigation mark so the open control wins over the H1.
  [`ClipsLibrary.tsx:169`](../../../../frontend/components/clipping/library/ClipsLibrary.tsx#L169)

- Shell mount point.
  [`AppShell.tsx:86`](../../../../frontend/components/layout/AppShell.tsx#L86)


**One primary action per place (s12)**

- Create choices only on a truly empty list; filters get their own line.
  [`CampaignList.tsx:135`](../../../../frontend/components/campaigns/CampaignList.tsx#L135)

- Blog header "New article" only when the list has items.
  [`blog-list.tsx:76`](../../../../frontend/app/(app)/blog/blog-list.tsx#L76)

- Notes page follows `?type`, also when it changes while open.
  [`page.tsx:116`](../../../../frontend/app/(app)/campaigns/new/page.tsx#L116)


**Navigation from one source (s13)**

- Kit section 3 order, client group only with an active client.
  [`nav-items.ts:64`](../../../../frontend/components/layout/nav-items.ts#L64)

- Shared lists for the sidebar and the drawer.
  [`NavSections.tsx:46`](../../../../frontend/components/layout/NavSections.tsx#L46)

- Collapsed tooltip on hover and focus, fixed so the list still scrolls.
  [`Tooltip.tsx:37`](../../../../frontend/components/ui/Tooltip.tsx#L37)

- Drawer Create closes the drawer first so focus returns to the hamburger.
  [`CreateButton.tsx:46`](../../../../frontend/components/layout/CreateButton.tsx#L46)

- 44px Create icon beside the hamburger.
  [`MobileTopBar.tsx:34`](../../../../frontend/components/layout/MobileTopBar.tsx#L34)


**Client switcher menu (s13)**

- Arrow, Home and End keys over clients and "New client", wrapping.
  [`ClientSwitcher.tsx:177`](../../../../frontend/components/layout/ClientSwitcher.tsx#L177)

- Tab closes the menu and moves on from the trigger, never to body.
  [`ClientSwitcher.tsx:196`](../../../../frontend/components/layout/ClientSwitcher.tsx#L196)

- Mobile sheet on the kit Dialog, above toasts.
  [`ClientSwitcher.tsx:333`](../../../../frontend/components/layout/ClientSwitcher.tsx#L333)
