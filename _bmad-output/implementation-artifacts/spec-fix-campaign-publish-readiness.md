---
title: 'Campaign publish footer and sections follow each platform format'
type: 'bugfix'
created: '2026-12-02'
status: 'done'
baseline_commit: 'c29c79e954e4d0dd896a6824c16279b344fd36be'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** On the Campaign review page:
- The publish chips judge every platform by its Feed rule. A valid Instagram Reel is blocked by "Requires a featured image", while X and LinkedIn get no check at all.
- Headless Blog disappears when the Client has no social connections.
- X and LinkedIn sections vanish on social-only campaigns when their text is empty, so their format cannot be changed.
- A false "Instagram will be skipped" warning shows on every campaign.
- "Publish now" sends platforms that the backend will skip, then leaves for /dashboard.
- "Schedule" omits the platform list when all are selected (so not-ready platforms run and are skipped), jumps to /calendar, and the scheduled view never says which platforms will publish.

These are UX review items 2, 7, 8, 9, 11 and 23.

**Approach:** Add one readiness helper per platform that matches the backend publish rules for the leg's format, and use it for chip state, the reason text and the initial selection. Key section visibility on the leg existing, not on drafted text. Show the chip row whenever Headless Blog is available, and stay on the Campaign page after publishing or scheduling. Store the scheduled platforms on the scheduled job and return them with the Campaign, so the scheduled view can list them.

## Boundaries & Constraints

**Always:**
- The helper mirrors `dispatch_publish` exactly: non-Feed legs use the leg's `publish_ready` and `validation`; Feed legs use the per-platform fallback listed in Design Notes.
- Reason text is short sentence case, with no em dashes, double dashes or emojis, and icons only from lucide-react.
- Disabled chips are never selected or sent in `platforms`.

**Ask First:** any backend change to `validate_post`, `validate_campaign_for_publish` or `dispatch_publish`.

**Never:**
- No Media tray or destination-card redesign (review section 4).
- No change to scheduling semantics beyond excluding not-ready platforms and always sending the explicit list.
- No new API endpoints, no migration (use the existing `jobs.result` JSONB).
- Headless Blog scheduling is unchanged.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error Handling |
|---|---|---|---|
| IG Reel, no featured image | IG leg `reel`, video chosen, `valid: true` | IG chip enabled and preselected | N/A |
| IG Reel, no video | leg `reel`, `valid: false` | chip disabled; reason = first `validation.messages` entry | N/A |
| IG Feed, no image | leg `feed`, `image_url` null | chip disabled: "Needs a featured image" | N/A |
| X Feed, empty text | social-only, `x_post` empty | X section still shown with FormatSelector; X chip disabled: "Needs post text" | N/A |
| No connections, blog campaign | 0 connections | Headless chip shown and publishable; inline "Connect a platform" link | N/A |
| No connections, social-only | 0 connections, no headless | only the "Connect a platform" CTA | N/A |
| Publish completes | job `complete` | stays on page, data refreshed, skipped toast still shown | 422 keeps the existing error toast |
| Schedule, all ready selected | 2 ready of 3 connected | request sends `platforms: ["instagram","linkedin"]`; stays on page; scheduled view lists "Instagram Reel, LinkedIn Video" | 422 keeps the error toast |
| Scheduled before this change | job has no stored platforms, APScheduler args `[]` | scheduled view says "All connected platforms" | APScheduler lookup failure reads as `null`, view shows the date only |

</frozen-after-approval>

## Code Map

All of the following are under `frontend/` unless marked otherwise.

- `app/(app)/campaigns/[id]/approval-panel.tsx` -- the publish footer.
  - Chips are rendered twice: `:1012-1046` (desktop) and `:1384-1418` (mobile).
  - The initial selection `setSelectedPlatforms(new Set(allDestinations))` appears at `:468`, `:528` and `:542`.
  - `clientHasPlatforms` is set at `:435`, `:495` and `:610`, and the CTA branch is at `:985-994`.
  - `handlePublishNow` is at `:657-687`.
  - `router.push("/dashboard")` is at `:676` and `:832`.
  - `handleHeadlessPublish` (`:752-769`) and `isHeadlessPublishing` (`:366`) are dead code.
  - `postFormatsKey` is already used at `:551`.
- `hooks/useCampaignPostFormats.ts` -- per-leg state: `post_format`, `publish_ready`, `validation`, `media_refs`. Types are in `lib/types.ts:310-342`.
- `components/campaigns/SocialPostEditors.tsx` -- section visibility at `:368-372`, which lacks a `linkedinIsMedia` check and a leg-exists check. The false Instagram warning is at `:761-765`.
- `app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- duplicated X/LinkedIn visibility at `:131`, `:143` and `:378-379`. Connections are fetched at `:94-104`. `imageUrl` is `null` for normal campaigns at `:381`.
- `app/(app)/campaigns/[id]/approval-panel.tsx` scheduling -- `handleConfirmSchedule` (`:718-750`) omits the list when all are selected and pushes `/calendar`; the scheduled view is at `:891-950` (date plus Reschedule and Cancel schedule); the picker is at `:1109` and `:1610` with `confirmLabel="Confirm schedule"`.
- `backend/app/routers/publishing.py` -- `schedule_campaign_publish` (`:1576`; `create_job` around `:1630`, `scheduler.add_job` args `[job_id, campaign_id, platforms]`) and `reschedule_campaign_publish` (`:1714`; reads APScheduler args at `:1757-1763`).
- `backend/app/db/repositories/jobs.py:89` `get_scheduled_job` -- the pending `scheduled_publish` row. `Job.result` is JSONB (`models.py:267`); the worker merges `targets` into it (`workers/publish.py:193`), so a stored key survives.
- `backend/app/schemas/campaign.py:116` `CampaignDetailResponse`, built by `GET /campaigns/{id}` (`routers/campaigns.py:370-398`).
- `components/campaigns/PublishReadiness.tsx:32` -- reference for how leg verdicts are read. Read only.
- `backend/app/services/publishing.py` -- read only. Feed fallback rules in `dispatch_publish`: X `~6528`, LinkedIn `:6600`, Instagram `:6668-6673`, Facebook `:6705`, Threads `:6731`.
- Tests:
  - `__tests__/app/campaigns/ApprovalPanel.test.tsx`: `:283` covers the CTA and `:333` covers `/dashboard`.
  - `__tests__/app/campaigns/ApprovalGateClient.test.tsx:150-151`.
  - `__tests__/components/SocialPostEditors.test.tsx`: `:313-326` and `:604-627` (`:625` asserts the old hide behaviour).

## Tasks & Acceptance

**Execution:**
- [x] `frontend/lib/publishReadiness.ts` (new) -- export `platformReadiness(platform, leg, campaign) -> {ready, reason}` following the Design Notes rules; headless is always ready -- one source for chip state.
- [x] `frontend/__tests__/lib/publishReadiness.test.ts` (new) -- cover every matrix row plus each platform's Feed rule.
- [x] `approval-panel.tsx`:
  - Load `useCampaignPostFormats` and use the helper in both chip blocks and both helper-text blocks.
  - Exclude not-ready platforms from all three initial selections.
  - Show the CTA only when `availablePlatforms.length === 0`; otherwise render the chips with an inline connect link.
  - Replace both `/dashboard` pushes with `router.refresh()`.
  - Delete the dead headless handler and its state.
  - Apply the footer layout in Design Notes (format on each chip, the "needs" list with section links, count and button label, per-platform results).
- [x] `SocialPostEditors.tsx` -- give each platform section a stable `id` (`post-x`, `post-linkedin`, `post-instagram`, `post-facebook`, `post-threads`) so the "Edit X post" links can scroll to it.
- [x] `SocialPostEditors.tsx` -- show X and LinkedIn when `!readOnly` and their format state exists, and add `linkedinIsMedia`. Add a `hasFeaturedImage` prop for the Instagram Feed warning and keep `imageUrl` for the preview.
- [x] `ApprovalGateClient.tsx` -- make `:131`, `:143` and `:378-379` follow the same leg-exists rule, and pass `hasFeaturedImage={!!campaign.image_url}`.
- [x] `backend/app/routers/publishing.py` -- on schedule and reschedule, store the list on the job as `result["scheduled_platforms"]` (`[]` means all connected) -- the page can read it without APScheduler.
- [x] `backend/app/schemas/campaign.py` and `backend/app/routers/campaigns.py` -- add `scheduled_platforms: Optional[list[str]]` to `CampaignDetailResponse`. Fill it from the pending scheduled job's `result`; for older jobs, fall back to the APScheduler args; if both fail, return `None`.
- [x] `backend/tests/test_publishing_router.py` (or the closest schedule test file) -- the schedule and reschedule endpoints store the list; GET returns it, `[]` and `None` cases included.
- [x] `approval-panel.tsx` scheduling:
  - `handleConfirmSchedule` always sends the selected ready platforms.
  - The picker label is "Schedule 2 platforms" or "Schedule Headless Blog".
  - After confirming, stay on the page (`router.refresh()`) and invalidate the campaign query.
  - The scheduled view reads "Scheduled for {date}" with the platform and format list ("All connected platforms" for `[]`), a "View in calendar" link, and Reschedule and Cancel schedule as today.
- [x] `frontend/lib/types.ts` -- add `scheduled_platforms?: string[] | null` to the campaign detail type.
- [x] Update the existing tests listed in the Code Map to the new behaviour.

**Acceptance Criteria:**
- Given a social-only campaign with an approved Instagram Reel leg that has its video, when the footer renders, then the Instagram chip is enabled and selected, and Publish now sends `instagram`.
- Given a platform the backend would skip, when Publish now is clicked, then that platform is not in the request.
- Given publishing completes, when the job finishes, then the URL is still `/campaigns/{id}` and the footer lists each sent platform with Published, Skipped or Failed.
- Given a scheduled Campaign, when the page loads, then the footer lists the platforms that will publish, and reschedule keeps the same list.
- Given a not-ready chip, when a screen reader focuses it, then its name includes the reason, and the visible "needs" line links to that platform's section.

## Design Notes

Feed fallback, where the platform has no leg or its leg is `feed`. Each rule must match `dispatch_publish`.

| Platform | Ready when | Otherwise |
|---|---|---|
| X | `x_post` is set | "Needs post text" |
| LinkedIn | `linkedin_post` is set | "Needs post text" |
| Instagram | `image_url` is set and (`instagram_caption` or `linkedin_post`) is set | "Needs a featured image" or "Needs a caption" |
| Facebook | `facebook_post` or `linkedin_post` is set | "Needs post text" |
| Threads | `threads_post` or `x_post` is set | "Needs post text" |

A non-Feed leg is ready when `publish_ready !== false && validation?.valid !== false`. Its reason is `validation.messages[0] ?? "Not ready to publish yet"`.

**Footer layout.** Keep the Paper Style tokens and the existing `DestinationChip`.

Chips:
- Each chip shows the platform and its format in mono, for example "Instagram Reel".
- A ready chip that is selected keeps today's look: highlighter fill, ink border, check icon.
- A not-ready chip has a dashed border, an `AlertCircle` icon and graphite text, and cannot be toggled. Its reason is visible text, not only a `title` tooltip.

The "needs" list sits under the chips, with one line per not-ready platform, for example "X needs post text. Edit X post". The link scrolls to `#post-{platform}`. It replaces the four separate helper paragraphs.

Action row:
- The left side shows a count, for example "2 of 5 selected".
- The primary button names its target: "Publish to Headless Blog" for one destination, or "Publish to 2 platforms". It reads "Publishing..." while it runs.
- When no social account is connected but Headless Blog is available, a line under the chips reads "No social accounts connected yet. Connect a platform".

During and after publishing, the footer replaces the chips with one row per sent platform.
- Each row shows the platform and format, plus a status: Publishing, Published, Skipped (with its reason) or Failed.
- The rows come from the job result (`error_details` JSON) when the job ends. Video legs show `publish_activity` while the job runs.
- No "View post" links yet: the API returns no post URL. That belongs to the Content list work.
- Keep the success toast short: "Published to 2 platforms".

## Verification

**Commands:**
- `cd frontend && npx vitest run` -- expected: all pass
- `cd backend && .venv/Scripts/python -m pytest tests/test_publishing_router.py -q` -- expected: all pass
- `cd frontend && npx tsc --noEmit` -- expected: no errors
- `cd frontend && npm run lint` -- expected: no new errors

**Manual checks:**
- In the local app, a social-only campaign with an Instagram Reel shows an enabled Instagram chip, and the X section is visible with empty text.

## Suggested Review Order

**Readiness rules**

- Entry point: one helper decides each platform's chip state, mirroring `dispatch_publish`.
  [`publishReadiness.ts:56`](../../frontend/lib/publishReadiness.ts#L56)

- Legs load against the effective status, so verdicts never fall back to Feed rules.
  [`approval-panel.tsx:506`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L506)

- Only ready, selected platforms are ever sent or scheduled.
  [`approval-panel.tsx:546`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L546)

**Publish footer**

- One shared chip row, needs list, count and button for approved and republish modes.
  [`approval-panel.tsx:1174`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L1174)

- Publish now stays on the page and keeps per-platform rows, Headless Blog included.
  [`approval-panel.tsx:798`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L798)

- Job results map to Published, Already published, Skipped or Failed.
  [`approval-panel.tsx:233`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L233)

- Result rows rendered after publishing.
  [`approval-panel.tsx:1120`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L1120)

**Scheduling**

- Explicit ready list, social first then the blog, stays on the page.
  [`approval-panel.tsx:889`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L889)

- Scheduled view lists platforms and warns about any no longer ready.
  [`approval-panel.tsx:1302`](../../frontend/app/(app)/campaigns/%5Bid%5D/approval-panel.tsx#L1302)

- The platform list is stored on the job's existing JSONB result; no migration.
  [`jobs.py:92`](../../backend/app/db/repositories/jobs.py#L92)

- Schedule and reschedule write the list; a failed lookup never widens it.
  [`publishing.py:1770`](../../backend/app/routers/publishing.py#L1770)

- Catch-up after a lost scheduler entry honours the stored list.
  [`publish_catchup.py:75`](../../backend/app/workers/publish_catchup.py#L75)

- Campaign detail returns the list; only the scheduler lookup is guarded.
  [`campaigns.py:372`](../../backend/app/routers/campaigns.py#L372)

**Section visibility**

- X and LinkedIn sections follow leg existence while editable.
  [`SocialPostEditors.tsx:377`](../../frontend/components/campaigns/SocialPostEditors.tsx#L377)

- Same rule for the page's tabs; post formats fetched only when needed.
  [`ApprovalGateClient.tsx:137`](../../frontend/app/(app)/campaigns/%5Bid%5D/ApprovalGateClient.tsx#L137)

**Peripherals**

- Roadmap approval stores an all-connected list on its jobs.
  [`roadmaps.py:353`](../../backend/app/routers/roadmaps.py#L353)

- Readiness unit tests covering every matrix row.
  [`publishReadiness.test.ts`](../../frontend/__tests__/lib/publishReadiness.test.ts)

- Schedule, reschedule and detail tests.
  [`test_schedule_publish.py`](../../backend/tests/routers/test_schedule_publish.py)
