---
title: 'Story 29.6: Publish Facebook Reel'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '04369bcacec8c0d039a38d8e415dc4895320d120'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      The Reel is stamped published when finish succeeds; publishing_phase is not watched afterwards.
    evidence: |-
      finish is the terminal non_idempotent step by orchestrator decision; a later Facebook failure would not show.
    location: >-
      backend/app/services/publishing.py build_facebook_reel_step_calls
    severity: medium
  - summary: >-
      Meta's post_id from finish is not stored; platform_post_id is the Reel video id.
    evidence: |-
      The engine records only the step ref; post_id rides in PublishStepResult.extra.
    severity: low
  - summary: >-
      Dropped or expired upload sessions leave unpublished videos on the Page.
    evidence: |-
      Deleting needs DELETE /{video-id}, not verified live.
    severity: low
  - summary: >-
      No pre-check of the 30 Reels per Page per 24 hours limit.
    evidence: |-
      Needs a per-Page publish count across Campaigns; the 429 message is plain.
    severity: low
  - summary: >-
      The upload_url returned by start is ignored; the upload uses RUPLOAD_VIDEO_BASE with the app Graph version.
    evidence: |-
      Avoids storing a URL in kwargs or progress; revisit with the Epic 30 version bump.
    severity: low
---

# Story 29.6: Publish Facebook Reel

<intent-contract>

## Intent

**Problem:** A Facebook Page leg cannot publish video: `(facebook_page, reel)` was blocked by the 29.1 constraint-map (no documented maximum file size) and had no step, publisher, routing or UI.

**Approach:** Record the size as "not documented by Meta" and enforce PersonnaPress's own 1 GB upload cap (orchestrator decision), make the Reel selectable and publishable, and publish it through the 29.3 durable engine as a Reels upload session (start, hosted `file_url` upload, status wait, finish) with the 29.4 publisher shape and the 29.4 leg video picker.

## Acceptance Criteria (from epics-rich-media-publishing.md)

- AC1: Given an approved Campaign with Reel selected for a Facebook Page and a validated Video Asset, when it is published, then thin steps run the `POST /{page-id}/video_reels` 3-phase flow (start returns a video id, upload to `rupload.facebook.com`, finish with `video_state=PUBLISHED`) and the durable job polls processing; `video_state=SCHEDULED` is never used (APScheduler only).
- AC2: Given the Reel publishes, when the orchestrator finishes, then the post id and permalink are captured and status is `published`.
- AC3: Given the video fails Facebook Reel constraints, when validated pre-publish, then publish is blocked with a plain message naming the failed constraint.

## Boundaries & Constraints

**Always:** tokens in headers only (Graph `Bearer`, rupload `OAuth`); one call per step; `non_idempotent` only on `finish`; `campaign_posts` only; fit checked at approval and in the gate, never at fire time (AD-9); Graph v25.0 unchanged.

**Block If:** the Reels flow needs a new permission (it does not: same three Page permissions as 28.7).

**Never:** `video_state=SCHEDULED` or `scheduled_publish_time`; relaying video bytes through the API host; the Facebook video Story (29.7) or the playable preview (29.11); a new LLM call.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | Reel leg, one ready fitting video, Page creds | start, upload `file_url`, status ready, finish; leg published with video id and permalink | none |
| Still processing | status in progress | continuation scheduled, result `processing`, finish not sent | engine continuation |
| Dead session | `video_status` expired, upload_failed, error | plain failure; unposted session dropped; retry opens a new one | `FacebookVideoProcessingError` |
| Refused video | Graph 1363040, 1363127, 1363128, 1363129 | plain message | `FacebookVideoRefusedError` |
| Token, permission, rate limit | Graph 190, 10/200/368, 4/17/32/613 | reconnect, refused, or limit message | `_facebook_page_error` normalization |
| Already published | publish record on this Page | stamped `already_published`, nothing posted | lock first |
| Misfit video | e.g. 2 minutes, 16:9, MOV | gate and review state list constraint-map messages | blocked pre-publish |

</intent-contract>

## Code Map

- `backend/app/services/video_constraints.py`: `max_bytes_source`, `APP_UPLOAD_CAP_SOURCE`; `FACEBOOK_REEL` and `FACEBOOK_VIDEO_STORY` complete with `max_bytes = VIDEO_UPLOAD_DEFAULT_MAX_BYTES` (moved above the entries); size message and summary name the PersonnaPress limit; `largest_complete_max_bytes` ignores app-cap entries.
- `backend/app/integrations/meta.py`: `RUPLOAD_VIDEO_BASE`, `start_facebook_reel_upload`, `upload_facebook_reel_hosted_file`, `get_facebook_video_status`, `finish_facebook_reel`, `FACEBOOK_REEL_REFUSAL_MESSAGES`, `FacebookVideoRefusedError`, `_facebook_reel_error`; reused `fetch_facebook_permalink`.
- `backend/app/services/publish_dispatch.py`: `facebook_reel_step` (`start`, `upload`, `status`, `publish`), `classify_facebook_reel_status`, `facebook_reel_video_status`, `FacebookVideoProcessingError`.
- `backend/app/services/publishing.py`: `build_facebook_reel_step_calls`, `prune_facebook_reel_progress`, `_facebook_reel_permalink_resolver`, `_publish_facebook_reel`, `_discard_dead_facebook_reel_session`, `_active_facebook_reel_leg`, routing at the top of the Facebook branch of both dispatchers.
- `backend/app/services/post_formats.py`: reel selectable and publishable for `facebook_page`, `SINGLE_VIDEO_PAIRS`, subject "A Facebook Reel".
- `backend/app/routers/campaign_media.py`: a Facebook Reel stores no Feed choice. `backend/app/routers/campaigns.py`: seed comment (the generic seed already uses `facebook_post`).
- `frontend/components/campaigns/LegVideoPicker.tsx` (`withFeedChoice`), `SocialPostEditors.tsx` (Facebook section), `lib/types.ts` (comment).
- Tests: `backend/tests/services/test_facebook_reel_publish.py` (new), adjusted `test_video_constraints.py`, `test_campaign_videos.py`, `test_facebook_story_publish.py`, `test_post_format_selection.py`, `test_instagram_reel_publish.py`; frontend `LegVideoPicker.test.tsx`, `SocialPostEditors.test.tsx`.

## Tasks & Acceptance

- [x] Constraint-map: size from the app cap, labelled, entries complete; 29.1 guard still fails for an incomplete pair (AC3).
- [x] Thin Meta calls and the registered step (AC1).
- [x] Plan, publisher, routing in both dispatchers, capture with permalink fallback (AC1, AC2).
- [x] Selection, seed, validation at the gate and review state (AC3).
- [x] UI: Reel label, picker in the Facebook section without a Feed choice, read-only at the gate; 29.3 status line already covers the leg.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 11 (high 0, medium 3, low 8)
- defer: 5 (high 0, medium 1, low 4)
- reject: 7 (high 0, medium 0, low 7)
- addressed_findings:
  - `[medium]` `[patch]` The Facebook app-cap size could disagree with a configured VIDEO_UPLOAD_MAX_BYTES; `effective_max_bytes` now enforces the live upload cap (check, summary, payload) and the wrong comment was fixed.
  - `[medium]` `[patch]` `video_status` processing with no processing phase could send finish mid-processing; it now waits.
  - `[medium]` `[patch]` No reconcile for a lost finish answer; `_reconcile_facebook_reel_finish` records the Reel only on a positive publishing-phase read.
  - `[low]` `[patch]` `upload_complete` without phase objects waited until timeout; now ready.
  - `[low]` `[patch]` Upload-phase error text from Meta was dropped; now appended (``error`` or ``errors``).
  - `[low]` `[patch]` A 404 on the status read kept polling a dead video id; now a dead session, dropped for a fresh one.
  - `[low]` `[patch]` Transport failures on start, upload or status read as "failed unexpectedly"; now a plain "could not reach Facebook" message.
  - `[low]` `[patch]` 401 message reused the Story constant; Reel constant added.
  - `[low]` `[patch]` Refusal code stored under an odd unused name; renamed `graph_code` and logged.
  - `[low]` `[patch]` No test for refusal codes in `error_subcode`; added.
  - `[low]` `[patch]` Tests hard-coded v25.0 URLs; they read `META_API_VERSION` now.

## Design Notes

See "Decisions and API Surface (Story 29.6, 2026-11-30)" in `epic-29-context.md`.

## Verification

- `cd backend && .venv/Scripts/python -m pytest -q`
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build`

## Auto Run Result

Implemented the Facebook Page Reel on the 29.3 engine as a Reels upload session (start, hosted `file_url` upload on rupload, durable status wait, finish with `video_state=PUBLISHED`); Facebook Reel and video Story constraint entries completed with the PersonnaPress upload cap (not documented by Meta). Files: see Code Map. Review: 11 patches (medium 3, low 8), 5 deferred (also in deferred-work.md), 7 rejected (Feed default stored for a Facebook Reel, duplicated dispatcher branches matching the 28.x pattern, "Caption" label, the video Story entry change (orchestrator decision), a fetchability check on our own public Storage URL, a continuation-path drop (continuations re-enter the publisher), the 60 s rupload timeout with a hosted file). Follow-up review recommended: true (patched medium 3, low 8; score 17).

Verification: backend pytest whole tree 2733 passed, 0 failed (was 2640); frontend vitest 640 passed, 0 failed (was 635); `npx tsc --noEmit` clean; `npm run build` passes. No live API calls. Residual risk: real Meta behaviour (processing before finish, status shape, permalink, size acceptance) is listed under "Needs live account verification (Story 29.6)".

