# Rubric Review — Architecture Spine: Rich-Media Publishing

- **Reviewer role:** Rubric walker (good-spine checklist)
- **Spine reviewed:** `_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md`
- **Source PRD:** `_bmad-output/planning-artifacts/prds/prd-rich-media-publishing-2026-09-19/prd.md`
- **Master architecture:** `_bmad-output/planning-artifacts/architecture.md`
- **Date:** 2026-09-20

---

## Verdict

**PASS WITH FINDINGS.**

The spine is well-constructed. It nails the true divergence points a feature-to-epics split faces (content model, ownership of published state, resume semantics, dispatch shape, scheduling authority), each AD carries an enforceable Rule that prevents a stated divergence, and it ratifies the brownfield master architecture cleanly rather than fighting it. FR coverage is complete. The findings below are real but bounded: one whole dimension (operational/observability envelope for video) is effectively silent, one Deferred item is a genuine convergence risk, and a couple of Rules lean on facts marked "verify later" that gate the enum/validator they constrain.

---

## Checklist walk

### 1. Fixes the real divergence points for the level below (feature -> epics); misses none

**PASS.** The spine identifies where two epics/stories, built independently, would otherwise make incompatible choices, and pins each:

- **Content storage shape** (AD-1): the single biggest divergence — would every format-epic invent its own column/JSON shape? Fixed to two child tables with per-format `content` JSONB.
- **Media ownership/ordering** (AD-2): pool-vs-per-post and global-vs-per-post ordering are exactly the kind of thing carousel and multi-image epics would each answer differently. Fixed.
- **Published-state ownership** (AD-3): old `PublishedPost` vs new `campaign_posts` — a classic two-owners split. Fixed, with analytics repoint in the same migration.
- **Resume semantics** (AD-4): where does mid-publish progress live? Fixed to `campaign_posts.meta`, no steps table.
- **Dispatch shape** (AD-6): "add a format = add + register a thin fn, never edit the dispatcher" — the precise rule that keeps N format-epics from each growing the orchestrator differently.
- **Scheduling authority** (AD-10): our clock vs platform-native — fixed to APScheduler only.
- **Campaign-status derivation** (AD-5): prevents each publish path inventing its own campaign-level rollup.

The divergence points that matter for splitting this feature into format-epics are covered. No obvious miss at the structural layer. (See finding F1 for the one dimension that is under-decided.)

### 2. Every AD's Rule is enforceable and actually prevents its stated divergence

**MOSTLY PASS.** AD-1 through AD-6, AD-10, AD-12 have Rules that are concrete, checkable, and map 1:1 to the divergence they name. A code reviewer can mechanically verify "no steps table" (AD-4), "decryption only in publishing.py" (inherited + AD-6), "media_refs ordered per post" (AD-2).

Weaker spots:

- **AD-9 ("validated at upload/approval, not at fire time")** is enforceable only if the validator's constraint set exists. But the actual per-platform constraints (duration, aspect, codec, size) are **Deferred as OQ-7/OQ-3/OQ-6** pre-phase verifications. The Rule is directionally enforceable ("validate early") but its substance — *what* is validated — is not yet pinned. This is acceptable for a spine (the *where/when* is the invariant, the *values* are phase-time facts) but it should be explicit that AD-9's Rule cannot be fully enforced until OQ-7 lands. See F3.
- **AD-11 ("single durable processing-aware job")** is enforceable and good, but note it partially restates the inherited "jobs record before every BackgroundTask" invariant plus AD-4 resume. It is not wrong, just lower marginal content.

### 3. Nothing under Deferred could let two units diverge

**FINDING (F2).** Most Deferred items are safely non-divergent (video pricing resolved to "no architectural impact"; server-side video generation explicitly slots behind `services/media.py` without touching the spine — good, that is how a Deferred item should be fenced). **But two Deferred/verify items can cause divergence if left unpinned:**

- **OQ-7 (per-platform video upload constraints) and OQ-3 (LinkedIn multi-image max)** feed directly into the `post_format` validator (AD-9) and the `content`-shape / item-count rules. If Phase 3 (video) and Phase 2 (multi-image) epics are built before these facts are pinned, two epics can encode different constraint tables (e.g., one validator rejects 4K, another accepts it; LinkedIn epic caps at 9 images, another at 20). The spine does say "AD-10 owns enforcement once known" for rate limits, but does **not** name a single owner/location for the video-constraint and multi-image-max tables. Recommend: name one location (e.g., a constants module or a `services/media.py` constraint map) as the sole home for these tables, so the value being unknown does not become the value being *forked*.
- **OQ-6 (daily publish-rate limits)** is assigned to AD-10 — good, that one is fenced.

So Deferred is *mostly* safe, but the constraint-table ownership gap is a genuine (medium) divergence risk.

### 4. Named tech is plausibly verified-current

**PASS WITH CAVEAT.** The Stack table names Meta Graph API v25.0, Threads API v1.0, X API v2, LinkedIn 202602/202608. These are plausible for a 2026-09 artifact, and the spine correctly appends the discipline note: *"Verify each platform API version is still current at the start of the phase that uses it."* That is the right posture for a spine (versions are phase-time facts, not invariants). The knowledge cutoff prevents me from confirming each version live; the self-verify instruction is the correct mitigation and I do not treat this as a finding. Minor: LinkedIn version strings (`202602` posts / `202608` metrics) are dated *ahead* of the artifact's own creation month pattern — worth a sanity check during the LinkedIn phase, but the note already covers it.

### 5. Ratifies rather than contradicts the brownfield codebase / master architecture

**PASS.** This is a strength. The Inherited Invariants table explicitly enumerates read-only constraints from the master (layered boundaries, `publishing.py` as sole decrypt point + staggered outbound calls, jobs-record-before-BackgroundTask, SQLModel+Alembic CLI-only, snake_case-through, RSC-loop mitigation, Supabase Storage + next/image, atomic campaign transitions) and binds each to the ADs that touch it. The new ADs extend the inherited state machine (`partially_published`) rather than replacing it — and note the master architecture itself flagged `partially_published` as a post-v1 enhancement (master §"Areas for Future Enhancement"), so AD-5 is a *sanctioned* evolution, not a contradiction. The source-tree additions live inside the existing `integrations/ services/ workers/ db/repositories/ models/` skeleton. No structural fight with the master.

### 6. Covers the source PRD's capabilities (FR-1..FR-23, minus removed FR-16)

**PASS.** Traced each FR:

- FR-1,2,3 (format selection, ordered media, video ref) -> AD-1/AD-2/AD-3, Capability map row 1. ✓
- FR-4,5 (format-aware generation, pre-publish validation) -> composer + `generation.py`, AD-1 + inherited RSC. ✓
- FR-6,7 (X poll, X thread) -> `twitter.py` steps + dispatch, AD-4/AD-6. ✓
- FR-8..12 (IG carousel, X multi-image, LI multi-image, LI document, LI poll) -> meta/twitter/linkedin steps, AD-2/AD-6. ✓
- FR-13,14 (IG/FB image stories) -> `meta.py` steps, AD-6. ✓
- FR-15 (video upload/validate/host) -> `services/media.py` + Supabase Storage, AD-7/8/9/12. ✓
- FR-16 REMOVED — correctly absent; AD-8 explicitly ratifies "no audio handling," consistent with the removal. ✓
- FR-17..23 (IG Reel, IG video story, FB Reel, FB video story, X video, LI native video, Threads video+carousel) -> integration video steps + dispatch, AD-4/6/11. ✓

The Capability -> Architecture Map is a clean coverage matrix. FR-23 (Threads video **and carousel**) is folded under "Video formats (FR-17..23)"; Threads carousel is not strictly video, but it is covered by the same dispatch/AD-2 media model, so it is not orphaned. No FR is left without a home. ✓

### 7. No new AD weakens or contradicts an inherited invariant

**PASS.** Checked each AD against the inherited set:

- AD-6 keeps decryption in `publishing.py` (inherited) and keeps integrations thin — *reinforces* the boundary.
- AD-4/AD-11 keep the jobs-record-before-async invariant — reinforces.
- AD-1/AD-3 migrations are CLI-only per the inherited Alembic rule (explicitly restated).
- AD-5 *extends* the atomic state machine; derived campaign status does not break atomicity of the per-platform transitions it derives from.
- AD-10 (APScheduler only) matches the inherited single-scheduler assumption.

No AD loosens credential handling, job durability, or naming. One thing to watch (not a contradiction): AD-4 stamps progress onto `campaign_posts.meta` incrementally during a multi-step publish — the inherited "transitions must be atomic" applies to *status*, and AD-4's incremental `meta` writes are progress, not status, so there is no conflict, but the epics should keep status flips atomic while `meta` accretes. Worth a one-line note in the spine to preempt an epic conflating them. (Low.)

### 8. Every dimension the feature altitude owns is decided, deferred, or an open question — a silent whole dimension is a finding (esp. operational/deployment/observability envelope)

**FINDING (F1 — the headline gap).** Data model, publish orchestration, resume, scheduling, storage location, retention, and status derivation are all decided or explicitly deferred. **But the operational/observability envelope specific to this feature is largely silent at the spine level:**

- **Video processing wait & timeout envelope.** AD-11 says the job "polls platform-side processing to completion," and the PRD NFR says "polled with bounded timeouts and clear timeout handling." The spine does **not** pin the timeout bound, the poll interval/backoff, or what terminal state a processing-timeout produces (does it become `failed`? `partially_published`? retryable?). This is exactly the kind of dimension two epics (IG Reel vs LI video) will answer differently — it belongs in an AD or an explicit open question, not silence.
- **Storage/egress operational monitoring.** The PRD (§8.4) and the spine's Deferred both say storage/egress is "monitored operationally, not billed." *Monitored how / where / with what threshold* is named nowhere. It is fine to defer the numbers, but the dimension ("who owns video storage-cost observability") is not even acknowledged as an open question in the spine.
- **Observability of the new publish paths.** The PRD NFR requires "each format's publish path emits enough logging to diagnose failures without exposing tokens." The spine inherits Sentry + structured logging from the master but does **not** state any per-format/per-step logging or metric convention (e.g., a required log line per dispatch step, a metric per platform publish outcome). For a feature whose whole point is N new multi-step publish paths, the observability convention is a dimension the feature altitude owns and should decide (even as a one-line Consistency Convention).

Deployment is legitimately unchanged (same Droplet, same migration path) and does not need a new AD — that silence is fine. But the **video-processing timeout/backoff/terminal-state** sub-dimension and the **per-step observability convention** are owned here and left unspoken. That is the finding this checkpoint is designed to catch.

---

## Findings (ranked)

| ID | Severity | Finding |
| --- | --- | --- |
| F1 | **[high]** | Operational/observability envelope for the video path is silent: no timeout bound, poll/backoff cadence, or terminal state for a platform-processing timeout (AD-11); no per-format/per-step logging or metric convention despite N new multi-step publish paths. A whole owned sub-dimension left undecided — epics will diverge on it. |
| F2 | **[medium]** | Deferred constraint tables lack a single owner. OQ-7 (video constraints) and OQ-3 (LinkedIn multi-image max) feed AD-9's validator but no one location is named as their sole home, so Phase 2/3 epics can encode divergent constraint tables. Name one constraint-map location (e.g., in `services/media.py`) even before the values are known. |
| F3 | **[medium]** | AD-9's Rule is only half-enforceable until OQ-7 lands: "validate at upload/approval" is pinned but *what* is validated is deferred. Spine should state that AD-9 enforcement is incomplete until the constraint table exists, so an epic does not ship a hollow validator and call AD-9 satisfied. |
| F4 | **[low]** | AD-4 writes incremental progress to `campaign_posts.meta` while the inherited invariant demands atomic *status* transitions. No contradiction, but add a one-line note distinguishing accreting `meta` progress from atomic status flips so an epic does not conflate them. |
| F5 | **[low]** | LinkedIn API version strings (202602 / 202608) sit ahead of the artifact's own dating; the self-verify note covers it, but flag for explicit check at the LinkedIn phase. |

---

## Bottom line

A strong, disciplined spine that does the core job: it fixes the real feature-to-epics divergence points, ratifies the brownfield master cleanly, extends (never contradicts) inherited invariants, and covers every live FR. It falls short of a clean PASS only on the observability/operational envelope for the video path (F1) and on ownership of the still-deferred constraint tables (F2/F3). Resolve F1 with one AD (or one Consistency-Convention row) pinning the video-processing timeout/backoff/terminal-state and a per-step logging convention, and F2/F3 by naming a single home for the constraint tables — then this is a clean PASS.
