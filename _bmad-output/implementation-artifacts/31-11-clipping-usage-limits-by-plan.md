---
title: 'Story 31.11: Clipping usage limits by plan'
type: 'feature'
created: '2026-12-01'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: false
baseline_revision: '14b2b35'
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** Every user gets the same placeholder clipping allowances (20 hours of transcription, 100 suggestion runs, 4 hour recordings), so transcription and LLM cost is not bounded by what a plan pays, and a refusal says nothing about the plan, the reset, or how to upgrade.

**Approach:** One per-tier clipping config next to `PLAN_LIMITS`, resolved from the subscription in `subscription_service` and returned by `get_clipping_limits` (so every clipping route picks it up), race-safe reservation of a recording's duration at transcription start, plain refusals with an upgrade link, a usage route and a small usage component.

## Boundaries & Constraints

**Always:** month boundaries in UTC; only successful transcription is charged; check and reservation under the per-user advisory lock; no em-dash, double-dash, emoji or exclamation marks in copy; Paper Style, 44px targets, WCAG AA; icons from `lucide-react` only; `boundaries.test.ts` stays green; numbers live in one place (`app/core/constants.py`).

**Block If:** none (unattended; decisions recorded below).

**Never:** build cloud export or cloud mode (31.13, 31.14); add a page; touch `alembic/env.py`; env overrides (other plan limits have none).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Trial user | status `trialing` | trial allowances | none |
| Lapsed | `canceled`, `expired`, `trial_expired`, `unpaid`, `incomplete_expired`, or `trialing` past its end | zero minutes and runs, 60 min recordings | refusal names the lapse and links to choose a plan |
| Past due | `past_due` | starter allowances (matches other limits) | none |
| Unknown tier | `active` with unrecognised `plan_tier` | starter allowances, warning logged | none |
| No subscription row | none | starter allowances (matches other limits) | none |
| Plan lookup fails | DB error in lookup (inside a savepoint) | `unverified` tier: zero minutes and runs | refusal: "could not check your plan", try again |
| Two starts, one slot | used + reserved + needed > limit for the second | second refused `TRANSCRIPTION_LIMIT` | 422 with detail |
| Job fails or is reaped | job `failed` | its reservation released, nothing charged | none |
| Plan change mid-month | new tier | new allowance applies at once against usage already recorded | none |

</intent-contract>

## Code Map

- `backend/app/core/constants.py` -- `PLAN_LIMITS` (starter 2 clients, agency 20); add `CLIPPING_PLAN_LIMITS`.
- `backend/app/services/subscription_service.py` -- status/tier handling; add `resolve_clipping_tier(sub, now)` and `get_clipping_tier(db, user_id)`.
- `backend/app/services/clipping_limits.py` -- `ClippingLimits`, `get_clipping_limits` (called by every route).
- `backend/app/services/transcription/usage.py` -- allowance check, usage queries; add reservations.
- `backend/app/services/transcription/job.py:193` `start_transcription` -- lock, check, reserve.
- `backend/app/services/clipping/suggestion_job.py:280` -- suggestion cap message.
- `backend/app/routers/recordings.py`, `clips.py` -- `_error`, start error mapping; add `/clipping/usage` route in a new router.
- `frontend/components/clipping/OpenRecording.tsx`, `TranscriptionStatus.tsx`; `frontend/lib/clipping/` APIs.

## Tasks & Acceptance

**Execution:**
- `backend/app/core/constants.py` -- `CLIPPING_PLAN_LIMITS` per tier with reserved cloud fields.
- `backend/app/services/subscription_service.py` -- tier resolution and fail-closed lookup.
- `backend/app/services/clipping_limits.py` -- plan-aware `get_clipping_limits`.
- `backend/app/services/clipping/usage_limits.py` -- messages, reservation, usage summary.
- `backend/app/services/transcription/job.py`, `suggestion_job.py` -- lock, reserve, refusal detail.
- `backend/alembic/versions/*_31_11_usage_keys.py` -- usage key fix.
- `backend/app/routers/clipping_usage.py` -- `GET /clipping/usage`.
- `frontend/lib/clipping/usageApi.ts`, `frontend/components/clipping/ClippingUsage.tsx` -- usage API and component; OpenRecording and TranscriptionStatus notices.
- tests for each.

**Acceptance Criteria:**
- Given the tiers, when limits are defined, then each tier has monthly transcription minutes, maximum recording duration and monthly suggestion runs in one config, enforced through `subscription_service`.
- Given a user at the limit, when they start a transcription, then it is refused server-side with the limit, the usage, the reset date and a link to choose a plan, and usage is shown by the usage component.
- Given a failed transcription, when usage is counted, then nothing is charged and its reservation is released.

## Spec Change Log

## Review Triage Log

Pass 1 (2026-12-01; blind hunter, edge case hunter, verification gap, run together on `git diff 14b2b35..HEAD`). intent_gap 0; bad_spec 0; patch 27 (high 4, medium 12, low 11); defer 7 (medium 3, low 4); reject 4 (low 4).
- Patched (high): migration DELETE could keep a different row than the UPDATE summed into (keeper now by id only); upload plan and reopen of an existing recording were blocked by a later downgrade or failed lookup (plan maximum now applies to new recordings only, server and browser); `incomplete` and `paused` statuses got paid allowances (now lapsed); refusal detail and its parser were untested end to end (router, job and `apiErrorFromBody` tests added).
- Patched (medium): usage notice counted a running recording's own reservation; misleading "did not start" wording on create for unverified plans; DURATION_LIMIT on an unread plan said to upgrade; reset date shown for lapsed and unverified refusals; second plan lookup on refusal could name another plan (limits carried on the allowance); stale refusal kept beside a load error; reset date shown twice; upgrade link on an unread plan; "used all 0 runs" and "all 1 runs" wording; trialing row without an end date treated as a trial; usage notice route tests; starter-tier duration test.
- Patched (low): tz conversion of a non-UTC `now`; `max_recording_minutes` None meant 0; meter thresholds ignored `near_limit_share`; allowance line stale after opening and silent for lapsed; usage notice outside a live region; trial wording implied one recording; truncated status line; per-Client recordings not shown; unused `LIMIT_MESSAGE`, import order, pass-through `_span`, untyped `now`; private `_user_id` import across routers; route auth test now checks the dependency; cost note 0.60 vs 0.58 and a test including suggestion cost.
- Deferred (see `deferred-work.md`): real Postgres run of the migration; nullable `client_id` enforcement; owner confirmation of the numbers; mounting in 31.12; lapsed vs unverified in the suggestion status route; month-end charge timing; a test for clearing a refusal on a load error.
- Rejected: reservation cutoff keyed on job creation (a healthy run ends inside the 60 minute window: 5 minutes pending plus 45 minutes run bound, now asserted by a test); "no row is starter" (matches every other plan limit and signup always creates a row); re-chain note on `down_revision` (branch convention used by every Epic 31 migration); model and migration disagreeing below Postgres 15 (autogenerate does not compare that dialect option; added to the live verification item instead).

## Design Notes

See "Decisions and API Surface (Story 31.11)" in `epic-31-context.md`.

## Verification

**Commands:**
- `backend: python -m pytest -q` -- all pass
- `frontend: npx vitest run`, `npx tsc --noEmit`, `npm run build` -- all pass

## Auto Run Result

Status: in-progress (part 1 committed: backend complete and green).

Done in part 1: per-tier config `CLIPPING_PLAN_LIMITS` (placeholders, reasoning in `epic-31-context.md`), tier resolution and fail-closed lookup in `subscription_service`, plan-aware `get_clipping_limits`, race-safe check and reservation at transcription start (per-user lock, `jobs.result.reserved_seconds`, released on success or failure or by the stale sweep), plan suggestion caps, plain refusals with `detail.upgrade_url`, `usage_notice` on recording create, `GET /api/v1/clipping/usage`, migration `b5d1e8f04a62` (usage keys), 38 new backend tests. Backend suite 3494 passed, 0 failed. Frontend untouched (suites unchanged).

Remaining (part 2): `frontend/lib/clipping/usageApi.ts`; `frontend/components/clipping/ClippingUsage.tsx` (text plus native meter with accessible name, near-limit and at-limit states, upgrade link to `/account#choose-plan`); remaining allowance and `usage_notice` in `OpenRecording`; refusal message, reset and upgrade link in `TranscriptionStatus` (and `ClipSuggestionStatus`) from `error.detail`; clipping allowances on the account plan picker and pricing page from one shared config; frontend tests; full suites, `tsc`, `npm run build`; the review step; deferred-work entries.
Final (part 2 and review, 2026-12-01): status done. Frontend usage API and component, OpenRecording, TranscriptionStatus and ClipSuggestionStatus surfacing, plan picker and pricing lines from one config checked against `shared/fixtures/plans/clipping_allowances.json`, migration safe below Postgres 15, review fixes. Backend 3505 passed, frontend 1178 passed, `tsc` clean, `npm run build` passes. Commits: `def6c07` (part 1), `719cb7a` (part 2), final commit on top.