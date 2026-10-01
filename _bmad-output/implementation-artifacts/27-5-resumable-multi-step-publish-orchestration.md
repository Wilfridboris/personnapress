---
title: 'Resumable multi-step publish orchestration'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
context: []
baseline_commit: 'c43c1cc4077f3ded2da43b42a8d7b3932b2a09af'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** X Thread (Story 27.10) will publish an ordered sequence of API calls, but there is no orchestration primitive that records per-step progress or resumes a partly-done publish. A retry today has no way to know which steps already ran, so it would re-post completed steps (double-post) or leave a campaign in an ambiguous state.

**Approach:** Add a reusable resumable-publish engine in `services/publishing.py` that runs an ordered list of named step-calls through the typed dispatch registry (`resolve_step` from Story 27.3), appending a `{step, ref, done_at}` record to `campaign_posts.meta.publish_progress` after each success and skipping any step already present on retry. After the terminal step the engine (not the integration) fetches the permalink and stamps `campaign_posts.status/platform_post_id/permalink/published_at`. Prove it with unit tests using the registered `(x, feed)` step; do not rewire the live dispatcher (Stories 27.9/27.10 consume the engine), mirroring how 27.3 shipped the registry without touching live publishing.

## Boundaries & Constraints

**Always:**
- Resume state lives under exactly one fixed key, `campaign_posts.meta.publish_progress`: an ordered JSON list of `{step, ref, done_at}` records where `done_at` is an ISO-8601 UTC string and `step` names are opaque stable ids.
- Persist a step's record immediately after it succeeds (crash-safe), via SQL `jsonb_set` over `coalesce(meta,'{}')` so other `meta` keys survive; `CampaignPost.meta` has no MutableDict tracking, so never rely on in-place mutation.
- Resolve the step once per `(platform, post_format)` via `resolve_step`, then invoke it once per step-call; the engine (not the integration) fetches the permalink after the terminal step and sets `campaign_posts.status/platform_post_id/permalink/published_at`.
- Validate `content` via `content_schemas.validate_content(post_format, content)` before writing the pending leg.
- Copy discipline: no em-dashes, no double-dashes, no emoji in any string or log.

**Ask First:**
- Placing the engine anywhere other than `services/publishing.py`, or introducing a separate progress/steps table.

**Never:**
- No separate steps table; `publish_progress` in `meta` is the only progress store.
- Do NOT modify `dispatch_publish`, `dispatch_publish_for_platform`, the `_capture_*` helpers, `derive_campaign_status`, or the worker call sites (live wiring is 27.9/27.10); do NOT change `integrations/twitter.py` or the registered step in `publish_dispatch.py`.
- Do NOT write `PublishedPost` from the engine (poll/thread write `campaign_posts` only by design; feed mirroring is the consumer's concern).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Fresh publish, all steps succeed | No prior `publish_progress`; ordered step-calls `[s1, s2]` | s1 then s2 run once each; `publish_progress` = `[{step:s1,ref,done_at},{step:s2,ref,done_at}]` in order; then `status=published`, `platform_post_id`=terminal ref, `permalink` from resolver, `published_at` set | N/A |
| Retry after partial failure | `publish_progress` = `[{step:s1,...}]`; step-calls `[s1, s2]` | s1 skipped (not invoked), its ref reused; s2 runs once; progress appends s2; status flips to `published` | N/A |
| Full resume (all done) | `publish_progress` = `[s1, s2]`; step-calls `[s1, s2]` | No step invoked; status stamped `published` from recorded terminal ref (idempotent) | N/A |
| Step raises mid-sequence | step-calls `[s1, s2]`, s2 raises | s1 progress persisted; status stays `pending`; no published stamp | Re-raise so caller records failure; retry resumes at s2 |
| Unregistered pair | `(platform, post_format)` not in registry | Raises before any step runs; no leg written | Propagate `StepNotRegisteredError` |

</frozen-after-approval>

## Code Map

- `backend/app/services/publishing.py` -- ADD `run_resumable_publish(db, *, campaign_id, client_id, platform, post_format, content, step_calls, permalink_resolver=None)`. Reuse module `utcnow`. Read-only references, DO NOT modify: `derive_campaign_status` (64), `_atomic_dual_write` (189), `dispatch_publish` (936), `dispatch_publish_for_platform` (767). Ensure a `pending` leg exists first (via `upsert_campaign_post`), then run steps, then stamp `published`.
- `backend/app/services/publish_dispatch.py` -- READ-ONLY. `resolve_step` (79), `PublishStepResult` (20), `StepNotRegisteredError` (37), registered `x_feed_step` (92). Engine calls `resolve_step` once and invokes the returned callable per step-call.
- `backend/app/schemas/content_schemas.py` -- READ-ONLY. `validate_content` (124) validates `content` before the pending write.
- `backend/app/db/repositories/campaign_posts.py` -- ADD `set_publish_progress(session, *, campaign_id, platform, post_format, progress, commit=True)` using `sa.update` + `func.jsonb_set(func.coalesce(CampaignPost.meta, text("'{}'::jsonb")), '{publish_progress}', <json>)` and bump `updated_at=utcnow()`. Reuse `get_campaign_post` (78), `upsert_campaign_post` (12).
- `backend/app/db/repositories/models.py` -- READ-ONLY. `CampaignPost.meta` JSONB (no MutableDict), `CampaignPostStatus` (pending/published/failed) (63), `utcnow`.
- `backend/tests/services/test_resumable_publish.py` -- NEW. Engine unit tests (mock `resolve_step`/step callable, mock repo). `backend/tests/services/test_campaign_post_dual_write.py` -- ADD `set_publish_progress` SQL test (compile-and-assert `jsonb_set`, no meta clobber), mirroring the existing compiled-SQL assertion pattern.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/campaign_posts.py` -- add `set_publish_progress` (atomic `jsonb_set` on `meta.publish_progress`, `commit` param mirroring `upsert_campaign_post`) -- the only progress writer.
- [x] `backend/app/services/publishing.py` -- add `run_resumable_publish`: validate content; ensure `pending` leg; resolve step once; per step-call skip-if-present-else-invoke-and-append-and-persist; on terminal success fetch permalink via `permalink_resolver` and upsert `status=published, platform_post_id, permalink, published_at`; re-raise on step error leaving status `pending` -- the resumable orchestration engine.
- [x] `backend/tests/services/test_resumable_publish.py` -- unit-test every I/O Matrix row (append order, resume-skip no double-post, full-resume idempotent stamp, mid-sequence raise leaves pending, unregistered raises) using the `(x, feed)` step.
- [x] `backend/tests/services/test_campaign_post_dual_write.py` -- add compiled-SQL test that `set_publish_progress` emits `jsonb_set` over `coalesce(meta,'{}')` and does not overwrite the whole `meta` column.

**Acceptance Criteria:**
- Given a multi-step publish where every step succeeds, when the engine finishes, then `campaign_posts.meta.publish_progress` is an ordered list of one `{step, ref, done_at}` record per step and the campaign_posts leg is `published` with `platform_post_id` = terminal ref and `permalink`/`published_at` set by the engine.
- Given a publish retried after a mid-sequence failure, when the engine runs again, then it resumes from the first step absent from `publish_progress`, invokes no already-completed step, and produces no duplicate progress record or double-post.
- Given the live publish path, when this story ships, then `dispatch_publish`, the workers, and `derive_campaign_status` are unchanged and the engine is exercised only by tests via the registered `(x, feed)` step.

## Design Notes

- Follows the 27.3 precedent: ship the primitive proven by the reference `(x, feed)` step plus tests; leave the live dispatcher untouched to bound blast radius. Stories 27.9/27.10 pass their poll/thread step-calls into this engine.
- `step_calls` is an ordered list of `{name, kwargs}`; multi-step formats (thread) supply one entry per post, all executed by the single `(platform, thread)` step resolved once. Feed/poll supply one entry.
- Progress persists after each step (not once at the end) so a crash between steps is recoverable; the pending leg carries partial `publish_progress`.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/services/test_resumable_publish.py tests/services/test_campaign_post_dual_write.py` -- expected: engine + progress-writer tests pass.
- `cd backend && python -m pytest tests/` -- expected: no regression (live dispatcher/workers untouched).
- `cd backend && python -c "from app.services.publishing import run_resumable_publish; from app.db.repositories.campaign_posts import set_publish_progress"` -- expected: imports resolve with no circular import.

## Suggested Review Order

**The engine (start here)**

- Entry point: the full resumable flow (validate, resolve, resume, stamp) in one function.
  [`publishing.py:259`](../../backend/app/services/publishing.py#L259)

- Step-plan guardrails: non-empty and unique step names, before any DB write.
  [`publishing.py:312`](../../backend/app/services/publishing.py#L312)

- Resolve the registry step once per `(platform, post_format)`; unregistered raises here.
  [`publishing.py:324`](../../backend/app/services/publishing.py#L324)

- No-clobber core: read the leg first, create pending only when absent, preserve `published_at`.
  [`publishing.py:330`](../../backend/app/services/publishing.py#L330)

- The resume loop: skip-if-recorded else invoke-append-persist per step.
  [`publishing.py:363`](../../backend/app/services/publishing.py#L363)

- Terminal stamp: fault-isolated permalink fetch that never blocks the published status.
  [`publishing.py:385`](../../backend/app/services/publishing.py#L385)

**Progress persistence**

- The sole `publish_progress` writer: `jsonb_set` over `coalesce(meta,'{}')` so sibling meta keys survive.
  [`campaign_posts.py:98`](../../backend/app/db/repositories/campaign_posts.py#L98)

**Tests**

- Happy path: ordered progress append + published stamp.
  [`test_resumable_publish.py:46`](../../backend/tests/services/test_resumable_publish.py#L46)

- Resume: completed step skipped, no double-post.
  [`test_resumable_publish.py:105`](../../backend/tests/services/test_resumable_publish.py#L105)

- Permalink failure still stamps published (fault isolation).
  [`test_resumable_publish.py:375`](../../backend/tests/services/test_resumable_publish.py#L375)

- Compiled-SQL guard: `jsonb_set`/`coalesce`, no whole-`meta` clobber.
  [`test_campaign_post_dual_write.py:102`](../../backend/tests/services/test_campaign_post_dual_write.py#L102)
