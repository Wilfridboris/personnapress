---
title: 'A restart loses no publish and leaves no job open'
type: 'bugfix'
created: '2026-12-28'
status: 'ready-for-dev'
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
| Writing cut off, no text | `generation` left over, no `blog_html` (blog_full) or `x_post` (social_only) | `failed`: "Writing stopped because PersonPress restarted. Start it again."; one Campaign given back, never below 0 | N/A |
| Cut off at the image | Text present | `complete` with the existing "Image generation failed: blog and social posts are complete." | N/A |
| Week plan cut off | `roadmaps` pending or generating, `updated_at` before the start | `failed` with a plain reason, one week plan given back; Campaigns already written stay | N/A |
| Week plan blog job | `generate` | `complete` when the Campaign has `blog_html`, else `failed`; also completed when the plan succeeds | N/A |
| GitHub cut off | `github_publish` | `failed`: "Publishing to GitHub stopped because PersonPress restarted. Check your repository first, then publish again." | N/A |
| Scan, questionnaire, voice note, format text, analytics, transcription, clip suggestions, clip text | Left over | `failed` through each one's own failure path; a new one can start at once | N/A |
| Database down at the start | Sweep fails | Tried again within 5 minutes | Logged |
| Stop during a publish | Publish running | Finishes within 90 s, then the process ends | Longer: cut, closed by the existing recovery |
| Schedule due during a stop | Date job | Not started; runs after the start | N/A |
| Catch-up cut between two Campaigns | Two due | Both still go out after the start, each once | N/A |
| Already lost by the old catch-up | Job `scheduled`, its time past, Campaign approved with no time, no trigger | Goes out if under 24 h late; older: job failed with a plain reason | N/A |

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
- [ ] `backend/app/workers/cut_off_jobs.py` -- the sweep with an explicit list of types; at start and every 5 minutes
- [ ] `backend/app/services/subscription_service.py` -- give back one Campaign or week plan, in the closing transaction, floor 0, Subscription row locked
- [ ] `backend/app/services/roadmap.py` -- complete the `generate` job when the plan's blog is written
- [ ] `backend/app/workers/running_publishes.py` and the routes and workers that publish -- every publish (immediate, scheduled, continuation, retry, GitHub, blog, catch-up) runs as a tracked task
- [ ] `backend/app/main.py` -- both branches: pause, stop imports (10 s), wait for publishes (90 s), agents (30 s), shut down
- [ ] `backend/app/workers/publish_catchup.py` -- clear the time only when the publish has it; stop the loop when stopping; repair lost ones
- [ ] `backend/deploy/personnapress-api.service.d/drain.conf`, `deploy.sh` -- a systemd drop-in with `TimeoutStopSec=180` and `Environment=UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=20`, copied before `daemon-reload` and the restart, so the server's own unit file is not overwritten; confirm in the installed uvicorn that the variable is read
- [ ] tests -- every matrix row; the drain order; a job started by this process stays open

**Acceptance Criteria:**
- Given a publish that takes 30 seconds, when the service stops, then it finishes and is recorded before the process ends.
- Given a Client whose scan was cut off, when the service is back, then a new scan starts.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/mcp/test_startup.py tests/test_publish_catchup.py tests/workers tests/services/test_roadmap_generation.py` plus the new files -- expected: all pass
- `bash -n deploy.sh` -- expected: no output
