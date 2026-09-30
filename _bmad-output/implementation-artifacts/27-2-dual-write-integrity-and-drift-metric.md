---
title: 'Dual-write integrity and drift metric'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
baseline_commit: 'c11cf517c87d51ed2a1def2eda8ad868c235a327'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 27.1 wired the `campaign_posts` dual-write as two independent self-committing upserts (`upsert_published_post` commits, then `upsert_campaign_post` commits). If the second write fails after the first commits, the two tables silently half-write and the drift is invisible until Epic 30's contract migration. There is also no metric that counts divergence, and the transitional `PublishedPost` semantics for non-`published` legs are undocumented.

**Approach:** Make the two writes atomic at the capture chokepoint (one transaction, both-or-neither), keep a hardened divergence log with reconcile context for the residual case, explicitly define which `PublishedPost` legs are written per per-platform status, and add a `campaign_posts`-vs-`PublishedPost` drift metric (count + diverging keys) surfaced through a structured log line.

## Boundaries & Constraints

**Always:**
- Make the dual-write atomic: at each capture site the `PublishedPost` insert and the `campaign_posts` upsert commit together in ONE transaction, or neither persists. Achieve this by adding a `commit: bool = True` parameter to `upsert_published_post` and `upsert_campaign_post` (default `True` preserves every existing caller); when `False` the function executes its statement but does NOT commit and does NOT rollback (the caller owns the transaction boundary).
- On a failure of the atomic commit, roll back both writes and log ONE divergence line carrying enough to reconcile: `campaign_id`, `platform`, `post_format`, `platform_post_id`, `permalink`. The publish result must be unchanged (capture stays best-effort and never raises).
- No tokens, credentials, or access-token values in any log line added or touched here (the divergence and drift logs log only ids/permalinks/counts).
- Define and apply the transitional `PublishedPost` dual-write semantics per per-platform status: a `published` leg writes BOTH `PublishedPost` and a `published` `campaign_posts` row; a `pending` or `failed` leg writes NEITHER a `PublishedPost` row (it records successes only) nor a `published` `campaign_posts` row; a `partially_published` campaign applies this per leg (only its published legs get a `PublishedPost` row). Document this in Design Notes and encode it as the capture-path invariant (the capture path only ever writes a `published` result).
- Drift definition: over `(campaign_id, platform)`, a pair is in drift when a `published` `campaign_posts` row exists with no matching `PublishedPost` row, OR a `PublishedPost` row exists with no matching `published` `campaign_posts` row, OR both exist but `platform_post_id` differs. The metric reports the integer count; a detail helper returns the diverging `(campaign_id, platform, reason)` rows. Non-`published` `campaign_posts` legs (no `PublishedPost`) are agreement, never drift.
- Reuse the existing `logging.getLogger(__name__)` convention in `services/publishing.py`; compute drift with server-side SQL (a FULL OUTER JOIN on `(campaign_id, platform)`), not per-row Python loops.

**Ask First:**
- If a reviewer wants drift surfaced as an HTTP endpoint or a scheduled periodic evaluator (beyond a callable + structured log line), HALT and confirm scope before adding it.

**Never:**
- Do NOT introduce `derive_campaign_status` or the single-derivation-authority retirement (Story 27.4), the content-schema registry / typed dispatch (27.3), resume progress in `meta` (27.5), or any X/Twitter publish capture (27.9/27.10).
- Do NOT repoint or drop `PublishedPost`, and do NOT touch any analytics reader (`services/analytics.py`, `workers/analytics.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, `db/repositories/post_metrics.py`) — all Epic 30.
- Do NOT add a new enum value or a DB migration. `partially_published` is a campaign-level state introduced in 27.4; here it is only DEFINED for dual-write semantics, not implemented. No frontend changes.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Atomic dual-write success | A publish records a success for `(campaign, platform)` | Both `PublishedPost` and a `published` `campaign_posts` row committed in one transaction | N/A |
| campaign_posts write fails | The `campaign_posts` statement errors before the shared commit | Transaction rolled back so NEITHER row persists; one divergence line logged with campaign_id/platform/post_format/platform_post_id/permalink; publish result unchanged | Logged + swallowed, never raises |
| Pending/failed leg | A leg is not successfully published | No `PublishedPost` row and no `published` `campaign_posts` row written by the capture path | N/A |
| Drift metric steady state | Dual-write ran with no injected fault | Drift count reads `0` | N/A |
| Drift metric with fault | A `published` `campaign_posts` row has no matching `PublishedPost` (or ids differ) | Count includes that `(campaign_id, platform)`; detail helper names it with a reason | N/A |
| No-token guarantee | Any divergence/drift log fires | Log line contains ids/permalinks/counts only, never a token or credential | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/published_posts.py` -- `upsert_published_post` (12): self-committing insert on `ON CONFLICT (campaign_id, platform)`. ADD `commit: bool = True`; when `False`, execute only (no commit, no rollback). `get_published_posts_for_campaign` (55): reader, DO NOT change.
- `backend/app/db/repositories/campaign_posts.py` -- `upsert_campaign_post` (12): self-committing upsert on `ON CONFLICT (campaign_id, platform, post_format)`. ADD `commit: bool = True` with identical semantics. ADD `count_publish_drift(session) -> int` and `list_publish_drift(session) -> list[...]` here (FULL OUTER JOIN of published `campaign_posts` vs `PublishedPost` on `(campaign_id, platform)`).
- `backend/app/services/publishing.py` -- `_capture_meta_post` (138) and `_capture_linkedin_post` (201): TODAY call `upsert_published_post` (commits) then a nested try around `upsert_campaign_post` (commits) with a warning log. REPLACE each with an atomic block: both upserts with `commit=False`, then one `await db.commit()`; on exception `await db.rollback()` + divergence log + swallow. `_resolve_platform_content` (106): content resolver, reuse unchanged. `logger` (36). ADD `evaluate_publish_drift(session)` that calls the repo helpers, logs a structured `publish_drift` line (count only), and returns the count + diverging keys.
- `backend/app/db/repositories/models.py` -- `PublishedPost` (292) `UNIQUE(campaign_id, platform)`, text `platform`; `CampaignPost` (~327) `status` enum `pending|published|failed`, text `platform`, `platform_post_id`. Drift join keys and status filter.
- `backend/app/workers/publish.py` -- `run_publish` (114) results-dict status derivation. DO NOT change (27.4).
- `backend/tests/services/test_campaign_post_dual_write.py` -- existing dual-write tests patch `app.services.publishing.upsert_published_post` / `upsert_campaign_post` and assert two calls + fault isolation. UPDATE to the single-commit atomic path (both still called; assertions must tolerate `commit=False`).
- `backend/tests/services/test_published_posts_capture.py`, `backend/tests/test_linkedin_metrics.py` -- capture tests asserting `upsert_published_post` call args; UPDATE any exact-kwargs assertion for the added `commit` kwarg.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/published_posts.py` -- add `commit: bool = True` to `upsert_published_post` (execute-only when `False`, no commit/rollback) -- enables an atomic multi-write transaction.
- [x] `backend/app/db/repositories/campaign_posts.py` -- add `commit: bool = True` to `upsert_campaign_post`; add `count_publish_drift` + `list_publish_drift` server-side SQL helpers -- atomic write support + the drift metric core.
- [x] `backend/app/services/publishing.py` -- refactor both capture functions to the atomic both-or-neither commit with a reconcile-context divergence log; add `evaluate_publish_drift` that logs a token-free `publish_drift` line and returns count + keys -- integrity + observability.
- [x] `backend/tests/` -- cover every I/O & Edge-Case Matrix row (atomic success, rolled-back half-write, pending/failed no-write, drift zero in steady state, drift counted on injected fault incl. id mismatch, no-token log assertion) and update the existing capture/dual-write tests for the atomic single-commit path.

**Acceptance Criteria:**
- Given a publish records a success, when capture runs, then the `PublishedPost` and `campaign_posts` rows are committed in one transaction and a forced `campaign_posts` failure leaves neither row and logs a reconcile-context divergence line while the publish result is unchanged.
- Given per-platform statuses `pending`/`failed` (and the campaign-level `partially_published` defined for 27.4), when capture runs, then only `published` legs write a `PublishedPost` row and the semantics are documented and applied consistently.
- Given dual-write has been running, when `evaluate_publish_drift` is called, then it returns the count of `(campaign_id, platform)` pairs that disagree on published result, reads zero in steady state with no injected fault, and its log line carries no tokens or credentials.

## Design Notes

- Atomicity is the primary integrity mechanism; the divergence log is the residual safety net for the case where the shared commit itself fails (both rows roll back, so `campaign_posts` and `PublishedPost` still agree — no drift — but the live post is uncaptured, which the log surfaces).
- Transitional `PublishedPost` semantics (the AC #2 contract): `PublishedPost` records successes only, so it is written for a `published` leg and omitted for `pending`/`failed`; a `partially_published` campaign writes `PublishedPost` rows for exactly its published legs. The drift metric's `status='published'` filter on `campaign_posts` is what makes a legitimately non-published leg count as agreement rather than drift.
- Drift SQL shape (Phase 1 has one `feed` published row per pair):
  `published feed campaign_posts (campaign_id, platform, platform_post_id)` FULL OUTER JOIN `PublishedPost (campaign_id, platform, platform_post_id)` ON the two key columns; a pair is drift when either side is NULL or the two `platform_post_id`s differ.
- The drift comparison is scoped to `post_format='feed'` (review-hardened): feed is the only format mirrored into `PublishedPost` (which is per-platform, no `post_format`). Non-feed published legs, i.e. X poll/thread from Stories 27.9/27.10, are written to `campaign_posts` only and have no `PublishedPost` counterpart by design; without the feed scope they would report false `missing_published_post` drift and break the Epic 30 gate. Scoping keeps the metric measuring exactly the dual-written set.
- `commit=False` deferral keeps the repos reusable for the multi-step atomic writes Story 27.5 will need; default `True` means no existing caller changes behavior.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/ -k "dual_write or drift or capture"` -- expected: all pass, including the new atomicity, semantics, and drift cases.
- `cd backend && python -m pytest tests/` -- expected: no regression in the existing publishing/LinkedIn-metrics capture tests after the `commit` kwarg + atomic refactor.

## Suggested Review Order

**Atomic dual-write integrity (start here)**

- Entry point: both upserts run commit=False under one shared commit; rollback + token-free divergence log on failure.
  [`publishing.py:142`](../../backend/app/services/publishing.py#L142)

- The deferred-commit primitive the atomicity rests on: commit=False executes only, no commit/rollback.
  [`published_posts.py:55`](../../backend/app/db/repositories/published_posts.py#L55)

- Same deferred-commit branch mirrored on the campaign_posts upsert.
  [`campaign_posts.py:67`](../../backend/app/db/repositories/campaign_posts.py#L67)

- Both capture chokepoints now call the atomic writer instead of two sequential commits.
  [`publishing.py:225`](../../backend/app/services/publishing.py#L225)

**Drift metric**

- FULL OUTER JOIN of published feed campaign_posts vs PublishedPost, scoped to the dual-written set only.
  [`campaign_posts.py:131`](../../backend/app/db/repositories/campaign_posts.py#L131)

- Drift predicate: unmatched key on either side or IS DISTINCT FROM platform_post_id.
  [`campaign_posts.py:171`](../../backend/app/db/repositories/campaign_posts.py#L171)

- Count and reasoned-detail helpers over the shared join.
  [`campaign_posts.py:181`](../../backend/app/db/repositories/campaign_posts.py#L181)

- Service entry: logs one token-free `publish_drift count=N` line, returns count + diverging keys.
  [`publishing.py:289`](../../backend/app/services/publishing.py#L289)

**Tests (supporting)**

- Repo-level contract: commit=False must defer commit (pins the both-or-neither guarantee).
  [`test_dual_write_integrity_and_drift.py:301`](../../backend/tests/services/test_dual_write_integrity_and_drift.py#L301)

- Rollback + one reconcile-context divergence line, no partial commit, on a campaign_posts failure.
  [`test_dual_write_integrity_and_drift.py:81`](../../backend/tests/services/test_dual_write_integrity_and_drift.py#L81)

- Compiled-SQL shape pinned: FULL OUTER JOIN, IS DISTINCT FROM, both keys, status='published', post_format='feed'.
  [`test_dual_write_integrity_and_drift.py:185`](../../backend/tests/services/test_dual_write_integrity_and_drift.py#L185)
