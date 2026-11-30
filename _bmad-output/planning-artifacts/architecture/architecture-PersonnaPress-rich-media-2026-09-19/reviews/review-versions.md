# Version / Reality-Check Review — Rich-Media Publishing Architecture Spine

**Reviewed artifact:** `ARCHITECTURE-SPINE.md` (Rich-Media Publishing, created 2026-09-19, updated 2026-09-20)
**Reviewer role:** Version/reality-check reviewer for the architecture spine
**Review date:** 2026-09-20 (research current as of September 2026)
**Scope:** Every committed decision in the spine that names a technology or API version — verify it was web-researched / reality-checked rather than asserted from training data, and flag drift, invention, or staleness.

---

## Verdict

The stack table is **mostly reality-aligned but partially stale**. Three of four API version pins are valid and current-enough; **one (Meta Graph API v25.0) is one major version behind the current release (v26.0)** and should be re-pinned or explicitly justified. The format-support claims implied by the spine (Reels, Stories, carousels, polls, threads, video chunked upload, LinkedIn document/multi-image/poll/video) are all supported by the named APIs today. The spine already carries a blanket "verify each platform API version is still current at the start of the phase that uses it" mitigation, plus targeted pre-phase verifications (OQ-3/OQ-4/OQ-6), which is acceptable and materially lowers the risk of any single stale pin. Net: no invented/hallucinated versions found; the main actionable item is the Meta v25 → v26 drift.

---

## What the spine commits (Stack table, lines 130–137)

| Name | Pinned version | Also referenced in body |
| --- | --- | --- |
| Meta Graph API | v25.0 | Instagram Reels/Stories/carousel steps (`meta.py`), FB reach metrics |
| Threads API | v1.0 | thread items (`threads` integration) |
| X API | v2 | poll, thread items, video chunks (`twitter.py`) |
| LinkedIn API | 202602 (posts) / 202608 (metrics) | multi-image, document, poll, video (`linkedin.py`) |

The table carries the note (line 137): _"Verify each platform API version is still current at the start of the phase that uses it. No video render vendor: video is user-uploaded per AD-7."_ — this is the acceptable-mitigation language the review brief calls out.

---

## Findings

### F1 — Meta Graph API v25.0 is one major version stale [HIGH]

- **Claim in spine:** Meta Graph API `v25.0`.
- **Reality (Sept 2026):** v25.0 was a real release (Feb 18, 2026), so this is **not invented** — but it is **no longer the current version**. **Graph API v26.0 shipped July 29, 2026** and is the current latest. Meta's rolling-window policy means **breaking changes from v26.0 apply to every version as of Oct 27, 2026**, and Meta typically sunsets versions ~2 years after release, so v25.0 is not dead — but pinning a superseded version at the start of a new build is avoidable drift.
- **Why it matters here:** The Instagram publish steps (Reels/Stories/carousel in `meta.py`) and FB metrics ride this exact version pin. Note also that Meta began **retiring Post/Page reach metrics in June 2026, replacing them with Media Views / Media Viewers** — a metrics change that directly touches `meta_metrics.py` (repointed in AD-3). A v25 pin risks building against about-to-change metric surfaces.
- **Recommendation:** Re-pin to **v26.0** (or explicitly state "start on the then-current version; v25.0 is the floor"). Add a note to the pre-phase verification that Meta reach-metric retirement (Media Views/Viewers) must be reconciled with the AD-3 analytics repoint. This is HIGH not CRITICAL because the spine's "verify at phase start" note and the ~2-year sunset window mean v25 will still function during the build; the risk is wasted rework, not a hard blocker.

### F2 — Threads API "v1.0" version label is imprecise / not how the platform versions [MEDIUM]

- **Claim in spine:** Threads API `v1.0`.
- **Reality (Sept 2026):** The Threads API is real, public (opened broadly June 2024), free, and expanded through 2025–2026 (insights, replies, deletion, location tagging). However, **it is built on Meta's Graph API infrastructure and is versioned through the Graph API version string** (v25/v26), not a standalone "v1.0." Public sources describing Threads in 2026 reference it by capability and by the underlying Graph API version, **not** by a "v1.0" tag. The "v1.0" label reads like an assertion rather than a confirmed platform version string.
- **Why it matters here:** If the team codes to a literal `v1.0` path segment it may not exist; the real call surface is the Graph-versioned Threads endpoints, which inherits the same v25→v26 drift as F1.
- **Recommendation:** Replace "Threads API v1.0" with "Threads API (on Graph API v26.0)" or confirm the exact version token against live docs at phase start. Low-to-medium blast radius because Threads is only "thread items" in scope, but the label should be corrected so nobody builds to a non-existent version path.

### F3 — X API v2 pin is correct and current for posting/media/polls/threads [LOW — confirms, no change]

- **Claim in spine:** X API `v2`.
- **Reality (Sept 2026):** **Confirmed current.** v2 is the live surface for posting (`POST /2/posts`), **v2 media upload** (`POST /2/media/upload`, INIT/APPEND/FINALIZE chunked, ≤5 MB segments, poll-for-processing on video/GIF — matches the spine's "video chunks" and AD-4 chunked-upload design), **polls** (poll params on the create-post endpoint), and **threads** (reply-chaining). v1.1 media upload was deprecated (target Mar 31, 2025), so v2 is the correct and only forward path. Limits noted for the build: up to 4 images / 1 video / 1 GIF per post; `media.write` + `tweet.write` scopes; OAuth 2.0 PKCE (or legacy OAuth 1.0a for media).
- **Recommendation:** No change. This pin looks reality-checked. Only ongoing risk is X's shifting paid-tier / credit pricing (already tracked as a PRD dependency, line 191), which is an access gate, not an architecture issue.

### F4 — LinkedIn version dates 202602 / 202608 are valid tokens and plausibly current [LOW–MEDIUM]

- **Claim in spine:** LinkedIn API `202602` (posts) / `202608` (metrics).
- **Reality (Sept 2026):**
  - The **YYYYMM format is correct** (LinkedIn versions monthly; `LinkedIn-Version` header required). Both tokens are well-formed, not invented.
  - **202608 (Aug 2026) is confirmed to exist** — LinkedIn's own Microsoft Learn docs render at `view=li-lms-2026-08`, and 202607 features are documented, so the August 2026 version is live. Good pin for metrics.
  - **202602 (Feb 2026) is a valid past version and, for the Marketing/Community-Management (LMS) family, still within the minimum 1-year support window** (LMS supports each version ≥12 months; a Feb-2026 version sunsets no earlier than ~Feb 2027). So it will function during the build.
  - **Minor concern:** the spine splits **posts on 202602 but metrics on 202608** — a **6-month version skew between two calls to the same platform.** That's legal (independent per-call headers) but unusual; pinning posts to an older version than metrics invites subtle behavioral mismatches and means the posts pin is closer to its sunset. Community-Management / Posts APIs and the versioned metrics endpoints are real and support the in-scope formats (see F5).
- **Recommendation:** Consider aligning both LinkedIn calls to a single recent version (e.g. the current 202608, or whatever is current at phase start) unless there's a documented reason posts must stay on 202602. Confirm at phase start that 202602 still resolves and hasn't been sunset. MEDIUM only for the skew smell; the tokens themselves are valid.

### F5 — Format-support claims are backed by the named APIs [LOW — confirms]

The spine implies each platform supports the formats routed to it (`post_format` enum: `feed,reel,story,carousel,poll,thread,video,document`). Reality check:

- **Instagram (Meta):** single image/video, **Reels**, **Stories**, and **carousel** (create child containers `is_carousel_item=true` → parent `media_type=CAROUSEL`, up to 10–20 items; two-step container-then-publish) — **all confirmed** and directly match AD-4's "container-then-publish" resumable design. Reels 9:16 / 5–90s / H.264|HEVC; Stories 1080×1920. This validates the AD-9 per-platform video constraint-validation rule.
- **X:** polls, threads, up-to-4 images, single video via chunked v2 upload — **confirmed** (F3).
- **LinkedIn:** multi-image, **document** posts, **polls**, and **video** are supported by the Community Management / versioned Posts APIs; organic post metrics (reactions, comments, impressions, clicks; rolling 12-month window) via the versioned metrics endpoints — **confirmed**. Sponsored metrics need the Ad Analytics API (out of scope here).
- **Threads:** thread items / posting confirmed (F2 caveat is about the version label, not capability).

No format in the enum appears unsupported by its target platform. The two genuine open questions the spine already flags as pre-phase work are appropriate: **OQ-3 (LinkedIn multi-image max count)** and **OQ-4 (Meta `config_id` deprecated scope names)** — both are live, real uncertainties that public docs don't settle cleanly, so deferring them to phase-start verification is the right call.

---

## Mitigations already present in the spine (credit where due)

- Line 137: blanket "verify each platform API version is still current at the start of the phase that uses it." — acceptable mitigation, explicitly reduces the severity of every version pin.
- Line 190 (Deferred → Pre-phase verifications): OQ-3 LinkedIn multi-image max; OQ-4 Meta `config_id` deprecated scope names; OQ-6 per-platform daily publish-rate limits. — these are exactly the kind of "confirm against live docs" items that should not be asserted from training data, and the spine correctly defers rather than inventing values.
- Line 191: X paid tier / LinkedIn Community Management Standard tier treated as access gates tracked in PRD dependencies, not architecture. — correct framing.

Because of these, no finding is CRITICAL: even the stale Meta pin (F1) is caught by the phase-start verification net; the finding is about avoidable rework and about the metrics-retirement interaction, not a hard blocker.

---

## Recommended edits to the Stack table

| Name | Current pin | Suggested |
| --- | --- | --- |
| Meta Graph API | v25.0 | **v26.0** (or "≥ v25.0; start on then-current") + note Media Views/Viewers reach-metric retirement vs AD-3 |
| Threads API | v1.0 | **"Threads API on Graph API v26.0"** — drop the standalone "v1.0" label |
| X API | v2 | v2 (no change — confirmed current) |
| LinkedIn API | 202602 posts / 202608 metrics | consider aligning both to one recent version (e.g. 202608) unless posts-on-202602 is deliberate; confirm 202602 not yet sunset |

---

## Sources consulted

- Meta Graph API changelog / versions — [v25.0 changelog](https://developers.facebook.com/docs/graph-api/changelog/version25.0/), [versions list](https://developers.facebook.com/docs/graph-api/changelog/versions/); v26.0 release (Jul 29, 2026) and reach-metric retirement reported in [Meta Marketing API Q2 2026 update](https://www.kitchn.io/blog/meta-marketing-api-q2-2026-update) and [Meta API Changes 2026 guide](https://schedulifyx.com/blog/meta-api-changes-2026-guide)
- Threads API 2026 — [SocialCrawl: Threads API 2026](https://www.socialcrawl.dev/blog/threads-api), [Zernio: Threads API docs 2026](https://zernio.com/blog/threads-api)
- X API v2 media/posting/polls — [Announcing media upload endpoints in X API v2](https://devcommunity.x.com/t/announcing-media-upload-endpoints-in-the-x-api-v2/234175), [X docs: Create or Edit Post](https://docs.x.com/x-api/posts/create-post), [Postproxy: X API posting 2026](https://postproxy.dev/blog/x-twitter-api-posting-integration-guide/)
- LinkedIn versioning — [LMS API versioning (Microsoft Learn)](https://learn.microsoft.com/en-us/linkedin/marketing/versioning?view=li-lms-2026-07), [LMS overview at li-lms-2026-08](https://learn.microsoft.com/en-us/linkedin/marketing/overview?view=li-lms-2026-08), [Recent Marketing API changes](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/recent-changes?view=li-lms-2026-06), [Member Post Statistics](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/members/post-statistics?view=li-lms-2026-06)
- Instagram formats — [Meta: Publish Content using the Instagram Platform](https://developers.facebook.com/docs/instagram-platform/content-publishing/), [Postproxy: Instagram Reels API publishing 2026](https://postproxy.dev/blog/instagram-reels-api-publishing-guide/)
