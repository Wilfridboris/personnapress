---
title: 'Publish Instagram Image Story'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '37fd17f537e43c3712114cf930cf84150ebcc852'
baseline_revision: '37fd17f537e43c3712114cf930cf84150ebcc852'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings: []
deferred:
  - summary: >-
      Story images are not checked for JPEG or the 8 MB limit before publish; a PNG or WEBP Story reaches Meta and fails there.
    evidence: |-
      INSTAGRAM_STORY_IMAGE_FORMATS and INSTAGRAM_STORY_MAX_IMAGE_BYTES are recorded only. Same pre-existing gap as the Instagram feed and carousel paths (28.3 deferred item); the pool caps uploads at 5 MB, generated images are PNG.
    location: >-
      backend/app/services/platform_limits.py
    severity: medium
  - summary: >-
      A publish recorded on another format row of the same platform (a carousel that went live but whose stamp failed) does not stop a later Story publish after a format switch.
    evidence: |-
      publish_progress is per (platform, format) row and the format lock only checks status published. Cross-format pre-existing gap shared by every media format.
    location: >-
      backend/app/services/publishing.py _publish_instagram_story
    severity: low
  - summary: >-
      A Story disappears after 24 hours, but the stored permalink stays on the leg and is shown as a live link.
    evidence: |-
      campaign_posts.permalink has no expiry; no Story-aware display yet (28.11 owns the preview).
    location: >-
      backend/app/services/publishing.py, Approval Gate preview
    severity: low
---

<intent-contract>

## Intent

**Problem:** Instagram offered Feed and Carousel only. A user could not publish a single-image Instagram Story.

**Approach:** Make `story` a selectable, publishable Instagram media format with exactly one pool image. Register one `(instagram, story)` step dispatching on `action` (`container` with `media_type=STORIES`, bounded `await_ready`, `publish`), run it through `run_resumable_publish`, read back `permalink` with `media_product_type`, route an active Story leg in both dispatcher chains, and say plainly in validation and the editor that Stories show no caption.

## Boundaries & Constraints

**Always:**
- Count from `INSTAGRAM_STORY_RANGE` (exactly one) through `media_count_range`; never hardcode.
- Meta flow per the IG User Media reference (checked 2026-11-30): `POST /{ig-user-id}/media` with `media_type=STORIES` and `image_url` only (no `caption`, no `alt_text`), status poll, `media_publish`, then `GET /{media-id}?fields=permalink,media_product_type`.
- Text is never silently dropped: a caption or image text on a Story blocks publish with a plain message; the editor shows a note instead of empty text fields and keeps a field visible while it still holds text.
- Reuse 28.3 rules: fingerprinted step names, 23-hour container rebuild, never republish, locked re-check, earlier-plan stamp.
- `campaign_posts` only; plain failure reasons; tokens never logged or recorded.

**Block If:** none expected.

**Never:** no new OAuth scope (Stories are covered by `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`; never `instagram_business_*`), no live API calls, no image conversion, no Facebook Story publisher (28.7), no video (Epic 29), no `alembic/env.py` edits.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | approved, 1 image, no text | STORIES container, ready, publish; leg published with media id and permalink | none |
| No image / two images | 0 or 2 refs | "An Instagram Story needs exactly one image." at gate and publisher; selection write refuses a second image | no Meta call |
| Caption or image text | text present | "Instagram Stories do not show a caption..." / "...Remove the text on the image..." | no Meta call |
| Container ERROR, EXPIRED, PUBLISHED, timeout | status poll | Story-worded plain message | leg failed |
| Publish fails | 5xx | leg failed; retry reuses the container | none |
| Stale container | unpublished record older than 23 h | whole plan rebuilt | none |
| Image swapped after dispatch | locked row differs from snapshot | locked row validated and published | none |
| Earlier plan published | publish record of another plan | `already_published`, leg stamped | no Meta call |
| Product type not STORY | read-back | warning logged, leg still captured | none |
| Format switch into Story | feed leg with text | seeded with an empty caption; platform text stays on the campaign | none |

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py` -- `create_instagram_story_container`, `fetch_instagram_media_details`.
- `backend/app/services/publish_dispatch.py` -- `InstagramPublishError` (alias `InstagramCarouselError`), per-kind container messages, `_await_instagram_container_ready(kind=)`, `instagram_story_step`.
- `backend/app/services/publishing.py` -- `_active_instagram_story_leg`, `_story_fingerprint`, `build_instagram_story_step_calls`, `prune_instagram_story_progress`, `_instagram_story_permalink_resolver`, `_publish_instagram_story`, routing in both chains.
- `backend/app/services/platform_limits.py` -- `INSTAGRAM_STORY_*` constants, `MEDIA_TEXT_NOTES`, `MEDIA_FORMATS_WITHOUT_TEXT`, `media_text_supported`, `media_text_note`.
- `backend/app/services/post_formats.py` -- Instagram `story` selectable, media, publishable, display names.
- `backend/app/schemas/content_schemas.py` -- `StoryContent`, version 3.
- `backend/app/services/pre_publish_validation.py` -- exact-count wording, no-text rule, unreadable-content message.
- `backend/app/schemas/campaign.py`, `backend/app/routers/campaigns.py`, `campaign_media.py` -- `MediaLimits.text_supported` / `text_note`, empty Story seed, selection error copy.
- `frontend/lib/types.ts`, `components/campaigns/FormatSelector.tsx`, `components/campaigns/MediaItemsManager.tsx` -- `story` type, label, note in place of text fields.

## Tasks & Acceptance

**Execution:**
- [x] Thin STORIES container call and media details read-back.
- [x] Registered step, generalized error class and readiness wait.
- [x] Plan, fingerprint, pruning, publisher, routing.
- [x] Format, limits, schema, validation, post-format state, seed.
- [x] Frontend type, label, Story note and exact-count text.
- [x] Tests: new `tests/services/test_instagram_story_publish.py` (49); updates in `test_media_items_manager.py`, `test_post_format_selection.py`, `test_content_schemas.py`; frontend `MediaItemsManager.test.tsx` (+3), `FormatSelector.test.tsx` (+1).
- [x] Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with Instagram Story and one image, when published, then the thin `(instagram, story)` step creates a `media_type=STORIES` container and publishes it, each action returning `PublishStepResult`.
- Given the Story publishes, when the orchestrator finishes, then the media id and permalink are captured (read with `media_product_type`) and the leg is `published`.
- Given no image or more than one image, when validated pre-publish, then publish is blocked with "An Instagram Story needs exactly one image."

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 8 (high 0, medium 1, low 7)
- defer: 3 (high 0, medium 1, low 2)
- reject: 14 (high 0, medium 0, low 14)
- addressed_findings:
  - `[medium]` `[patch]` The publisher validated and published from the dispatcher snapshot; it now takes the row lock first and validates and publishes the locked row (image swap and late caption tests added); a vanished Story row fails plainly.
  - `[low]` `[patch]` Unreadable Story content passed validation silently; it now reports "This Instagram Story could not be read..." (test added).
  - `[low]` `[patch]` "Remove the text for image 1" read oddly for a one-image Story; it now says "the text on the image".
  - `[low]` `[patch]` The timeout sentinel shared the Graph status map and an unknown kind fell back to carousel copy; timeout messages are separate and an unknown kind raises before any call (test added).
  - `[low]` `[patch]` The image-only rule and its note were two maps that could drift; the rule now derives from `MEDIA_TEXT_NOTES` (test added).
  - `[low]` `[patch]` The publisher silently used the first of several images if validation ever let more through; it now fails instead.
  - `[low]` `[patch]` Untested enum arguments for `media_text_supported` / `media_text_note`; test added.
  - `[low]` `[patch]` A stray comment in the frontend Story test did not match its assertion; corrected.
- rejected (noise or by design): persisting `media_product_type` (AC asks to request it; mismatch is logged, recorded as a decision); "instagram returned N" reasons (existing publisher pattern since 27.x); permanent never-republish after an earlier-plan publish (deliberate rule); zero-image selection saves (under-minimum saves are by design, 28.2); slides beyond `media_refs` (the selection route keeps them aligned); early return for future rules (hypothetical); schema version bump without a new field (a new registered shape is a registry change); fingerprint separator style; count wording "1 image" vs "one image" (cosmetic, both plain); read-only view warning (validation list renders in read-only too); constants-only test (documents the recorded spec); mocked Meta (project rule: no live calls, listed for live verification); 44px and contrast (no new controls; the note reuses the existing hint style); carousel-to-Story selection trimming (the count message tells the user what to fix).

## Design Notes

```python
[{"name": "ig_story_container_<fp>", "kwargs": {"action": "container", "image_url": url, ...}},
 {"name": "ig_story_ready_<fp>", "kwargs": {"action": "await_ready", ...}, "refs_from": {"creation_id": "ig_story_container_<fp>"}},
 {"name": "ig_story_publish_<fp>", "kwargs": {"action": "publish", ...}, "refs_from": {"creation_id": "ig_story_container_<fp>"}}]
```

`<fp>` hashes the Instagram account, the media item id, and its URL (a Story sends no text).

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest tests -q` -- expected: failure set identical to HEAD baseline (95 failed, 9 errors).
- `cd backend && .venv/Scripts/python -m pytest tests/services tests/test_content_schemas.py -q` -- expected: pass.
- `cd frontend && npx vitest run __tests__/components/MediaItemsManager.test.tsx __tests__/components/FormatSelector.test.tsx __tests__/components/SocialPostEditors.test.tsx` -- expected: pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

Status: done

**Summary:** Instagram image Stories publish. `story` (already in the `post_format` enum and the database type since migration 9b124bc58957, so no migration) is now a selectable, media-selection, publishable Instagram format with exactly one pool image (`INSTAGRAM_STORY_RANGE`). The thin `create_instagram_story_container` sends `media_type=STORIES` and `image_url` only; the existing `get_instagram_container_status` and `publish_instagram_container` are reused through one registered `(instagram, story)` step (`container`, `await_ready`, `publish`). `_publish_instagram_story` takes the row lock, validates the locked row, resolves the pool image, applies a fingerprinted plan, prunes stale or out-of-plan progress, stamps an earlier-plan publish instead of posting twice, and runs the engine; capture is `campaign_posts` only with the media id and the permalink read together with `media_product_type` (a non-STORY value is logged). Stories show no caption: validation blocks any caption or image text with a plain message, the switch into Story seeds an empty caption, and the editor shows a note in place of the text fields while keeping any leftover text editable so it can be cleared.

Process note: planning and implementation ran inline per the dispatching instructions; only the four review layers ran as subagents, fed the diff through a scratch file.

**Files changed:**
- `backend/app/integrations/meta.py` -- STORIES container and media details read-back.
- `backend/app/services/publish_dispatch.py` -- shared error class, per-kind readiness messages, Story step.
- `backend/app/services/publishing.py` -- Story plan, publisher, routing.
- `backend/app/services/platform_limits.py` -- Story constants and image-only text rule.
- `backend/app/services/post_formats.py` -- `story` selectable and publishable on Instagram.
- `backend/app/schemas/content_schemas.py` -- `StoryContent`, version 3.
- `backend/app/services/pre_publish_validation.py` -- exact-count and no-text messages.
- `backend/app/schemas/campaign.py`, `backend/app/routers/campaigns.py`, `backend/app/routers/campaign_media.py` -- text flags in `media_limits`, empty seed, selection error copy.
- `frontend/lib/types.ts`, `frontend/components/campaigns/FormatSelector.tsx`, `frontend/components/campaigns/MediaItemsManager.tsx` -- Story type, label, note.
- Tests: `test_instagram_story_publish.py` (new), `test_media_items_manager.py`, `test_post_format_selection.py`, `test_content_schemas.py`, `MediaItemsManager.test.tsx`, `FormatSelector.test.tsx`.
- Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Review:** 8 patches (medium 1, low 7), 3 deferred, 14 rejected. Follow-up review recommended: true (score 3 x 1 + 7 = 10).

**Verification:**
- `python -m pytest tests` (whole backend): 95 failed, 9 errors, 1923 passed. Same counts as the HEAD baseline; the failing tests in the touched-adjacent router files (`routers/test_campaigns.py`, `routers/test_publish_retry.py`, `routers/test_publishing.py`, `test_campaigns_router.py`, `test_publishing_router.py`) are identical, test by test, to HEAD `37fd17f` with the change stashed.
- `python -m pytest tests/services tests/test_content_schemas.py`: 666 passed (49 in the new Story file).
- `npx vitest run` (whole frontend): 34 failed, 496 passed; failures only in the pre-existing OnboardingFlow, TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus files. MediaItemsManager, FormatSelector, SocialPostEditors: 92 passed.
- `npm run build`: success (TypeScript clean).
- No live API calls were made.

**Residual risks:** see frontmatter `deferred` and deferred-work "Needs live account verification (Story 28.6)".
