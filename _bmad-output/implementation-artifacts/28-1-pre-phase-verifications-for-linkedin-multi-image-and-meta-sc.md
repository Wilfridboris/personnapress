---
title: 'Pre-phase verifications for LinkedIn multi-image and Meta scope names'
type: 'chore'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '96270074c9e3b9312727a0625613062cd8b6b504'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      Fold the 28.1 results (OQ-3 resolved 2 to 20, OQ-4 resolved with no rename) back into the PRD and epics planning text.
    evidence: |-
      prd.md still lists OQ-3 and OQ-4 as OPEN and carries the mistaken rename premise; this story was barred from editing planning artifacts because that invalidates the cached epic context. Filed in deferred-work.md.
    location: >-
      _bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/prd.md
    severity: medium
  - summary: >-
      Re-verify the X v2 media upload flow shape (command-style INIT/APPEND/FINALIZE versus separate endpoints) before Story 28.4.
    evidence: |-
      Raised by review against the epic context's platform-flow line; outside OQ-3 and OQ-4 so not checked here. Filed in deferred-work.md.
    location: >-
      backend/app/integrations/twitter.py
    severity: low
---

<intent-contract>

## Intent

**Problem:** Two Phase 2 open questions gate Epic 28: OQ-3 (LinkedIn multi-image supported image range, assumed 2 to 20 in the PRD) and OQ-4 (whether the Meta OAuth `config_id` still uses the "deprecated" `instagram_basic`/`instagram_content_publish` names instead of `instagram_business_*`). Building 28.5 and the Meta publishers on unverified assumptions risks wrong validation and broken publishing.

**Approach:** Verify both from the platforms' current official documentation (no live credentials), encode the verified facts as named constants with source and date, guard them with tests (including the stale Meta OAuth initiation tests that still assert a `scope` param the route never sends), and record results in the epic notes, the Meta setup doc, and deferred-work (with a "Needs live account verification" entry for what docs alone cannot settle).

## Boundaries & Constraints

**Always:**
- Facts come only from official docs (learn.microsoft.com LinkedIn docs, developers.facebook.com). Each encoded constant carries its source URL and verification date.
- The LinkedIn range lives in `backend/app/services/platform_limits.py` (the single source of truth for platform limits) so 28.5 imports it rather than hardcoding.
- No em-dash, no double-dash, no emoji in any copy, comment, or doc text added.

**Block If:**
- Official docs contradict each other on the LinkedIn multi-image range, or show the Facebook Login path itself has moved to `instagram_business_*` names.

**Never:**
- No live platform API calls, no account/app creation, no change to the Meta app config or OAuth runtime behavior (the route keeps sending `config_id` only).
- No validation wiring or publish code for multi-image (that is 28.5), no `post_format` enum change (28.2 owns the multi-image key decision), no migration, no UI.
- Do not edit planning artifacts (PRD, epics file): editing them would invalidate the cached epic context; results go to epic notes instead.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| LinkedIn count in range | 2, 10, 20 images | `LINKEDIN_MULTI_IMAGE_RANGE.contains(n)` is True | N/A |
| LinkedIn count out of range | 0, 1, 21 images | `contains(n)` is False | N/A |
| Bad range construction | min < 1 or max < min | `MediaCountRange` raises `ValueError` | raise at import/test time |
| Meta OAuth initiation | app id + config id set | redirect to `facebook.com/v25.0/dialog/oauth` with `config_id`, no `scope` param | N/A |
| Meta OAuth missing config id | config id unset | 500 "Meta OAuth is not configured" | existing route behavior |
| Env examples | backend/frontend example files | list `instagram_basic` and `instagram_content_publish`, never `instagram_business_*` | test fails on regression |

</intent-contract>

## Code Map

- `backend/app/services/platform_limits.py` -- single source of truth for platform limits (`HARD_LIMITS` L15). ADD `MediaCountRange` frozen dataclass + `LINKEDIN_MULTI_IMAGE_RANGE`, `LINKEDIN_MULTI_IMAGE_MAX_PIXELS`, `LINKEDIN_MULTI_IMAGE_FORMATS`.
- `backend/app/services/pre_publish_validation.py` -- READ-ONLY. Where 28.5 will import the range (pattern: `_X_LIMIT = HARD_LIMITS["x"]` L54).
- `backend/app/integrations/meta.py` -- `META_API_VERSION = "v25.0"` (L17). ADD `FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS` and `INSTAGRAM_LOGIN_PERMISSION_PREFIX` constants with the OQ-4 rationale.
- `backend/app/integrations/linkedin.py` -- READ-ONLY. Uses `LinkedIn-Version: 202602`; MultiImage docs cover 202601 through 202611, so no bump is needed for 28.5.
- `frontend/app/api/auth/meta/route.ts` -- READ-ONLY. Sends `config_id`, never `scope`.
- `frontend/__tests__/app/api/auth/meta.test.ts` -- 7 pre-existing failures: initiation tests never set `NEXT_PUBLIC_META_OAUTH_CONFIG_ID` and assert scope names in the URL; one callback test expects a raw backend message the 21.11 sanitizer no longer leaks.
- `backend/.env.example` L95-106, `frontend/.env.local.example` L21-28 -- document the config_id permission set.
- `docs/meta-app-setup-and-approval.md` section 6c (L149) -- scope table.
- `_bmad-output/implementation-artifacts/epic-28-context.md` -- epic notes; ADD verification results section.
- `_bmad-output/implementation-artifacts/deferred-work.md` -- ADD Story 28.1 section incl. "Needs live account verification".

## Tasks & Acceptance

**Execution:**
- `backend/app/services/platform_limits.py` -- add `MediaCountRange(min_items, max_items)` with `__post_init__` validation and `contains(count)`; add the LinkedIn multi-image constants (2 to 20, under 36,152,320 pixels, JPG/GIF/PNG) with source and date -- 28.5 reads, never hardcodes.
- `backend/app/integrations/meta.py` -- add the verified Facebook Login permission names and the Instagram-Login-only prefix with a comment resolving OQ-4.
- `backend/tests/test_pre_phase_verifications.py` -- unit-test the matrix rows for the range, the Meta constants, and the env-example regression guard.
- `frontend/__tests__/app/api/auth/meta.test.ts` -- set the config id in `beforeEach`; replace the scope-name assertion with config_id present + no `scope` param; add a missing-config-id 500 test; align the non-ok callback test to the sanitized message mapping.
- `docs/meta-app-setup-and-approval.md` -- add a "Permission family" note under 6c explaining why `instagram_business_*` does not apply.
- `_bmad-output/implementation-artifacts/epic-28-context.md` -- record verification results and follow-ups; mark the LinkedIn range confirmed.
- `_bmad-output/implementation-artifacts/deferred-work.md` -- record follow-ups and the "Needs live account verification" list.

**Acceptance Criteria:**
- Given OQ-3, when the current LinkedIn MultiImage docs are checked, then the confirmed range (2 to 20) is recorded as `LINKEDIN_MULTI_IMAGE_RANGE` and in the epic notes as the value 28.5's FR-10 rule must use.
- Given OQ-4, when the Meta OAuth flow and docs are inspected, then the epic notes state whether deprecated names are in use and, if they are, a remediation item is filed in deferred-work.
- Given both verifications, when results are recorded, then epic notes and deferred-work capture them and no non-dependent Epic 28 story is blocked.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 17 (high 0, medium 5, low 12)
- defer: 2 (high 0, medium 1, low 1)
- reject: 4 (high 0, medium 0, low 4)
- addressed_findings:
  - `[medium]` `[patch]` Removed `test_meta_api_version_unchanged`; it pinned v25.0 and would block the intended Graph version bump.
  - `[medium]` `[patch]` `MediaCountRange` now rejects bool and non-integer bounds (TypeError) and `contains` returns False for bool or non-integer counts; tests added.
  - `[medium]` `[patch]` `LINKEDIN_MULTI_IMAGE_FORMATS` now includes `jpeg` and documents lowercase comparison.
  - `[medium]` `[patch]` Epic notes no longer say "no bump needed" for LinkedIn; they flag the likely February 2027 sunset of 202602 and point to the tracked bump.
  - `[medium]` `[patch]` Epic context header now tells regeneration to carry the hand-recorded Verification Results over verbatim.
  - `[low]` `[patch]` Added `LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES` (250) and `LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS` (4086) with tests.
  - `[low]` `[patch]` Env-example guard now also blocks the legacy Instagram Login `business_*` scope values and matches `instagram_business_` case-insensitively.
  - `[low]` `[patch]` Env-example presence check uses word boundaries and also requires `pages_read_engagement`.
  - `[low]` `[patch]` Missing env example (split checkout) now skips with a clear reason instead of a raw FileNotFoundError.
  - `[low]` `[patch]` Immutability test mutates a fresh instance, not the shared module constant.
  - `[low]` `[patch]` Documented why `min_items` must be at least 1 (optional-media formats are not a range).
  - `[low]` `[patch]` Stale epic-context lines (carousel 2 to 10, Meta v26.0 target) now point to the verification results.
  - `[low]` `[patch]` Multi-image `post_format` open point now names Story 28.2 as owner.
  - `[low]` `[patch]` Added a glossary for OQ-3, OQ-4, FR-10 and the live-verification list in the epic context.
  - `[low]` `[patch]` Epic context Alembic line aligned with project policy (hand-written ids acceptable, deploy autogenerates).
  - `[low]` `[patch]` Family-rule assertion in the permission test now checks the `instagram_` prefix and the legacy pattern, not only the literal set.
  - `[low]` `[patch]` X media upload flow marked for re-verification in the epic context (and deferred to 28.4).

## Design Notes

OQ-4 premise check: the January 27, 2025 deprecation renamed the Instagram Login scopes `business_basic`/`business_content_publish` to `instagram_business_*`. PersonnaPress uses Facebook Login for Business (`config_id` on the facebook.com dialog), whose permission family is `instagram_*`. So the current names are correct; switching to `instagram_business_*` would break the flow. The guard test prevents that "fix" from landing.

Verified facts (checked 2026-11-30 by the planner against official docs; encode these, do not re-research):
- LinkedIn MultiImage API, https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/multiimage-post-api (page versions li-lms-2026-01 to 2026-11, updated 2026-04-30): minimum 2, maximum 20 images; images only (`urn:li:image:{id}`); fewer than 36,152,320 pixels; JPG, GIF, PNG (GIF up to 250 frames); optional `altText` up to 4,086 chars; API partners create non-sponsored posts only; permissions `w_member_social` (member) / `w_organization_social` (org). Request: `POST /rest/posts` with `content.multiImage.images[{id, altText}]`; 201 with id in `x-restli-id`.
- Instagram API with Facebook Login overview, https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/overview : Facebook Login "uses the `instagram_*` permission family"; Instagram Login "uses the `instagram_business_*` permission family".
- Business Login for Instagram, https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login : old `business_basic`, `business_content_publish`, `business_manage_comments`, `business_manage_messages` deprecated January 27, 2025, replaced by `instagram_business_*`; applies to Instagram Login only.
- Unified Login migration guide, https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/migration-guide : Facebook Login apps need not migrate; Unified Login itself uses `instagram_basic` / `instagram_content_publish`; no end date announced.
- Content publishing, https://developers.facebook.com/docs/instagram-platform/content-publishing : Facebook Login path needs `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (plus `ads_management`, `ads_read` when the app user holds a Business Manager role on the Page); covers CAROUSEL and STORIES; carousel limit is now 20 items (the epic says 2 to 10); rate limit stated as 100 posts per 24h in one section and 50 in another.
- Graph API changelog, https://developers.facebook.com/docs/graph-api/changelog : latest v27.0 (2026-11-04); v26.0 (2026-07-29); v25.0 available until 2028-07-29.
- LinkedIn deprecation banner on the same MultiImage page: version 202601 sunsets 2027-01-15, so the code's 202602 is next in line (about one year of support per version).

## Verification

**Commands:**
- `cd backend && python -m pytest tests/test_pre_phase_verifications.py tests/test_platform_limits.py tests/test_meta_integration.py -q` -- expected: all pass
- `cd frontend && npx vitest run __tests__/app/api/auth/meta.test.ts` -- expected: all pass

## Auto Run Result

Status: done

**Summary:** OQ-3 and OQ-4 resolved from current official documentation (no live calls). OQ-3: LinkedIn MultiImage accepts 2 to 20 images, encoded as `LINKEDIN_MULTI_IMAGE_RANGE` (plus pixel, format, GIF-frame and altText constants) for Story 28.5 to import. OQ-4: deprecated names are not in use; PersonnaPress uses Facebook Login for Business, whose `instagram_basic` / `instagram_content_publish` names are current, while the `instagram_business_*` rename applies only to Instagram Login. No remediation task needed; a regression guard blocks a mistaken switch. Results recorded in the epic notes and deferred-work, including a "Needs live account verification" list.

**Files changed:**
- `backend/app/services/platform_limits.py` -- `MediaCountRange` plus LinkedIn multi-image constants with source and date.
- `backend/app/integrations/meta.py` -- `FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS`, `INSTAGRAM_LOGIN_PERMISSION_PREFIX` with the OQ-4 rationale.
- `backend/tests/test_pre_phase_verifications.py` -- new: range, constants, Meta family and env-example guards.
- `frontend/__tests__/app/api/auth/meta.test.ts` -- fixed 7 stale failures: config_id present, no scope param, missing-config 500, sanitized callback errors.
- `backend/.env.example`, `frontend/.env.local.example`, `docs/meta-app-setup-and-approval.md` -- permission-family notes.
- `_bmad-output/implementation-artifacts/epic-28-context.md` -- epic notes incl. Verification Results section.
- `_bmad-output/implementation-artifacts/deferred-work.md` -- Story 28.1 follow-ups and live-verification list.

**Review:** 17 patches applied (medium 5, low 12), 2 deferred, 4 rejected. Follow-up review recommended: true (score 3 x 5 + 12 = 27, at or above 5).

**Verification:** `python -m pytest tests/test_pre_phase_verifications.py tests/test_platform_limits.py tests/test_meta_integration.py -q` -> 127 passed. `npx vitest run __tests__/app/api/auth/meta.test.ts` -> 20 passed (7 previously failing).

**Residual risks:** facts are doc-verified only; the live config_id contents, org-page Development tier behavior, Instagram carousel cap (10 vs 20) and publishing rate limit (100 vs 50) need a real account (see deferred-work).
