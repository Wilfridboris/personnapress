---
title: 'Story 31.4: AI clip suggestions'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '93036ccb073fe83df65d5806ecbbf5c85ded3e27'
review_loop_iteration: 0
followup_review_recommended: true
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized']
deferred:
  - summary: >-
      Expression index for the jobs lookup by result recording_id (shared with 31.3).
    evidence: |-
      Status polls filter jobs.result->>'recording_id'; needs a migration on the shared jobs table.
    location: >-
      backend/app/services/clipping/suggestion_job.py get_latest_suggestion_job
    severity: medium
  - summary: >-
      In-process BackgroundTask run is lost on restart and recovered only by a user retry.
    evidence: |-
      Same runner as 31.3; a scheduler pick-up of pending jobs changes the shared runner.
    severity: medium
  - summary: >-
      No cancel route for an active suggestion run.
    evidence: |-
      Not in the 31.4 intent; belongs with 31.5 or 31.12 UI.
    severity: low
  - summary: >-
      Nullable client_id inside the usage unique key (same as transcription_usage).
    evidence: |-
      Postgres NULLs are distinct; sums stay correct; fix both tables in 31.11.
    severity: low
  - summary: >-
      Truncated provider replies are not logged with their stop reason.
    evidence: |-
      They go through the one repair and then count as an empty window.
    severity: low
  - summary: >-
      No PostgreSQL or HTTP-level test of migration, constraints, advisory lock, JSONB lookup.
    evidence: |-
      Suite uses fake sessions and compiled SQL, as in 31.2 and 31.3.
    severity: low
  - summary: >-
      No live LLM run; prompt quality unmeasured.
    evidence: |-
      Tests use fake clients only by rule.
    severity: medium
---

# Story 31.4: AI clip suggestions

<intent-contract>

## Intent

**Problem:** A transcribed recording has no way to find its best short moments; users would scrub hours of video.

**Approach:** A `clips` table (designed now for 31.5 to 31.13) plus a durable, deduplicated, resumable `clip_suggestion` job that sends the timed transcript in overlapping token-sized windows to the configured LLM (Anthropic or Gemini), validates strict JSON with Pydantic, and post-validates every candidate in code (word snapping, sentence extension, bounds, overlap dedup, sanitising) before storing `suggested` clips. Routes under `/clients/{client_id}/recordings/{id}`; typed frontend API plus an unmounted status component.

## Boundaries & Constraints

**Always:** tenant isolation (404 for foreign Client, recording or clip; `client_id` in every clip query); the model is never trusted (all times re-derived from the transcript); prompts contain no em-dash and no double-dash and say what a standalone short clip is, give duration bounds, and require times copied from the lines; titles and hooks read naturally for the Client (compact Brand Voice note), but no post copy (31.10); no live LLM in tests; a job always ends `complete` or `failed` (bounded run, stale reaping); cost guard per user per month read through `get_clipping_limits` so 31.11 can make it plan-aware; Paper Style, polite bounded status line, 44px targets, no emoji.

**Block If:** none expected (decisions below are recorded, not escalated).

**Never:** touch `alembic/env.py`; build review/trim UI (31.5), keep-segment logic (31.6), voice-matched post copy (31.10); mount the component on a page (31.12); call an LLM on the request path.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | transcribed recording, LLM returns 3 valid candidates | 3 `suggested` clips ordered by score, job `complete` | none |
| Not transcribed | recording without transcript | 409 `TRANSCRIPT_NOT_READY` | no job, no usage |
| Already running | active job for recording | same job returned, no new task | 202 |
| Cap reached | runs this month >= limit | 422 `SUGGESTION_LIMIT` | plain message |
| LLM unconfigured | selected provider has no key | 503 `SUGGESTIONS_UNAVAILABLE` | none |
| Malformed JSON | first reply not parseable | one repair call; second failure fails that window | job fails only if no window yields a valid candidate |
| Bad items | inverted, out of window, too short/long after snapping, score 120, overlap | item dropped, others kept | none |
| All invalid | no valid candidate anywhere | job `failed`, `no_valid_candidates` with plain message | previous suggestions kept |
| Long transcript | > window budget | overlapping windows, concurrency 3, dedup by overlap keeping higher score, capped per window and overall | none |
| Resume | previous run failed after some windows | new run reuses finished windows with the same plan key | none |

</intent-contract>

## Code Map

- `backend/app/services/transcription/store.py` -- `StoredTranscript.snap_range`, `word_range`, `plain_text_with_times`, `segments[].first_word`; read only.
- `backend/app/db/repositories/source_transcripts.py` -- `load_transcript(db, client_id, recording_id)`.
- `backend/app/services/transcription/job.py` -- pattern for durable job (dedup on start, lost pending, stale reap, `_owns`, `_finish_failed`); mirror, do not import internals.
- `backend/app/services/generation.py:34-37,78` -- `_llm` provider selection by `settings.LLM_PROVIDER`; `_llm_with_retry` for transient errors (reuse).
- `backend/app/integrations/anthropic_client.py:97 _call`, `gemini.py:184 _json_thinking_config` -- add `generate_clip_suggestions(prompt, max_tokens) -> str` to both (parity).
- `backend/app/integrations/generation_prompts.py` -- `build_voice_for_surface(bvp, "instagram")`, `_DEFAULT_VOICE`; add `build_clip_suggestion_prompt` and `build_clip_suggestion_repair_prompt`.
- `backend/app/routers/recordings.py:124-146` -- `_get_owned_client`, `_get_owned_recording`, `_error`, `_user_id` reused by the new router.
- `backend/app/services/clipping_limits.py` -- add suggestion constants and `monthly_suggestion_runs` to `ClippingLimits`.
- `backend/app/db/repositories/models.py` -- add `ClipStatus`, `ClipOrigin`, `Clip`, `ClipSuggestionUsage`.
- `backend/alembic/versions/20261130_1900_f29b5397b2b6_add_source_transcripts.py` -- head; new migration chains after it.
- `backend/app/main.py:16,77` -- register the clips router.
- `frontend/lib/clipping/transcriptionApi.ts`, `components/clipping/TranscriptionStatus.tsx` -- API and status-line patterns to mirror.

## Tasks & Acceptance

**Execution:**
- `backend/app/db/repositories/models.py`, migration `..._add_clips.py` -- `clips` and `clip_suggestion_usage` tables.
- `backend/app/db/repositories/clips.py` -- get/list (score desc), replace suggestions, count.
- `backend/app/services/clipping/` (`suggestion_windows.py`, `suggestion_validation.py`, `suggestion_llm.py`, `suggestion_usage.py`, `suggestion_job.py`) -- windowing, schema plus post-validation, provider adapter, cost guard, durable job.
- `backend/app/integrations/{anthropic_client,gemini,generation_prompts}.py` -- prompt builders and parity calls.
- `backend/app/routers/clips.py`, `backend/app/schemas/clip.py`, `backend/app/workers/clip_suggestions.py`, `backend/app/main.py` -- routes and worker.
- `frontend/lib/clipping/clipsApi.ts`, `frontend/components/clipping/ClipSuggestionStatus.tsx` -- API and status component.
- Tests: `tests/services/test_clip_suggestion_windows.py`, `test_clip_suggestion_validation.py`, `test_clip_suggestion_job.py`, `tests/routers/test_clips_router.py`, `__tests__/lib/clipping/clipsApi.test.ts`, `__tests__/components/clipping/ClipSuggestionStatus.test.tsx`.

**Acceptance Criteria:**
- Given a completed transcript, when the job runs, then each stored clip is `suggested`, `origin=suggested`, linked to the recording, with snapped start and end inside 15 to 90 seconds (config), title, hook, score 0 to 100 and a one-sentence reason.
- Given both providers configured in turn with fake clients, when the job runs, then identical clips result.
- Given a new successful run, when it stores, then earlier `suggested` clips of origin `suggested` are replaced; accepted, discarded and manual clips stay and are not re-suggested over.
- Given GET routes, when called by another user, then 404.

## Design Notes

Decisions (recorded in epic context "Decisions and API Surface (Story 31.4)"): clip routes live in `app/routers/clips.py` with the recordings prefix; `video_media_item_id` is a plain nullable UUID (29.2 Video Asset table is not on this branch; 31.9 adds the FK); export state is `export_state` + `export_stale` columns plus `export` JSON; usage is a small `clip_suggestion_usage` table charged when a run starts.

## Verification

**Commands:**
- `backend: .venv python -m pytest -q` -- expected: all pass (2517 + new).
- `frontend: npx vitest run`, `npx tsc --noEmit`, `npm run build` -- expected: green.

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 21: (high 0, medium 7, low 14)
- defer: 7: (high 0, medium 3, low 4)
- reject: 4: (high 0, medium 0, low 4)
- addressed_findings:
  - `[medium]` `[patch]` Timeout while a shielded window commit runs: the failure path now waits for in-flight commits before using the session (test added).
  - `[medium]` `[patch]` Parallel starts could pass the monthly check together: per-user transaction advisory lock before check and count.
  - `[medium]` `[patch]` Status read reaped only stale runs: it now also fails a pending run that never started, under a row lock (no overwrite of a run completing).
  - `[medium]` `[patch]` Retry after `no_valid_candidates` reused empty windows: only runs that failed on our side resume.
  - `[medium]` `[patch]` Resuming a failed run cost a new run and was blocked at the limit: up to 3 resumes in a row are free; Try again stays at the limit.
  - `[medium]` `[patch]` Words before the first segment were never sent to the model.
  - `[medium]` `[patch]` Cost guard, latest-job SQL scope, and clip cap had no tests: added usage, SQL-compile and cap tests.
  - `[low]` `[patch]` Plan key now includes provider and Brand Voice note; latest-job lookup is tenant-scoped; job row locked on run start and finish; window writes stop after a failed commit.
  - `[low]` `[patch]` `clip_limit` failure with its own message; overlong title or hook truncated instead of dropped; unknown `LLM_PROVIDER` is "not configured"; `snap_range` used for snapping.
  - `[low]` `[patch]` CHECK constraints on clips (status, origin, range, score); prompt length caps read from the validator constants; "No suggested clips left to review."; `suggestions_available` hides the start when the provider is not configured; refusal path commit asserted; frontend backoff and unmount tests.
  - Rejected: strict whole-reply schema (tolerant extraction plus per-item validation is the recorded decision), bounds as runtime settings (config module constants), sibling router module (same prefix and helpers), whole run failing on one provider error (recorded decision: the retry resumes).

## Auto Run Result

Status: done

- Summary: `clips` table and repository, durable deduplicated resumable `clip_suggestion` job with token-sized overlapping windows, bounded concurrency, strict per-item Pydantic validation with one repair request, word snapping, sentence extension, bounds, overlap dedup and sanitising; Anthropic and Gemini parity; monthly run cost guard; four tenant-scoped routes; typed frontend API and an unmounted status component.
- Files: backend `alembic/versions/20261130_1743_d48f16ca405d_add_clips_and_clip_suggestion_usage.py`, `app/db/repositories/{models.py,clips.py}`, `app/services/clipping/{__init__,suggestion_windows,suggestion_validation,suggestion_llm,suggestion_usage,suggestion_job}.py`, `app/services/clipping_limits.py`, `app/integrations/{generation_prompts,anthropic_client,gemini}.py`, `app/routers/clips.py`, `app/schemas/clip.py`, `app/workers/clip_suggestions.py`, `app/main.py`; tests `tests/services/test_clip_suggestion_{windows via validation,validation,job,usage}.py`, `tests/routers/test_clips_router.py`, `tests/db/test_clips_repository.py`; frontend `lib/clipping/clipsApi.ts`, `components/clipping/ClipSuggestionStatus.tsx`, `__tests__/components/clipping/ClipSuggestionStatus.test.tsx`.
- Review: 21 patches applied (0 high, 7 medium, 14 low), 7 deferred (in `deferred-work.md`), 4 rejected. Follow-up review recommended: true (score 3 x 7 + 14 = 35).
- Verification: backend pytest whole tree 2603 passed, 0 failed (was 2517); frontend vitest 807 passed, 0 failed (was 795); `npx tsc --noEmit` clean; `npm run build` passed.
- Residual risks: no live LLM or PostgreSQL run; in-process job runner.
