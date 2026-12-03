---
title: 'Plan My Week: screens that fit and explain'
type: 'feature'
created: '2026-12-02'
status: 'done'
baseline_commit: 'db4d9e40a1db654a79a98368650c52285f8b595b'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Plan My Week screens mislead and overflow:
- Progress always says LinkedIn and X.
- The 7-column grid needs 1,260 px in a 928 px page.
- Remove lives only in the browser.
- Posts with no time appear on invented days.
- Scheduling gives no summary.
- Controls are too small or silent for screen readers.

**Approach:** Build progress from the plan settings, lay the week out as one row per day, and persist Remove as a reject with a restore endpoint behind an Undo toast. Summarise the real preview on the schedule bar, and fix accessibility and naming. Builds on spec-plan-my-week-fixes.md (052653d).

## Boundaries & Constraints

**Always:**
- **Paper Style:**
  - Colours: paper #F9F9F6, ink #111111, graphite #555555, border #E5E5E5, highlighter #FFF1B8, danger #8B0000, success #2E4F2E.
  - Type: Playfair headings, Inter body, JetBrains Mono labels.
  - Shapes: square corners, with the 4px ink shadow on the primary button only.
- **Icons:** lucide only. Motion in CSS only.
- **Remove:**
  - Remove = `POST /campaigns/{id}/reject`, then refetch the plan.
  - Undo and Restore = the new `POST /campaigns/{id}/restore`.
  - The preview and the summary update from the refetch.
  - Remove only on `pending_approval` posts of a `ready` plan.
- **Times:** all times come from `scheduled_for` through `asUtcDate`, shown in local time. Never claim a fixed hour.
- **Touch and announcements:**
  - Every control has a target of at least 44 px and a name that includes the platform where there is one.
  - Errors use `role="alert"`; status lines use `role="status"`.
- **Copy:** sentence case. No em dashes, double dashes or emojis. Never "please" or "successfully". The product name "Plan My Week" stays; "Roadmap" leaves the copy.

**Ask First:**
- Changing the AppShell width.
- Any DB migration.
- Changing the scheduling rules.

**Never:**
- Framer Motion.
- New platforms or formats.
- Touching approve's targets or the schedule algorithm.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Progress | Config: LinkedIn 3, X 0, blog on, images off | Lines "Writing your blog article" and "Writing 3 LinkedIn posts" only. Each line is checked when its lane has that many posts with text. | N/A |
| Grid fits | 928 px content | One row per day, Monday to Sunday. Cards wrap. No sideways scroll at 375 px or 1280 px. | N/A |
| Later date | A slot on the next Monday | An extra dated row after Sunday | N/A |
| No time | `scheduled_for` null on a waiting post | "Not scheduled" group: "Connect an account or blog to schedule these." | N/A |
| Remove | Pending post on a ready plan | Rejected on the server; toast "Post removed" with Undo (8 s, pauses on hover or focus); "Removed (1)" group with Restore | "We could not remove this post. Try again." |
| Undo or Restore | Rejected post, plan ready | Back to `pending_approval`; preview recomputed | 409 if the plan is not ready: "This plan is already scheduled." |
| No Remove | Published, failed, or plan approved | No Remove button | N/A |
| Summary | 5 LinkedIn and 7 X with times | "12 posts: 5 LinkedIn, 7 X. Mon 7 Dec to Fri 11 Dec, first at 10:00 AM." Button "Schedule 12 posts". | N/A |
| Summary with gaps | 2 posts with no time | Adds "2 not scheduled." | N/A |
| Scheduled | Plan approved | "Scheduled. 12 posts go out Mon 7 Dec to Fri 11 Dec." plus "Open calendar" | N/A |

</frozen-after-approval>

## Code Map

- **`frontend/components/roadmap/RoadmapReviewClient.tsx`**
  - The progress messages are hardcoded at `buildMessages` :17-27; the progress render is at :95-114 (a cosmetic `TypewriterAnimation`).
  - `removedIds` :31, :75-85.
  - Copy to change: "Back to Roadmap" at :103, :124 and :154; :158; :161; :167.
  - Polling and the roadmap query live here. The client config comes from `clientsApi.get(...).roadmap_config` (`types.ts:399`).
- **`backend/app/services/roadmap.py`** :100-207: rows are committed before their text, so count only rows with text in their lane field.
- **`frontend/components/roadmap/WeekGrid.tsx`**
  - `getWeekDates` :18-25 and `getDayIndex` :36-41 use the weekday only.
  - The round-robin fallback is at :86-91.
  - The mobile accordion is at :186-239 (`useIsMobile`, `expandedDays` :95-111); the 7-column scroller is at :241-268.
  - The editor dialog at :271-337 stays.
- **`frontend/components/roadmap/PostCard.tsx`**
  - Platform labels: `getPlatformInfo` :18-37.
  - Badges at :145-157; add Removed.
  - `alt=""` at :204, :210 and :260.
  - Remove at :319-329.
- **`frontend/components/roadmap/StickyApproveFooter.tsx`**
  - `unscheduledMessage` :27-34.
  - `pendingCount` :85 is wrong: it counts posts that are not waiting.
  - Scheduled state :90-101, ready state :104-129, button :127.
  - `approve` is still sent `removedIds`; send `[]`.
- **`frontend/lib/stores/useUIStore.ts`** :5-19, :37-47 and **`frontend/components/ui/Toast.tsx`**:
  - Fixed 5 s timer at :43.
  - `role="alert"` on every toast at :49.
  - Tiny close button at :59-65; reuse `MODAL_CLOSE_BUTTON_CLASSES` from `Modal.tsx:78`.
  - Existing callers: `BlogEditor.tsx:103`, `ImagePanel.tsx:29`, `MediaItemsManager.tsx:100`. They must keep working.
- **`frontend/components/roadmap/PlanMyWeekClient.tsx`**
  - Toggle :44-90 (20 px).
  - Steppers :92-132: 28 px, labelled "Decrease" and "Increase".
  - Chevron :387-398.
  - Create error :627-631; Instagram warning :569-575.
  - Copy to change: :344, :348, :351, :358.
- **`frontend/components/roadmap/PostEditPanel.tsx`** :277-278: `saveError` has no role.
- **`frontend/components/roadmap/RoadmapListClient.tsx`**: copy at :57, :67 and :71.
- **`backend/app/routers/campaigns.py`**
  - `reject_campaign` :640-674 accepts `pending_approval` only.
  - `approve_campaign` :605-637 is the pattern for restore: ownership through `get_campaign` and `get_client`, then a 404.
- **`backend/app/routers/roadmaps.py`**: `CampaignSummary` :103-115, filled at :393-407. Add `image_alt`; GET already returns rejected posts, and the preview skips them.
- **Tests:**
  - `backend/tests/test_campaigns_router.py` :519-666 (`_make_client` :26, `_make_campaign` :33).
  - `__tests__/components/roadmap/`: the `WeekGrid.test.tsx` scroller and accordion tests are rewritten; `RoadmapReviewClient.test.tsx` stubs WeekGrid; `PostCardUtc.test.tsx` sets TZ; `PlanMyWeekClient.test.tsx`. No Toast test exists.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/routers/campaigns.py`
  - Add `POST /campaigns/{id}/restore`: owner only; `rejected` to `pending_approval`; clear `rejection_reason`.
  - 409 `PLAN_NOT_EDITABLE` when its roadmap is not `ready`. 400 when the post is not rejected.
  - Reject also gets 409 `PLAN_NOT_EDITABLE` for a plan post whose roadmap is not ready.
- [x] `backend/app/routers/roadmaps.py`, `frontend/lib/types.ts`, `lib/api.ts` -- add `image_alt` to the summary, plus `campaignsApi.restore` and `reject`.
- [x] `Toast.tsx`, `useUIStore.ts`
  - Optional `action {label, onClick}` and `duration`; `addToast` returns the id; `removeToast` is exported.
  - Pause on hover and focus.
  - `role="status"` except for errors; 44 px close button labelled "Dismiss".
- [x] `RoadmapReviewClient.tsx` -- progress lines from the config with real per-lane counts, using lucide `Check` and `Loader2`. Remove and Undo through the API; new copy.
- [x] `WeekGrid.tsx`
  - One row per local date. The week's 7 days always show, plus later dated rows, then "Not scheduled", then "Removed (N)" with Restore.
  - Drop the accordion and the scroller.
- [x] `PostCard.tsx` -- Remove only when allowed; Removed badge; alt text `image_alt`, or "Image for the {platform} post".
- [x] `StickyApproveFooter.tsx` -- the summary and the scheduled lines from the matrix; count only waiting posts that have a time; send an empty exclusion list.
- [x] `PlanMyWeekClient.tsx`, `PostEditPanel.tsx`, `RoadmapListClient.tsx`
  - Steppers 44 px, labelled "Fewer {platform} posts" and "More {platform} posts", with the value in a `role="status"`.
  - Chevron `aria-expanded` and `aria-controls`; Toggle hit area 44 px.
  - Alert roles; new copy.
- [x] Tests:
  - Backend: restore and reject guards.
  - Frontend: Toast action and pause; each matrix row; grid rows at 375 and 1280 px (no `scrollWidth` above `clientWidth` on the root); stepper names.

**Acceptance Criteria:**
- Given a removed post, when the page reloads, then it stays removed and the summary excludes it.
- Given keyboard only, when a user removes a post and presses Undo in the toast, then the post returns and focus goes back to its card.

## Design Notes

**Copy:**
- Review page: h1 "Review your week". Back link "Back to plans". Empty plan: "No posts were written for this plan."
- New page: h1 "Plan My Week".
- List page: h1 "Plan My Week". Errors read "We could not load your plans. Try again."

**Day rows:**
- A 96 px mono day label ("Mon 7 Dec") on the left.
- Cards 208 px wide in `flex flex-wrap gap-3`.
- A day with no posts shows "No posts" in graphite.
- Below 640 px the label stacks above the cards.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest tests/test_campaigns_router.py tests/routers -q` -- all pass
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- no new failures
- `cd frontend && npx vitest run __tests__/components && npx tsc --noEmit` -- clean; lint clean on touched files

**Manual checks:**
- Scratch user with a seeded ready plan (`scratchpad/seed_pmw.py`, no connections):
  - Check the grid at 1280 px and 375 px.
  - Remove, Undo, reload; Restore from "Removed".
  - Check the summary and keyboard focus.
  - Delete the scratch user afterwards.

## Suggested Review Order

**Remove and restore on the server**

- Entry point: the new restore endpoint and the plan-status refusal it shares with reject.
  [`campaigns.py:723`](../../backend/app/routers/campaigns.py#L723)
- Reject locks the plan row before checking that it is still ready.
  [`campaigns.py:653`](../../backend/app/routers/campaigns.py#L653)
- One refusal shape, with the plan status so the page can pick its copy.
  [`campaigns.py:607`](../../backend/app/routers/campaigns.py#L607)
- The plan summary now carries `image_alt`, `schedulable` and `client_id`.
  [`roadmaps.py:113`](../../backend/app/routers/roadmaps.py#L113)

**The review page**

- Progress lines built from the plan settings and real per-lane counts.
  [`RoadmapReviewClient.tsx:75`](../../frontend/components/roadmap/RoadmapReviewClient.tsx#L75)
- Remove, the Undo toast and where focus goes afterwards.
  [`RoadmapReviewClient.tsx:270`](../../frontend/components/roadmap/RoadmapReviewClient.tsx#L270)
- Undo and Restore, with focus back on the card after the refetch.
  [`RoadmapReviewClient.tsx:244`](../../frontend/components/roadmap/RoadmapReviewClient.tsx#L244)

**Layout and copy**

- Date labels, times and grouping shared by the grid and the footer.
  [`planDates.ts:8`](../../frontend/components/roadmap/planDates.ts#L8)
- One row per day, then later dates, "Not scheduled" and "Removed (N)".
  [`WeekGrid.tsx:150`](../../frontend/components/roadmap/WeekGrid.tsx#L150)
- Summary and button counted from schedulable posts only.
  [`StickyApproveFooter.tsx:75`](../../frontend/components/roadmap/StickyApproveFooter.tsx#L75)
- Remove shown only when allowed, and whether it came from a keyboard.
  [`PostCard.tsx:346`](../../frontend/components/roadmap/PostCard.tsx#L346)

**Toasts**

- Separate alert and status regions, the pause on hover or focus, and the action button.
  [`Toast.tsx:29`](../../frontend/components/ui/Toast.tsx#L29)

**Tests**

- Restore and reject guards.
  [`test_campaigns_router.py:2229`](../../backend/tests/test_campaigns_router.py#L2229)
- Toast action and pause.
  [`Toast.test.tsx`](../../frontend/__tests__/components/ui/Toast.test.tsx)
- Day rows and groups.
  [`WeekGrid.test.tsx`](../../frontend/__tests__/components/roadmap/WeekGrid.test.tsx)
