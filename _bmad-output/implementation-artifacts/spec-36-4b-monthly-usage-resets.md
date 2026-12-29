---
title: 'Monthly plan usage starts again each month'
type: 'bugfix'
created: '2026-12-28'
status: 'in-review'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; found while planning 36-4, Boris delegated decisions for Epic 36 on 2026-12-28">

## Intent

**Problem:** Plans are sold per month, but `campaigns_used`, `roadmaps_used` and `image_gen_used` only ever go up. A paying Starter customer is blocked for good after 10 Campaigns.

**Approach:** The counters start at 0 when Stripe reports a new billing period, and when a trial becomes a paid plan. Existing customers get the right count for their current period once, by migration.

## Boundaries & Constraints

**Always:** Reset only when the period start moves forward. The same webhook twice, or an older one arriving late, resets nothing. The Subscription row is locked, so a Campaign made at that moment is not lost.

**Ask First:** nothing.

**Never:** No change to limits, prices or Stripe settings. No reset when a customer changes plan inside a period. The trial keeps one allowance for its whole length.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Renewal | Period start later than stored | Three counters at 0 | N/A |
| Same event again | Same period start | Unchanged | N/A |
| Late old event | Earlier period start | Counters and period unchanged | Logged |
| Upgrade in the period | Same start, other plan | Counters kept | N/A |
| Trial to paid | Status trialing or expired to active | Counters at 0 | N/A |
| Payment failed at renewal | past_due with a new period | Counters at 0; the plan block still applies | N/A |
| Existing customers | Migration | Campaigns and week plans counted from the current period start, never above the stored number; images kept | No period start: unchanged |

</frozen-after-approval>

## Code Map

- `backend/app/services/subscription_service.py` -- webhook 528-640 (period at 614-619), counters 165-340
- `backend/app/db/repositories/models.py:95-105` -- Subscription
- Tests: look for the existing Stripe webhook tests under `backend/tests`

## Tasks & Acceptance

**Execution:**
- [ ] `backend/app/services/subscription_service.py` -- the reset rule in one function used by every place that stores a period
- [ ] `backend/alembic/versions/` -- data migration made with `alembic revision -m`
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given a Starter customer with 10 of 10 used, when their plan renews, then they can create a Campaign.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "subscription or stripe or webhook or limit"` -- expected: all pass

## Suggested Review Order

**Counting**

- Usage belongs to the current period
  [`subscription_service.py:666`](../../backend/app/services/subscription_service.py#L666)

- Existing counters move over
  [`20261228_1421_09055409acd5_count_plan_usage_for_the_current_period_.py:46`](../../backend/alembic/versions/20261228_1421_09055409acd5_count_plan_usage_for_the_current_period_.py#L46)

**Tests**

- The migration
  [`test_usage_counter_migration.py:52`](../../backend/tests/test_usage_counter_migration.py#L52)
