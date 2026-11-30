# Epic 28 Context: Image and Document Formats

<!-- Generated from planning artifacts. Regenerate with compile-epic-context if planning docs change. -->
<!-- The "Verification Results (Story 28.1, 2026-11-30)" section and the inline notes that point to it are hand-recorded epic notes, not derived from planning docs. Carry them over verbatim on any regeneration (also recorded in 28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md). -->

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

- Format limits, enforced by pre-publish validation that blocks publish with a plain-language message naming the limit: Instagram Carousel 2 to 10 Media Items (planning value; Meta's docs now say up to 20, see Verification Results, decided in 28.3); X Multi-image up to 4 images; Instagram and Facebook Story exactly one image; LinkedIn Poll per LinkedIn's option and duration rules; LinkedIn Multi-image within the range confirmed by the verification story (CONFIRMED 2 to 20 by Story 28.1 on 2026-11-30; import `LINKEDIN_MULTI_IMAGE_RANGE` from `services/platform_limits.py`, never hardcode it).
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
- **Open point to resolve early:** the planned `post_format` enum is `feed, reel, story, carousel, poll, thread, video, document` with no distinct multi-image value, yet X and LinkedIn Multi-image are separate selectable formats. Decide the canonical key for multi-image (reuse `carousel` or add an enum value via migration) before the first multi-image story; escalate to architecture rather than fork naming. Owner: Story 28.2 (it adds the carousel/multi-image registry shape and must settle the key before 28.3, 28.4, 28.5 start).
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
