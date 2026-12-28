---
title: 'A separate time per platform in a Campaign (screens)'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-6a-separate-times-backend.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** The Schedule panel of a Campaign has one time field for every platform.

**Approach:** The panel keeps one time as the default and offers "Different times". That shows one row per selected destination, the Blog included, each with its own time.

## Boundaries & Constraints

**Always:** One time stays the fastest path, with no extra click. Times are shown and typed in the browser's timezone, with the timezone named once. Existing kit components, lucide icons, keyboard and phone layouts as in the current panel. After any change the page shows server data, not a guess.

**Ask First:** nothing.

**Never:** No best-time suggestions, no drag and drop. No em-dashes, double dashes or emojis in copy. No API call in a server component.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Default | Schedule opened | One time field, as today | N/A |
| Different times | Switch turned on | A row per selected destination, filled with the time already typed | Button off until every row has a future time; the row says why |
| Selection changes | A chip is turned off or on | Its row goes or comes back with its time | N/A |
| Scheduled Campaign | Several runs | Each time with its platforms, in order; those already posted show Published with a link | N/A |
| Change time | Several runs waiting | The same rows, filled with the current times | A 409 or 422 message shows next to its row when it names a platform |
| Unschedule | Some already posted | Asks once, and says which posts already went out | N/A |
| Early failure | Others wait | The failed post has Try again; the rest stays scheduled | N/A |
| Blog included | Blog has its own time | Saved on the article; a failure there leaves the posts scheduled and says so | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/campaigns/SchedulePicker.tsx` -- one field, confirm and cancel; used twice
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` -- `handleConfirmSchedule` near 857, picker near 1293, scheduled summary near 1340-1395, retry controls
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- header Change time and Unschedule 266-310 and 532-600
- `frontend/lib/api.ts` 203-229 (`schedule`, `reschedule`), `frontend/lib/types.ts` 651-671 and 873-880
- `frontend/lib/calendarEntries.ts` -- already uses each post's own time
- `frontend/components/dashboard/DashboardSummary.tsx` -- Going out next rows; keys must allow one Campaign twice
- `frontend/lib/status.ts`, `frontend/lib/contentList.ts` 95-150 -- Scheduled badge and time

## Tasks & Acceptance

**Execution:**
- [ ] Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills first; the existing kit is the design of record
- [ ] `SchedulePicker.tsx` -- the switch and the rows, one component for both places
- [ ] the two Campaign page files -- send `runs`, show the runs, retry while others wait
- [ ] `lib/api.ts`, `lib/types.ts`, Dashboard, Content list -- as in the matrix
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given three platforms, when I choose Different times, set three times and confirm, then the page lists the three times and the Calendar shows each post on its own time.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass
