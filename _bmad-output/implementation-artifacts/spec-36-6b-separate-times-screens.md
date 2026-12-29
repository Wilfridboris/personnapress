---
title: 'A separate time per platform in a Campaign (screens)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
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
| Different times | Switch turned on | A row per selected destination, filled with the time already typed | Button off until every row has a future time; the row says why, and the line under the button names the post |
| Selection changes | A chip is turned off or on | Its row goes or comes back with its time | N/A |
| Scheduled Campaign | Several runs | Each time with its platforms, in order; those already posted show Published with a link | N/A |
| Change time | Several runs waiting | The same rows, filled with the current times | A 409 or 422 message shows next to its row when it names a platform |
| Nothing changed | Save pressed with the times as they were | The panel closes and says "Nothing to save." | N/A |
| A post goes out while the panel is open | Scheduled, publishing, scheduled again | The panel and everything typed stay. The post turns into a "Publishing" chip without a row | A save refused for that post says "Nothing is saved yet"; the next save sends the rest |
| Changed elsewhere | The times on the server differ from those the panel was opened with | Nothing is sent, what was typed stays, the new times are shown, and only the posts that differ are named. One field with nothing typed turns into separate times | The next save is the person's own choice |
| Nothing waits any more | The save finds that the last post is going out, or that everything was unscheduled in another tab | The panel closes, says which of the two it was, and that nothing is saved | N/A |
| Only the Blog is left | All posts went out while the panel was open | The panel closes and no other form opens. It says that what was typed is not saved, and names "Change Blog time" | N/A |
| Blog live meanwhile | The Blog went live between the last look and the save | No Blog time is sent. If the Blog was changed, the page says that it is live already | A 409 `ALREADY_PUBLISHED` reads the same |
| Blog goes with a post being sent | The open publish has `with_blog` | The Blog chip is locked: "May go live with the post being sent now" | N/A |
| Accounts not loaded | The list of accounts is loading or failed | The panel cannot be saved and says why | N/A |
| WordPress.com | The site is connected through WordPress.com | Every request and comparison uses `wordpress-com`; the screen says WordPress.com | N/A |
| Blog without its own time | `with_blog` true, false or unknown | True: it stands on the line of the first post. False: "No time yet". Unknown: the page claims nothing | `with_blog` is sent only when the person chose it, or the Blog has or had its own time |
| Unschedule | Some already posted, or one is being sent | Asks once, and says which posts stay published and which lose their times | N/A |
| A post goes out before or while Unschedule asks | The page or the question is older than the server | The Campaign is read when Unschedule is pressed, and every two seconds while the question is open; its words follow. When nothing waits any more, nothing is sent and the page says "Too late to unschedule." with the reason | When the read fails, it asks with what the page knows |
| Times opened on a phone | The panel is taller than the bar, in any status, or Different times is turned on or off | The first time field stands above the pinned buttons, without a scroll when it is there already | N/A |
| The other WordPress by now | No answer from WordPress.com, and a WordPress site of its own is connected, or the other way round | Post again anyway names the site it goes to, and asks once before it posts there. With neither connected, no text names that button | N/A |
| Never sent | Late for its approval, or its account was not connected | No attempt count. At the limit only "No retries are left for this publish." | N/A |
| Publish to GitHub | Any status but Approved | Not shown: the server takes it only from an approved Campaign | N/A |
| Early failure | Others wait | The failed post has Try again; the rest stays scheduled; the Calendar lists it under "Needs your attention" | N/A |
| Blog included | Blog has its own time | Saved on the article; a failure there leaves the posts scheduled and says so; if the Blog lost its time, that is said too | N/A |
| Schedule the rest again | Published, Partly published or Failed, and something is not out | The normal schedule panel with "Different times". Posts that are out show "Already published"; posts that may be live are not offered | A refusal reads as in the first schedule |
| Approved too late | `dropped_platforms` in the answer | "Approved. LinkedIn Post did not go out: its time had passed. Post it now, or choose a new time." The post reads Failed, with its Retry | N/A |
| A time passes on an open page | Held for review, or the panel is open | What the page says changes at that moment, without a reload | N/A |
| The Blog's own time has just come | It is not live yet, and nobody touched its row | "Goes live any moment"; the posts can be saved, and nothing is sent for the Blog | With no post ticked Save waits: unscheduling the posts would take the Blog's time too |
| The last post is being sent | Nothing else waits | The bar only says what is out and what is being sent | N/A |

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
- [x] Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills first; the existing kit is the design of record
- [x] `SchedulePicker.tsx` -- the switch and the rows, one component for both places
- [x] the two Campaign page files -- send `runs`, show the runs, retry while others wait
- [x] `lib/api.ts`, `lib/types.ts`, Dashboard, Content list -- as in the matrix
- [x] tests -- every matrix row

**Acceptance Criteria:**
- Given three platforms, when I choose Different times, set three times and confirm, then the page lists the three times and the Calendar shows each post on its own time.

## Design Notes

**The panel.** Schedule opens as before: presets, one time, one confirm. "Different times" is a switch above the presets, shown from the second ticked destination on. Turned on, the presets give way to one row per ticked destination, the Blog included: icon and name, a date and time field, and under it always one line: the day in words, "Choose a time", or why the time cannot be used. Rows stand in three columns on a wide screen and one on a phone. The chips above stay the one place to choose what goes out; a row follows its chip and keeps its time. Turning the switch off goes back to the earliest time, and the line under the field says who it is for: "All 4 go out Wed 30 Dec 2026, 9:00 AM". While the panel is open, Schedule and Publish now are hidden; Cancel brings them back.

**Names.** Rows, chips and lines name the platform and the kind of post: "Instagram Reel", "Facebook Post". The account handle is second: always in the row and in the accessible name, on the chip where there is room. The chip has the icon of its platform or the picture of the post, never a play icon.

**One place to change times.** "Change time" in the page header ("Change times" when several wait) opens the same panel in the publish bar, for everything that is not out yet. What waits is ticked with its current time. What has no time is there too, unticked, so the Blog or a platform can get its first time next to the others. The bar also says "No time yet: Blog. Add a time"; that link opens the panel with Different times on, so a time for the Blog cannot move the posts. Unticking something that waits says at once "Threads Post loses its time and will not go out." The confirm button says "Save time" for one and "Save times" for several. The old small panel under the title stays only where the server does not say which posts wait, and for a Campaign that is published while its Blog waits. The bar and the header lock each other while one of them saves.

**While a post goes out.** One time or several is decided when the panel opens, and again only when the person changes a row, never by a refetch. The panel stays through scheduled, publishing and scheduled again, with everything that was typed. The post being sent has a "Publishing" chip and no row, and the bar says "Publishing now" on its line. `publishing_platforms` names it; without that field the page only knows that something is being sent, and does not say "No time yet" meanwhile. The post cards follow it too, badge and foot: only the post being sent reads "Publishing", the others "Scheduled" with their time, or "Approved". When that publish carries the Blog, unticking the Blog would promise something the page cannot keep, so its chip is locked. The header still offers Unschedule for what waits.

**What is sent.** Before a save the page reads the Campaign again. If the times are not those the panel was opened with, apart from posts that went out, failed or got no answer since then, nothing is sent and the new times are shown. The message names only what differs: "The times were changed somewhere else. Instagram Reel is now set for Sat 2 Jan 2027, 3:00 PM. Nothing of yours is saved yet. Press Save times to use the times above." When nothing is left to change, the panel closes and says why; typed times are never lost without a word, also when the page finds out before the save. Posts go first, then the Blog on its article. Posts whose times did not change are not sent again, and neither is an unchanged Blog; when nothing changed the page says "Nothing to save." `with_blog` is sent only when the person used the Blog chip, or the Blog has or had its own time. Otherwise the server keeps what it has. A refusal stands at the row of the post it names, the panel stays open with what was typed, the first refused row gets the focus, and the page loads the server's data again. A refusal without a row stands above the buttons. Why Save is off stands on its own line under both buttons, so Cancel stays where it is. When only the Blog is refused, the posts keep their new times and the toast says so.

**Partly out, partly waiting.** No new status name. The badge says Scheduled with the next time. The line under the title says the rest: "The LinkedIn and X posts are published. The Facebook post failed. The Instagram post goes out next, Wed 30 Dec 2026, 6:00 PM." The bar lists every post with its state or time, in order, the same minute as one line. A failure reads "Facebook Post: Failed. See what happened". A post that may be live reads "LinkedIn Post: May already be live. Check it", and the link opens its card. The Content list says "Goes out next: Instagram Reel, Wed 30 Dec 2026, 6:00 PM" after "Published ...", and "Was due" for a time that has passed. Unschedule asks: "The LinkedIn and X posts stay published. Instagram Reel, Threads Post and Blog lose their times and will not go out."

**Phone.** The bar is never taller than the screen: it scrolls inside, and the confirm buttons stay pinned at its bottom. The bar brings a focused field above those buttons itself, because the scroll margins in globals.css for sticky bars stop the browser from doing it and send the bar to its top; a control that is in view leaves the bar where it was. When the times open, or change between one and several, or Custom opens its field, the bar scrolls until the first time field is in view: with the whole panel when it fits, else with the switch at the top. It moves smoothly, or at once for a person who asked for less motion. The page itself never moves. While several times wait, the bar shows what comes next, a failed post in the danger colour, a post that may be live, and "All times" and "View in calendar" on one line; the full list covered more than half of the screen. "See what happened" and "Check it" close that list, so the card they lead to is not covered.

**Calendar.** A time that has passed reads "LinkedIn Post, was due 4:15 AM" in the day list, and "Was due" on the entry of the month view. "Needs your attention" names the failed post on Scheduled and on Partly published Campaigns: "LinkedIn Post failed". A post whose time is still ahead is never counted as failed.

**Time zone.** Named once on the panel and once on the bar, by its city: "Times are in Toronto time". No abbreviation after single times, because EST is wrong for a time after the clocks change. A zone without a city, such as UTC, is shown by its id.

**Schedule the rest again.** Published and Partly published open it with "Publish to more platforms", Failed with "Choose a new time". Failed posts are offered and ticked like the rest; their card keeps its Retry. The Campaign is Scheduled again at once, with what is out, failed and waiting in the bar. Publish now stands there only on a Published Campaign, because the server refuses it on Partly published and Failed. On those two a Blog alone gets its time on its article; without an article the button says "Tick a post too. Here the Blog can only go out with one".

**A time that passed.** `useNowForTimes` moves the page on when a time comes, and once more when it is ten minutes late. A post dropped at the approval is named in a message with "Go to post". It stays until it is closed, or until one of the posts it names has a new time, is being sent or is out (`settleToasts`). The cards load again, so the reason and Retry are there. A Blog that lost its time says so on the article (`article_unscheduled_reason`), and that wins over `with_blog`: the bar lists it under "No time yet" and never says that it goes live with a post.

**Failed.** A post in `failed_platforms` without a new time reads Failed on its card and in the Content list, whatever its own status says, while the others are approved, scheduled or being sent. "Needs your attention" also lists Failed Campaigns and names the posts that failed, not those that were never sent.

**One destination, two names.** `wordpress` and `wordpress-com` are one destination for a post with no answer, as on the server (`same_destination`). `connectedSite` in `lib/accountLink.ts` finds the account that is connected now, and the retry is sent under its name. The bar says "Posting again goes to your WordPress site, acme.example.", and the question says that the article may also be live on the old one. The line under the title promises "Post again anyway" only when every post it names can be posted again. Until there is an answer, neither name is offered for a new publish.

**Limits.** A post cannot get a new time while a publish is open and nothing else waits. A Blog time that was typed while the last posts went out has to be typed again.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass

## Suggested Review Order

**Choosing times**

- One time or one for each
  [`SchedulePicker.tsx:13`](../../frontend/components/campaigns/SchedulePicker.tsx#L13)

- The bar and its states
  [`PublishBar.tsx:25`](../../frontend/components/campaigns/PublishBar.tsx#L25)

- Every sentence about times
  [`campaignRuns.ts:26`](../../frontend/lib/campaignRuns.ts#L26)

**Staying current**

- The page follows a Campaign that goes out
  [`useFollowCampaign.ts:37`](../../frontend/hooks/useFollowCampaign.ts#L37)

- When nobody knows if a post is live
  [`UnknownResult.tsx:18`](../../frontend/components/campaigns/UnknownResult.tsx#L18)

**Tests**

- Whole page
  [`SeparateTimes.test.tsx:5`](../../frontend/__tests__/app/campaigns/SeparateTimes.test.tsx#L5)
