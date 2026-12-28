---
title: 'A separate time per platform in a Campaign (backend)'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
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

Names, not lines: Stories 36-1a and 36-4 move the lines.

- `backend/app/routers/publishing.py` -- `ScheduleRequest`, schedule, cancel, reschedule, retry (accepts only failed or partially_published today), `_refuse_while_publishing`
- `backend/app/db/repositories/jobs.py` -- `get_scheduled_job` (`scalar_one_or_none`, breaks with two rows), `get_publish_job_for_campaign` (newest created; needs open, then scheduled, then last finished), platform list helpers
- `backend/app/workers/publish.py` -- `_start_allowed` (fails a run when another is open), `_hold_for_review`, `finalize_publish_results`, `hold_publish_for_continuation`, the error path of `run_publish`; each clears `scheduled_at`
- `backend/app/workers/publish_continuation.py`, `publish_retry.py`, `publish_catchup.py` -- same writes; the catch-up looks at one job per Campaign
- `backend/app/services/campaign_review.py` -- `drop_schedule`, `schedule_time_passed`; callers in `routers/campaigns.py`
- `backend/app/routers/campaign_destinations.py` -- `_refuse_if_schedule_left_empty` and the removal that edits the stored list
- `backend/app/services/campaign_list.py` -- post `scheduled_at`, time-range and platform filters; `routers/campaigns.py` `_scheduled_platforms`; `routers/clients.py` near 335 and `db/repositories/dashboard.py` (Going out next)
- `backend/app/routers/roadmaps.py` -- approve creates one job; unchanged, but must go through the same helper
- `backend/app/services/media_import.py` near 163 -- compares `scheduled_at`

## Tasks & Acceptance

**Execution:**
- [ ] `backend/app/services/campaign_schedule.py` (new) -- the waiting runs in time order, setting `campaigns.scheduled_at`, creating and replacing runs, and settling the status over all runs of one schedule (a shared `schedule_id` in `job.result`)
- [ ] `backend/app/routers/publishing.py` -- `runs` on POST and PUT; cancel all; retry while others wait
- [ ] workers and services in the Code Map -- use the new module; no direct writes of `scheduled_at` left (a test greps for this)
- [ ] `backend/app/schemas/campaign.py`, `routers/campaigns.py`, `routers/clients.py`, `services/campaign_list.py`, `db/repositories/dashboard.py` -- detail returns `schedule_runs: [{scheduled_at, platforms}]`; each post carries its own time; one Going out next row per run; a time range matches any waiting run
- [ ] the Blog article made after a social publish is written once per schedule, at the first run that succeeds
- [ ] tests -- every matrix row, plus the old shapes unchanged

**Acceptance Criteria:**
- Given LinkedIn at 9:00 and Instagram at 18:00, when 9:00 passes, then LinkedIn is posted, the Campaign still shows Scheduled for 18:00, and after 18:00 it is Published.
- Given an old client that sends one time, then nothing changes for it.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "schedul or publish or catchup or continuation or review or destination or dashboard or campaign_list or roadmap"` -- expected: all pass
