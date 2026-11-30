# Adversarial Review — Rich-Media Publishing Architecture Spine

**Artifact:** `ARCHITECTURE-SPINE.md` (rich-media-2026-09-19)
**Reviewer stance:** adversarial. Goal: find pairs of engineers who each obey every AD to the letter yet build INCOMPATIBLY.
**Method:** For each candidate hole I construct two concrete devs (Dev A / Dev B), each on a different story, each compliant, whose outputs cannot coexist. Every confirmed pair is a HOLE with a proposed AD fix.

Grounding read: PRD `prd.md`, `addendum.md`, live `models.py`, `services/publishing.py`, `workers/publish.py`. The spine claims several shapes are "pinned in AD-1 / fixed in the conventions table" but the ADs do not actually contain the shapes. That gap is the source of most holes below.

---

## Verdict

The spine's *placement* and *ownership-of-tables* decisions are solid (AD-3 kills the PublishedPost double-owner cleanly; AD-6's "add a function, register it" is a real invariant). But the spine repeatedly says a shape is "fixed per format" or "shaped per format" **without ever writing the shape down**. "Per-format `content` shapes fixed in AD-1" is asserted in the conventions table, but AD-1's rule text contains no shapes at all. That single missing table spawns most of the incompatible pairs. Second cluster: AD-5 says Campaign status is "derived" but names no owner and no trigger, and the *existing* code already derives it in a way that contradicts AD-5. Third cluster: the integration-step return contract is under-specified against the messy reality already in `dispatch_publish` (over_limit, success_text_only, skipped, multi-id returns).

---

## HOLE 1 — `content` JSONB shape is not actually pinned [CRITICAL]

**Spine claim:** conventions table says "per-format `content` shapes fixed in AD-1." AD-1 rule text: "`content` JSONB shaped per format" — no shape given. No FR pins it either (the PRD deliberately states capabilities, not implementation).

**Dev A** (Story: FR-7 Publish X Thread) needs to store a thread. Obeying AD-1 ("content JSONB, snake_case keys") he writes:
```json
{ "posts": ["first tweet", "second tweet", "third tweet"] }
```

**Dev B** (Story: FR-4 format-aware generation, thread drafting) is the *producer* of the same thread content. Obeying the identical AD he writes:
```json
{ "segments": [ {"text": "first tweet", "order": 0}, {"text": "second tweet", "order": 1} ] }
```

Both are valid JSONB with snake_case keys. Both satisfy AD-1 and every convention. They are mutually unreadable: the publisher reads `content["posts"]`, the generator wrote `content["segments"]`. Nothing in the spine detects this until integration runtime.

The same clash multiplies across every format:
- **Poll**: `{"question","options":[...],"duration_minutes"}` vs `{"prompt","choices":[...],"duration_hours"}` — and FR-4 says "2 to 4 options," FR-6 says a "configured duration," but the spine never says whether duration lives in `content`, in `meta`, or on a column, nor its unit (minutes vs hours vs an ISO duration).
- **Carousel / multi-image**: is per-slide caption text in `content` (`{"slides":[{"caption": "..."}]}`) or is the ordering-and-assets story entirely delegated to `media_refs` (AD-2) with `content` holding only a shared caption? Two devs will split this differently: Dev A puts slide captions in `content.slides[]`, Dev B puts them as a parallel array keyed to `media_refs` order. Now slide-to-caption alignment is defined two ways.
- **Feed**: is the caption `content["text"]`, `content["caption"]`, or `content["body"]`? The composer (FR-4) and the publisher (FR-8..14) are different stories.

**Why it slips through:** AD-1 forbids *flat columns per platform* (its stated "Prevents"), and both devs comply — they both use nested JSONB. The AD prevents the wrong thing. It stops shoehorning into columns; it does not stop divergent JSON.

**HOLE. Fix — new AD-13 "Per-format content schema registry":** Pin the exact `content` shape for every `post_format` value (`feed,reel,story,carousel,poll,thread,video,document`) as a versioned, checked-in schema (a `content_schemas/` module of Pydantic models or JSON Schema), with the key names, required/optional, types, and units spelled out. Publishing and generation both import the same model; a story may not invent keys. Include: thread = `{"posts":[{"text":str}]}` (pick one), poll = `{"question":str,"options":[str],"duration_minutes":int}` (pick unit), carousel slide-caption location, and where the shared caption lives. Add a `content_schema_version` int on `campaign_posts` so the migration and future format changes are detectable.

---

## HOLE 2 — `campaign_posts.meta` resume-progress shape is not pinned [CRITICAL]

**Spine claim:** AD-4 — "its platform id is stamped onto `campaign_posts.meta` JSONB (posted tweet ids, container id, uploaded media ids). A retry reads that progress and resumes from the first incomplete step." The *examples* are listed; the *schema* and the *step-identity* are not.

**Dev A** (Story: FR-7 X Thread resume) stamps progress as a flat list of what's done:
```json
{ "posted_tweet_ids": ["111", "222"] }   // resume = post from index len(list)
```

**Dev B** (Story: FR-15/FR-17 Reel chunked video + container resume) stamps progress as named checkpoints:
```json
{ "steps": {"upload": "vid_9", "container": "cont_3", "publish": null} }   // resume = first null
```

Both obey AD-4 to the letter (progress in `meta`, resume from first incomplete step). But the *resume algorithm* is now format-specific and encoded two incompatible ways. AD-6 says `publishing.py` "owns AD-4 resume state" and "runs the multi-step sequence" — so the dispatcher must read `meta` generically to decide where to resume. It cannot: Dev A's shape needs "count the list," Dev B's needs "find first null key." The single brain (AD-6) cannot resume both without format-specific branches, which AD-6 explicitly forbids ("never an edit to the dispatcher internals").

**Second-order clash — same `meta` blob, two writers.** AD-4 puts resume progress in `campaign_posts.meta`. But `campaign_posts` also plausibly needs to carry *other* per-post facts (e.g. the poll duration from HOLE 1, a validation snapshot from AD-9). Two devs will both reach for `meta` and may collide on top-level keys (`{"duration_minutes":...}` from the composer story vs `{"container":...}` from the publish story). Nothing namespaces resume-progress vs. content-metadata inside `meta`.

**HOLE. Fix — tighten AD-4 into a step-contract:** (a) Define a single generic resume record shape the dispatcher owns, e.g. `meta.publish_progress = {"<step_name>": "<platform_id>" | null, ...}` where step order comes from the dispatch registry's step list (see HOLE 5), and resume = first step whose value is null/absent. Thread posting becomes N ordered steps (`post_0, post_1, ...`) with a declared count, not a free list. (b) Reserve `meta.publish_progress` exclusively for AD-4; forbid any other writer from using that key; state that per-post content-metadata does NOT live in `meta` (it lives in `content` per HOLE 1). This lets the AD-6 brain resume every format with one loop.

---

## HOLE 3 — `media_refs` element shape and validation-snapshot location unpinned [HIGH]

**Spine claim:** AD-2 — "`media_refs` list of `media_item` ids," "ordered array of `media_item` ids." Conventions repeat "ordered array of `media_item` ids."

**Dev A** (FR-8 Instagram carousel) treats `media_refs` as bare UUID strings: `["uuid1","uuid2"]`. Correct per AD-2.

**Dev B** (FR-9 X multi-image, or any format that needs per-ref role) needs to mark which ref is the cover / which is a child container / a per-ref alt text, and writes `[{"media_item_id":"uuid1","role":"cover","alt":"..."}]`. He argues AD-2 only fixes *ordering and id-reference*, not element atomicity, so an object carrying the id still "references media_item ids."

Now `media_refs[0]` is a string in one table row and an object in another. Any shared reader (the composer, the validator, the analytics repoint) must handle both. Ordering (AD-2) is preserved in both, so AD-2 passes — but the element type diverged.

Related unpinned fact: **where does the AD-9 validation result live?** AD-9 says video is "validated at upload/approval" and "a scheduled publish sends an already-validated asset." But the spine never says *where the validated-OK flag and the extracted metadata (duration, aspect ratio, codec) are stored* — on `media_items` (a column? in a `media_items.meta` JSONB?), or recomputed. Dev A (media.py upload story) stores validation on `media_items.metadata`; Dev B (scheduler story) looks for it on `campaign_posts.meta`; the scheduled fire finds nothing and either re-validates (violating "already-validated") or publishes unvalidated.

**HOLE. Fix — extend AD-2:** Pin `media_refs` element type to exactly `media_item` id strings (no inline objects); any per-ref attribute (role, alt, per-slide caption) lives on the `media_items` row or in the format's `content` schema, not inline in `media_refs`. Add to AD-9: name the storage location of the validation verdict + extracted metadata (recommend columns on `media_items`: `duration_s`, `aspect_ratio`, `codec`, `width`, `height`, `validated_at`, `validation_target_format`), so the scheduler reads a fact rather than re-deriving it.

---

## HOLE 4 — Campaign-level status: AD-5 has no owner, no trigger, and contradicts live code [CRITICAL]

**Spine claim:** AD-5 — Campaign status is "derived: `partially_published` when at least one platform post succeeded and at least one failed." It names the value; it does not name *who computes it, when, or from what*.

**The two-owners scenario is already real in the codebase.** `workers/publish.py:123-139` today computes campaign status from the `dispatch_publish` results dict:
```python
_successes = {k for k,v in results.items() if v in ("success","already_published","success_text_only")}
_failures  = {k for k,v in results.items() if v not in ("success","already_published","skipped","success_text_only")}
all_success = bool(_successes) and not _failures
# -> "published" or "failed"
```
This deriver reads a transient in-memory dict, not `campaign_posts.status`, and it has **no `partially_published` branch** — any mix of success+failure becomes `failed`, which is exactly what AD-5 says must never happen.

**Dev A** (Story: partial-publish + retry, "Partial-publish + retry" row of the map) implements AD-5 by deriving Campaign status from a query over `campaign_posts.status` after each publish attempt, computing `partially_published` when the per-platform rows are mixed. Compliant with AD-5.

**Dev B** (Story: any video/format publish path that just extends the existing worker) leaves the existing `run_publish` deriver in place (or copies its pattern), deriving from the results dict with the two-way published/failed split. Also arguably compliant — AD-5 doesn't say the worker is wrong, and the worker "derives" status just as AD-5 asks.

Result: two derivers, two source-of-truth inputs (live results dict vs `campaign_posts` rows), two answers for the same campaign. A retry that fixes one platform updates `campaign_posts.status` (Dev A's input) but never re-runs Dev B's worker path, so Campaign stays `failed` while the rows say partially-published — or vice versa. The value is computed inconsistently exactly as the prompt warns.

**Compounding:** `campaign_posts.status` enum values are never listed. Is it `{published, failed, pending}`? Does it include `skipped`, `over_limit`, `success_text_only` (all real outcomes in current code)? AD-5's derivation ("at least one succeeded / at least one failed") is undefined until "succeeded" and "failed" are pinned at the row level. Two devs will classify `skipped`/`over_limit` differently (is an over-limit platform a failure for `partially_published` purposes? current worker says yes; a naive reader says it's neither).

**HOLE. Fix — tighten AD-5 into a single derivation authority:** (a) Name the sole function that derives Campaign status (recommend `services/publishing.py` or a `campaign_posts` repo helper), computed *only* from a query over `campaign_posts.status`, called at exactly one point after every publish/retry attempt commits its rows. (b) Explicitly retire the `run_publish` results-dict derivation and forbid any other path from writing `campaigns.status` to a publish outcome. (c) Pin the `campaign_posts.status` enum and a table mapping every row status (including `skipped`, `over_limit`, `success_text_only`, `low_confidence`) to one of {counts-as-success, counts-as-failure, ignored} for the `partially_published` computation.

---

## HOLE 5 — Integration-step contract under-specified vs. reality; dispatch key space unpinned [HIGH]

**Spine claim:** AD-6 — integration functions are "thin single-step calls that hit one external API and return platform ids." Conventions: `publish_<platform>_<format>` / `create_<x>` "returning platform ids." The dispatch key is `(platform, post_format)`.

**Problem 5a — "return platform ids" is not a contract.** The live code already returns richer, non-uniform outcomes that the spine's "return ids" cannot express:
- `dispatch_publish` returns per-platform *strings*: `"success"`, `"success_text_only"`, `"over_limit"`, `"skipped"`, `"low_confidence"`, or a raw error string — not ids.
- LinkedIn returns a *URN*; Meta returns a numeric id; a thread returns *N* ids; a carousel returns a parent id plus child container ids. "Return platform ids" (plural, untyped) lets **Dev A** return `str`, **Dev B** return `list[str]`, **Dev C** return `{"id":..., "permalink":...}`. AD-3 requires `platform_post_id` AND `permalink` AND `published_at` be recorded — but the step contract never says whether the step returns the permalink or the dispatcher fetches it (current code fetches permalink separately in `_capture_meta_post`). Two devs split this: one returns permalink from the step, one expects the dispatcher to fetch it. The `campaign_posts` row is written by whichever, inconsistently.

**Problem 5b — idempotency expectation is stated for the dispatcher (AD-4) but never for the step.** AD-4 makes the *dispatcher* resume-aware, but a thin step that "hits one external API" may be called twice on retry (dispatcher resumes at the step it thinks is incomplete). Is the step required to be idempotent, or is the dispatcher guaranteeing exactly-once? **Dev A** writes a non-idempotent `publish_x_thread_item` assuming the dispatcher guarantees each step runs once. **Dev B** (dispatcher/resume story) assumes steps are safe to re-invoke and re-calls a step whose id-stamp write failed after the API call succeeded (the classic stamp-after-success gap: API posted, process died before writing `meta`). Double-post — the exact thing AD-4 claims to prevent — because the success/stamp boundary and the idempotency owner were never assigned.

**Problem 5c — the `(platform, post_format)` key space is not enumerated, and it is not 1:1 with an integration function.** Facebook "video = Reel" (PRD glossary, addendum B): is the key `(facebook_page, reel)` or `(facebook_page, video)`? Instagram Reel *reports* `media_type=VIDEO` (addendum B). LinkedIn "carousel" is delivered as `document` (PRD glossary). So `post_format=carousel` maps to a LinkedIn document step but an Instagram carousel step. **Dev A** registers `(linkedin, carousel)`; **Dev B** registers `(linkedin, document)` for the same user intent. The composer (FR-1) emits one `post_format`; the registry expects the other; dispatch misses. The enum has 8 values but the valid *(platform, format)* matrix is a sparse subset that no AD lists — so two devs disagree on which cells exist and what they're called.

**HOLE. Fix — new AD-14 "Integration-step contract" + registry table:** (a) Pin the step return type to a single typed shape, e.g. `PublishStepResult(platform_post_id: str, permalink: str | None, extra_ids: dict)` and state whether the step or the dispatcher owns permalink fetch (recommend: dispatcher, to keep steps thin, matching current `_capture_*`). (b) State the idempotency rule explicitly: steps MUST be safe to re-invoke OR the dispatcher MUST stamp the id in the same transaction as detecting success; pin which. Recommend "stamp id to `meta` in the same commit as the step result; a re-entered step whose id is already stamped is skipped by the dispatcher" — and require steps to tolerate re-invocation for the stamp-gap window. (c) Publish the authoritative `(platform, post_format)` registry table (every valid cell, its canonical format name, its integration fn name), and pin the Facebook-video→`reel` and LinkedIn-carousel→`document` normalizations so the composer and the registry agree on the key.

---

## HOLE 6 — Per-platform video constraints are named but never defined; two validators will diverge [HIGH]

**Spine claim:** AD-7 / AD-9 — "validates it against per-platform constraints (duration, aspect ratio, dimensions, codec, file size)." The PRD leaves this **explicitly open**: OQ-6 (rate limits) and OQ-7 ("per-platform video upload constraints ... the validator must enforce") are OPEN; the Deferred section lists them as "pre-phase verifications."

**Dev A** (Story: FR-15 upload+validate in `services/media.py`) hard-codes the Reel window he found: 9:16, 5–90s, H.264, ≤ some GB (addendum B gives IG Reel "5 to 90s, H.264/HEVC"; X "up to 20 min / 8GB").

**Dev B** (Story: FR-17 IG Reel publish, or FR-21 X video) at publish time re-checks or assumes a *different* set (e.g. allows 3s because a newer API doc says so, or rejects HEVC because Dev A only listed H.264). Both "validate against per-platform constraints" — the constraints just live in two heads and two code sites. A video that passes upload (Dev A) fails at publish (Dev B) or, worse, the reverse: AD-9's whole point ("a scheduled publish sends an already-validated asset," "an invalid video silently missing a scheduled slot") collapses because "validated" meant two different rule sets.

This is a genuine spine gap, not just an open PRD question: the spine *assigns* validation to `services/media.py` (AD-9, the capability map) but does not make that the *single* source of the constraint values, so a second constraint site can legally appear in an integration step.

**HOLE. Fix — tighten AD-9:** Declare a single per-(platform, format) constraint table (one checked-in config module owned by `services/media.py`) as the ONLY source of video constraints; publish steps MUST NOT re-encode constraints and MUST treat an asset flagged `validated_at != null` as already-valid (per HOLE 3 fix). Note OQ-6/OQ-7 must be resolved into that one table before Phase 3 build starts (the spine already flags them Deferred/pre-phase — bind them to this AD so they land in one place, not scattered per integration).

---

## HOLE 7 — Migration: old-column → new-table mapping has multiple legal readings [CRITICAL]

**Spine claim:** AD-1 / AD-3 / structural seed — one Alembic CLI migration: create tables, migrate `x_post`/`linkedin_post`/`instagram_caption`/`facebook_post`/`threads_post`/`image_url`, migrate `PublishedPost` in, drop `PublishedPost`, repoint `linkedin_metrics.py` + `meta_metrics.py`. FR-2: "Existing Campaigns with one `image_url` migrate to a single-item Media Item set with no data loss."

Grounded facts the migration author must reconcile (from `models.py`): `Campaign` has FIVE nullable text columns (`x_post`, `linkedin_post`, `instagram_caption`, `facebook_post`, `threads_post`), a shared `image_url` + `image_alt`, and `dispatch_publish` has *resolution fallbacks* (`instagram_caption or linkedin_post`; `facebook_post or linkedin_post`; `threads_post or x_post`). `PublishedPost` has `UniqueConstraint(campaign_id, platform)`. `PostMetric.published_post_id` FKs to `published_posts.id`.

**Dev A** (migration author, "one row per platform destination" reading) creates a `campaign_posts` row for **every platform the Campaign has a connection for**, filling `content` from the matching text column, and — because `dispatch_publish` uses fallbacks — reproduces the fallback (`instagram_caption or linkedin_post`) so IG rows are non-empty.

**Dev B** (migration author, "one row per non-null text column" reading) creates rows **only where a text column is non-null**, and does NOT reproduce the runtime fallback (the fallback is publish-time behavior, not stored data). So a Campaign with only `linkedin_post` set gets one row; under Dev A it gets IG/FB/threads rows too.

Both satisfy AD-1 ("one row per platform destination" — Dev A reads "destination = connection," Dev B reads "destination = has content"). Downstream analytics and re-publish now see different row sets for identical historical data. Re-publish (`dispatch_publish` skip logic) depends on which rows exist. **No data loss** (FR-2) is satisfied by both, so that guard doesn't disambiguate.

**More migration forks, each a legal divergence:**
1. **`image_url` → which format / which posts?** `image_url` is *shared* across platforms today. Dev A attaches one `media_item` and puts its id in every platform row's `media_refs`. Dev B creates one `media_item` and references it only from the "primary" post. Dev C creates a `media_item` per platform row (duplicating), violating AD-2's "never duplicate a reused asset" — but AD-2 governs *new* writes, and a migration author may not read it as binding historical backfill. `image_alt` → is it a `media_items` column, or dropped? Unpinned.
2. **`post_format` for migrated rows.** FR-1 says default is `feed`. Migration author A sets every migrated row to `feed`. Fine — but a Campaign that historically had only `x_post` with no image: is that `feed`? There's no historical signal, so `feed` is a guess two authors will make identically only by luck.
3. **`PublishedPost` → `campaign_posts` merge key.** `PublishedPost` is keyed `(campaign_id, platform)`; new `campaign_posts` is per `(platform, post_format)`. When migrating a `PublishedPost` row (platform=linkedin, a URN, permalink, published_at) INTO the `campaign_posts` row created from `linkedin_post`: Dev A UPDATEs the existing content row with status/`platform_post_id`. Dev B INSERTs a *separate* published-state row. Now some campaigns have one linkedin row (content+result merged) and some have two (content row + result row) depending on author. AD-3 says `campaign_posts` is the single owner of both — but doesn't say the migration must merge PublishedPost onto the *same* row as the content, so the merge-vs-insert fork is legal.
4. **`PostMetric` FK.** `PostMetric.published_post_id` FKs `published_posts.id`, which the migration DROPs. AD-3 says repoint `linkedin_metrics.py`/`meta_metrics.py` reads, but says nothing about the `post_metrics` table's dangling FK / historical rows. Dev A repoints the FK to `campaign_posts.id` (needs a stable id mapping). Dev B leaves `post_metrics` history untouched and only repoints new writes. Historical metrics either break or orphan, differently per author.

**HOLE (the biggest single one). Fix — new AD-15 "Migration mapping is pinned, not inferred":** Specify, row by row: (a) `campaign_posts` rows are created for **{explicit rule — e.g. one per (platform with non-null legacy content OR an existing PublishedPost row)}**, and the runtime fallback resolution (`instagram_caption or linkedin_post`, etc.) is **{reproduced / not reproduced}** — pick one. (b) `image_url`/`image_alt` → exactly one `media_item` per Campaign, referenced from **{which rows}**, alt stored on **{column}**. (c) migrated rows get `post_format = feed` universally. (d) `PublishedPost` publish-result fields UPDATE the existing content-derived `campaign_posts` row (merge, not insert), matched on `(campaign_id, platform)`; state the tie-break if a platform had content but no PublishedPost or vice versa. (e) `post_metrics.published_post_id` is repointed to `campaign_posts.id` via a captured id map in the same migration (or explicitly declared out of scope with historical metrics frozen). This AD is the difference between a reversible, single-reading migration and two engineers producing two different databases from the same source.

---

## HOLE 8 — `campaign_posts` uniqueness / identity not pinned [MEDIUM]

The old `PublishedPost` enforced `UniqueConstraint(campaign_id, platform)` — one published post per platform. New `campaign_posts` is per `(platform, post_format)`. Nothing in the spine states the uniqueness constraint on `campaign_posts`. **Dev A** assumes `UNIQUE(campaign_id, platform)` (one destination per platform, matching today's semantics and the "one row per platform destination" phrasing). **Dev B** assumes `UNIQUE(campaign_id, platform, post_format)` (the composer could in principle target IG as both feed and story). These are different tables. Re-publish skip logic (`get_published_platforms_for_campaign`), the migration merge in HOLE 7, and the AD-5 derivation all depend on which is true. AD-5's "per-platform status" phrasing implies one-per-platform, but AD-1's key is `(platform, post_format)`.

**HOLE. Fix:** State the `campaign_posts` unique key explicitly (recommend `UNIQUE(campaign_id, platform)` to preserve one-destination-per-platform semantics and keep AD-5's "per-platform status" well-defined; if multi-format-per-platform is ever wanted, that's a separate decision, not a silent one).

---

## HOLE 9 — Scheduling authority vs. Facebook native scheduling: addendum contradicts AD-10 [MEDIUM]

AD-10: "APScheduler is the one scheduler ... Platform-native scheduling (for example Facebook `scheduled_publish_time`) is not used." But `addendum.md` §B documents the Facebook Reel flow as `video_state=SCHEDULED` + `scheduled_publish_time`, and the Reel *finish* phase distinguishes `PUBLISHED` vs `SCHEDULED`. **Dev A** (FR-19 FB Reel) reads the addendum and calls finish with `video_state=PUBLISHED` immediately (APScheduler already fired) — correct per AD-10. **Dev B** reads the same addendum and wires `SCHEDULED` + `scheduled_publish_time` because the addendum shows it. Both had the same two docs; AD-10 wins but the addendum actively tempts the violation, and a story that only reads the addendum (its "how") never sees AD-10 (the spine's "invariant"). Not a data-shape clash, but a compliance trap worth a one-line reinforcement.

**Fix:** Add to AD-10 an explicit note: "For Facebook Reels/videos, always finish with `video_state=PUBLISHED`; never send `scheduled_publish_time` even though the API supports it (the addendum documents the capability, not our usage)."

---

## Summary table of HOLES

| # | Severity | Incompatible pair (one line) | Fix |
|---|----------|------------------------------|-----|
| 1 | CRITICAL | Two devs pick different `content` JSONB shapes for the same `post_format` (thread `posts` vs `segments`, poll units, carousel caption location) | New AD-13: versioned per-format content schema registry |
| 2 | CRITICAL | Resume progress in `meta` written as flat list vs named checkpoints; dispatcher can't resume both; `meta` key collisions | Tighten AD-4 into a generic `meta.publish_progress` step-record contract |
| 4 | CRITICAL | Campaign status derived two ways — new `campaign_posts` query (with `partially_published`) vs existing `run_publish` results-dict (published/failed only) | Tighten AD-5: single derivation authority + retire worker deriver + pin row-status classification |
| 7 | CRITICAL | Migration author A vs B produce different `campaign_posts`/`media_item`/PublishedPost-merge/`post_metrics` mappings from identical legacy data | New AD-15: pin every old-col→new-table rule, PublishedPost merge (not insert), metric FK repoint |
| 3 | HIGH | `media_refs` bare-id array vs id-objects; AD-9 validation verdict stored in two places | Extend AD-2 (ids only) + AD-9 (name validation storage columns) |
| 5 | HIGH | Step "return ids" untyped (str vs list vs dict), permalink owner unassigned, idempotency owner unassigned, `(platform,format)` key naming (FB video→reel, LI carousel→document) | New AD-14: typed `PublishStepResult`, idempotency rule, authoritative registry table |
| 6 | HIGH | Upload-time validator (media.py) and publish-time step encode different video constraint sets | Tighten AD-9: single constraint config, steps trust `validated_at`, bind OQ-6/OQ-7 |
| 8 | MEDIUM | `campaign_posts` unique key assumed `(campaign_id,platform)` vs `(...,post_format)` | Pin the unique constraint |
| 9 | MEDIUM | Addendum tempts Facebook native `scheduled_publish_time`, violating AD-10 | Add explicit "PUBLISHED only" note to AD-10 |

**Bottom line:** the spine is one schema-registry AD (HOLE 1), one resume-record AD (HOLE 2), one status-authority tightening (HOLE 4), and one migration-mapping AD (HOLE 7) away from being genuinely watertight. All four criticals share a root cause: the spine *asserts* pinning in the conventions table ("shapes fixed in AD-1," "resume progress in meta," "status derived") that the AD bodies do not actually contain.
