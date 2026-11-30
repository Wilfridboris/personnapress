# Epic 28 Context: Image and Document Formats

<!-- Generated from planning artifacts. Regenerate with compile-epic-context if planning docs change. -->
<!-- The "Verification Results (Story 28.1, 2026-11-30)" section and the inline notes that point to it are hand-recorded epic notes, not derived from planning docs. Carry them over verbatim on any regeneration (also recorded in 28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md). -->
<!-- The "Decisions and API Surface (Story 28.2, 2026-11-30)" section and the inline notes that point to it are also hand-recorded; carry them over verbatim on any regeneration (also recorded in 28-2-media-items-manager-for-ordered-multi-image-posts.md and deferred-work.md). -->
<!-- The "Decisions and API Surface (Story 28.3, 2026-11-30)" section is also hand-recorded; carry it over verbatim on any regeneration (also recorded in 28-3-publish-instagram-carousel.md and deferred-work.md). -->
<!-- The "Decisions and API Surface (Story 28.4, 2026-11-30)" section is also hand-recorded; carry it over verbatim on any regeneration (also recorded in 28-4-publish-x-multi-image.md and deferred-work.md). -->
<!-- The "Decisions and API Surface (Story 28.5, 2026-11-30)" section is also hand-recorded; carry it over verbatim on any regeneration (also recorded in 28-5-publish-linkedin-multi-image.md and deferred-work.md). -->

Glossary: OQ-3 and OQ-4 are PRD open questions (LinkedIn multi-image range; Meta `config_id` scope names). FR-10 is the PRD requirement for LinkedIn multi-image publishing, built in Story 28.5. "Needs live account verification" is a list in `deferred-work.md` under the Story 28.1 section.

## Goal

Extend PersonnaPress publishing to every image-based and document format by reusing the existing image pipeline on already-connected platforms, and add the ordered Media Items manager UI. After this epic a user can publish Instagram Carousels, X and LinkedIn multi-image posts, LinkedIn Documents (PDF carousels) and Polls, and Instagram and Facebook image Stories. This is Phase 2 of Rich-Media Publishing: format parity is what lets a user publish on-format content without leaving the tool, while the Approval Gate and voice guarantees stay unchanged (nothing auto-publishes).

## Stories

- Story 28.1: Pre-phase verifications for LinkedIn multi-image and Meta scope names
- Story 28.2: Media Items manager for ordered multi-image posts
- Story 28.3: Publish Instagram Carousel
- Story 28.4: Publish X Multi-image
- Story 28.5: Publish LinkedIn Multi-image
- Story 28.6: Publish Instagram Image Story
- Story 28.7: Publish Facebook Image Story
- Story 28.8: Publish LinkedIn Poll
- Story 28.9: Render Campaign content into a LinkedIn Document PDF
- Story 28.10: Upload and publish a LinkedIn Document post
- Story 28.11: Format-aware Approval Gate preview for carousel and multi-image

## Requirements & Constraints

- Format limits, enforced by pre-publish validation that blocks publish with a plain-language message naming the limit: Instagram Carousel 2 to 10 Media Items (planning value; Meta's docs now say up to 20, see Verification Results; Story 28.2 encoded 2 to 20 as `INSTAGRAM_CAROUSEL_RANGE`, see Decisions and API Surface); X Multi-image up to 4 images; Instagram and Facebook Story exactly one image; LinkedIn Poll per LinkedIn's option and duration rules; LinkedIn Multi-image within the range confirmed by the verification story (CONFIRMED 2 to 20 by Story 28.1 on 2026-11-30; import `LINKEDIN_MULTI_IMAGE_RANGE` from `services/platform_limits.py`, never hardcode it).
- Validation messages are non-technical: no raw API error codes, no em-dashes, no double-dashes, no emoji, no exclamation markers.
- Media Item order must survive edit, approval, scheduling, and publish unchanged.
- Every publish captures the platform post ID and permalink and ends in a definite per-platform status. A failed step must never leave a Campaign ambiguous; multi-step publishes record partial progress and are retryable without double-posting.
- LinkedIn Document and Multi-image and Poll apply to personal profiles and organization pages. Org-page publishing ships on the current Development tier (volume-limited). If an org lacks Community Management Standard approval, show a clear pre-publish message and offer personal-profile publishing as a fallback.
- LinkedIn "carousel" is delivered only as a Document (PDF rendered from Campaign content). Native or sponsored carousel and any Advertising API work are out of scope.
- No new OAuth scopes; connected users never reconnect. Instagram publishing requires a Business account (not Creator).
- A Document render failure must not block the Campaign on other platforms; show a plain-language error with a retry option. The rendered PDF is previewable and regenerable before approval.
- Video Stories, Reels, and all video formats are out of scope here (next phase).
- Publish paths emit enough logging to diagnose failures without exposing tokens or credentials.
- Prefer the Alembic CLI for schema revisions; a hand-written revision id is acceptable because the deploy script autogenerates revisions.

## Technical Decisions

- **Dispatch:** `services/publishing.py` owns a `(platform, post_format)` registry, sequencing, resume state, and credential decryption. A new format is a new thin integration function plus a registry entry, never an edit to dispatcher internals. Canonical keys include `(instagram, carousel)`, `(instagram, story)`, and `(linkedin, document)`.
- **Thin steps:** integration functions (`integrations/meta.py`, `twitter.py`, `linkedin.py`) make one external call each, return a typed `PublishStepResult {ref, extra}`, and hold no orchestration, retries, or state. They never write to `campaign_posts`.
- **Orchestrator duties:** append a `{step, ref, done_at}` record to `campaign_posts.meta.publish_progress` after each successful step (retry resumes from the first missing step), fetch the permalink after the terminal step, and set `campaign_posts.status`. Campaign status comes only from the single `derive_campaign_status` function.
- **Media model:** `media_items` are a Campaign-owned shared pool; each `campaign_posts` row holds an ordered `media_refs` list of media item ids. Ordering is per post, never global.
- **Content shapes:** fixed in the versioned per-format registry (one Pydantic model per format). Carousel and multi-image use `caption, slides?: [{caption?}]`; document uses `title, text`; poll uses `question, options, duration_minutes`. Adding the carousel/multi-image shape is a registry version bump; producers validate before write and publishers read through the registry. No ad-hoc keys.
- **Open point to resolve early (RESOLVED by Story 28.2: new enum value `multi_image` for X and LinkedIn; see Decisions and API Surface):** the planned `post_format` enum is `feed, reel, story, carousel, poll, thread, video, document` with no distinct multi-image value, yet X and LinkedIn Multi-image are separate selectable formats. Decide the canonical key for multi-image (reuse `carousel` or add an enum value via migration) before the first multi-image story; escalate to architecture rather than fork naming. Owner: Story 28.2 (it adds the carousel/multi-image registry shape and must settle the key before 28.3, 28.4, 28.5 start).
- **Platform flows:** Instagram carousel is child containers (`is_carousel_item=true`), then a parent container (`media_type=CAROUSEL` with `children`), poll until finished, then publish. Instagram Story is a container with `media_type=STORIES`, then publish; request `media_product_type` to tell a Story apart when reading it back. Facebook image Story posts to `/{page-id}/photo_stories`. X multi-image reuses the chunked `/2/media/upload` INIT/APPEND/FINALIZE flow per image and attaches ordered `media_ids` to one post. LinkedIn uses the MultiImage API, the Poll API, and Documents via `rest/posts` with a document reference (all non-sponsored).
- **Inherited rules:** staggered outbound calls (2s X, 5s LinkedIn); a `jobs` record before every background task; container status polls are bounded with clear timeout handling; scheduling only through APScheduler, never platform-native scheduling.
- **API versions:** Meta Graph v26.0 target (v25.0 in code), X API v2, LinkedIn 202602 for posts. Confirm each is current at phase start. Checked 2026-11-30 (see Verification Results): Meta v27.0 is now latest and v25.0 stays supported until 2028-07-29; LinkedIn 202602 likely sunsets around February 2027 (version bump tracked in deferred-work). The X `/2/media/upload` flow shape has not been re-verified; 28.4 must confirm it.
- **Dual-write note:** non-feed formats write `campaign_posts` only, not the legacy `PublishedPost` table.

## UX & Interaction Patterns

- **Media Items manager:** add images to the Campaign pool and pick an ordered subset per platform post. Reordering uses explicit move-up, move-down, and remove controls. Drag-to-reorder is a banned pattern in v1 and no interaction may be drag-only.
- **Editors:** extend the per-platform social post editor pattern (plain textarea, live counter turning Danger at 95 percent capacity) to carousel/multi-image (ordered media, optional per-slide caption, count indicator such as "2 to 10") and document (title plus text).
- **Approval Gate preview:** slides shown in `media_refs` order with any per-slide caption; the rendered Document PDF slides appear in the same preview area. Keep the existing two-panel layout at `lg`, single column below, and the existing status patterns.
- **Paper Style:** rounded-none, bottom-border inputs, hard 4px offset shadow, no pill shapes. Media thumbnails may keep their own aspect ratio because they are media, not chrome.
- **Accessibility:** WCAG 2.2 AA, 44px minimum touch targets, visible labels (not placeholder-only), correct tab order, status and format conveyed by text and never color alone.
- **Data flow:** server components do session and auth only; all composer, manager, and preview data is fetched client-side with TanStack Query.
- **Copy:** calm-authority microcopy with no em-dashes, double-dashes, emoji, or exclamation markers.

## Cross-Story Dependencies

- Builds on Epic 27: the `campaign_posts` and `media_items` model, dispatch registry, content-schema registry, validation framework, format selector, and Approval Gate preview framework. Independent of Epic 29 (video); either order works.
- 28.1 gates the image-count rule in 28.5 and may file a Meta scope-name remediation task; it does not block the other stories.
- 28.2 (manager plus carousel/multi-image registry shape) precedes the multi-image publishers 28.3, 28.4, 28.5 and the preview in 28.11.
- 28.9 (PDF render) precedes 28.10 (upload and publish); 28.11 displays the 28.9 slide preview.
- 28.8 reuses the poll content shape and poll editor delivered in Epic 27.

## Verification Results (Story 28.1, 2026-11-30)

Checked against current official documentation only; no live API calls were made.

- **OQ-3 LinkedIn Multi-image range: CONFIRMED 2 to 20 images.** Source: [LinkedIn MultiImage API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/multiimage-post-api) (page versions li-lms-2026-01 to 2026-11, updated 2026-04-30). Encoded as `LINKEDIN_MULTI_IMAGE_RANGE` in `backend/app/services/platform_limits.py`; Story 28.5's FR-10 count rule must import it (pattern: `LINKEDIN_MULTI_IMAGE_RANGE.contains(n)`) and never hardcode the numbers. The same page also fixes: images only (`urn:li:image:{id}`), each under 36,152,320 pixels (`LINKEDIN_MULTI_IMAGE_MAX_PIXELS`), JPG, GIF (up to 250 frames), or PNG (`LINKEDIN_MULTI_IMAGE_FORMATS`), optional `altText` up to 4,086 characters, non-sponsored posts only, permissions `w_member_social` (member) and `w_organization_social` (org). Request shape: `POST /rest/posts` with `content.multiImage.images[{id, altText}]`, 201 with the post id in `x-restli-id`.
- **LinkedIn API version:** the code's `LinkedIn-Version: 202602` is covered by the MultiImage docs (202601 to 202611). MultiImage itself needs no bump. However, version 202601 sunsets 2027-01-15, so 202602 is next in line and likely sunsets around February 2027, possibly while Epic 28 is still in flight. A LinkedIn version bump is tracked in deferred-work and should land before then.
- **OQ-4 Meta scope names: deprecated names are NOT in use; no remediation needed.** PersonnaPress uses Facebook Login for Business (`config_id` on the `facebook.com` dialog, no `scope` param), whose permission family is `instagram_*` (`instagram_basic`, `instagram_content_publish`). The January 27, 2025 deprecation renamed only the Instagram Login scopes (`business_*`) to `instagram_business_*`; that rename does not apply to this flow, and switching to `instagram_business_*` would break it. Encoded as `FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS` and `INSTAGRAM_LOGIN_PERMISSION_PREFIX` in `backend/app/integrations/meta.py`, with a regression test guarding the env examples. Sources: [Facebook Login overview](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/overview), [Business Login for Instagram](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login), [Unified Login migration guide](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/migration-guide).
- **Instagram content publishing (Facebook Login path):** needs `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (plus `ads_management` and `ads_read` when the app user holds a Business Manager role on the Page); CAROUSEL and STORIES are covered. Source: [Content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing).
- **Graph API versions:** latest is v27.0 (2026-11-04); v26.0 released 2026-07-29; the code's v25.0 stays available until 2028-07-29. Source: [Graph API changelog](https://developers.facebook.com/docs/graph-api/changelog).

**Follow-ups (filed in deferred-work, none block a non-dependent Epic 28 story):**

- Meta's content publishing doc now states an Instagram carousel limit of 20 items, while the epic says 2 to 10. Story 28.3 should decide (with the architect) which bound to enforce; the planning artifacts were not edited.
- The epic's Meta target of v26.0 is now one version behind (v27.0 is latest). v25.0 remains supported; a version bump is a separate decision.
- Items that docs alone cannot settle are listed under "Needs live account verification" in deferred-work.

**Blocking status:** 28.5 is unblocked (range confirmed). No Epic 28 story is blocked by OQ-4.

## Decisions and API Surface (Story 28.2, 2026-11-30)

**Format keys (settles the open point).** `carousel` is the Instagram swipeable carousel only. A new `post_format` enum value `multi_image` (migration `a7c2e9d41f38`, `ALTER TYPE post_format_enum ADD VALUE IF NOT EXISTS 'multi_image'`) is the key for X and LinkedIn multi-image. LinkedIn "carousel" stays `(linkedin, document)` per AD-14. Dispatch keys for the publisher stories: `(instagram, carousel)` for 28.3, `(x, multi_image)` for 28.4, `(linkedin, multi_image)` for 28.5.

**Selectable formats** (`services/post_formats.py`, `VALID_FORMATS_BY_PLATFORM`): Instagram `[feed, carousel]`, LinkedIn `[feed, multi_image]`, X `[feed, poll, thread, multi_image]`. `MEDIA_SELECTION_FORMATS = {carousel, multi_image}`.

**Not publishable yet.** `PUBLISHABLE_FORMATS_BY_PLATFORM` lists feed everywhere plus X poll and thread. Until a publisher story adds its format there, the publish and schedule gate (`validate_campaign_for_publish`) returns 422 with "Instagram Carousel publishing is not available yet." (or the LinkedIn/X Multi-image equivalent) and the dispatcher's `_reject_unpublishable_format` (both `dispatch_publish` and `dispatch_publish_for_platform`) marks the leg failed via `set_publish_failure` and posts nothing. Each of 28.3, 28.4, 28.5 MUST add its `(platform, format)` pair to `PUBLISHABLE_FORMATS_BY_PLATFORM` together with its `register_step` entry and dispatcher branch; until then the format stays blocked. The guard resolves the platform's ONE active leg with `pick_active_campaign_post` (published row first, else the oldest row), the same rule the selection route uses, so a stray unpublished carousel or multi_image row never blocks an active feed publish.

**Count limits** (`services/platform_limits.py`, the only place they live): `INSTAGRAM_CAROUSEL_RANGE` 2 to 20, `X_MULTI_IMAGE_RANGE` 1 to 4, `LINKEDIN_MULTI_IMAGE_RANGE` 2 to 20, all reachable through `media_count_range(platform, post_format)` (returns `MediaCountRange` or None). Publishers check `media_count_range(...).contains(len(media_refs))`; never hardcode numbers. The frontend reads `media_limits` from the API.

**Content shape** (`schemas/content_schemas.py`, `CONTENT_SCHEMA_VERSION = 2`): both keys use `CarouselContent {caption: str = "", slides: [{caption: str | None}] | None}` with `extra="forbid"`. Publishers read through `parse_content(PostFormat.carousel | PostFormat.multi_image, leg.content)`. A whitespace-only slide caption is stored as absent (`{"caption": null}`).

**Slide captions per publisher.** `content.slides[i].caption` belongs to the image `media_refs[i]`:
- 28.5 LinkedIn Multi-image: map it to that image's `altText` (up to 4,086 characters, `LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS`).
- 28.4 X Multi-image: ignore it. X has no per-image caption; only the post `caption` is the tweet text.
- 28.3 Instagram Carousel: it is per-child caption context only. Instagram has no per-child caption (child containers take no caption), so 28.3 decides whether to ignore it or use it elsewhere. (DECIDED by Story 28.3: published as the child's `alt_text`, capped at 1,000; see Decisions and API Surface (Story 28.3).)

**Order model.** `campaign_posts.media_refs` is the authoritative ordered list of `media_items.id` strings (AD-2). `content.slides[i]` describes `media_refs[i]`; every write keeps them aligned. Only the selection PUT and the pool DELETE write `media_refs`; approve, schedule, publish capture (`upsert_campaign_post` excludes `media_refs` from its on-conflict set), and format switch (`set_post_format` preserves it) never do. `media_items.position` is advisory pool display order only. A publisher resolves images with `media_items` rows by id in `media_refs` order (all ids belong to the campaign's pool; ids are validated on write).

**API surface** (router `app/routers/campaign_media.py`, ownership 404 on every route):
Editable campaign statuses for every write below: `pending_approval`, `approved`, `failed`, `partially_published` (a published leg is still frozen per leg).

- `GET /api/v1/campaigns/{id}/media-items` returns `{items: [{id, url, alt, media_type, position, created_at}]}`.
- `POST /api/v1/campaigns/{id}/media-items` (multipart `file`, optional `alt`) returns 201 with the item appended at `max(position)+1`; PNG, JPG, or WEBP under 5 MB with the article-upload error messages; 422 `MEDIA_POOL_FULL` once the pool holds `MEDIA_POOL_MAX_ITEMS` (100) images; if the pool write fails after the storage upload, the stored object is deleted best effort.
- `DELETE /api/v1/campaigns/{id}/media-items/{item_id}` returns 204 and strips the id and its slide from every unpublished leg (order of the rest kept); 409 when a published leg uses it, and 409 `MEDIA_ITEM_IS_MAIN_IMAGE` when its URL is the campaign's `image_url`. Storage objects are never deleted.
- `PUT /api/v1/campaigns/{id}/post-formats/{platform}/media` with `{"items": [{"media_item_id", "caption"?}], "caption"?}` replaces the ordered selection; 422 for an id outside the pool, a duplicate, an over-maximum count ("An Instagram Carousel can have at most 20 images."), a pool item whose `media_type` is not `image` (`MEDIA_NOT_IMAGE`), or a leg whose format is not carousel/multi_image; 422 `MEDIA_NOT_SUPPORTED` ("Images cannot be selected for this destination.") for a platform with no Post Formats; 409 for a published leg ("Images cannot change after publishing."). An under-minimum selection is saved and surfaced in validation.
- `GET /api/v1/campaigns/{id}/post-formats` (and the `PATCH .../post-formats/{platform}` response, which now also carries `validation`) state gains `media_refs`, `media_limits {min_items, max_items} | null`, `publish_ready` (the active format can be published today), and `publishable_formats` (the subset of `available_formats` publishable today; the format selector marks the others "Publishing soon"); `validation.messages` includes the media count and caption rules. A switch into a media format commits the format change and the seed in one transaction and seeds `content = {caption: <platform text a feed publish would use>, slides: one empty slide per existing ref}`.

**Legacy image in the pool.** Image generation, regeneration, roadmap image generation, and `PATCH /campaigns/{id}/image` call `ensure_media_item_for_url` (idempotent, per-campaign advisory lock), and the migration backfills every campaign whose current `image_url` was missing from its pool.

**UI.** `components/campaigns/MediaItemsManager.tsx` (upload, pool, ordered selection with Move up, Move down, Remove, per-slide captions, count indicator, live announcements) renders inside `SocialPostEditors` for any media-format leg on X, LinkedIn, or Instagram, read-only in the Approval Gate. Data flows through TanStack Query hooks in `hooks/useCampaignMedia.ts`. Story 28.11 owns the slides preview redesign.

## Decisions and API Surface (Story 28.3, 2026-11-30)

**Instagram Carousel is publishable.** `(instagram, carousel)` is in `PUBLISHABLE_FORMATS_BY_PLATFORM`, so the publish and schedule gate and `_reject_unpublishable_format` no longer block it (`unpublishable_formats("instagram") == []`); `publish_ready` is true and the selector no longer shows "Publishing soon" for it. Range stays 2 to 20 from `INSTAGRAM_CAROUSEL_RANGE` (Meta docs, checked 2026-11-30); the epic's 2 to 10 is superseded.

**Meta flow (verified against the content publishing guide and the IG User Media reference, 2026-11-30).** Child `POST /{ig-user-id}/media` with `image_url`, `is_carousel_item=true`, optional `alt_text`; parent `POST /{ig-user-id}/media` with `media_type=CAROUSEL`, `children` (comma-separated, up to 20), `caption`; `GET /{container-id}?fields=status_code` (FINISHED, IN_PROGRESS, ERROR, EXPIRED, PUBLISHED; containers expire after 24 hours; check about once per minute for at most 5 minutes); `POST /{ig-user-id}/media_publish` with `creation_id`. Images must be JPEG per the docs (not enforced; see deferred-work).

**Per-image text.** `content.slides[i].caption` is published as child i's `alt_text` (Instagram has no per-image visible caption). Cap `INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS = 1000`. `platform_limits.slide_caption_limit(platform, fmt)` returns the per-image cap (`SLIDE_CAPTION_LIMITS`, falling back to the platform text limit) and `slide_caption_hint(platform, fmt)` a plain note (`SLIDE_CAPTION_HINTS`). `validate_post` uses `slide_caption_limit`; the post-format state's `media_limits` gains `slide_caption_max_chars` and `slide_caption_hint`, which `MediaItemsManager` renders (counter, 95 percent warning, over-limit block, hint linked by `aria-describedby`). 28.4 (X ignores per-image text) and 28.5 (LinkedIn altText, 4,086) should add their own entries to these two maps rather than branching in the UI.

**Reusable pieces for 28.4 to 28.8.**
- Engine `refs_from` (`run_resumable_publish`): a step call may carry `"refs_from": {kwarg: step_name | [step_names]}`; the engine injects the recorded ref (or list of refs, in order) of EARLIER steps on fresh runs and resumes. Validated before any write: sources must be earlier steps, and an injected kwarg may not overwrite a static kwarg or the chained reply id. 28.4: N `upload` steps then one `tweet` step with `refs_from={"media_ids": [...]}`. 28.5: N image uploads then one post with the image URNs.
- One registered step per `(platform, format)` dispatching on an `action` kwarg, each action ONE integration call (`publish_dispatch.instagram_carousel_step`: `item`, `container`, `await_ready`, `publish`). The only multi-call action is the bounded readiness wait `_await_instagram_container_ready` (constants `INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS = 60`, `INSTAGRAM_CONTAINER_POLL_MAX_CHECKS = 5`), which 28.6 (Instagram image Story: container, ready, publish) can reuse directly with the same thin `meta.get_instagram_container_status` and `meta.publish_instagram_container`.
- `InstagramCarouselError(PlatformError)`: a failure whose message is already plain; the publisher shows it without "instagram returned 422:". Unexpected exceptions surface as a fixed plain message, details only in logs.
- Plan fingerprinting: every step name carries a hash of the account id, ordered images, alt text and caption (`_carousel_fingerprint`), so an edited selection or reconnected account never resumes onto old containers. `prune_instagram_carousel_progress` drops out-of-plan records and rebuilds the whole plan when any unpublished record is older than 23 hours; a recorded publish is never dropped. A publish recorded for an earlier plan stamps the leg published with that media id and returns `already_published`; a published leg returns `already_published` before any validation.
- `_reject_if_invalid(db, campaign, fmt, content, *, platform, media_refs=None)`: `platform` is now a required keyword; media publishers pass `media_refs` so count and per-image rules are re-checked on the scheduled and retry paths.
- Routing: `_active_instagram_carousel_leg` picks the ONE active Instagram leg with `pick_active_campaign_post` (stray-safe) and both `dispatch_publish` and `dispatch_publish_for_platform` route a carousel leg before the legacy feed branch. 28.4/28.5 should mirror this for X and LinkedIn `multi_image` and then add the pair to `PUBLISHABLE_FORMATS_BY_PLATFORM`.
- Image resolution: `_resolve_carousel_images` maps `media_refs` to pool rows with `get_media_items_by_ids` in order and fails with a plain reason for a missing or non-image item.

**Capture.** Non-feed: `campaign_posts` only (no `PublishedPost`). The engine stamps `platform_post_id` = the published Instagram media id (terminal publish step), `permalink` from `meta.fetch_instagram_permalink`, status `published`, and clears any stale `publish_failure`.

**28.11 note.** Per-image text on Instagram is alt text, not a visible caption; the Approval Gate preview should label it as image description for Instagram.

## Decisions and API Surface (Story 28.4, 2026-11-30)

**X Multi-image is publishable.** `(x, multi_image)` is in `PUBLISHABLE_FORMATS_BY_PLATFORM` (`unpublishable_formats("x") == []`), with its `register_step` entry and routing in both dispatcher chains. Range stays 1 to 4 from `X_MULTI_IMAGE_RANGE`; over 4 is blocked pre-publish with "An X Multi-image post can have at most 4 images." Only LinkedIn multi_image is still gated (28.5).

**X flow (re-verified 2026-11-30, settles the 28.1 open point).** Sources: [chunked media upload guide](https://docs.x.com/x-api/media/quickstart/media-upload-chunked) and [Create Post reference](https://docs.x.com/x-api/posts/create-post). Upload is three v2 endpoints, not `command=` params: `POST /2/media/upload/initialize` (JSON `media_type`, `total_bytes`, `media_category=tweet_image`; 5 MB photo limit), `POST /2/media/upload/{id}/append` (multipart `segment_index`, `media`, segments at most 5 MB), `POST /2/media/upload/{id}/finalize`; STATUS polling only when FINALIZE returns `processing_info`. The existing `twitter.upload_media` already does exactly this and is reused unchanged (contract test added). The post is `POST /2/tweets` with `media.media_ids` "in the order given"; the schema says up to 20 ids but the prose limit is 4 photos, which is what `X_MULTI_IMAGE_RANGE` enforces.

**Per-image text.** Never sent to X. `SLIDE_CAPTION_LIMITS[("x", "multi_image")] = X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS` (280) and a `SLIDE_CAPTION_HINTS` note ("X does not show a caption on each image..."), surfaced through `media_limits` as in 28.3; no frontend code changed. X alt text through the media metadata endpoint is a deferred enhancement.

**Pieces added (reusable for 28.5 LinkedIn Multi-image).**
- `twitter.create_tweet_with_media_ids(access_token, text, media_ids)`: one call; reads `detail`, `title`, or `errors[0].message` from error bodies.
- `publish_dispatch.x_multi_image_step` (one registered step, `action` = `upload` | `post`). `upload` reads the image from storage with `_load_x_image` (follows redirects; refuses empty, non-image, GIF, or over 5 MB bodies with a plain `XMultiImageError`; mime from Content-Type, else URL extension) then calls `upload_media`. 28.5 can mirror this: `upload` per image (LinkedIn image upload) then one `post` with `refs_from={"images": [...]}`.
- Shared helpers in `services/publishing.py`, now used by both 28.3 and 28.4: `_active_leg_with_format(db, campaign_id, platform, post_format)` (stray-safe active-leg routing; 28.5 calls it with `linkedin`), `_resolve_media_images(..., missing_reason=, not_image_reason=)`, `_prune_media_progress(progress, plan_names, now, terminal_prefix=, reuse_window=)`, and `_stamp_published_from_earlier_plan(...)`. The Instagram wrappers keep their names and behavior.
- X plan: `build_x_multi_image_step_calls` (N `x_multi_image_upload_{i}_{fp}` steps then `x_multi_image_post_{fp}` with `refs_from={"media_ids": [...]}`); fingerprint covers the X handle (looked up once when creds lack it), ordered image ids and URLs, and caption, but NOT per-image text (never sent). `prune_x_multi_image_progress` rebuilds unposted uploads older than 23 hours (X media ids expire).
- `_publish_x_multi_image`: returns `already_published` for a published leg, re-checks `published` after the locked re-read, ignores earlier-plan post records without a ref, maps `XMultiImageError` to its plain message, `PlatformError` to "X returned N: ...", anything else to a fixed plain message. Token refresh happens in the dispatcher before the call, as for poll and thread.

**Routing.** The X branch of `dispatch_publish` and `dispatch_publish_for_platform` checks `_active_x_multi_image_leg` FIRST (before the poll and thread checks), so a stray multi_image row never hijacks an active feed, poll, or thread leg.

**Capture.** `campaign_posts` only: `platform_post_id` = tweet id, `permalink` = `https://x.com/{handle}/status/{id}` (None when the handle is unknown), status `published`, stale `publish_failure` cleared.

## Decisions and API Surface (Story 28.5, 2026-11-30)

**LinkedIn Multi-image is publishable.** `(linkedin, multi_image)` is in `PUBLISHABLE_FORMATS_BY_PLATFORM` with its `register_step` entry and routing in both dispatcher chains. Every selectable format is now publishable (`unpublishable_formats(p) == []` for every platform), so the 28.2 gate is dormant until a new selectable format arrives; tests prove it with a synthetic gate (`patch.dict` on `PUBLISHABLE_FORMATS_BY_PLATFORM`). Range stays 2 to 20 from `LINKEDIN_MULTI_IMAGE_RANGE`.

**LinkedIn flow (per 28.1 Verification Results, no live calls).** Upload per image with the existing `linkedin.upload_image` (`POST /rest/images?action=initializeUpload` owned by `urn:li:organization:{org_id}` or `urn:li:person:{id}`, then the binary PUT), which gained a `content_type` parameter (default `image/png`, so the feed path is unchanged). Post with the new thin `linkedin.create_multi_image_post(access_token, author, text, [(image_urn, alt_text), ...])`: `POST /rest/posts`, `LinkedIn-Version: 202602`, `content.multiImage.images[{id, altText}]` (blank alt omitted), `lifecycleState=PUBLISHED`, non-sponsored; the post URN comes from `x-restli-id`; a 401 raises "LinkedIn connection expired. Reconnect your LinkedIn account in Connections."; other errors carry LinkedIn's `message`.

**Authors.** `creds.target == "organization"` posts as `urn:li:organization:{org_id}` (no member lookup); otherwise the member id comes from `_get_linkedin_author_urn` once per run. An organization target without `org_id` fails plainly and never falls back silently to the profile.

**Community Management approval (AC2), decided.** Approval cannot be detected without a live call, so the pre-publish surface is the LinkedIn hint plus the existing Connections destination switch, and a 403 on an organization upload or post maps to a plain message: the page may need LinkedIn Community Management approval or the account may not be a page admin, and to publish on the personal profile choose the profile as the LinkedIn destination in Connections, then publish again. The first upload is the first LinkedIn call, so a refused page fails before anything is posted. Live behavior is listed under "Needs live account verification (Story 28.5)".

**WEBP, decided: block, never convert.** Pillow is not installed and adding an image library was not worth it for one format. A WEBP (or any non JPG, PNG, GIF file) is blocked: (1) at the publish and schedule gate (`validate_campaign_for_publish` via `media_file_violations`, by URL extension, message "Image N is a WEBP file. LinkedIn Multi-image posts accept JPG, PNG, or GIF images, so replace it to publish on LinkedIn."); (2) inline on the review surface (`post_format_file_messages` feeds `build_post_format_state(extra_messages=...)`, best effort); (3) in the publisher before any LinkedIn call; (4) in the upload step by magic bytes. `platform_limits.image_url_extension` and `linkedin_multi_image_url_supported` (lowercased, `.jpe` and `.jfif` accepted as JPEG, no extension passes to the byte check) are reusable.

**Image checks in the upload step** (`publish_dispatch._load_linkedin_image(url, image_number)`): format sniffed from bytes (`_sniff_image_format`: png, jpg, gif, webp), pixel count from the header (`_image_dimensions`, PNG, GIF, JPEG SOF) refused at `>= LINKEDIN_MULTI_IMAGE_MAX_PIXELS` (strict), GIF frames counted (`_gif_frame_count`) and refused above `LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES`; an unreadable header is logged and passed on. Messages come from `linkedin_image_message(kind, image_number)` and name the image ("Image 3 in this LinkedIn Multi-image post ...").

**Per-image text.** `content.slides[i].caption` is image i's `altText`: `SLIDE_CAPTION_LIMITS[("linkedin", "multi_image")] = LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS` (4,086) and a `SLIDE_CAPTION_HINTS` note (alt text, JPG/PNG/GIF only). No frontend code changed.

**Plan and retry safety.** `build_linkedin_multi_image_step_calls`: N `li_multi_image_upload_{i}_{upload_fp}` steps (kwargs carry `image_number`), then `li_multi_image_post_{post_fp}` with `refs_from={"image_urns": [...]}` and static `alt_texts` in the same order. Two fingerprints: uploads hash the author and ordered images (an alt text or caption edit keeps recorded uploads); the post hashes author, images, alt text, and caption. `prune_linkedin_multi_image_progress` rebuilds unposted uploads older than 23 hours. `_publish_linkedin_multi_image` returns `already_published` for a published leg (before validation) and after the locked re-read (taken before any LinkedIn call); a post recorded for an earlier plan counts as posted even with an empty URN (201 without `x-restli-id`), stamping the leg rather than posting twice. `LinkedInMultiImageError` messages show as is; 401 maps to a plain reconnect message; other `PlatformError`s show "LinkedIn returned N: ..."; anything else a fixed plain message.

**Routing.** Both chains check `_active_linkedin_multi_image_leg` at the top of the LinkedIn branch, before the `linkedin_post` null check (the caption lives on the leg). `dispatch_publish` keeps the 5 second LinkedIn stagger for the multi-image route.

**Capture and analytics.** `campaign_posts` only: `platform_post_id` = the raw post URN (`urn:li:share:*` or `urn:li:ugcPost:*`, the same form the feed path stores, so `linkedin_metrics` URN routing would accept it), `permalink` = `https://www.linkedin.com/feed/update/{urn}` (helper `linkedin_permalink`), status `published`. LinkedIn analytics (Epic 25) reads `PublishedPost` only, so multi-image posts are not in analytics yet (deferred).

**Reusable for later stories.**
- 28.6 and 28.7 (image Stories): `_resolve_media_images`, `_active_leg_with_format`, `_stamp_published_from_earlier_plan`, the per-image message pattern (`linkedin_image_message`) and byte sniffing helpers (`_sniff_image_format`, `_image_dimensions`) if a Story needs format or size checks before a Meta call.
- 28.8 (LinkedIn poll): `create_multi_image_post` is the template for a thin `/rest/posts` call (author URN, distribution block, `_error_message`, 401 copy); the author resolution (`target`, `org_id`, member lookup), the org 403 mapping, and the org-without-org_id guard in `_publish_linkedin_multi_image` should be lifted into a shared helper when the poll publisher arrives.
- 28.10 (LinkedIn document): same author and error handling; `upload_image` shows the initializeUpload plus PUT shape that `/rest/documents` mirrors; `media_file_violations` is the place to add a document file rule for the gate and the inline review state.
