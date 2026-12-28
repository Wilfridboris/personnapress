---
title: 'Write, publish and schedule an article directly in Blog (screens)'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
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
- [ ] `lib/api.ts`, `lib/types.ts`, `lib/status.ts` -- the new calls, fields and scheduled state
- [ ] Blog list, new-article choice, create dialog -- as above
- [ ] article editor -- one publishing card in the side panel that replaces the bare switch: state in words, the main action, visibility for published ones, delete
- [ ] Calendar, Dashboard, Campaign page and Content list -- as above
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given no Campaign at all, when I click New article, write and schedule, then it is on the Calendar at that time and I never see the Campaign form.
- Given a screen reader, when I schedule, then the new state is announced once.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npm run lint && npx vitest run` -- expected: all pass
- `npm run build` -- expected: success
