---
title: Rich-Media Publishing
created: 2026-09-19
updated: 2026-09-19
status: draft
version: 0.3 (video rescoped to user-upload, no assembly; 2026-09-20)
parent_prd: prd-PersonnaPress-2026-06-14/prd.md
---

# PRD: Rich-Media Publishing
*Working title, confirm.*

## 0. Document Purpose

This PRD defines a new capability for PersonnaPress: publishing rich content formats (Reels, Stories, videos, polls, threads, multi-image posts, and documents) across the social platforms it already connects to, expanding beyond today's "single text plus one optional image" direct-post model. It is written for the product owner (Boris), the designer, and the engineering team, and it feeds downstream epics and stories.

This is a **standalone feature PRD**. The master document, `prd-PersonnaPress-2026-06-14/prd.md`, describes the shipped product and stays the source of truth for current state; this document is the planning artifact for work not yet built. Functional requirements here are numbered FR-1 onward **within this document**; when the feature is broken into epics, IDs can be rebased onto the master PRD's FR-36-onward sequence. Technical detail (exact Graph API endpoints, upload flows, API versions, per-format permission mapping) lives in `addendum.md`; this PRD states capabilities, not implementation. Assumptions inferred during the Fast-path draft are tagged inline as `[ASSUMPTION: ...]` and indexed in section 12.

Vocabulary follows the Glossary (section 3) verbatim, and reuses the master PRD's terms (Campaign, Client, Platform Connection, Approval Gate) unchanged.

## 1. Vision

PersonnaPress already turns a Brain Dump into a blog post and a matching social campaign, then publishes it across many platforms. But the social side speaks only one dialect: a caption with, at most, one image. The platforms it publishes to have moved on. Reach today lives in Reels, Stories, carousels, native video, polls, and threads. A tool that can only post a caption and a photo is publishing 2019-era content into a 2026 feed.

Rich-Media Publishing closes that gap. It lets a Client's approved Campaign go out in the format each platform actually rewards: a Reel on Instagram, a carousel on LinkedIn, a poll or a thread on X, a Story on Facebook. The same voice-fidelity and human-approval guarantees that define PersonnaPress carry over unchanged. Nothing auto-publishes, and every format still sounds like the Client.

The strategic bet: format parity is table stakes for a "publishes for you across every platform" positioning. A user who has to leave PersonnaPress to post a Reel or a carousel has a workflow that is only half-replaced. Format coverage is what turns "AI writing assistant" into "the tool I actually publish from."

## 2. Target User

### 2.1 Jobs To Be Done

- **Functional:** "I want my posts to go out as Reels and carousels, not just flat photos, because that is what gets reach now."
- **Functional:** "I want to run a poll or post a thread on X without leaving the tool."
- **Functional (Agency):** "My clients expect on-format content. A photo-only post makes my agency look dated."
- **Emotional:** "I do not want to feel like my publishing tool is behind the platforms it publishes to."
- **Contextual:** "I approved a week of content in one session. I want the video ones to actually publish as video, automatically, on schedule."

### 2.2 Non-Users (v1)

- **Users who want to attach platform trending audio to Reels/Stories.** This is not technically possible via any platform API (see section 8, Constraints). Audio must already be embedded in the video the user uploads. Users expecting the in-app "pick a trending sound" experience are out of scope.
- **Users wanting PersonnaPress to create or assemble the video for them (image-to-video, text-to-video, or audio mixing).** v1 accepts a complete user-uploaded video that already contains its audio; it does not generate, assemble, or render video. `[ASSUMPTION: all server-side video creation/assembly is out of scope for v1; users upload finished video.]`
- **LinkedIn advertisers wanting sponsored/native carousel via API.** True organic carousel is not available through the LinkedIn API (sponsored-only). v1 uses the document/PDF workaround instead.

### 2.3 Key User Journeys

- **UJ-1. Marcus publishes a weekly Reel and an X thread from one session.**
  - **Persona and context:** Marcus is a business coach who publishes weekly. His voice profile and Meta, X, and LinkedIn connections are already configured.
  - **Entry state:** authenticated, on the Campaign approval screen for this week's batch.
  - **Path:** He opens a Campaign, picks **Reel** as the Instagram format and **Thread** as the X format, reviews the auto-generated multi-tweet thread and the assembled Reel preview, edits one tweet inline, and approves.
  - **Climax:** Thursday, Marcus sees his Reel live on Instagram and his thread on X, both published automatically on the schedule he approved Monday, both in his voice.
  - **Resolution:** He publishes richer content in the same time it used to take to post a caption.

- **UJ-2. Jenna posts a LinkedIn carousel for an agency client.**
  - **Persona and context:** Jenna runs a small agency; Client A is a B2B consultancy whose audience lives on LinkedIn carousels.
  - **Path:** She switches to Client A, opens the Campaign, selects **Document (carousel)** as the LinkedIn format, reviews the generated multi-slide PDF rendered from the post content, approves, and publishes to Client A's company page.
  - **Climax:** The carousel appears on Client A's LinkedIn page, on-brand and on-format, indistinguishable from a hand-made one.
  - **Edge case:** If the company page lacks Community Management API Standard approval, Jenna sees a clear pre-publish message explaining the org page cannot publish yet and offering personal-profile publishing as a fallback.

- **UJ-3. Sarah runs a poll to boost engagement.**
  - **Persona and context:** Sarah, a SaaS founder, wants more interaction on X.
  - **Path:** In her Campaign she selects **Poll** for X, edits the question and the options the system drafted, sets the duration, approves.
  - **Climax:** The poll is live on X with no media pipeline involved, published seconds after approval.

## 3. Glossary

- **Post Format** — the shape a Campaign takes on a given Platform Connection at publish time: Feed, Reel, Story, Carousel, Multi-image, Poll, Thread, Video, or Document. One Campaign can map to a different Post Format per platform.
- **Media Item** — a single image or video asset attached to a Campaign, with ordering. Replaces the current single `image_url` with an ordered set.
- **Reel** — a short vertical video published to Instagram or Facebook via the platform's Reels endpoint. On Facebook, all API-published video is treated as a Reel by the platform.
- **Story** — an ephemeral image or video post to Instagram or Facebook via the platform's Stories endpoint.
- **Carousel** — a multi-asset swipeable post. On Instagram, a multi-image (or mixed) carousel. On LinkedIn, delivered as a **Document** (PDF), because organic carousel is not available via API.
- **Thread** — a chain of connected X posts published in sequence as replies to the first.
- **Poll** — an X or LinkedIn post carrying a question and selectable options, no media.
- **Document** — a PDF uploaded to LinkedIn, rendered from Campaign content, used to deliver a carousel-style post.
- **Video Asset** — a complete video file the user uploads (audio already included), stored by PersonnaPress and hosted at a URL the platform APIs can fetch. PersonnaPress does not assemble, render, or mix video or audio in v1.
- **Access Tier** — a platform's app-level API access level (for example X paid tier, LinkedIn Community Management Standard tier) that gates certain capabilities independent of OAuth scopes.
- (Reused from master PRD, unchanged: **Campaign**, **Client**, **Platform Connection**, **Approval Gate**, **Roadmap**, **Brand Voice Profile**.)

## 4. Features

### 4.1 Post Format and Media Model (foundation)

**Description:** Today a Campaign holds one text field per platform and a single shared `image_url`. Every rich format needs a way to say "this Campaign is a Reel on Instagram and a Thread on X," to carry more than one Media Item, and to reference a Video Asset. This feature adds that model. It is the shared gate: nothing else in this PRD can ship without it. Per project rule, the schema change is delivered via an Alembic migration generated with the CLI, never a hand-written revision ID.

**Functional Requirements:**

#### FR-1: Per-platform Post Format selection

A user can choose a Post Format per platform for a Campaign during editing and approval. Realizes UJ-1, UJ-2, UJ-3.

**Consequences (testable):**
- The composer offers only Post Formats valid for the target platform (for example Poll and Thread appear for X, not for Instagram).
- A Campaign stores an independent Post Format per Platform Connection.
- Default Post Format for every platform is Feed, preserving current behavior for existing Campaigns.

#### FR-2: Multiple ordered Media Items per Campaign

The content model supports an ordered set of Media Items (images and/or videos) in place of the single `image_url`.

**Consequences (testable):**
- Existing Campaigns with one `image_url` migrate to a single-item Media Item set with no data loss.
- Media Item order is preserved through edit, approval, scheduling, and publish.

#### FR-3: Video Asset reference

A Campaign can reference a user-uploaded Video Asset (URL plus metadata: duration, aspect ratio, dimensions).

**Consequences (testable):**
- A Video Asset URL is publicly fetchable by platform APIs at publish time.
- Video metadata is validated against per-format constraints at upload/approval (see FR-5, FR-15).

### 4.2 Format-Aware Composer and Validation

**Description:** Each format has hard platform rules: X threads chain, X polls need 2 to 4 options, Instagram carousels take 2 to 10 items, Reels want 9:16 and a duration window, character limits differ per platform. The composer must draft the right structure and block invalid content before it reaches a platform API, where failures are opaque and costly.

**Functional Requirements:**

#### FR-4: Format-appropriate content generation

When a Post Format is selected, the system drafts content in that format's structure (for example a multi-tweet thread, poll question plus options, per-slide carousel copy) in the Client's voice.

**Consequences (testable):**
- Selecting Thread for X produces an ordered set of posts, each within the per-post character limit.
- Selecting Poll produces a question plus 2 to 4 options.
- Auto-drafted format structure (thread, poll options, per-slide carousel copy) requires no structural edits in at least 70% of reviews. `[ASSUMPTION: 70% acceptance bar; confirm.]` Ties to counter-metric SM-C2.

#### FR-5: Pre-publish format validation

The system validates format constraints before publish and surfaces clear, non-technical errors.

**Consequences (testable):**
- Publish is blocked with a specific message when a constraint is violated (item count, aspect ratio, duration, option count, character limit).
- Error messages contain no em-dashes and no raw API error codes.

### 4.3 Zero-Media Formats: X Polls and Threads

**Description:** Polls and threads need no media pipeline, no new OAuth scope, and no Access Tier change beyond current X posting. They are the fastest wins and validate the Post Format model end to end.

**Functional Requirements:**

#### FR-6: Publish X Poll

A user can publish an approved Campaign as an X Poll. Realizes UJ-3.

**Consequences (testable):**
- The published post carries the question and options and the configured duration.
- The X post ID and permalink are captured for analytics, consistent with current X publishing.

#### FR-7: Publish X Thread

A user can publish an approved Campaign as an X Thread. Realizes UJ-1.

**Consequences (testable):**
- Posts publish in order, each replying to the previous.
- If a mid-thread post fails, the failure is reported and partial-publish state is recorded (see Cross-Cutting NFRs).

### 4.4 Multi-Image and Document Formats

**Description:** These reuse the existing image pipeline (Instagram container flow, LinkedIn image upload, X chunked media upload). LinkedIn "carousel" is delivered as a Document (PDF) because organic carousel is not available via API.

**Functional Requirements:**

#### FR-8: Publish Instagram Carousel

A user can publish a multi-image Instagram Carousel. Realizes UJ-2 (parallel to LinkedIn).

**Consequences (testable):**
- 2 to 10 Media Items publish as a single carousel post.

#### FR-9: Publish X Multi-image

A user can publish up to 4 images on a single X post.

#### FR-10: Publish LinkedIn Multi-image

A user can publish 2 to 20 images `[ASSUMPTION: LinkedIn multi-image supported range; confirm current API max]` on a LinkedIn post (personal or organization).

#### FR-11: Publish LinkedIn Document (carousel)

A user can publish a PDF-based Document post to LinkedIn, rendered from Campaign content. Realizes UJ-2.

**Consequences (testable):**
- A generated PDF uploads and publishes as a Document post.
- Applies to both personal profile and organization page, subject to Access Tier (see Dependencies).

#### FR-12: Publish LinkedIn Poll

A user can publish a non-sponsored LinkedIn Poll.

### 4.5 Image Stories

**Description:** Instagram and Facebook image Stories reuse the image pipeline with a Stories destination. Video Stories are deferred to the video feature (4.7).

**Functional Requirements:**

#### FR-13: Publish Instagram Image Story

A user can publish a single-image Instagram Story.

#### FR-14: Publish Facebook Image Story

A user can publish a single-image Facebook Story to a Page.

### 4.6 Video Upload and Validation (shared)

**Description:** Video formats are unlocked by letting the user upload a complete video that already contains its audio. PersonnaPress validates the upload against per-platform constraints, stores it, and hands the hosted URL to the platform APIs. There is no server-side assembly, rendering, or audio mixing in v1; the user is responsible for the video's content and for its audio being cleared. This removes the largest unknown from the original plan (no render pipeline, no vendor).

**Functional Requirements:**

#### FR-15: Accept, validate, and host a user-uploaded Video Asset

A user can upload a complete video file; the system validates it against per-format constraints, stores it, and hosts it at a URL platform APIs can fetch.

**Consequences (testable):**
- Upload is accepted only when it meets the target format's constraints (for Reels: 9:16, duration within the platform window, supported codec, size limit); otherwise it is rejected with a clear message at upload/approval.
- The hosted URL is reachable by Meta, X, and LinkedIn ingestion at publish time.
- No server-side transcoding, rendering, or audio mixing is performed.

#### FR-16: Cleared audio selection — REMOVED

Removed 2026-09-20. v1 users upload a video that already contains its audio, so there is no in-product audio selection. The user is responsible for their audio being cleared. ID retained (not reused) to keep FR-17 onward stable.

### 4.7 Video Formats

**Description:** Given a validated uploaded Video Asset (FR-15), these are thin adapters onto each platform's video endpoint. Facebook treats all API video as a Reel.

**Functional Requirements:**

#### FR-17: Publish Instagram Reel

A user can publish a Reel to Instagram. Realizes UJ-1.

#### FR-18: Publish Instagram Video Story

A user can publish a video Instagram Story.

#### FR-19: Publish Facebook Reel

A user can publish a Reel to a Facebook Page. (All API-published Facebook video is a Reel.)

#### FR-20: Publish Facebook Video Story

A user can publish a video Facebook Story.

#### FR-21: Publish X Video

A user can publish a video on X. (X paid API tier confirmed available, 2026-09-19, so this is firmly in scope.)

#### FR-22: Publish LinkedIn Native Video

A user can publish native video to LinkedIn (personal or organization).

#### FR-23: Publish Threads Video and Carousel

A user can publish video and carousel posts to Threads.

## 5. Non-Goals (Explicit)

- Not attaching platform trending/library music via API (technically impossible; see section 8).
- Not building text-to-video or original-footage generation in v1.
- Not pursuing LinkedIn sponsored/native carousel or the Advertising/Marketing API.
- Not adding new engagement features (comment management, DM, reply automation).
- Not changing the Approval Gate: nothing auto-publishes.
- Not changing which platforms are connected; this expands formats on existing connections only.

## 6. MVP Scope

### 6.1 In Scope

Phased, following the effort structure the investigation surfaced:

- **Phase 1 (foundation plus zero-media wins):** FR-1 through FR-7. Post Format model, format-aware composer, X Polls and X Threads. No media pipeline, no new scopes, no Access Tier change.
- **Phase 2 (reuse image pipeline):** FR-8 through FR-14. Instagram Carousel, X multi-image, LinkedIn multi-image, LinkedIn Document, LinkedIn Poll, Instagram and Facebook image Stories.
- **Phase 3 (video upload plus video formats):** FR-15 through FR-23. Video upload and validation (user-provided video, audio already included), then Reels, video Stories, X video, LinkedIn video, Threads video and carousel. (X paid API tier confirmed, so FR-21 X video is in scope.) No render pipeline or vendor: the earlier video-assembly plan is dropped.

### 6.2 Out of Scope for MVP

- All server-side video creation and assembly (image-to-video, text-to-video, audio mixing) deferred; v1 users upload finished video. `[NOTE FOR PM: emotionally load-bearing if positioning leans on "AI video"; flag for revisit.]`
- LinkedIn sponsored carousel and any Marketing API work.
- Trending-music attachment (permanently out; not a timeline question).
- Instagram Creator accounts for publishing (API supports Business accounts only).

### 6.3 Phase-Gate Entry Criteria

Each phase has explicit entry criteria; do not start a phase until its gates are confirmed.

- **Phase 1:** none beyond current X posting access.
- **Phase 2:** Instagram Business accounts confirmed for target Clients (done). LinkedIn organization-page formats proceed on the current Development tier (accepting its volume limit); Standard tier is being requested in parallel and is not a blocker for building or shipping.
- **Phase 3:** X paid API tier confirmed (done); video hosting confirmed to store/serve user-uploaded video at required sizes; per-platform video constraints (duration, aspect ratio, codec, size) enumerated for the validator. OQ-1 (video assembly build-vs-buy) no longer applies (video is user-uploaded).

## 7. Success Metrics

**Primary**
- **SM-1**: Rich-format adoption. Percentage of published social Campaigns using a non-Feed Post Format, target 30% within 60 days of Phase 2. `[ASSUMPTION: target figure; confirm.]` Validates FR-1, FR-6 through FR-14.
- **SM-2**: Video-format publish success rate. Percentage of Reel/video publishes that complete without error, target 95%+. Validates FR-15, FR-17 through FR-23.

**Secondary**
- **SM-3**: Time-to-publish a rich post stays within the same session as a Feed post (no added abandonment at the composer). Validates FR-4, FR-5.

**Counter-metrics (do not optimize)**
- **SM-C1**: Overall publish success rate must not drop as formats expand. Do not chase format variety at the cost of reliability. Counterbalances SM-1.
- **SM-C2**: Approval-to-publish edit rate must not spike, which would signal the composer is drafting bad format structure. Counterbalances SM-1.

## 8. Constraints and Guardrails

### 8.1 Music and Licensing

Platform trending/library music cannot be attached through any platform publishing API; this is a licensing wall, not a technical gap. Because v1 users upload a finished video with audio already embedded, audio licensing is the user's responsibility, not a product feature. Copyright detection can silently mute API-published video that carries unlicensed audio, so the upload UI should warn users to use cleared audio. Guardrail: the product must never offer or imply trending-music selection or any in-product audio library.

### 8.2 Cost and Access Tiers

Certain capabilities are gated by app-level Access Tier, independent of OAuth scopes:
- **X video** requires a paid X API tier. Confirmed available (2026-09-19), so X video is in scope.
- **LinkedIn organization-page publishing** currently runs on the Development tier, which limits volume. We proceed on Development tier and do not block build or use; Standard tier approval is being requested in parallel and will lift the volume ceiling when granted.

### 8.3 Permissions

No new OAuth scopes are required for any format in this PRD. Platforms scope by capability, not by format, and PersonnaPress already holds the necessary scopes. Because scopes do not change, already-connected users do not need to reconnect or re-consent. (Full current-scope inventory in `addendum.md`.)

### 8.4 Cost Model (video unit economics)

**Resolved 2026-09-20.** Because v1 video is user-uploaded (no rendering, no vendor fee), the only cost is storage and egress, which is minor. **Decision:** video Campaigns are priced like any other Campaign, with no special credit cost or plan gate. The earlier "video costs more credits / needs a higher plan" decision is dropped. Storage/egress is monitored operationally, not billed per video.

## 9. Integration and Dependencies

- **X API paid tier** confirmed active (2026-09-19). FR-21 X video is in scope.
- **LinkedIn Community Management API tier:** currently Development tier (volume-limited); Standard tier requested in parallel. Not a blocker; org-page formats (FR-10, FR-11, FR-12, FR-22 on organizations) build and ship on Development tier and gain full volume when Standard is granted.
- **Instagram Business account** (not Creator) required for all Instagram publishing formats. Confirmed target Clients use Business accounts.
- **Video hosting** for FR-15: a publicly fetchable URL store for user-uploaded Video Assets. `[ASSUMPTION: reuses existing asset/image hosting infrastructure; confirm it can accept uploads and serve video at required sizes.]`
- **Video upload limits:** max upload size and accepted container/codecs must be set for the uploader and validator.
- **Meta scope-name deprecation (separate tech-debt):** Meta renamed `instagram_basic` / `instagram_content_publish` to `instagram_business_basic` / `instagram_business_content_publish` in early 2025; the Meta OAuth `config_id` may still reference the old names. This is independent of rich media but should be verified so publishing does not break on a future Meta enforcement date. Tracked as Open Question OQ-4.

## 10. Cross-Cutting NFRs

- **Publish reliability:** multi-step publishes (containers, chunked uploads, threads) must record partial-success state and support retry, consistent with the existing publishing retry model. A failed step must never leave a Campaign in an ambiguous state.
- **Status polling:** container/processing status (Instagram media, video processing) is polled with bounded timeouts and clear timeout handling, following existing patterns.
- **Observability:** each format's publish path emits enough logging to diagnose failures without exposing tokens.
- **Frontend data flow:** per project rule, server components perform session/auth only; all publish-status and composer data fetching runs client-side via TanStack Query to avoid Turbopack RSC re-render loops.
- **Copy:** all user-facing strings avoid em-dashes and double-dashes per project constraint.

## 11. Open Questions

1. OQ-1 (CLOSED): No longer applies. Video is user-uploaded (audio included), so there is no video-assembly build-vs-buy decision in v1.
2. OQ-2 (CLOSED, see 8.4): Decided 2026-09-20. Video Campaigns are priced like any other Campaign; no special credit cost or plan gate. Storage/egress monitored operationally.
3. OQ-3 (OPEN, minor): Confirm the LinkedIn multi-image max via the current API (FR-10).
4. OQ-4 (OPEN): Does the Meta OAuth `config_id` still reference deprecated scope names (section 9)? Verification task, separate tech-debt.
5. OQ-5 (CLOSED): No longer applies. No in-product audio source; users bring audio in their uploaded video.
6. OQ-6 (OPEN): Are there per-platform daily publish-rate limits (for example Instagram's 100-post/24h window across all formats) the scheduler must respect?
7. OQ-7 (OPEN): What are the per-platform video upload constraints (duration, aspect ratio, codec, max size) the validator (FR-15) must enforce?

## 12. Assumptions Index

*Validation status as of 2026-09-19 (confirmed by Boris):*

*Tagged assumptions:*
- A1. All server-side video creation/assembly (image-to-video, text-to-video, audio mixing) is out of scope for v1; users upload finished video with audio included. CONFIRMED (Boris 2026-09-20).
- A2. LinkedIn multi-image supported range. OPEN (minor fact-check, see OQ-3).
- A3. 30% rich-format adoption target. CONFIRMED as an acceptable placeholder; adjust later.
- A4. User-uploaded Video Assets can reuse existing asset hosting (accept upload + serve at required sizes). CONFIRMED in principle; keep a light technical check during Phase 3 build.
- A5. FR IDs are local to this document and may be rebased when folded into epics. CONFIRMED.
- A6. 70% no-structural-edit acceptance bar for auto-drafted format structure. CONFIRMED as an acceptable placeholder target.

*Implicit assumptions (surfaced by Assumption Audit, now validated):*
- IMP-1. No new OAuth scopes are needed for any format. CONFIRMED. Already-connected users do not need to reconnect.
- IMP-2. X paid API tier for FR-21 X video. CONFIRMED available; X video is in scope.
- IMP-3. LinkedIn tier. CONFIRMED currently Development tier (volume-limited); proceed without blocking, Standard tier requested in parallel.
- IMP-4. Instagram accounts are Business, not Creator. CONFIRMED.
- IMP-5. Composer/approval UI can be extended to per-platform Post Format selection. CONFIRMED.
- IMP-6. Voice generation can draft acceptable format-specific structure. CONFIRMED (Boris confident); FR-4 acceptance bar and SM-C2 guard it.
