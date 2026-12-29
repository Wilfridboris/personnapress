---
title: 'Write, publish and schedule an article directly in Blog (screens)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'f408d6bfc45c58b5fe7fb4593564178461d00d09'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-1a-articles-own-schedule.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** "New article" opens the Campaign form, and an article in Blog can only be shown or hidden. There is no direct way to write, publish or schedule one.

**Approach:** "New article" offers "Write it myself" (title, then the article editor) and "Write with AI" (today's Campaign form). The editor gets Publish now, Schedule, Change time and Unschedule. Scheduled articles show in the Blog list, on the Calendar and on the Dashboard.

## Boundaries & Constraints

**Always:** Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills first; the existing kit is the design of record. Reuse `SchedulePicker`, `StatusBadge`, `PageHeader`, `InlineAlert`, `ConfirmModal`. Autosave is flushed before publishing or scheduling. API calls live in client components with TanStack Query. Keyboard, focus, 44 px targets, 375 px width. Icons from lucide-react.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** The word "draft". Em-dashes, double dashes or emojis in copy. No promise of WordPress, Webflow or GitHub for direct articles. No change to the public marketing blog.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Write it myself | A title | Article made, editor opens | Empty title: field error; API error: message, title kept |
| Publish now | Title and text | "Published." and the switch shows visible | No text: the button gives the reason |
| Schedule | Future time | "Scheduled for ..." with Change time and Unschedule | Past time: picker message |
| Edit while scheduled | Typing | Saved as usual; the latest text goes out, and the page says so | N/A |
| Time passes with the page open | Scheduled | Shows published within a minute or so | N/A |
| Article of a Campaign that needs review | Scheduled, held | Says it will not go out until the Campaign is approved, with a link | N/A |
| Delete | Direct, never published | Asks first, then back to Blog | N/A |
| Plan ended | Publish or Schedule | The existing upgrade prompt | N/A |
| Blog list | Scheduled article | "Scheduled" badge and "Goes out 5 Jan 2027, 09:00" | N/A |
| Calendar | Direct or Campaign article, scheduled or published | One Blog entry each, linking to the article, never two for one article | Article load failure keeps the Campaign entries and says so |
| Campaign page | Blog scheduled, alone or with posts | Scheduled bar names Blog and its time; Change time and Unschedule work | N/A |

</frozen-after-approval>

## Code Map

- `frontend/app/(app)/blog/blog-list.tsx` -- `NEW_ARTICLE_HREF` 31, row 34-75, client 79, header button 147-157, empty state text; `articleList.ts` `articleDateLine`
- `frontend/app/(app)/blog/[id]/article-editor.tsx` -- rendered by `app/(app)/articles/[id]/page.tsx`; works without a Campaign; switch 704-733 (patches status with no flush); autosave `tracker.flushAll()`; `relativeDate` 34 reads naive UTC as local time (bug: use `asUtcDate`)
- `frontend/components/create/CreateChoices.tsx:16,135-170` -- add "Write an article" without the Campaign limit reason
- `frontend/lib/api.ts:613-642` `articlesApi`; `lib/types.ts:874,1142-1182`; `useClientStore` gives `activeClientId`
- `frontend/lib/status.ts:21-31,55,112-115,175` -- article domain, `formatScheduledDetail`
- `frontend/components/campaigns/SchedulePicker.tsx:51-68` -- local value; send `new Date(v).toISOString()`
- `frontend/hooks/useCalendarCampaigns.ts`, `lib/calendarEntries.ts:14-26,98-115`, `components/calendar/ContentCalendar.tsx:99,134` -- entries need an optional Campaign and an address; Campaign Blog entry only when that Campaign has no loaded article
- `frontend/components/dashboard/DashboardSummary.tsx:122-155` -- `ScheduledRow` takes link, title and key from `item.campaign`
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx:264-369,537-600`, `approval-panel.tsx:857-897,1340-1414`, `lib/status.ts:189-226`, `lib/contentList.ts:103,142-154` -- read the article's time beside the social time
- Tests that change: `__tests__/app/blog/BlogList.test.tsx:298`, `ArticleEditor.test.tsx`, `components/create/CreateDialog.test.tsx:119,363`, `components/calendar/ContentCalendar.test.tsx`, `lib/calendarEntries.test.ts:107-120`, `components/dashboard/DashboardSummary.test.tsx`, `app/campaigns/ApprovalPanel.test.tsx`; `lib/status-migration.test.ts:42` fails on the word "Draft"

## Tasks & Acceptance

**Execution:**
- [x] `lib/api.ts`, `lib/types.ts`, `lib/status.ts` -- the new calls, fields and scheduled state
- [x] Blog list, new-article choice, create dialog -- as above
- [x] article editor -- one publishing card in the side panel that replaces the bare switch: state in words, the main action, visibility for published ones, delete
- [x] Calendar, Dashboard, Campaign page and Content list -- as above
- [x] tests -- every matrix row

**Acceptance Criteria:**
- Given no Campaign at all, when I click New article, write and schedule, then it is on the Calendar at that time and I never see the Campaign form.
- Given a screen reader, when I schedule, then the new state is announced once.

## Spec Change Log

## Design Notes

- **One page for both ways to write** (`/articles/new`): the title field is on it, so writing yourself is one step. "Write with AI" has its own button, "Start from notes" (the Campaign form with "Article and posts" chosen).
- **Publishing card**: the state is one sentence in the card, in one live region, so it is announced once. No toast for publishing or scheduling. Focus moves to the card heading after an action, because the pressed button may be gone.
- "Publish now" is the main button for an article with no time set, and again for one that is late (see below). While its time is ahead, nothing in the card is a main button.
- One action at a time: while one runs, the picker, Delete and the other buttons are disabled and look it. Focus moves to the card heading only when it is still in the card or on the page itself.
- An article with an image and no words counts as content. An emptied one cannot be published, scheduled or shown again; hiding it stays possible. When a scheduled article is emptied, the card says that the last saved text goes out.
- The visibility switch shows only for articles that were published at least once. One taken down can be shown again with the switch, or scheduled. Delete is offered only for an article without a Campaign that was never published.
- **Its Campaign**: the article answers carry `campaign_status`, so the card, the Blog list and the Calendar share one rule (`articleGate` in `lib/articleSchedule.ts`) and no second request is needed. Needs review: no Publish now for an article that was never public, Schedule stays, and a set time is held. Rejected: neither, with the reason. Status missing: the card claims nothing, says that the review could not be checked, and offers to try again.
- **Late**: more than ten minutes after its time the card says that it has not gone out yet and that we keep trying, with Publish now as the main button. Lists and the Campaign page say "Was due".
- **A lost time**: `unscheduled_reason` gives one sentence on the article and on the Campaign page; nothing when somebody unscheduled it by hand.
- **Editing in two places**: the form remembers the version it was filled from, and autosave compares with that version. Every save of the text also sends that version (`base_text_version`); a different stored text is refused by the server (409 `ARTICLE_CHANGED_ELSEWHERE`), and then the page reads the article again. What was not touched here is taken over. A change that goes together with the other text (my title, their text) is saved on top of it without a question. When the same field changed in both places, nothing is saved until the person chooses: "Keep my text" saves on top of the new version, "Load the other text" takes it over. The alert names the fields when it is about more than the article text. An answer without `text_version` is accepted, and saves then go without the check.
- **Its own saves are never a conflict**: the new version is taken from every answer (save, slug, image, publish, schedule, hide), but only when the text in that answer is the text on screen; otherwise the article is read again.
- **Coming back to the page**: every article is read again when the window gets the focus back, not only a scheduled one. A 404 is not tried again, so "This article was not found." shows at once.
- **The editor's first render**: the new article is in the cache when its page opens. React can hold that first page back for a moment, and TipTap ends an editor that is not mounted within a tick. `BlogEditor` therefore checks before every use that the editor is alive; a text that comes too early waits for the next editor.
- **Page left open**: the article is read again just after its time (at most 5 minutes apart before that, every 15 s once due, every minute when more than 10 minutes late). A failed later read keeps the editor on screen.
- **Phones**: the card sits under the text, so the header has a "Publishing options" button that goes to it.
- **Campaign page, Change time (decision A)**: the Blog moves with the posts only when both had the same time. With different times only the posts move; the page says that the Blog keeps its time and links to the article. Unschedule takes both times away, and its label says so. While the Campaign needs review only Unschedule is offered.
- **Campaign page, only the Blog scheduled (decision B)**: the posts keep their normal publish and schedule controls. An extra line gives the Blog's time, and the Blog chip cannot be chosen ("Already scheduled"). The header actions name the Blog: "Change Blog time", "Unschedule Blog".
- **Campaign page, the Blog already live**: its chip reads "Already published" and cannot be chosen, so scheduling the posts afterwards never sends the Blog again.
- **Campaign page, the Blog unticked**: the publish and schedule requests say so (`with_blog: false`) and the bar says "The Blog is not ticked, so the article stays hidden." The GitHub panel says when a direct commit also puts the article live in the Blog.
- **Touch targets**: the search field is 44 px high on a phone. In lists of cards the whole card opens through its title link. The Dashboard rows are not cards, so their title links are 44 px high there, without moving anything.
- **Times (decision C)**: every screen of this feature uses one formatter, `formatDateTime` in `lib/status.ts`: "Tue 5 Jan 2027, 9:00 AM". This replaces "Goes out 5 Jan 2027, 09:00" in the table above. The publishing card also names the time zone. The Calendar cells keep the bare time, because the day is their place in the grid.
- **Approving late (decision D)** does not publish: the server takes the time away (`time_passed`). The card, the Campaign page and "Waiting for review" say that a new time is needed.
- **The switch (decision E)** reads "Visible to readers", not "Visible in Blog API".
- **Calendar**: an article that loaded replaces its Campaign's Blog entry. If articles do not load, the Campaign's own entry stays and an alert says some may be missing; the rest of the Calendar does not wait for them. A hidden article is never shown as published.
- **Dashboard**: with no Campaign but a scheduled article, "Going out next" shows above the empty state.

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npm run lint && npx vitest run` -- expected: all pass
- `npm run build` -- expected: success

## Suggested Review Order

**Screens**

- Write an article without a Campaign
  [`page.tsx:11`](../../frontend/app/%28app%29/articles/new/page.tsx#L11)

- Publish, schedule and unschedule in the editor
  [`publishing-card.tsx:27`](../../frontend/app/%28app%29/blog/%5Bid%5D/publishing-card.tsx#L27)

- What a time means on every page
  [`articleSchedule.ts:33`](../../frontend/lib/articleSchedule.ts#L33)
