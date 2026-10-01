---
title: 'Per-platform Post Format selection with one active format enforcement'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
baseline_commit: '3f1458c10e1d5de3fa14411676bc11b7b909f85f'
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A Campaign publishes one implicit Feed shape per platform. Epic 27's rich formats (X Poll, X Thread) need a user-chosen Post Format per platform, but nothing lets a user pick one or guarantees a platform holds exactly one active format.

**Approach:** Add a per-platform Post Format selector to the composer/Approval Gate. Persist the choice by updating the single `campaign_posts` row for each `(campaign, platform)` in place, so one active format is enforced structurally with no new column or migration. Offer only platform-valid formats (Phase 1: X gets Feed/Poll/Thread; every other platform stays Feed-only; default Feed everywhere).

## Boundaries & Constraints

**Always:**
- Exactly one `campaign_posts` row per `(campaign_id, platform)`; selecting a format updates that row's `post_format`, never inserts a second row. A platform with no row reads as `feed`.
- Valid-formats-per-platform lives in one backend module and reaches the frontend via an endpoint; the selector never hardcodes its own list.
- Frontend fetches state and options client-side via TanStack Query; server components do auth/session only.
- Format is locked once that platform's `campaign_posts.status == published` (API rejects, UI disables).
- Copy carries no em-dashes, double-dashes, emoji, or exclamation marks (Paper Style).

**Ask First:**
- Any schema change (new column, migration, altered unique key). The design is no-migration; if you think one is required, HALT.

**Never:**
- No Thread/Poll content editors, generation, pre-publish validation, or publish steps (27.7-27.10).
- No touching publish paths, `derive_campaign_status`, dual-write, or the feed-scoped drift metric.
- No formats beyond Phase 1 (no reel/story/carousel/video/document selectable).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Behavior | Error Handling |
|----------|--------------|-------------------|----------------|
| Select Thread for X | X post pending, format feed | Single row updated `post_format=thread`, content reset `{}`; 200 returns state | N/A |
| Default read | Platform has no row | GET returns `post_format=feed` + available_formats | N/A |
| Invalid format | Select `poll` for instagram | No write; 422 "Poll is not available for Instagram." | Reject |
| Locked after publish | Platform post `published`, select thread | No write; 409 "Format cannot change after publishing." | Reject |
| Unconnected platform | Platform not in client's connections | 400/404 plain message; no row created | Reject |
| feed→thread→feed | Repeated selection on X | Still one row for (campaign, x); no duplicates | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py` -- `CampaignPost` L328-398, unique key `(campaign_id, platform, post_format)` L340-345; `PostFormat` L52-60; `CampaignPostStatus` L63-66; `Platform` L25-35 (social: x, linkedin, instagram, facebook_page, threads).
- `backend/app/db/repositories/campaign_posts.py` -- `upsert_campaign_post` L15-78 conflicts on the 3-col key, so it would INSERT a second row on format switch; do not use it for switching. Add `set_post_format` alongside `get_campaign_post` L81, `list_campaign_posts_for_campaign` L151.
- `backend/app/schemas/content_schemas.py` -- `CONTENT_SCHEMAS`/`validate_content` L110-131 (feed/thread/poll). Not read at selection time.
- `backend/app/db/repositories/platform_connections.py` -- `get_connections_for_client` L9-15 to list the client's connected platforms.
- `backend/app/routers/campaigns.py` -- add the two routes here; reuse the ownership guard from `get_campaign_by_id` L234 / `patch_campaign` L273.
- `backend/app/schemas/campaign.py` -- L21-87; add the request/state/list schemas.
- `frontend/components/campaigns/SocialPostEditors.tsx` -- per-platform sections (X ~L290); label style `text-xs font-mono uppercase tracking-widest text-graphite` L215. Mount selector above each platform; replace the X feed textarea with a note when its format != feed.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` L1178-1211 -- reuse this radiogroup pattern: `role=radiogroup`/`radio`, selected `bg-[#FFF1B8] border-[#111111] shadow-[4px_4px_0px_#111111]`, Enter/Space handlers.
- `frontend/components/ui/PlatformIcon.tsx` -- `PlatformIcon` + BRAND_COLORS for the selector heading.
- `frontend/lib/api.ts` -- `campaignsApi` L110-181; add `getPostFormats`/`setPostFormat`.
- `frontend/lib/types.ts` -- `Platform` L17, `Campaign` L200-230; add `PostFormat` + `CampaignPostFormatState`.
- `frontend/hooks/useCampaigns.ts` -- query-key convention to mirror in a new hook.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/post_formats.py` -- NEW single source of truth: `VALID_FORMATS_BY_PLATFORM` (x: [feed, poll, thread]; linkedin/instagram/facebook_page/threads: [feed]), plus `available_formats(platform)` and `is_format_valid(platform, post_format)`; non-social platforms return `[]`.
- [x] `backend/app/db/repositories/campaign_posts.py` -- add `set_post_format(session, campaign_id, client_id, platform, post_format, commit=True)`: load rows for `(campaign_id, platform)`; none -> insert one with `content={}`; one -> update `post_format` and reset `content={}` when it changed (preserve `media_refs`); several -> keep one, delete extras; never downgrade a `published` row.
- [x] `backend/app/schemas/campaign.py` -- add `SetPostFormatRequest {post_format}`, `CampaignPostFormatState {platform, post_format, available_formats, locked}`, `CampaignPostFormatsResponse {posts}`.
- [x] `backend/app/routers/campaigns.py` -- add `GET /campaigns/{id}/post-formats` (per connected social platform: active format defaulting to feed, available_formats, locked) and `PATCH /campaigns/{id}/post-formats/{platform}` (validate ownership, connected, `is_format_valid`, not locked; call `set_post_format`; return updated state).
- [x] `backend/tests/` -- NEW module covering the I/O matrix (single-row switch, default-feed, invalid-format, locked, unconnected, feed→thread→feed no duplicates).
- [x] `frontend/lib/types.ts` -- add `PostFormat` union and `CampaignPostFormatState`.
- [x] `frontend/lib/api.ts` -- add `campaignsApi.getPostFormats(id)` and `setPostFormat(id, platform, post_format)`.
- [x] `frontend/hooks/useCampaignPostFormats.ts` -- NEW TanStack Query hook: query keyed `["campaign-post-formats", campaignId]` + mutation invalidating it.
- [x] `frontend/components/campaigns/FormatSelector.tsx` -- NEW Paper-style radiogroup, rendered only when `available_formats.length > 1`, disabled when `locked`, labels "Feed"/"Poll"/"Thread".
- [x] `frontend/components/campaigns/SocialPostEditors.tsx` -- mount `FormatSelector` per platform; when a platform's active format is not feed, replace its feed textarea with a short plain note that content is drafted in the next step.

**Acceptance Criteria:**
- Given a Campaign in editing/approval with X connected, when the composer renders, then X offers Feed/Poll/Thread (data via TanStack Query) and other platforms default to Feed with no extra formats.
- Given a user selects Thread for X, when state is re-read, then the single `(campaign, x)` row has `post_format=thread` and no second row exists.
- Given X already has an active format, when another is selected, then it replaces the active one rather than duplicating.
- Given a platform's post is published, when a format change is attempted, then the API rejects with a plain message and the UI control is disabled.
- Given any selector surface, when copy is inspected, then no em-dashes, double-dashes, or emoji appear.

## Design Notes

Post-publish policy (the epic's documented decision): a platform's Post Format is immutable once that platform's `campaign_posts.status == published`, because the format shaped already-published content and changing it would orphan that content. Enforced in `set_post_format` (no downgrade of a published row) and the PATCH route (409), reflected by disabling the control.

One-active-format is structural, not a new constraint: the 27.1 backfill created one feed row per `(campaign, platform)`, and `set_post_format` preserves that cardinality by mutating in place and deleting strays, so no migration is needed. Selection ignores content shape (sets `content={}`); generation is 27.7 and validation is 27.8. Feed editing still flows through legacy per-platform columns, so resetting `content` loses no feed text. Do the UI work through the `/web-uiux-architect` skill, mirroring the existing Paper-Style radiogroup rather than inventing a new control.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/ -k post_format -q` -- expected: new selection tests pass, no regressions.
- `cd frontend && npm run build` -- expected: type-checks and builds clean.

**Manual checks:**
- Approval Gate with X connected: X shows Feed/Poll/Thread; selecting Thread hides the X feed textarea and shows the note; reload preserves it; Instagram shows no selector and stays Feed; after publish the X selector is disabled.

## Suggested Review Order

**Enforcement core (one active format, never orphan published)**

- Entry point: the repo function that mutates the single row in place and keeps a published leg frozen.
  [`campaign_posts.py:98`](../../backend/app/db/repositories/campaign_posts.py#L98)
- The published-stray safeguard: keep the published row as survivor, delete only non-published strays (review patch).
  [`campaign_posts.py:153`](../../backend/app/db/repositories/campaign_posts.py#L153)

**Valid-formats source of truth**

- Single backend allow-list; X gets feed/poll/thread, others feed-only, non-social empty.
  [`post_formats.py:15`](../../backend/app/services/post_formats.py#L15)

**API surface (read state, set format, enforce lock)**

- Lock predicate: a leg is immutable once published.
  [`campaigns.py:573`](../../backend/app/routers/campaigns.py#L573)
- GET returns per connected social platform, defaulting absent rows to feed.
  [`campaigns.py:580`](../../backend/app/routers/campaigns.py#L580)
- PATCH validates ownership/connection/format/lock, then delegates; lock now checks any published leg (review patch).
  [`campaigns.py:681`](../../backend/app/routers/campaigns.py#L681)
- Request/response shapes.
  [`campaign.py:105`](../../backend/app/schemas/campaign.py#L105)

**Frontend binding (client-side fetch, selector, non-feed handling)**

- Format state fetched via TanStack Query; X textarea hidden with a note when non-feed.
  [`SocialPostEditors.tsx:258`](../../frontend/components/campaigns/SocialPostEditors.tsx#L258)
- Paper-Style radiogroup; renders only with >1 format, disabled when locked.
  [`FormatSelector.tsx:35`](../../frontend/components/campaigns/FormatSelector.tsx#L35)
- Query + mutation hook keyed per campaign.
  [`useCampaignPostFormats.ts:9`](../../frontend/hooks/useCampaignPostFormats.ts#L9)
- API client methods and shared PostFormat type.
  [`api.ts:181`](../../frontend/lib/api.ts#L181)

**Tests (last)**

- Backend matrix + published-stray safeguard.
  [`test_post_format_selection.py:1`](../../backend/tests/services/test_post_format_selection.py#L1)
- Non-feed textarea hiding and format-change error toast.
  [`SocialPostEditors.test.tsx:290`](../../frontend/__tests__/components/SocialPostEditors.test.tsx#L290)
- Standalone selector behavior and copy discipline.
  [`FormatSelector.test.tsx:1`](../../frontend/__tests__/components/FormatSelector.test.tsx#L1)
