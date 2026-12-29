---
title: 'A separate time per platform in a Campaign (backend)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-1a-articles-own-schedule.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-4-safe-restarts.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** A Campaign has one time for all its platforms. A customer who wants LinkedIn at 9:00 and Instagram at 18:00 must make two Campaigns.

**Approach:** A schedule may hold several runs, each with its own time and platforms. A run is today's `scheduled_publish` job row, so there is no new table. The Campaign stays Approved until its last run has finished; then its status is worked out from the results of all runs together.

## Boundaries & Constraints

**Always:**
- `campaigns.scheduled_at` is the time of the next waiting run, or null. One function sets it; nothing else writes it.
- A platform is in one waiting run at most. Runs at the same minute are merged. Several runs always name their platforms; the "all connected" empty list stays possible for a single run only.
- A run that comes due while another publish of the same Campaign is open waits and tries again within a minute. It is never failed for that reason and never sent twice.
- A failed platform can be retried while other runs still wait.
- Today's request and response shapes keep working for the app, old browser tabs and AI agents.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No new table or status value. No change to how a post is sent. No change to article schedules (Story 36-1a). Nothing is posted to a real account.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Several times | POST `runs: [{scheduled_at, platforms}]`, Approved | One job and trigger per time; response lists `runs`; `job_id` and `scheduled_at` are the first | All or nothing |
| One time | POST `scheduled_at`, `platforms?` | As today | As today |
| Bad runs | Both shapes, no runs, empty platforms, platform twice, past time | Nothing saved | 422 or 400 with a plain message; `PLATFORM_SCHEDULED_TWICE` |
| Content gate | One platform fails validation | Nothing saved | 422 as today, naming the platform |
| Change | PUT `runs` | Replaces every waiting run; finished runs untouched | A platform that already went out in this schedule: 409 `ALREADY_POSTED` |
| Change, old shape | PUT `scheduled_at` with several runs waiting | All waiting platforms move to that time as one run | N/A |
| Unschedule | DELETE | Every waiting run cancelled; if some platforms already went out, status is worked out from those results | One run already started: the others are cancelled, 200 says so |
| First run done | Others wait | Campaign stays Approved, `scheduled_at` is the next time | N/A |
| Last run done | Results of all runs | published, partially_published or failed over all; the last job holds the merged results | N/A |
| Early run fails | Others wait | Its post shows Failed and can be retried now; the others go out as planned | N/A |
| Runs overlap | A video is still processing at the next time | Second run waits, then goes | N/A |
| Edited after the first run | Campaign back in review | Waiting runs are held | Approve after a time has passed: only the passed runs are dropped |
| Rejected | Runs wait | All cancelled | N/A |
| Platform removed | It was alone in its run | That run is cancelled; when it was the last run: 409 as today | N/A |
| Server was down | Two runs due | Each goes out once, one after the other | N/A |

</frozen-after-approval>

## Code Map

Names, not lines. Corrected after the build: this is where things are now.

- `backend/app/services/campaign_schedule.py` (new) -- everything about runs: `lock_campaign`, `add_run`, `cancel_runs`, `merge_same_minute`, `register(_all)`, `unregister`, `open_publish`, `finished_runs`, `merge_results`, `close_run`, `close_unsent`, `settle_without_runs`, `reopen`, `write_blog`. `set_next_time` is the only writer of `campaigns.scheduled_at`
- `backend/app/db/repositories/jobs.py` -- `waiting_runs`, `waiting_runs_by_campaign`, `get_due_runs`, `finished_publish_jobs`, `get_finished_publish_job`, `get_publish_job_for_campaign` (open, then waiting, then last finished). `get_scheduled_job` and `campaigns.get_due_scheduled_campaigns` are gone
- `backend/app/routers/publishing.py` -- `ScheduleRequest` with `runs`, schedule, change, cancel, retry while others wait, publish now
- `backend/app/workers/publish.py` -- `_reason_not_to_start` (waits instead of failing), `_hold_for_review`, `finalize_publish_results`; `publish_retry.py`, `publish_catchup.py` (per run, not per Campaign), `publish_continuation.py`
- `backend/app/services/campaign_review.py`, `routers/campaigns.py`, `routers/campaign_destinations.py`, `routers/roadmaps.py`, `services/confirm_live.py`
- `backend/app/services/campaign_list.py`, `db/repositories/dashboard.py`, `routers/clients.py`, `schemas/campaign.py` -- what the screens read
- `backend/app/services/media_import.py` -- needed no change
- `backend/tests/db/test_campaign_runs.py`, `test_campaign_runs_edges.py`, `test_campaign_reopened.py` (new) -- the matrix, with the real routes, worker, catch-up and database

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/campaign_schedule.py` (new) -- the waiting runs in time order, setting `campaigns.scheduled_at`, creating and replacing runs, and settling the status over all runs of one schedule (a shared `schedule_id` in `job.result`)
- [x] `backend/app/routers/publishing.py` -- `runs` on POST and PUT; cancel all; retry while others wait
- [x] workers and services in the Code Map -- use the new module; no direct writes of `scheduled_at` left (a test reads the syntax tree for this)
- [x] `backend/app/schemas/campaign.py`, `routers/campaigns.py`, `routers/clients.py`, `services/campaign_list.py`, `db/repositories/dashboard.py` -- detail returns `schedule_runs: [{scheduled_at, platforms}]`; each post carries its own time; one Going out next row per run; a time range matches any waiting run
- [x] the Blog article made after a social publish is written once per schedule, at the first run that succeeds
- [x] tests -- every matrix row, plus the old shapes unchanged

**Acceptance Criteria:**
- Given LinkedIn at 9:00 and Instagram at 18:00, when 9:00 passes, then LinkedIn is posted, the Campaign still shows Scheduled for 18:00, and after 18:00 it is Published.
- Given an old client that sends one time, then nothing changes for it.

## Spec Change Log

- 2026-12-29, after the reviews (Blind, Edge Case Hunter, Verification Gap): the rows below were added to the matrix. The frozen block is as it was. New in the contract: `with_blog` and `publishing_platforms` in the detail, `dropped_platforms` on approve, `detail.platforms` on `FORMAT_VALIDATION_FAILED`, times of runs and posts end in `Z`, answers name WordPress.com `wordpress-com`.
- 2026-12-29, after the second attack round: a post dropped by a late approval now counts as failed and can be retried, so the Campaign ends as `partially_published` (before: dropped without a trace, `published`). WordPress and WordPress.com are one destination for an unknown result. An edit between the results of a run and its Blog holds the Blog back.
- 2026-12-29, after the browser test: a Campaign whose last publish is over can be scheduled again for what is not out (`reopen`). A Blog whose own time passed in review does not follow the posts any more. The Dashboard lists only what goes out, not what review holds. A merged pull request leaves a Campaign Approved while posts wait.

**Matrix, added in the review:**

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Last run ends in review | Campaign edited or rejected meanwhile | The job holds the merged results; status and Blog stay as they are; a published platform still shows as published | Approving works the status out and lets the Blog follow |
| Approve, times passed | Something went out before, or other runs still wait | The posts of the passed runs are not sent, are named in `dropped_platforms`, and get a failed result (`PASSED_IN_REVIEW`): in `failed_platforms`, with a Retry. With nothing left to wait for the Campaign is `partially_published` | A run that is late only because a publish is open is kept |
| Approve, times passed | Nothing is out and nothing waits | The runs are dropped and named; the Campaign stays Approved and can be scheduled again | N/A |
| Schedule a Campaign that is `published`, `partially_published` or `failed` | The named posts are not out, not going out and not unknown | Approved again with the posts out so far, all its publishes one schedule. Its status is worked out when the last run ends | 409 `ALREADY_POSTED`, `PUBLISH_IN_PROGRESS`, `OUTCOME_UNKNOWN`; `pending_approval` and `rejected`: 400 |
| The same, one time and no platforms | Some posts are out | Takes what is left, and leaves out unknown results when others are left | Nothing left: 409 |
| Cancel those new times | No new run ended | The status from before, and the page as before | Otherwise the status is worked out |
| Blog's own time passed in review | Approve, then posts go out | The Blog stays hidden with the reason `time_passed`, `with_blog` is false | A person gives it a time or publishes it |
| Edited right after the results | An edit commits before the Blog is written | The Blog stays back, without the note `blog_written`; the next run, the last run, a cancel or the approval writes it | N/A |
| WordPress.com | Named `wordpress` in any request, or in an old job | Stored and sent as `wordpress-com`; with a self-hosted WordPress connected, that one | N/A |
| The client changes its WordPress | The article to the site before may be live | Retry, publish, schedule, a change and a run that fires do not send it to the other site; the unknown result stays under its own name | 409 `OUTCOME_UNKNOWN`. "It is live" takes either name; "Post again anyway" sends it and closes the question |
| Named platform not connected at its time | Any run that names its platforms | Its result says that it was not connected and nothing was sent; the others go out | Retry after connecting |
| Error between two posts | The first one was sent | Its result stays; the one being sent becomes `outcome_unknown`; those not begun can be retried | Only when no post was begun is it a failure of the whole publish |
| Blog platform gives no answer | WordPress, WordPress.com, Webflow | `outcome_unknown`, with "It is live" and "Post again anyway" | A clear refusal stays a failure with a retry |
| Change while a post goes out | PUT without that platform | Accepted for the rest | 409 `PUBLISH_IN_PROGRESS` when it is named |
| Blog hidden or deleted by a person | Next run, retry or "It is live" | It stays hidden or gone | N/A |
| Failed post, others wait | List with `status=may_be_live` | The Campaign is found, `failed_platforms` and `posts` name the post | N/A |
| Agent sets one time | Several runs wait, and one would be dropped | Nothing changes; `SEVERAL_TIMES` names the times | N/A |

## Design Notes

**One schedule.** The runs share `schedule_id` in `job.result`. A row without one is a schedule of its own and behaves as before, so rows of the old release need no migration. What is sent next (a new schedule, publish now) continues the last schedule as long as its results are not the Campaign's status yet. So a failure before a cancelled rest still counts. `settled` on its jobs marks a schedule whose status was worked out.

**Order of locks.** Campaign, then job, then article, everywhere. Of two runs at one moment, the second sees that the first is open and sets its trigger 30 seconds later. If that trigger cannot be set, the catch-up sends it. A run is only marked as started under both locks, so the trigger, the catch-up and a cancel can never both win.

**Status.** Worked out once, when the last run ends, from the newest result of each platform; a post that is out stays out. While others wait, only the job says how a run went. Then every named platform gets a result of its own, so that its post can show it and offer Retry, also when the platform was disconnected or the run was more than 24 hours late.

**Changing.** PUT replaces the waiting runs as a whole. It is refused with 409 while a run is open and nothing waits. DELETE with a run open cancels the others and says `publishing: true`; the open run then settles the Campaign. DELETE with only failures so far leaves the Campaign Approved.

**Publish now while runs wait** is refused, as before (`PUBLISH_SCHEDULED`). Retry is allowed for a platform whose run ended, and refused for one that waits.

**Approve after a time has passed** ends only the passed runs and names their platforms in `dropped_platforms`. Their job ends as failed with `PASSED_IN_REVIEW` for each platform (`close_unsent`), so the posts can be retried and the Campaign cannot count as published without them. When none waits any more, the status is worked out at once (`resume_schedule`, `settle_without_runs`). When nothing is out and nothing waits, the runs are deleted instead: the Campaign stays Approved and all of it can be scheduled again. A run whose time passed while another publish was open is not dropped: it goes out after that one.

**New times after the end** (`reopen`). The Campaign goes back to Approved. Every finished publish of it, and a finished GitHub publish, gets the schedule id of the last one and loses `settled`, so all results count together: a plain Post without a row stays in the list, an older failure keeps its Retry, and a Blog that had its turn (`blog_written`, or a published Campaign without an article) is not written again. The new runs carry `reopened`: the status before, and the status the results came to then. When the runs are cancelled and nothing else changed, the Campaign gets the status from before (a Campaign published through GitHub can have failed posts, so the status cannot always be worked out from the results). A failed Campaign goes back to `failed`, not to Approved. A failed or partly published Campaign can be edited without a review; scheduling it takes the text as it is then, as Retry does.

**Blog.** It follows the first run in which every post went out, and the job notes `blog_written`. When no run went out completely, the rule for one publish holds: the Blog follows only a Campaign that ends as published. It is not written while the Campaign waits for review: approving, or ending the schedule, writes it then. `write_blog` reads the status again under the Campaign's lock, because an edit can come between the results and the Blog. A published Campaign cannot be edited, so a settled one never waits for its Blog. Every place that ends a run or a schedule asks the same question first (`blog_written`), so a Blog that a person hid or deleted is not put live again. `with_blog` in the detail comes from the rule that decides at publish time (`blog_follows_posts`). The Blog's own time moves only when it was the time of a run. A Blog that is live on its own, with no post tried, leaves the Campaign Approved: its posts can still be scheduled.

**Two names for WordPress** (`same_destination`). A client publishes to one of them: its own site when both are connected. An unknown result keeps the name of the site it was sent to and blocks both. When the person has answered with "Post again anyway", that result is taken out of every finished publish, and the new one stands under the name of the connected site. A plain failure on the site before gives way in the same way. A known success on one site does not block a publish to the other, as before.

**Runs are merged by the minute**, at the earlier of the two times.

**Posts that may be live** (added while building). The rule stays in `confirm_live`. The list resolves the ids first and then filters on them, so total and pages stay right. `may_be_live` is a value of `status`, not a stored status. `sent_at` is not a publish time.

**A publish that was cut off** (added while building). Every social post claims its row, and commits `publish_attempt` right before the public request. So the attempt says whether the request began, and the sentence follows it. A claim made during this job, with no attempt and no progress, proves that nothing was sent: that ends as `interrupted`, with a plain Retry. Without a row (blog platforms, or a run that never got to the platform) nobody can tell, and it stays `outcome_unknown`. The stored token did not change.

**A publish that raises.** `dispatch_publish` keeps the platforms it has begun. After the first one it never raises: the platform in hand becomes `outcome_unknown`, the ones after it `interrupted`. So a failure of the whole publish proves that nothing was sent, and Retry is safe. The clean-up after a post is out cannot fail the publish. For blogs, everything before the public request is marked as such (`nothing_public_yet`); a lost answer after that is unknown, not failed.

**Results of a whole job** (`general`, `error`) belong to that job. Merges leave them out. When a publish of several posts fails as a whole and one is retried, each other post gets that reason as its own, so the Campaign does not read as published after one good retry.

**A newer schedule decides.** A job that is closed late (a restart, a stranded video) settles the Campaign only when no newer publish of another schedule ended since (`is_superseded`).

**Triggers.** One time set for everything uses the job of the next run, and its trigger moves before the commit. If the commit fails, that trigger is too late for the stored time. The catch-up therefore trusts only a trigger that fires within a minute.

**Known limits.** A plain Post without a row of its own appears in the calendar only when its schedule names its platforms, as before. A blog platform has no post in the list, so an unknown WordPress result is found under "Waiting for review" but draws no entry.

**Going back** needs a look first: see "The release with a separate time per platform" in `docs/launch-runbook.md`.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "schedul or publish or catchup or continuation or review or destination or dashboard or campaign_list or roadmap"` -- expected: all pass

## Suggested Review Order

**One schedule, several runs**

- Results of all runs decide the status
  [`campaign_schedule.py:436`](../../backend/app/services/campaign_schedule.py#L436)

- One result per platform, a post that is out stays out
  [`campaign_schedule.py:141`](../../backend/app/services/campaign_schedule.py#L141)

- Nothing waits any more
  [`campaign_schedule.py:605`](../../backend/app/services/campaign_schedule.py#L605)

- New times after the end
  [`campaign_schedule.py:256`](../../backend/app/services/campaign_schedule.py#L256)

- The Blog, once, and never unapproved text
  [`campaign_schedule.py:549`](../../backend/app/services/campaign_schedule.py#L549)

**Routes**

- Every check on requested times
  [`publishing.py:2279`](../../backend/app/routers/publishing.py#L2279)

- Schedule, change and cancel
  [`publishing.py:2363`](../../backend/app/routers/publishing.py#L2363)

- Approving late
  [`campaign_review.py:130`](../../backend/app/services/campaign_review.py#L130)

**Tests**

- Runs
  [`test_campaign_runs.py:199`](../../backend/tests/db/test_campaign_runs.py#L199)

- Edges
  [`test_campaign_runs_edges.py:95`](../../backend/tests/db/test_campaign_runs_edges.py#L95)

- After the end
  [`test_campaign_reopened.py:61`](../../backend/tests/db/test_campaign_reopened.py#L61)
