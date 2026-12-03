---
title: 'Plan My Week: schedule posts in the client timezone'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_commit: '99d587a4bec57735f70dd122de9f24f5121e8baa'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Plan My Week slot hours are fixed UTC hours, so a user in America/New_York gets posts at 3:00 AM and 4:00 AM local time. The plan's "today", week rollover and the 23:00 cut-off are UTC too.

**Approach:** Store the browser's IANA zone on the client, inside the existing `clients.roadmap_config` JSON (no migration; Boris chose this, browser zone only, no picker). The schedule runs in that zone's wall-clock time and is converted to naive UTC for storage, the preview and APScheduler.

## Boundaries & Constraints

**Always:**
- **Zone source:** the frontend sends `Intl.DateTimeFormat().resolvedOptions().timeZone` as `timezone` on plan create and on Save settings. The server stores it as `roadmap_config["timezone"]`. A request without a zone keeps the stored one; a create or Save never wipes it.
- **Validation:** an unknown zone name (not loadable by `zoneinfo`) or one over 64 characters is a 422. A stored zone that no longer loads falls back to UTC.
- **No stored zone:** UTC, exactly today's behaviour.
- **Local rules:** the slot hours (X 8/12/17, blog and LinkedIn 9, Instagram 11, Facebook 14, the 3 hour stagger), the 23:00 cut-off, the next-day 08:00 restart, "today", the days left in the week and the coming-Monday rollover are all in the client zone. Create's default week start is the next Monday on or after the client's local today.
- **DST:** a local wall time converts with `zoneinfo` (fold 0), so 09:00 is 09:00 local on both sides of a change.
- **Kept invariants, checked on the UTC result:** no post earlier than now plus 5 minutes; two posts never share a minute.
- **One schedule:** `_plan` loads the client's zone itself, so the GET preview and approve use the same zone and give the same times.
- **Storage:** `scheduled_at`, job times and `scheduled_for` stay naive UTC; `week_start_date` is the client's local Monday. Frontend display keeps `asUtcDate` and `planDates.ts`.
- **Copy:** no em dashes, double dashes or emojis; icons from lucide only.

**Ask First:** any DB migration; a zone picker in the UI.

**Never:** changing slot hours, platform order or the image priority; reading the zone from request headers; touching other schedulers (single-post scheduling, calendar).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| New York plan | Zone America/New_York, week of Mon 7 Dec 2026, approved before it | LinkedIn 09:00 EST = 14:00 UTC; X 08:00 EST = 13:00 UTC | N/A |
| No zone stored | Old client | Same times as today (UTC) | N/A |
| Local Sunday night | NY, Sun 13 Dec 22:00 EST (Mon 03:00 UTC), week of 7 Dec | Week not over (local Sunday): passed slots move to the next free times from 22:05 EST, cut-off 23:00 EST, then Monday 08:00 EST | N/A |
| Spring forward | NY plan week Mon 8 to Sun 14 Mar 2027 | Mon 09:00 = 14:00 UTC; Sun 09:00 = 13:00 UTC | N/A |
| Fall back | NY plan week Mon 1 to Sun 7 Nov 2027 | Mon 09:00 = 13:00 UTC; Sun 09:00 = 14:00 UTC | N/A |
| Create late Monday | NY, Mon 7 Dec 21:00 EST (Tue 02:00 UTC), no week given | `week_start_date` 2026-12-07 | N/A |
| Bad zone | `timezone: "Mars/Base"` | Nothing saved | 422 |
| Save without zone | PATCH body has no `timezone` | Counts saved; stored zone kept | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/services/roadmap.py` :299-494 -- `_X_TIMES`, `_BASE_HOURS`, `_LAST_HOUR`, `_OVERFLOW_START_HOUR`, `effective_week_start` :334, `_next_free_slot` :354, `distribute_schedule` :378. All work on naive datetimes; run them on local wall time, convert at the end.
- `backend/app/routers/roadmaps.py` -- `RoadmapCreateRequest` (~:70), `create_roadmap` :310 (config overwrite :330, `ref_date` :340 uses UTC date), `_plan` :214 (no client loaded; `get_client` is already imported), GET :388, approve :455/:473 (`now = utcnow()` is naive UTC).
- `backend/app/routers/clients.py` :511-575 -- `RoadmapConfigRequest`, `patch_roadmap_config` replaces the whole dict at :564.
- `frontend/components/roadmap/PlanMyWeekClient.tsx` :290-340 -- `toRoadmapConfig`, `handleSubmit`, `handlePanelSave`.
- `frontend/lib/api.ts` :480-503 -- `roadmapsApi.create`, `patchConfig`. `frontend/lib/types.ts` :372 `RoadmapConfig`.
- `frontend/lib/utcDate.ts` -- shared time helpers; place for the browser-zone helper.
- Tests: `backend/tests/services/test_roadmap_distribute.py` (UTC cases :260+ must keep passing), `backend/tests/routers/test_roadmap_approve.py`, `frontend/__tests__/components/roadmap/PlanMyWeekClient.test.tsx` (:94-145 assert the PATCH body).
- `backend/requirements.txt` -- no `tzdata`; Windows needs it for `zoneinfo`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/roadmap.py` -- add `load_zone(name) -> ZoneInfo | None` and `client_zone(client) -> ZoneInfo` (UTC fallback); give `effective_week_start` and `distribute_schedule` a `tz` parameter (default UTC) that converts `now` to local wall time, runs the existing rules unchanged, then converts each slot to naive UTC and re-checks the two UTC invariants -- one place owns the zone math.
- [x] `backend/app/routers/roadmaps.py` -- optional validated `timezone` on create, kept in the config upsert; local-today default week start; `_plan` loads the client zone and passes it to both functions.
- [x] `backend/app/routers/clients.py` -- optional validated `timezone` on `RoadmapConfigRequest`; keep the stored zone when absent.
- [x] `backend/requirements.txt` -- add `tzdata`.
- [x] `frontend/lib/utcDate.ts`, `frontend/lib/api.ts`, `frontend/lib/types.ts`, `PlanMyWeekClient.tsx` -- `browserTimeZone()` (undefined on failure), optional `timezone` in both requests and in `RoadmapConfig`, sent on create and Save.
- [x] Tests -- one unit test per matrix row (service and routers), plus frontend tests that create and Save send the zone.

**Acceptance Criteria:**
- Given a ready plan for a New York client, when the review page loads and the plan is then approved, then the preview times equal the scheduled times and none is before 08:00 local.
- Given the existing UTC test suite, when it runs with no zone, then it passes unchanged.

## Verification

**Commands:**
- `cd backend && python -m pytest -q` -- expected: all pass.
- `cd frontend && npx vitest run && npx tsc --noEmit` -- expected: all pass, no type errors.

**Manual checks:**
- Local browser in America/New_York: Save settings on Plan My Week (stores the zone), open a ready plan's review page without approving; the first posts show between 8:00 AM and 11:00 PM local. Never approve on local-test@personpress.com (real brand accounts).

## Suggested Review Order

**Zone math in the schedule**

- Entry point: local wall-time schedule, converted to naive UTC, then the two UTC invariants re-checked.
  [`roadmap.py:472`](../../backend/app/services/roadmap.py#L472)
- The unchanged rules now run on local wall time.
  [`roadmap.py:525`](../../backend/app/services/roadmap.py#L525)
- Week rollover uses the client's local today.
  [`roadmap.py:426`](../../backend/app/services/roadmap.py#L426)
- Fold 0 conversion; DST only matters outside the 08:00 to 23:00 slots.
  [`roadmap.py:414`](../../backend/app/services/roadmap.py#L414)

**Where the zone comes from**

- Only canonical IANA names load (wrong case refused, Windows tzdata pitfall).
  [`roadmap.py:351`](../../backend/app/services/roadmap.py#L351)
- Stored zone or UTC; "UTC" names take the exact UTC path.
  [`roadmap.py:391`](../../backend/app/services/roadmap.py#L391)
- One merge keeps a valid stored zone when a request sends none.
  [`roadmap.py:379`](../../backend/app/services/roadmap.py#L379)
- One shared validator type for both request models.
  [`roadmap.py:372`](../../backend/app/services/roadmap.py#L372)

**Routers**

- Preview and approve share `_plan`, which loads the client zone once.
  [`roadmaps.py:229`](../../backend/app/routers/roadmaps.py#L229)
- Create stores the zone and starts on the local Monday.
  [`roadmaps.py:339`](../../backend/app/routers/roadmaps.py#L339)
- Save settings stores or keeps the zone.
  [`clients.py:567`](../../backend/app/routers/clients.py#L567)

**Frontend**

- A 422 on a sent zone retries once without it, so an odd browser zone never blocks.
  [`PlanMyWeekClient.tsx:164`](../../frontend/components/roadmap/PlanMyWeekClient.tsx#L164)
- The zone key is present only when the browser reports one.
  [`PlanMyWeekClient.tsx:154`](../../frontend/components/roadmap/PlanMyWeekClient.tsx#L154)
- Browser zone helper; "Etc/Unknown" counts as none.
  [`utcDate.ts:28`](../../frontend/lib/utcDate.ts#L28)

**Tests and config**

- Matrix rows, DST weeks, Auckland, Kolkata and the local cut-off.
  [`test_roadmap_timezone.py:31`](../../backend/tests/services/test_roadmap_timezone.py#L31)
- Router rows: create week start, keep zone, 422, preview equals approve.
  [`test_roadmap_timezone.py:64`](../../backend/tests/routers/test_roadmap_timezone.py#L64)
- Pinned zone data for Windows dev and slim installs.
  [`requirements.txt:72`](../../backend/requirements.txt#L72)
