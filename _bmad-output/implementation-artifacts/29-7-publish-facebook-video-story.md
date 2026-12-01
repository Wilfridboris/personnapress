---
title: 'Story 29.7: Publish Facebook Video Story'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: 'ae7e617ad61fa1d88227210105a3689f8a646087'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      selected_item_is_video swallows a failed lookup; a failed statement can abort the request transaction.
    evidence: |-
      Same pattern as the existing review-state lookups; a savepoint per read lookup is cross-cutting.
    location: >-
      backend/app/services/pre_publish_validation.py selected_item_is_video
    severity: low
  - summary: >-
      The status line follows the current selection, so swapping a failed video Story to an image hides it.
    evidence: |-
      Recording the published media type needs a new engine meta key.
    severity: low
  - summary: >-
      Out-of-plan fb_story_publish_ records for another Page can be pruned (28.7 rule, now shared).
    evidence: |-
      prune_facebook_story_progress drops out-of-plan records; pre-existing behaviour.
    severity: low
  - summary: >-
      No check that one Video Asset is not reused for a Facebook Reel and a Facebook Story.
    evidence: |-
      Meta refuses a video already used in a published post; needs a cross-leg rule and the live refusal code.
    severity: low
  - summary: >-
      platform_post_id holds the video id when finish returns no post_id or after a reconcile.
    evidence: |-
      The read-back that returns post_id runs after capture.
    severity: low
---

<intent-contract>

## Intent

**Problem:** A Facebook Page Story can only carry one image (Story 28.7). Users cannot publish a video Story to a Page, although the constraint-map entry `(facebook_page, story)` is complete since 29.6.

**Approach:** Reuse the shared `story` key: add `(facebook_page, story)` to `VIDEO_OR_IMAGE_PAIRS` and `IMAGE_OR_VIDEO_LEGS`, branch `_publish_facebook_story` on the selected item's media type, and publish a video through the verified Page Stories upload session (`/{page-id}/video_stories` start, rupload `file_url`, status wait, finish) composed with the 29.3 recipe. Mount `StoryMediaChooser` in the Facebook section.

## Boundaries & Constraints

**Always:** thin one-call integration functions; Bearer header on Graph calls and `Authorization: OAuth` on rupload; finish is the single `non_idempotent`, terminal step; the status wait (`processing_wait`) sits before finish; video fit is checked only at approval and in the publish and schedule gate (AD-9); no caption is sent and the 28.7 no-text rule applies; capture to `campaign_posts` only; the 28.7 image path keeps its behaviour; Graph v25.0; plain copy without em-dash, double-dash, emoji, exclamation marks.

**Block If:** none expected (permissions match 28.7 and 29.6).

**Never:** no migration, no new OAuth scope, no `SCHEDULED` state, no full video preview (29.11), no bytes relayed through the API host.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Video Story happy path | one ready fitting video, no text | start, upload `file_url`, status ready, finish; leg `published` with `post_id` and the `/stories` `url` | none |
| Still processing | status `processing` | continuation, `"processing"` result | engine resumes later |
| Dead session | status error, expired, upload_failed, or 404 | plain failure; recorded video session dropped | retry opens a new session |
| Recorded publish | progress holds `fb_story_publish_{tag}_*` | stamped `already_published` before validation (image or video) | never reposted |
| Lost finish | attempt marker on finish | status read: publishing complete records the video id; else unknown | user confirms |
| Misfit video | 2 minutes long | gate and review state show "Facebook video Stories ..." message | publish blocked |
| Image Story | one image | 28.7 photo path unchanged | 28.7 reasons |

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py` -- add `start_facebook_video_story_upload`, `finish_facebook_video_story` (one call each, `/video_stories`); reuse `upload_facebook_reel_hosted_file`, `get_facebook_video_status`, `_facebook_reel_error`; `fetch_facebook_story_url` gains optional `media_id` match.
- `backend/app/services/publish_dispatch.py` -- `facebook_story_step` gains `video_start`, `video_upload`, `video_status`, `video_publish`; reuse `facebook_reel_video_status`/`classify_facebook_reel_status` with Story wording; register `(facebook_page, story)` reconcile for `video_publish` only.
- `backend/app/services/publishing.py` -- `_publish_facebook_story` stamps first, then `_selected_item_is_video`; new `build_facebook_video_story_step_calls`, `_publish_facebook_video_story`; image path messages name image or video.
- `backend/app/services/post_formats.py`, `platform_limits.py` (text note), `video_constraints.py` (note) -- pair membership and wording.
- `backend/app/services/video_publish.py`, `pre_publish_validation.py`, `routers/campaigns.py`, `routers/campaign_media.py` -- status line decided per selected item (`selected_is_video`).
- `frontend/lib/types.ts`, `frontend/components/campaigns/SocialPostEditors.tsx` -- `IMAGE_OR_VIDEO_LEGS` gains Facebook; mount `StoryMediaChooser` in `data-social-section="facebook"`.

## Tasks & Acceptance

**Execution:**
- backend integration, step, plan, publisher, reconcile, validation wording, status line -- per Code Map.
- `backend/tests/services/test_facebook_video_story_publish.py` -- new tests; update wording in 28.7, 29.5, 29.6 tests.
- frontend types, editor, tests.

**Acceptance Criteria:**
- Given an approved Campaign with a Facebook Story holding a validated video, when published, then the start, upload, status, finish steps run through the durable job and the leg ends `published` with the Story post id and link.
- Given a video that breaks the Facebook Story rules, when validated pre-publish, then publish is blocked with a plain message naming the rule.
- Given an image Facebook Story, when published, then the 28.7 photo flow runs unchanged.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 8 (high 0, medium 3, low 5)
- defer: 5 (high 0, medium 0, low 5)
- reject: 14 (high 0, medium 0, low 14)
- addressed_findings:
  - `[medium]` `[patch]` Without a Page id the stamp used the bare prefix, so a Story on another Page could mark this leg published; now nothing is stamped without a Page id (test added).
  - `[medium]` `[patch]` A definite 400, 404 or 410 on the video upload or finish kept the dead session; it is now dropped so a retry opens a new one (test added).
  - `[medium]` `[patch]` The status line wiring through the routes was untested; added a GET post-formats test (video Story published shows the line, image Story does not).
  - `[low]` `[patch]` `fetch_facebook_story_url` matched an empty id; it now returns None for one.
  - `[low]` `[patch]` "Choose one again." was vague; now "Choose an image or a video again."
  - `[low]` `[patch]` The `kind` flag is now `FacebookVideoKind = Literal["reel", "story"]`.
  - `[low]` `[patch]` `MediaFormatPreview` still said a Story publishes exactly one image; now "one image or one video".
  - `[low]` `[patch]` Added a test that a recorded Story is never stamped without a Page id.

## Design Notes

Verified 2026-11-30 against Meta's Page Stories API guide (https://developers.facebook.com/docs/page-stories-api, no page date, v27.0 examples): start `POST /{page-id}/video_stories upload_phase=start` returns `video_id`, `upload_url`; upload to rupload with `file_url` header (hosted) or bytes (`offset`, `file_size`), answers `success`; status `GET /{video-id}?fields=status` is optional in the guide; finish `upload_phase=finish`, `video_id` (optional `is_ai_generated`), answers `success`, `post_id`; read back `GET /{page-id}/stories` gives `post_id`, `status`, `media_type`, `media_id`, `url`. Permissions `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` plus CREATE_CONTENT (unchanged). No error codes listed; one processing error example ("Resolution too low...").

## Verification

**Commands:**
- `backend/.venv/Scripts/python -m pytest` -- all pass
- `cd frontend; npx vitest run; npx tsc --noEmit; npm run build` -- all pass

## Auto Run Result

Status: done

**Summary.** A Facebook Page Story now takes one image or one video. A video publishes through the verified Page Stories upload session (start on `/video_stories`, hosted `file_url` upload on rupload, durable status wait, finish as the single non_idempotent terminal step), captured to `campaign_posts` with Meta's `post_id` and the `/stories` link. Image Stories keep the 28.7 photo flow. The status line now decides per selected item for Instagram and Facebook video Stories.

**Files.**
- `backend/app/integrations/meta.py` -- video Story start and finish, Story refusal wording, `FacebookVideoKind`, read-back by `media_id`.
- `backend/app/services/publish_dispatch.py` -- video actions on the Story step, Story-worded status classification, video-only reconcile.
- `backend/app/services/publishing.py` -- stamp first, media-type branch, video Story plan and publisher, image or video wording.
- `backend/app/services/post_formats.py`, `platform_limits.py`, `video_constraints.py` -- pair membership, text note, entry note.
- `backend/app/services/video_publish.py`, `pre_publish_validation.py`, `routers/campaigns.py`, `routers/campaign_media.py` -- status line per selected item.
- `frontend/lib/types.ts`, `components/campaigns/SocialPostEditors.tsx`, `StoryMediaChooser.tsx`, `MediaFormatPreview.tsx` -- chooser mounted for Facebook, wording.
- Tests: new `backend/tests/services/test_facebook_video_story_publish.py`; wording updates in the 28.7, 29.4, 29.5, 29.6 and engine tests; frontend chooser and editor tests.

**Review.** 8 patches applied, 5 deferred (also in deferred-work.md), 14 rejected (by design or noise: stamping without time limit as in 29.5, `already_published` handled like other Stories, stable storage URL in the fingerprint, Reel helper names, swallowed lookup logging level).

**Follow-up review recommended:** true (patched high 0, medium 3, low 5; score 3x3 + 5 = 14).

**Verification.** Backend pytest 2774 passed, 0 failed; frontend vitest 641 passed; `npx tsc --noEmit` clean; `npm run build` passed. No live API calls.

**Residual risks.** Live checks listed in deferred-work.md (rupload OAuth header for Stories, status phases for Stories, `post_id` presence, refusal codes).
