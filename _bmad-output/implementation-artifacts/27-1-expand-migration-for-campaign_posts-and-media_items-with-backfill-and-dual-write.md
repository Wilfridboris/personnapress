---
title: 'Expand migration for campaign_posts and media_items with backfill and dual-write'
type: 'feature'
created: '2026-09-29'
status: 'done'
review_loop_iteration: 0
baseline_commit: '3d6b483107b11b2503aac1f02642bd486e0c8b97'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/reviews/review-migration.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Campaign content lives in flat per-platform text columns (`x_post`, `linkedin_post`, `instagram_caption`, `facebook_post`, `threads_post`) plus a single `image_url`/`image_alt`, and published state lives in `PublishedPost` keyed `UNIQUE(campaign_id, platform)`. This shape cannot express a Post Format per platform or an ordered set of media, which blocks every rich-media format in Epics 27 to 30.

**Approach:** Add two normalized child tables via an Alembic CLI expand migration: `campaign_posts` (one row per platform destination, carrying `post_format`, `content` JSONB, `meta` JSONB, per-platform status and publish result) and `media_items` (a Campaign-owned ordered asset pool). Backfill both from the legacy columns and existing `PublishedPost` rows losslessly, then enable dual-write so every publish result is recorded to both `campaign_posts` and `PublishedPost`. This is the expand + backfill + dual-write phase only: no analytics reader is repointed and no table is dropped (deferred to Epic 30).

## Boundaries & Constraints

**Always:**
- Generate the migration with the Alembic CLI (`cd backend && alembic revision --autogenerate -m "..."`); never hand-write a revision id. Hand-add the backfill and downgrade DML into the generated file (autogenerate will not write the data move).
- Model the two tables as SQLModel classes in `app/db/repositories/models.py`, matching existing conventions: UUID primary keys, `client_id` tenant column, JSONB via `from sqlalchemy.dialects.postgresql import JSONB` with `sa_column=Column(JSONB, ...)`. Register both new classes in the `alembic/env.py` import block so autogenerate detects them.
- `campaign_posts` columns: `id`, `campaign_id` (FK campaigns.id), `client_id` (FK clients.id), `platform` (stored as text to mirror `PublishedPost.platform` and keep the dual-write join on `(campaign_id, platform)` clean), `post_format` (new Postgres enum), `content` JSONB, `meta` JSONB (default `{}`), `media_refs` JSONB (ordered list of media_item id strings, default `[]`), `status` (new Postgres enum), `platform_post_id` (nullable), `permalink` (nullable), `published_at` (nullable), `created_at`, `updated_at`. Unique key `(campaign_id, platform, post_format)`.
- `post_format` enum (`post_format_enum`) values exactly, in order: `feed, reel, story, carousel, poll, thread, video, document`. `status` enum (`campaign_post_status_enum`) values: `pending, published, failed`.
- `media_items` columns: `id`, `campaign_id` (FK campaigns.id), `client_id`, `url`, `alt` (nullable), `media_type` (text, default `image`), `position` (int), `meta` JSONB (default `{}`), `created_at`. It is the Campaign-owned pool; ordering into a post is via each post's `media_refs`, never a global order.
- Backfill scope: create one `campaign_posts` row per `(campaign, platform)` for the UNION of {campaigns with a non-null legacy social column} and {existing `PublishedPost` rows}. `post_format` defaults to `feed`. Column-to-`Platform` map: `x_post`->`x`, `linkedin_post`->`linkedin`, `instagram_caption`->`instagram`, `facebook_post`->`facebook_page`, `threads_post`->`threads`. Blog/web platforms (`wordpress`, `wordpress-com`, `webflow`, `github_pages`, `meta_pending`) get NO `campaign_posts` row.
- Backfill row-creation rule: create a `feed` row for a platform only when its OWN mapped column is non-null OR a `PublishedPost` row exists for that `(campaign, platform)`. Fallback resolution NEVER manufactures a row for a platform that was neither authored nor published (no phantom instagram/facebook/threads rows for a lone `linkedin_post`/`x_post`).
- Backfill content is `{text: <resolved>}`. Resolve the same fallback the publisher uses only when the row's own column is null (which can happen only in the published case): instagram and facebook fall back to `linkedin_post`; threads falls back to `x_post`; x and linkedin use their own column.
- Backfill status: if a `PublishedPost` row exists for the `(campaign, platform)`, set `status=published` and copy `platform_post_id`, `permalink`, `published_at` from it; otherwise `status=pending` with null result fields. No publish history is lost.
- Media backfill: for each campaign with a non-null `image_url`, create exactly ONE `media_items` row (`url=image_url`, `alt=image_alt`, `media_type=image`, `position=0`) and set `media_refs=[that media_item id]` on every `campaign_posts` row backfilled for that campaign.
- Dual-write: at the existing publish capture chokepoint, whenever a `PublishedPost` row is written, also upsert a `campaign_posts` row for the same `(campaign_id, platform)` with `post_format=feed`, `content={text: <resolved platform content>}`, `status=published`, and the same `platform_post_id`/`permalink`/`published_at`. Upsert `ON CONFLICT (campaign_id, platform, post_format)`, mirroring the existing `upsert_published_post` semantics (update result fields, keep `id`/`created_at`).
- Downgrade must drop `media_items`, `campaign_posts`, and both new enum types (`DROP TYPE IF EXISTS`), leaving `Campaign` and `PublishedPost` and all their data untouched.
- Leave every non-migrated `Campaign` column in place (`blog_html`, `brain_dump`, `excerpt`, `meta_description`, `image_alt`, etc. all remain).

**Ask First:**
- If the backfill encounters a `PublishedPost.platform` value outside the known column-to-`Platform` map, HALT the migration with a clear error rather than silently skipping the row.

**Never:**
- Do NOT drop `PublishedPost` and do NOT repoint any analytics/metrics reader (`services/analytics.py`, `workers/analytics.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, `db/repositories/post_metrics.py`). Do NOT touch `post_metrics` or its FK. All deferred to Epic 30.
- Do NOT add X/Twitter publish capture that does not exist today. Dual-write only mirrors writes that already produce a `PublishedPost` row; X poll/thread capture arrives in Stories 27.9/27.10.
- Do NOT build the typed per-format content-schema registry or typed dispatch (Story 27.3), the single `derive_campaign_status` authority (27.4), or resume-progress logic in `meta` (27.5). Create the `meta` column empty and stop there.
- Do NOT use `DROP ... CASCADE`. No frontend changes.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Apply expand migration | Current schema | `campaign_posts` + `media_items` + `post_format_enum` + `campaign_post_status_enum` created; unique key `(campaign_id, platform, post_format)` present | N/A |
| Backfill multi-platform published | Campaign with `x_post` + `linkedin_post`, no image, `PublishedPost` rows for both | 2 rows (`x`, `linkedin`), `post_format=feed`, `content.text` from own column, `status=published` with ids/permalinks copied, `media_refs=[]` | N/A |
| Backfill fallback + image | Campaign with `image_url`, published to instagram, `instagram_caption` null but `linkedin_post` set | instagram row `content.text`=`linkedin_post` (fallback), `media_refs=[image item]`, `status=published` | N/A |
| Backfill blog-only campaign | `blog_html` only, published to wordpress | No `campaign_posts` row; `PublishedPost` untouched | N/A |
| Backfill unpublished draft | Campaign with `x_post` set, no `PublishedPost` row | 1 `x` row, `status=pending`, result fields null | N/A |
| Dual-write on publish | A publish path records a successful result | Both `PublishedPost` and `campaign_posts` rows written for that `(campaign, platform)` | Divergence handling (atomicity) is Story 27.2; here both writes fire at the capture point |
| Unknown platform in history | `PublishedPost.platform` not in the map | Migration HALTs with a clear error | Report row identity; no partial-silent skip |
| Downgrade | Migration applied | `media_items`, `campaign_posts`, both enum types dropped; `Campaign`/`PublishedPost` data intact | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py` -- `Campaign` (156-224): legacy columns `x_post`/`linkedin_post`/`instagram_caption`/`facebook_post`/`threads_post`/`image_url`/`image_alt`, UUID `id`, `client_id`. `PublishedPost` (292-308): `UNIQUE(campaign_id, platform)`, fields `id`/`campaign_id`/`client_id`/`platform`(text)/`platform_post_id`/`permalink`/`published_at`/`created_at` (records successes only, no status/error). `Platform` enum (25-36): `x`,`linkedin`,`instagram`,`facebook_page`,`threads`,`wordpress`,`wordpress-com`,`webflow`,`github_pages`,`meta_pending`. JSONB precedent: line 9 import, e.g. `Campaign.voice_score` (181), `PostMetric.raw` (327). ADD `PostFormat` enum + `CampaignPost` + `MediaItem` here.
- `backend/app/db/repositories/published_posts.py` -- `upsert_published_post` (12): `ON CONFLICT (campaign_id, platform)`, commits internally. `get_published_posts_for_campaign` (55): reader, DO NOT change. Reference for the new `campaign_posts` upsert shape.
- `backend/app/services/publishing.py` -- `_capture_meta_post` (105) and `_capture_linkedin_post` (144) hold the `Campaign` object and call `upsert_published_post`; ADD the `campaign_posts` upsert here (they have the content to resolve). `dispatch_publish` (771) is the per-platform driver; note X (822-855) has NO capture today.
- `backend/app/workers/publish.py` -- `run_publish` (114) derives campaign status from a results dict (123-139). DO NOT change (single-deriver retirement is 27.4).
- `backend/alembic.ini` -- `file_template` timestamp prefix; `script_location = %(here)s/alembic`.
- `backend/alembic/env.py` -- model import block (10-21); ADD `CampaignPost`, `MediaItem`. `target_metadata = SQLModel.metadata` (30).
- `backend/alembic/versions/` -- head `a7f2c9d3e8b1` (`20260920_0001_...delivery_tokens.py`, shows `op.execute("UPDATE ...")` backfill). Pattern ref `cc76abfc05a1_add_articles_and_revisions.py`: `sa.Enum(..., name=..., create_constraint=True)`, `postgresql.JSONB()`, `sa.UniqueConstraint(..., name=...)`, downgrade `op.drop_table` + `DROP TYPE IF EXISTS`.
- `backend/app/db/repositories/campaigns.py` -- `get_campaign` (43): async SQLAlchemy 2.0 style (`select(Model).where(...)` + `scalar_one_or_none`). Pattern for the two NEW repositories.
- NEW: `backend/app/db/repositories/campaign_posts.py`, `backend/app/db/repositories/media_items.py`.
- Analytics readers to leave untouched: `services/analytics.py`, `workers/analytics.py`, `integrations/linkedin_metrics.py`, `integrations/meta_metrics.py`, `db/repositories/post_metrics.py`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/models.py` -- add `PostFormat` enum (feed..document), `CampaignPost` and `MediaItem` SQLModel classes per the column list in Boundaries -- establishes the ORM shape autogenerate reads.
- [x] `backend/alembic/env.py` -- import `CampaignPost`, `MediaItem` in the model block -- so autogenerate emits `create_table` for both.
- [x] `backend/alembic/versions/<generated>.py` -- generate via CLI, then hand-add: table/enum creation (verify autogenerate output), the backfill DML (union row creation, fallback content resolution, published-vs-pending status, single media_item + `media_refs` fan-out, unknown-platform HALT), and a full `downgrade()` (drop both tables + both enum types) -- the lossless expand + backfill.
- [x] `backend/app/db/repositories/campaign_posts.py` -- `upsert_campaign_post` (`ON CONFLICT (campaign_id, platform, post_format)`) + a `get`/`list_for_campaign` helper -- dual-write + future reads.
- [x] `backend/app/db/repositories/media_items.py` -- `create_media_item` + `list_for_campaign` -- pool access.
- [x] `backend/app/services/publishing.py` -- in `_capture_meta_post` and `_capture_linkedin_post`, after `upsert_published_post`, call `upsert_campaign_post` with resolved content + result fields -- dual-write on live publishes.
- [x] `backend/tests/` -- unit/integration tests covering every I/O & Edge-Case Matrix row (apply, backfill variants incl. fallback + media fan-out + blog exclusion + pending, dual-write, unknown-platform HALT, downgrade round-trip).

**Acceptance Criteria:**
- Given the expand migration is applied, when the schema is inspected, then `campaign_posts` and `media_items` exist with the exact columns and the `(campaign_id, platform, post_format)` unique key, and both enum types carry the specified values.
- Given a mix of published, fallback-published, draft, and blog-only campaigns, when the backfill runs, then every non-blog platform with content or publish history has exactly one `feed` row with correct content, status, result fields, and image `media_refs`, and no publish history is lost.
- Given the migration is applied and dual-write is enabled, when a publish path records a successful result, then both a `PublishedPost` row and a matching `campaign_posts` row are written for that `(campaign, platform)`.
- Given the migration is downgraded, when the schema is inspected, then both new tables and both new enum types are gone and all `Campaign` and `PublishedPost` data is intact.

## Spec Change Log

- 2026-09-30 (human-authorized frozen-intent amendment during implementation): The original Boundaries wording ("a row is only created when the resolved text is non-empty OR a PublishedPost row exists") let fallback resolution drive row CREATION, over-generating phantom `pending` rows (a lone `linkedin_post` created linkedin+instagram+facebook_page rows; a lone `x_post` created x+threads rows; 396 rows from 108 campaigns). This contradicted the I/O matrix (fallback shown only on a published platform) and the epic AC ("one row per connected platform"). Narrowed the row-creation rule to: own mapped column non-null OR a PublishedPost row exists; fallback now supplies CONTENT only for the published-with-null-own-column case. KEEP: fallback content resolution for the published case, the union-with-PublishedPost scope, the media_ref fan-out, and the unknown-platform HALT (all correct and must survive re-derivation).

## Design Notes

- Phase 1 `content` shape is a plain `{text: str}` (feed). The typed per-format Pydantic registry (thread/poll shapes, validation on write/read) is Story 27.3 and must NOT be built here. `meta` and `media_refs` default empty; `publish_progress` inside `meta` arrives in 27.5.
- Store `platform` as text (not the `Platform` SAEnum) to mirror the sibling `PublishedPost.platform` column so the dual-write and the future drift metric join on `(campaign_id, platform)` without an enum-vs-text cast.
- The dual-write intentionally reuses the existing fault-isolated capture functions, so a `campaign_posts` write failure has the same non-raising behavior as today's `PublishedPost` capture. Atomicity/divergence logging is Story 27.2, not here.
- Backfill fallback resolution mirrors `services/publishing.py` exactly: instagram/facebook <- `linkedin_post`, threads <- `x_post`. This keeps backfilled content equal to what was actually published.

## Verification

**Commands:**
- `cd backend && alembic upgrade head` -- expected: migration applies cleanly; `campaign_posts`, `media_items`, and both enum types created.
- `cd backend && alembic downgrade -1 && alembic upgrade head` -- expected: clean round-trip, no error, `Campaign`/`PublishedPost` data preserved.
- `cd backend && python -m pytest tests/ -k "campaign_post or media_item or backfill or dual_write"` -- expected: all new tests pass.
- `cd backend && alembic check` (or a no-op autogenerate) -- expected: no model-vs-schema drift after the migration.

## Suggested Review Order

**Schema model (start here)**

- The normalized per-platform/format row: columns, `(campaign_id, platform, post_format)` unique key, platform stored as text to mirror PublishedPost.
  [`models.py:327`](../../backend/app/db/repositories/models.py#L327)

- The Campaign-owned media pool; ordering into a post is via each post's media_refs, not a global order.
  [`models.py:399`](../../backend/app/db/repositories/models.py#L399)

- The two new Postgres enums with their exact value sets.
  [`models.py:51`](../../backend/app/db/repositories/models.py#L51)

**Expand migration and lossless backfill (highest risk)**

- The backfill: narrow row-creation rule (own column non-null OR published), fallback content, single media_item fan-out, unknown-platform HALT.
  [`migration:125`](../../backend/alembic/versions/20260929_2229_9b124bc58957_add_campaign_posts_and_media_items_with_.py#L125)

- Table + enum creation, then downgrade that drops both tables and both enum types without touching Campaign/PublishedPost.
  [`migration:79`](../../backend/alembic/versions/20260929_2229_9b124bc58957_add_campaign_posts_and_media_items_with_.py#L79)

- Column-to-Platform map that pins which legacy column becomes which platform row.
  [`migration:35`](../../backend/alembic/versions/20260929_2229_9b124bc58957_add_campaign_posts_and_media_items_with_.py#L35)

- New models registered so autogenerate emits both create_table statements.
  [`env.py:19`](../../backend/alembic/env.py#L19)

**Dual-write on live publishes**

- campaign_posts write added at the Meta capture chokepoint, fault-isolated with a distinct dual-write-failure warning.
  [`publishing.py:138`](../../backend/app/services/publishing.py#L138)

- Same dual-write at the LinkedIn capture.
  [`publishing.py:201`](../../backend/app/services/publishing.py#L201)

- Content resolution mirrors the publisher fallback exactly (whitespace-only treated as absent), matching the backfill.
  [`publishing.py:106`](../../backend/app/services/publishing.py#L106)

- Upsert on the three-column key, mirroring upsert_published_post semantics.
  [`campaign_posts.py:12`](../../backend/app/db/repositories/campaign_posts.py#L12)

- Media pool creation helper.
  [`media_items.py:10`](../../backend/app/db/repositories/media_items.py#L10)

**Tests (supporting)**

- Backfill rules: narrow creation, fallback, media fan-out, blog exclusion, pending, unknown-platform HALT, enum values.
  [`test_backfill_27_1.py:1`](../../backend/tests/test_backfill_27_1.py#L1)

- Repositories + dual-write end to end, including per-platform fallback content and fault isolation.
  [`test_campaign_post_dual_write.py:1`](../../backend/tests/services/test_campaign_post_dual_write.py#L1)
