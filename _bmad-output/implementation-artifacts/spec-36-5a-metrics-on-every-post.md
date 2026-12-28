---
title: 'Post numbers are kept for every format, and LinkedIn company totals are no longer shown as one post'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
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
- [ ] migration and model -- expand, repair, join, clean the false totals, downgrade
- [ ] worker, services, repositories, deletion, export, schema, AI agent tool -- per the Code Map; return `post_format`, `published_at`, `latest_reach`, `latest_avg_watch_ms`
- [ ] `linkedin_metrics.py` -- per-post numbers or a reason
- [ ] tests -- every matrix row; the SQL runs only on Postgres, so add a Postgres file beside the mocked tests

**Acceptance Criteria:**
- Given a published Reel, when a reading is stored for it, then Analytics lists it as its own post.
- Given a LinkedIn company post, then its number is never the page's total.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "analytics or metrics or export or deletion or alembic or backfill"` -- expected: all pass
