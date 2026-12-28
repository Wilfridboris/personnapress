---
title: 'Articles have their own schedule, and can exist without a Campaign (backend)'
type: 'feature'
created: '2026-12-28'
status: 'in-progress'
baseline_commit: '07b99ba8a11a190976d27b82f46552aabceeb38f'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** An article can only be scheduled through a Campaign. Its time is kept on `campaigns.scheduled_at`, mixed with the social schedule, so Unschedule and Change time miss it: a cancelled article still goes live, and a Blog-only schedule cannot be moved or cancelled (404).

**Approach:** `articles.scheduled_at` holds an article's time, for articles from a Campaign and for direct ones. One sweep every minute publishes what is due; there are no per-article triggers. `campaigns.scheduled_at` means the social schedule only. New routes create, publish, schedule, unschedule and delete a direct article.

## Boundaries & Constraints

**Always:** Statuses stay published and hidden; a scheduled article is hidden with a time. Published or hidden by hand clears the time. The sweep locks rows (`FOR UPDATE SKIP LOCKED`), so nothing is published twice, and bumps `updated_at` (the public ETag depends on it). First publication sets `published_at` to now; showing an article again keeps its date; a scheduled publication sets it to now. Trial guard on create, publish and schedule; none on unschedule, hide and delete. A direct article does not count as a Campaign. Everything goes through ownership checks (404).

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No "draft" status or word. No WordPress, Webflow or GitHub for direct articles. No new MCP tools (36-7). Do not change frontend files except types needed to compile.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Create | client_id, title, optional html | Hidden article, slug from the title, revision 1 "initial", 201 | Empty title 422; slug race retried |
| Schedule or move | Hidden article, future time with timezone | Time stored in UTC | Past 400 `SCHEDULED_TIME_IN_PAST`; no body text 400 `NO_CONTENT`; already published 409 `ALREADY_PUBLISHED` |
| Due | Time passed, also after hours of downtime | Published at the next sweep | One bad row does not stop the others |
| Due, Campaign in Needs review | Edited after approval | Held, time kept | Approving after the time passed clears it, as social does today |
| Due, Campaign rejected | | Time cleared, stays hidden | N/A |
| Campaign edited, approved again, then due | Article only has its first revision | The approved text goes out, not the old copy | An article edited in Blog keeps its own text |
| Blog-only due | Approved Campaign, no social schedule waiting | Article live, Campaign marked published | N/A |
| Unschedule on a Campaign | Social and Blog, or Blog only | Both cancelled | 404 only when there is neither |
| Change time on a Campaign | Social and Blog, or Blog only | Both move | N/A |
| Publish the Blog now | Its article is hidden or scheduled | It becomes visible, time cleared | N/A |
| Social publish finishes | Blog scheduled for later | Blog keeps its time | N/A |
| Write token sends the slug of an article written in the app | Hidden or scheduled | 409, article untouched | N/A |
| Delete | Direct article never published | Row and revisions gone | Otherwise 409 `ARTICLE_NOT_DELETABLE` |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py:305-339` -- Article. Add `scheduled_at` (nullable, index), `first_published_at` (nullable), `origin` (campaign, app, api). Naive UTC. Declare the index in the model (`tests/test_alembic_autogenerate_drift.py`)
- `backend/alembic/versions/` -- head `9ac297d38b03`; make it with `alembic revision -m`. `deploy.sh` migrates while the old code still runs, so new columns are nullable or have a server default. Backfill: `origin` from `campaign_id`; `first_published_at` = `published_at` for all but scheduled ones; copy the Campaign's time to its hidden article when the Campaign is approved or pending_approval and either no `scheduled_publish` job is `scheduled` or `apscheduler_jobs` has `headless_{campaign_id}` (check the table exists); then clear the Campaign's time only where no such job exists; delete the `headless_%` triggers
- `backend/app/services/articles.py`, `db/repositories/articles.py` -- creation, `_unique_slug`, `set_article_status` 173, `published_at DESC` ordering at 80
- `backend/app/routers/articles.py` -- PATCH status at 187; `backend/app/schemas/article.py:67-116`
- `backend/app/routers/public_articles.py` -- ingestion 630-742 (template for creating; overwrites a hidden slug match), `_authored_list_item` 311-324 uses `campaign_id is None` (now wrong: use `origin`), PUT 866, DELETE 949
- `backend/app/routers/publishing.py` -- schedule 1748 (refuses when the Campaign has a time), cancel 1837, reschedule 1894, `publish-headless` 2168
- `backend/app/workers/publish.py:373` `run_publish_headless` -- persisted triggers call it by path: keep the name, make it do nothing harmful; clears of the social time at 140-362
- `backend/app/workers/publish_catchup.py` -- the headless branch goes away; keep the social branch as it is (36-4 changes it)
- `backend/app/services/campaign_review.py` -- `drop_schedule` and the passed-time rule; approve `routers/campaigns.py:889-896`, reject 939
- Readers of a Blog-only time that must now look at the article: `db/repositories/dashboard.py:69-84,145-162`, `routers/clients.py:261-360` (returns early for a Client with no Campaigns), `schemas/dashboard.py:18-23`, `services/campaign_list.py:322-353,432-452,675-691,726-763,800-805`, `routers/plan_post_guard.py:99-113`, `routers/roadmaps.py:252,456`
- `backend/app/routers/campaigns.py:584`, `schemas/campaign.py:164` -- give the article's status and time beside `article_id`
- MCP, keep today's behaviour with the new source: `mcp/guards.py:178-190`, `mcp/tools/publishing.py:44-88,141-146,194-216,280-336`, `mcp/tools/clients.py:66` (a scheduled item may have no Campaign), `mcp/tools/articles.py:14-38` (add the time), `mcp/server.py:64`
- `backend/app/services/account_export.py:126` -- export the new fields
- `backend/app/scheduler/scheduler.py` -- register the sweep every minute, first run at start
- Test traps: `tests/routers/test_articles.py` `_make_article` is a MagicMock and needs real values for new fields; `tests/conftest.py:43` mocks the scheduler, use `_python` in `tests/mcp/test_startup.py` for registration

## Tasks & Acceptance

**Execution:**
- [ ] models and migration -- as above, with a test of the backfill rules on Postgres
- [ ] `backend/app/workers/publish_articles.py` -- the sweep
- [ ] `backend/app/routers/articles.py` -- `POST /articles`, `POST /articles/{id}/publish`, `PUT` and `DELETE /articles/{id}/schedule`, `DELETE /articles/{id}`; list accepts a time range (scheduled time when scheduled, else `published_at` when published) for the Calendar; responses carry `scheduled_at`, `origin`, `first_published_at`
- [ ] publishing, review, dashboard, list, roadmap, MCP and export code in the Code Map -- the article's time is the only Blog time
- [ ] tests -- every matrix row; update tests that asserted the old storage

**Acceptance Criteria:**
- Given a Campaign with social posts and Blog scheduled, when I unschedule, then nothing goes out.
- Given an article scheduled before this release, when the release is live, then it still goes out at its time.
- Given a Client with no Campaigns and one scheduled article, when the Dashboard loads, then that article is in what goes out next.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/routers tests/services tests/mcp tests/test_publish_catchup.py tests/test_client_dashboard.py tests/test_campaign_list.py tests/test_account_service.py tests/test_alembic_autogenerate_drift.py` -- expected: no failure that the baseline does not have
- `.venv/Scripts/alembic heads` -- expected: one head
