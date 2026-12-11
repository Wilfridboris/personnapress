---
title: 'Batch 6: Campaign page layout and Media tray (s17, s18, s19)'
type: 'feature'
created: '2026-12-10'
status: 'done'
baseline_revision: 'd5d1302'
baseline_commit: 'd5d1302'
review_loop_iteration: 0
stories: ['34-17', '34-18', '34-19']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['oversized: three stories built in order s17, then s18 with s19 by one implementer (they share MediaTray)', 's17 and s18 need Boris sign-off after the build', 'one small backend addition: PATCH alt text on a media item']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** On the Campaign page the posts are squeezed into a 40% column next to the article, Instagram, Facebook and Threads have no tab on mobile, and media lives in three places (featured image card, a per-post image pool inside each post, and a video panel inside the posts) with no way to replace an image without spending an AI generation.

**Approach:** **s17** rebuilds the page frame: `PageHeader`, a 1080px content width for this page only, `Article` and `Posts (N)` tabs when the Campaign has an article (posts directly otherwise), and mobile tabs `Article`, `Media`, then one per included platform. **s18** adds `MediaThumb` and one `MediaTray` above the tabs that holds every image and video. **s19** gives each tray item a menu: make featured, edit alt text, replace, remove (with the posts it affects), retry.

## Boundaries & Constraints

**Always:**
- Kit sections 4.5 (PageHeader), 4.14 (MediaThumb), 6.1 (page order) and 6.2 (Media tray) are the design of record; copy strings below are exact.
- **s17 page frame**
  - `PageHeader`: back "Back to Content" (`/campaigns`), title from `campaignPageTitle`, `status` the existing `StatusBadge`, `subtitle` the source line "{source}, {D Mon}" from `created_at` in the browser zone (`asUtcDate`): "From a clip" when `origin.type` is clip, "From Plan My Week" when `roadmap_id` is set, otherwise "From notes". `actions` holds the existing Edit / "Done editing" toggle and pull request link; `meta` holds the voice fidelity badge. The failure reason stays as a line under the header. The hand-written `<h1>` in `ApprovalGateClient.tsx` goes, and its entry leaves `H1_ALLOWED` in the page-header guard.
  - Width: `AppShell` gives `/campaigns/{id}` (not `/campaigns/new`) a content width of 1080px at `lg`; every other page keeps `max-w-5xl`.
  - A new kit `Tabs` component (`components/ui/Tabs.tsx`): `role="tablist"`/`tab`/`tabpanel`, roving tabindex with Arrow, Home and End, each tab at least 44px tall, horizontal scroll with edge fades when it overflows, panels stay mounted (hidden) so editor state and the `blogEditorRef`/`socialEditorsRef` survive. It replaces the hand-written tablist in `ApprovalGateClient.tsx`.
  - Desktop (`md` and up): with an article (any Campaign whose blog section shows today), tabs "Article" and "Posts ({n})", n = number of included platform sections; without an article, the posts render directly with no tabs, full content width.
  - Mobile (below `md`): tabs "Article" (only with an article), "Media", then one per included platform in the page order (X, LinkedIn, Instagram, Facebook, Threads) using the platform names. Included platforms are the sections `SocialPostEditors` shows; it reports them through a callback. Each platform tab shows only that section (the existing `data-social-section` CSS approach); the Media tab shows the tray, which is otherwise hidden on mobile.
  - "Go to {platform} post" links from the footer select the right tab before scrolling, on desktop (Posts) and mobile (the platform tab).
  - The posts' content and behaviour do not change (destination cards are s20, publish bar s22).
- **s18 MediaThumb and Media tray**
  - `components/ui/MediaThumb.tsx` per kit 4.14: sizes `xs` 32, `sm` 48, `md` 96, `lg` 160; square `object-cover`, 1px ink border, no radius; states `uploading` (bar along the bottom, percent as text when known, "Uploading" otherwise), `processing` (dashed border, "Processing"), `ready`, `failed` (danger border, `CircleAlert`), `expired`; `featured` highlighter tab "Featured"; video shows `Play` and the duration ("0:24") on an ink strip. Videos have no stored thumbnail: the tile is a neutral ink-on-paper tile with the `Play` icon, not a loaded `<video>`. Alt: the item's alt; `alt=""` only with a visible label naming it; otherwise "Image {i} of {n}, no alt text".
  - `components/campaigns/MediaTray.tsx`, a full-width band above the tabs (desktop) and in the Media tab (mobile): `section` with `aria-labelledby`, H2 "Media" (1rem Inter 600), count "{n} items" ("1 item"), "Add media" (secondary, `Upload`) and "Generate image" (secondary, `Sparkles`, with "{k} of {m} left"). Items are a `ul` grid of `MediaThumb md`, 12px gaps, collapsed to two rows with "Show all {n}" (quiet). Under each thumb one graphite line "Used in: {list}" or "Not used yet".
  - Sources: images from `useCampaignMediaItems`, videos from `useCampaignVideos`, featured = the image whose url equals `campaign.image_url` (shown first). If `image_url` has no matching pool item, it still shows as the featured item.
  - "Used in" is computed on the frontend from `useCampaignPostFormats` legs: a leg uses an item when its `media_refs` contain the item id; feed legs of included platforms use the featured image. Names: feed legs show the platform name ("LinkedIn"), other formats "{Platform} {Format}" with the glossary format labels ("Instagram Reel", "LinkedIn Video").
  - "Add media" and drop-on-tray accept images (PNG, JPG, WEBP, 5 MB, the existing checks) and videos (the existing resumable upload with percent). An image added to a Campaign that has an article and no featured image becomes featured. Upload start, completion and failure are announced once each in a polite live region.
  - "Generate image" calls the existing generate endpoint and is labelled "Generate image" in every case. "{k} of {m} left" is the monthly allowance from `useSubscription()` (`plan_limits.image_gens - image_gen_used`). Disabled states: monthly allowance used, "No image generations left this month."; the Campaign's 3 generations used, "This Campaign has used its 3 image generations."; "Add media" stays enabled in both.
  - Item states: uploading, processing, ready, failed ("Upload failed."), expiring (a pending video upload with `expires_at` within 3 days: "Expires in {n} days" / "Expires today"), expired ("Expired. Upload again.").
  - Empty: "No media yet. Add images or a video, or generate an image." with both buttons; the band stays.
  - Published Campaign: add, generate, replace and remove are hidden; alt text stays editable for images no published post uses.
  - Removed from the Campaign page: `ImagePanel`, `CampaignVideoPanel`, and in `MediaItemsManager` the pool's upload and delete. Each post keeps its "Images in this post" list and choosing images from the Campaign's images (per-post selection is s21); `LegVideoPicker` and `MediaItemsManager` hint copy points to "Media" above ("Upload or replace videos in Media above.").
- **s19 item menu**
  - A kit `Menu` (`components/ui/Menu.tsx`, the `role="menu"` pattern from `ClientSwitcher`: Arrow keys, Home, End, Esc, focus returns to the button) opened by a 44px `MoreHorizontal` button named "Options for {image|video} {i}, {name}" ({name} the alt text, file name, or "untitled").
  - "Make featured image" (images, not the featured one): `PATCH /campaigns/{id}/image` with the item's url and alt; the tab moves.
  - "Edit alt text" (images): `Dialog` with a `Field` "Alt text" and Save; saves to the pool item through a new `PATCH /campaigns/{id}/media-items/{item_id}` `{alt}` (owner-checked, 404 for another user's, no migration), and also to `image_alt` when the item is featured.
  - "Replace": a file upload of the same kind, never blocked by the AI allowance. Images: upload the new image, swap its id into every unpublished leg that used the old one (the existing media selection PUT), move featured to it if the old one was featured, then remove the old item. Videos: the existing video Replace.
  - "Remove": when the item is used, `ConfirmDialog` tone danger, "Remove this {image|video}?", consequence "It is used by {A} and {B}. Those posts will need new media.", confirm "Remove {image|video}"; when unused, a plain `ConfirmDialog` with no consequence line. The featured image cannot be removed while it is featured: the item is disabled with "Make another image featured first." (the API cannot clear the featured image).
  - "Retry" on a failed upload, in the menu and on the thumb.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji; glossary names; icons from `lucide-react` only; kit components and tokens only.

**Ask First:** any backend change beyond the alt text PATCH; changing which image feed posts publish; migrations.

**Never:** destination cards (s20), per-post media selection redesign (s21), publish bar (s22), PDF in the tray (D6), article editor changes, `npm run build`, new dependencies.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Social only, desktop | No article | Posts at 1080px, no tabs | |
| With article, desktop | Article and 4 posts | Tabs "Article", "Posts (4)" | |
| Mobile, Meta | Instagram, Facebook, Threads included, 375px | Tabs Media, Instagram, Facebook, Threads (and the others included) | Tab list scrolls with edge fades |
| Featured and video | Featured image and one video | One tray; image first with "Featured"; video with "0:24" | |
| No generations | Monthly allowance used | "Generate image" disabled, "No image generations left this month."; "Add media" enabled | |
| Published | Campaign published | No add, generate, replace, remove | |
| Remove used video | Used by Instagram Reel and LinkedIn Video | "It is used by Instagram Reel and LinkedIn Video. Those posts will need new media.", confirm "Remove video" | 409 or failure shows the API message in the dialog |
| Replace, no allowance | AI generations used up | Menu "Replace" enabled | |
| Featured remove | Featured image menu | "Remove" disabled, "Make another image featured first." | |
| Upload fails | Image over 5 MB or network error | Failed thumb, "Upload failed.", "Retry" | announced once |
| Empty | No media | "No media yet. Add images or a video, or generate an image." | |

</frozen-after-approval>

## Code Map

- s17: `app/(app)/campaigns/[id]/page.tsx` (back link, published note, `CampaignOriginNote`), `ApprovalGateClient.tsx` (header `:213-260`, mobile tablist `:163-204,263-301`, grid `:304-430`), `components/layout/AppShell.tsx:98` (width), `components/campaigns/SocialPostEditors.tsx` (sections at `:493,623,748,832,912`, visible-section rules `:377-392`), `approval-panel.tsx` `goToPost`/`renderGoToPost` (`:1094`), new `components/ui/Tabs.tsx`, `components/ui/index.ts`, `__tests__/components/ui/page-header-migration.test.ts` (`H1_ALLOWED`).
- s18: new `components/ui/MediaThumb.tsx`, `components/campaigns/MediaTray.tsx`; remove use of `components/campaigns/ImagePanel.tsx` and `CampaignVideoPanel.tsx` (`SocialPostEditors.tsx:486-488`); `MediaItemsManager.tsx` pool `:677-760` (upload and delete out, choose stays); `LegVideoPicker.tsx:164` hint; hooks `useCampaignMedia.ts`, `useCampaignVideos.ts`, `useCampaignPostFormats.ts`, `useSubscription.ts`; `lib/api.ts` `campaignsApi.regenerateImage`, `imagesApi.upload`, image PATCH.
- s19: new `components/ui/Menu.tsx`; `MediaTray.tsx` item menu; backend `routers/campaign_media.py` (new PATCH), its schema and `backend/tests` for it.
- Tests: `__tests__/app/campaigns/ApprovalGateClient.test.tsx`, `ApprovalPanel.test.tsx`, `__tests__/components/{SocialPostEditors,MediaItemsManager,LegVideoPicker,StoryMediaChooser}.test.tsx`, `ImagePanel.test.tsx` and `CampaignVideoPanel.test.tsx` (keep if the components stay in the codebase for other users, otherwise remove with them), new tests for Tabs, Menu, MediaThumb, MediaTray.

## Tasks & Acceptance

**Execution:**
- [x] s17: Tabs, PageHeader, width, desktop and mobile tabs, go-to-post, tests.
- [x] s18: MediaThumb, MediaTray, removal of the old panels and pool upload, tests.
- [x] s19: Menu, item menu actions, alt text PATCH with backend tests, tests.
- [x] Guard tests, `tsc`, full frontend and backend suites, lint shows no new errors.

**Acceptance Criteria:**
- Given a social-only Campaign, when the page loads on desktop, then posts render without tabs at 1080px width.
- Given a Campaign with Instagram, Facebook and Threads posts on a 375px viewport, when the page loads, then each has its own tab.
- Given a Campaign with a featured image and a video, when the page loads, then both appear in one tray, the image with the "Featured" tab and the video with its duration.
- Given no image generations left, when the tray renders, then "Generate image" is disabled with "No image generations left this month." and "Add media" stays enabled.
- Given a published Campaign, when the tray renders, then add, generate, replace and remove are hidden.
- Given a video used by Instagram Reel and LinkedIn Video, when the user chooses Remove, then the dialog says "It is used by Instagram Reel and LinkedIn Video. Those posts will need new media." and confirm reads "Remove video".
- Given AI image generations are used up, when the user opens an image menu, then "Replace" is enabled.

## Design Notes

- **Featured image and feed posts.** Feed posts publish `campaign.image_url`, so making another image featured also changes the image those feed posts publish. The kit says moving the tab "does not change what posts already use"; that holds only once per-post selection covers feed posts (s21). Until then "Used in" on the featured image lists the feed posts, so the effect is visible. Changing publishing is Ask First.
- **Two generation limits.** The monthly allowance (subscription) and the per-Campaign cap of 3 (`services/image.py:35`) both apply; the tray shows the monthly count and names whichever one blocks.
- **No percent for images.** Image uploads go through `fetch` without progress events, so they show "Uploading" without a percent; videos keep their percent.
- The order of work: s17 first; then s18 and s19 together in one implementer, starting from s17's tree, because both live in `MediaTray`.

## Review Triage Log

### 2026-12-10 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 27 (high 3, medium 10, low 14)
- defer: 3 (per-format video rules list, to s20 destination cards; server-side image swap for an atomic Replace, a backend change held as Ask First; `ClientSwitcher` onto the kit `Menu`)
- reject: 2 (`TabPanel` used only in tests, it is a kit export; duplicate pool URLs, the 409 is shown in the Remove dialog)
- high patches: tray editable only in the backend's editable statuses and while the posts are editable (Generate and Make featured no longer change a scheduled or publishing Campaign); Replace waits for the posts to load and re-reads them before swapping; replaces run one at a time.
- medium patches: alt text kept on Replace (pool and featured); visible alert on a partial Replace; Remove disabled until posts load; Generate disabled while writing; unlimited plans show no count; two-row collapse measured after an empty first render and local uploads always visible; refresh after Generate and Make featured; queued announcements; restored video rules line with the music rights sentence, videos loading and error states, and the generation skipped and failed messages; alt PATCH takes the media lock and refuses while a post using the image is publishing.
- low patches: no flicker after upload; focus after Remove; `check` id guard; "Used in" follows the backend `format_uses_media` rule; featured alt half-save message; Menu flips at the right edge, stops Escape, numbers items per kind; read-only drop is prevented and dragleave no longer flickers; video count includes uploads in flight; go-to-post fallback; "in Media" copy; "Upload not finished." for pending videos; no static bar for image uploads; per-Campaign count on the Generate line; dead code; alt PATCH strips before the 500 limit and has its own in-flight message.

## Suggested Review Order

**Page frame (s17)**

- Entry point: header, tray slot, desktop and mobile tabs, tray editability.
  [`ApprovalGateClient.tsx:218`](../../../../frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx#L218)

- Kit Tabs: roving tabindex, edge fades, panels kept mounted.
  [`Tabs.tsx:52`](../../../../frontend/components/ui/Tabs.tsx#L52)

**Media tray (s18)**

- Entry point: sources, states, two-row collapse, uploads and drop.
  [`MediaTray.tsx:95`](../../../../frontend/components/campaigns/MediaTray.tsx#L95)

- Item order, featured first, and "Used in".
  [`mediaTray.ts:70`](../../../../frontend/lib/mediaTray.ts#L70)

- Which posts count as using an item.
  [`mediaTray.ts:195`](../../../../frontend/lib/mediaTray.ts#L195)

- Kit thumbnail and its alt rule.
  [`MediaThumb.tsx:48`](../../../../frontend/components/ui/MediaThumb.tsx#L48)

**Item menu (s19)**

- Replace: serialized, fresh legs, one PUT per platform, alt kept.
  [`useMediaTrayUploads.ts:228`](../../../../frontend/hooks/useMediaTrayUploads.ts#L228)

- Kit Menu: keyboard, flip, Escape.
  [`Menu.tsx:52`](../../../../frontend/components/ui/Menu.tsx#L52)

- Alt text PATCH: lock, in-flight and published checks.
  [`campaign_media.py:224`](../../../../backend/app/routers/campaign_media.py#L224)

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes.
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- expected: pass.
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Sign-off (s17, s18):** not yet checked in a browser; needs Boris's look at the Campaign page on desktop and at 375px.
