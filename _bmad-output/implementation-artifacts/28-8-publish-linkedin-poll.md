---
title: 'Publish LinkedIn Poll'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: 'f4e1541104aaf202533b64e669436af85da9528a'
baseline_revision: 'f4e1541104aaf202533b64e669436af85da9528a'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings:
  - oversized
deferred:
  - summary: >-
      The poll question is also sent as the post commentary, so it shows twice on LinkedIn.
    evidence: |-
      PollContent has no intro text field and a blank commentary risks a blank-field rejection; an intro field is a content-schema version bump outside this story.
    location: >-
      backend/app/services/publishing.py build_linkedin_poll_step_calls
    severity: low
  - summary: >-
      Multi-image and feed LinkedIn commentary are still sent without little text escaping; only the poll commentary is escaped.
    evidence: |-
      Changing what 28.5 and the feed path send is outside this story, and escaping # turns hashtags into plain text, so it needs a live check first.
    location: >-
      backend/app/integrations/linkedin.py _create_rest_post, create_post_with_image
    severity: medium
  - summary: >-
      Poll drafts have no editor, so an over-length option that survives the one re-draft is fixed only by switching to Feed and back to Poll.
    evidence: |-
      FormatDraftPreview is read-only by Epic 27 design; a poll editor is new UI scope shared with X.
    location: >-
      frontend/components/campaigns/FormatDraftPreview.tsx
    severity: low
  - summary: >-
      The frontend keeps its own duration label maps instead of reading them from the post-formats payload.
    evidence: |-
      Display only, with an arithmetic fallback; sending labels needs a shared state schema change.
    location: >-
      frontend/components/campaigns/FormatDraftPreview.tsx
    severity: low
  - summary: >-
      Duplicate poll options are not checked before publish.
    evidence: |-
      LinkedIn does not document the rule; listed under Needs live account verification.
    severity: low
  - summary: >-
      LinkedIn poll posts are not in Epic 25 analytics.
    evidence: |-
      Analytics read PublishedPost only; non-feed formats write campaign_posts only by design.
    severity: low
---

<intent-contract>

## Intent

**Problem:** LinkedIn offered Feed and Multi-image only. A user could not run a LinkedIn Poll from PersonnaPress, and the Epic 27 poll rules (option count, X durations) were X-only and partly hardcoded in the validator.

**Approach:** Make `poll` selectable and publishable for LinkedIn on the existing `poll` key and `PollContent` shape (no migration). Move every poll limit into `platform_limits.py` as named constants grouped per platform (`PollLimits`, `poll_limits(platform)`), make `_validate_poll` platform-aware, draft LinkedIn-valid polls (prompt limits from the constants, duration snapped to a LinkedIn value, one re-draft on a length overrun), register one thin `(linkedin, poll)` step (`POST /rest/posts` with `content.poll`), publish through the resumable engine with the 28.6/28.7 lock-first shape, lift the LinkedIn author and error handling out of the 28.5 publisher into shared helpers, and show the selector, drafting indicator, and poll preview (LinkedIn duration labels) in the LinkedIn editor section.

## Boundaries & Constraints

**Always:**
- LinkedIn Poll per the Poll API docs (checked 2026-11-30, page li-lms-2026-01 to 2026-11, updated 2026-04-30): `content.poll {question, options[{text}], settings{duration}}`; question max 140 characters; 2 to 4 options; option text max 30 characters; duration ONE_DAY, THREE_DAYS, SEVEN_DAYS, FOURTEEN_DAYS; non-sponsored only; `w_member_social` (member) and `w_organization_social` (organization); poll content cannot be updated; 201 with the URN in `x-restli-id`.
- Every poll limit is a named constant in `platform_limits.py`; validation, prompts, and publisher read them; no number hardcoded elsewhere.
- `duration_minutes` stays the stored unit; LinkedIn durations map 1440, 4320, 10080, 20160 minutes to the enum.
- Reuse: lock-first publisher, never republish, earlier-plan stamp, one registered step, routing at the top of the LinkedIn branch in both chains, `campaign_posts` capture only, raw URN plus `https://www.linkedin.com/feed/update/{urn}`.
- 28.5 behaviour and tests stay intact after the author and error helpers are shared.

**Block If:** a new OAuth scope were required (it is not; same scopes as the feed and multi-image posts).

**Never:** no live API calls, no migration, no LinkedIn-Version change, no sponsored or edited polls, no em-dash or double-dash in copy or prompts.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path, member | valid poll, personal target | one `/rest/posts` call as `urn:li:person:{id}`; leg published with URN and feed URL | none |
| Happy path, organization | target organization with org_id | posts as `urn:li:organization:{id}`, no member lookup | none |
| Organization without org_id | target organization, no org_id | plain "no page is selected" reason | no LinkedIn call |
| Organization refused | 403 on post | plain Community Management or page admin message with profile fallback | leg failed |
| Token expired | 401 | plain reconnect message | leg failed |
| 5 options, 141 char question, 31 char option | invalid content | named plain messages at gate, review state, publisher | no LinkedIn call |
| Duration not LinkedIn's | 60 or 360 minutes | "A LinkedIn poll must run for 1 day, 3 days, 1 week, or 2 weeks." | no LinkedIn call |
| Already published | published leg | `already_published` | no call |
| Earlier plan posted | post record for another fingerprint | stamped `already_published` | no call |
| Drafting | LinkedIn poll selected, empty content | job drafts with LinkedIn limits, duration snapped, options capped at 4, one re-draft on a length overrun | job fails plainly on LLM error |
| X poll | unchanged content | same messages as before plus option length (25) and question length (280) rules | none |

</intent-contract>

## Code Map

- `backend/app/services/platform_limits.py` -- new `PollLimits`, `X_POLL_*`, `LINKEDIN_POLL_*`, `POLL_LIMITS`, `poll_limits`, `linkedin_poll_duration_enum`.
- `backend/app/services/pre_publish_validation.py` -- `_validate_poll(poll, platform)` reads `poll_limits`; X messages kept word for word.
- `backend/app/integrations/linkedin.py` -- `_rest_post_headers`, `_create_rest_post(access_token, body, fallback)` shared by `create_multi_image_post` and the new `create_poll_post(access_token, author, question, options, duration, commentary)`.
- `backend/app/services/publish_dispatch.py` -- `LinkedInPublishError` (base; `LinkedInMultiImageError` subclasses it), `linkedin_poll_step`.
- `backend/app/services/publishing.py` -- shared `LinkedInAuthor`, `linkedin_publish_target`, `resolve_linkedin_author`, `linkedin_failure_reason`; `_publish_linkedin_multi_image` refactored onto them; new `_active_linkedin_poll_leg`, `build_linkedin_poll_step_calls`, `_publish_linkedin_poll`; routing in `dispatch_publish` and `dispatch_publish_for_platform`.
- `backend/app/services/post_formats.py` -- LinkedIn `poll` selectable and publishable.
- `backend/app/integrations/generation_prompts.py`, `anthropic_client.py`, `gemini.py` -- `build_poll_prompt(..., platform=)`, LinkedIn template, `generate_poll(..., platform="x")`.
- `backend/app/services/generation.py` -- `run_format_generation` passes the leg platform to the poll generator, normalizes, re-drafts once.
- `frontend/components/campaigns/SocialPostEditors.tsx`, `FormatDraftPreview.tsx` -- LinkedIn poll drafting and preview, `platform` prop with LinkedIn duration labels.

## Tasks & Acceptance

**Execution:**
- [x] Limits and platform-aware validation.
- [x] Thin LinkedIn poll call, step, shared author and error helpers, publisher, routing.
- [x] Formats selectable and publishable.
- [x] Drafting with LinkedIn limits (both providers).
- [x] LinkedIn editor section wiring.
- [x] Tests: new `backend/tests/services/test_linkedin_poll_publish.py` (43); updates in `test_media_items_manager.py`, `test_post_format_selection.py`; frontend `SocialPostEditors.test.tsx` (+6), `FormatDraftPreview.test.tsx` (+1).
- [x] Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with Poll selected for LinkedIn and valid poll content, when published, then the thin `(linkedin, poll)` step posts one non-sponsored `content.poll` to `/rest/posts` and returns a `PublishStepResult`.
- Given poll content that violates LinkedIn's option, length, or duration constraints, when validated pre-publish, then publish is blocked with a plain message naming the violated constraint.
- Given the poll publishes, when the orchestrator finishes, then the post URN and permalink are captured on `campaign_posts` and the leg is `published`.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 12 (high 0, medium 3, low 9)
- defer: 6 (medium 1, low 5)
- reject: 14
- addressed_findings:
  - `[medium]` `[patch]` Poll commentary is little text: added `linkedin.escape_little_text` and escape the commentary in `create_poll_post` (question and options stay plain); test added.
  - `[medium]` `[patch]` A failed re-draft failed the whole drafting job: the re-draft is wrapped, shape-checked, and the first usable draft is kept; test added.
  - `[medium]` `[patch]` An expired token after a recorded 201 marked a live poll failed: any recorded `li_poll_post_` step now stamps the leg published before the author lookup or any LinkedIn call; test added.
  - `[low]` `[patch]` The re-draft replaced a better first draft: the attempt with fewer violations is kept; test added.
  - `[low]` `[patch]` The publisher's duration message hardcoded the durations and pointed at an unavailable action: built from `LINKEDIN_POLL_DURATION_LABELS` and says to switch to Feed and back to Poll.
  - `[low]` `[patch]` Fingerprint separators could collide with option text: the poll fingerprint hashes a JSON list; test added.
  - `[low]` `[patch]` `LinkedInAuthor` is a frozen dataclass (equality and repr).
  - `[low]` `[patch]` The LinkedIn section was forced visible for any poll leg: now only for a drafted poll (the X rule); test added.
  - `[low]` `[patch]` Retry test did not assert the second result and `_FakeClient.calls` was not reset.
  - `[low]` `[patch]` X drafting normalization and re-draft were untested: X re-draft test asserts `platform="x"` and stored content.
  - `[low]` `[patch]` The LinkedIn drafting indicator callbacks were never exercised: the mock now exposes `onComplete` and `onError`; tests assert refetch, preview, and toast.
  - `[low]` `[patch]` The X and thread prompts said "em-dash (--)"; both now name the dash forms without writing one.

## Design Notes

Commentary: the Posts API takes a `commentary` beside the poll; PersonnaPress has no separate poll intro text in `PollContent`, so the question is sent as the commentary (mirrors X, where the question is the tweet text, and avoids a blank-field rejection). A separate intro field is a content-schema change for later.

## Verification

- `backend/.venv/Scripts/python.exe -m pytest -q` (backend): 59 failed, 2113 passed. Baseline at f4e1541: 59 failed; the failing set is unchanged (routers, webflow, github, and other pre-existing files).
- Targeted: `tests/services/test_linkedin_poll_publish.py`, `test_linkedin_multi_image_publish.py` (81, unchanged, all pass), `test_format_generation.py`, `test_media_items_manager.py`, `test_post_format_selection.py`, `test_pre_publish_validation.py`: 263 passed.
- `npx vitest run` (frontend): 23 failed, 533 passed; the same 23 baseline failures in TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus. `SocialPostEditors.test.tsx` and `FormatDraftPreview.test.tsx`: 69 passed.
- `npm run build` (frontend): passes.
- Matrix audit: every I/O row has a passing test in `test_linkedin_poll_publish.py` (member and organization happy paths, organization without page, organization 403, 401, invalid content and duration, already published, earlier plan, drafting with normalization and re-draft, X poll rules).

## Auto Run Result

Status: done

**Summary.** LinkedIn Poll is selectable and publishable. Poll limits for X and LinkedIn live only in `platform_limits.py`; validation, prompts, and the publisher read them. One thin `(linkedin, poll)` step posts `content.poll` to `/rest/posts` through the resumable engine with the lock-first shape, and the LinkedIn author and error handling from 28.5 is shared. The LinkedIn editor section drafts and previews the poll with LinkedIn's duration wording.

**Files changed.**
- `backend/app/services/platform_limits.py`: `PollLimits`, X and LinkedIn poll constants, `poll_limits`, `poll_question_chars`, `linkedin_poll_duration_enum`, `nearest_poll_duration`.
- `backend/app/services/pre_publish_validation.py`: platform-aware `_validate_poll`.
- `backend/app/services/post_formats.py`: LinkedIn `poll` selectable and publishable.
- `backend/app/integrations/linkedin.py`: `_create_rest_post`, `create_poll_post`, `escape_little_text`; `create_multi_image_post` on the shared helper.
- `backend/app/services/publish_dispatch.py`: `LinkedInPublishError`, `linkedin_poll_step`.
- `backend/app/services/publishing.py`: shared `LinkedInAuthor`, `linkedin_publish_target`, `resolve_linkedin_author`, `linkedin_failure_reason`; multi-image refactor; poll plan, publisher, routing.
- `backend/app/integrations/generation_prompts.py`, `anthropic_client.py`, `gemini.py`: platform-aware poll prompt and `generate_poll(platform=)`.
- `backend/app/services/generation.py`: `normalize_poll_draft`, platform-aware drafting and one re-draft.
- `frontend/components/campaigns/SocialPostEditors.tsx`, `FormatDraftPreview.tsx`: LinkedIn poll drafting and preview.
- Tests as listed under Tasks.

**Review.** 12 patches applied (medium 3, low 9), 6 deferred, 14 rejected (consistent with earlier stories or noise: float durations, empty-URN stamping, step-level validation, read-only drafting indicator, vanished-row failure write, stagger duplication, dead `x_limit` parameter, X fallback for unknown platforms, per-call httpx client, X option weighting, and similar).

**Follow-up review recommendation:** true (score 3 x 3 + 9 = 18).

**Residual risks.** No live LinkedIn call was made: request shape, commentary escaping, character counting, and organization behavior are listed under "Needs live account verification (Story 28.8)" in `deferred-work.md`. X polls now also block an option over 25 characters or a question over 280, which X itself refuses.
