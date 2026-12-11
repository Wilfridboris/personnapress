---
title: 'Batch 10: Post my media (s29, s30)'
type: 'feature'
created: '2026-12-11'
status: 'done'
baseline_revision: 'faf5d5b'
baseline_commit: 'faf5d5b'
review_loop_iteration: 0
stories: ['34-29', '34-30']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b09-lists.md'
warnings: ['implementers run in sequence: A backend, then B (s29 step 1), then C (s30 step 2 and the handover)', 'no migration (Boris, 2026-12-11: staging)', 'both stories need Boris browser sign-off after the build']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** People who start from a video or images have no way in: every Campaign starts from notes, a recording or a plan, and media can only be added to a Campaign that already exists.

**Approach:** **s29** adds a "Post my media" card to the Create dialog and a new route `/campaigns/new/media` whose step 1 uploads files to a per-Client staging area, each with its own progress. **s30** adds step 2 "Choose where it goes" (platforms preselected with the format the media fits, with backend reasons for the rest), then "Write posts" creates a social-only Campaign with origin "media", moves the files in, sets each post's format and media, and starts writing the text in the Client's voice; step 3 is the Campaign page with cards Writing.

## Boundaries & Constraints

**Always:**
- Kit 5.2 (the card) and 5.3 (the flow) are the design of record; fit reasons come from the backend, never frontend lists.
- **Staging (Boris, 2026-12-11), no migration.** Files are stored before any Campaign exists, with no `media_items` row:
  - Images: the `article-images` bucket at `{client_id}/media-staging/{uuid}_{stem}{ext}`, with the existing image checks (JPEG, PNG, WebP, magic bytes, 5 MB).
  - Videos: a resumable signed upload to `campaign-videos/media-staging/{client_id}/{uuid}.{ext}`; confirm probes the stored file with the existing video verification (MP4, MOV, real size, container) and records its facts.
  - Each staged file gets a server-signed token (the app's existing JWT signing, 24-hour expiry) holding client id, user id, kind, storage path, and for videos the verified facts. Later calls trust only the token, never facts sent by the browser. Another user's or Client's token is refused.
  - Caps per batch: 20 images and 5 videos. Rate limit the sign and upload routes like the Campaign video route.
  - An hourly sweep (added to the existing cleanup job) deletes staged files older than 24 hours plus 1 hour of grace. "Write posts" copies staged files into the Campaign's normal paths, then deletes the staged copies.
- **Backend (implementer A)**, new router under `/clients/{client_id}/media-staging` and `/clients/{client_id}/media-campaigns`, owner-scoped:
  - `POST .../media-staging/images` (multipart) returns `{token, kind: "image", url, name}`.
  - `POST .../media-staging/videos/uploads` returns a resumable ticket and a staged id; `POST .../media-staging/videos/{staged_id}/confirm` returns `{token, kind: "video", duration_seconds, width, height, status: "ready"}`; `DELETE` for either kind removes a staged file.
  - `POST .../media-campaigns/plan` with the ordered tokens returns one row per connected platform: `platform`, `chosen_format` or null, `formats` (each fitting format with its label), `text_only` (can post text without the media), `reason` (plain sentence when nothing fits, built from the existing video fit messages and media count, type and shape rules, e.g. "Threads: this video is 6:10; Threads takes up to 5:00."), plus `unconnected` platforms. Format choice reuses the clip planner's order (Reel, then Video, then Story for one video; Post, Carousel or Multi-image for images by count; Threads Carousel for mixed) and the same rules the media selection PUT enforces (counts, types blocked at publish such as WebP on LinkedIn, single video).
  - `POST .../media-campaigns` with `{items: [token, ...], platforms: [{platform, post_format}], text_only: [platform, ...], note}` (note 0 to 2,000 characters): checks the trial and the monthly Campaign limit, revalidates every choice against the plan rules, creates a `social_only` Campaign (`skip_image`, `pending_approval`) with `origin = {type: "media", platforms, item_count, copy_job_id}` and `brain_dump` = the note, copies the files into the Campaign and creates the media rows (videos `ready` with their facts, in upload order), calls `set_post_format` and `set_media_selection` per chosen platform with the seed content, creates the copy job and runs it after commit. One transaction; on failure it rolls back and deletes copied files. Returns `{campaign_id, job_id}`. At least one platform that takes the media is required.
  - Widen `CampaignOrigin.type` and the response origin validator to keep `"media"`.
  - Post text: generalise the clip copy job to origin "media" with a new `source_mode` ("media") and directive. It writes from the note, and when images are attached the model is also shown up to 4 of them with their alt text (Boris, 2026-12-11: note plus image view); a video with no note gets short posts in the Client's voice. Both providers (Anthropic and Gemini) accept the images. Captions are filled on every chosen leg whose content is still the empty seed, image legs included. Existing guards that apply to clip Campaigns while the copy job runs (approve, regenerate, revoice, retry route) apply to media Campaigns too; the Content list counts an open media copy job as Writing.
  - Tests for every route (scoping, tokens, caps, expiry, plan reasons and choices, create, rollback and file cleanup), the sweep, the job's media mode and image input, and the Content source.
  - Frontend types and API clients in `lib/types.ts` and a new `lib/mediaStagingApi.ts`.
- **s29 (implementer B)**: `components/create/CreateChoices.tsx` gains the "Post my media" card (lucide `ImagePlay`, kit 5.2 copy, second in order) linking to `/campaigns/new/media`. New `app/(app)/campaigns/new/media/page.tsx` and components under `components/media/`:
  - A small stepper "1 Add media, 2 Choose where it goes, 3 Review" (current step marked for screen readers).
  - A drop zone plus "Choose files" (accept JPEG, PNG, WebP, MP4, MOV). Each file is a `MediaThumb md` with its own progress, Processing while the video is confirmed, a plain failure reason and Retry; files can be removed. Unsupported or oversize files fail with the reason before upload.
  - "Continue" is enabled when at least one file has uploaded (videos may still be processing). Leaving with uploads running warns, as the Media tray does.
  - The staged items (tokens, names, previews) live in `sessionStorage` per Client so the flow survives a reload and the OAuth round trip; expired tokens drop with "This file expired. Add it again."
- **s30 (implementer C)**: step 2 and the handover, in `components/media/` and the media page:
  - Calls the plan endpoint; one row per connected platform on `ChoiceGroup` `multiple` `layout="cards"` (pattern of `ClipCampaignAction.tsx`): fitting rows ticked with "Instagram, Reel"; a per-row segmented `ChoiceGroup` limited to the row's `formats`; unfit rows unticked with the backend `reason`, selectable as "Text only" when `text_only`, otherwise disabled with the reason.
  - One foot line for unconnected platforms ("Connect Facebook or Threads to post there.") linking to Connections with `return_to=media`. The OAuth start routes for X, LinkedIn, Meta and Threads accept `return_to=media` (a fixed key, never a URL) and their callbacks then redirect to `/campaigns/new/media?step=2`; other values keep today's behaviour.
  - Optional "Anything to say about it?" (0 to 2,000 characters, counter near the limit) and "Write posts" (kit Button, loading "Writing posts", `disabledReason` when no platform takes the media). Errors (limit reached, expired file, trial) show as kit `InlineAlert` with the next step.
  - On success: clear the staged state, invalidate `["campaigns"]`, and open `/campaigns/{id}` (step 3). On the Campaign page the origin note shows "From media" and "Writing the post text in the Client voice." while the copy job runs (extend `CampaignOriginNote` and `campaignSourceLabel`); cards show Writing.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji, glossary names (never "draft"), `lucide-react` icons, kit components and tokens, guard tests pass.

**Ask First:** any migration; a PDF or document path (D6); a blog part; extracting video frames.

**Never:** new dependencies; `npm run build`; changes to the clip studio flow beyond sharing the copy job.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Entry | Create dialog, "Post my media" | `/campaigns/new/media` step 1 | |
| Video upload | 20-second MP4 | Thumb shows Processing, then ready; Continue enabled | Upload fails: reason and Retry |
| Fit | 0:20 vertical video, Instagram and LinkedIn connected | Instagram ticked "Reel", LinkedIn ticked "Video" | |
| Too long | 6:10 video, Threads connected | Threads unticked: "Threads: this video is 6:10; Threads takes up to 5:00.", "Text only" selectable | |
| Images | 3 JPEGs | Instagram Carousel, X Multi-image, LinkedIn Multi-image ticked | WebP on LinkedIn: reason shown |
| Write posts | Two platforms chosen | Campaign page opens; each card has format and media and shows Writing; Content lists it "From media" | Limit reached: InlineAlert, nothing created |
| Token abuse | Token from another Client | 403, nothing created | |
| Abandoned | Files staged, flow left | Staged files removed after about 25 hours | |
| OAuth trip | Connect Threads from step 2 | Returns to step 2 with files and choices kept | |

</frozen-after-approval>

## Code Map

- Backend: `routers/images.py` (checks :78-106, client upload :157), `routers/campaign_videos.py`, `services/video_assets.py` (`sign_video_upload` :269, `verify_stored_video` :479, `fits_for_meta` :223, sweeps :664-749), `services/video_constraints.py`, `services/post_formats.py`, `services/platform_limits.py` (`MEDIA_COUNT_RANGES`), `services/pre_publish_validation.py` (type checks), `services/clipping/clip_campaign.py` (`plan_platforms` :158, `apply_selection` :215, `create_campaign_from_clip` :352, `copy_export` :330), `services/clipping/clip_copy.py` (`is_clip_campaign` :93, `run_clip_copy` :232, `write_leg_captions` :195), `workers/clip_copy.py`, `integrations/generation_prompts.py` (`apply_source_mode` :1676), `integrations/anthropic_client.py:523`, `integrations/gemini.py`, `db/repositories/campaign_posts.py` (`set_post_format` :254, `set_media_selection` :827), `schemas/campaign.py` (origin :127-148), `routers/campaigns.py` (clip guards :313, :862, :1018, :1073), `services/campaign_list.py` (`_load_copy_jobs` :637), `workers/cleanup.py`, `routers/clips.py:774` (route pattern).
- Frontend: `components/create/CreateChoices.tsx`, `app/(app)/campaigns/new/page.tsx` (pattern), `hooks/useMediaTrayUploads.ts` and `components/campaigns/MediaTray.tsx` (drop zone, upload runners), `lib/videoUpload.ts`, `lib/videoAssets.ts`, `components/ui/MediaThumb.tsx`, `components/clipping/export/ClipCampaignAction.tsx`, `hooks/usePlatformConnections.ts`, `app/api/auth/{x,linkedin,meta,threads}/route.ts` and callbacks, `lib/oauthState.ts`, `components/campaigns/CampaignOriginNote.tsx`, `app/(app)/campaigns/[id]/ApprovalGateClient.tsx` (`campaignSourceLabel` :108).
- Tests: backend `services/test_clip_campaign.py`, `services/test_clip_copy.py`, `routers/test_clip_campaign_routes.py`, `services/test_campaign_videos.py`, `workers/test_cleanup.py`, `test_campaign_list.py`; frontend `components/create/CreateDialog.test.tsx`, `components/clipping/ClipCampaignAction.test.tsx`, `components/campaigns/CampaignOriginNote.test.tsx`, `app/api/auth/connectionStateLost.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] A: staging routes and tokens, plan, create, origin "media", copy job media mode with images, sweep, guards, types and API client, tests.
- [x] B: s29 Create card, media route, stepper, drop zone, per-file progress and retry, session state, tests.
- [x] C: s30 step 2 rows, formats, reasons, text only, connections line and OAuth return, note, Write posts, Campaign page origin note, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**Acceptance Criteria:**
- Given the Create dialog, when the user picks "Post my media", then `/campaigns/new/media` opens on step 1.
- Given a 20-second MP4 dropped, when upload completes, then its thumbnail shows Processing and Continue is enabled.
- Given a 0:20 vertical video and Instagram and LinkedIn connected, when step 2 loads, then Instagram is ticked as Reel and LinkedIn as Video.
- Given a 6:10 video, when step 2 loads, then Threads is unticked with "Threads: this video is 6:10; Threads takes up to 5:00."
- Given "Write posts", when the Campaign page opens, then each chosen card already has its format and media and shows Writing, and Content lists it as "From media".
- Given a staged token from another Client, when it is sent to plan or create, then the request is refused and nothing is created.

## Design Notes

- **Why staging and tokens:** `media_items.campaign_id` is NOT NULL; staging mirrors clip exports (stored before a Campaign, copied in at creation) and avoids a migration. The token stops the browser from forging video facts or another Client's paths.
- **One copy job for clips and media:** the clip job already writes only empty columns and seeded captions; media adds a source mode and image input.
- **Image view only:** videos have no poster or frame extraction on the server, so a video with no note is written from the Client's voice alone.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Manual checks (Boris sign-off):**
- Desktop and 375px: Create card, drop zone, per-file progress, stepper, step 2 rows and reasons, Write posts handover to Writing cards.

## Design Notes (build)

- **Staging contract:** routes under `/api/v1/clients/{client_id}/media-staging` (images, videos uploads and confirm, delete) and `/media-campaigns` (plan, create). Tokens are HS256 JWTs with `typ="media_staging"`, Client and user ids, bucket, path, kind and state, 24 hours; a session token is refused as a staging token and a staging token gets 401 as a session.
- **Create is idempotent:** sorted staged ids are stored on `origin.staged_ids` under a per-Client advisory lock; a repeat returns the existing Campaign with 200. Every 410 STAGED_FILE_EXPIRED names the tokens at `detail.error.detail.tokens`.
- **Unchosen connected platforms are excluded** on the new Campaign, so its page shows only the chosen destinations.
- **Text job:** media origin shares the clip copy job (new `source_mode` "media"); up to 4 images (3.75 MiB each, 12 MiB total) go to the model, with one retry without images if the provider refuses. Media regenerate and revoice return `MEDIA_CAMPAIGN_USE_RETRY`.
- **OAuth return:** the X, LinkedIn, Meta and Threads start routes keep only the fixed keys "onboarding" and "media"; a media return lands on `/campaigns/new/media?step=2&client={id}&connected={provider}` (the page switches to that Client when the user has it). The Connections page carries the return through the Meta page picker.
- **Writing on the Campaign page** now follows `origin.copy_job_id` for clip and media Campaigns while post text is empty.
- **Create card** follows the monthly Campaign limit like the notes card (kit 5.4).

## Review Triage Log

Three reviews (blind, edge-case hunter, acceptance auditor). 35 patches, 0 defers, 0 rejects.

- **High (patched):** Content rows never read Writing for media Campaigns; create was not idempotent (lost response, double click or two tabs made two Campaigns or a false "file expired"); a 410 did not name the expired files, so step 2 could loop on the same refusal.
- **Medium (patched):** copies leaked on cancellation and large videos hit a 60 s copy timeout; text only accepted on rows that fit media; images could exceed provider limits and fail the job; alt text numbered against the wrong image; confirm, delete, plan and create had no rate limit; the video staging sweep never rotated; OAuth return could land on another Client; old choices carried into a new batch; posting count included videos still being checked; Meta picker toast lost; AC 2, the leave warning and the Meta return were untested.
- **Low (patched):** media reused a clip error code; two seed builders; reason wording for several videos and singular images; limits defined in several places; image staging failure was 500; a test missing its assertion; media order on create untested; staging-token-as-session untested on a route; a wrong doc comment; a lint error in a test stub.

## Suggested Review Order

1. `backend/app/services/media_staging.py` (tokens, staging, sweep) and `services/media_campaign.py` (plan, create, idempotency).
2. `backend/app/routers/media_campaigns.py`, `services/clipping/clip_copy.py` (media mode, images), `integrations/generation_prompts.py`.
3. `frontend/hooks/useMediaStaging.ts`, `components/media/MediaFlow.tsx`, `AddMediaStep.tsx`.
4. `frontend/components/media/ChooseWhereStep.tsx`, `lib/oauthState.ts`, the auth routes, `app/(app)/campaigns/new/media/page.tsx`.
5. `frontend/components/campaigns/CampaignOriginNote.tsx`, `app/(app)/campaigns/[id]/ApprovalGateClient.tsx`.

## Verification Results (2026-12-11)

- Backend: 4478 passed, 51 skipped.
- `npx tsc --noEmit`: clean.
- Full `npx vitest run`: 2616/2617; the one failure was the onboarding "expired draft" autosave test (not touched), which passes alone (35/35).
- eslint on touched files: 1 error, the existing set-state-in-effect in `PlatformConnectionsClient.tsx` (14 errors at baseline).
- Not checked in a browser; s29 and s30 need Boris's sign-off (desktop and 375px, plus a real OAuth return and a real upload).
