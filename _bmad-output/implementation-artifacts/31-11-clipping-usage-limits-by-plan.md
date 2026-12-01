---
title: 'Story 31.11: Clipping usage limits by plan'
type: 'feature'
created: '2026-12-01'
status: 'in-progress'
review_loop_iteration: 0
followup_review_recommended: false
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