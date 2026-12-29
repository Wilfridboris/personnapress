---
title: 'Articles have their own schedule, and can exist without a Campaign (backend)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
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
- [x] models and migration -- as above, with a test of the backfill rules on Postgres
- [x] `backend/app/workers/publish_articles.py` -- the sweep
- [x] `backend/app/routers/articles.py` -- `POST /articles`, `POST /articles/{id}/publish`, `PUT` and `DELETE /articles/{id}/schedule`, `DELETE /articles/{id}`; list accepts a time range (scheduled time when scheduled, else `published_at` when published) for the Calendar; responses carry `scheduled_at`, `origin`, `first_published_at`
- [x] publishing, review, dashboard, list, roadmap, MCP and export code in the Code Map -- the article's time is the only Blog time
- [x] tests -- every matrix row; update tests that asserted the old storage

**Acceptance Criteria:**
- Given a Campaign with social posts and Blog scheduled, when I unschedule, then nothing goes out.
- Given an article scheduled before this release, when the release is live, then it still goes out at its time.
- Given a Client with no Campaigns and one scheduled article, when the Dashboard loads, then that article is in what goes out next.

## Design Notes

**Publishing and the Campaign**

- **One way to publish by hand:** `publish_article`, used by `POST /articles/{id}/publish`, PATCH `status: published` and "Publish the Blog now". It refuses a rejected Campaign (409 `CAMPAIGN_REJECTED`), an article without content (400 `NO_CONTENT`), and an article that was never public while its Campaign needs review (409 `CAMPAIGN_NEEDS_REVIEW`, the same rule by which the sweep holds it). An article that was public before may be shown again during a review. PATCH has the trial guard too.
- **When the Campaign becomes published** (narrows the matrix row "Blog-only due"): when its Blog goes live, by the sweep or by hand, and nothing social is left to send. Left to send means a publish job that runs or is scheduled, or a post written for a connected platform that the Campaign includes and that was not published there. Otherwise it stays approved, so that its posts can still be scheduled. A post written for a platform that is not connected does not hold it.
- **Social posts finish:** a Blog without a time that was never public goes live with them, unless somebody took its time away or hid it by hand (`unscheduled_reason` `by_hand`), or its time passed while the Campaign waited for review (`time_passed`, changed 2026-12-29 with story 36-6a: the page tells the person to choose a new time or publish it). A Blog with a time keeps it.
- **Publishing without the Blog:** `POST /campaigns/{id}/publish`, `POST` and `PUT .../publish/schedule` and `POST .../publish/github` take `with_blog` (default true). False: the run, its retry and its continuation make the article hidden when there is none, and otherwise leave it as it is, live, hidden or with a time. It is kept as `with_blog` in `jobs.result`, so each run has its own choice (36-6). Moving a schedule without the field keeps the choice.
- **Text that goes out:** a scheduled publication and "Publish the Blog now" take the Campaign's text while the article has only its first revision, was never public, and the Campaign is approved or published. A failed or partly published Campaign can be edited without a review, so its text is not taken. `POST /articles/{id}/publish` publishes the article as Blog shows it. Changing the image of a Campaign's article, in Blog or with a write token, counts as an edit (a second revision), because revisions do not hold the image.
- **Content** is text or an image.

**Times**

- **Change time** (narrows the matrix row "Change time moves both"): moves the Blog with the social posts only when both had the same time. A Blog with a time of its own keeps it. For a Blog only it answers `job_id: null`, has the trial guard, is allowed after the social posts went out, and is refused while the Campaign needs review.
- **Unschedule** on the Campaign cancels social posts and Blog. Cancelled together, the Blog has no reason (`unscheduled_reason` null) and goes live with the posts when they are scheduled or published again, unless that is asked for without the Blog (`with_blog`). When only the Blog was still waiting (the posts went out, were cancelled earlier or never had a time), it is held (`by_hand`): it goes out only when somebody publishes or schedules the Blog itself (`publish-headless`, or the article's own routes), not with a later social publish. While the social posts go out it answers 409 `PUBLISH_IN_PROGRESS`.
- **A lost time says why:** `articles.unscheduled_reason` is `by_hand`, `time_passed` (approved after the time), `campaign_rejected`, `blog_removed` (the blog was taken out of the Campaign, or the Campaign was deleted) or `empty`. Scheduling or publishing clears it. The article answers carry it, and the Campaign detail has `article_unscheduled_reason`.
- **A scheduled article cannot be emptied:** 409 `SCHEDULED_ARTICLE_EMPTY` in Blog, on restore and with a write token.
- **An article that fails in the sweep** is tried again after 2, 4, 8 minutes and so on, at most an hour apart. This is kept in memory, so a restart tries it at once.
- **An article that lost its Campaign** (the Client of that Campaign was deleted) loses its time too, with `unscheduled_reason` `blog_removed`, so nothing goes out by itself. It can be published or scheduled by hand like any other article: a time set after that is a decision of its own.
- **A time no calendar holds** is 400 `INVALID_SCHEDULED_TIME`, in a list filter 422 `INVALID_FILTER`.
- **Social and Blog at the same time** are one row in what goes out next; at different times they are two. `has_social_posts` in a row says whether social posts go out, because their platforms can be unknown.
- **`article_scheduled_at` in the Content list** is the article's time as long as the article has one, also a passed one, as on the Campaign page. The filters Scheduled, Approved and the date range count it the same way, except that a rejected Campaign has no time in the date range (rejecting clears it).
- **`campaign_status`** is on every article the app's own routes answer with, null without a Campaign, so that a screen can say that a scheduled article waits for a review. The list reads all of them in one query. The public Blog API does not have it.

**Text saved in two places**

- **`text_version`** is on every single article the app's own routes answer with: a hash of the text fields and the featured image, never of status, address or times. The list and the public Blog API do not have it.
- **`base_text_version`** on PATCH says which text the save changes. Compared under the row lock, only when text or image is sent: when the stored text is another one and the sent text is not already there, 409 `ARTICLE_CHANGED_ELSEWHERE` and the whole request is refused, its status and address too. Without the field nothing is compared.
- **History:** a save merges into the latest revision only when it has a base version, that revision came from such a save within ten minutes, and it holds the stored text. Every other edit (an agent, a write token, a save without a base version) gets a revision of its own that nothing merges into. The server remembers in memory which revision the editor is still writing to (`_open_revisions`), so a restart only starts a new revision, and there is no migration. A refusal writes nothing and makes it forget that revision, so that keeping one's own text afterwards does not remove the other text from the history. A stored text that the history misses is added before it is replaced.
- **Limit:** two tabs that both loaded the current text and save within ten minutes of each other, without a refusal, share a revision.

**Locks**

- **Order:** Campaign, then job, then article. Every route that publishes, schedules, hides, edits or deletes an article takes them with `lock_article` and reads the rows again, the public API too. An article deleted meanwhile is 404.
- **Slugs:** when two articles take the same slug at once, the second one gets the next number. A failure to make the article does not undo a finished social publish.

**Write tokens**

- By slug (`POST /public/v1/articles`) a token cannot overwrite an article written in the app: 409 `SLUG_CONFLICT_APP_ARTICLE`. By id it can change or take down every article of its Client, whatever its origin: a token learns ids only from its own answers, so naming one is on purpose, where two equal slugs can be chance. This was so for Campaign articles before. The API docs page says it.
- An article made with a write token (`origin` api) is a direct article, so it can be deleted while it was never published. DELETE through the public API hides it and takes its time away.

**Migration and release**

- **Backfill:** the Campaign's time goes to its article when a Blog trigger waits, also for a published, partly published or failed Campaign. When social and Blog both waited, the Campaign's time becomes that of its social job. A trigger left after somebody unscheduled (no time, no running job, Campaign approved or in review) is dropped. `first_published_at` is set only for published articles and for hidden ones with evidence that they were public. An article whose image differs from its Campaign's gets an "edit" revision.
- **Locks:** `lock_timeout` 10 s, all tables taken at once without waiting, tried again for up to 30 s. Both last for this migration's own transaction, so they hold with and without `transaction_per_migration`. With it, a later migration is no longer covered by this `lock_timeout`, and one that fails leaves this one applied: scheduled Blogs then wait until the new code starts.
- **Old code between migration and restart:** `take_over_from_old_release` runs at every start: it takes over Blog triggers the old code made and corrects `origin` and `first_published_at` of articles it wrote. Doing it again changes nothing, except that a Campaign article which lost its Campaign then reads as `api`, and so can be deleted in Blog while it was never published.
- **Downgrade loses times:** the old release has no place for the time of a direct article, for a Blog time beside a social one, nor for a Campaign that is no longer approved. Each is printed as `No longer scheduled: article ...`, and these articles stay hidden. Reasons, origins and first dates are lost as well.

**Agents:** a Blog scheduled on its own still cannot be moved or cancelled with the MCP tools (36-7).

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/routers tests/services tests/mcp tests/test_publish_catchup.py tests/test_client_dashboard.py tests/test_campaign_list.py tests/test_account_service.py tests/db/test_article_schedule_postgres.py tests/test_alembic_autogenerate_drift.py` -- expected: no failure that the baseline does not have
- The same file on Postgres, with `TEST_POSTGRES_URL` set to a local throwaway database that has the migrations: `.venv/Scripts/python -m pytest -q tests/db/test_article_schedule_postgres.py tests/mcp/test_publishing.py` -- expected: all pass. Locks, races, the Content list filters and the backfill run only there.
- `.venv/Scripts/alembic heads` -- expected: one head

## Suggested Review Order

**The rule**

- One way to publish an article by hand, under both locks
  [`articles.py:153`](../../backend/app/services/articles.py#L153)

- Approved text reaches a waiting article nobody edited
  [`articles.py:341`](../../backend/app/services/articles.py#L341)

- A blog that lost its time goes out with the posts
  [`articles.py:273`](../../backend/app/services/articles.py#L273)

**Time and status**

- Every status change takes the time away
  [`articles.py:218`](../../backend/app/db/repositories/articles.py#L218)

- The sweep that puts due articles live
  [`publish_articles.py:122`](../../backend/app/workers/publish_articles.py#L122)

- Publish, schedule and cancel routes
  [`articles.py:318`](../../backend/app/routers/articles.py#L318)

**Tests**

- Races and rules on Postgres
  [`test_article_schedule_postgres.py:237`](../../backend/tests/db/test_article_schedule_postgres.py#L237)
