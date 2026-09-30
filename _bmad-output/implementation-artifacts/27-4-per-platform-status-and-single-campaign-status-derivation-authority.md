---
title: 'Per-platform status and single campaign-status derivation authority'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
baseline_commit: '36d8baeef3aba323e70c438bf8d1c5e29c1b5000'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-2-dual-write-integrity-and-drift-metric.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-3-per-format-content-schema-registry-and-typed-dispatch-and-step-contract.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A multi-platform publish where some platforms succeed and others fail is labelled `failed`, so a Campaign that partly went live looks like a total failure. Worse, the derivation is duplicated: `workers/publish.py` and `workers/publish_retry.py` each carry their own inline binary (published-or-failed) logic, and they even disagree (retry counts a text-only X success as a failure). There is no `partially_published` state and no single authority for campaign-level status.

**Approach:** Introduce one authority, `derive_campaign_status(results)` in `services/publishing.py`, mapping the per-platform results the orchestrator already produces to `published | failed | partially_published`. Add `partially_published` to the `CampaignStatus` enum and the Postgres enum type. Retire both workers' inline derivations so they call the single deriver. By planning decision the deriver reads the results dict, not `campaign_posts` (leg coverage is still incomplete); moving it to read `campaign_posts` is 27.5's concern.

## Boundaries & Constraints

**Always:**
- `derive_campaign_status(results: Mapping[str, str]) -> CampaignStatus` in `services/publishing.py` is the ONLY place campaign-level publish status is derived. Both `run_publish` and `run_publish_retry` call it; no inline results-dict derivation remains anywhere.
- Success vocabulary is exactly `{"success", "success_text_only", "already_published"}`; `"skipped"` is neutral (a platform with no content for this format, never a destination); every other value (including `"over_limit"` and any error string) is a failure. Rules: all-success -> `published`; all-failed -> `failed`; at least one success and at least one failure -> `partially_published`; nothing accomplished (no successes and no failures, e.g. all skipped or empty) -> `failed` (preserves today's behavior).
- Preserve ALL existing publish side effects. Full-success path still marks the job `complete`, clears `scheduled_at`, and creates the article. The failed/partial path still marks the job `failed` with `error_details=json.dumps(results)` (so failed platforms remain visible for retry), clears `scheduled_at`, and creates NO article. The ONLY new behavior is emitting `partially_published` for runs that previously would have been mislabeled `failed`.
- Add `partially_published` to `CampaignStatus` and to the `campaign_status_enum` Postgres type via a CLI-generated Alembic migration using `op.get_context().autocommit_block()` + `ALTER TYPE campaign_status_enum ADD VALUE IF NOT EXISTS 'partially_published'`; downgrade is a documented no-op (PostgreSQL cannot drop enum values). Never hand-write the revision id.
- Copy discipline on any log line (no em-dashes, no double-dashes, no emoji, no exclamation markers); never log tokens or credentials.

**Ask First:**
- If delivering `partially_published` correctly appears to require writing per-platform legs to `campaign_posts` or rewiring `dispatch_publish` to the step registry, HALT and confirm: that is Story 27.5.
- If avoiding a broken UI appears to require a frontend change beyond the already null-safe badge (i.e. adding a `partially_published` label/variant), HALT: the badge is Story 27.10.

**Never:**
- No `campaign_posts` leg writing, no `meta.publish_progress`, no dispatch/registry rewrite (27.5). No X poll/thread publish steps (27.9/27.10).
- No frontend changes and no API response-schema change (`CampaignResponse.status` is already a free `str`).
- Do not change `update_campaign_status`, `dispatch_publish`, `dispatch_publish_for_platform`, or any integration signature. Do not alter the full-success side effects (job complete, article creation).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| All succeeded | `{"x":"success","linkedin":"success"}` | returns `CampaignStatus.published` | N/A |
| Success variants | `{"x":"success_text_only","linkedin":"already_published"}` | returns `published` | N/A |
| All failed | `{"x":"x returned 401: bad","linkedin":"over_limit"}` | returns `failed` | N/A |
| Mixed | `{"x":"success","linkedin":"boom"}` | returns `partially_published` | N/A |
| Success plus skipped | `{"x":"success","linkedin":"skipped"}` | returns `published` (skipped is neutral) | N/A |
| Failure plus skipped | `{"x":"boom","linkedin":"skipped"}` | returns `failed` | N/A |
| Nothing accomplished | `{"x":"skipped"}` or `{}` | returns `failed` | N/A |
| Retry, text-only success | `{"x":"success_text_only"}` | returns `published` (fixes prior retry divergence) | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py` -- `CampaignStatus` enum (38-43); add `partially_published = "partially_published"` at line 44. `Campaign.status` column (172-175) is the native `campaign_status_enum`; DO NOT change the column definition. `CampaignPostStatus` (62-65) is unrelated per-platform status; not touched here.
- `backend/app/services/publishing.py` -- add `derive_campaign_status`. `dispatch_publish` (889) returns the `results` dict; the full result vocabulary is set across its branches and in `dispatch_publish_for_platform` (720): `success`, `success_text_only` (X image fallback, 968/768), `already_published`, `skipped`, `over_limit`, or an error string (877/886). Deriver is a pure function; add near the other module-level helpers.
- `backend/app/workers/publish.py` -- `run_publish` (114-160). Replace the inline binary derivation (123-125) and its branches: full-success keeps its exact side effects; the else path handles both `failed` and `partially_published`, differing only in the status value written via `update_campaign_status`. Fatal-exception path (149-160) stays `failed`.
- `backend/app/workers/publish_retry.py` -- `run_publish_retry` (17-68). Replace the inline binary derivation (30-32) with the single deriver over `merged`; this also unifies the success vocabulary (previously omitted `success_text_only`).
- `backend/app/db/repositories/campaigns.py` -- `update_campaign_status` (51-63) assigns the raw status string; unchanged, accepts the derived value.
- `backend/alembic/versions/20260727_1930_978fa9606dc3_add_approved_to_roadmap_status.py` -- exact migration template (autocommit_block + `ALTER TYPE ... ADD VALUE IF NOT EXISTS`, downgrade `pass`).
- `backend/app/schemas/campaign.py` -- `CampaignResponse.status: str` (73). Confirms no schema change is needed.
- `frontend/components/ui/StatusBadge.tsx` -- `STATUS_CONFIG` (11-36) and `if (!config) return null` (39-40): an unknown status renders no badge (no crash). Read-only evidence; the `partially_published` label is Story 27.10.
- Tests: `backend/tests/services/test_publishing.py` (publishing-service home; add deriver unit tests), `backend/tests/workers/test_publish_retry.py` and `backend/tests/workers/test_publish_article_hook.py` (update partial-outcome expectations).

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/models.py` -- add `partially_published = "partially_published"` to `CampaignStatus` -- new terminal state.
- [x] `backend/alembic/versions/20260930_1815_be4ddcd305bd_add_partially_published_to_campaign_.py` -- CLI-generated migration (rev `be4ddcd305bd` on head `9b124bc58957`) adding the value to `campaign_status_enum` via autocommit_block + `ALTER TYPE ... ADD VALUE IF NOT EXISTS`; downgrade `pass` -- make the value valid in Postgres.
- [x] `backend/app/services/publishing.py` -- add `derive_campaign_status(results)` implementing the vocabulary and rules above -- the single derivation authority.
- [x] `backend/app/workers/publish.py` -- replace the inline derivation in `run_publish` with a call to `derive_campaign_status`; add the `partially_published` outcome while preserving full-success and failed side effects -- retire duplicate #1.
- [x] `backend/app/workers/publish_retry.py` -- replace the inline derivation in `run_publish_retry` with the single deriver over `merged` -- retire duplicate #2 and unify success vocabulary.
- [x] `backend/tests/services/test_publishing.py` -- unit-test `derive_campaign_status` across every I/O Matrix row.
- [x] `backend/tests/workers/test_publish_retry.py`, `backend/tests/workers/test_publish_article_hook.py` -- update expectations so a partial outcome asserts `partially_published` (not `failed`) and the retry text-only case asserts `published`.

**Acceptance Criteria:**
- Given a multi-platform publish where at least one platform succeeds and at least one fails, when `run_publish` completes, then `campaign.status` is `partially_published` and the job is `failed` with the failed platforms recorded in `error_details` for retry.
- Given campaign-level publish status is needed, when it is computed, then it is computed only by `derive_campaign_status` in `services/publishing.py` and no inline results-dict derivation remains in either worker.
- Given a full-success publish, when `run_publish` completes, then behavior is unchanged (status `published`, job `complete`, article created).
- Given the `campaign_status_enum`, when the migration runs, then `partially_published` is a valid value and downgrade is a documented no-op.

## Design Notes

- Results-sourced (planning decision): `campaign_posts` leg coverage is incomplete today (X/WordPress/WordPress.com/Webflow write no leg even on success; failed legs are never written per 27.2), so the results dict is the only source correct for all platforms now. When 27.5 writes every per-platform leg through the registry, the deriver can read `campaign_id` with only the two worker call-sites changing.
- Transitional UI is deliberate: `StatusBadge` returns null for an unknown status, so a `partially_published` campaign shows no badge until 27.10 adds the label/variant (no crash; matches epic sequencing).
- The retry vocabulary unification is an intentional bug fix: `success_text_only` was treated as a failure in the retry worker only.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/services/test_publishing.py tests/workers/test_publish_retry.py tests/workers/test_publish_article_hook.py` -- expected: deriver + worker tests pass, partial outcomes assert `partially_published`.
- `cd backend && alembic upgrade head` -- expected: enum value added with no error; re-running is a no-op (`IF NOT EXISTS`).
- `cd backend && python -m pytest tests/` -- expected: no regression across the suite.
- `cd backend && python -c "from app.services.publishing import derive_campaign_status; from app.db.repositories.models import CampaignStatus; assert CampaignStatus.partially_published"` -- expected: import and enum member resolve.

## Suggested Review Order

**The single derivation authority**

- Entry point: the one function that maps per-platform results to a campaign status.
  [`publishing.py:64`](../../backend/app/services/publishing.py#L64)

- The result vocabulary the deriver keys off (success set + neutral `skipped`; everything else is failure).
  [`publishing.py:58`](../../backend/app/services/publishing.py#L58)

- The new terminal state added to the enum (and, below, the Postgres type).
  [`models.py:44`](../../backend/app/db/repositories/models.py#L44)

**Retiring the duplicate derivations**

- `run_publish`: inline binary logic replaced by the deriver; full-success side effects preserved, partial now distinct.
  [`publish.py:123`](../../backend/app/workers/publish.py#L123)

- `run_publish_retry`: same replacement over `merged`; unifies success vocabulary (fixes the text-only divergence).
  [`publish_retry.py:30`](../../backend/app/workers/publish_retry.py#L30)

**Making the value valid in Postgres**

- Enum-value add via autocommit_block; downgrade is a documented no-op.
  [`be4ddcd305bd:23`](../../backend/alembic/versions/20260930_1815_be4ddcd305bd_add_partially_published_to_campaign_.py#L23)

**Tests (supporting)**

- Pure-function I/O matrix: every derivation row, plus unknown-string and three-way-mix boundaries.
  [`test_publishing.py:1288`](../../backend/tests/services/test_publishing.py#L1288)

- Worker wiring: partial outcome and full-success-creates-article in `run_publish`.
  [`test_publish_article_hook.py:176`](../../backend/tests/workers/test_publish_article_hook.py#L176)

- Retry wiring: text-only success and partial outcome.
  [`test_publish_retry.py:137`](../../backend/tests/workers/test_publish_retry.py#L137)
