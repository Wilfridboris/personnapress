---
name: 'Rich-Media Publishing'
type: architecture-spine
purpose: build-substrate
altitude: feature
paradigm: 'Layered (inherited) + orchestrated publish pipeline with thin swappable adapters'
scope: 'Publishing rich content formats (Reels, Stories, video, polls, threads, multi-image, documents, carousels) across Meta, X, LinkedIn, Threads'
status: final
created: '2026-09-19'
updated: '2026-09-20'
binds: ['PRD prd-rich-media-publishing-2026-09-19 FR-1..FR-23']
sources:
  - '_bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/prd.md'
  - '_bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/addendum.md'
  - '_bmad-output/planning-artifacts/architecture.md'
companions: []
---

# Architecture Spine — Rich-Media Publishing

## Design Paradigm

Inherits the product's **layered** paradigm: `routers` (thin HTTP) to `services` (orchestration) to `repositories` (DB) to `integrations` (one module per external API, no business logic).

This feature adds one pattern on top for the publish flow: an **orchestrated pipeline with thin adapters**. `services/publishing.py` is the single brain that sequences multi-step publishes and owns resume state; integration modules are thin, replaceable edges that only call an external API and return ids. Video is a user-provided upload (AD-7), so no rendering stage exists in v1.

## Inherited Invariants

Read-only constraints from the master architecture (`architecture.md`) and `project-context.md`. Not re-derived here; a local decision contradicting one is a conflict, not an override.

| Inherited | From parent | Binds here |
| --- | --- | --- |
| Layered boundaries, no business logic in routers/integrations | master architecture | All new code placement |
| `services/publishing.py` is sole credential-decrypt point and the dispatcher; staggered outbound calls (2s X, 5s LinkedIn) | master architecture | AD-6, all publish paths |
| Job durability: a `jobs` record before every BackgroundTask | master architecture | AD-7, AD-11 |
| SQLModel + Alembic; migrations via CLI only (never hand-write revision ids) | master architecture + project-context | AD-1, AD-3 (migration) |
| snake_case-through (DB to API to TS) | master architecture | AD-1 content/field shapes |
| Server components do auth/session only; all data fetching via React Query (Turbopack RSC-loop mitigation) | project-context | Any composer/status UI |
| Media in Supabase Storage, served as CDN URLs + `next/image` | master architecture | AD-8 |
| Campaign state machine transitions are atomic | master architecture | AD-5 |

## Invariants & Rules

### AD-1 — Normalized rich-content model [ADOPTED]
- **Binds:** all reads/writes of post content and media (FR-1, FR-2, FR-3, all format FRs)
- **Prevents:** divergent per-format storage; threads/polls/carousels shoehorned into flat columns
- **Rule:** Content lives in two child tables. `campaign_posts` = one row per platform destination (`platform`, `post_format` enum, `content` JSONB shaped per format, plus publish-result fields). `media_items` = ordered assets. `Campaign` keeps `blog_html`/`brain_dump`. Old `x_post`/`linkedin_post`/`instagram_caption`/`facebook_post`/`threads_post`/`image_url` migrate into the new tables (Alembic CLI migration).

### AD-2 — Media pool with per-post ordered refs [ADOPTED]
- **Binds:** `media_items`, `campaign_posts` (FR-2, carousel/multi-image/video FRs)
- **Prevents:** duplicating an asset reused across platforms; ambiguous media ownership
- **Rule:** `media_items` belong to the `Campaign` (a shared asset pool). Each `campaign_posts` row carries an ordered `media_refs` list of `media_item` ids. Ordering is per post, never global.

### AD-3 — campaign_posts owns published state [ADOPTED]
- **Binds:** publish result, analytics reads (FR groups; Epic 25 analytics)
- **Prevents:** two owners of published state (the old `PublishedPost` vs new model)
- **Rule:** `campaign_posts` is the single source of truth for per-platform publish result (`status`, `platform_post_id`, `permalink`, `published_at`). `PublishedPost` is retired, but only via the expand/contract migration in **AD-15** (a naive one-shot drop is forbidden). The full reader/writer set that must be repointed is: `services/analytics.py`, `workers/analytics.py`, `repositories/published_posts.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, the `upsert_published_post` capture calls in `services/publishing.py`, and the **`post_metrics.published_post_id` NOT NULL FK** (remapped to `campaign_posts` by `(campaign_id, platform)`, preserving all `post_metrics` history).

### AD-4 — Resumable multi-step publish [ADOPTED]
- **Binds:** every multi-step publish path (threads, carousels, container-then-publish, chunked video)
- **Prevents:** double-posting on retry; ambiguous mid-publish state; divergent resume-record shapes across formats
- **Rule:** Resume progress lives under one fixed key, `campaign_posts.meta.publish_progress`, as an ordered list of step records `{step: str, ref: str, done_at: str}` (never a bespoke per-format shape such as a flat `posted_tweet_ids` list). As each step succeeds the orchestrator appends its record; a retry reads the list and resumes from the first step absent. No separate steps table. Appending progress is not a Campaign status transition and does not violate the inherited atomic-status rule (status changes only on AD-5 terminal derivation).

### AD-5 — partially_published status; single derivation authority [ADOPTED] [RECONCILED 2026-10-02, Epic 27 retro F1]
- **Binds:** Campaign state machine, retry UX (FR-1, all publish FRs)
- **Prevents:** calling a Campaign `failed` when some platforms went live; two code paths deriving Campaign status differently
- **Rule:** Per-platform status lives on `campaign_posts` (`published | failed | pending`) and is the per-leg source of truth (the drift metric and Epic 30 analytics read it directly). Campaign-level status is **derived in exactly one place** (`services/publishing.py`, a single `derive_campaign_status` function): `published` if all legs published, `failed` if all failed, `partially_published` if at least one of each. The existing `workers/publish.py` results-dict derivation is retired and both workers call the single deriver, so no second code path derives Campaign status. Extends the inherited machine (`...published/rejected/failed/partially_published`).
- **As-built reconciliation (Epic 27):** `derive_campaign_status` takes the per-platform **results mapping** the orchestrator produces for the attempt (`derive_campaign_status(results: Mapping[str, str])`), not a `campaign_id` that re-queries `campaign_posts.status`. The success vocabulary is `{success, success_text_only, already_published}`; `skipped` is neutral; every other value is a failure. This satisfies the single-authority invariant (one function, both workers call it, correct `partially_published`) while deriving from the live attempt rather than a post-write query. **Epic 30 consequence:** analytics/readers that need durable per-platform published state must read `campaign_posts.status` directly (the per-leg source of truth), never re-derive campaign status from a stale results dict. A future consolidation MAY move the deriver to read `campaign_posts.status` by `campaign_id`; that is deferred, not required, and must carry the retry path's leg updates with it.

### AD-6 — Central dispatch, thin integration steps [ADOPTED]
- **Binds:** `services/publishing.py`, all `integrations/*` publish functions
- **Prevents:** sequencing/resume logic scattering across integration modules
- **Rule:** `publishing.py` holds a `(platform, post_format)` dispatch registry, runs the multi-step sequence, and owns AD-4 resume state and decryption. Integration functions are thin single-step calls that hit one external API and return platform ids; they hold no orchestration, retries, or state. A new format is "add an integration function + register it," never an edit to the dispatcher internals. The registry key space and the step return contract are fixed in **AD-14**.

### AD-7 — Video is a user-provided upload; no assembly in v1 [ADOPTED]
- **Binds:** FR-15, all video-format FRs (supersedes the earlier buy-a-render-API decision; PRD OQ-1 no longer applies to v1)
- **Prevents:** building render infra or a render-vendor dependency for v1
- **Rule:** For every video format the user uploads a complete video file that already contains its audio. The system validates it against per-platform constraints (duration, aspect ratio, dimensions, codec, file size), stores it, and publishes it. There is no server-side video assembly, image-to-video rendering, or audio mixing in v1. Text-to-video and image-assembly remain future capabilities (Deferred).

### AD-8 — Video asset location; no audio handling [ADOPTED]
- **Binds:** uploaded video (FR-15)
- **Prevents:** ad-hoc asset stores; owning audio licensing we cannot clear
- **Rule:** The uploaded MP4 is stored in Supabase Storage and served as a public CDN URL for platform ingestion (and as the source for chunked uploads where a platform requires them). No audio or Cleared-Audio handling: audio arrives baked into the user's video, and the user is responsible for its licensing. The product never attaches platform trending/library music (unchanged).

### AD-9 — Video validated at upload/approval time [ADOPTED]
- **Binds:** video publish flow, scheduled video (FR-15, scheduling)
- **Prevents:** an invalid video silently missing a scheduled slot
- **Rule:** The user's video is uploaded and validated against platform constraints during composer/approval, not at scheduled fire time. A scheduled publish sends an already-validated asset. Constraint failures surface during review. The per-platform, per-format constraint values (duration, aspect ratio, codec, max size) live in **one shared constraint-map module** that both the upload-time validator and any publish-time guard read; values are filled from OQ-7. No validator hardcodes its own limits.

### AD-10 — Single scheduling authority [ADOPTED]
- **Binds:** all scheduled publishes (scheduling FRs)
- **Prevents:** split "when will this publish" state across our clock and platform-native scheduling
- **Rule:** APScheduler is the one scheduler for all platforms and formats. Platform-native scheduling (for example Facebook `scheduled_publish_time`) is not used.

### AD-11 — Single durable, processing-aware video publish job [ADOPTED]
- **Binds:** video publish async flow (FR-15, video FRs)
- **Prevents:** losing progress across the platform-processing wait (supersedes the earlier render+publish two-job chain)
- **Rule:** A video publish is a single durable `jobs` record that performs the chunked/container upload and polls platform-side processing to completion, resumable per AD-4. There is no render job (AD-7). Processing polling is bounded: a max wait and a poll/backoff cadence are configured per platform; on timeout the post is set `failed` with a distinct timeout reason (never left pending). Each step emits a structured log line and a per-`(platform, post_format, step)` metric, following the inherited structured-logging convention, with no token/credential in the payload.

### AD-12 — Video retention [ADOPTED]
- **Binds:** uploaded MP4 lifecycle
- **Prevents:** divergent cleanup logic; broken re-publish/revision
- **Rule:** The MP4 is retained while its Campaign exists (supports re-publish, revision, audit) and deleted with the Campaign or via the existing retention/cleanup scheduler.

### AD-13 — Per-format content schema registry [ADOPTED]
- **Binds:** every writer and reader of `campaign_posts.content` (FR-4 generation, FR-6/7 poll+thread, all format publishers)
- **Prevents:** producer and publisher choosing incompatible JSON shapes for the same format (e.g. thread as `{segments:[]}` vs read as `content["posts"]`; poll duration minutes vs hours; carousel caption location)
- **Rule:** The shape of `content` for each `post_format` is fixed in one versioned registry (a Pydantic model per format, single module). Canonical shapes (JSON): feed/reel/story/video = `text, caption?`; thread = `posts: [ {text: str}, ... ]`; poll = `question, options: [str], duration_minutes: int`; carousel/multi-image = `caption, slides?: [ {caption?: str} ]`; document = `title, text`. Every producer validates against the registry model before write; every publisher reads through it. A new field is a registry version bump, never an ad-hoc key.

### AD-14 — Typed step contract and canonical dispatch keys [ADOPTED]
- **Binds:** `services/publishing.py` dispatch registry, all `integrations/*` step functions
- **Prevents:** untyped/ambiguous step return values; forked `(platform, post_format)` naming; unassigned idempotency and permalink ownership
- **Rule:** Every integration step returns a typed `PublishStepResult {ref: str, extra: dict}` (never a bare str/list/dict). The dispatch registry key is `(platform, post_format)` using canonical enum values only: Facebook video maps to key `(facebook_page, reel)`, LinkedIn carousel to `(linkedin, document)`, Instagram carousel to `(instagram, carousel)`. The orchestrator (not the integration) owns: stamping `publish_progress` immediately after each successful step (AD-4), fetching the permalink after the terminal step, and setting `campaign_posts.status`. Integrations never write to `campaign_posts`.

### AD-15 — Migration is expand/contract and fully specified [ADOPTED]
- **Binds:** the schema migration creating `campaign_posts`/`media_items` and retiring `PublishedPost` (AD-1, AD-3)
- **Prevents:** two migration authors producing different databases from identical data; a rolling-deploy outage; orphaned `post_metrics`
- **Rule:** The cutover is **expand/contract**, not a one-shot drop:
  1. **Expand:** create `campaign_posts` + `media_items`; backfill from existing `Campaign` columns and `PublishedPost`; begin dual-write (new code writes both `campaign_posts` and, transitionally, `PublishedPost`).
  2. **Repoint:** move every reader in AD-3 (including the `post_metrics.published_post_id` FK, remapped by `(campaign_id, platform)`) to `campaign_posts`.
  3. **Contract:** a later migration drops `PublishedPost` only after no reader remains.
- **Drift-gate caveat [RECONCILED 2026-10-02, Epic 27 retro F3]:** the Story 27.2 drift metric that gates the Contract phase is **feed-only by construction** (it compares `campaign_posts` legs with `status='published' AND post_format='feed'` against `PublishedPost`). Non-feed legs (poll, thread, and every later rich format) write `campaign_posts` only and never `PublishedPost`, so they are invisible to the metric. A drift reading of ~zero therefore certifies the feed set only. Before Epic 30 drops `PublishedPost`, confirm the dual-write coupling that the gate guards is genuinely feed-scoped (it is in Phase 1), or extend the metric, so a non-feed divergence can never slip the gate.
- **Mapping is pinned:** one `campaign_posts` row **per (Campaign, connected platform)** (not per non-null column); a legacy null text column means "no post for that platform" only when no `PublishedPost`/connection exists for it (the publish-time fallback chains in `publishing.py` do not create phantom posts); an explicit column-to-`Platform`-enum map covers all five legacy columns; the single `image_url`/`image_alt` becomes one `media_item` in the Campaign pool, referenced by every migrated post that had an image; default `post_format` is `feed`; on merge the old `UNIQUE(campaign_id, platform)` reconciles with the new `campaign_posts` unique key `(campaign_id, platform, post_format)`.
- **Per project rule:** the migration is Alembic CLI-generated; the data-migration/FK-remap DML is hand-added into the generated file (permitted by the deploy process).

### Dependency direction

```mermaid
graph TD
  R[routers/publishing.py, campaigns.py] --> S
  SCH[scheduler APScheduler] --> W[workers: publish]
  W --> S[services/publishing.py orchestration]
  S --> DISP{dispatch registry\n(platform, post_format)}
  DISP --> INT[integrations/* thin steps\nmeta, twitter, linkedin, threads]
  S --> REPO[repositories: campaign_posts, media_items, jobs]
  INT --> EXT[external platform APIs]
  UP[user video upload] --> STG[Supabase Storage MP4 + images]
  S --> STG
  INT -.reads/chunk-uploads.-> STG
```

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | `campaign_posts`, `media_items` tables (snake_case plural); `post_format` enum values `feed,reel,story,carousel,poll,thread,video,document,multi_image` (`multi_image` added by Story 28.2 for X and LinkedIn multi-image; `carousel` is the Instagram carousel only; LinkedIn carousel stays `(linkedin, document)`); dispatch keys are canonical `(platform, post_format)` per AD-14; integration step fns return typed `PublishStepResult` (AD-14), never bare ids |
| Data & formats | `content` and `meta` are JSONB, snake_case keys; per-format `content` shapes fixed in the AD-13 registry (not free-form); resume progress under `meta.publish_progress` as ordered `{step,ref,done_at}` records (AD-4); `media_refs` is an ordered array of `media_item` ids; `campaign_posts` unique key is `(campaign_id, platform, post_format)`; timestamps ISO 8601 UTC |
| State & cross-cutting | Per-platform status on `campaign_posts`; Campaign status derived in one place (AD-5); decryption only in `publishing.py`; all async work behind a `jobs` record; scheduling only via APScheduler (AD-10); bounded processing polls + per-step structured logging/metrics (AD-11); per-platform video constraints from one shared constraint-map (AD-9) |

## Stack

| Name | Version |
| --- | --- |
| Meta Graph API | v26.0 (target; v25.0 is the current in-code floor, one major behind since v26.0 shipped 2026-07-29) |
| Threads | on Graph API v26.0 (there is no standalone "v1.0" path) |
| X API | v2 |
| LinkedIn API | 202611 for posts and metrics, one constant in backend/app/integrations/linkedin_version.py (since Story 36-2) |

_(Verify each platform API version is still current at the start of the phase that uses it. The Meta v25 to v26 move interacts with the 2026 FB reach-metric retirement, which touches the AD-3 `meta_metrics.py` repoint. No video render vendor: video is user-uploaded per AD-7.)_

## Structural Seed

New core entities (names + relationships; attributes that are invariants are ADs above):

```mermaid
erDiagram
  CAMPAIGN ||--o{ CAMPAIGN_POSTS : has
  CAMPAIGN ||--o{ MEDIA_ITEMS : "owns (pool)"
  CAMPAIGN_POSTS }o..o{ MEDIA_ITEMS : "references (ordered media_refs)"
  JOBS }o--|| CAMPAIGN_POSTS : "renders/publishes"
```

Source-tree additions (backend; frontend composer/status UI follows inherited React Query rules):

```text
backend/app/
  integrations/
    meta.py              # + thin per-format step fns (reels, stories, carousel)
    twitter.py           # + thin step fns (poll, thread items, video chunks)
    linkedin.py          # + thin step fns (multi-image, document, poll, video)
  services/
    publishing.py        # + (platform, post_format) dispatch registry, resume state (AD-6, AD-4)
    media.py             # + user video upload + per-platform validation (AD-7, AD-9)
  workers/
    publish.py           # + platform-processing-aware, resumable (AD-4, AD-11)
  db/repositories/
    campaign_posts.py    # NEW (AD-1, AD-3)
    media_items.py       # NEW (AD-1, AD-2)
  models/
    campaign_post.py     # NEW; campaign.py loses per-platform text cols; media_item.py NEW
    content_schemas.py   # NEW: per-format content Pydantic registry (AD-13)
    constraints.py       # NEW: per-platform video constraint-map (AD-9)
  alembic/versions/      # expand/contract migration per AD-15 (create+backfill+dual-write, repoint incl. post_metrics FK, later drop)
```

## Capability → Architecture Map

| Capability / Area | Lives in | Governed by |
| --- | --- | --- |
| Post Format + media model (FR-1,2,3) | `campaign_posts`, `media_items`, models/repos | AD-1, AD-2, AD-3, AD-15 |
| Format-aware composer/validation (FR-4,5) | frontend composer + `services/generation.py`, `content_schemas.py` | AD-13, inherited RSC rule |
| Zero-media formats: X poll/thread (FR-6,7) | `twitter.py` steps + dispatch | AD-4, AD-6, AD-13, AD-14 |
| Multi-image + document (FR-8..12) | `meta.py`/`twitter.py`/`linkedin.py` steps | AD-2, AD-6, AD-14 |
| Image Stories (FR-13,14) | `meta.py` steps | AD-6, AD-14 |
| Video upload + validation (FR-15) | `services/media.py`, `constraints.py`, Supabase Storage | AD-7, AD-8, AD-9, AD-12 |
| Video formats (FR-17..23) | integration video steps + dispatch | AD-4, AD-6, AD-11, AD-14 |
| Partial-publish + retry | `services/publishing.py`, `campaign_posts` | AD-4, AD-5 |
| Scheduling | `scheduler/scheduler.py` | AD-10, AD-9 |
| Analytics repoint + migration | migration, `analytics.py`, `*_metrics.py`, `post_metrics` | AD-3, AD-15 |

## Deferred

- **Server-side video generation/assembly** (image-to-video, text-to-video, audio mixing). Out of v1 by AD-7 (users upload finished video). If added later, it slots in behind `services/media.py` as a new upstream step and does not change the publish spine.
- **Video pricing** (PRD OQ-2): resolved 2026-09-20. Video Campaigns are priced like any other (no render cost); storage/egress is monitored operationally, not billed. No architectural impact.
- **Pre-phase verifications** (from PRD): OQ-3 LinkedIn multi-image max; OQ-4 Meta `config_id` deprecated scope names; OQ-6 per-platform daily publish-rate limits the scheduler must respect (AD-10 owns enforcement once known).
- **X paid tier / LinkedIn Community Management Standard tier** provisioning: access gates, not architecture (tracked in PRD dependencies).


## Addendum: Epic 31 Video Clipping Studio (recorded by Story 31.1, 2026-11-30)

Appended without changing any section above. Source: `_bmad-output/planning-artifacts/epics-video-clipping.md` (decisions owner-confirmed 2026-11-30). Implementation details live in `_bmad-output/implementation-artifacts/epic-31-context.md`.

**The no-rendering-on-the-API-host invariant is unchanged.** AD-7 and AD-11 still hold for the publish path: the PersonnaPress API host performs no media processing, a video publish has no render job, and a finished clip is an ordinary user-provided Video Asset by the time it reaches publishing. Clip rendering happens before upload, either in the user's browser or on a separate pay-per-second cloud worker (Modal), never on the API host.

Decisions:

- D-1. Rendering never happens on the API host. Each export runs locally in the browser (WebCodecs with one maintained MP4 muxing library, on the user's hardware encoder) or in the cloud on Modal, chosen by the user per export. Default is local when the browser reports a hardware encoder and cloud when it does not; both are offered when available. The publish path stays render-free.
- D-2. The long recording is never uploaded. The browser reads the local file, extracts only the audio track for transcription, and uploads only finished short clips.
- D-3. Transcription uses OpenAI (`whisper-1` with word timestamps) behind one provider interface selected by configuration (`TRANSCRIPTION_PROVIDER`, default `openai`); no second provider in Epic 31.
- D-4. A finished clip is stored as an ordinary Video Asset (Story 29.2) and published by the unchanged Epic 29 steps.
- D-5. The editor is a desktop feature at launch (Chromium-based browsers first). Unsupported browsers and phones get a clear capability message, never a broken editor. Cloud export covers machines that cannot encode locally.
- D-6. No import from a YouTube URL. Local file only.
- D-7. Clips publish to TikTok and YouTube Shorts as well as the Epic 29 video formats (Epic 32).

Architecture rules:

- CA-1. All media processing code lives in `frontend/lib/clipping/` behind small typed modules (probe, audio extraction, timeline mapping, reframe, captions, export). UI components never call WebCodecs directly.
- CA-2. Heavy work runs in Web Workers; the main thread stays responsive and every long step is cancellable.
- CA-3. One shared timeline-mapping function converts source time to clip time (trim plus pause cuts). Captions, preview, and export all use it.
- CA-4. Server responsibilities are limited to receiving the extracted audio, transcription, clip suggestion, persisting clip metadata, usage metering, and the Epic 29 Video Asset path. Each long server step is a durable `jobs` record.
- CA-5. All output limits (duration, size, aspect, codec) come from the Story 29.1 constraint-map; the export validates against it before upload.
- CA-6. Third-party model or WASM files are self-hosted with the app and loaded lazily only inside the Clips area; nothing is fetched from a third-party CDN at runtime.
- CA-7. Tenant isolation on every table, route, and storage path.

Story 31.1 choice: the browser media library is Mediabunny (MPL-2.0), pinned at exactly 1.66.0 in `frontend/package.json`, bundled from npm and loaded only inside the media worker.
