---
title: 'Batch 9: Lists (s25, s26, s27, s28)'
type: 'feature'
created: '2026-12-11'
status: 'done'
baseline_revision: 'd86f040'
baseline_commit: 'd86f040'
review_loop_iteration: 0
stories: ['34-25', '34-26', '34-27', '34-28']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b08-save-and-publish.md'
warnings: ['implementer A builds the backend first; then B (Content), C (Calendar) and D (Blog and Clips) run in parallel on disjoint files', 'no migration', 'no sign-off checkpoint in this batch']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Content list shows each Campaign's current connections instead of where it actually went, has no thumbnail, source, per-post state, live links or search, and filters only by stored status. The Calendar places published Campaigns by `updated_at`, drops everything past 100, hides Campaigns waiting for review and labels entries without platforms. The Blog list has no thumbnail, live link or search, and the Clips library shows recordings without thumbnails or links to the Campaigns their clips went into.

**Approach:** **s25** extends the Campaign list API with publish time, source, per-post chips, thumbnail, filters, search and a date range. **s26** rebuilds the Content rows on the kit. **s27** places Calendar entries per post at their real time and adds a Waiting for review list and a platform filter. **s28** adds thumbnails, live links and search to the Blog list, and thumbnails and Campaign links to the Clips library.

## Boundaries & Constraints

**Always:**
- Kit 2.2, 2.3, 2.5, 2.6, 4.3 and 4.14 are the design of record for labels, empty-state copy and thumbnails.
- **Backend (implementer A)**
  - `GET /campaigns` list rows gain:
    - `published_at`: the first publish time, the earliest `CampaignPost.published_at` (which keeps the original time on republish), falling back to the earliest successful publish job `completed_at` for Campaigns with no post rows (blog-only). None when never published. Not `updated_at`.
    - `source`: `clip` when `origin.type == "clip"`, `plan` when `roadmap_id` is set, `media` when `origin.type == "media"` (reserved for s29), otherwise `notes`.
    - `posts[]`: one entry per included post that exists or is published: `platform`, `post_format`, `status` (`pending|published|failed`), `permalink`, `published_at`, `scheduled_at` (the Campaign's when that platform is in the scheduled run). Published rows list only platforms they actually went to, never current connections. Loaded in bulk, not per Campaign.
    - `thumbnail`: `{kind, url, alt, duration_seconds}` from the featured image (`image_url`), else the first image media item by position, else the first video (kind video, no url, its duration), else None.
    - `title`: the same derived title the frontend uses today (`campaignListTitle`), computed server side.
  - Filters, all optional and combined with AND, scoped to the owner and `client_id`:
    - `status`: display keys `needs_review`, `approved` (no future schedule), `scheduled`, `published`, `partially_published`, `failed`, `rejected`, `writing` (comma list). `needs_review` excludes Campaigns still being written, with the Dashboard's rule, and clip-copy jobs count as writing. Stored statuses are still accepted for older callers.
    - `platform` (has a post or publish result on it), `post_format`, `source`.
    - `q`: case-insensitive match over the blog text, notes and every post text (Boris, 2026-12-11), with `%` and `_` escaped.
    - `from` and `to` (ISO): Campaigns with a post published or scheduled in the range, for the Calendar.
  - Ordering `created_at desc, id desc` (stable pages); `per_page` stays capped at 100.
  - `GET /articles` gains `q` (title search), `featured_image_url`, `featured_image_alt` and `live_url`: the WordPress, WordPress.com or Webflow permalink recorded for the article's Campaign, else None (Boris, 2026-12-11). Stable ordering.
  - The recordings list gains `campaigns: [{id, title}]` (Campaigns its clips are in, at most 3, plus `campaign_count`).
  - Frontend types in `lib/types.ts`, `lib/api.ts` params and `lib/clipping/recordingsApi.ts` follow. Tests for every field, filter and the s25 acceptance cases; update existing list test fixtures for the new queries.
- **s26 Content (implementer B)**: `components/campaigns/CampaignList.tsx`, `app/(app)/campaigns/page.tsx`, `hooks/useCampaigns.ts`.
  - Each row is a kit `Card` (interactive) with a `CardLink` on the title to the Campaign page; `MediaThumb sm` from `thumbnail` (image, video tile with duration, or a placeholder tile); the `StatusBadge` from `campaignDisplayStatus`; the source line ("From notes", "From media", "From a clip", "Plan My Week", the last linking to the week plan); one chip per post ("Instagram Reel, Published") with its `PlatformIcon`; the time ("Published Thu 18 Jun, 9:02 AM" from `published_at`, or "Scheduled Thu 18 Jun, 9:00 AM", else "Created 3 Dec"); a "View live" link per published post with a permalink ("View live on Instagram, opens in a new tab"), raised above the stretched link. Revoice, Retry and the week plan link stay, also raised.
  - Filters on one row: status (kit 2.2 options: All, Needs review, Approved, Scheduled, Published, Partly published, Failed, Rejected), platform, format, source, and a search field (debounced 300 ms). All live in the URL; changing any resets to page 1. Status uses the kit `ChoiceGroup` segmented (scrolls on narrow screens); the others are labelled native selects styled with tokens.
  - 20 per page with Previous, "Page 2 of 3" and Next as kit Buttons; no infinite scroll. `SkeletonRow` while loading; kit `InlineAlert` on error.
  - Empty: kit 4.3 Content copy with Create choices when nothing exists; "No Campaigns match these filters." with "Clear filters" otherwise.
  - Tab order per row: title link, then each raised control and "View live" link in visual order.
- **s27 Calendar (implementer C)**: `components/calendar/ContentCalendar.tsx`, `hooks/useCalendarCampaigns.ts`, `app/(app)/calendar/page.tsx`.
  - Fetch the visible month with `from` and `to` and page through until all are loaded (no 100 cap); key includes the month.
  - One entry per post: published posts at their `published_at`, scheduled posts at their `scheduled_at`, in the viewer's time zone via `asUtcDate`. Entry shows the platform icon, "Instagram Reel" and the time. Its accessible name: "Spring launch, Instagram Reel, published 9:02 AM" or "scheduled 9:00 AM". Blog-only Campaigns get one "Blog" entry.
  - Day cell label: "June 17, 2026, 2 posts" ("no posts"); mobile day strip the same with the weekday.
  - "Waiting for review": a list beside the month on desktop and under it on mobile, with every Campaign in `needs_review` or `partially_published` for the Client (all pages), each linking to its Campaign page with its badge and, when it has a time, "Scheduled Thu 18 Jun, 9:00 AM". Held Campaigns (Needs review with a time) also appear faint on their day with a "Needs review" badge.
  - Platform filter (kit `ChoiceGroup`, All plus connected platforms) applied to entries and the review list; kept in the URL with the month. Prev and next month update the URL.
  - Empty month: kit 4.3 Calendar copy. Fix the month-grid memo lint error.
- **s28 Blog and Clips (implementer D)**: `app/(app)/blog/blog-list.tsx`, `components/clipping/library/ClipsLibrary.tsx`, `lib/clipping/library.ts`.
  - Blog rows: kit `Card` with `CardLink`, `MediaThumb sm` of the featured image (placeholder tile when none), title, `StatusBadge` article, published or updated date, and "View live" from `live_url` only when published and present. Search field (title, debounced, in the URL); 20 per page with the kit Buttons pagination; `SkeletonRow` with thumbnails.
  - Clips library rows: kit `Card`, `MediaThumb sm` video tile with the recording duration, the recording `StatusBadge` from `recordingDisplayStatus`, and "In a Campaign: {title}" links for each Campaign (plus "and 2 more" when `campaign_count` exceeds the list). Replace the local `BUTTON`/`TONE` maps with kit Button and StatusBadge; loading uses `SkeletonRow`.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji, glossary names (never "draft"), `lucide-react` icons, kit components and tokens, guard tests pass.

**Ask First:** any migration; a Content bulk action; changing what counts as a Campaign title.

**Never:** drag to reschedule; clip studio steps (s41, s42); the Dashboard; `npm run build`; new dependencies.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Publish time | Published Tuesday, edited Friday | `published_at` Tuesday; Calendar and row show Tuesday | |
| Filters | platform=instagram, status=partially_published | Only matching Campaigns of the active Client | Other owner's client 403 |
| Clip source | Clip-origin Campaign | `source` "clip", row "From a clip" | |
| Truthful chips | Went only to X, LinkedIn connected later | Row shows one X chip | |
| Pages | 45 Campaigns | 20 shown, "Page 1 of 3" | |
| Search | q "spring" | Campaigns with "spring" in any text | `%` matched literally |
| Big month | 130 posts in June | All render | |
| Review list | Two in Needs review | Both in "Waiting for review" | |
| Blog live | Published article with a WordPress permalink | Thumbnail and "View live"; hidden article shows "Hidden", no link | |
| Clip link | Clip in "Spring launch" | "In a Campaign: Spring launch" links to it | |

</frozen-after-approval>

## Code Map

- Backend: `routers/campaigns.py` (`list_campaigns` :349, `build_campaign_responses` :394, `_scheduled_platforms` :438), `schemas/campaign.py` (`CampaignResponse` :59, origin validator :102, `CampaignListResponse` :141), `db/repositories/jobs.py` (`get_published_platforms_for_campaigns` :207), `db/repositories/dashboard.py` (`_latest_generation_status` :37, `needs_review_filter` :49, `scheduled_jobs_by_campaign` :153), `db/repositories/campaign_posts.py`, `models.py` (`Campaign` :178, `PublishedPost` :325, `CampaignPost` :343, `MediaItem` :415, `Clip` :709), `services/articles.py:48` (`_extract_title`), `services/clipping/clip_copy.py` (`clip_copy_generation` jobs), `routers/articles.py:71`, `schemas/article.py:67`, `db/repositories/articles.py:52`, `routers/recordings` list and `schemas/recording.py:90`.
- Frontend: `components/campaigns/CampaignList.tsx` (filters :21, rows :142, pagination :236), `hooks/useCampaigns.ts`, `lib/api.ts:137`, `components/calendar/ContentCalendar.tsx` (placement :37, entries :67, mobile :334, grid :427, empty :502, memo :272-290), `hooks/useCalendarCampaigns.ts`, `app/(app)/blog/blog-list.tsx`, `components/clipping/library/ClipsLibrary.tsx` (:29, :276, :330), `lib/clipping/library.ts:87`, `components/dashboard/DashboardSummary.tsx` (`formatDashboardTime` :36, `safePermalink` :49, `ResultRow` :168, reusable), `lib/status.ts`, `lib/formatHint` (`FORMAT_LABELS`), `components/ui/` (Card and CardLink, MediaThumb, EmptyState, SkeletonRow, ChoiceGroup, Field, Button).
- Tests: `backend/tests/routers/test_campaigns.py:52-245` (ordered `execute.side_effect`), `backend/tests/test_campaigns_router.py:1790`, `backend/tests/test_client_dashboard.py` (SQL-text pattern), `frontend/__tests__/components/campaigns/CampaignList.test.tsx`, `__tests__/components/calendar/ContentCalendar.test.tsx`, `__tests__/app/blog/BlogList.test.tsx`, `__tests__/components/clipping/ClipsArea.test.tsx`, guards in `__tests__/components/ui/` and `__tests__/lib/status-migration.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] A: list fields, filters, search, range, stable order, article fields and search, recording Campaign links, types, tests.
- [x] B: s26 Content rows, filters, search, pagination, states, tests.
- [x] C: s27 Calendar per-post entries, range fetch, review list, platform filter, labels, tests.
- [x] D: s28 Blog list and Clips library, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**Acceptance Criteria:**
- Given a Campaign published Tuesday and edited Friday, when listed, then `published_at` is Tuesday's publish time and the Calendar places its posts on Tuesday.
- Given filters platform=instagram and status=partially_published, when listed, then only matching Campaigns for the active Client return.
- Given a published Campaign that went only to X, when the Client has since connected LinkedIn, then its row shows only an X chip.
- Given keyboard focus on a row, when Tab moves, then the title link and each "View live" link are reachable in order.
- Given more than 100 Campaigns in a month, when the Calendar loads, then all posts in that month render.
- Given a clip used by a Campaign, when the library loads, then "In a Campaign: Spring launch" links to that Campaign page.

## Design Notes

- **First publish time** comes from `CampaignPost.published_at` because `PublishedPost.published_at` is overwritten on republish.
- **Videos have no poster** on the server, so video thumbnails are the kit's Play tile with the duration.
- **Source "media"** is reserved now so s29 only has to set `origin.type = "media"`.
- **Deferred items closed here:** Calendar publish time and Waiting for review (UX item 18); Calendar accessible labels; Calendar memo lint error; Content Needs review aligned with the Dashboard and clip-copy jobs counted as writing (b05).

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

## Design Notes (build)

- **Blog permalinks were never stored.** The WordPress and WordPress.com publish calls dropped the returned URL, so `_remember_blog_link` (services/publishing.py) now writes it to the publish job's `result["permalinks"]` and commits at once. No migration. Webflow returns an item id, not a URL, so Webflow has no "View live" (deferred); articles published before this change have no link (deferred).
- **Legacy Campaigns** with no `campaign_posts` rows get feed posts built from their publish results, so the Calendar shows them per platform instead of as "Blog".
- **Platform filter** also matches the platforms in a Campaign's scheduled run (empty list means every connected platform).
- **Content rows** drop the old "No image" chip (the thumbnail covers it) and the badge time detail (the time line already says it). A pending post left out of the scheduled run reads "Approved".
- **Calendar** day cells show 3 entries plus "{n} more" (expands in place); a month or review list that hits the 100-page fetch limit shows an info alert. The review list reads "Held until approved." on held Campaigns.
- **Title cap** counts UTF-16 units like the frontend; a cap that would split an emoji drops the half instead of sending a lone surrogate. Shared cases in `backend/tests/fixtures/campaign_title_cases.json`.

## Review Triage Log

Three reviews (blind, edge-case hunter, acceptance auditor). 40 patches, 2 defers, 6 rejects.

- **High (patched):** `needs_review` dropped every Campaign with no generation job (clip, Plan My Week) because a NULL latest status made `NOT (...)` NULL; now NULL counts as not writing and every non-writing key excludes writing Campaigns. Real-Postgres filter tests added (`tests/db/test_campaign_list_postgres.py`).
- **Medium (patched):** format filter used a different row rule than the chips; search matched JSON keys, raw HTML tags and missed clip titles; `published_at` and the range used different rules; past schedule on Approved still read Scheduled; legacy Campaigns showed as Blog; blog-platform filter never matched unpublished Campaigns; `LIKE` on `error_details`; blog link lost on a later rollback, untested through dispatch; `live_url` returned for hidden articles; stale debounced search reverted other filters; page past the end said "match these filters" and "Page 5 of 3"; Calendar fetch had no dedupe or truncation signal; years before 1970; no Try again on Calendar errors; filter-emptied month; unbounded day cells; held review items read Scheduled; hook wiring untested; removed failed-client-load test.
- **Low (patched):** surrogate entities in titles; UTF-16 cap parity; unbounded `page`; `campaigns_by_recording` loaded whole Campaign rows; Dashboard computed unused titles; search `maxLength`; `router.replace` for search; brittle execute mocks; Clips thumb both labelled and hidden; big-month test timeout.
- **Deferred:** Webflow live URL (needs the site domain); live links for articles published before this batch (needs a backfill).
- **Rejected:** Blog status filter and a recording filter on Content (not in scope); badge time detail and "No image" chip (deliberate, above); review list beside the month only from 1024px (the 768 to 1023px grid stacks it, acceptable); shared debounce constant (cosmetic).

## Suggested Review Order

1. `backend/app/services/campaign_list.py` (filters, row details) and `campaign_title.py`.
2. `backend/app/services/publishing.py` `_remember_blog_link`, `db/repositories/articles.py` live URLs, `db/repositories/clips.py` Campaign links.
3. `frontend/components/campaigns/CampaignRow.tsx`, `ContentFilters.tsx`, `CampaignList.tsx`, `lib/contentList.ts`.
4. `frontend/lib/calendarEntries.ts`, `hooks/useCalendarCampaigns.ts`, `components/calendar/ContentCalendar.tsx`, `ReviewList.tsx`.
5. `frontend/app/(app)/blog/blog-list.tsx`, `articleList.ts`, `components/clipping/library/ClipsLibrary.tsx`.

## Verification Results (2026-12-11)

- Backend: 4368 passed, 51 skipped (the 6 new real-Postgres filter tests skip without `TEST_POSTGRES_URL`; not yet run against Postgres).
- `npx tsc --noEmit`: clean.
- Full `npx vitest run`: 2514/2515; the one failure was the new 130-post Calendar test timing out under load. It passes alone and now has a 20 s timeout (33/33).
- eslint on touched files: 0 errors, 1 warning.
- Not checked in a browser.
