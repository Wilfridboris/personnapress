---
stepsCompleted: [1, 2, 3, 4]
lastStep: 4
status: 'complete'
feature: 'Rich-Media Publishing'
inputDocuments:
  - '_bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/prd.md'
  - '_bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/addendum.md'
  - '_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md'
  - '_bmad-output/planning-artifacts/architecture.md'
  - '_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/DESIGN.md'
  - '_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md'
project_name: PersonnaPress
user_name: Boris
date: '2026-09-24'
epic_numbering_note: 'Continuation feature. Rich-Media epics are numbered from 27 onward (epics 1-26 already in use; epic 26 is Voice Fidelity v2) so the shipped epics in epics.md remain the source of truth for current state. FR IDs are local to the rich-media PRD (FR-1..FR-23).'
---

# PersonnaPress Rich-Media Publishing - Epic Breakdown

## Overview

This document provides the complete epic and story breakdown for the **Rich-Media Publishing** feature of PersonnaPress, decomposing the requirements from the Rich-Media PRD, the Rich-Media Architecture Spine, and the (inherited) UX design contract into implementable stories.

This is a **standalone continuation feature**. The shipped product's epics (1 through 26) live in `epics.md` and stay the source of truth for current state. Rich-Media epics are numbered from 27 onward (epic 26 is already taken by Voice Fidelity v2). FR IDs below are local to the Rich-Media PRD (`FR-1` .. `FR-23`); when folded into the master PRD they may be rebased onto its `FR-36`+ sequence.

## Requirements Inventory

### Functional Requirements

**Phase 1 - Foundation plus zero-media wins (FR-1 .. FR-7)**

FR-1: Per-platform Post Format selection. A user can choose a Post Format per platform for a Campaign during editing and approval. The composer offers only Post Formats valid for the target platform (for example Poll and Thread appear for X, not Instagram). A Campaign stores an independent Post Format per Platform Connection. The default Post Format for every platform is Feed, preserving current behavior for existing Campaigns. Realizes UJ-1, UJ-2, UJ-3.

FR-2: Multiple ordered Media Items per Campaign. The content model supports an ordered set of Media Items (images and/or videos) in place of the single `image_url`. Existing Campaigns with one `image_url` migrate to a single-item Media Item set with no data loss. Media Item order is preserved through edit, approval, scheduling, and publish.

FR-3: Video Asset reference. A Campaign can reference a user-uploaded Video Asset (URL plus metadata: duration, aspect ratio, dimensions). The Video Asset URL is publicly fetchable by platform APIs at publish time. Video metadata is validated against per-format constraints at upload/approval (see FR-5, FR-15).

FR-4: Format-appropriate content generation. When a Post Format is selected, the system drafts content in that format's structure (multi-tweet thread, poll question plus options, per-slide carousel copy) in the Client's voice. Selecting Thread for X produces an ordered set of posts, each within the per-post character limit. Selecting Poll produces a question plus 2 to 4 options. Auto-drafted format structure requires no structural edits in at least 70% of reviews (placeholder target; ties to counter-metric SM-C2).

FR-5: Pre-publish format validation. The system validates format constraints before publish and surfaces clear, non-technical errors. Publish is blocked with a specific message when a constraint is violated (item count, aspect ratio, duration, option count, character limit). Error messages contain no em-dashes and no raw API error codes.

FR-6: Publish X Poll. A user can publish an approved Campaign as an X Poll. The published post carries the question, options, and the configured duration. The X post ID and permalink are captured for analytics, consistent with current X publishing. Realizes UJ-3.

FR-7: Publish X Thread. A user can publish an approved Campaign as an X Thread. Posts publish in order, each replying to the previous. If a mid-thread post fails, the failure is reported and partial-publish state is recorded (see Cross-Cutting NFRs). Realizes UJ-1.

**Phase 2 - Reuse image pipeline (FR-8 .. FR-14)**

FR-8: Publish Instagram Carousel. A user can publish a multi-image Instagram Carousel. 2 to 10 Media Items publish as a single carousel post. Realizes UJ-2 (parallel to LinkedIn).

FR-9: Publish X Multi-image. A user can publish up to 4 images on a single X post.

FR-10: Publish LinkedIn Multi-image. A user can publish 2 to 20 images (assumption; confirm current API max via OQ-3) on a LinkedIn post (personal or organization).

FR-11: Publish LinkedIn Document (carousel). A user can publish a PDF-based Document post to LinkedIn, rendered from Campaign content. A generated PDF uploads and publishes as a Document post. Applies to both personal profile and organization page, subject to Access Tier. Realizes UJ-2.

FR-12: Publish LinkedIn Poll. A user can publish a non-sponsored LinkedIn Poll.

FR-13: Publish Instagram Image Story. A user can publish a single-image Instagram Story.

FR-14: Publish Facebook Image Story. A user can publish a single-image Facebook Story to a Page.

**Phase 3 - Video upload plus video formats (FR-15 .. FR-23)**

FR-15: Accept, validate, and host a user-uploaded Video Asset. A user can upload a complete video file; the system validates it against per-format constraints, stores it, and hosts it at a URL platform APIs can fetch. Upload is accepted only when it meets the target format's constraints (for Reels: 9:16, duration within the platform window, supported codec, size limit); otherwise it is rejected with a clear message at upload/approval. The hosted URL is reachable by Meta, X, and LinkedIn ingestion at publish time. No server-side transcoding, rendering, or audio mixing is performed.

FR-16: REMOVED (2026-09-20). Cleared audio selection is not a product feature in v1; users upload a video that already contains its audio and are responsible for its licensing. ID retained (not reused) to keep FR-17 onward stable.

FR-17: Publish Instagram Reel. A user can publish a Reel to Instagram. Realizes UJ-1.

FR-18: Publish Instagram Video Story. A user can publish a video Instagram Story.

FR-19: Publish Facebook Reel. A user can publish a Reel to a Facebook Page. All API-published Facebook video is a Reel.

FR-20: Publish Facebook Video Story. A user can publish a video Facebook Story.

FR-21: Publish X Video. A user can publish a video on X. (X paid API tier confirmed available 2026-09-19; firmly in scope.)

FR-22: Publish LinkedIn Native Video. A user can publish native video to LinkedIn (personal or organization).

FR-23: Publish Threads Video and Carousel. A user can publish video and carousel posts to Threads.

### NonFunctional Requirements

_From PRD section 10 (Cross-Cutting NFRs). These apply to every format's publish path._

NFR-1: Publish reliability. Multi-step publishes (containers, chunked uploads, threads) must record partial-success state and support retry, consistent with the existing publishing retry model. A failed step must never leave a Campaign in an ambiguous state.

NFR-2: Status polling. Container/processing status (Instagram media, video processing) is polled with bounded timeouts and clear timeout handling, following existing patterns.

NFR-3: Observability. Each format's publish path emits enough logging to diagnose failures without exposing tokens or credentials.

NFR-4: Frontend data flow. Per project rule, server components perform session/auth only; all publish-status and composer data fetching runs client-side via TanStack Query to avoid Turbopack RSC re-render loops.

NFR-5: Copy discipline. All user-facing strings avoid em-dashes and double-dashes per project constraint (and by extension no emoji, no exclamation markers per the Paper Style microcopy rules).

### Additional Requirements

_From the Rich-Media Architecture Spine (AD-1 .. AD-15), the addendum, and inherited invariants. These are technical requirements that shape epics and stories. Each maps to Architecture Decisions (AD) it enforces._

AR-1 (AD-1): Normalized rich-content model. Content lives in two new child tables. `campaign_posts` = one row per platform destination (`platform`, `post_format` enum, `content` JSONB shaped per format, plus publish-result fields). `media_items` = ordered assets. `Campaign` keeps `blog_html`/`brain_dump`. Old `x_post`/`linkedin_post`/`instagram_caption`/`facebook_post`/`threads_post`/`image_url` migrate into the new tables via an Alembic CLI migration (never a hand-written revision id).

AR-2 (AD-2): Media pool with per-post ordered refs. `media_items` belong to the `Campaign` (a shared asset pool). Each `campaign_posts` row carries an ordered `media_refs` list of `media_item` ids. Ordering is per post, never global.

AR-3 (AD-3): `campaign_posts` owns published state. `campaign_posts` is the single source of truth for per-platform publish result (`status`, `platform_post_id`, `permalink`, `published_at`). `PublishedPost` is retired only via the AD-15 expand/contract migration (a naive one-shot drop is forbidden). The full reader/writer set to repoint: `services/analytics.py`, `workers/analytics.py`, `repositories/published_posts.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, the `upsert_published_post` capture calls in `services/publishing.py`, and the `post_metrics.published_post_id` NOT NULL FK (remapped to `campaign_posts` by `(campaign_id, platform)`, preserving all `post_metrics` history).

AR-4 (AD-4): Resumable multi-step publish. Resume progress lives under one fixed key, `campaign_posts.meta.publish_progress`, as an ordered list of step records `{step, ref, done_at}` (never a bespoke per-format shape). Each successful step appends its record; a retry reads the list and resumes from the first step absent. No separate steps table. Appending progress is not a Campaign status transition.

AR-5 (AD-5): `partially_published` status; single derivation authority. Per-platform status lives on `campaign_posts` (`published | failed | pending`). Campaign-level status is derived in exactly one place, a single `derive_campaign_status(campaign_id)` in `services/publishing.py`: `published` if all posts published, `failed` if all failed, `partially_published` if at least one of each. The existing `workers/publish.py` results-dict derivation is retired and must call the single deriver.

AR-6 (AD-6): Central dispatch, thin integration steps. `publishing.py` holds a `(platform, post_format)` dispatch registry, runs the multi-step sequence, and owns AD-4 resume state and decryption. Integration functions are thin single-step calls that hit one external API and return platform ids; they hold no orchestration, retries, or state. A new format is "add an integration function + register it," never an edit to the dispatcher internals.

AR-7 (AD-7): Video is a user-provided upload; no assembly in v1. For every video format the user uploads a complete video file that already contains its audio. The system validates it against per-platform constraints (duration, aspect ratio, dimensions, codec, file size), stores it, and publishes it. There is no server-side video assembly, image-to-video rendering, or audio mixing in v1.

AR-8 (AD-8): Video asset location; no audio handling. The uploaded MP4 is stored in Supabase Storage and served as a public CDN URL for platform ingestion (and as the source for chunked uploads where required). No audio or Cleared-Audio handling; audio arrives baked into the user's video. The product never attaches platform trending/library music.

AR-9 (AD-9): Video validated at upload/approval time. The user's video is uploaded and validated against platform constraints during composer/approval, not at scheduled fire time. The per-platform, per-format constraint values (duration, aspect ratio, codec, max size) live in one shared constraint-map module that both the upload-time validator and any publish-time guard read; values are filled from OQ-7. No validator hardcodes its own limits.

AR-10 (AD-10): Single scheduling authority. APScheduler is the one scheduler for all platforms and formats. Platform-native scheduling (for example Facebook `video_state=SCHEDULED` + `scheduled_publish_time`) is not used and must not be wired.

AR-11 (AD-11): Single durable, processing-aware video publish job. A video publish is a single durable `jobs` record that performs the chunked/container upload and polls platform-side processing to completion, resumable per AD-4. There is no render job. Processing polling is bounded: a max wait and a poll/backoff cadence configured per platform; on timeout the post is set `failed` with a distinct timeout reason (never left pending). Each step emits a structured log line and a per-`(platform, post_format, step)` metric, with no token/credential in the payload.

AR-12 (AD-12): Video retention. The MP4 is retained while its Campaign exists (supports re-publish, revision, audit) and deleted with the Campaign or via the existing retention/cleanup scheduler.

AR-13 (AD-13): Per-format content schema registry. The shape of `content` for each `post_format` is fixed in one versioned registry (a Pydantic model per format, single module). Canonical shapes: feed/reel/story/video = `text, caption?`; thread = `posts: [{text}]`; poll = `question, options: [str], duration_minutes: int`; carousel/multi-image = `caption, slides?: [{caption?}]`; document = `title, text`. Every producer validates against the registry model before write; every publisher reads through it. A new field is a registry version bump, never an ad-hoc key.

AR-14 (AD-14): Typed step contract and canonical dispatch keys. Every integration step returns a typed `PublishStepResult {ref, extra}` (never a bare str/list/dict). The dispatch registry key is `(platform, post_format)` using canonical enum values only: Facebook video maps to `(facebook_page, reel)`, LinkedIn carousel to `(linkedin, document)`, Instagram carousel to `(instagram, carousel)`. The orchestrator (not the integration) owns stamping `publish_progress` after each successful step, fetching the permalink after the terminal step, and setting `campaign_posts.status`. Integrations never write to `campaign_posts`.

AR-15 (AD-15): Migration is expand/contract and fully specified. Cutover is expand/contract, not a one-shot drop: (1) Expand: create `campaign_posts` + `media_items`; backfill from existing `Campaign` columns and `PublishedPost`; begin dual-write. (2) Repoint: move every reader in AR-3 (including the `post_metrics.published_post_id` FK, remapped by `(campaign_id, platform)`) to `campaign_posts`. (3) Contract: a later migration drops `PublishedPost` only after no reader remains. Mapping is pinned: one `campaign_posts` row per (Campaign, connected platform); explicit column-to-`Platform`-enum map for all five legacy columns; single `image_url`/`image_alt` becomes one `media_item` referenced by every migrated post that had an image; default `post_format` is `feed`; new unique key `(campaign_id, platform, post_format)` reconciles with the old `UNIQUE(campaign_id, platform)`. Alembic CLI-generated; hand-added data-migration/FK-remap DML is permitted by the deploy process.

AR-16: API versions and stack. Meta Graph API v26.0 target (v25.0 is the current in-code floor); Threads on Graph v26.0 (no standalone v1.0 path); X API v2; LinkedIn 202602 (posts) / 202608 (metrics). Verify each version is still current at the start of the phase that uses it. The Meta v25 to v26 move interacts with the 2026 FB reach-metric retirement, which touches the AR-3 `meta_metrics.py` repoint.

AR-17: Source-tree additions. New backend modules: `models/campaign_post.py`, `models/media_item.py`, `models/content_schemas.py` (AD-13 registry), `models/constraints.py` (AD-9 constraint-map); `db/repositories/campaign_posts.py`, `db/repositories/media_items.py`; `services/media.py` (user video upload + per-platform validation); thin per-format step fns added to `integrations/meta.py`, `integrations/twitter.py`, `integrations/linkedin.py`; `workers/publish.py` made processing-aware and resumable. Frontend composer/status UI follows the inherited React Query rule (NFR-4).

AR-18: Pre-phase verifications (open questions). OQ-3: confirm LinkedIn multi-image max via current API (FR-10). OQ-4: verify whether Meta OAuth `config_id` still references deprecated scope names (`instagram_basic`/`instagram_content_publish` renamed to `instagram_business_*` in early 2025). OQ-6: enumerate per-platform daily publish-rate limits the scheduler (AD-10) must respect. OQ-7: enumerate per-platform video upload constraints (duration, aspect ratio, codec, max size) to fill the AR-9 constraint-map.

AR-19: Access gates (not architecture). X paid API tier confirmed active (video). LinkedIn Community Management API on Development tier (volume-limited); org-page formats build and ship on Development tier, Standard tier requested in parallel (not a blocker). Instagram Business account (not Creator) required for all Instagram publishing. No new OAuth scopes are required for any format; already-connected users do not reconnect.

AR-20: Endpoint and flow specifics (addendum). Instagram: container-then-publish (carousel child + parent containers, `media_type=STORIES`/`REELS`, poll container until FINISHED). Facebook Page: `video_reels` 3-phase upload, `photo_stories`/`video_stories`; since June 2025 all API FB video is a Reel. X: polls/threads as pure JSON on `/2/tweets`; multi-image/video via chunked `/2/media/upload` INIT/APPEND/FINALIZE with processing-status poll for video. LinkedIn: MultiImage API, Documents/`rest/posts` for PDF, Poll API, native video upload; org publishing needs Community Management Standard tier. Threads: video/carousel via the threads container flow.

### UX Design Requirements

_The UX contract (Paper Style: DESIGN.md + EXPERIENCE.md) is the general design system; there is no rich-media-specific UX spec. These UX-DRs extend the existing composer, Approval Gate, and status patterns to the new formats while preserving the Paper Style identity (rounded-none, bottom-border inputs, hard 4px offset shadow, no pills, no emoji, no em-dashes, calm-authority microcopy)._

UX-DR1: Per-platform Post Format selector. A composer/Approval Gate control that lets a user pick a Post Format per connected platform, offering only formats valid for that platform (X: Feed, Poll, Thread, Multi-image, Video; Instagram: Feed, Reel, Story, Carousel; Facebook Page: Feed, Reel, Story; LinkedIn: Feed, Multi-image, Document, Poll, Video; Threads: Feed, Video, Carousel). Default is Feed. Follows Paper Style (rounded-none, label-type, no pill shapes).

UX-DR2: Format-specific post editors. Extend the existing per-platform "Social post editors" pattern (plain textarea + live counter turning Danger at 95% capacity) to each format's structure: Thread editor (ordered tweet segments, per-segment counter N/280, add/remove segment via explicit controls, no drag-to-reorder); Poll editor (question + 2 to 4 option fields + duration control); Carousel/Multi-image editor (ordered media with per-slide caption where applicable, count indicator e.g. 2 to 10 for Instagram); Document editor (title + text).

UX-DR3: Media Items manager. UI to attach an ordered set of images/videos to a Campaign (the shared pool) and reference an ordered subset per platform post, preserving order. No drag-to-reorder in v1 (banned pattern) - use explicit move-up/move-down and remove controls. Media thumbnails may keep their own aspect ratio (media assets, not UI chrome).

UX-DR4: Video upload control with cleared-audio warning. An uploader for a complete user-provided video that surfaces accepted container/codec/size/duration constraints up front, gives inline validation feedback at upload/approval, and shows a non-technical warning to use cleared audio (constraint 8.1). Monospace for raw/system status where the pattern applies. No em-dashes.

UX-DR5: Pre-publish format validation feedback. Inline, non-technical validation surfaced during composer/approval (item count, aspect ratio, duration, option count, character limit) that blocks publish when violated. No raw API error codes, no em-dashes. Consistent with the existing error-copy pattern but stated as plain constraint messages.

UX-DR6: Format-aware Approval Gate preview. The Approval Gate two-panel layout (blog left / social + image right at `lg`, single column below) extends to preview each selected format (Reel preview, carousel/slides preview, thread sequence preview, poll preview). Reuses existing pending/approved/published/failed state patterns and the voice score badge.

UX-DR7: Partial-publish and per-platform retry UX. Extend the existing Retry panel (per-platform error + Retry button + attempt count "Attempt N of 3") to the new `partially_published` state: show per-platform status (published/failed/pending), allow retrying only the failed platforms, and reflect resume state. Add a `partially_published` status-badge treatment consistent with the existing five-state badge set. Badges always carry text, never color alone (accessibility floor).

UX-DR8: Video processing status display. While platform-side video processing is polled, show a bounded, non-spinner status (monospace status line, `aria-live="polite"`) with clear timeout-handling copy on failure. Respect `prefers-reduced-motion`.

UX-DR9: Format-aware generation states. The typewriter generation display cycles status messages appropriate to the selected format ("Drafting your thread...", "Drafting poll options...", "Preparing carousel slides..."). `aria-live="polite"`, with the reduced-motion fallback (simple "Generating..." pulse).

UX-DR10: Accessibility and responsive parity for new controls. All new format controls meet WCAG 2.2 AA, 44px minimum touch targets, visible labels (not placeholder-only), correct keyboard tab order, no drag-only interactions, and the responsive collapse (two-panel at `lg`, single column at `md` and below).

UX-DR11: Copy discipline for new surfaces. All new format labels, validation messages, warnings, and empty states follow the calm-authority microcopy rules: no em-dashes, no double-dashes, no emoji, no exclamation markers.

### FR Coverage Map

Every active FR (FR-1..FR-23, FR-16 removed) maps to exactly one epic. Some FRs establish a framework in an earlier epic and are extended per-format later; those carry a note.

- FR-1 (Per-platform Post Format selection): **Epic 27**
- FR-2 (Ordered Media Items): **Epic 27** (table established here; multi-image manager UI in Epic 28)
- FR-3 (Video Asset reference): **Epic 29** (media_item video metadata seeded in Epic 27 model; realized with upload)
- FR-4 (Format-appropriate generation): **Epic 27** (framework here; extended per-format in Epics 28, 29)
- FR-5 (Pre-publish format validation): **Epic 27** (validation framework + Phase 1 formats; per-format rules added in Epics 28, 29)
- FR-6 (X Poll): **Epic 27**
- FR-7 (X Thread): **Epic 27**
- FR-8 (Instagram Carousel): **Epic 28**
- FR-9 (X Multi-image): **Epic 28**
- FR-10 (LinkedIn Multi-image): **Epic 28** (gated on OQ-3: confirm API max)
- FR-11 (LinkedIn Document/PDF carousel): **Epic 28** (highest-effort item; needs PDF render sub-stories, not a flat single story)
- FR-12 (LinkedIn Poll): **Epic 28**
- FR-13 (Instagram Image Story): **Epic 28**
- FR-14 (Facebook Image Story): **Epic 28**
- FR-15 (Upload/validate/host Video Asset): **Epic 29** (ordered sub-foundation before any video-format story; gated on OQ-7)
- FR-16: REMOVED (ID reserved, not reused)
- FR-17 (Instagram Reel): **Epic 29**
- FR-18 (Instagram Video Story): **Epic 29**
- FR-19 (Facebook Reel): **Epic 29**
- FR-20 (Facebook Video Story): **Epic 29**
- FR-21 (X Video): **Epic 29**
- FR-22 (LinkedIn Native Video): **Epic 29**
- FR-23 (Threads Video + Carousel): **Epic 29**

Epic 30 covers no new FR; it delivers the AR-3/AR-5/AR-15 published-state migration and analytics repoint that preserves existing analytics (Epic 25) continuity through the model cutover.

## Epic List

### Epic 27: Post Format Foundation and Zero-Media Publishing (Phase 1)

Establish the rich-content model and prove it end to end by shipping the first user-visible rich formats that need no media pipeline, no new OAuth scopes, and no Access Tier change: X Poll and X Thread. After this epic a user can choose a Post Format per platform for a Campaign, the system drafts and validates that format's structure in the Client's voice, and X polls and threads publish (with partial-failure handling for threads).

Foundation delivered here: the `campaign_posts` + `media_items` model (via the expand migration, backfill, and dual-write), the `(platform, post_format)` dispatch registry with typed thin steps, the per-format content-schema registry, per-platform status plus the single `derive_campaign_status` authority, APScheduler-only scheduling, the format-aware composer with per-platform format selection, and pre-publish validation. Includes a **dual-write integrity story** (define `PublishedPost` dual-write semantics for the new `pending`/`partially_published` states, make the dual-write atomic-or-logged, and emit a drift metric for rows where `campaign_posts` and `PublishedPost` disagree) and a **format-cardinality decision** (whether a platform's `post_format` may change after publish, and enforcing one active `post_format` per `(campaign, platform)` in the composer and state machine).

**FRs covered:** FR-1, FR-2, FR-4, FR-5, FR-6, FR-7
**Architecture:** AR-1, AR-2, AR-4, AR-5, AR-6, AR-10, AR-13, AR-14, AR-15 (expand + dual-write phase)
**UX:** UX-DR1, UX-DR2 (thread/poll editors), UX-DR5, UX-DR6, UX-DR7 (partially_published badge + retry), UX-DR9, UX-DR11
**Standalone:** yes. Delivers working X poll/thread publishing and does not require Epics 28, 29, or 30 to function.

### Epic 28: Image and Document Formats (Phase 2)

Extend publishing to every image-based and document format by reusing the existing image pipeline across platforms, and add the ordered Media Items manager UI. After this epic a user can publish Instagram Carousels, X and LinkedIn multi-image posts, LinkedIn Documents (PDF carousels) and Polls, and Instagram and Facebook image Stories.

Sequence the two pre-phase verifications first: OQ-3 (confirm the LinkedIn multi-image API max, blocking FR-10) and OQ-4 (verify whether the Meta OAuth `config_id` still references deprecated scope names). FR-11 (LinkedIn Document) is the disproportionate-effort item: it renders Campaign content into a PDF and uploads it, so it is broken into its own render + upload sub-stories rather than a single flat story.

**FRs covered:** FR-8, FR-9, FR-10, FR-11, FR-12, FR-13, FR-14
**Architecture:** AR-2, AR-6, AR-14, AR-18 (OQ-3, OQ-4), AR-19, AR-20
**UX:** UX-DR2 (carousel/multi-image/document editors), UX-DR3 (Media Items manager), UX-DR5, UX-DR6, UX-DR10, UX-DR11
**Standalone:** yes. Builds on Epic 27's model and composer; independent of Epic 29 (either order).

### Epic 29: Video Upload and Video Formats (Phase 3)

Unlock every video format by accepting a complete user-uploaded video (audio already embedded), validating it against per-platform constraints, storing and hosting it, and publishing it through a single durable, processing-aware job. After this epic a user can publish Instagram Reels, Instagram and Facebook video Stories, Facebook Reels, X Video, LinkedIn Native Video, and Threads video/carousel.

Ordered sub-foundation, sequenced before any format story: OQ-7 (enumerate per-platform video constraints) is a **phase-gate blocker** because the shared constraint-map (AR-9) cannot be built without it; then FR-15 upload + validation against that constraint-map, Supabase storage + retention, and the durable chunked-upload-and-processing-poll job with bounded timeout. Only then do the per-format video stories land as thin adapters onto each platform's video endpoint.

**FRs covered:** FR-3, FR-15, FR-17, FR-18, FR-19, FR-20, FR-21, FR-22, FR-23
**Architecture:** AR-6, AR-7, AR-8, AR-9, AR-11, AR-12, AR-14, AR-18 (OQ-7)
**UX:** UX-DR2, UX-DR3, UX-DR4 (video upload + cleared-audio warning), UX-DR5, UX-DR6, UX-DR8 (video processing status), UX-DR10, UX-DR11
**Standalone:** yes. Builds on Epic 27's model and dispatch; independent of Epic 28 (either order).

### Epic 30: Published-State Migration and Analytics Repoint

Complete the AR-15 cutover so `campaign_posts` is the sole owner of published state and the legacy `PublishedPost` table is retired without losing analytics history. After this epic every analytics/metrics reader points at `campaign_posts`, `post_metrics` history is preserved, and `PublishedPost` and the transitional dual-write are gone.

Repoint every reader in AR-3 (`services/analytics.py`, `workers/analytics.py`, `repositories/published_posts.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, the `upsert_published_post` calls, and the `post_metrics.published_post_id` FK), remap `post_metrics` by `(campaign_id, platform)`, and retire the old `workers/publish.py` derivation. **Pinned remap-key rule:** where a platform has multiple `campaign_posts` rows (differing `post_format`) for one `(campaign_id, platform)`, the migration attaches `post_metrics` history to a single deterministically chosen row (rule decided in this epic; escalate to architecture if non-obvious). **Contract gate:** `PublishedPost` is dropped only after the Epic 27 drift metric reads ~zero and no reader remains. Note the Meta v25 to v26 move interacts with the 2026 FB reach-metric retirement in `meta_metrics.py` (AR-16).

**FRs covered:** none (technical continuity for shipped analytics, Epic 25)
**Architecture:** AR-3, AR-5 (retire old derivation), AR-15 (repoint + contract phases), AR-16
**UX:** none (backend/analytics migration; no new user-facing surface)
**Standalone:** yes, given Epic 27's dual-write is in place. Placed last to keep user-visible formats first; the drift-metric gate quarantines the accumulated dual-write coupling.

---

## Epic 27: Post Format Foundation and Zero-Media Publishing

Establish the rich-content model and prove it end to end by shipping the first user-visible rich formats that need no media pipeline, no new OAuth scopes, and no Access Tier change: X Poll and X Thread. After this epic a user can choose a Post Format per platform for a Campaign, the system drafts and validates that format's structure in the Client's voice, and X polls and threads publish (with partial-failure handling for threads). All schema work uses the Alembic CLI (never a hand-written revision id).

### Story 27.1: Expand migration for campaign_posts and media_items with backfill and dual-write

As a platform engineer,
I want the rich-content model created and backfilled from existing data with dual-write enabled,
So that every existing Campaign keeps publishing unchanged while the new per-platform, per-format model becomes the source of truth for new work.

**Acceptance Criteria:**

**Given** the current schema with per-platform text columns and a single `image_url` on `Campaign` and a `PublishedPost` table
**When** the expand migration is generated with the Alembic CLI and applied
**Then** `campaign_posts` (columns include `campaign_id`, `platform`, `post_format` enum, `content` JSONB, `meta` JSONB, `status`, `platform_post_id`, `permalink`, `published_at`) and `media_items` (Campaign-owned ordered asset pool) are created
**And** the `post_format` enum has values `feed, reel, story, carousel, poll, thread, video, document` and `campaign_posts` has unique key `(campaign_id, platform, post_format)`

**Given** existing Campaigns with legacy `x_post`, `linkedin_post`, `instagram_caption`, `facebook_post`, `threads_post`, `image_url`, and `image_alt` values
**When** the backfill runs
**Then** one `campaign_posts` row is created per (Campaign, connected platform) using the explicit column-to-`Platform`-enum map, with `post_format` defaulting to `feed`
**And** the single `image_url`/`image_alt` becomes one `media_item` in the Campaign pool, referenced (via ordered `media_refs`) by every migrated post that had an image
**And** no publish history or `PublishedPost` data is lost, and the old `UNIQUE(campaign_id, platform)` reconciles with the new unique key

**Given** the migration is applied and dual-write is enabled
**When** any publish path records a result
**Then** it writes both `campaign_posts` and, transitionally, `PublishedPost`
**And** a documented downgrade path exists that removes the new tables without data loss for pre-existing campaigns

### Story 27.2: Dual-write integrity and drift metric

As a platform engineer,
I want the dual-write to be integrity-checked and observable,
So that any divergence between campaign_posts and PublishedPost is caught the day it happens rather than during the later contract migration.

**Acceptance Criteria:**

**Given** dual-write is active from Story 27.1
**When** a publish result is recorded
**Then** the write to `campaign_posts` and `PublishedPost` is atomic, or a divergence is logged with enough context to reconcile (no silent half-write)
**And** the log line contains no tokens or credentials

**Given** the new per-platform statuses `pending` and `partially_published` exist
**When** a Campaign is in either state
**Then** the transitional `PublishedPost` dual-write semantics for that state are explicitly defined (which legs are written, which are omitted) and applied consistently

**Given** dual-write has been running
**When** the drift metric is evaluated
**Then** it reports the count of rows where `campaign_posts` and `PublishedPost` disagree on published result for the same `(campaign_id, platform)`
**And** in steady state with no injected fault the drift count reads zero

### Story 27.3: Per-format content-schema registry and typed dispatch and step contract

As a platform engineer,
I want one versioned registry of per-format content shapes and a typed dispatch and step contract,
So that every producer and publisher agrees on the JSON shape for a format and new formats are added without editing the dispatcher internals.

**Acceptance Criteria:**

**Given** a single content-schema registry module
**When** a producer writes `campaign_posts.content` for a `post_format`
**Then** the content is validated against that format's Pydantic model before write, and a publisher reads it back through the same model
**And** the Phase 1 canonical shapes are defined: `feed` = `text, caption?`; `thread` = `posts: [{text}]`; `poll` = `question, options: [str], duration_minutes: int`
**And** adding a field to a format is a registry version bump, not an ad-hoc key

**Given** the publishing orchestrator
**When** a publish is dispatched
**Then** it resolves an integration step from a `(platform, post_format)` registry keyed by canonical enum values only
**And** every integration step returns a typed `PublishStepResult {ref, extra}` and never a bare string, list, or dict
**And** integration steps hold no orchestration, retry, or state, and never write to `campaign_posts`

### Story 27.4: Per-platform status and single campaign-status derivation authority

As a user,
I want a Campaign's status to reflect that some platforms can succeed while others fail,
So that a campaign is never labelled failed when part of it went live.

**Acceptance Criteria:**

**Given** `campaign_posts` carries per-platform `status` (`published | failed | pending`)
**When** campaign-level status is needed
**Then** it is derived in exactly one place, `derive_campaign_status(campaign_id)` in `services/publishing.py`: `published` if all posts published, `failed` if all failed, `partially_published` if at least one of each

**Given** the Campaign state machine
**When** the new derivation is introduced
**Then** the machine includes `partially_published` alongside the existing states, and status changes only on terminal derivation (appending publish progress is not a status transition)

**Given** the existing `workers/publish.py` results-dict derivation that only knew published/failed
**When** this story is complete
**Then** that derivation is retired and calls the single `derive_campaign_status` deriver, so no second code path derives Campaign status

### Story 27.5: Resumable multi-step publish orchestration

As a user,
I want a multi-step publish to resume safely after a failure,
So that retrying never double-posts and never leaves a campaign in an ambiguous state.

**Acceptance Criteria:**

**Given** a multi-step publish path
**When** each step succeeds
**Then** the orchestrator appends a step record `{step, ref, done_at}` to `campaign_posts.meta.publish_progress` as an ordered list (never a bespoke per-format shape)

**Given** a publish that failed partway
**When** it is retried
**Then** the orchestrator reads `publish_progress` and resumes from the first step not present, re-running no already-completed step
**And** there is no separate steps table and no double-post of a completed step

**Given** a successful terminal step
**When** the orchestrator finishes
**Then** it (not the integration) stamps progress, fetches the permalink, and sets `campaign_posts.status`

### Story 27.6: Per-platform Post Format selection with one active format enforcement

As a user,
I want to choose a Post Format per platform for a Campaign,
So that the same Campaign can go out in the format each platform rewards.

**Acceptance Criteria:**

**Given** a Campaign in editing or approval and connected platforms
**When** the composer renders the format selector
**Then** it offers only Post Formats valid for each target platform (for example Poll and Thread appear for X, not Instagram), fetching data client-side via TanStack Query (server components do auth/session only)
**And** the default Post Format for every platform is Feed, so existing Campaigns are unchanged

**Given** a user selects a Post Format for a platform
**When** the Campaign is saved
**Then** the Campaign stores an independent Post Format per Platform Connection

**Given** the format-cardinality decision that a platform has one active Post Format per Campaign
**When** a user selects a format for a platform that already has one
**Then** the selection replaces the active format rather than creating a second concurrent post for that platform, and the composer and state machine enforce one active `post_format` per `(campaign, platform)`
**And** the decision on whether format may change after publish is documented and enforced consistently
**And** all selector labels and copy contain no em-dashes, no double-dashes, and no emoji

### Story 27.7: Format-appropriate generation for X thread and poll

As a user,
I want the system to draft a thread or poll in the right structure and in my Client's voice,
So that I can approve rich formats without rebuilding their structure by hand.

**Acceptance Criteria:**

**Given** a Campaign with Thread selected for X
**When** content is generated
**Then** the system produces an ordered set of posts in the Client's voice, each within the per-post character limit, stored in the `thread` registry shape

**Given** a Campaign with Poll selected for X
**When** content is generated
**Then** the system produces a question plus 2 to 4 options in the Client's voice, stored in the `poll` registry shape with a `duration_minutes` value

**Given** generation is in progress
**When** the composer shows generation state
**Then** the typewriter display cycles format-appropriate status messages (for example "Drafting your thread...", "Drafting poll options..."), uses `aria-live="polite"`, and falls back to a simple pulse under `prefers-reduced-motion`
**And** auto-drafted format structure is designed to require no structural edits in the majority of reviews (tracked against the SM-C2 counter-metric)

### Story 27.8: Pre-publish format validation framework with Phase 1 rules

As a user,
I want invalid content blocked before it reaches a platform,
So that I get a clear message during review instead of an opaque failure at publish.

**Acceptance Criteria:**

**Given** a validation framework that reads format constraints
**When** a Campaign is reviewed or a publish is attempted
**Then** the framework validates the selected format's constraints and blocks publish with a specific message when a constraint is violated

**Given** the Phase 1 formats
**When** thread or poll content violates a rule
**Then** the specific violation is surfaced: a thread post over the per-post character limit, or a poll with fewer than 2 or more than 4 options, or a poll missing a duration

**Given** any validation message
**When** it is shown to the user
**Then** it contains no em-dashes, no double-dashes, and no raw API error codes, and names the constraint in plain language

### Story 27.9: Publish X Poll

As a user,
I want to publish an approved Campaign as an X Poll,
So that I can run a poll on X without leaving the tool.

**Acceptance Criteria:**

**Given** an approved Campaign with Poll selected for X and valid poll content
**When** it is published
**Then** a thin `(x, poll)` integration step posts the question, options, and configured duration via a single X API call and returns a typed `PublishStepResult`

**Given** the poll is published
**When** the orchestrator finishes
**Then** the X post ID and permalink are captured on `campaign_posts` consistent with current X publishing, and `campaign_posts.status` is set to `published`

**Given** the X API rejects the poll
**When** the failure returns
**Then** `campaign_posts.status` for X is set to `failed` with the failure recorded, and the Campaign status is derived via `derive_campaign_status`

### Story 27.10: Publish X Thread with partial-failure handling

As a user,
I want to publish an approved Campaign as an ordered X Thread that recovers from a mid-thread failure,
So that a partial thread never leaves my campaign in an ambiguous state.

**Acceptance Criteria:**

**Given** an approved Campaign with Thread selected for X and valid thread content
**When** it is published
**Then** the posts publish in order, each replying to the previous via the chaining flow, and each successful post appends a step record to `publish_progress`

**Given** a mid-thread post fails
**When** the failure occurs
**Then** the already-published posts are retained, the failure is reported, and per-platform state reflects partial progress so a retry resumes from the first unpublished post (no duplicate posts)

**Given** a thread that published some but not all posts across the campaign's platforms
**When** campaign status is derived
**Then** it resolves to `partially_published` where appropriate, and the Approval Gate shows a per-platform retry affordance with attempt count, with status conveyed by text and not color alone

### Story 27.11: Format-aware Approval Gate preview for thread and poll

As a user,
I want to see my thread and poll rendered as they will publish before I approve,
So that I can review the actual format, not just raw fields, in the Approval Gate.

**Acceptance Criteria:**

**Given** a Campaign with Thread selected for X
**When** the Approval Gate renders
**Then** the thread is previewed as an ordered sequence of posts, each showing its per-post character use, within the existing two-panel layout at `lg` and single column below

**Given** a Campaign with Poll selected for X
**When** the Approval Gate renders
**Then** the poll is previewed showing the question, the 2 to 4 options, and the configured duration

**Given** the preview
**When** it is displayed
**Then** preview data is fetched client-side via TanStack Query, status and format are conveyed by text (not color alone), and all copy contains no em-dashes, double-dashes, or emoji

---

## Epic 28: Image and Document Formats

Extend publishing to every image-based and document format by reusing the existing image pipeline across platforms, and add the ordered Media Items manager UI. After this epic a user can publish Instagram Carousels, X and LinkedIn multi-image posts, LinkedIn Documents (PDF carousels) and Polls, and Instagram and Facebook image Stories. No new OAuth scopes; org-page formats build and ship on the LinkedIn Development tier. All schema work uses the Alembic CLI.

### Story 28.1: Pre-phase verifications for LinkedIn multi-image and Meta scope names

As a platform engineer,
I want the two Phase 2 open questions resolved before building the formats that depend on them,
So that LinkedIn multi-image and Meta publishing are built against confirmed facts, not assumptions.

**Acceptance Criteria:**

**Given** OQ-3 (LinkedIn multi-image supported range)
**When** the current LinkedIn API is checked
**Then** the confirmed maximum image count is recorded and referenced by the FR-10 validation rule in Story 28.5

**Given** OQ-4 (Meta OAuth `config_id` scope names)
**When** the current `config_id` and Meta app configuration are inspected
**Then** it is confirmed whether the deprecated names (`instagram_basic`/`instagram_content_publish`) are still referenced instead of `instagram_business_*`
**And** if deprecated names are in use, a remediation task is filed so publishing does not break on a future Meta enforcement date

**Given** both verifications are complete
**When** results are recorded
**Then** they are captured in the epic notes and any follow-up work is tracked, without blocking the non-dependent stories in this epic

### Story 28.2: Media Items manager for ordered multi-image posts

As a user,
I want to attach and order multiple images for a Campaign and choose which ones a platform post uses,
So that I can build carousels and multi-image posts from a shared media pool.

**Acceptance Criteria:**

**Given** a Campaign in the composer
**When** the Media Items manager is used
**Then** a user can add images to the Campaign-owned media pool and set an ordered `media_refs` selection per platform post, with ordering managed by explicit move and remove controls (no drag-to-reorder in v1)
**And** all manager data is fetched client-side via TanStack Query, and image thumbnails may keep their own aspect ratio

**Given** the content-schema registry
**When** carousel and multi-image formats are used
**Then** the registry gains the `carousel`/`multi-image` shape (`caption, slides?: [{caption?}]`) as a version bump, validated on write and read

**Given** an ordered media selection
**When** the Campaign is edited, approved, scheduled, and published
**Then** Media Item order is preserved unchanged through every stage

### Story 28.3: Publish Instagram Carousel

As a user,
I want to publish a multi-image Instagram Carousel,
So that my Instagram posts use the swipeable format that gets reach.

**Acceptance Criteria:**

**Given** an approved Campaign with Carousel selected for Instagram and 2 to 10 Media Items
**When** it is published
**Then** thin `(instagram, carousel)` steps create N child containers (`is_carousel_item=true`), then a parent container (`media_type=CAROUSEL` with `children`), poll the container until finished, and publish, each step returning a typed `PublishStepResult`

**Given** fewer than 2 or more than 10 Media Items
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message naming the 2 to 10 range

**Given** the carousel publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured on `campaign_posts` and status is set to `published`, with resume progress recorded per step

### Story 28.4: Publish X Multi-image

As a user,
I want to publish up to 4 images on a single X post,
So that I can share multi-image updates on X.

**Acceptance Criteria:**

**Given** an approved Campaign with Multi-image selected for X and up to 4 Media Items
**When** it is published
**Then** the existing chunked `/2/media/upload` INIT/APPEND/FINALIZE flow uploads each image and a single X post is created attaching the ordered `media_ids`

**Given** more than 4 Media Items
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message naming the 4-image maximum

**Given** the post publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

### Story 28.5: Publish LinkedIn Multi-image

As a user,
I want to publish a multi-image LinkedIn post on a personal profile or organization page,
So that my LinkedIn updates use multiple images.

**Acceptance Criteria:**

**Given** an approved Campaign with Multi-image selected for LinkedIn and a valid number of Media Items (within the OQ-3 confirmed range from Story 28.1)
**When** it is published
**Then** the LinkedIn MultiImage API (non-sponsored) uploads the images and publishes the post via a thin integration step

**Given** the target is an organization page
**When** the Campaign is published
**Then** it publishes on the current Development tier, and if the org lacks Community Management Standard approval the user sees a clear pre-publish message and a personal-profile fallback option

**Given** the image count is outside the confirmed range
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message naming the supported range

### Story 28.6: Publish Instagram Image Story

As a user,
I want to publish a single-image Instagram Story,
So that I can post ephemeral image content to Instagram.

**Acceptance Criteria:**

**Given** an approved Campaign with Story selected for Instagram and one image Media Item
**When** it is published
**Then** a thin `(instagram, story)` step creates a container with `media_type=STORIES` and publishes it, returning a typed `PublishStepResult`

**Given** the story publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured (requesting `media_product_type` to distinguish the Story) and status is set to `published`

**Given** no image or more than one image is attached for the Story
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message stating a single image is required

### Story 28.7: Publish Facebook Image Story

As a user,
I want to publish a single-image Facebook Story to a Page,
So that I can post ephemeral image content to Facebook.

**Acceptance Criteria:**

**Given** an approved Campaign with Story selected for a Facebook Page and one image Media Item
**When** it is published
**Then** a thin step posts to `POST /{page-id}/photo_stories` and returns a typed `PublishStepResult`

**Given** the story publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

**Given** the Story validation
**When** more than one image or no image is attached
**Then** publish is blocked with a plain-language single-image message

### Story 28.8: Publish LinkedIn Poll

As a user,
I want to publish a non-sponsored LinkedIn Poll,
So that I can run a poll on LinkedIn without leaving the tool.

**Acceptance Criteria:**

**Given** an approved Campaign with Poll selected for LinkedIn and valid poll content (question plus options)
**When** it is published
**Then** a thin step posts via the LinkedIn Poll API (non-sponsored) and returns a typed `PublishStepResult`

**Given** the poll content violates LinkedIn's option or duration constraints
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message naming the violated constraint

**Given** the poll publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

### Story 28.9: Render Campaign content into a LinkedIn Document PDF

As a user,
I want my Campaign content rendered into a multi-slide PDF,
So that I can deliver a carousel-style post on LinkedIn where organic carousel is not available via API.

**Acceptance Criteria:**

**Given** a Campaign with Document selected for LinkedIn
**When** the document is generated
**Then** the Campaign content is rendered into a multi-slide PDF from a defined template, using the `document` registry shape (`title, text`) and any per-slide content

**Given** the PDF is generated
**When** the user reviews it in the Approval Gate
**Then** a preview of the rendered slides is shown, and regeneration is possible before approval

**Given** rendering fails
**When** the error occurs
**Then** the Campaign is not blocked on other platforms, and the user sees a plain-language error with a retry option

### Story 28.10: Upload and publish a LinkedIn Document post

As a user,
I want the rendered PDF uploaded and published as a LinkedIn Document post,
So that my carousel-style content goes live on LinkedIn.

**Acceptance Criteria:**

**Given** an approved Campaign with a rendered Document PDF from Story 28.9
**When** it is published
**Then** thin steps upload the PDF and publish it as a Document post via `rest/posts` with a document reference, returning typed `PublishStepResult` values

**Given** the target is an organization page
**When** the Campaign is published
**Then** it publishes on the current Development tier, and if the org lacks Community Management Standard approval the user sees a clear pre-publish message and a personal-profile fallback option

**Given** the document publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured on `campaign_posts` and status is set to `published`, with resume progress recorded per step

### Story 28.11: Format-aware Approval Gate preview for carousel and multi-image

As a user,
I want to see my carousel and multi-image posts rendered as slides before I approve,
So that I can confirm the order and per-slide content in the Approval Gate.

**Acceptance Criteria:**

**Given** a Campaign with Carousel or Multi-image selected for a platform
**When** the Approval Gate renders
**Then** the ordered Media Items are previewed as slides in their `media_refs` order, with any per-slide caption shown, within the existing two-panel layout at `lg` and single column below

**Given** the LinkedIn Document format
**When** the Approval Gate renders
**Then** the rendered PDF slide preview from Story 28.9 is shown consistently within the same preview area

**Given** the preview
**When** it is displayed
**Then** preview data is fetched client-side via TanStack Query, thumbnails may keep their own aspect ratio, and all copy contains no em-dashes, double-dashes, or emoji

---

## Epic 29: Video Upload and Video Formats

Unlock every video format by accepting a complete user-uploaded video (audio already embedded), validating it against per-platform constraints, storing and hosting it, and publishing it through a single durable, processing-aware job. After this epic a user can publish Instagram Reels, Instagram and Facebook video Stories, Facebook Reels, X Video, LinkedIn Native Video, and Threads video and carousel. There is no server-side video assembly, rendering, or audio mixing. Stories 29.1 through 29.3 are an ordered sub-foundation and must precede every format story.

### Story 29.1: Enumerate per-platform video constraints and build the shared constraint-map

As a platform engineer,
I want every per-platform, per-format video constraint enumerated in one shared module,
So that the upload validator and any publish-time guard read the same limits and no validator hardcodes its own.

**Acceptance Criteria:**

**Given** OQ-7 (per-platform video upload constraints)
**When** the platform documentation is reviewed for each video format
**Then** duration, aspect ratio, dimensions, supported codec/container, and maximum file size are recorded for Instagram Reel and Story, Facebook Reel and Story, X Video, LinkedIn Native Video, and Threads video

**Given** the enumerated values
**When** the constraint-map module is built
**Then** it exposes the constraints keyed by `(platform, post_format)` and is the single source both the upload-time validator (Story 29.2) and any publish-time guard read
**And** no other module hardcodes a video limit

**Given** this is a Phase 3 entry gate
**When** the constraint-map is incomplete for a target format
**Then** that format's story is blocked until its constraints are filled

### Story 29.2: Upload, validate, host, and retain a user-provided Video Asset

As a user,
I want to upload a finished video and have it validated and hosted,
So that my video is ready to publish and I know up front whether it meets each platform's rules.

**Acceptance Criteria:**

**Given** the video upload control in the composer
**When** a user uploads a complete video file
**Then** the file is stored in Supabase Storage and served as a public CDN URL that platform APIs can fetch, and a Video Asset reference (URL plus metadata: duration, aspect ratio, dimensions) is recorded and referenced by the Campaign

**Given** an uploaded video and a target format
**When** validation runs during composer or approval (not at scheduled fire time)
**Then** the video is accepted only if it meets that format's constraints from the constraint-map, otherwise it is rejected with a clear, non-technical message naming the failed constraint
**And** no server-side transcoding, rendering, or audio mixing is performed

**Given** the upload control
**When** it is shown
**Then** it surfaces accepted container, codec, size, and duration up front, shows a non-technical warning to use cleared audio, and contains no em-dashes, double-dashes, or emoji

**Given** a Video Asset and its Campaign
**When** the Campaign is deleted or the retention scheduler runs
**Then** the MP4 is retained while the Campaign exists and is deleted with the Campaign or via the existing cleanup scheduler

### Story 29.3: Durable, processing-aware video publish job

As a user,
I want video publishing to run as a single durable job that survives the platform processing wait,
So that a long upload or processing step never loses progress or leaves my post stuck.

**Acceptance Criteria:**

**Given** a video publish
**When** it starts
**Then** it runs as a single durable `jobs` record that performs the chunked or container upload and polls platform-side processing to completion, resumable via `publish_progress` (no separate render job)

**Given** platform-side processing
**When** the job polls status
**Then** polling is bounded by a per-platform maximum wait and a configured poll/backoff cadence, and on timeout the post is set `failed` with a distinct timeout reason and never left `pending`

**Given** each step of the job
**When** it runs
**Then** it emits a structured log line and a per-`(platform, post_format, step)` metric with no token or credential in the payload

**Given** the composer or Approval Gate
**When** a video is processing
**Then** a bounded, non-spinner status is shown (monospace status line, `aria-live="polite"`) with clear timeout-handling copy on failure, respecting `prefers-reduced-motion`

### Story 29.4: Publish Instagram Reel

As a user,
I want to publish a Reel to Instagram,
So that my Instagram content goes out in the short vertical video format that gets reach.

**Acceptance Criteria:**

**Given** an approved Campaign with Reel selected for Instagram and a validated Video Asset
**When** it is published
**Then** a thin `(instagram, reel)` step creates a container with `media_type=REELS` and the public `video_url`, the durable job polls the container until FINISHED, and the Reel is published

**Given** the Reel publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured (requesting `media_product_type` to distinguish the Reel) and status is set to `published`

**Given** the video fails Instagram Reel constraints
**When** the Campaign is validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.5: Publish Instagram Video Story

As a user,
I want to publish a video Instagram Story,
So that I can post ephemeral video content to Instagram.

**Acceptance Criteria:**

**Given** an approved Campaign with Story selected for Instagram and a validated Video Asset
**When** it is published
**Then** a thin step creates a video STORIES container and the durable job publishes it after processing completes

**Given** the story publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

**Given** the video fails Instagram Story constraints
**When** validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.6: Publish Facebook Reel

As a user,
I want to publish a Reel to a Facebook Page,
So that my Facebook video content publishes in the format the platform supports.

**Acceptance Criteria:**

**Given** an approved Campaign with Reel selected for a Facebook Page and a validated Video Asset
**When** it is published
**Then** thin steps run the `POST /{page-id}/video_reels` 3-phase flow (start returns a video id, upload to `rupload.facebook.com`, finish with `video_state=PUBLISHED`) and the durable job polls processing to completion
**And** platform-native scheduling (`video_state=SCHEDULED` with `scheduled_publish_time`) is not used; scheduling is only via APScheduler

**Given** the Reel publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published` (all API-published Facebook video is a Reel)

**Given** the video fails Facebook Reel constraints
**When** validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.7: Publish Facebook Video Story

As a user,
I want to publish a video Facebook Story to a Page,
So that I can post ephemeral video content to Facebook.

**Acceptance Criteria:**

**Given** an approved Campaign with Story selected for a Facebook Page and a validated Video Asset
**When** it is published
**Then** thin steps run the `POST /{page-id}/video_stories` upload-session flow and the durable job completes the publish after processing

**Given** the story publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

**Given** the video fails Facebook Story constraints
**When** validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.8: Publish X Video

As a user,
I want to publish a video on X,
So that I can share native video on X without leaving the tool.

**Acceptance Criteria:**

**Given** an approved Campaign with Video selected for X and a validated Video Asset
**When** it is published
**Then** the existing chunked `/2/media/upload` INIT/APPEND/FINALIZE flow uploads the video, the durable job polls processing status until ready, and a single X post is created attaching the media id

**Given** the video publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

**Given** the video fails X Video constraints
**When** validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.9: Publish LinkedIn Native Video

As a user,
I want to publish native video to LinkedIn on a personal profile or organization page,
So that my LinkedIn content uses native video.

**Acceptance Criteria:**

**Given** an approved Campaign with Video selected for LinkedIn and a validated Video Asset
**When** it is published
**Then** thin steps upload the video and publish it via `rest/posts` with a video reference, with the durable job handling upload completion

**Given** the target is an organization page
**When** the Campaign is published
**Then** it publishes on the current Development tier, and if the org lacks Community Management Standard approval the user sees a clear pre-publish message and a personal-profile fallback option

**Given** the video publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

### Story 29.10: Publish Threads Video and Carousel

As a user,
I want to publish video and carousel posts to Threads,
So that my Threads content is not limited to text and a single image.

**Acceptance Criteria:**

**Given** an approved Campaign with a video or carousel format selected for Threads and valid media
**When** it is published
**Then** thin steps run the Threads container flow with the appropriate media types and the durable job completes the publish after any processing

**Given** the post publishes
**When** the orchestrator finishes
**Then** the post ID and permalink are captured and status is set to `published`

**Given** the media fails the Threads constraints
**When** validated pre-publish
**Then** publish is blocked with a plain-language message naming the failed constraint

### Story 29.11: Format-aware Approval Gate preview for Reel and video formats

As a user,
I want to see my Reel or video post previewed before I approve,
So that I can review the actual video and its format in the Approval Gate.

**Acceptance Criteria:**

**Given** a Campaign with a Reel, video Story, or other video format selected and a validated Video Asset
**When** the Approval Gate renders
**Then** the uploaded video is previewed (playable) alongside its caption, within the existing two-panel layout at `lg` and single column below

**Given** a video still processing or failing validation
**When** the Approval Gate renders
**Then** the preview area shows the bounded processing status or the plain-language validation message from Stories 29.2 and 29.3, respecting `prefers-reduced-motion`

**Given** the preview
**When** it is displayed
**Then** preview data is fetched client-side via TanStack Query, and all copy contains no em-dashes, double-dashes, or emoji

---

## Epic 30: Published-State Migration and Analytics Repoint

Complete the cutover so `campaign_posts` is the sole owner of published state and the legacy `PublishedPost` table is retired without losing analytics history. After this epic every analytics and metrics reader points at `campaign_posts`, `post_metrics` history is preserved, and `PublishedPost` and the transitional dual-write are gone. This epic touches the shipped analytics subsystem, so it is sequenced last and gated by the Epic 27 drift metric. All schema work uses the Alembic CLI.

### Story 30.1: Repoint analytics and metrics readers to campaign_posts

As a platform engineer,
I want every reader of published state moved onto campaign_posts,
So that analytics runs entirely off the new source of truth and PublishedPost can later be retired safely.

**Acceptance Criteria:**

**Given** the readers listed in the architecture (`services/analytics.py`, `workers/analytics.py`, `repositories/published_posts.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, and the `upsert_published_post` capture calls in `services/publishing.py`)
**When** they are repointed
**Then** each reads and writes per-platform published result (`status`, `platform_post_id`, `permalink`, `published_at`) from `campaign_posts` rather than `PublishedPost`

**Given** the repointed readers
**When** existing analytics flows run
**Then** they return the same results as before for already-published campaigns, with no regression in reported metrics

**Given** the repoint is complete
**When** a new publish captures its result
**Then** the capture writes `campaign_posts` as the authority (dual-write to `PublishedPost` remains only until the contract migration in Story 30.4)

### Story 30.2: Remap post_metrics foreign key to campaign_posts preserving history

As a platform engineer,
I want the post_metrics foreign key remapped from PublishedPost to campaign_posts without losing history,
So that all historical per-post metrics survive the model cutover.

**Acceptance Criteria:**

**Given** the `post_metrics.published_post_id` NOT NULL FK referencing `PublishedPost`
**When** the remap migration runs (Alembic CLI-generated with hand-added DML)
**Then** each `post_metrics` row is remapped to the corresponding `campaign_posts` row by `(campaign_id, platform)`, and all `post_metrics` history is preserved

**Given** a `(campaign_id, platform)` that has more than one `campaign_posts` row (differing `post_format`)
**When** the remap resolves the target row
**Then** it attaches history to a single deterministically chosen row per the pinned remap-key rule (rule documented in this epic; escalated to architecture if non-obvious), with no ambiguous or duplicate mapping

**Given** the remap is complete
**When** the FK is validated
**Then** no `post_metrics` row is orphaned and the FK references `campaign_posts`

### Story 30.3: Align Meta Graph API to v26 and handle the FB reach-metric retirement

As a platform engineer,
I want the Meta integration aligned to Graph v26 with the retired FB reach metric handled,
So that Meta metrics keep working through the version move that coincides with the model cutover.

**Acceptance Criteria:**

**Given** the current in-code Meta floor of v25.0
**When** the integration is aligned to the v26.0 target
**Then** Meta publish and metrics calls use v26.0 and are verified current at the time of the work

**Given** the 2026 Facebook reach-metric retirement
**When** `meta_metrics.py` is updated during the repoint
**Then** the retired reach metric is handled gracefully (no crash, clear absence handling) and remaining metrics continue to report

**Given** the Meta changes
**When** metrics run against repointed `campaign_posts`
**Then** Meta metrics are captured and reported without regression

### Story 30.4: Contract migration to drop PublishedPost and remove dual-write

As a platform engineer,
I want PublishedPost dropped and dual-write removed once nothing reads the old table,
So that campaign_posts is the single source of truth with no residual tech debt.

**Acceptance Criteria:**

**Given** the contract migration is proposed
**When** its entry gate is checked
**Then** it proceeds only when the Epic 27 drift metric reads approximately zero and no reader of `PublishedPost` remains

**Given** the gate passes
**When** the contract migration runs (Alembic CLI-generated)
**Then** the transitional dual-write is removed and the `PublishedPost` table is dropped, with `campaign_posts` as the sole owner of published state

**Given** the migration is complete
**When** publish, analytics, and metrics flows run
**Then** they operate entirely off `campaign_posts` with no reference to `PublishedPost`, and no publish history or metrics history is lost
