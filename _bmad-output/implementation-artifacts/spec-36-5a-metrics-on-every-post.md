---
title: 'Post numbers are kept for every format, and LinkedIn company totals are no longer shown as one post'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Analytics reads `published_posts`, which only feed posts write, so Reels, Carousels, Stories, videos, polls and documents have no numbers. A LinkedIn company post with a `urn:li:ugcPost:` id is given the whole page's totals. A later "not available" reading also hides good numbers.

**Approach:** `post_metrics` points at `campaign_posts`, which every publisher writes. Readers and the worker move there. This is stories 30-1 and 30-2; `published_posts` keeps being written, and 30-3 and 30-4 stay for later.

## Boundaries & Constraints

**Always:** Expand only: old code must keep working between the migration and the restart. Old numbers and history are kept. An old metric maps to the `post_format='feed'` row of its Campaign and platform. The JSON name `published_post_id` stays, its value becomes the `campaign_posts` id. "Latest" is the newest reading that has numbers, with the newest reading's reason next to it. Readers use `campaign_posts.status`.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Never show a company page total as a post's number. Do not drop `published_post_id` or `published_posts`, and do not touch the dual-write or drift code. No metrics for X: a read costs 0.005 USD, about 0.10 USD per post. No call to a real account.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Migration | Existing metrics | Each gets its feed row | A metrics-platform row left without one: the migration stops |
| Missing feed row | Old post only in `published_posts` | Feed row made or corrected from it, five social platforms only | N/A |
| Written during the release | Old code inserts with the old id only | Joined at the start of the next sweep | N/A |
| False LinkedIn totals | ugcPost id, raw answer has totals without `ugcPost` | Counts emptied, reason `org_total_only`, raw kept | N/A |
| New LinkedIn ugcPost reading | Company post | Asked for with `ugcPosts=List(...)` | Refused or no matching element: a reason, never the total |
| Two formats, one platform | Feed and Reel in one Campaign | Two posts with their own numbers | N/A |
| Later reading fails | Numbers, then token expired | Numbers stay, reason shown | N/A |
| Deleting a Campaign, Client or account | Metrics on any format | All deleted, no foreign key error | N/A |
| Account export | Any format | `metrics` on each post | N/A |
| Old frontend or AI agent | Same calls | Same fields, new ones added | N/A |
| Downgrade | Non-feed metrics exist | Those rows are removed, then NOT NULL is back | Said in the migration text |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py:462-495`; migration by `alembic revision -m` from the real head: `campaign_post_id` (nullable, FK), `published_post_id` nullable, `reach` and `avg_watch_ms` BIGINT, index (`campaign_post_id`, `captured_at` desc)
- `backend/app/workers/analytics.py` -- `_select_due_posts` 127 (builds fake `PublishedPost`), `_process_batch` 189
- `backend/app/services/analytics.py` -- summary 32-68, best 87-110, list 144-162, latest 174-195, series 202-223, freshest 238
- `backend/app/integrations/meta_metrics.py:115` -- `MetricSnapshot`; `linkedin_metrics.py:171-178` -- the totals bug
- `backend/app/db/repositories/post_metrics.py`, `campaigns.py:33-36` (deletion), `clients.py:145`
- `backend/app/services/account_export.py` 118-124 and 360-399; `schemas/analytics.py`; `mcp/tools/analytics.py:90-93` (allow-list)
- Tests: `tests/test_linkedin_metrics.py` 181 and 443 assert the bug and must be rewritten; `tests/routers/test_analytics.py` 315-470 mocks per query; `tests/test_alembic_autogenerate_drift.py:49-88`; `tests/db/account_seed.py:236`; `tests/test_backfill_27_1.py` as pattern; Postgres helpers in `tests/db/test_campaign_posts_postgres.py:33-87`

## Tasks & Acceptance

**Execution:**
- [x] migration and model -- expand, repair, join, clean the false totals, downgrade
- [x] worker, services, repositories, deletion, export, schema, AI agent tool -- per the Code Map; return `post_format`, `published_at`, `latest_reach`, `latest_avg_watch_ms`
- [x] `linkedin_metrics.py` -- per-post numbers or a reason
- [x] tests -- every matrix row; the SQL runs only on Postgres, so add a Postgres file beside the mocked tests

**Acceptance Criteria:**
- Given a published Reel, when a reading is stored for it, then Analytics lists it as its own post.
- Given a LinkedIn company post, then its number is never the page's total.

## Design Notes

- **Two migrations.** `ef20a40f0108` changes the tables and the feed rows, with publishing locked out; `34be9a2c8b80` moves the readings, with only `post_metrics` locked. Measured with 100,000 readings and 10,000 posts: 0.5 seconds and 27 seconds. `alembic/env.py` gives every migration its own transaction, so a failure keeps the ones before it. How to release outside a sweep is in `docs/launch-runbook.md`.
- **Correcting a feed row:** `published_posts` wins when a published feed row has no id or time, or holds an older publish. A feed row that is not published is corrected only when nothing happened after that publish: no newer failure, no publish state in `meta`.
- **Posts left alone:** no feed row is made or marked as published while the Campaign waits, goes out or failed, or while any row of that platform is still to go out. The publisher takes a published row first, so it would post the feed post again and never the waiting Reel. Making the feed branch answer `already_published` was rejected: it would drop the Reel, and publishing a feed post again is allowed. Such posts have no numbers until they go out again. The migration still stops at any other reading without a feed row.
- **Published again:** the row is reused, so readings from before the current `published_at` belong to an earlier post. Readers and the sweep ignore them, and old ones are not joined.
- **Newest value per number**, not the newest reading as a whole, so a partial reading hides nothing. A good reading is one with at least one number; without any the reason is `no_data_yet`, for every platform (`MetricSnapshot`).
- **LinkedIn answers:** the documentation (202611) says that an element about one post names it in `share` or `ugcPost`, and that this name is blank for the page's total. One rule everywhere: no name, no numbers, also for old readings of shares. The runbook has a query that counts them before the release. Ids that are neither kind are no longer asked for (`unknown`).
- **LinkedIn reasons:** a page total is `org_total_only`; an empty list is `no_data_yet`, because posts without activity are left out; an answer about other posts only, or no JSON, is `unknown` and logged. A ugcPost refused with 400 is `post_stats_unsupported`; with 403 too, unless a share in the same batch was refused as well: then our role on the page is gone, `scope_missing`. A ugcPost alone in its batch cannot be told apart.
- **Posts that are never read:** `post_unknown` (no id or no time) and `too_old` (past 90 days, no reading). `no_snapshot` is only for a post that will still be read.
- **Times:** `captured_at` and `freshest_captured_at` are the newest reading with numbers; `last_checked_at` is the newest of all.
- **Deletes:** the new foreign key has `ON DELETE CASCADE`. A format switch (`set_post_format`) deletes stray rows, and old code knows nothing of the key. A format switch in place keeps the row and its readings, which stop counting at the next publish.
- **Export:** `metrics` moved from `published_posts` to `posts`. `published_posts` keeps only readings that belong to no feed row.
- **New readings do not fill `published_post_id`.** The downgrade fills it for feed posts, deletes the rest and prints how many. A CHECK keeps every reading on at least one post.
- **`reach` and `avg_watch_ms`** are stored and returned, but no platform fills them before 36-5b.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "analytics or metrics or export or deletion or alembic or backfill"` -- expected: all pass
- The same with `TEST_POSTGRES_URL` set to a local database at `alembic upgrade head`, for `tests/db/test_post_metrics_postgres.py tests/db/test_metrics_sweep.py tests/db/test_account_export.py tests/db/test_campaign_deletion_children.py` -- expected: all pass, 0 skipped. Without it the queries of Analytics and the migrations are not tested at all

## Suggested Review Order

**Which post a number belongs to**

- Readings hang on Campaign posts
  [`20261228_1610_34be9a2c8b80_join_readings_to_campaign_posts.py:54`](../../backend/alembic/versions/20261228_1610_34be9a2c8b80_join_readings_to_campaign_posts.py#L54)

- The sweep
  [`analytics.py:99`](../../backend/app/workers/analytics.py#L99)

**Tests**

- Sweep on real tables
  [`test_metrics_sweep.py:112`](../../backend/tests/db/test_metrics_sweep.py#L112)
