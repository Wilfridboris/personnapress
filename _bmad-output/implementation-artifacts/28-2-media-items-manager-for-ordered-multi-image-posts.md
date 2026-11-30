---
title: 'Media Items manager for ordered multi-image posts'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '2314760397f86f1cb74b070b78f29afc862eddad'
baseline_revision: '2314760397f86f1cb74b070b78f29afc862eddad'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
  - '{project-root}/.claude/skills/web-uiux-architect/SKILL.md'
warnings: ['oversized']
deferred:
  - 'No UI for pool image alt text (the upload endpoint accepts alt; the manager never sends it)'
  - 'No unique index on media_items (campaign_id, url); legacy-image idempotency relies on the advisory lock plus URL check'
  - 'Deleted pool images are not removed from storage (by design); only a failed upload cleans up its own object'
  - 'Pool sync backfill is not batched (fetchall plus one INSERT per campaign)'
  - 'No live-Postgres run of the migration (enum add plus backfill) or of the pg_advisory_xact_lock lock; mocked sessions only'
  - 'WEBP accepted in the pool but not by LinkedIn multi-image; 28.5 must convert or warn'
  - 'Slide caption length checked only against the platform text limit; 28.5 decides the LinkedIn altText cap'
  - 'No rate limit on the pool upload route (no upload route in the project uses the slowapi limiter); the 100-image pool cap bounds a campaign'
  - 'Switching X away from feed still clears the local x_post (pre-existing 27.7 behavior, now also for Multi-image)'
  - 'Live Instagram carousel cap (10 vs 20) unverified; change only INSTAGRAM_CAROUSEL_RANGE if needed (28.3)'
---

<intent-contract>

## Intent

**Problem:** A Campaign can hold only one legacy image (`image_url`), the `media_items` pool has no API or UI, images generated or uploaded since the Epic 27 backfills never reach the pool, and there is no content shape, format key, or count limit for carousel and multi-image posts. Stories 28.3, 28.4, 28.5 and 28.11 cannot start without these.

**Approach:** Settle the multi-image format key and media count limits, add the carousel/multi-image content shape to the registry, expose the Campaign media pool and a per-post ordered `media_refs` selection through new endpoints, keep the legacy image in the pool, and add a keyboard-operable Media Items manager to the composer for posts whose format takes media.

## Boundaries & Constraints

**Always:**
- Format keys: `carousel` is the Instagram swipeable carousel; a NEW enum value `multi_image` is X and LinkedIn multi-image. LinkedIn "carousel" stays `(linkedin, document)` per AD-14. Both keys share one content model `caption: str` (may be empty) plus `slides?: [{caption?: str}]`; `CONTENT_SCHEMA_VERSION` becomes 2.
- Media count ranges live only in `backend/app/services/platform_limits.py` as `MediaCountRange` constants: `INSTAGRAM_CAROUSEL_RANGE` 2 to 20 (Meta's current docs), `X_MULTI_IMAGE_RANGE` 1 to 4 (X API v2 `media.media_ids`), existing `LINKEDIN_MULTI_IMAGE_RANGE` 2 to 20, all reachable through `media_count_range(platform, post_format)`. The frontend reads limits from the API, never hardcodes them.
- `media_refs` stays a list of media_item id strings (AD-2). Per-slide captions live in `content.slides`, index-aligned with `media_refs`; every write keeps the two aligned (reorder, remove, pool delete).
- Order is written only by the new selection endpoint and pool delete; approve, schedule, publish capture and format switch never rewrite `media_refs`.
- A selectable format with no publisher yet (`carousel`, `multi_image` until 28.3 to 28.5) is never silently published as a feed post: publish/schedule gate returns 422 and the dispatcher marks the leg failed with a plain message.
- Ownership checked on every route (404 for a foreign campaign); editing media requires campaign status `pending_approval` or `approved` and an unpublished leg.
- Copy: no em-dash, no double-dash, no emoji, no exclamation marks, never the word "draft" for article state. Touch targets at least 44px; reorder by explicit Move up, Move down, Remove buttons only (no drag); status by text, not color alone. Icons only from `lucide-react`.

**Block If:**
- Postgres or Alembic cannot add an enum value on this stack (would force reusing `carousel` for LinkedIn and contradict AD-14).

**Never:**
- No publish step, platform API call, or registry step for carousel/multi-image (28.3 to 28.5). No slides preview redesign of the Approval Gate (28.11). No drag-to-reorder. No new storage bucket. No deletion of storage objects. No edits to approval-gate layout classes beyond rendering the new editor.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Upload to pool | PNG/JPG/WEBP under 5 MB, editable campaign | 201 media item appended at max(position)+1 | bad type/size/magic 400 with existing image-upload messages |
| Select and order | PUT items [b, a] on an Instagram carousel leg | `media_refs=[b,a]`, `content.slides` aligned, caption kept | id not in this campaign's pool 422; duplicate id 422 |
| Over max | 21 ids on Instagram carousel | rejected | 422 "An Instagram Carousel can have at most 20 images." |
| Wrong format | PUT media on a feed or poll leg | rejected | 422 plain message |
| Published leg | PUT on a published leg | rejected | 409 "Images cannot change after publishing." |
| Under min | 1 image on Instagram carousel | review `validation.messages` names the 2 to 20 range; approve blocked by existing UI rule | publish 422 |
| Pool delete | item referenced by unpublished legs | 204; id and its slide removed from those legs, order of the rest kept | item in a published leg 409 |
| Legacy image | generation, regeneration, or image PATCH sets `image_url` | pool gains that URL once (idempotent, race-safe) | none |
| Not publishable yet | carousel leg, publish now or scheduled fire | publish endpoint 422; dispatcher marks leg failed, posts nothing | message "Instagram Carousel publishing is not available yet." |
| Format switch | feed to carousel | content seeded `{caption: resolved platform text}`; `media_refs` preserved | none |

</intent-contract>

## Code Map

- `backend/app/db/repositories/models.py` L52 `PostFormat` (add `multi_image`), L328 `CampaignPost` (`media_refs` JSONB), L400 `MediaItem`.
- `backend/alembic/versions/` -- head `cbaea88e6e0c`. Pattern for enum add: `20260930_1815_be4ddcd305bd_*` (`autocommit_block`, `ADD VALUE IF NOT EXISTS`). Pattern for backfill: `20261002_1425_cbaea88e6e0c_*` (`_backfill(bind)` unit-testable, test `tests/test_backfill_orphan_media_f10.py`).
- `backend/app/services/platform_limits.py` -- `MediaCountRange`, `LINKEDIN_MULTI_IMAGE_RANGE`; add the new ranges and lookup.
- `backend/app/services/post_formats.py` -- `VALID_FORMATS_BY_PLATFORM`, display names; add media formats, `MEDIA_SELECTION_FORMATS`, publish readiness.
- `backend/app/schemas/content_schemas.py` -- registry `CONTENT_SCHEMAS`, `validate_content`, `parse_content`.
- `backend/app/services/pre_publish_validation.py` -- `validate_post` (review + approval), `validate_campaign_for_publish` (publish/schedule gate; called from `routers/publishing.py`).
- `backend/app/services/publishing.py` -- `_resolve_platform_content` L168 (seed caption), `dispatch_publish` L1371 and `dispatch_publish_for_platform` L1187 (add the not-publishable guard; results vocabulary: any non-success string is a failure).
- `backend/app/db/repositories/media_items.py`, `campaign_posts.py` (`set_post_format` keeps `media_refs`; `upsert_campaign_post` on-conflict set excludes `media_refs`; `set_publish_failure`).
- `backend/app/routers/campaigns.py` -- GET/PATCH post-formats L582/L658, `patch_campaign_image` L339; `routers/images.py` upload validation helpers to reuse; `app/main.py` L66 router registration.
- `backend/app/services/image.py` L252, L313, L418 -- the three `campaign.image_url = public_url` writes.
- `frontend/lib/types.ts` L20 `PostFormat`, L46 `CampaignPostFormatState`; `frontend/lib/api.ts` `campaignsApi`, `imagesApi.upload` multipart pattern; `frontend/hooks/useCampaignPostFormats.ts`.
- `frontend/components/campaigns/SocialPostEditors.tsx` -- per-platform sections; only X renders `FormatSelector` today. `FormatSelector.tsx` labels map. Tests in `frontend/__tests__/components/`.

## Tasks & Acceptance

**Execution:**
- `backend/app/db/repositories/models.py`, new migration `backend/alembic/versions/*_add_multi_image_post_format_and_pool_sync.py` -- add `multi_image`; migration adds the enum value and backfills a pool row for every campaign whose current `image_url` is not yet in its pool; unit test the backfill.
- `backend/app/services/platform_limits.py` -- ranges plus `MEDIA_COUNT_RANGES` and `media_count_range()`.
- `backend/app/services/post_formats.py` -- instagram `[feed, carousel]`, linkedin `[feed, multi_image]`, x `[feed, poll, thread, multi_image]`; display names; `MEDIA_SELECTION_FORMATS`; `PUBLISHABLE_FORMATS_BY_PLATFORM` (today feed everywhere plus x poll/thread) with `is_format_publishable()` and `format_not_publishable_message()`.
- `backend/app/schemas/content_schemas.py` -- `CarouselSlide`, `CarouselContent`, register for both keys, version 2.
- `backend/app/services/pre_publish_validation.py` -- `validate_post(..., media_refs=None)` adds count and caption-length rules for media formats; `validate_campaign_for_publish` passes `media_refs` and adds the not-publishable violation.
- `backend/app/db/repositories/media_items.py`, `campaign_posts.py` -- append with advisory lock, `ensure_media_item_for_url`, get/delete, `set_media_selection`, strip-ref helper.
- `backend/app/routers/campaign_media.py` (new) + `app/main.py` -- GET/POST/DELETE `/campaigns/{id}/media-items`, PUT `/campaigns/{id}/post-formats/{platform}/media`.
- `backend/app/routers/campaigns.py`, `app/schemas/campaign.py` -- state gains `media_refs`, `media_limits`, `publish_ready`; format switch seeds caption; image PATCH syncs the pool. `backend/app/routers/images.py` -- extract shared upload validation.
- `backend/app/services/image.py`, `backend/app/services/publishing.py` -- pool sync on image writes; dispatcher guard in both chains.
- Backend tests covering every matrix row plus registry, limits, and order preservation through approve and publish capture.
- `frontend/lib/types.ts`, `lib/api.ts`, `hooks/useCampaignMedia.ts` -- types, API calls, TanStack Query hooks.
- `frontend/components/campaigns/MediaItemsManager.tsx` (new), `SocialPostEditors.tsx`, `FormatSelector.tsx` -- manager with upload, pool, ordered selection, per-slide captions, count indicator and live announcements; caption field; selectors for LinkedIn and Instagram; vitest coverage.
- `_bmad-output/implementation-artifacts/epic-28-context.md`, `deferred-work.md`, architecture spine naming row -- record both decisions and the surface for 28.3 to 28.11.

**Acceptance Criteria:**
- Given a Campaign in the composer with a media format selected, when the user uploads images, adds them to the post, and uses Move up, Move down, and Remove (keyboard or pointer), then the saved `media_refs` order matches what is shown and survives reload; all data comes from TanStack Query.
- Given carousel or multi-image content, when written or read, then it passes through the registry model (extra keys rejected).
- Given an ordered selection, when the Campaign is edited, approved, scheduled, and published, then `media_refs` is unchanged by those paths.
- Given the epic-28 context, when 28.3 to 28.5 start, then the format key and limits are recorded there with the API surface to use.

## Spec Change Log

## Review Triage Log

### 2026-11-30 - Review pass (25 findings, all patched)
- intent_gap: 0
- bad_spec: 0
- patch: 25 (high 2, medium 10, low 13; severity as triaged during the fix pass)
- defer: 0 from the review (story-level deferrals are listed in frontmatter and deferred-work)
- reject: 0
- addressed_findings:
  - `[high]` `[patch]` Dispatcher guard resolves the ONE active leg with `pick_active_campaign_post` over the platform's rows and blocks only when that leg's format is not publishable; a stray unpublished carousel or multi_image row next to the active feed row no longer fails a feed publish. Tests: stray row, X multi_image.
  - `[high]` `[patch]` Format switch runs `set_post_format(commit=False)` and the caption seed in one transaction with one commit (rollback on error); the PATCH response now includes `validation` like GET.
  - `[medium]` `[patch]` Media writes (selection, upload, delete) also allowed for `failed` and `partially_published` campaigns; the per-leg published check still guards.
  - `[medium]` `[patch]` Pool DELETE returns 409 `MEDIA_ITEM_IS_MAIN_IMAGE` when the item URL is the campaign's `image_url`.
  - `[medium]` `[patch]` Upload deletes the stored object (best effort, `supabase_storage.delete_file`) when the pool write or commit fails, then re-raises.
  - `[medium]` `[patch]` Selection PUT loads only the requested ids (`get_media_items_by_ids`) and rejects non-image media with 422 `MEDIA_NOT_IMAGE`.
  - `[medium]` `[patch]` MediaItemsManager keeps edited caption and slide drafts for images that survive a server update.
  - `[medium]` `[patch]` Captions auto-save on blur when valid and changed; slide captions get a counter and over-limit state; saving is disabled while any caption is over its limit.
  - `[medium]` `[patch]` Order changes send caption and slide captions only when within limits, otherwise the saved values.
  - `[medium]` `[patch]` Focus management: after remove, the next item's Remove, else the previous item's, else the list heading (tabIndex -1); after add or move, fall back to the item's Remove when the target is disabled; the target is always cleared.
  - `[medium]` `[patch]` `campaignMediaApi.upload` shares error parsing with `fetchAPI` (`apiErrorFromBody`), wraps fetch rejection as NETWORK_ERROR and keeps the status; unit tests added.
  - `[medium]` `[patch]` SocialPostEditors always shows the X section for a media-format X leg, and saves dirty feed edits (awaiting `handleSave`) before switching any platform into a media format; a failed save cancels the switch.
  - `[low]` `[patch]` Whitespace-only slide caption stored as absent.
  - `[low]` `[patch]` Pool cap `MEDIA_POOL_MAX_ITEMS = 100` with 422 `MEDIA_POOL_FULL`; no slowapi limiter applied (no upload route uses it).
  - `[low]` `[patch]` PUT media on a destination with no Post Formats returns 422 `MEDIA_NOT_SUPPORTED`.
  - `[low]` `[patch]` Migration backfill skips blank or whitespace `image_url` (`btrim`).
  - `[low]` `[patch]` `publishable_formats` added to the post-format state on GET and PATCH.
  - `[low]` `[patch]` Removed the unused `post_format` parameter of `strip_media_ref` and the unused `_format_value` helper.
  - `[low]` `[patch]` Tests: the three image-service entry points await `ensure_media_item_for_url` with the new URL; direct `append_media_item` test; GET exposes `media_refs`, `media_limits`, `publish_ready`, `publishable_formats`; publish-now and schedule return 422 for carousel and multi_image legs.
  - `[low]` `[patch]` FormatSelector shows "Publishing soon" for formats outside `publishable_formats`; accessible name stays the format name, the note is the description.
  - `[low]` `[patch]` Pool Delete disabled while a selection save is in flight.
  - `[low]` `[patch]` Client-side pre-check rejects files over 5 MB or not png/jpg/jpeg/webp with a toast and skips the network call (limits in one constant in `useCampaignMedia`; server authoritative).
  - `[low]` `[patch]` Read-only caption uses a heading plus `aria-labelledby`; editable caption sets `aria-describedby` only when the counter renders.
  - `[low]` `[patch]` `isMediaPostFormat` uses `MEDIA_POST_FORMATS`.
  - `[low]` `[patch]` MediaItemsManager pool delete flow test: confirm modal, `remove` called, post-formats refetched, 409 shown as a toast.

## Design Notes

Why `multi_image` instead of reusing `carousel`: AD-14 already maps the product word "LinkedIn carousel" to `(linkedin, document)`. Registering `(linkedin, carousel)` for multi-image would recreate the exact Dev A / Dev B key split the adversarial review flagged. A distinct enum value keeps every dispatch key unambiguous, and both keys share one content model so producers and publishers do not fork.

`media_items.position` (deferred from 27.1): pool position is advisory display order only (append = max+1 under a per-campaign advisory lock); the authoritative order of a post is its `media_refs`. No unique constraint.

Selection payload (golden example):
```json
PUT /campaigns/{id}/post-formats/instagram/media
{"items": [{"media_item_id": "b", "caption": "Step two"}, {"media_item_id": "a"}], "caption": "Optional new post caption"}
```

## Verification

**Commands:**
- `cd backend && python -m pytest tests/services tests/test_content_schemas.py tests/test_platform_limits.py tests/test_pre_phase_verifications.py tests/routers tests/workers tests/test_campaigns_router.py tests/test_publishing_router.py tests/test_backfill_*.py -q` -- expected: only the 20 baseline failures remain.
- `cd frontend && npx vitest run` -- expected: new and existing suites pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

Status: done

**Summary:** `multi_image` is the new `post_format` value for X and LinkedIn multi-image (`carousel` stays Instagram only), with a shared `CarouselContent` registry model (schema version 2) and media count ranges in `platform_limits.media_count_range` (Instagram 2 to 20, X 1 to 4, LinkedIn 2 to 20). New `campaign_media` router exposes the Campaign pool (list, upload, delete) and the per-post ordered selection PUT; the legacy `image_url` is kept in the pool by every image write and by the migration backfill. Carousel and multi-image are selectable but not publishable yet: the publish and schedule gate returns 422 and the dispatcher fails the active leg without posting. The composer gains a keyboard-operable Media Items manager (Move up, Move down, Remove, per-slide captions, count indicator, live announcements) for X, LinkedIn and Instagram media legs. Decisions and the API surface for 28.3 to 28.11 are recorded in epic-28-context.

**Files changed:**
- `backend/app/db/repositories/models.py`, `backend/alembic/versions/20261130_1200_a7c2e9d41f38_add_multi_image_post_format_and_pool_sync.py` -- enum value and pool sync backfill.
- `backend/app/services/platform_limits.py`, `post_formats.py`, `pre_publish_validation.py`, `publishing.py`, `image.py` -- ranges, selectable and publishable formats, media validation, dispatcher guard, pool sync.
- `backend/app/schemas/content_schemas.py`, `backend/app/schemas/campaign.py` -- carousel content model, media state fields and request/response schemas.
- `backend/app/db/repositories/media_items.py`, `campaign_posts.py` -- advisory-locked append, URL sync, lookups, selection and strip helpers.
- `backend/app/routers/campaign_media.py` (new), `campaigns.py`, `images.py`, `app/main.py` -- endpoints, shared state builder, single-transaction format switch, shared upload validation.
- `frontend/lib/types.ts`, `lib/api.ts`, `hooks/useCampaignMedia.ts`, `components/campaigns/MediaItemsManager.tsx` (new), `SocialPostEditors.tsx`, `FormatSelector.tsx` -- types, API client, hooks, manager, selectors.
- Tests: `backend/tests/services/test_media_items_manager.py`, `backend/tests/test_backfill_pool_sync_28_2.py` (new); updated `test_content_schemas.py`, `test_post_format_selection.py`, `test_backfill_27_1.py`, `test_campaigns_router.py`, `test_linkedin_metrics.py`; `frontend/__tests__/components/MediaItemsManager.test.tsx`, `__tests__/lib/campaignMediaApi.test.ts` (new); updated `SocialPostEditors.test.tsx`, `FormatSelector.test.tsx`.
- Docs: `epic-28-context.md` (Decisions and API Surface section), `deferred-work.md`, architecture spine naming row.

**Review:** 25 patches applied (high 2, medium 10, low 13), 0 rejected. Follow-up review recommended: true.

**Verification:** backend spec command plus `tests/test_linkedin_metrics.py` and `tests/services/test_image.py` -> 986 passed, 19 failed (the same 19 pre-existing failures as baseline 2314760; the full `tests/` tree also matches baseline: 94 failed, 9 errors before and after, 1620 -> 1691 passed). `npx vitest run` -> 383 passed, 34 failed, all 34 in the 6 pre-existing failing suites (OnboardingFlow, TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus), identical to baseline. `npm run build` -> success.

**Residual risks:** the migration and the advisory lock have not run against a live Postgres; all SQL is verified with mocked sessions. See the frontmatter `deferred` list and deferred-work.

