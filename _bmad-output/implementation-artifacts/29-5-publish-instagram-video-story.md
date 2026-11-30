---
title: 'Story 29.5: Publish Instagram Video Story'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: 'de6bcf1'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
deferred:
  - summary: >-
      A published or failed video Story no longer shows the 29.3 "video published" or "failed" status line.
    evidence: |-
      publish_activity has no media lookup, so a Story leg counts as a video publish only through its durable meta keys (in-flight processing and timeouts still show); this stops image Stories reading as "video published".
    location: >-
      backend/app/services/video_publish.py _is_video_pair
    severity: low
  - summary: >-
      The image-or-video rule is mirrored by hand in the frontend (IMAGE_OR_VIDEO_LEGS).
    evidence: |-
      The format state carries no selection media types; 29.7 must add the Facebook Story to both lists, or expose the types from the API.
    severity: low
  - summary: >-
      A 200 container answer without an id shows developer wording ("instagram returned 200: ... returned no id").
    evidence: |-
      Same pattern in every Instagram container call (28.3, 28.6, 29.4); fix once for all of them.
    severity: low
  - summary: >-
      Four near-identical Instagram container POST helpers.
    evidence: |-
      A shared helper is a refactor across 28.x and 29.4 code; do it with 29.7 or 29.10.
    severity: low
---

# Story 29.5: Publish Instagram Video Story

<intent-contract>

## Intent

A user can choose Story for Instagram and give it one image OR one of the Campaign's ready videos. The image Story (28.6) is unchanged; a video Story follows the 29.3 PULL recipe on the one durable engine: a thin step creates a `media_type=STORIES` container from the public `video_url` (no caption), the durable job polls the container until FINISHED without holding the worker, then publishes it. Capture goes to `campaign_posts` only (media id, permalink read back with `media_product_type`). A video that does not fit Instagram's video Story rules (constraint-map: 3 to 60 seconds, 100 MB, ...) is blocked at approval (review state) and in the publish and schedule gate with plain messages; it is never re-validated at fire time.

## Acceptance Criteria (from epics-rich-media-publishing.md)

- AC1: Given an approved Campaign with Story selected for Instagram and a validated Video Asset, when it is published, then a thin step creates a video STORIES container and the durable job publishes it after processing completes.
- AC2: Given the story publishes, when the orchestrator finishes, then the post ID and permalink are captured and status is set to `published`.
- AC3: Given the video fails Instagram Story constraints, when validated pre-publish, then publish is blocked with a plain-language message naming the failed constraint.

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py`: `create_instagram_video_story_container` (one call, `media_type=STORIES` + `video_url`, no caption, Bearer header, subcode mapping).
- `backend/app/services/publish_dispatch.py`: `instagram_story_step` gains a `video_url` container branch and a `status` action (`instagram_video_container_status(kind="story")`).
- `backend/app/services/publishing.py`: `_publish_instagram_story` stamps a recorded Story publish first, then branches on `_selected_item_is_video`; `build_instagram_video_story_step_calls`, `_publish_instagram_video_story` (Reel shape); neutral missing and count messages.
- `backend/app/services/post_formats.py`: `VIDEO_OR_IMAGE_PAIRS = {(instagram, story)}`, `is_video_or_image_format`.
- `backend/app/services/pre_publish_validation.py`: count wording "one image or one video" for that pair; `video_selection_violations` skips missing items and wrong counts on a Story but flags a blank-URL video.
- `backend/app/services/platform_limits.py`: Instagram Story note says image or video.
- `backend/app/services/video_publish.py`: `_is_video_pair` only for always-video pairs.
- `frontend/components/campaigns/StoryMediaChooser.tsx` (new), `LegVideoPicker.tsx` (`withCaption`), `SocialPostEditors.tsx`, `lib/types.ts` (`IMAGE_OR_VIDEO_LEGS`, `takesImageOrVideo`).
- Tests: `backend/tests/services/test_instagram_video_story_publish.py` (new); adjusted `test_instagram_story_publish.py`, `test_instagram_reel_publish.py`, `test_media_items_manager.py`; frontend `__tests__/components/StoryMediaChooser.test.tsx` (new), `SocialPostEditors.test.tsx`.

## Tasks & Acceptance

- [x] Thin Meta call and the shared Story step's video actions (AC1).
- [x] Publisher branch, plan, capture with `media_product_type` STORY (AC1, AC2).
- [x] Selection, validation at approval and in the gate from the constraint-map (AC3).
- [x] UI: one Image or Video control for the Story leg, captionless video picker, video rules in the Video panel.
- [x] Meta facts verified; Story permalink expiry checked (no UI surface shows it).

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 14 (high 0, medium 5, low 9)
- defer: 4 (high 0, medium 0, low 4)
- reject: 4 (high 0, medium 0, low 4)
- addressed_findings:
  - `[medium]` `[patch]` A Story recorded as published for one media type and then swapped to the other was only stamped on the video path; the stamp now runs under the lock before the media-type branch for both (FN-10).
  - `[medium]` `[patch]` A deleted video on a Story read as "The image ... is no longer available"; the missing message now names an image or video.
  - `[medium]` `[patch]` An image Story read "Instagram: video published" or "failed" in the 29.3 status line; `_is_video_pair` now covers always-video pairs only.
  - `[medium]` `[patch]` If the campaign videos could not load, a saved video was shown as an image; the chooser now says the media cannot show.
  - `[medium]` `[patch]` Video rules were hidden while replacing an image with a video; they now show throughout the Video panel.
  - `[low]` `[patch]` A media lookup error in the new branch escaped without marking the leg failed; now a plain failure.
  - `[low]` `[patch]` A blank-URL video on a Story passed the gate; now flagged.
  - `[low]` `[patch]` Two items on a Story repeated per-item video messages next to the count message; skipped.
  - `[low]` `[patch]` "An Instagram Story can only include an image." reworded to "takes one image or one video".
  - `[low]` `[patch]` Count constant renamed `_IG_STORY_COUNT` (used by both paths).
  - `[low]` `[patch]` Leftover text on a video Story had no control to clear it; a Remove text button now saves an empty caption.
  - `[low]` `[patch]` The captionless picker no longer sends a Feed choice.
  - `[low]` `[patch]` The chooser's panel now follows the saved item again after it changes.
  - `[low]` `[patch]` Stale docstrings (`_publish_instagram_story`, `LegVideoPicker`) updated.

Rejected: the second fetch of the one selected row (one indexed lookup; passing the row through would widen the 28.6 helpers); an end-to-end continuation test for a Story (engine-owned, covered by 29.3, and continuations route through `dispatch_publish_for_platform` to the same publisher); a fire-time re-check of the video fit (AD-9 says never at fire time); Facebook Story wording (29.7 scope).

## Auto Run Result

Implemented the Instagram video Story on the shared `story` key (see Code Map and the epic context section). Review: 14 patches (medium 5, low 9), 4 deferred (also in deferred-work.md), 4 rejected. Follow-up review recommended: true.

Verification: backend pytest 2640 passed, 0 failed (was 2608); frontend vitest 635 passed, 0 failed (was 624); `npx tsc --noEmit` clean; `npm run build` passes. No live API calls. Residual risk: real video Story behaviour (processing time, Bearer header on container creation, rate limit counting) is listed under "Needs live account verification (Story 29.5)".

## Design Notes

See "Decisions and API Surface (Story 29.5, 2026-11-30)" in `epic-29-context.md`.

## Verification

- `cd backend && .venv/Scripts/python -m pytest -q`
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build`
