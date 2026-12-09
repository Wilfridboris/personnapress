---
title: 'Batch 5: Dashboard summary (s16)'
type: 'feature'
created: '2026-12-08'
status: 'done'
baseline_revision: '4918c32'
baseline_commit: '4918c32'
review_loop_iteration: 0
stories: ['34-16']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['adds one read-only backend endpoint: no existing endpoint returns scheduled Campaigns in time order or published posts with their live link']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Dashboard renders the same `CampaignList` as the Content page, so it duplicates the full list and does not tell the user what to do now.

**Approach:** Replace the list with three sections for the active Client: **Needs review** (up to 5 Campaigns, link to Content filtered to Needs review), **Going out next** (the next 5 scheduled Campaigns with their time and platforms) and **Recent results** (the last 5 published posts with "View live"). A Client with no Campaigns sees the "No Campaigns yet." empty state with the Create choices inline. One new read-only endpoint, `GET /clients/{client_id}/dashboard`, returns all three in one request, because the Campaign list is ordered by creation date only and carries neither scheduled platforms nor permalinks.

## Boundaries & Constraints

**Always:**
- Kit section 3 (Dashboard row) and EXP Information Architecture are the design of record. Kit 4 copy: section empty "Nothing needs review." with "New Campaigns appear here when they are written."; whole-page empty "No Campaigns yet." with "Start from notes, media, a recording or a week plan." and `<CreateChoices />` (same as the Content empty state).
- **Backend endpoint** `GET /clients/{client_id}/dashboard` in `backend/app/routers/clients.py`, owner-checked like the other client routes (404 when the Client is missing or not the caller's). No migration, no write. Response:
  - `has_campaigns: bool`.
  - `needs_review: {items, total}`: Campaigns with `status = pending_approval` whose generation job is not pending or in progress, newest first, at most 5 items; `total` counts the same set. Items use `CampaignResponse` (with `generation_job_status`, `published_platforms`) so the frontend title and status helpers work unchanged.
  - `going_out_next`: at most 5 Campaigns with `scheduled_at` later than now (UTC), soonest first, excluding `published`, `failed` and `rejected`. Each item is `{campaign: CampaignResponse, scheduled_at, platforms: string[]}`; `platforms` comes from the existing `_scheduled_platforms` helper, with `[]` ("all connected") resolved to the Client's connected platforms and `None` returned as `[]`.
  - `recent_results`: at most 5 `campaign_posts` rows with `status = published`, newest `published_at` first (nulls last). Each item is `{campaign_id, campaign: <title fields>, platform, post_format, published_at, permalink}`; the title fields are the ones `CampaignTitleSource` reads (`blog_html`, the five post texts, `origin`).
  - Datetimes serialize the way the rest of the API does; the frontend parses them with `asUtcDate`.
- **Frontend:** `app/(app)/dashboard/page.tsx` keeps `PageHeader` "Dashboard" (no header action) and renders a new client component `components/dashboard/DashboardSummary.tsx` fed by `hooks/useDashboardSummary.ts` (`dashboardApi` in `lib/api.ts`, query key `["campaigns", clientId, "dashboard"]` so every existing Campaign invalidation refreshes it, `staleTime` 30s, enabled only with an active Client).
- Each section is a `<section aria-labelledby>` with an H2 and a list. Layout: Needs review full width, then Going out next and Recent results side by side from `lg`, stacked below.
  - **Needs review row:** Campaign title (`campaignListTitle`) linking to `/campaigns/{id}`, `StatusBadge` from `campaignDisplayStatus`. When `total > 5`, a link "See all {total} in Content" to `/campaigns?status=pending_approval`; with 5 or fewer there is no link (the rows are the whole set).
  - **Going out next row:** title link, time "Thu 18 Jun, 9:00 AM" in the browser zone (from `asUtcDate`), and one `PlatformIcon` per platform with the platform name as text for screen readers. Empty: "Nothing scheduled." with "Approved Campaigns you schedule appear here."
  - **Recent results row:** `PlatformIcon`, "{Platform} {Format}" using the existing platform and format labels (`FORMAT_LABELS`, Post for `feed`), Campaign title link, "Published Thu 18 Jun, 9:02 AM", and "View live" (`target="_blank" rel="noopener noreferrer"`, `ExternalLink` icon, accessible name "View live on {Platform}, opens in a new tab") only when `permalink` is set. Empty: "Nothing published yet." with "Published posts appear here with a link to the live post."
- States: loading uses kit skeletons inside one `SkeletonGroup label="Dashboard"`; a failed load shows `InlineAlert` (problem) "The Dashboard did not load." with "Try again" calling `refetch`; no active Client shows the existing "No client selected." empty state; `has_campaigns` false shows only the whole-page empty state (no section headings).
- `dashboard/loading.tsx` matches the new shape (header without action, three section blocks). `CampaignList`'s default `basePath` becomes `/campaigns` (the Dashboard no longer renders it).
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji; kit glossary names; icons from `lucide-react` only; kit components and tokens only.

**Ask First:** changing the Campaign list endpoint or its ordering; any migration; adding analytics metrics to Recent results.

**Never:** Content list redesign (s26); analytics charts or metrics; Campaign page changes; `npm run build`; new dependencies.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Many to review | 7 Campaigns pending approval | 5 rows; "See all 7 in Content" to `/campaigns?status=pending_approval` | |
| Writing | A pending_approval Campaign whose generation is in progress | Not in Needs review and not counted | |
| None to review | Campaigns exist, none pending | "Nothing needs review." inline in the section; other sections still render | |
| No Campaigns | Client with zero Campaigns | "No Campaigns yet." with the Create choices; no section headings | |
| Scheduled | 3 Campaigns scheduled, one in the past | 2 rows, soonest first, local time, platform icons | |
| All connected | Scheduled with platforms `[]` | Icons for the Client's connected platforms | |
| Published | LinkedIn Post with permalink, X Post without | Both rows; "View live" only on LinkedIn | |
| Other client | `GET /clients/{id}/dashboard` for another user's Client | 404 | |
| Load fails | Endpoint 500 | InlineAlert with "Try again" | refetch |
| No client | No active Client | "No client selected." | |

</frozen-after-approval>

## Code Map

- `backend/app/routers/clients.py`: new route; reuse `_scheduled_platforms` from `routers/campaigns.py` (move it to a shared helper if importing a private router function is awkward), `get_connections_for_client`, the `CampaignResponse` builder used by `GET /campaigns` (`routers/campaigns.py:314-390`, including `generation_job_status` and `published_platforms`).
- `backend/app/schemas/`: `DashboardResponse` and its item models next to `campaign.py`.
- `backend/tests/`: new `test_client_dashboard.py` covering the matrix rows (ownership, writing exclusion, ordering, limits, past schedules, `[]` platforms, nulls-last `published_at`).
- `frontend/lib/api.ts`, `lib/types.ts`: `dashboardApi.get(clientId)` and the response types.
- `frontend/hooks/useDashboardSummary.ts`, `components/dashboard/DashboardSummary.tsx` (and small row components if it grows past ~250 lines).
- `frontend/app/(app)/dashboard/page.tsx`, `loading.tsx`.
- `frontend/components/campaigns/CampaignList.tsx` default `basePath`; `__tests__/components/campaigns/CampaignList.test.tsx:501-506`.
- Reuse: `StatusBadge`, `EmptyState` (page and inline), `InlineAlert`, `Skeleton*`, `PlatformIcon`, `CreateChoices`, `campaignListTitle`, `campaignDisplayStatus`, `asUtcDate`, `FORMAT_LABELS`, the platform label map already used by `PlatformIcon` or the publish bar.

## Tasks & Acceptance

**Execution:**
- [x] Backend: schema, route, tests.
- [x] Frontend: api and types, hook, `DashboardSummary`, page, loading, `CampaignList` basePath.
- [x] Frontend tests: `__tests__/components/dashboard/DashboardSummary.test.tsx` for every matrix row that renders, plus the loading skeleton and the "View live" accessible name.
- [x] Run the guard tests (button, page-header, skeleton migration, glossary copy) and the full frontend and backend suites; lint shows no new errors.

**Acceptance Criteria:**
- Given 7 Campaigns needing review, when the Dashboard loads, then "Needs review" shows 5 and links to Content filtered to Needs review.
- Given no Campaigns, when the Dashboard loads, then it shows the empty state with the Create choices inline.
- Given scheduled Campaigns, when the Dashboard loads, then "Going out next" lists up to 5, soonest first, with local time and platforms.
- Given published posts, when the Dashboard loads, then "Recent results" lists the last 5 with "View live" where a link exists.

## Design Notes

- **Rows per Campaign in Going out next.** Scheduling is stored per Campaign (`Campaign.scheduled_at` plus a platform list), so one Campaign going to three platforms is one row with three icons, not three identical rows. The kit's "next 5 scheduled posts" reads as the next 5 scheduled Campaigns.
- **Recent results from `campaign_posts`.** `published_posts` covers only Facebook, Instagram, Threads and LinkedIn feed posts; `campaign_posts` carries the format, permalink and `published_at` for every leg the publish path records. The implementer checks which publish paths (X feed, Blog, GitHub) write a published `campaign_posts` row and reports any that do not; those are recorded in deferred work, not fixed here.
- `formatScheduledDetail` in `lib/status.ts` parses with `new Date(iso)`, which reads a naive UTC time as local. The Dashboard formats with `asUtcDate`; whether the shared helper should change is recorded in deferred work.

## Review Triage Log

### 2026-12-09 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 15 (high 0, medium 3, low 12)
- defer: 5 (publish paths that write no published `campaign_posts` row; `formatScheduledDetail` parses naive UTC as local and the Dashboard keeps its own copy; Campaigns needing an action other than review (Failed, Partly published, Approved and unscheduled, just past due) are not on the Dashboard, a product decision; "See all {total}" count vs the Content filter and clip-copy jobs; router importing another router's private helpers)
- reject: 3 (Recent results React key collision, the table is unique on campaign, platform and format; old `/dashboard?status=` links, none left in the app and the onboarding `?nudge=true` is unused; Dashboard cache corrupted by list-shaped updaters, nothing calls `setQueryData` or `setQueriesData` on Campaign keys)
- medium patches: approve, reject, cancel schedule, Plan My Week approve and clip-to-Campaign now invalidate `["campaigns"]`, and the Dashboard refetches every 60 s and on focus; stored platform lists are filtered by current connections; a saved active Client that no longer exists is replaced or cleared, and a 404 is not retried.
- low patches: one bulk query for scheduled jobs (APScheduler fallback only for older jobs); Blog-only schedules show "Blog" (with a BookOpen icon in `PlatformIcon`); clip-only origin rule for model values; import order; stricter SQL tests (no LIMIT on the count, OR-grouped Writing rule, both client scopes); error alert above stale data; skeleton instead of a blank area when paused; "Refresh the page to try again." on the clients-failed alert; only http(s) permalinks become "View live"; two-line title clamp; "Create" action under "Nothing needs review." (kit 4); behaviour-based loading test.

## Suggested Review Order

**The endpoint**

- Entry point: owner check, then the three sections in one request.
  [`clients.py:239`](../../../../backend/app/routers/clients.py#L239)

- Needs review excludes Campaigns still being written (newest generation job).
  [`dashboard.py:49`](../../../../backend/app/db/repositories/dashboard.py#L49)

- Going out next: future schedules, soonest first.
  [`dashboard.py:72`](../../../../backend/app/db/repositories/dashboard.py#L72)

- Recent results: published legs, newest first, nulls last, scoped on both tables.
  [`dashboard.py:87`](../../../../backend/app/db/repositories/dashboard.py#L87)

- Platforms: one jobs query, Blog-only detection, current connections.
  [`dashboard.py:153`](../../../../backend/app/db/repositories/dashboard.py#L153)

**The page**

- Entry point: states (no client, loading, error, empty) then the three sections.
  [`DashboardSummary.tsx:225`](../../../../frontend/components/dashboard/DashboardSummary.tsx#L225)

- Needs review rows and the "See all" link.
  [`DashboardSummary.tsx:83`](../../../../frontend/components/dashboard/DashboardSummary.tsx#L83)

- Recent results row with the safe "View live" link.
  [`DashboardSummary.tsx:168`](../../../../frontend/components/dashboard/DashboardSummary.tsx#L168)

- Query options: refetch interval, focus refetch, no retry on 404.
  [`useDashboardSummary.ts:12`](../../../../frontend/hooks/useDashboardSummary.ts#L12)

**Keeping it fresh**

- Approve, reject and cancel schedule invalidate the Campaign views.
  [`approval-panel.tsx:687`](../../../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L687)

- A saved Client that no longer exists is replaced or cleared.
  [`AppShell.tsx:66`](../../../../frontend/components/layout/AppShell.tsx#L66)

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes.
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- expected: pass.
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.
