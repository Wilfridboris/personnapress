# Epic 27 Context: Post Format Foundation and Zero-Media Publishing

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Establish the rich-content data model and prove it end to end by shipping the first user-visible rich formats that need no media pipeline, no new OAuth scopes, and no Access Tier change: X Poll and X Thread. After this epic a user can choose a Post Format per platform for a Campaign, the system drafts and validates that format's structure in the Client's voice, and X polls and threads publish with partial-failure handling for threads. This is the foundation epic for Rich-Media Publishing: it lands the `campaign_posts` + `media_items` model (expand migration, backfill, dual-write), the dispatch registry, the content-schema registry, the single campaign-status derivation authority, and the format-aware composer that every later epic (28 image/document, 29 video, 30 migration contract) builds on.

## Stories

- Story 27.1: Expand migration for campaign_posts and media_items with backfill and dual-write
- Story 27.2: Dual-write integrity and drift metric
- Story 27.3: Per-format content-schema registry and typed dispatch and step contract
- Story 27.4: Per-platform status and single campaign-status derivation authority
- Story 27.5: Resumable multi-step publish orchestration
- Story 27.6: Per-platform Post Format selection with one active format enforcement
- Story 27.7: Format-appropriate generation for X thread and poll
- Story 27.8: Pre-publish format validation framework with Phase 1 rules
- Story 27.9: Publish X Poll
- Story 27.10: Publish X Thread with partial-failure handling
- Story 27.11: Format-aware Approval Gate preview for thread and poll

## Requirements & Constraints

- A Campaign stores an independent Post Format per connected platform; the composer offers only formats valid for that platform (X: Feed, Poll, Thread). Default is Feed, so existing Campaigns are unchanged.
- Format-appropriate generation produces the right structure in the Client's voice: Thread as an ordered set of posts each within the per-post character limit; Poll as a question plus 2 to 4 options with a duration. Auto-drafted structure should need no structural edits in the majority of reviews (tracked against the SM-C2 counter-metric).
- Pre-publish validation blocks publish with a specific, plain-language message when a format constraint is violated (character limit, option count 2 to 4, missing poll duration). Messages carry no em-dashes, no double-dashes, and no raw API error codes.
- Publish reliability: multi-step publishes record partial-success state and support retry; a failed step must never leave a Campaign ambiguous. Retry must never double-post.
- Observability: each publish path logs enough to diagnose failures with no token or credential in any payload.
- Copy discipline across all new surfaces: no em-dashes, no double-dashes, no emoji, no exclamation markers (Paper Style calm-authority microcopy).

## Technical Decisions

- Normalized model (new child tables): `campaign_posts` = one row per platform destination (`platform`, `post_format` enum, `content` JSONB shaped per format, `meta` JSONB, plus publish-result fields `status`/`platform_post_id`/`permalink`/`published_at`). `media_items` = Campaign-owned ordered asset pool; each post carries an ordered `media_refs` list. Campaign keeps `blog_html`/`brain_dump`.
- `post_format` enum values: `feed, reel, story, carousel, poll, thread, video, document`. Unique key `(campaign_id, platform, post_format)`; one active format per `(campaign, platform)` enforced in composer and state machine.
- Migration is expand/contract, Alembic CLI generated (never a hand-written revision id). This epic does the expand phase only: create tables, backfill one row per (Campaign, connected platform) via explicit legacy-column-to-Platform-enum map (default `post_format=feed`), migrate single `image_url`/`image_alt` into one `media_item`, enable dual-write to `PublishedPost`. A documented downgrade path must remove new tables without data loss. `PublishedPost` is retired later in Epic 30, not here.
- Content-schema registry: one versioned module, a Pydantic model per format. Phase 1 shapes: `feed` = `text, caption?`; `thread` = `posts: [{text}]`; `poll` = `question, options: [str], duration_minutes: int`. Every producer validates before write; every publisher reads through the model. New field = version bump, never an ad-hoc key.
- Central dispatch, thin steps: `services/publishing.py` holds a `(platform, post_format)` registry keyed by canonical enum values, runs the multi-step sequence, owns resume state and decryption. Integration steps are single-API-call functions returning a typed `PublishStepResult {ref, extra}` (never a bare str/list/dict); they hold no orchestration/retry/state and never write to `campaign_posts`. Adding a format = add a step + register it.
- Resume state lives under the fixed key `campaign_posts.meta.publish_progress` as an ordered list of `{step, ref, done_at}`. Retry resumes from the first step absent; no separate steps table. Appending progress is NOT a status transition. The orchestrator (not the integration) stamps progress, fetches the permalink after the terminal step, and sets `campaign_posts.status`.
- Single status authority: per-platform status on `campaign_posts` (`published | failed | pending`). Campaign-level status derived in exactly one place, `derive_campaign_status(campaign_id)` in `services/publishing.py`: `published` if all posts published, `failed` if all failed, `partially_published` if at least one of each. Retire the existing `workers/publish.py` results-dict derivation so no second path derives status.
- Dual-write integrity (Story 27.2): the write to `campaign_posts` and `PublishedPost` is atomic or a divergence is logged with reconciliation context (no silent half-write, no credentials in the log). Define `PublishedPost` dual-write semantics for the new `pending`/`partially_published` states. Emit a drift metric counting rows where the two disagree on published result for the same `(campaign_id, platform)`; steady-state with no injected fault reads zero.
- Scheduling: APScheduler is the only scheduler; platform-native scheduling must not be wired.
- X publishing specifics: polls and threads are pure JSON on `/2/tweets`; a thread chains each post as a reply to the previous. API target X v2.
- Frontend data flow: server components do auth/session only; all composer, preview, and publish-status data fetching runs client-side via TanStack Query (avoids Turbopack RSC re-render loops).

## UX & Interaction Patterns

- Per-platform Post Format selector in composer/Approval Gate, offering only valid formats per platform, default Feed. Paper Style: rounded-none, visible labels, no pill shapes.
- Format-appropriate content is auto-drafted in the Client's voice (thread as ordered posts, poll as question + 2 to 4 options + duration) and shown in a read-only, format-aware preview. Phase 1 deliberately ships NO interactive thread/poll structural editor (no manual add/remove segment controls, no option fields): per the SM-C2 counter-metric the auto-drafted structure should need no structural edits in the majority of reviews, so the composer presents the drafted structure and its per-post N/280 counter (Danger at 95% capacity) as a preview rather than an editing surface. [RECONCILED 2026-10-02, Epic 27 retro F4: the earlier wording described interactive editors; the as-built is auto-draft plus read-only preview. Interactive structural editors remain available as future scope if review data shows users need to restructure drafts.]
- Format-aware Approval Gate preview within the existing two-panel layout (two-panel at `lg`, single column below): thread previewed as an ordered sequence showing per-post character use; poll previewed showing question, options, and duration.
- Partial-publish UX: add a `partially_published` status badge consistent with the existing five-state set; show per-platform status (published/failed/pending); allow retrying only failed platforms with attempt count ("Attempt N of 3"); reflect resume state. Badges always carry text, never color alone.
- Format-aware generation states: typewriter display cycles messages like "Drafting your thread...", "Drafting poll options...", `aria-live="polite"`, with a simple pulse fallback under `prefers-reduced-motion`.
- WCAG 2.2 AA, 44px minimum touch targets, keyboard tab order, no drag-only interactions.

## Cross-Story Dependencies

- Story 27.1 (model + migration + dual-write) is the base for all other stories.
- Story 27.2 depends on 27.1 (dual-write must exist); its drift metric is the contract gate Epic 30 reads before dropping `PublishedPost`.
- Story 27.3 (registry + dispatch + typed step contract) underpins 27.9 and 27.10 and all later-epic format steps.
- Story 27.4 (derive_campaign_status) and 27.5 (resume orchestration) are prerequisites for 27.10's partial-failure handling.
- Stories 27.9 and 27.10 depend on 27.3, 27.4, 27.5, and the composer/validation from 27.6, 27.7, 27.8.
- Epic 27 is standalone (ships working X poll/thread) and is the foundation that Epics 28, 29, and 30 build on.
