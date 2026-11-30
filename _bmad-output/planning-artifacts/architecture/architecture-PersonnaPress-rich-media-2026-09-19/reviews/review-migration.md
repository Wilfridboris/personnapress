# Migration / Data-Integrity Review — Rich-Media Publishing Spine (AD-1, AD-3)

Reviewer: data-integrity / migration reviewer
Date: 2026-09-20
Scope reviewed: ARCHITECTURE-SPINE.md (AD-1, AD-2, AD-3) against the live backend.
Spine: `_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md`

## Verdict

**Not yet safe to build as written.** The intent is sound (normalize per-platform content into `campaign_posts`, make it the single owner of published state, drop `PublishedPost`), but the spine omits a hard referential dependency — `post_metrics` has a NOT NULL foreign key to `published_posts.id` — and under-specifies both the old-column mapping and the rollout ordering. AD-3 will fail at migration time or silently orphan analytics history unless amended.

---

## What the spine claims

- **AD-1:** old `Campaign` columns `x_post`, `linkedin_post`, `instagram_caption`, `facebook_post`, `threads_post`, `image_url` migrate into `campaign_posts` (content) + `media_items` (the image). `Campaign` keeps `blog_html`/`brain_dump`.
- **AD-3:** `campaign_posts` becomes the single source of truth for published state; `PublishedPost` rows migrate in and the table is **dropped**; `linkedin_metrics.py` and `meta_metrics.py` are repointed to read `campaign_posts` in the same Alembic CLI migration.

---

## Findings

### [critical] `post_metrics.published_post_id` is a NOT NULL FK to `published_posts.id` — the spine never mentions it

`PostMetric` (models.py:310-331) and its migration (`20260817_1355_..._add_post_metrics.py:26`) define:

```
sa.Column("published_post_id", ..., sa.ForeignKey("published_posts.id"), nullable=False)
```

`post_metrics` is an **append-only historical snapshot log** (one row per post per poll, INSERT-only, never updated). Every analytics read path keys off `published_post_id`:

- `services/analytics.py` — `get_client_summary` and `get_client_post_metrics` join `post_metrics` to `published_posts` (`JOIN published_posts pp ... pm.published_post_id = pp.id`) and `DISTINCT ON (published_post_id)`.
- `workers/analytics.py:154` — `_select_due_posts` does `LEFT JOIN post_metrics pm ON pm.published_post_id = pp.id`.
- `repositories/post_metrics.py` — bulk insert + latest-per-post queries all keyed on `published_post_id`.
- `MetricSnapshot.published_post_id` (meta_metrics.py:115) is populated from `post.id` (the `PublishedPost` row id) in every mapper.

Consequences the spine does not address:

1. **`DROP TABLE published_posts` will fail** while the FK exists, or (with CASCADE) will **silently delete or orphan all historical `post_metrics` rows**. Either way analytics history is lost or the migration aborts.
2. The FK column must be **repointed to `campaign_posts.id`** (rename/retype + rebuild the FK), and **every existing `post_metrics.published_post_id` value must be remapped** to the new `campaign_posts` id that corresponds to the same `(campaign_id, platform)` — otherwise the join in `analytics.py` returns nothing and all dashboards go blank.
3. `MetricSnapshot.published_post_id` and its FK/column name must change too, plus the analytics SQL (`analytics.py`, `post_metrics.py`) — the spine repoints only `linkedin_metrics.py` and `meta_metrics.py` (the *fetch* side). It misses the *read/aggregate* side (`services/analytics.py`, `repositories/post_metrics.py`, `workers/analytics.py`) and the `post_metrics` table itself.

**This is the single biggest gap. AD-3's "drop PublishedPost" is unsafe until `post_metrics` (schema + all rows + all readers) is folded into the plan.**

### [critical] The migration's reader set is incomplete — AD-3 lists 2 files, there are at least 5

AD-3 says "linkedin_metrics.py and meta_metrics.py are repointed." The actual set of code that reads `published_posts` / `published_post_id`:

- `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py` — fetch side (listed).
- `services/analytics.py` — **two raw-SQL queries join `published_posts`** (best-post lookup + per-post metrics). **Not listed.**
- `workers/analytics.py` — `_select_due_posts` selects from `published_posts` and constructs `PublishedPost` objects to hand to the fetchers. **Not listed.**
- `repositories/published_posts.py` — `upsert_published_post` (write) + `get_published_posts_for_campaign` (read). **Not listed.**
- `services/publishing.py:127,171` — `_capture_meta_post` / `_capture_linkedin_post` call `upsert_published_post` on every successful publish (the write path that must be replaced by a `campaign_posts` write). **Not listed.**
- `repositories/post_metrics.py`, `schemas/analytics.py` — carry `published_post_id`. **Not listed.**

Dropping the table without converting `workers/analytics.py`, `services/analytics.py`, `repositories/published_posts.py`, and the `publishing.py` capture calls will break the analytics sweep and the publish-capture path at runtime. The spine's source-tree note ("repoint analytics") understates the blast radius.

### [high] Old-column -> campaign_posts/media_items mapping is under-specified (ambiguous + lossy risks)

The mapping is not one-to-one and the spine does not pin the rules. Concrete ambiguities found in `services/publishing.py`:

1. **Fallback chains at publish time mean the stored column is not the published content.** The dispatcher resolves:
   - Instagram caption = `instagram_caption or linkedin_post` (publishing.py:700)
   - Facebook message = `facebook_post or linkedin_post` (publishing.py:716)
   - Threads text = `threads_post or x_post` (publishing.py:733)
   
   So a null `instagram_caption`/`facebook_post`/`threads_post` does **not** mean "no post for that platform." A literal column-to-row migration would create `campaign_posts` rows whose `content` is empty even though the platform actually published borrowed text. The migration must decide: replicate the fallback resolution, or store nulls and let new code re-derive. Either is defensible; the spine picks neither, so it is **not unambiguous or provably lossless**.

2. **Platform cardinality mismatch.** Old columns are 5 (`x`, `linkedin`, `instagram_caption`, `facebook_post`, `threads_post`) but the `Platform` enum (models.py:25-36) has `x`, `linkedin`, `instagram`, `facebook_page`, `threads`, plus `wordpress*`, `webflow`, `github_pages`, `meta_pending`. The migration must state the exact column→`platform` value map (e.g. `facebook_post` → `facebook_page`, `x_post` → `x`) and that blog/web platforms get **no** `campaign_posts` row. Not written down.

3. **One `image_url` -> one `media_items` row, referenced by which posts?** AD-2 says media is a Campaign-level pool with per-post ordered `media_refs`. The old `image_url` is a single shared image used by *whichever* platforms had media at publish (X only attaches it when present; IG *requires* it; FB/Threads optional). The migration must specify which migrated `campaign_posts` rows get a `media_refs=[that image]`. If it blindly attaches to all, X/LinkedIn text-only posts gain a phantom image; if it attaches to none, IG posts lose their required media. Also `image_alt` (models.py:169) is a real column with no stated destination in the new `media_items` shape.

4. **`post_format` for migrated rows** is unspecified. Legacy rows are all single-image or text; presumably `feed`, but the spine should state the default so the enum value is deterministic.

None of these are unsolvable, but "well enough specified to be unambiguous and lossless" — the review question — is **not** currently met.

### [high] No coexistence / dual-write story — old and new code *will* overlap during rollout

The migration both **drops** `PublishedPost` and **repoints** live readers in one Alembic step, but application code deploys as a separate artifact from the schema. Two unavoidable windows:

- **Schema-ahead:** migration runs (table dropped, `post_metrics` FK repointed) before the new app image is fully rolled out. Any still-running old worker/process calling `upsert_published_post` or `_select_due_posts` hits a missing table → 500s / failed analytics sweeps / failed publish-capture.
- **Code-ahead:** new image deployed before migration → new code reads `campaign_posts` that isn't populated yet.

The spine has **no expand/contract (expand-migrate-contract) plan, no dual-write, no feature flag.** For a table that is (a) written on every publish and (b) read by a scheduled background sweep, a single hard cutover is risky. Recommended: phase it — (1) create tables + backfill + **dual-write** both `PublishedPost` and `campaign_posts`; (2) repoint reads and repoint `post_metrics`; (3) drop `PublishedPost` in a later migration once no reader remains. The current "do it all in one migration" (AD-1/AD-3 wording + source-tree comment) does not survive a rolling deploy.

Note: `upsert_published_post` uses `ON CONFLICT (campaign_id, platform)` and both capture paths are already fault-isolated (never raise). Dual-write is cheap to add here and the idempotency semantics carry over cleanly to `campaign_posts` (which will want the same `(campaign_id, platform)` uniqueness).

### [medium] Analytics reads project campaign fields the spine says stay put — verify they aren't dropped

`services/analytics.py` joins `campaigns c` and selects `c.brain_dump` (best-post title) and `c.excerpt`. AD-1 keeps `blog_html`/`brain_dump` on `Campaign` but is silent on `excerpt`, `image_alt`, `meta_description`, etc. Those are NOT in the "migrate out" list, so they should remain — but the spine only *explicitly* preserves two columns. Recommend AD-1 state that **only** the six named columns move and everything else on `Campaign` is untouched, so a code-gen dev does not over-prune `campaign.py`.

### [medium] `PostMetric.platform` is denormalized — keep it, don't derive from the join

`post_metrics.platform` is stored on the row (models.py:320) and every analytics query filters on it directly (`WHERE ... platform = ANY(:platforms)`), independent of the `published_posts` join. Good news: repointing the FK does **not** require touching `platform` filtering. Bad news: if the remap step (critical #1) mislabels which `campaign_posts` row a metric belongs to, `platform` and the joined row can disagree silently. The remap must key on `(campaign_id, platform)` — the same unique key `published_posts` and `campaign_posts` share — to stay consistent.

### [low] Alembic CLI-generated-revision rule: plan is compliant, but note the nuance

Project rule (AGENTS.md + memory `project_alembic_deploy.md`): migrations are CLI-generated; the deploy script runs `alembic revision --autogenerate` automatically, and **hand-written revision IDs are explicitly *not* a merge/deploy blocker**. The spine's AD-1/AD-3 correctly say "Alembic CLI migration" and the inherited-invariants table restates "migrations via CLI only (never hand-write revision ids)." Two caveats for the implementer:

- The existing `versions/` dir already mixes autogenerate hashes with clearly hand-authored sequential ids (`f8a9b0c1d2e3`, `e5f6a7b8c9d0`, `c5d6e7f8a9b0`). Per the memory note this is tolerated, so consistency with the rule is about *how the file is generated*, not the id string.
- **Autogenerate will not write the data-migration body** (backfill, FK remap, row copy). Those must be hand-added into the generated file's `upgrade()`. That is expected and allowed; the rule governs the *revision scaffolding*, not the DML. Call this out so a dev doesn't assume `--autogenerate` produces a lossless data move on its own.

---

## Required amendments before build

1. **Fold `post_metrics` into AD-3.** Repoint its FK from `published_posts.id` to `campaign_posts.id`, remap every existing row via `(campaign_id, platform)`, and update `MetricSnapshot`, `repositories/post_metrics.py`, `services/analytics.py`, `workers/analytics.py`, `schemas/analytics.py`. Do NOT `DROP ... CASCADE` `published_posts` while metrics rows still point at it.
2. **Expand the reader/writer list in AD-3** to the full set (add `services/analytics.py`, `workers/analytics.py`, `repositories/published_posts.py`, `services/publishing.py` capture calls, `repositories/post_metrics.py`).
3. **Pin the old-column mapping** in AD-1: exact column→`platform` map, `post_format` default, fallback-resolution decision, `image_url`/`image_alt`→`media_items` shape, and which posts get `media_refs`.
4. **Adopt expand/contract.** Split into create+backfill+dual-write, then repoint reads (incl. `post_metrics`), then a separate drop. Or gate with a flag. A single-migration hard cutover is not rolling-deploy safe for a per-publish-written, sweep-read table.
5. **State the untouched-columns rule** so `Campaign` keeps `excerpt`, `image_alt`, `meta_description`, etc.

Once (1)–(3) are specified and (4) is adopted, dropping `PublishedPost` becomes safe and the mapping becomes provably lossless.
