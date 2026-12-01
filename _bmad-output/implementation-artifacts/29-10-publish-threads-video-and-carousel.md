---
title: 'Story 29.10: Publish Threads Video and Carousel'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '9f89b691520680f7e9789bbf30fc7f9713531cf7'
review_loop_iteration: 1
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized', 'multiple-goals']
deferred:
  - summary: >-
      Threads image items are checked for type (JPG or PNG by URL extension) only; the 10:1 shape and 320 pixel width are not checked.
    evidence: |-
      The media pool stores no image dimensions; Threads scales small images up itself, so only the shape can be refused.
    severity: low
  - summary: >-
      A lost threads_publish answer whose container then reads PUBLISHED stays unknown (the user is asked to check).
    evidence: |-
      The container status read does not return the media id, so the engine cannot stamp the post; the failure message says to check the profile first.
    severity: low
  - summary: >-
      An image-only Threads Carousel still waits for the 30 second first check twice (items, then the carousel).
    evidence: |-
      Threads requires finished children before the parent and recommends about 30 seconds before publishing; the wait policy is per pair.
    severity: low
---

<intent-contract>

## Intent

**Problem:** Threads offers Feed only (text, optionally the campaign image). Users cannot publish a Threads video post or a carousel of images and videos.

**Approach:** Ship `(threads, video)` on the 29.3 PULL recipe (VIDEO container from the public URL, durable status wait, `threads_publish`) and `(threads, carousel)` as an ordered mix of the Campaign's images and ready videos (one item container each, one readiness wait over every item, the CAROUSEL parent, its status wait, publish). Both selectable and publishable, routed first in the Threads branch of both dispatcher chains, captured to `campaign_posts` only, validated at approval and in the publish and schedule gate.

## Acceptance Criteria

- Given an approved Campaign with a video or carousel format selected for Threads and valid media, When it is published, Then thin steps run the Threads container flow with the appropriate media types and the durable job completes the publish after any processing.
- Given the post publishes, When the orchestrator finishes, Then the post ID and permalink are captured and status is set to `published`.
- Given the media fails the Threads constraints, When validated pre-publish, Then publish is blocked with a plain-language message naming the failed constraint.

</intent-contract>

## Verified Threads API (2026-11-30)

Source: [Threads posts](https://developers.facebook.com/docs/threads/posts) (no page date), plus the 29.1 sources ([overview media specs](https://developers.facebook.com/docs/threads/overview), [troubleshooting](https://developers.facebook.com/docs/threads/troubleshooting)).

- Video: `POST /{threads-user-id}/threads` with `media_type=VIDEO`, public `video_url`, optional `text`.
- Carousel items: `is_carousel_item=true` with `media_type=IMAGE` (`image_url`) or `VIDEO` (`video_url`); carousel: `media_type=CAROUSEL`, comma-separated `children`, optional `text`; at least 2 and at most 20 children; images and videos may be mixed.
- Publish: `POST /{threads-user-id}/threads_publish` with `creation_id`; wait about 30 seconds first. Container status `GET /{container}?fields=status,error_message` (IN_PROGRESS, FINISHED, PUBLISHED, ERROR, EXPIRED).
- Limits: text 500 characters (`HARD_LIMITS["threads"]`); 250 published posts per profile per rolling 24 hours, a carousel counts as one. Images: JPEG and PNG, at most 8 MB, minimum width 320 (scaled up), at most 10:1, over 4096x4096 scaled down, sRGB (converted).
- Permissions: `threads_basic` and `threads_content_publish`, both already requested by the Threads connection (`threads_auth.py`); no new scope.
- Permalink: read back with `GET /{media-id}?fields=permalink` (existing `fetch_threads_permalink`).
- Auth form: the docs pass `access_token` as a parameter and document no Authorization header for graph.threads.com, so the token stays a parameter: in the form body of every POST (never the URL) and in the query of the status GET only. `app/core/logging_setup.py` raises the httpx and httpcore loggers to WARNING, so the request line is never logged; Threads publishers and the reconcile log exception type names only, never a traceback.

## Decisions

- **Children readiness:** ONE `processing_wait` step (`items_status`) reads every item container (concurrently, at most 5 at once, so a check takes seconds even at 20 items), is pending while any item is not FINISHED, ready only when all are, and fails naming the first item Threads reports ERROR, EXPIRED, PUBLISHED or that can no longer be read. One step keeps one continuation record and stays far inside the 25 s slice and the 15 minute claim TTL; one step per video child would add up to 20 continuations.
- **Selection model:** `MIXED_MEDIA_PAIRS = {("threads", "carousel")}` in `post_formats.py`; `selection_media_types` gives `{"image", "video"}`, so the existing selection PUT accepts an ordered mix (ready videos only, count from `THREADS_CAROUSEL_RANGE`, now in `MEDIA_COUNT_RANGES`). `MediaItemsManager` gains a mixed mode (frontend `MIXED_MEDIA_LEGS` / `takesMixedMedia` in `lib/types.ts`): the ordered list shows a video item with its name, length and fit, the same keyboard Move up, Move down and Remove buttons, labels say "item", and a "Campaign videos" list adds a ready video to the end. Uploading stays in `CampaignVideoPanel`.
- **Per-item text:** Threads has no per-item caption or alt text, so item text is never sent: `SLIDE_CAPTION_LIMITS` (500) and `SLIDE_CAPTION_HINTS` carry the note, and `_UNPUBLISHED_SLIDE_TEXT` keeps it from blocking publish.
- **Validation:** each video item must be ready and fit `validate_video(threads, carousel)`; each image must be JPG or PNG by extension; a missing item or one that is not an image or a video is reported; messages name the position ("Item 2: ..."). Count messages say "items" for a mixed carousel.
- **Errors:** `meta._threads_error` maps 401 or code 190 to the expired message, 429 or throttling codes 4, 17, 32, 613 to the rate-limit message (status kept), 403 or codes 10, 200 to refused, and a 400 naming a media file problem to unsupported media; a non-plain or URL-bearing message becomes a generic line. A status read answering 400, 404 or 410 is a gone container (`GONE`), dropped like ERROR, EXPIRED and PUBLISHED.
- **Status line:** `selected_item_is_video` treats a published or failed Threads Carousel holding at least one video as a video publish; an image-only carousel never does.
- **Preview:** `MediaFormatPreview` shows a Threads Carousel item by item; a video item is a neutral tile (file name and length, `role="img"` with a label). The playable preview is Story 29.11.

## Code Map

- `backend/app/integrations/meta.py`: `create_threads_video_container`, `create_threads_carousel_item`, `create_threads_carousel_container`, `get_threads_container_status`, `publish_threads_container`, `ThreadsRefusedError`, `_threads_error`, message constants.
- `backend/app/services/publish_dispatch.py`: `threads_video_step`, `threads_carousel_step`, `threads_container_status`, `threads_carousel_items_status`, `ThreadsContainerError`, reconcile for both pairs.
- `backend/app/services/publishing.py`: `build_threads_video_step_calls`, `build_threads_carousel_step_calls`, prune helpers, `_publish_threads_video`, `_publish_threads_carousel`, `_active_threads_media_leg`, `_publish_threads_media`, routing in `dispatch_publish` and `dispatch_publish_for_platform`.
- `backend/app/services/post_formats.py`, `platform_limits.py`, `pre_publish_validation.py`: formats, mixed pairs, limits, per-item validation.
- `frontend/components/campaigns/SocialPostEditors.tsx`, `MediaItemsManager.tsx`, `MediaFormatPreview.tsx`, `videoFit.tsx` (shared fit helpers), `LegVideoPicker.tsx`, `frontend/lib/types.ts`.
- Tests: `backend/tests/services/test_threads_video_publish.py`, `test_threads_carousel_publish.py`; frontend `MediaItemsManager`, `MediaFormatPreview`, `SocialPostEditors` tests.

## Verification

- `backend/.venv/Scripts/python.exe -m pytest` (whole tree)
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build`

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 24 (high 3, medium 9, low 12)
- defer: 3 (low 3)
- reject: 4
- addressed_findings:
  - `[high]` `[patch]` Gate and publisher disagreed on a video item's readiness: the gate now also requires `status == "ready"`.
  - `[high]` `[patch]` A deleted, unknown or blank carousel item passed the gate: it is now reported per position at approval and in the gate.
  - `[high]` `[patch]` A 400, 404 or 410 on a container read was re-raised and the dead containers kept: it is now a GONE container failure that drops them.
  - `[medium]` `[patch]` The unsupported-media heuristic matched any 400 naming "url", "media" or "format": it now matches media file problem words only; tests for false positives.
  - `[medium]` `[patch]` Throttling codes rewrote the status to 429 and claimed the 250 a day quota: status kept, message names both.
  - `[medium]` `[patch]` A PUBLISHED status kept its containers, so every retry failed the same way: PUBLISHED is now dropped too.
  - `[medium]` `[patch]` The carousel parent error dropped Threads' reason: kept through one shared `_threads_detail_suffix` (also removing the duplicated cleanup).
  - `[medium]` `[patch]` Up to 20 concurrent status reads: capped at 5 with a semaphore.
  - `[medium]` `[patch]` Video items flashed "unavailable" while videos loaded: loading and error states in the manager and the preview.
  - `[medium]` `[patch]` Status line lookup failed on one malformed ref: refs parsed one by one.
  - `[medium]` `[patch]` Non-JSON or URL-bearing Threads messages could reach the user: replaced by a generic line.
  - `[medium]` `[patch]` Missing tests for a 4xx status read, the gate's unready and missing items: added.
  - `[low]` `[patch]` "items" wording keyed on `takes_video`: now `is_mixed_media_format`.
  - `[low]` `[patch]` Unused `THREADS_IMAGE_MAX_BYTES` and an unreachable 8 MB note in the hint: removed, recorded as not enforced.
  - `[low]` `[patch]` Dead "not a JPG or PNG file" branch: removed.
  - `[low]` `[patch]` Threads reuse window borrowed from Instagram: own `_THREADS_CONTAINER_REUSE_WINDOW`.
  - `[low]` `[patch]` Tracebacks logged with `exc_info` could carry a URL with the token: type names only; test.
  - `[low]` `[patch]` Two active-leg reads per Threads dispatch: one `_active_threads_media_leg` read.
  - `[low]` `[patch]` `ThreadsVideoProcessingError` also used for images and the carousel: renamed `ThreadsContainerError`.
  - `[low]` `[patch]` Fit helpers exported from a component file: moved to `components/campaigns/videoFit.tsx`.
  - `[low]` `[patch]` The preview video tile had no accessible name: `role="img"` with "Item N of M: video name, length".
  - `[low]` `[patch]` Unindented fragment in the Threads section: re-indented.
  - `[low]` `[patch]` Tests for JPEG aliases and extensionless URLs, a parent ERROR at publisher level, discard keeping a recorded publish, an unknown media type, more than 20 items, a video query error: added.
  - `[low]` `[patch]` Continuation routing noted in the dispatcher comment (it re-enters through `dispatch_publish_for_platform`, which the routing tests cover).
- rejected: stale Threads feed text after leaving Feed (same as the Instagram and Facebook Reel legs: dirty feed text is saved before the switch, the hidden value is unchanged); Add enabled for a video that does not fit (same as `LegVideoPicker`; the fit line and the gate say so); import order (no linter rule in the project); module docstring line length.

## Auto Run Result

Status: done
Both formats built. Backend whole tree, frontend vitest, `tsc --noEmit` and `npm run build` green. No live API calls, no migration (Alembic head `d3b8f61a2c47`).
