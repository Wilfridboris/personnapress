---
title: 'Story 29.11: Format-aware Approval Gate preview for Reel and video formats'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '0add543681e6e28ea2d056e1f741c7ca563ec9c7'
review_loop_iteration: 1
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['multiple-goals']
deferred:
  - summary: >-
      A dirty Reel or video caption is not guarded against in-app (client-side) navigation; only a full page unload warns.
    evidence: |-
      beforeunload does not fire for Next.js Link or router.push; the blur save covers the usual path (leaving the field).
    severity: low
  - summary: >-
      The ApprovalGateClient wiring of RetryPanel.onRetryActive (post-formats refresh while a retry runs) has no page-level test.
    evidence: |-
      RetryPanel calls the callback (tested); ApprovalGateClient only passes an invalidate; its existing test never clicks Retry.
    severity: low
  - summary: >-
      video_title can lag a Campaign title edit until the post-formats query refetches.
    evidence: |-
      Title edits do not invalidate post-formats; the title is read live by the publisher, so what is sent is always current.
    severity: low
  - summary: >-
      The four post-format state call sites repeat the same awaited extras (messages, warnings, selected_is_video, video_title).
    evidence: |-
      A shared builder would touch every endpoint; left as a refactor.
    severity: low
---

# Story 29.11: Format-aware Approval Gate preview for Reel and video formats

<intent-contract>

## Intent

**Problem:** At the Approval Gate a reviewer sees a video leg only as a file name, facts and a fit line; they cannot play what will be published, see how the platform frames it, or see the text where the platform shows it.

**Approach:** A playable, format-aware preview for every video format inside the existing `data-social-section` wrappers (two-panel at `lg`, Epic 22 tabs below): 9:16 for Reels and video Stories, the video's own shape (between 9:16 and 16:9) for X, LinkedIn and Threads, and in place inside the Threads Carousel slide viewer. Read-only it stands alone with every check; editable it sits above the leg control with a short verdict (the 28.11 pattern). Plus two small deferrals: the Reel caption saves on blur and warns before unload (29.4), and the post-formats query refreshes as a publish or retry starts and while it runs (29.3).

## Acceptance Criteria

- Given a Campaign with a Reel, video Story, or other video format selected and a validated Video Asset, When the Approval Gate renders, Then the uploaded video is previewed (playable) alongside its caption, within the existing two-panel layout at `lg` and single column below.
- Given a video still processing or failing validation, When the Approval Gate renders, Then the preview area shows the bounded processing status or the plain-language validation message from Stories 29.2 and 29.3, respecting `prefers-reduced-motion`.
- Given the preview, When it is displayed, Then preview data is fetched client-side via TanStack Query, and all copy contains no em-dashes, double-dashes, or emoji.

</intent-contract>

## Decisions

- **Components.** `VideoPreviewPlayer` (native `<video controls playsInline preload="metadata">`, no autoplay, no loop, `src` = the stored public URL, accessible name naming the leg, facts from the verified metadata, `vertical` or `natural` frame) and `VideoFormatPreview` (per-format layout, text label "Caption" / "Description" (Facebook Reel) / "Post text", Instagram Feed line, Story no-caption note in `full`, LinkedIn "Video title", the `publish_activity` line for single-video legs, `PublishReadiness`).
- **Mounting.** `SocialPostEditors` `VideoPostSection` for every single-video leg (Instagram and Facebook Reel, X, LinkedIn, Threads Video): preview always, `LegVideoPicker` below only while editable and unlocked. `StoryMediaChooser`: read-only video Story shows the preview alone; editable shows it (summary) above the picker. `MediaFormatPreview` Threads Carousel: the neutral tile is replaced by the player; `SlideViewer` renders only the current slide, so only its video is mounted (a removed element stops).
- **Hidden panes are silent.** The player pauses itself when it takes no space (`getClientRects().length === 0`), checked by a `ResizeObserver` on the element (a `display: none` ancestor shrinks it to nothing), on every `play` (a play while hidden is undone at once), and on `timeupdate` (fallback without ResizeObserver).
- **Unplayable video.** `error` with `MEDIA_ERR_NETWORK` reads "The video could not load here..."; any other error, or loaded metadata with `videoWidth === 0` while the verified width is set (sound without picture, such as HEVC without a decoder), reads "This browser cannot play this video here. It can still be published." Both show an "Open the video file" link (new tab, 44px). The page never breaks.
- **No duplicated notices.** `VideoPublishStatus` takes `skipPreviewedLegs`; single-video legs show the same sentence (live, `role="status"`) in their preview instead. Video Stories and the Threads Carousel keep the shared line. In `summary` mode the preview says nothing about loading, failed lists or a removed video (the picker below does). The old LinkedIn "campaign title as the video title" note is gone: the preview shows the real title.
- **Backend (one payload field).** `CampaignPostFormatState.video_title` from `pre_publish_validation.leg_video_title` (the publisher's own `linkedin_video_title` rule; the file is looked up only when the Campaign has no title), on all four state call sites. No migration; Alembic head unchanged (`d3b8f61a2c47`).
- **Caption autosave (29.4 deferral).** `LegVideoPicker` saves a changed caption on blur (field or Save button), skips when focus moves between them or onto a video or Feed choice (those saves carry the typed text), keeps text typed while a save is in flight, and warns on `beforeunload` while dirty.
- **Refresh at publish start (29.3 deferral).** `approval-panel` invalidates post-formats right after `publishNow` and every 10 s while the job runs; `RetryPanel.onRetryActive` (start and every 10 s) is wired in `ApprovalGateClient`.

## Code Map

- `frontend/components/campaigns/VideoPreviewPlayer.tsx`, `VideoFormatPreview.tsx` (new)
- `frontend/components/campaigns/SocialPostEditors.tsx`, `StoryMediaChooser.tsx`, `MediaFormatPreview.tsx`, `LegVideoPicker.tsx`, `VideoPublishStatus.tsx`
- `frontend/components/publishing/RetryPanel.tsx`, `frontend/app/(app)/campaigns/[id]/approval-panel.tsx`, `ApprovalGateClient.tsx`, `frontend/lib/types.ts`
- `backend/app/services/pre_publish_validation.py` (`leg_video_title`), `backend/app/routers/campaigns.py`, `campaign_media.py`, `backend/app/schemas/campaign.py`
- Tests: `frontend/__tests__/components/VideoFormatPreview.test.tsx` (new), LegVideoPicker, SocialPostEditors, StoryMediaChooser, MediaFormatPreview, RetryPanel, ApprovalPanel; `backend/tests/services/test_video_preview_payload.py` (new)

## Verification

- Backend pytest whole tree, frontend vitest, `npx tsc --noEmit`, `npm run build`: green (numbers in Auto Run Result).
- Real browser (Chromium browser pane, dev server, temporary page since deleted with its proxy exception): every preview rendered with canvas-recorded WebM samples (360x640 and 640x360) at desktop width and 375px; playback advanced; no autoplay or loop; hiding the pane with `display: none` paused a playing video and undid a play started while hidden; Threads Carousel slide change unmounted (and stopped) the playing item and mounted the next one paused; a blob with an unsupported type showed the plain message and the 44px link; no horizontal scroll at 375px. Not checked: a real HEVC MOV, real Storage URLs, the real Approval Gate route and its Epic 22 tab strip (the hidden-pane check used an equivalent `display: none` wrapper), screen reader output.

## Review Triage Log

Four reviewers (blind, edge case, verification gap, intent alignment). Fixed: blur save racing a video or Feed choice (choices now carry the typed text; blur skips them); text typed during an in-flight save overwritten; tabbing past Save left the text unsaved; publish status line shown twice; LinkedIn note contradicting the shown title; misleading empty-title text; a not-yet-ready chosen video read as "no longer available" (now "still being checked"); duplicated loading and error states in editable mode; load error announced as a status without an icon; network error shown as "cannot play"; no fallback without ResizeObserver; redundant URL-reset state in the player; refresh fired only once at publish start (now also every 10 s while running); `leg_video_title` always fetching the file and failing on a malformed ref; import order; vertical and natural frames of different heights (shared constant); "X Video video" accessible name. Tests added for the route payload, publish-start invalidation, editable video Story preview, blur and choice saves, network error, timeupdate fallback, tall-frame cap. Dismissed: rotation in `naturalRatio` (`width`/`height` are the displayed size after rotation, per 29.2); more than one ref on a single-video leg (validation already reports the count); read-only fit line (the fit messages reach `PublishReadiness` through `video_selection_violations`). Deferred: see frontmatter.

## Auto Run Result

Status: done
Epic 29 complete. No live API calls, no migration (Alembic head `d3b8f61a2c47`).
