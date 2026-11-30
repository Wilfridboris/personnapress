---
title: 'Story 29.4: Publish Instagram Reel'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: 'be179c6'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
deferred:
  - summary: >-
      Container ERROR reason is not read, so an ERROR shows a generic plain message.
    evidence: |-
      The status read asks only for status_code; the container status field wording needs live verification.
    location: >-
      backend/app/services/publish_dispatch.py instagram_video_container_status
    severity: low
  - summary: >-
      A container that reads PUBLISHED during the wait fails as already published and is not captured.
    evidence: |-
      The status read carries no media id; same as the 28.3 and 28.6 image paths; the attempt marker prevents a second post.
    severity: low
  - summary: >-
      No cover image or thumb_offset choice; Instagram uses the first frame.
    evidence: |-
      No cover upload or frame picker exists yet.
    severity: low
  - summary: >-
      An unsaved Reel caption in LegVideoPicker is lost on leaving the page or switching format.
    evidence: |-
      The picker saves per action outside the feed editors' dirty state, like MediaItemsManager.
    severity: low
  - summary: >-
      The publish, schedule and approve HTTP routes are not tested with a Reel leg.
    evidence: |-
      They are unchanged and call the tested validate_campaign_for_publish and review-state builder.
    severity: low
---

# Story 29.4: Publish Instagram Reel

<intent-contract>

## Intent

A user can choose Reel for Instagram, pick one of the Campaign's ready videos (Story 29.2), keep or edit the caption (seeded from the Client-voice `instagram_caption`), choose whether the Reel also shows in the Feed, and publish it. Publishing follows the 29.3 PULL recipe on the one durable engine: a thin `(instagram, reel)` step creates a `media_type=REELS` container from the public `video_url`, the durable job polls the container until FINISHED without holding the worker, and the container is published. Capture goes to `campaign_posts` only (media id, permalink read back with `media_product_type`). A video that does not fit Instagram's Reel rules is blocked at approval (review state) and in the publish and schedule gate with plain messages from the constraint-map; it is never re-validated at fire time.

## Acceptance Criteria (from epics-rich-media-publishing.md)

- AC1: Given an approved Campaign with Reel selected for Instagram and a validated Video Asset, when it is published, then a thin `(instagram, reel)` step creates a container with `media_type=REELS` and the public `video_url`, the durable job polls the container until FINISHED, and the Reel is published.
- AC2: Given the Reel publishes, when the orchestrator finishes, then the post ID and permalink are captured (requesting `media_product_type` to distinguish the Reel) and status is set to `published`.
- AC3: Given the video fails Instagram Reel constraints, when the Campaign is validated pre-publish, then publish is blocked with a plain-language message naming the failed constraint.

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py`: `create_instagram_reel_container` (one call, Bearer header, `share_to_feed`), `INSTAGRAM_VIDEO_SUBCODE_MESSAGES`, `InstagramMediaRefusedError`.
- `backend/app/services/publish_dispatch.py`: `instagram_reel_step` (`container`, `status`, `publish`), `instagram_video_container_status` (shared with 29.5), `InstagramVideoProcessingError`, reconcile registration.
- `backend/app/services/publishing.py`: `_resolve_selected_video` (shared PULL helper), `build_instagram_reel_step_calls`, `prune_instagram_reel_progress`, `_instagram_media_permalink_resolver`, `_publish_instagram_reel` (lock first, FN-10), routing at the top of the Instagram branch in both dispatchers.
- `backend/app/services/post_formats.py`: Reel selectable and publishable, `SINGLE_VIDEO_PAIRS`, `VIDEO_OR_IMAGE_PAIRS`, `selection_media_types`, `is_single_video_format`, `takes_video`.
- `backend/app/schemas/content_schemas.py`: `ReelContent` (`caption`, `share_to_feed=True`), version 5.
- `backend/app/services/pre_publish_validation.py`: one-video count rule, `video_selection_violations` (fit via `validate_video`) used by the gate and the review state.
- `backend/app/routers/campaign_media.py`: selection PUT widened (one ready video for a Reel, `share_to_feed`).
- `backend/app/routers/campaigns.py`: format switch drops refs the new format refuses (`_refs_for_format`), Reel seed.
- `backend/app/schemas/campaign.py`: `SetMediaSelectionRequest.share_to_feed`.
- `backend/app/services/platform_limits.py`: Instagram caption hashtag and @ tag limits.
- Existing tests adjusted where `reel` was the example of an unregistered or unselectable format (`test_content_schemas.py`, `test_pre_publish_validation.py`, `test_video_constraints.py`, `test_media_items_manager.py`, `test_post_format_selection.py`).
- `frontend/components/campaigns/LegVideoPicker.tsx` (new), `SocialPostEditors.tsx`, `FormatSelector.tsx`, `lib/types.ts`, `lib/api.ts`, `hooks/useCampaignMedia.ts`.

## Tasks & Acceptance

- [x] Thin Meta call and registered step per the PULL recipe (AC1).
- [x] Publisher, plan, routing in both dispatchers, capture with `media_product_type` (AC1, AC2).
- [x] Selection PUT, content schema, validation at approval and in the gate (AC3).
- [x] UI: Reel label, leg video picker with fit, caption and Feed choice, read-only gate state; 29.3 status line already renders.
- [x] Tests: backend `tests/services/test_instagram_reel_publish.py`, frontend `__tests__/components/LegVideoPicker.test.tsx`.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 16 (high 0, medium 5, low 11)
- defer: 5 (high 0, medium 0, low 5)
- reject: 6 (high 0, medium 0, low 6)
- addressed_findings:
  - `[medium]` `[patch]` A temporary status read failure (5xx, 429, transport) failed the publish; it now counts as still processing within the maximum wait.
  - `[medium]` `[patch]` Editing the video, caption or Feed choice while the Reel was processing would start a second container; the selection PUT now answers 409 MEDIA_PUBLISH_IN_PROGRESS while in flight.
  - `[medium]` `[patch]` The picker resent a saved video that was no longer ready, so caption saves failed; it now sends only a ready choice and says the chosen video is gone.
  - `[medium]` `[patch]` Instagram caption hashtag (30) and @ tag (20) limits were not checked; added for Reels at review state and gate.
  - `[medium]` `[patch]` No test covered the Reel branch of SocialPostEditors or saving feed edits before switching into a Reel; added.
  - `[low]` `[patch]` Known Meta subcodes on media_publish now read as plain messages too.
  - `[low]` `[patch]` Missing connection details gave a generic failure; now a plain reconnect message before any call.
  - `[low]` `[patch]` `_resolve_selected_video` reported a wrong count as a missing video; it takes a count reason.
  - `[low]` `[patch]` MEDIA_NOT_VIDEO wording read as a count rule; reworded.
  - `[low]` `[patch]` Save caption stayed enabled over the limit; disabled with an inline note.
  - `[low]` `[patch]` Feed choice shown for any Instagram leg and plural built by string; shown only when content carries share_to_feed, labels from FORMAT_LABELS.
  - `[low]` `[patch]` Per-item video messages repeated next to the count message; skipped for a wrong count.
  - `[low]` `[patch]` A non-JSON 200 from container creation raised an unexpected error; now a PlatformError.
  - `[low]` `[patch]` Picker showed nothing for a read-only leg whose video is gone; it now says so.
  - `[low]` `[patch]` Added tests: review state with a misfit video, subcode on publish, temporary poll failures, in-flight lock, tags, missing creds.
  - `[low]` `[patch]` Story artifact completed (code map, triage, results).

## Auto Run Result

Implemented the Instagram Reel on the 29.3 PULL recipe (see Code Map and the epic context section). Review: 16 patches applied (medium 5, low 11), 5 deferred (also in deferred-work.md with the live checks), 6 rejected (inherited `slides: null` on ReelContent, a video ref left on a leg switched to Feed (never read, and filtered on the next switch into a media format), a blocking approve action (the 28.x review-state reading was chosen), end-to-end multi-poll continuation (engine-owned and covered by 29.3), long MEDIA_FORMAT_REQUIRED text, and the 300 s wait reading (documented Meta guidance; live item recorded)). Follow-up review recommended: true (patched medium 5, low 11; score 26).

Verification: backend pytest 2608 passed, 0 failed (was 2552); frontend vitest 624 passed, 0 failed (was 613); `npx tsc --noEmit` clean; `npm run build` passes. No live API calls. Residual risk: real Instagram behaviour (processing time, share_to_feed, Bearer header on container creation) is listed under "Needs live account verification (Story 29.4)".

## Design Notes

See "Decisions and API Surface (Story 29.4, 2026-11-30)" in `epic-29-context.md`.

## Verification

- `cd backend && .venv/Scripts/python -m pytest -q`
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build`
