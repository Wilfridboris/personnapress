---
title: 'Story 29.3: Durable, processing-aware video publish job'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '4cc7c93a552c29bc9f5c9a864db8b82cccd894ef'
review_loop_iteration: 1
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
---

# Story 29.3: Durable, processing-aware video publish job

## Intent

A video publish runs as ONE durable `jobs` record on top of the existing resumable engine (`run_resumable_publish`), never a second engine and never a render job. A format story composes registered steps: a chunked push upload (X, LinkedIn, later TikTok, YouTube) or a pull container (Instagram, Threads, Facebook `file_url`), a processing wait that never holds the worker for minutes, and the post step. Bounded per-platform waits, a distinct timeout failure, one structured log line and metric per step with no secrets, crash recovery, and a status line in the Approval Gate. No platform video publisher is added (29.4 onward).

## Acceptance Criteria (from epics-rich-media-publishing.md)

- AC1: Given a video publish, when it starts, then it runs as a single durable `jobs` record that performs the chunked or container upload and polls processing to completion, resumable via `publish_progress`.
- AC2: Polling is bounded by a per-platform maximum wait and a poll/backoff cadence; on timeout the leg is `failed` with a distinct timeout reason, never left `pending`.
- AC3: Each step emits a structured log line and a `(platform, post_format, step)` metric with no token or credential.
- AC4: While a video is processing, the composer or Approval Gate shows a bounded, non-spinner monospace status line (`aria-live="polite"`) with clear timeout copy, respecting `prefers-reduced-motion`.

## Code Map

- `backend/app/services/video_publish.py` (new): wait policy (`processing_wait_policy`, constants), status contract (`processing_pending`, `processing_ready`, `ProcessingFailedError`, `ProcessingTimeoutError`), `StepContext` and `publish_job_context` contextvars, `push_upload` (index and offset protocols), `upload_percent`, `record_step` and `step_metrics_snapshot`, `publish_activity`.
- `backend/app/services/publishing.py`: engine handles `processing_wait` and `chunked_upload` step flags (`_run_processing_wait`, `_run_chunked_step`), per-step metric, `_publish_halted` maps `PublishContinuationScheduled` to `"processing"`, `"processing"` is neutral in `derive_campaign_status`, `has_publish_continuation`.
- `backend/app/services/publish_dispatch.py`: `PUBLISH_PROCESSING_RESULT`, `PublishContinuationScheduled`.
- `backend/app/db/repositories/campaign_posts.py`: `set_publish_meta`, `clear_publish_meta` (engine keys only, bound path), `list_legs_with_continuation`.
- `backend/app/workers/publish.py`: `finalize_publish_results`, `hold_publish_for_continuation`; `run_publish` keeps the job in progress while a leg is in flight. `publish_retry.py` does the same.
- `backend/app/workers/publish_continuation.py` (new): `schedule_publish_continuation`, `run_publish_continuation`, `recover_publish_continuations`; `scheduler.py` registers the 2 minute recovery job.
- `backend/app/schemas/campaign.py` + `routers/campaigns.py`: `CampaignPostFormatState.publish_activity`.
- `frontend/components/campaigns/VideoPublishStatus.tsx`, `frontend/lib/videoPublish.ts`, `hooks/useCampaignPostFormats.ts` (polls only while in flight), `lib/types.ts`, mounted in `SocialPostEditors` (Approval Gate and composer).
- Tests: `backend/tests/services/fake_video_platform.py` (test-only PULL and PUSH step sets, in-memory leg with lease semantics, fake clock), `test_video_publish_foundation.py` (39 tests), `frontend/__tests__/components/VideoPublishStatus.test.tsx` (5 tests).

## Tasks & Acceptance

- [x] Non-blocking processing wait with continuation through APScheduler, bounded per platform, distinct timeout, watchdog plus recovery sweep.
- [x] Chunked push upload helper with checkpoint per confirmed chunk, claim renewal, time budget, index and offset protocols.
- [x] Single jobs record: job kept `in_progress`, campaign status untouched while in flight, continuation finalizes like `run_publish`; retry worker held the same way.
- [x] Structured step log and in-process metric, secret scan test.
- [x] `publish_activity` on the post-formats payload and the Approval Gate status line with polling only while in flight.
- [ ] Optional refactor of the LinkedIn Document and Instagram container waits: not done, first follow-up (deferred-work).

## Spec Change Log

- Review loop 1: continuation worker scoped to the job's own pending legs (job id in the record), overdue-first recovery query, recovery schedules instead of awaiting, in-process running guard, error ceiling (5) that closes the job failed, closed-job cleanup, claimed-leg retry after the lease, no early polls before `next_run_at`, claim renewed before writing continuation state, chunk checkpoint cleared only after the step is recorded, non-idempotent plus wait/upload plans refused, stale timeout marker cleared at run start, scheduler failure no longer fails the Campaign, bound jsonb path, `Literal` phase, stale continuations stop UI polling, published phase limited to 24 hours, per-poll `pending` metric, shared frontend polling helper tested, coarse percent announcements, no duplicated failure wording, TikTok and YouTube labels.

## Review Triage Log

Four reviewers (blind, edge case, verification gap, intent alignment). Fixed: every item listed in the Spec Change Log. Deferred (deferred-work.md, Story 29.3 section): multi-process scheduler duplication, post-formats not invalidated at publish start, full worker to APScheduler to engine chain test, live Postgres for the new SQL, LinkedIn and Instagram wait refactor. Rejected: "derive_campaign_status returns failed for processing plus failure" (correct: the workers never derive while a leg is in flight, and a real failure is a failure).

## Auto Run Result

Status: done. Backend 2552 passed (was 2513), frontend vitest 613 passed (was 608), `tsc --noEmit` clean, `npm run build` passes. No migration (Alembic head `d3b8f61a2c47`).

## Design Notes

See "Decisions and API Surface (Story 29.3)" in epic-29-context.md.

## Verification

Verified against mocks and fakes only: the engine runs for real over an in-memory leg store (lease, progress, meta keys) on a fake clock; repository SQL is checked by compiling it for the Postgres dialect, never executed against Postgres; APScheduler is mocked; no platform API is called.
