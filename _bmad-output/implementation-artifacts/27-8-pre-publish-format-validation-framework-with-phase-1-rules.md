---
title: 'Pre-publish format validation framework with Phase 1 rules'
type: 'feature'
created: '2026-10-01'
status: 'done'
review_loop_iteration: 0
baseline_commit: 'b9de48215c00527ec66a9da65b6976a548afc6fe'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-3-per-format-content-schema-registry-and-typed-dispatch-and-step-contract.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The content-schema registry (27.3) validates only shape and types; nothing enforces the format business rules, and the generation step (27.7) deliberately deferred them. A user can reach the Approval Gate and attempt a publish with a thread post over X's 280 limit, or a poll with the wrong option count or no duration, and today that only surfaces as an opaque failure at publish time (or not at all, since live thread/poll publishing arrives in 27.9/27.10).

**Approach:** Add one reusable backend validation authority that reads a post's `(platform, post_format, content)` and returns plain-language violation messages for the Phase 1 rules. Surface it non-destructively on the review endpoint so the Approval Gate shows inline feedback, and enforce it as a hard gate on the publish and schedule endpoints (block with a clear 422) so an invalid Campaign can never reach a platform. One authority, read for review and enforced at publish.

## Boundaries & Constraints

**Always:**
- New module `backend/app/services/pre_publish_validation.py` is the single authority. It imports `over_limit` and `HARD_LIMITS` from `app.services.platform_limits` (never hardcode 280) and `parse_content`/`CONTENT_SCHEMAS` from `app.schemas.content_schemas`.
- Phase 1 rules, exactly these: THREAD = each post within X's per-post limit (`over_limit("x", post.text) == 0`); POLL = `2 <= len(options) <= 4` and a present, positive `duration_minutes`. Shape/type integrity stays owned by the 27.3 registry; this layer adds only the business rules above.
- Validation messages are plain language naming the constraint, with no em-dashes, no double-dashes, no emoji, no raw API error codes or field paths. Examples: "Thread post 3 is over the 280 character limit for X.", "A poll needs between 2 and 4 options.", "A poll needs a duration."
- Review surface: extend the `GET /campaigns/{id}/post-formats` response so each leg carries an optional `validation: {valid: bool, messages: list[str]}`. Additive only, mirroring how 27.7 added `content`/`status`/`job_id`.
- Publish enforcement: `publish_campaign_now` and `schedule_campaign_publish` call the authority before dispatching/scheduling any work; on any violation raise `HTTPException(422, detail={"error": {"code": "FORMAT_VALIDATION_FAILED", "message": <summary>, "violations": [{platform, post_format, messages}]}})` and dispatch nothing.
- Route all new/changed frontend UI through `/web-uiux-architect` (user instruction). Reuse the existing inline-error idiom (`text-danger`, `role="alert"`, `aria-live="polite"`); status/format conveyed by text not color alone; Lucide icons only, never emoji.

**Ask First:**
- Enforcing any rule beyond the three above (e.g. per-option character length, feed over-limit becoming a hard block, non-X thread/poll).
- Changing the 27.3 registry shapes or bumping `CONTENT_SCHEMA_VERSION`.
- Adding a DB column or Alembic migration (current design needs none).

**Never:**
- Do NOT change feed publishing behavior: the existing informational `over_limit` checks in `dispatch_publish` / `dispatch_publish_for_platform` stay as-is, and feed produces no Phase 1 violations here.
- Do NOT add validation to the approve endpoint (approval stays a status-only transition); do NOT rewire `dispatch_publish`, the workers, `derive_campaign_status`, or `run_resumable_publish` internals.
- Do NOT add editable thread/poll editors or a rich Approval-Gate preview (27.11), nor any real poll/thread publish step (27.9/27.10). Validation operates on the read-only draft content only.
- Do NOT duplicate the rule logic in TypeScript; the frontend consumes `validation` from the review query and does not re-derive the rules.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Valid thread | X leg `thread`, all posts within 280 | `validate_post` returns `[]`; review `validation.valid=true`; publish proceeds | N/A |
| Over-limit thread post | one post `over_limit("x",..)>0` | one message naming the post index and the 280 limit; review `valid=false`; publish raises 422 | 422, dispatch nothing |
| Poll too few/many options | `len(options)` 1 or 5 | message "A poll needs between 2 and 4 options."; `valid=false`; publish raises 422 | 422 |
| Poll missing duration | `duration_minutes` absent / None / <= 0 | message "A poll needs a duration."; `valid=false`; publish raises 422 | 422 |
| Multiple violations one poll | 5 options and no duration | both messages returned for that leg | 422 listing both |
| Feed leg | `feed` content any length | no Phase 1 violation (`valid=true`) regardless of length | N/A |
| Empty / drafting / unregistered leg | content `{}` or job in flight | not-yet-draftable: `valid=true`, no messages (shape/registry owns that); this layer never raises for it | no raise here |

</frozen-after-approval>

## Code Map

Backend:
- `backend/app/services/pre_publish_validation.py` -- NEW. `validate_post(platform, post_format, content) -> list[str]` (per-leg rules) and `validate_campaign_for_publish(db, campaign_id) -> list[{platform, post_format, messages}]` (aggregate over all legs). Imports `over_limit`/`HARD_LIMITS` from platform_limits, `parse_content` from content_schemas.
- `backend/app/services/platform_limits.py` -- READ-ONLY. `HARD_LIMITS["x"]` = 280 (L15-21), `over_limit(platform, text)` (L60-70), `count_chars` (L42-57). Reuse, do not duplicate.
- `backend/app/schemas/content_schemas.py` -- READ-ONLY. `ThreadContent` (L67-79, `posts: [{text}]`), `PollContent` (L82-106, `question/options/duration_minutes`), `parse_content` (L134-141), `CONTENT_SCHEMAS` (L110). Shape authority; business rules live in the new module.
- `backend/app/routers/publishing.py` -- EDIT. `publish_campaign_now` (L1398-1456): call the authority before `background_tasks.add_task(run_publish, ...)` (L1454) and 422 on violations. `schedule_campaign_publish` (L1472-1544): same gate before scheduling.
- `backend/app/routers/campaigns.py` -- EDIT. `get_campaign_post_formats` (L586-647): after building each leg state (L607 lists posts), attach `validation` via `validate_post`. Leave `approve_campaign` (L402-429) unchanged.
- `backend/app/schemas/campaign.py` -- EDIT. `CampaignPostFormatState` (L109): add optional `validation: PostValidation | None` where `PostValidation = {valid: bool, messages: list[str]}`.
- `backend/app/core/exceptions.py` -- READ-ONLY reference for the HTTPException detail idiom.

Frontend (all via `/web-uiux-architect`):
- `frontend/lib/types.ts` -- add `PostValidation = { valid: boolean; messages: string[] }`; add optional `validation?: PostValidation` to `CampaignPostFormatState` (L35-45).
- `frontend/components/campaigns/FormatDraftPreview.tsx` -- render `validation.messages` inline below the thread/poll preview (L41-113) using the `text-danger` / `role="alert"` / `aria-live="polite"` idiom; one line per message.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` -- `handleApprove` (L532-593): before the existing feed over-limit check (L546-560) and before `campaignsApi.approve()` (L578), read the cached post-formats query for any leg with `validation?.valid === false`; if found, block with the existing `addToast(messages.join(" "), "error")` pattern and return early.
- `frontend/hooks/useCampaignPostFormats.ts` -- READ-ONLY. Query already returns the per-leg state the new field rides on.

Tests:
- `backend/tests/services/test_pre_publish_validation.py` -- NEW. Cover every I/O Matrix row for `validate_post` and the aggregate.
- `backend/tests/routers/test_publish_now.py` (+ schedule test) -- ADD: publish/schedule returns 422 with the violations detail when a leg is invalid; happy path still dispatches.
- `backend/tests/routers/test_campaigns.py` -- ADD: `get_campaign_post_formats` includes `validation` per leg (valid and invalid cases).

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/pre_publish_validation.py` -- add `validate_post` (thread per-post 280 via `over_limit`; poll 2-to-4 options; poll positive `duration_minutes`) returning plain-language messages, and `validate_campaign_for_publish` aggregating over `list_campaign_posts_for_campaign` -- the single validation authority.
- [x] `backend/app/schemas/campaign.py` -- add `PostValidation` and optional `validation` on `CampaignPostFormatState`.
- [x] `backend/app/routers/campaigns.py` -- attach `validation` to each leg in `get_campaign_post_formats` (review surface); leave approve untouched.
- [x] `backend/app/routers/publishing.py` -- gate `publish_campaign_now` and `schedule_campaign_publish` with `validate_campaign_for_publish`; raise 422 with the violations detail and dispatch nothing on failure.
- [x] `frontend/lib/types.ts` -- add `PostValidation` and optional `validation` field. (`/web-uiux-architect`)
- [x] `frontend/components/campaigns/FormatDraftPreview.tsx` -- render inline validation messages under the thread/poll draft. (`/web-uiux-architect`)
- [x] `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` -- block approve when any leg is invalid, using the cached query and the existing toast pattern. (`/web-uiux-architect`)
- [x] `backend/tests/services/test_pre_publish_validation.py` + router test additions -- cover the I/O matrix, the review `validation` field, and the publish/schedule 422 gate. (GET `validation` tests landed in `test_post_format_selection.py`, where the `get_campaign_post_formats` tests actually live.)

**Acceptance Criteria:**
- Given a Campaign is reviewed or a publish is attempted, when the selected format's constraints are violated, then publish is blocked with a specific plain-language message and no work is dispatched.
- Given the Phase 1 formats, when thread or poll content violates a rule, then the specific violation is surfaced: a thread post over the per-post character limit, or a poll with fewer than 2 or more than 4 options, or a poll missing a duration.
- Given any validation message, when it is shown to the user, then it contains no em-dashes, no double-dashes, and no raw API error codes, and names the constraint in plain language.
- Given a valid Campaign, when it is reviewed, approved, and published, then no validation blocks it and existing feed publishing behavior is unchanged.

## Design Notes

- Single authority, two call sites: the review endpoint reads violations (surface), the publish/schedule endpoints enforce them (block). Gating at the endpoint chokepoints, not inside `dispatch_publish`, satisfies "reviewed OR publish attempted" without touching the live feed path and already covers the pending thread/poll publish (27.9/27.10), which can also call the authority when they land.
- Scope boundary vs 27.3: the registry enforces shape ("options: list[str]"); this layer enforces the human rule ("2 to 4 of them"). Separation avoids two conflicting owners. Approve stays status-only; the frontend blocks it from the surfaced violations and publish is the true hard gate, so a direct-API approve of invalid content is still caught.
- Message example: `validate_post("x", PostFormat.poll, {"options": ["a"], "duration_minutes": 0})` returns `["A poll needs between 2 and 4 options.", "A poll needs a duration."]`.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/services/test_pre_publish_validation.py tests/routers/test_publish_now.py tests/routers/test_campaigns.py -q` -- expected: new and amended tests pass.
- `cd backend && python -m pytest tests/ -q` -- expected: no regression (feed publishing, dispatcher, derive_campaign_status untouched).
- `cd backend && python -c "from app.services.pre_publish_validation import validate_post, validate_campaign_for_publish"` -- expected: imports resolve with no circular import.
- `cd frontend && npx eslint <changed files> && npx tsc --noEmit` -- expected: lint clean; no new tsc errors beyond the known pre-existing ones.

**Manual checks:**
- With X Thread drafted with one post pushed over 280: the Approval Gate shows an inline danger message under that post and the Approve action is blocked with a toast; fix it and approve succeeds.
- With X Poll edited (via API) to 5 options and duration 0: publish returns 422 with both messages and nothing is dispatched.

## Suggested Review Order

**Validation authority (start here)**

- Entry point: per-leg Phase 1 rules; never raises, returns plain-language messages.
  [`pre_publish_validation.py:54`](../../backend/app/services/pre_publish_validation.py#L54)

- Aggregate over legs, scoped to the platforms actually being published (the false-block fix).
  [`pre_publish_validation.py:116`](../../backend/app/services/pre_publish_validation.py#L116)

- Thread rule keyed off the platform limit via the single source of truth, not a hardcoded 280.
  [`pre_publish_validation.py:89`](../../backend/app/services/pre_publish_validation.py#L89)

- Poll rule: 2 to 4 options and a positive duration.
  [`pre_publish_validation.py:104`](../../backend/app/services/pre_publish_validation.py#L104)

**Publish-time enforcement (hard gate)**

- Publish gate runs before any job/task, scoped to the requested platforms; raises 422.
  [`publishing.py:1474`](../../backend/app/routers/publishing.py#L1474)

- Schedule gate mirrors it before scheduler registration.
  [`publishing.py:1549`](../../backend/app/routers/publishing.py#L1549)

- The 422 envelope: plain-language summary plus structured per-leg violations.
  [`publishing.py:1398`](../../backend/app/routers/publishing.py#L1398)

**Review surface (non-destructive)**

- Each leg of the review response carries its validation state for inline UI feedback.
  [`campaigns.py:640`](../../backend/app/routers/campaigns.py#L640)

- Response schema gains the optional `validation` object.
  [`campaign.py:109`](../../backend/app/schemas/campaign.py#L109)

**Frontend feedback and block**

- Inline danger messages under the thread/poll draft, text not color alone, aria-live.
  [`FormatDraftPreview.tsx:48`](../../frontend/components/campaigns/FormatDraftPreview.tsx#L48)

- Approve fast-fail reads the cached query and blocks on any invalid leg; rules not re-derived in TS.
  [`approval-panel.tsx:535`](../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L535)

- Shared validation type consumed by the review query.
  [`types.ts:40`](../../frontend/lib/types.ts#L40)

**Tests (supporting)**

- Per-leg rules, aggregate, platform scoping, multi-over-limit thread, feed/empty/malformed never-raise.
  [`test_pre_publish_validation.py:1`](../../backend/tests/services/test_pre_publish_validation.py#L1)

- Publish 422 gate and platform-scoping wiring.
  [`test_publish_now.py:223`](../../backend/tests/routers/test_publish_now.py#L223)

- Inline validation render and approve-gate block/allow.
  [`FormatDraftPreview.test.tsx:63`](../../frontend/__tests__/components/FormatDraftPreview.test.tsx#L63)
