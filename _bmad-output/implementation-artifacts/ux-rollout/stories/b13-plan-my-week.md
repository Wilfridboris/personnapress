---
title: 'Batch 13: Plan My Week (s38, s39, s40)'
type: 'feature'
created: '2026-12-12'
status: 'done'
baseline_revision: '5ed3102'
baseline_commit: '5ed3102'
review_loop_iteration: 0
stories: ['34-38', '34-39', '34-40']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b07-destination-cards.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b12-account-and-onboarding.md'
warnings: ['three implementers in parallel on disjoint files: A (backend, types, api), B (s38 and s39 screens), C (s40 post card and edit panel)', 'no migration (Boris 2026-12-12: reuse Campaign storage)', 's40 changes what gets published: Boris browser checkpoint']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The week plan review needs about 1260 px inside a 1024 px content area, its edit drawer is hand-built (outside the kit Dialog), post badges are hand-rolled uppercase spans, the edit preview image has empty alt text, and "Schedule N posts" gives no summary of what goes where. Every week plan post is text plus one image: no format is shown and a video cannot be added.

**Approach:** Progress lines come only from the platforms the plan writes for. The week grid fits the page, with a list per day on narrow screens. The drawer moves to the kit Dialog sheet, badges to StatusBadge, images to MediaThumb, and the footer gains a summary line. Each post card shows its format, and the edit panel offers "Add a video" for Instagram and Facebook Reel and X and LinkedIn Video, reusing the Campaign video storage and fit rules. Approval checks each video and leaves an unfit post unscheduled with the reason.

## Boundaries & Constraints

**Always:**
- Kit only: Dialog `variant="sheet"`, StatusBadge (`domain="plan"` for the week plan, `domain="post"` for posts), MediaThumb with the alt rule, Button `disabledReason`, InlineAlert, Toast with Undo. Labels from the kit (section 2.4 Week plan: Writing, Needs review, Approved, Failed; posts use the Campaign mapping).
- Copy: no em-dash or double dash, no exclamation marks, no emoji, sentence case, lucide-react icons only, brand PersonnaPress, never "draft" for an article.
- No migration (Boris): format lives in `campaign_posts.post_format`, the video in that post's own `media_items` and `media_refs`, set through the shipped Campaign endpoints. No new dependency, no `npm run build`, no git stash. Never print or grep `backend/.env`.
- Fit reasons come from the backend only (`video_assets.format_fits`, `video_constraints`), never recomputed in the browser beyond the shipped `videoFit.tsx` display.

**Ask First:** Threads in week plans, any format beyond Reel and Video, any change to slot distribution.

**Never:** Carousel, Story, Document, Poll or Thread in week plans; sharing one video across posts (each post owns its copy); changing the generation prompts.

### Backend (implementer A)

- `GET /roadmaps/{id}`: each post summary gains `platform` (the lane: `linkedin`, `x`, `facebook_page`, `instagram`, `blog`), `post_format` (the active leg, `feed` when none), `video` (`{id, url, thumbnail_url?, status, duration_seconds?, width?, height?}` or null, the selected video when the format takes one) and `fit` (`{fits, messages, blocker}` for the selected video in its format, null otherwise), plus `video_formats` (the formats this lane may switch to: `["feed", "reel"]` for Instagram and Facebook, `["feed", "video"]` for X and LinkedIn, `["feed"]` for the blog). Types in `lib/types.ts` (`RoadmapCampaignSummary`).
- `POST /roadmaps/{id}/approve`: for each waiting post whose active format takes a video, run the shipped video selection validation (`pre_publish_validation.video_selection_violations` or `format_fits` on the selected item). A post with no ready video or an unfit one is not scheduled: it stays `pending_approval`, and the response gains `unscheduled: [{campaign_id, reason}]` (the reason is the backend's plain sentence, for example "Reels need a vertical video (9:16)."). The rest of the week is scheduled as today. Feed posts are unchanged.
- The scheduled publish reads the leg and video as Campaigns already do; a test proves a week plan post with format `video` and a ready video publishes as a video (mocked platform call).
- Keep `check_trial_not_expired` on approve. Format switches and video uploads use the shipped Campaign routes (`PATCH /campaigns/{id}/post-formats/{platform}`, `/campaigns/{id}/videos/...`, `PUT /campaigns/{id}/post-formats/{platform}/media`); A confirms they accept a week plan Campaign in `pending_approval` while the plan is `ready`, and refuse once the plan is approved unless the post is still unscheduled.
- `lib/api.ts`: `roadmapsApi.approve` return type gains `unscheduled`.

### s38 and s39 screens (implementer B)

- Progress lines (`RoadmapReviewClient.tsx`): built only from the lanes the plan writes for (the counts in the plan's config), including Facebook and Instagram; a lane with count 0 or not connected never appears. "Writing 3 LinkedIn posts", "Writing your blog article", "Making images" (only when images are on).
- Week grid fits the 1024 px content area at a 1280 px window with no horizontal scroll: cards in a responsive grid (`grid-cols` by breakpoint, cards fill the column instead of a fixed 208 px), the day label above the posts below `lg`, a plain list per day below `sm`. Test that no element sets a fixed width wider than its container (class-level check) and that the day list renders below the breakpoint.
- Plan status: `StatusBadge domain="plan"` in the review header, and next to an Approved plan the count line "12 posts scheduled, 3 published" (from the posts).
- Drawer: `WeekGrid` edit drawer moves to the kit `Dialog variant="sheet"` (title "Edit {Platform} post" or "{Platform} post" when published; focus return and Esc from the kit). Remove the WeekGrid exemption in `__tests__/components/ui/dialog-migration.test.ts`.
- Removals: shipped behaviour kept (server reject at once, restore on Undo, Remove hidden on published, failed and approved posts). The toast copy becomes "Removed from this week plan." with the Undo action (kit 4.8).
- Footer summary (`StickyApproveFooter.tsx`) above "Schedule N posts": "12 posts: 5 LinkedIn, 7 X, Mon to Fri, 9:00 AM". Platform counts in lane order; the day range from first to last scheduled day ("Mon to Fri", a single day "Wed", non-contiguous days still first to last); the time as one value when all posts share it, otherwise "9:00 AM to 5:00 PM" (client zone). Only schedulable posts count. After approve, an `unscheduled` list shows an InlineAlert "{n} posts were not scheduled." listing each post's platform, day and reason, and the page stays.

### s40 post card and edit panel (implementer C)

- `PostCard.tsx`: header "LinkedIn, Video" or "Instagram, Reel" (feed reads "LinkedIn, Post" per the glossary D2); `StatusBadge domain="post"` instead of the hand-rolled spans; MediaThumb for the image or the video (kind, state, alt rule); when the post has an unfit or missing video, one line with the reason ("Not ready: Reels need a vertical video (9:16).").
- `PostEditPanel.tsx`: the preview image gets real alt text (stored alt or the shipped fallback); image upload clears the stale alt like PostCard does. A "Format" ChoiceGroup with the lane's `video_formats` ("Post", "Reel" or "Video"). With Reel or Video: "Add a video" (upload through the shipped resumable `campaignVideosApi` flow with progress, or choose from this post's videos), the video's MediaThumb with processing state, and the backend fit line (`FitLine` from `videoFit.tsx`). An unfit video is refused with the backend reason and not selected. Switching back to Post keeps the image. Published posts stay read-only. Editing is allowed while the plan is Needs review, or later for a post that was left unscheduled.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Only Instagram and LinkedIn | generating | progress lines name only Instagram and LinkedIn | N/A |
| 1280 px window | review page | no horizontal scroll | N/A |
| Narrow screen | below sm | a list per day | N/A |
| Remove a post, reload | ready plan | still removed; Undo within 10 s restores | refusal toast |
| Published post | review | no Remove | N/A |
| Before scheduling | ready plan | "12 posts: 5 LinkedIn, 7 X, Mon to Fri, 9:00 AM" | N/A |
| Mixed times | posts at 9 and 17 | "9:00 AM to 5:00 PM" | N/A |
| LinkedIn post, fitting video | Video chosen | card "LinkedIn, Video"; scheduled publish posts a video | N/A |
| Unfit video | Reel 1:1 | refused with the backend reason | not selected |
| Video not ready at approve | processing | that post unscheduled with its reason, rest scheduled | InlineAlert lists it |
| Approved plan | review | "Approved" badge and "12 posts scheduled, 3 published" | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/roadmap/RoadmapReviewClient.tsx` -- progress lines 26-146 (`SOCIAL_LANES`, `buildProgressLines`), remove and restore 236-291, `max-w-7xl` 356.
- `frontend/components/roadmap/WeekGrid.tsx` -- `PlanRow` 83-109 (`w-24` label), `PostList` 111-149 (`w-[208px]` cards), hand-built drawer 185-317.
- `frontend/components/roadmap/PostCard.tsx` -- `getPlatformInfo` 20-39, `postImageAlt` 53-56, hand-rolled badges 169-181, actions 319-371.
- `frontend/components/roadmap/PostEditPanel.tsx` -- text save 152-183, image upload 185-217 (keeps stale alt), preview `alt=""` 291 and 299.
- `frontend/components/roadmap/StickyApproveFooter.tsx` -- `scheduleSummary` 77-95, approve 136-166.
- `frontend/lib/types.ts:453-497` `RoadmapCampaignSummary`; `frontend/lib/api.ts:522-575` `roadmapsApi`, 262-331 `campaignMediaApi`/`campaignVideosApi`.
- `frontend/components/campaigns/videoFit.tsx`, `DestinationCardMedia.tsx`, `hooks/useMediaTrayUploads.ts` -- reusable video upload and fit display.
- `backend/app/routers/roadmaps.py` -- `GET` 376, approve 443-547 (`_targets_for` 210, `_plan` 225), `_platform_hint` 139-148.
- `backend/app/services/post_formats.py`, `video_assets.py` (`format_fits` 218-242), `video_constraints.py`, `pre_publish_validation.py`; `backend/app/routers/campaign_videos.py`, `campaign_media.py`, `campaigns.py:1555` (format switch).

## Tasks & Acceptance

**Execution:**
- [x] A: roadmap summary fields, approve video check and `unscheduled`, publish proof test, Campaign route checks for week plan posts, `lib/types.ts` and `lib/api.ts`, tests.
- [x] B: progress lines, grid layout and day list, plan badge and count line, Dialog sheet drawer, toast copy, footer summary and unscheduled alert, tests.
- [x] C: card format label, StatusBadge, MediaThumb, reason line; edit panel alt, Format choice, Add a video with fit line, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**File ownership:** A owns `backend/**`, `lib/types.ts`, `lib/api.ts`. B owns `RoadmapReviewClient.tsx`, `WeekGrid.tsx`, `StickyApproveFooter.tsx`, `PlanMyWeekClient.tsx`, `RoadmapListClient.tsx`, `__tests__/components/ui/dialog-migration.test.ts`. C owns `PostCard.tsx`, `PostEditPanel.tsx` and new files under `components/roadmap/` it creates. Each owns its tests. B and C agree on the PostEditPanel props they already share (B renders it inside the sheet; C keeps its current props and adds only optional ones).

**Acceptance Criteria:**
- Given only Instagram and LinkedIn enabled, when generating, then progress lines mention only those platforms.
- Given a 1280px window, when the review page loads, then there is no horizontal scroll.
- Given the user removes a post and reloads, when the page loads, then the post is still removed; given Undo within 10 s, then it is restored.
- Given a published post, when the plan renders, then it has no Remove action.
- Given a planned LinkedIn post, when the user adds a fitting video, then the card shows "LinkedIn, Video" and the scheduled publish posts it as a video.
- Given an unfit video, when chosen, then it is refused with the backend reason.

## Design Notes

- **Removals were already saved** (an earlier fix): the server rejects at once and Undo restores; this batch only aligns the toast copy and keeps Remove off published posts.
- **No migration** (Boris): a week plan post is a full Campaign, so the Campaign page's format and video storage, fit rules and publish path apply unchanged.
- **Unfit video at approval** (Boris): the post stays unscheduled with its reason; the rest of the week goes ahead.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Manual checks (Boris sign-off, s40 checkpoint):**
- A week plan at 1280 px and 375 px; adding a fitting and an unfit video to a planned post; a scheduled week plan video post going out on a real connection.

## Design Notes (build)

- Removed posts read "Not included" on the card and in the row heading (kit 2.3 wording), matching the toast "Removed from this week plan."
- The edit sheet reads the post live from the roadmap query and refuses to close while a save, upload or video wait runs (`aria-busy`); Esc during IME composition is ignored.
- Edit rule (backend `refuse_if_plan_post_locked`, mirrored by `canChangeMedia`): any post not published or removed while the plan is Needs review; after approval only a waiting post with no time and no live job. Week plan posts may use only Post plus Reel or Video on their own lane (422 `POST_FORMAT_NOT_AVAILABLE`); an unfit video is refused on selection (422 `VIDEO_DOES_NOT_FIT`).
- Approve checks every waiting video post (also without slot or connection); `unscheduled` lists them with the backend reason, `unscheduled_count` keeps its meaning (no connection or slot), no overlap.
- A post left unscheduled is fixed and scheduled from its Campaign (the Open link in the footer list).

## Review Triage Log

Three reviews (blind, edge-case hunter, acceptance auditor). About 40 findings patched, 0 deferred, 2 rejected:
- Rejected: filter progress lines by connection (Plan My Week already saves 0 for unconnected platforms); rename `unscheduled_count` (would break the shipped contract; documented instead).
- Main patches: guard re-reads the post under the plan lock; video confirm and delete and media-item POST and DELETE guarded, with storage calls outside the lock; one `PLAN_NOT_EDITABLE` builder with clear messages; approve checks every video post in a batch; unknown lane gets Post only; publish proof runs the real fire-time gate; sheet cannot close mid upload; processing wait fails after vanish, failure or 10 minutes; footer leaves out not-ready posts and dates long ranges; left-out list links to each Campaign; count line includes needs review and failed; blob preview restored; video alt; Scheduled and Approved badge tests; width scan over the real PostCard.

## Verification Results

- Backend: 4671 passed, 51 skipped.
- `npx tsc --noEmit`: clean.
- `npx vitest run`: 201 files, 3021 tests passed.
- eslint on touched source files: no errors (stale suppressions for PostCard, WeekGrid and StickyApproveFooter removed).
- Copy scan of added UI strings: no em-dash, double dash, exclamation mark or "draft".
- Not done: browser checks (Boris s40 checkpoint).
