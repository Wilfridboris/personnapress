---
title: 'Plan My Week: fix what is broken'
type: 'bugfix'
created: '2026-12-02'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Plan My Week loses or ignores user input and can schedule the wrong things:
- "Save settings" saves nothing.
- Blog title, Facebook and Instagram edits are dropped.
- After approval, the review page keeps polling and offers Approve again.
- An image upload can blank the page.
- Times show in the wrong zone, and the preview days differ from the real ones.
- Approve can run twice, or on an unfinished plan.
- Approve publishes every post to every connected account.

**Approach:** Wire the existing endpoints, guard approve with a conditional update, give every scheduled post explicit platforms, return the real schedule as a preview, and parse server times as UTC. Visual changes are limited to what each fix needs; the screen redesign is spec 2 (deferred-work.md).

## Boundaries & Constraints

**Always:**
- **Platforms:** each social campaign publishes only to its own platform (`facebook` maps to `facebook_page`). The blog campaign publishes only to the client's connected blog destinations, never to social accounts.
- **Approve:** one conditional `UPDATE roadmaps SET status='approved' WHERE id=:id AND status='ready'`, checked by rowcount, before any job is created. If no row changes, send a 409:
  - `ALREADY_APPROVED` when the plan is approved;
  - `ROADMAP_NOT_READY` otherwise.
- **No slot in the past:** a computed slot earlier than now plus 5 minutes moves to now plus 5 minutes. Jobs get `misfire_grace_time=3600`.
- **One schedule:** the preview and approve use the same function, the same campaign order (`created_at`, then `id`) and the same exclusions.
- **Times:** server datetimes are naive UTC. The frontend parses them through one shared helper and shows local time.
- **Copy:** sentence case. No em dashes, double dashes or emojis. Never "please" or "successfully".

**Ask First:**
- Any DB migration. Boris chose none.
- A blog campaign that would need social targets.

**Never:**
- Storing plan counts on `Roadmap`.
- Changing the generation prompts or the image priority.
- Redesigning the grid or the footer (spec 2).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Save settings | Panel changed, Save | PATCH roadmap-config with the mapped config; "Saved" shown; client query updated | "We could not save your settings. Try again." |
| Save while generating | Client has a pending or generating roadmap | 409 `PLAN_GENERATING` | "Settings apply to your next plan. Wait until this one is ready." |
| Blog title | New title on a pending blog | H1 text replaced (escaped), HTML sanitised, card shows it | Empty title: 422, "Enter a title." |
| FB or IG edit | Text saved | Persisted, as for X and LinkedIn | N/A |
| Approve twice | Two concurrent requests | One schedules; the other gets 409 | N/A |
| Approve early | Status pending, generating or failed | 409, no jobs created | "This plan is not ready yet." |
| Revisit approved plan | status approved | Polling stops; posts shown; footer reads "This plan is scheduled." with "Open calendar" | N/A |
| Upload when approved | Image added on a card | Posts stay listed | N/A |
| Approve on Monday 10:00 UTC | Slots at 08:00 and 09:00 today | Those slots run at about 10:05 | N/A |

</frozen-after-approval>

## Code Map

- **`frontend/components/roadmap/PlanMyWeekClient.tsx`**
  - `handlePanelSave` :287-290 only closes the panel.
  - Mapping rules: same as `handleSubmit` :271-276.
  - Config loads from `["client", id]` :146-151, applied at :182-198. The invalidate pattern is at `components/clients/ClientDetail.tsx:144`.
  - The quota copy at :494-503 is wrong. It promises "the first N posts" and says "this month".
- **`frontend/lib/api.ts`** :474-524 `roadmapsApi`
  - `patchConfig` :497 is unused.
  - `approve` :492-496 is typed `{status}`, but the server returns `{scheduled_count, excluded_count}` (`roadmaps.py:49-51`).
- **`frontend/lib/types.ts`**: `RoadmapConfig` :372-379; the status union at :402 lacks `approved`.
- **`frontend/components/roadmap/RoadmapReviewClient.tsx`**
  - Polling :38-41.
  - `populatedRef` :49,54 is set only on ready.
  - `handleUpdateCampaign` :85-89: `(prev ?? [])` turns the list into `[]`.
  - The empty-plan message is at :161-163.
- **`frontend/components/roadmap/StickyApproveFooter.tsx`**: redirect :34-36, raw error :64-66, button :71.
- **`frontend/components/roadmap/PostEditPanel.tsx`**: blog edits are local only (:69-73), and the textarea is hidden for blogs (:140). Facebook and Instagram are at :76-84.
- **`frontend/components/roadmap/WeekGrid.tsx`**: `getDayIndex` :35-40 parses as local time; the round-robin fallback is at :84-89.
- **`frontend/components/roadmap/PostCard.tsx`**: `formatScheduledTime` :38-47; the card shows `blog_title` at :181.
- **`frontend/components/calendar/ContentCalendar.tsx`**: `asUtcDate` :35-38 is not exported. `approval-panel.tsx:1337,1373` repeats it inline.
- **`backend/app/routers/roadmaps.py`**
  - `_next_monday` :54-57.
  - `blog_title` regex :127-134.
  - GET :242 has no ORDER BY (:260-262).
  - approve :294: the only check is :318, there is no lock at :311-313, and the exclusions are at :321-328.
  - Jobs are created with platforms `[]` at :353 and :370.
  - `add_job` :367-373 has no grace time. Copy `misfire_grace_time=3600` from `publishing.py:1657`.
- **`backend/app/services/roadmap.py`**: `distribute_schedule` :323-380, fixed UTC hours :298-308.
- **`backend/app/services/publishing.py`**
  - `[]` means every connection (:6396, :6420-6427).
  - The Threads fallback is at :6347.
  - Use these to tell blog destinations from social platforms.
- **`backend/app/routers/campaigns.py`**
  - `_PATCHABLE_FIELDS` :112 has only blog, X and LinkedIn; `_TEXT_FIELD_PLATFORMS` :114.
  - PATCH :442: the status rule is at :462, sanitising at :477-479. BeautifulSoup is already imported.
  - Schema: `CampaignPatch` at `schemas/campaign.py:21`.
- **`backend/app/routers/clients.py`**: PATCH roadmap-config :505-545.
- **Conditional update with rowcount:** `campaign_posts.py:566`, `platform_connections.py:71`.
- **Tests:**
  - `tests/routers/test_schedule_publish.py:715` (mock db, `_make_job` :42, `_future_dt` :51). Its assertion of `[]` at :751-752 must change.
  - `tests/services/test_roadmap_distribute.py` (`_campaign` :15).
  - `tests/test_campaigns_router.py:412`.
  - `__tests__/components/roadmap/WeekGrid.test.tsx` (`makeCampaign` :47, `renderGrid` :65).

## Tasks & Acceptance

**Execution:**
- [ ] `backend/app/routers/roadmaps.py`, `services/roadmap.py`
  - Add the guarded approve with explicit per-campaign platforms, the no-past-slot rule and the grace time.
  - GET orders campaigns by created_at, then id. For a ready roadmap it fills `scheduled_for` from `distribute_schedule`, run over non-rejected campaigns with the same now.
- [ ] `backend/app/routers/campaigns.py`, `schemas/campaign.py`
  - Optional `blog_title` that rewrites the first H1 (or inserts one), then sanitises.
  - Add the Facebook, Instagram and Threads text fields to the patchable sets.
- [ ] `backend/app/routers/clients.py` -- 409 `PLAN_GENERATING` while the client has a pending or generating roadmap.
- [ ] `frontend/lib/utcDate.ts` -- the shared `asUtcDate`. Use it in ContentCalendar, approval-panel, WeekGrid and PostCard.
- [ ] `frontend/lib/types.ts`, `lib/api.ts` -- add the `approved` status, fix the `approve` return type, add `blog_title` to the patch type.
- [ ] `PlanMyWeekClient.tsx`
  - Make Save async with Saved, error and 409 states.
  - Correct the quota copy: "N of your posts will include a generated image. You have N left this cycle."
- [ ] `RoadmapReviewClient.tsx`, `StickyApproveFooter.tsx`
  - Stop polling on approved and populate the posts from the server.
  - Make updates fall back to the server list.
  - Show the read-only scheduled footer, and map the 409 codes to copy.
- [ ] `PostEditPanel.tsx` -- add a blog title input (label "Title") saved through PATCH `blog_title`.
- [ ] Tests:
  - Backend: every matrix row, the per-campaign platforms (social post to its own platform only; blog post to blog destinations only; X post not to Threads), the preview equals the scheduled times, and the 409 on config.
  - Frontend: `asUtcDate`, Save, approved revisit, upload on an approved plan, the title edit.

**Acceptance Criteria:**
- Given a ready plan with nothing removed, when it is approved, then every post's scheduled time equals the preview time shown before approval.
- Given a plan with LinkedIn only and a blog, when it publishes, then no post reaches X, Threads, Facebook or Instagram.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest tests/routers tests/services/test_roadmap_distribute.py tests/services/test_roadmap_generation.py tests/test_campaigns_router.py -q` -- all pass
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- no new failures
- `cd frontend && npx vitest run __tests__/components/roadmap __tests__/lib && npx tsc --noEmit` -- clean; lint clean on touched files

**Manual checks:**
- Scratch user: save settings and reload; edit a blog title; approve and revisit; check the times in local zone. Never publish to real accounts. Inspect the job args in the DB.
