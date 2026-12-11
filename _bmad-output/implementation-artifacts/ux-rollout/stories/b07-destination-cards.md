---
title: 'Batch 7: Destination cards (s20, s21)'
type: 'feature'
created: '2026-12-10'
status: 'done'
baseline_revision: '717fad3'
baseline_commit: '717fad3'
review_loop_iteration: 0
stories: ['34-20', '34-21']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['two stories: implementer A builds the backend and s20, implementer B builds s21 on that tree', 's20 needs Boris sign-off after the build', 'one Alembic migration (campaigns.excluded_platforms), approved by Boris on 2026-12-10', 'one new content endpoint for Thread and Poll, approved by Boris on 2026-12-10']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Each platform's post is an inline block in `SocialPostEditors.tsx` with a different mix of controls. Instagram, Facebook and Threads appear only when they already have text, and there is no way to leave a platform out: an empty Instagram, Facebook or Threads post still publishes, with fallback text. Format hints are hand-written, video pickers sit far from the Media tray, and Thread and Poll posts cannot be edited at all.

**Approach:** **s20** adds one `DestinationCard` per connected platform, always present: a header, the format choice with a hint built from backend limits, a Not included state with "Add {Platform}" and "Remove from Campaign", and one line for platforms not connected. Inclusion is stored in a new `campaigns.excluded_platforms` column, and every publish path skips excluded platforms. **s21** gives each card its media and post text: "Choose from media" with fit reasons from the backend, Move earlier and Move later, a post text field with the platform counter, editable Thread parts and Poll choices (new content endpoint), and retires the old pickers.

## Boundaries & Constraints

**Always:**
- Kit 6.3 (Destination card) is the design of record for layout and copy, except where this spec says otherwise.
- **Backend (implementer A)**
  - Migration: add `excluded_platforms` (JSONB list of platform ids, not null, default `[]`) to `campaigns` with a hand-written Alembic revision on the current head. It contains no drops. Existing Campaigns keep every connected platform included, which matches what publishing does today.
  - `PUT /campaigns/{id}/post-formats/{platform}/inclusion` `{included: bool}`:
    - owner-checked;
    - 404 when the platform is not connected;
    - 409 when the platform's post is published or a publish is in flight (reuse `refuse_if_leg_in_flight`);
    - allowed only in the editable statuses used by the media routes.
  - Excluded platforms are skipped everywhere:
    - `connected_publish_targets`, `resolve_publish_targets` and `dispatch_publish` (publish now and scheduled), including a requested platforms list that names an excluded platform;
    - pre-publish validation and readiness;
    - the scheduled platforms shown on the Dashboard.
    A Campaign whose included platforms are all excluded cannot be published or scheduled. It gets a 422 with "Add at least one platform to publish this Campaign."
  - `CampaignPostFormatState` gains two fields:
    - `included: bool`;
    - `format_limits`: one entry per publishable format of that platform, with that format's `media_limits` and `video_limits`, plus `poll` (option count range and option and question character limits from `POLL_LIMITS`) for poll formats. Built by looping the existing `_media_limits_for` and `_video_limits_for` helpers.
  - `PUT /campaigns/{id}/post-formats/{platform}/content` `{content}` for `thread` and `poll`:
    - validated by the existing content schemas and platform limits (`HARD_LIMITS` per part, `POLL_LIMITS`);
    - owner-checked;
    - 409 when published or in flight, or while the format is still being drafted;
    - 422 with the validation messages.
  - Backend tests for every endpoint and for each publish path skipping an excluded platform.
- **s20 DestinationCard (implementer A)**
  - Card order: `components/campaigns/DestinationCard.tsx`, one per connected social platform from the post-formats states, in the order X, LinkedIn, Instagram, Facebook, Threads. Each card is a `section` labelled by the platform name and keeps `data-social-section` so the mobile tabs and go-to-post still work. On mobile there is one tab per card, so "Add {Platform}" is reachable. "Posts ({n})" counts included cards.
  - Header:
    - `PlatformIcon`, the platform name (Inter 16px 600);
    - an account line in graphite from the connections query: `account_identifier`, or "{linkedin_org_name} page" for a LinkedIn organization target;
    - the post `StatusBadge` from `postDisplayStatus`;
    - a kit `Menu` with "Remove from Campaign", shown when the card is editable and not published.
  - Format: a kit `ChoiceGroup` with layout segmented, showing the platform's `publishable_formats` and saving through the existing format PATCH. The hint under it is built from `format_limits`, worded as in the kit 6.3 table. Durations read as "15 minutes", "90 seconds" or "60 seconds"; counts read as "2 to 10 images", "Up to 4 images", "Up to 10 slides" and "2 to 4 choices". No number is typed into the frontend.
  - Locked format:
    - while a video is processing or uploading: the group is disabled with "Format is locked while the video is processing." as text under it;
    - while the post is publishing: "Format is locked while the post is publishing.";
    - when published: the card is read-only.
  - Not included: a collapsed card with the header row only and the closed-family "Not included" badge. The body is replaced by "Not in this Campaign." and a secondary button "Add {Platform}", which expands the card with its current format. "Remove from Campaign" collapses it. Both save through the inclusion endpoint and update the page without a reload.
  - Platforms the Client has not connected get no card. One quiet line goes under the cards: "Connect Facebook or Threads to post there." It names the missing platforms with "or" and links "Connect" to the Connections page.
  - The body of each card keeps today's controls for now, moved inside the card unchanged: preview, video and media pickers, document panel, drafting indicator and feed text. s21 replaces them.
  - The publish footer's platform choice and readiness count only included platforms.
- **s21 media and post text (implementer B)**
  - Media, for formats that use media:
    - the selected items show as `MediaThumb sm` in order, under a "Media" label with a "Choose from media" button;
    - each selected item has "Remove from post" and, for Carousel and Multi-image, "Move earlier" and "Move later" buttons (no drag), which save the new order at once through the media PUT;
    - per-item alt text stays for the formats that publish it (`ALT_TEXT_FORMATS`).
  - "Choose from media" opens a `Dialog` `lg` listing the tray's images and videos. Items that cannot go in this post are disabled with a written reason:
    - the wrong kind: "A Reel needs a video.", "A Carousel takes images."; Threads Carousel takes both;
    - the format is full: "A Carousel holds up to 10 images.", from `format_limits`;
    - a video that does not fit: the backend's own fit message from `VideoAsset.fits`.
    "Upload new" inside the dialog uses the tray's upload and selects the new item when it is ready. Saving uses the existing media PUT, keeping each item's caption. The Instagram Reel "Also show in the feed" choice is kept.
  - Post text:
    - Feed and media formats: a kit `Field` "Post text" with the platform counter from `lib/platformLimits.ts`. Feed text saves to the Campaign columns; media format text saves as the format caption, as today.
    - Thread: one Field per part ("Part 1", "Part 2"), each with its 280 counter, plus "Add part" and "Remove part" (at least one part).
    - Poll: "Question" and two to four "Choice {n}" fields within `POLL_LIMITS`, plus "Add choice" and "Remove choice".
    - Thread and Poll save through the new content endpoint.
    - Document keeps `DocumentRenderPanel` unchanged.
  - Saving: until s22 adds autosave, the existing "Save posts" button saves everything that changed (Campaign texts, format captions, Thread and Poll content). The ref API used by the approval footer (`isDirty`, `getCurrentValues`) keeps working and covers the new fields.
  - Retired from the Campaign page: `LegVideoPicker`, `StoryMediaChooser` and the per-post lists in `MediaItemsManager`. Delete each one nothing else uses, along with its tests, and drop it from the `choice-migration` allow list.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji, glossary names, icons from `lucide-react` only, kit components and tokens only.

**Ask First:** any other migration; changing which text a platform falls back to; generating post text when a platform is added.

**Never:** the ready line, publish bar and autosave (s22); editing after approval and re-review (D5); the failed-card retry alert (s22); the article editor; `npm run build`; new dependencies.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Not included | Instagram connected and excluded | Collapsed card, "Not included", "Not in this Campaign.", "Add Instagram" | |
| Add | "Add Instagram" | Card expands with its format; publishing includes Instagram | 409 shows the API message |
| Remove | "Remove from Campaign" on Facebook | Card collapses; publish and schedule skip Facebook | |
| All removed | Every platform excluded, Publish now | 422 "Add at least one platform to publish this Campaign." | |
| Not connected | Facebook and Threads not connected | No cards; "Connect Facebook or Threads to post there." | |
| Reel hint | Instagram Reel selected | Hint duration equals `video_constraints.py` (15 minutes) | |
| Locked | Video processing on the post | Format group disabled, "Format is locked while the video is processing." | |
| Carousel order | Three images, "Move later" on the first | Order 2, 1, 3 saved for that post | Failed save restores the order and shows the error |
| Video too long | 2:10 video, Facebook Reel | Disabled in the picker with the backend fit message | |
| Thread | "Add part" then Save posts | Saved through the content endpoint | 422 messages show at the fields |
| Poll | Five choices | "Add choice" disabled at the limit | |

</frozen-after-approval>

## Code Map

- Backend: `app/db/repositories/models.py:178` (Campaign), `alembic/versions` (new revision on head), `routers/campaigns.py` (post-formats GET `:1124-1186`, `build_post_format_state` `:1056-1121`, format PATCH `:1189-1378`, `_media_limits_for`/`_video_limits_for` `:900-917`), `schemas/campaign.py:260` (`CampaignPostFormatState`), `schemas/content_schemas.py` (Thread `posts[{text}]`, Poll `{question, options, duration_minutes}`), `services/publishing.py` (`connected_publish_targets` `:6385`, `resolve_publish_targets` `:6397`, `dispatch_publish`, `_resolve_platform_content` `:294`), `services/pre_publish_validation.py`, `routers/leg_guard.py`, `services/platform_limits.py` (`POLL_LIMITS`, `MEDIA_COUNT_RANGES`), `services/video_constraints.py`, `routers/clients.py` dashboard platforms.
- Frontend: `components/campaigns/SocialPostEditors.tsx` (sections at `:501,631,756,840,920`, ref `:153-162`, save `:436`), new `DestinationCard.tsx` (split into header, format, media and text parts to stay near 300 lines each), `FormatSelector.tsx`, `FormatDraftPreview.tsx`, `FormatDraftingIndicator.tsx`, `DocumentRenderPanel.tsx`, `LegVideoPicker.tsx`, `StoryMediaChooser.tsx`, `MediaItemsManager.tsx`, `videoFit.tsx`, `hooks/useCampaignPostFormats.ts`, `hooks/useCampaignMedia.ts`, `hooks/useMediaTrayUploads.ts`, `lib/platformLimits.ts`, `lib/status.ts` (`postDisplayStatus`), `lib/types.ts`, `lib/api.ts`, `app/(app)/campaigns/[id]/ApprovalGateClient.tsx`, `approval-panel.tsx` (`selectedPlatforms` `:507`), `__tests__/components/ui/choice-migration.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] A: migration, inclusion endpoint, publish paths, `included` and `format_limits`, content endpoint, backend tests.
- [x] A: s20 DestinationCard (header, format and hint, lock, Not included, not connected line), footer counts included, tests.
- [x] B: s21 media section and picker, Move earlier and later, post text, Thread and Poll editors, saving, retire old pickers, tests.
- [x] Guard tests, `tsc`, full frontend and backend suites, lint shows no new errors.

**Acceptance Criteria:**
- Given a connected platform not in the Campaign, when the page loads, then its card shows "Not included", "Not in this Campaign." and "Add Instagram".
- Given an Instagram Reel selected, when the hint renders, then its duration limit matches backend `video_constraints.py`.
- Given a processing video on the post, when the user tries to change format, then the group is disabled with the written reason.
- Given a Carousel with three images, when the user activates "Move later" on the first, then the order changes and is saved for that post.
- Given a 2:10 video and a Facebook Reel, when the picker opens, then the video is disabled with the reason text.

## Design Notes

- **Fit reason wording.** The kit's example "Too long for a Facebook Reel: 2:10, limit 1:30" is not what the backend says. The picker shows the backend's message ("This video is 2 min 10 s long. Facebook Reels can be at most 1 min 30 s long."), so there is one source of truth and no second wording to drift.
- **Images have no fit check.** Media items carry no width or height, so the picker can only refuse images for the wrong kind or a full format. File problems still show after selection through validation.
- **Default inclusion.** Existing and new Campaigns include every connected platform until the user removes one. This matches today's publishing, where Instagram, Facebook and Threads publish fallback text when empty.
- **Adding does not write text.** Kit 6.3 says adding a platform "starts writing post text if the Campaign has notes". No per-platform writing endpoint exists, so that is Ask First and left out. An added platform shows its current text or fallback.

## Review Triage Log

### 2026-12-10 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 31 (high 5, medium 12, low 14)
- defer: 3 (blog targets still count for social-only Campaigns, a pre-existing dispatch behavior; exclusion kept after a reconnect; Publish now and Schedule onto the kit Button with s22)
- reject: 1 (post-formats query always on: the cards need it, and it only polls while a publish is in flight)
- high patches: unsaved text on other platforms lost when X switched to Thread or Poll; a Poll written from scratch could not be saved (no duration, now the platform default from `format_limits`); concurrent inclusion writes overwrote each other (Campaign row lock); removing a failed platform left the Campaign stuck (its result is dropped and the status recomputed, retry ignores it); removing the last scheduled platform (now refused with "This Campaign is scheduled. Keep at least one of its platforms, or cancel the schedule first.").
- medium patches: Plan My Week skips removed platforms; schedule list never empties into "All connected platforms"; content PUT checks the open publish run and drafting for this post only; picker Cancel drops pending uploads and never swaps a chosen item; ready uploads go through the pick check; draft edits typed during a save are kept; caption saves read the latest media order; format switch asks before dropping unsaved edits; footer shows "Add at least one platform to publish this Campaign."; removed platforms left out of retry and video status; poll choice count message; page refresh after Add or Remove.
- low patches: stable keys, error reindex and focus for parts and choices; "Add part" capped at `max_parts`; label and id wiring; Media heading level; one-line live summary for publish checks; "Adding" and "Removing" reasons; per-card format saving; Story always single-item; post items outside Media listed in the picker; glossary case and counters; leave guard covers all edits; format locked while a card upload is waiting.

## Suggested Review Order

**Inclusion (backend)**

- Entry point: inclusion and content routes, lock, schedule and retry rules.
  [`campaign_destinations.py:135`](../../../../backend/app/routers/campaign_destinations.py#L135)

- Publish targets skip removed platforms.
  [`publishing.py`](../../../../backend/app/services/publishing.py)

- The migration.
  [`f3c7a1d9e5b2`](../../../../backend/alembic/versions/20261210_1200_f3c7a1d9e5b2_add_excluded_platforms_to_campaigns.py)

**Destination card (s20)**

- Card, header, format and hint.
  [`DestinationCard.tsx`](../../../../frontend/components/campaigns/DestinationCard.tsx)

- Hint sentences from `format_limits`.
  [`formatHint.ts`](../../../../frontend/lib/formatHint.ts)

**Media and text (s21)**

- Card body by format.
  [`DestinationCardBody.tsx`](../../../../frontend/components/campaigns/DestinationCardBody.tsx)

- Selected media, order and picker.
  [`DestinationCardMedia.tsx`](../../../../frontend/components/campaigns/DestinationCardMedia.tsx)

- Pick reasons.
  [`mediaPick.ts`](../../../../frontend/lib/mediaPick.ts)

- Drafts and saving.
  [`usePostFormatDrafts.ts`](../../../../frontend/hooks/usePostFormatDrafts.ts)

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes.
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- expected: pass.
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Sign-off (s20):** not yet checked in a browser; needs Boris's look at the Campaign page on desktop and at 375px. The migration runs on the next deploy.
