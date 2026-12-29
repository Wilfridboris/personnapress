---
title: 'A restart loses no publish and leaves no job open'
type: 'bugfix'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** A deploy can cut off a publish that is running, writing jobs cut off by a restart stay open forever (and a dead scan locks a Client for good), and the catch-up can lose up to 20 scheduled posts when it is cut between two of them.

**Approach:** On stop: start nothing new, give running publishes a bounded time to finish. On start: close the jobs the previous process left, with a plain reason, and give back what the person paid for and did not get. Make the catch-up safe to cut anywhere.

## Boundaries & Constraints

**Always:** There is one process. A job is "left over" when it is `pending` or `in_progress` and its `started_at` (else `created_at`) is before this process started, both from the app's own clock. Each row is closed in its own transaction after `FOR UPDATE` and a second check. Only listed job types are touched. Nothing is run a second time. A job of this process is never touched.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Do not touch `publish`, `scheduled_publish`, `media_import`, `image_upload` (they have their own recovery). Never write `no_content` for a stopped scan. No second worker process and no new queue. No em-dashes, double dashes or emojis in copy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Writing cut off, no text | `generation` left over, its texts not all stored | `failed`: "Writing stopped because PersonPress restarted. Start it again."; one Campaign given back when the job says it was counted, never below 0 | N/A |
| Cut off at the image | Text present | `complete` with the existing "Image generation failed: blog and social posts are complete." | N/A |
| Week plan cut off, a post missing | `roadmaps` pending or generating, `updated_at` before the start | `failed` with a plain reason, one week plan given back; Campaigns already written stay, empty ones are removed | N/A |
| Week plan cut off at its images | Every planned post has its text | `ready`, nothing given back; images can be made later on each post | Numbers of the plan unknown: as a missing post |
| Week plan blog job | `generate` | `complete` when the Campaign has `blog_html`, else `failed`; also completed when the plan succeeds | N/A |
| GitHub cut off | `github_publish` | `failed`: "Publishing to GitHub stopped because PersonPress restarted. Check your repository first, then publish again." | N/A |
| Scan, questionnaire, voice note, format text, analytics, transcription, clip suggestions, clip text | Left over | `failed` through each one's own failure path; a new one can start at once | N/A |
| Database down at the start | Sweep fails | Tried again within 5 minutes | Logged |
| Stop during a publish | Publish running | Finishes within 90 s, then the process ends | Longer: cut, closed by the existing recovery |
| Schedule due during a stop | Date job | Not started; runs after the start | N/A |
| Catch-up cut between two Campaigns | Two due | Both still go out after the start, each once | N/A |
| Post is late, with or without its time on the Campaign | Job `scheduled`, its time past, Campaign approved, no trigger | Up to 24 h late it goes out; later the Campaign is `failed`, with the reason and a Retry at each post | One Sentry message with the count |
| Check before a publish fails | Database error, lock not granted | Nothing is sent; a scheduled post goes with the next catch-up, one just asked for is closed as not sent | Logged |

</frozen-after-approval>

## Code Map

- `backend/app/main.py:32-51` -- lifespan; with MCP on it pauses the scheduler and waits 30 s for agent calls (`app/mcp/server.py:52,316`), with MCP off it does not pause
- `backend/app/scheduler/scheduler.py` -- registration. `AsyncIOExecutor.shutdown` cancels running jobs whatever `wait` says; a date job leaves the store when submitted
- `backend/app/workers/publish_continuation.py` -- `_close_interrupted_jobs` 513, recovery 602 (read only)
- `backend/app/workers/publish_catchup.py:76,94,131-140` -- clears `scheduled_at` before dispatch: the loss
- `backend/app/workers/publish.py` -- `_start_allowed` 285 (row lock refuses a second run), `_hold_for_review` 250 (restores a time from the job), `run_publish_headless` 373
- `backend/app/routers/publishing.py:1519,1731,2144` -- publishes started with `background_tasks.add_task`
- `backend/app/services/media_import.py:415` -- `start`: the tracked-task pattern to follow
- Creators: `routers/campaigns.py:323,1066,1118,1812`, `services/roadmap.py:117,253-269`, `routers/clients.py:195,422,504,546`, `services/voice.py:53`, `workers/analytics.py:84`, `services/transcription/job.py:171,258`, `services/clipping/suggestion_job.py:215,304`, `clip_campaign.py:441`, `clip_copy.py:69,202`, `media_campaign.py:646`
- Counters: `services/subscription_service.py:205,264`
- `backend/deploy/personnapress-api.service`, `deploy.sh` -- systemd default stop timeout is 90 s; the unit on the server may differ from the repo
- Tests: `backend/tests/mcp/test_startup.py` (lifespan 60-98, `_python` 26), `tests/test_publish_catchup.py:118,177`, `tests/workers/test_interrupted_publish.py`

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/workers/cut_off_jobs.py` -- the sweep with an explicit list of types; at start and every 5 minutes
- [x] `backend/app/services/subscription_service.py` -- give back one Campaign or week plan, in the closing transaction, floor 0, Subscription row locked
- [x] `backend/app/services/roadmap.py` -- complete the `generate` job when the plan's blog is written
- [x] `backend/app/workers/running_publishes.py` and the routes and workers that publish -- every publish (immediate, scheduled, continuation, retry, GitHub, blog, catch-up) runs as a tracked task
- [x] `backend/app/main.py` -- both branches: pause, stop imports (10 s), wait for publishes (90 s), agents (30 s), shut down
- [x] `backend/app/workers/publish_catchup.py` -- clear the time only when the publish has it; stop the loop when stopping; repair lost ones
- [x] `backend/deploy/personnapress-api.service.d/drain.conf`, `deploy.sh` -- a systemd drop-in with `TimeoutStopSec=180` and `Environment=UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=20`, copied before `daemon-reload` and the restart, so the server's own unit file is not overwritten; confirm in the installed uvicorn that the variable is read
- [x] tests -- every matrix row; the drain order; a job started by this process stays open

**Acceptance Criteria:**
- Given a publish that takes 30 seconds, when the service stops, then it finishes and is recorded before the process ends.
- Given a Client whose scan was cut off, when the service is back, then a new scan starts.

## Spec Change Log

## Design Notes

**The stop.** `tracked` runs a worker in a task of its own and only shields its caller, because APScheduler cancels its jobs and uvicorn its requests. The routes use `detached`, so uvicorn does not wait for a publish and its 20 s are for requests. Order in both branches of the lifespan (`stop_work`): start nothing new, pause the scheduler, wait for publishes (90 s) while imports are ended (15 s at most), then agents (30 s), then shut the scheduler down. An error in the pause or the imports never skips the wait. With uvicorn's 20 s that is 140 s, inside `TimeoutStopSec=180`. A publish that takes longer is not cancelled by the app; the end of the process cuts it and `publish_continuation` closes it.

**What is refused while stopping is not lost.** A scheduled job stays `scheduled` with its time (catch-up), a continuation keeps its record on the post (recovery), a publish just asked for is closed as not sent (existing recovery), a GitHub job is closed by the new sweep. The article sweep and the catch-up stop between two rows; an article loses its time in the transaction that publishes it, so nothing changed there but the early end of the loop.

**The catch-up no longer clears a time at all.** `run_publish` clears it when its outcome is written, like a post that goes out on time. The locked job row is what stops a second send, so a run that cannot lock or mark it does not start. Each Campaign is read again right before it is sent, because the ones before it take minutes. `run_publish` also refuses a `scheduled` job whose time is more than 5 s ahead: it was moved as its trigger fired. The first sweep of a process has no 60 s margin. A sweep goes on until it has sent 20 or nothing is left, so rows that cannot start block nobody. `run_publish` says what came of it (`sent`, `held`, `refused`, `failed`), and only `sent` is reported as recovered.

**Five scheduled publishes at once.** Each holds a database connection until it ends, and after an outage all triggers fire together. One that waits has not opened a session or touched its job, so a stop leaves it `scheduled`. A publish somebody just asked for does not wait.

**Late posts.** One rule for all: more than 24 hours late is not sent, whether the Campaign still has its time or lost it. The Campaign ends like one in which every post failed. Approving looks at the time of the waiting job too, so it never sends a lost post. Scheduled articles have no limit (decided in 36-1a: "also after hours of downtime"); an article is not tied to a moment as a post is.

**What is given back.** `created_at` of the job (or week plan) has to be in the current billing period, because the count starts again with each period. A `generation` job says `result.counted = true` when a Campaign was counted for it, in the same transaction, and `false` once it was given back. Jobs from before this release and new voices do not say it and give nothing back. A week plan needs no such mark: its one creator counts every plan, and the status changed under the lock shows that it was given back. Writing it again (regenerate) makes a new Campaign with a new job, and counts again.

**Is the text there?** The writer stores all texts in one commit and sets `result.text_written` with it, so a text a person emptied since does not matter. An older job counts as written when blog, X and LinkedIn text (without blog for posts only) are there, or when its Campaign is past the review. How many posts a week plan was to have is only on the Client (`roadmap_config`); when the Client changed after the plan began, the plan is not called complete.

**Locks.** The sweep waits 3 s for a row (`lock_timeout`), then leaves it for the next sweep. Images: their count is not committed until the image is made, so a cut rolls it back. Transcription counts on success only, and a new try after stopped clip suggestions is free.

**GitHub again.** "Publish again" finds the file on the branch of the pull request, and when GitHub says that one is open already, that one is the answer.

**A post that is out is not sent again.** The results of a publish stay on its job, also when a retry completes it. When the write after a post fails, the session is rolled back and the same results are written once more; when that fails too the job stays open and `publish_continuation` closes it, with `outcome_unknown` for a post without a record. What is known of a platform is its newest result over all finished publish jobs, and a success stays a success, also from a job that ended failed. The retry route refuses `outcome_unknown` without `post_again_anyway`, because a plain Post leaves no record of its own once it is accepted. Publish now, publish to more platforms, schedule and moving a schedule refuse a request that includes such a platform; only the retry route sends it again, and it takes that one platform also when the Campaign counts as approved or published (its blog can go to GitHub meanwhile).

**Reasons.** GitHub's is stored as the JSON its page reads. Transcription and clip suggestions keep their code `interrupted`, whose text already says that finished parts are kept. A Campaign made without an image is `complete` with no message.

## Verification

**Commands:**
- `cd backend && TEST_POSTGRES_URL=postgresql+asyncpg://postgres@127.0.0.1:<port>/<migrated database> .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/db/test_safe_restarts.py tests/test_publish_catchup.py tests/workers tests/services/test_roadmap_generation.py tests/integrations/test_github.py` -- expected: all pass, none skipped for Postgres. Without the variable the tests of the locks do not run.
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/mcp/test_startup.py` -- expected: all pass
- `bash -n deploy.sh` -- expected: no output

## Suggested Review Order

**Stopping**

- No new sends once a stop began
  [`running_publishes.py:42`](../../backend/app/workers/running_publishes.py#L42)

- Running sends are waited for
  [`running_publishes.py:59`](../../backend/app/workers/running_publishes.py#L59)

- Three minutes to finish
  [`drain.conf:4`](../../backend/deploy/personnapress-api.service.d/drain.conf#L4)

**Starting**

- What a cut off job becomes
  [`cut_off_jobs.py:122`](../../backend/app/workers/cut_off_jobs.py#L122)

**Tests**

- Restart cases
  [`test_safe_restarts.py:193`](../../backend/tests/db/test_safe_restarts.py#L193)
