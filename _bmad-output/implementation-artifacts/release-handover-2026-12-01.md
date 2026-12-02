# Release hand-over: rich media publishing and the clipping studio

Date: 2026-12-01. Branch: `feat/rich-media-publishing` at merge commit `8583c1c` (117 commits ahead of `main`, nothing pushed).

## State of the branch

- Backend tests: 3664 passed, 0 failed. Frontend tests: 1249 passed, 0 failed. Type check clean. Production build passes. One Alembic head: `b5d1e8f04a62`.
- Built in this run: Epic 22 (mobile), Epic 28 (image and document formats), Epic 29 (video upload and video formats), Epic 31 stories 31.1 to 31.12 (clipping studio, local mode), review close-outs for Epics 12 and 26, engine hardening, two retrospectives with their fix passes.
- NOT verified anywhere: a real PostgreSQL database, a real Supabase Storage project, any live social account, the live OpenAI API, a live LLM run for clip suggestions, a logged-in browser session of the clipping studio. Everything is tested against mocks, fakes, SQLite, and temporary browser harness pages.

Do not deploy this branch to production before the staging steps below.

## 1. Decisions waiting for the owner

1. Clipping allowances per plan (placeholders, in `backend/app/core/constants.py` `CLIPPING_PLAN_LIMITS`, mirrored in `shared/fixtures/plans/clipping_allowances.json`): trial 1 h transcription and 3 suggestion runs; starter 5 h and 10; growth 10 h and 20; agency 40 h and 80; longest recording 1, 2, 3, 4 hours.
2. Lapsed subscriptions get zero clipping allowance (stricter than client and campaign limits, which fall back to starter).
3. Instagram carousel is capped at 10 images until a live account confirms 20.
4. PNG images on Instagram carousels and Stories show a warning, not a block.
5. Facebook Reels and video Stories enforce the app's own 1 GB upload cap because Meta documents no maximum.
6. The LinkedIn video title is the Campaign title (not editable yet).
7. A Campaign made from a clip must include at least one video platform.

## 2. Server and environment

Handled by `deploy.sh`: two new Python packages (`pydyf`, `fonttools`), `alembic upgrade head`.

By hand, in the backend `.env`:

- `OPENAI_API_KEY`: confirm it is set (clip transcription uses `whisper-1`).
- `SUPABASE_ANON_KEY`: may be required by the browser's direct video upload.
- `VIDEO_UPLOAD_MAX_BYTES`: optional, default 1 GB.
- `MEDIA_FETCH_EXTRA_HOSTS`: only if older campaigns have images hosted outside the project's storage.
- `TRANSCRIPTION_PROVIDER`: optional, default `openai`.

Supabase:

- Buckets: `campaign-videos` (public; also holds clip exports under `clip-exports/`), `campaign-documents` (public), `recording-audio` (private). The code creates them on first use; confirm it worked.
- The plan's per-file size limit must allow video files up to the upload cap.
- CORS on the storage host must allow resumable (TUS) uploads from the site origin.
- PostgreSQL version: migration `b5d1e8f04a62` uses `NULLS NOT DISTINCT` on version 15 or later and a plain unique key otherwise.

No ffmpeg, no system packages, no nginx upload-size change.

## 3. Migrations to run on a staging copy first

In order: `9b124bc58957`, `be4ddcd305bd`, `cbaea88e6e0c` (Epic 27), `a7c2e9d41f38` (28.2), `d3b8f61a2c47` (restores `apscheduler_jobs` and two `post_metrics` indexes), `c1a5e2d7b934` (recordings), `f29b5397b2b6` (transcripts), `d48f16ca405d` (clips), `e7b2c4a91d30` (campaign origin, clip video link), `b5d1e8f04a62` (usage keys).

After `alembic upgrade head`: run `alembic check`; it must propose no drops and no `post_metrics` index changes. Confirm `apscheduler_jobs` exists.

REQUIRED before every release: run the campaign post repository tests on a real PostgreSQL database. Nothing else in the suite sees how JSONB values are stored, and no CI job runs them. Use a local database with the migrations applied (any other host is refused) and stop the local backend first: its recovery sweep works on the same rows. In PowerShell, from `backend`:

```
$env:TEST_POSTGRES_URL = "postgresql+asyncpg://<user>:<password>@127.0.0.1:54322/postgres"
.venv\Scripts\python -m pytest -q tests/db/test_campaign_posts_postgres.py
Remove-Item Env:TEST_POSTGRES_URL
```

Expected: 41 passed, none skipped. A skipped test means the variable was not set.

## 4. First things to check on staging (highest risk first)

1. **Thread, Poll and LinkedIn Document drafts are saved, and publish records work.** Draft saving was broken, is fixed, and was checked locally on 2026-12-01 (section 10, finding 2). The publish records had the same defect and have not been checked with a real publish. On staging:
   - Select Thread for X, Poll for X and Document for LinkedIn. Each draft appears and survives a reload; the Document shows its rendered PDF.
   - Resume after interruption: restart the API part way through a multi-step publish (an X thread, or a video while it is processing). The publish continues from the last recorded step and finishes; if the interrupted post call has an unknown outcome it stops and asks instead of reposting (section 7).
   - Claim expiry: after an interrupted run, a second run is refused while the claim is valid, and takes over once it has expired.
   - No duplicate post: after the resume and the takeover, the platform shows each post exactly once.
2. **Video upload to real storage.** Upload a 30 to 60 second 9:16 MP4 in a campaign; reload mid-upload and confirm it resumes; confirm it becomes ready and shows the per-platform fit list.
3. **Upload overwrite probe.** With the old upload token, attempt a resumable upload with `x-upsert: true` onto the confirmed object. It must be refused.
4. **One pull format and one push format.** Publish the video as an Instagram Reel and as an X video. Watch the status line, confirm both permalinks open, the campaign reads published, and the job is complete. Record processing times.
5. **Logs.** While publishing, confirm no `access_token=` and no upload URL appears in the logs.
6. **Format switch during processing.** On a second campaign, try to switch a Reel to Feed while it is processing. The switch must be refused and no Feed post may appear.
7. **Scheduled publish.** Schedule a campaign with a video leg a few minutes ahead and confirm it fires, re-validates, and publishes.
8. **Campaign and client deletion** with images, a document, a video, and a recording attached: no foreign-key failure, files removed from storage.

## 5. Clipping studio walk-through (desktop Chrome or Edge, logged in)

1. Clients, Clips, open a real recording of 10 to 60 minutes with a person speaking to camera.
2. Sound is prepared and uploaded; start transcription; confirm the transcript has punctuation and sensible word timing.
3. Find clips; judge whether the suggestions are good moments (suggestion quality has never been measured on a real run).
4. Select a clip: play it; drag and key a trim handle; turn on Remove pauses and listen to the cuts.
5. Reframe: run the analysis and confirm the crop follows the speaker's face (face detection has only ever run on a faceless test pattern).
6. Captions: try each of the six styles; correct a word; hide a word.
7. Export at 1080p: note the time; download the file and play it; confirm picture, crop, captions and audio sync.
8. Create Campaign: tick platforms; confirm the Campaign opens pending approval with the video attached and post text written in the Client's voice; approve and publish to one platform.
9. Open the Clips area on a phone: library readable, editor replaced by the capability message.
10. Try a phone-recorded vertical MOV, a 4K file, and a 60 fps file (none tested).

## 6. Live checks by platform

The full lists are in `epic-28-retro-2026-11-30.md`, `epic-29-retro-2026-11-30.md` and the "Needs live account verification" sections of `deferred-work.md`. The ones most likely to matter:

- **Instagram**: whether PNG is refused for feed, carousel and Story; carousel limit 10 or 20; real Reel processing time against the 5 minute wait; whether Stories count toward the daily publishing limit.
- **Facebook**: hosted-file upload with the `Authorization: OAuth` header on API v25.0 for Reels and Stories; whether processing happens before or after the finish call; the real size ceiling.
- **X**: 2 to 4 image posts in order; video segment upload and resume; the error body for a missing media permission; processing times against the 30 minute wait.
- **LinkedIn**: whether `GET /rest/documents/{urn}` works with write scopes alone (if it returns 403, every document post fails); organization posts under the current app tier; video part layout and ETags; whether the upload PUT needs no auth.
- **Threads**: mixed carousel order and permalink; whether a Bearer header is accepted (the token currently travels in the URL, kept out of logs by the logger level).
- **OpenAI**: the `whisper-1` word list shape (punctuation), and note that `whisper-1` is marked deprecated with no shutdown date.

## 7. Known limits of the first release

- Clipping is desktop Chrome or Edge only, with local export only. Cloud export, hands-off cloud mode and YouTube import are not built.
- No TikTok or YouTube Shorts publishing.
- New formats do not appear in analytics (Epic 30).
- Background jobs (transcription, suggestions, copy drafting) run inside the API process; an API restart during a run fails it and the user retries.
- Lost platform responses: the app stops and asks instead of reposting; only Instagram and the Facebook video finishes can check for themselves.
- The LinkedIn document wait and Instagram image waits still hold a worker for up to 5 minutes.
- Captions do not lay out right-to-left or no-space scripts properly.
- No clip delete; no cancel for a running suggestion job.
- Images hosted outside the project's storage are refused for X and LinkedIn multi-image (set `MEDIA_FETCH_EXTRA_HOSTS` to allow an old host).

## 8. Accounts to create for phase 2

- Modal (cloud export and hands-off cloud mode): `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET`.
- TikTok for Developers app with Content Posting API access (audit needed for public posting).
- Google Cloud project with the YouTube Data API, OAuth consent screen verification.
- Cloudflare R2 bucket and keys (video storage, Epic 33).

## 9. Phase 2, in recommended order

1. Story 33.0 shared publisher template (before any new platform).
2. Epic 31 retrospective and fix pass (not run yet; every 31.x story recommended a follow-up review).
3. Stories 31.13 and 31.14 (cloud export and hands-off cloud mode on Modal); 33.3 concurrency limits with them.
4. Epic 32 (TikTok and YouTube Shorts).
5. Epic 30 (analytics repoint, drop `PublishedPost`, Meta API version).
6. Story 33.1 (worker process and durable queue), Story 33.2 (R2).
7. Story 31.15 (YouTube link import), only if the owner accepts the recorded risks.

## 10. Local test environment and where the work stopped (2026-12-01)

A local environment now exists so the app can be tested without touching production data. Work stopped right after it was brought up and logged in. Everything below this line is the resume point for the next session.

### What exists

- `supabase/config.jsonc`: local Supabase stack (Postgres 17 and Storage; file size limit raised to 1 GiB). Started without auth, realtime, studio and the other services the app does not use.
- `backend/.env.test.local` (git-ignored): overrides loaded on top of `backend/.env`: local `DATABASE_URL`, `SUPABASE_URL=http://localhost:54321`, the local storage keys, blank `SENTRY_DSN` and `RESEND_API_KEY`, `ANALYTICS_ENABLED=false`, plus `LOCAL_TEST_EMAIL` and `LOCAL_TEST_PASSWORD` for the test login. API keys for the AI providers and OpenAI come from the existing `backend/.env`.
- `backend/scripts/seed_local_connections.py`: adds placeholder connections (fake tokens) for X, LinkedIn, Instagram, Facebook and Threads to every Client; refuses to run on a non-local database.
- `.claude/launch.json`: starts the frontend dev server on port 3000.
- Local data (kept in Docker volumes across `supabase stop`): one verified test user on a growth trial, one Client "Local Test Co" with a real voice profile, one generated campaign, five placeholder connections.

### How to start it again

```
npx supabase start -x gotrue,realtime,imgproxy,mailpit,postgres-meta,studio,edge-runtime,logflare,vector,supavisor
cd backend
set -a && . ./.env.test.local && set +a
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal: `npm --prefix frontend run dev`, then open `http://localhost:3000/login`. Use `SUPABASE_URL` with `localhost`, not `127.0.0.1`: the frontend image settings only trust `http://localhost`. To stop: `npx supabase stop` (keeps data; add `--no-backup` to wipe).

### Findings from the first run on a real database

1. All migrations apply on PostgreSQL 17 and `alembic check` reports no drift. Two older migrations (`4317d2f4b9b7`, `5c08a8909153`) failed on a fresh database because they dropped the `apscheduler_jobs` table unconditionally; both now use `DROP ... IF EXISTS`. Backfill migrations ran on an empty database only, so their data handling is still unproven.
2. FIXED (2026-12-01, `spec-fix-jsonb-double-encoding.md`): selecting Thread for the X post ran the `format_generation` job to `complete`, but `campaign_posts.content` stayed `{}`. Six statements in `backend/app/db/repositories/campaign_posts.py` encoded their JSONB value twice, so Postgres received a JSON string instead of an object or array.
   - Wider impact: Thread, Poll and LinkedIn Document drafts were never saved, and every publish record in `meta` was stored as text the publisher could not read: `publish_progress`, `publish_failure`, `publish_claim`, `publish_attempt`, `publish_continuation`, `publish_checkpoint`, `publish_timeout`. Recorded steps were not recognised on resume, a claim could not be renewed, released or taken over after expiry, the continuation sweep found nothing, and the stranded leg sweep failed.
   - The value is now encoded once, in one helper (`_as_jsonb`). No data repair is needed: the branch was never deployed and `main` has none of this code.
   - Checked on the local app against local Postgres and Storage: X Poll, X Thread and LinkedIn Document (PDF rendered) are drafted and survive a reload. Nothing was published.
   - Text recorded in `meta` is cleaned before it is stored, because PostgreSQL refuses NUL and unpaired surrogates in JSONB: NUL is dropped and an unpaired surrogate becomes U+FFFD. The helper raises `TypeError` for anything but a dict or list.
   - Tests: `tests/db/test_campaign_posts_postgres.py` (real database, opt-in; command in section 3) has 41 passed, none skipped. On the old code 28 of them fail. `tests/db/test_campaign_posts_jsonb_encoding.py` (every run, no database) has 39 passed; on the old code 26 fail. Full backend suite without a database: 3713 passed, 31 skipped, 0 failed.
3. FIXED (2026-12-01, `spec-fix-voice-preview-preamble.md`): the onboarding voice preview showed the model's preamble as part of the sample. Checked with six live calls, all clean. In one of them the model returned the source sentences unchanged (a quality matter, not the preamble).
4. The recovery sweep's new SQL (`recover_publish_continuations`) runs without error on Postgres.
5. Onboarding, voice ingestion and campaign generation work end to end against the real AI provider.

### Second local session (2026-12-01): walked and found

Walked on the local app with generated media (a test pattern with computer speech; no real person, no publish):

- Video upload to local Storage: 30.7 MB 9:16 MP4, resumed after one dropped chunk, confirmed, all eight fit checks shown. There is no resume after a page reload by design (leaving the page warns and the upload is dropped), so the reload check in section 4 item 2 does not apply.
- Overwrite probe: the old token is refused on the signed TUS path with and without `x-upsert` (creation answers 201, the data is refused with 409) and on the signed PUT (409); the file is unchanged.
- Client deletion with a campaign, a thread, a rendered document, a video and a recording (without audio files): 204, no rows or files left.
- Clipping studio: sound preparation, transcription (369 words in about 15 s, punctuated), 3 suggestions, accept, pause removal (24.1 s to 20.7 s), captions, face analysis fallback (no face), 1080p export (13.6 s; H.264 1080x1920 30 fps with AAC; captions and crop correct), Create Campaign (five posts drafted with the video attached), phone capability message.

Found and fixed:

6. Every signed video upload and clip export upload was refused (403): the app used `/upload/resumable`; signed uploads need `/upload/resumable/sign`.
7. The suggestion status route answered 500 on every check while a run was active (a rollback expired the recording). It now commits. Other rollbacks on failure paths of background jobs were not audited for the same problem.

Found and fixed in the third session (2026-12-01, tested with a 47 s 1080p60 game stream with a webcam face):

8. Suggested clips start and end on sentences (from punctuation; segments only where there is none), and a moment a little under 15 s grows by whole sentences instead of being dropped. Live runs: every kept clip has sentence edges, 4 to 6 per run against 2 to 4 before. The opening and the ending are whole sentences, not always the best ones: growth can run into the next topic.
9. Page titles no longer repeat the brand; a drafted social or clip Campaign no longer shows "Generating...".
10. The Campaigns page shows loading until the Client is known, and an error (not "No campaigns yet") when the list cannot be loaded.
11. A format drafting job whose draft was not saved now fails instead of reporting success.
12. The crop left the speaker for rare, unsure detections in the game picture (10 camera moves). These are ignored; the crop now holds on the speaker (checked on 10 frames).
13. A new clip's default caption style (Bold outline, "heavy capitals") started with capitals off.
14. Opening a file that was already prepared or transcribed failed from the library ("The audio for this recording is already prepared"); it now reopens.

Found, not fixed:

15. After pause removal above 0.6 s, gaps of about 0.9 s can remain: Whisper stretches word starts and ends into silence. A fix needs the sound itself (silence detection), not word times, or it would cut speech.
16. The game stream gave no suggestions in four runs: the prompt asks for a complete thought that stands alone, and reactions are not. A run that finds nothing is now given back (up to three in a row per recording, then it counts, so paid model calls stay bounded) and says "This run was not counted."; checked live (2, then 3 while running, then 2). Tests: `tests/db/test_suggestion_usage_postgres.py` (2, opt-in like the other Postgres file).

17. FIXED (2026-12-01): a publish cut off by a crash left its job "in progress" for good, gave no sign on the page, and "Publish now" would have posted to every platform again. Now:
    - Every two minutes the recovery sweep closes such a job once nothing owns it any more (no run here, no continuation, no unexpired claim), re-checked under a row lock. Each platform gets a result only from proof: recorded steps without an open attempt resume ("stopped part way", Retry sends only the rest); otherwise "may already be live, check first" ("Post again anyway"). A publish that never started changes nothing.
    - Each publish records the exact platforms it is for (same rules as the publisher); the sweep never guesses.
    - Publish now and Schedule are refused (409) while a publish of the campaign is open or scheduled, under a lock on the campaign row; a run also refuses to start if another publish of the campaign is open or its job is gone; cancelling a schedule that already started is refused.
    - Retry is refused while a job is open and for any platform that posted (including text-only and already published); it locks the job row first.
    - The page locks Publish now and Schedule while a publish is open, hides Retry meanwhile, and labels a failed publish "Publishing Failed" (it said "Generation Failed").
    - Four independent reviews; tests in `tests/workers/test_interrupted_publish.py` and the route tests. Checked live with a simulated crash (no post).

18. FIXED (2026-12-02): scheduled publishes fired hours late on any host not set to UTC. The schedule, reschedule, headless article and roadmap routes passed a naive UTC time to APScheduler's DateTrigger, which reads it as local time (here: 05:10 UTC stored as 10:10 UTC). Every trigger now carries `timezone=timezone.utc`; a test pins it. Production is unaffected only if its server clock is UTC: check before relying on it.

Scheduled publish checked live (2026-12-02): an X video ("Scheduled publish test, please ignore.", the 40 s test video) scheduled 3 minutes ahead fired on time, passed the fire-time check, uploaded in chunks (about 20 s), waited for X processing (about 12 s) and posted 38 s after firing: https://x.com/fastiads/status/2127997629812367581. Publish now was refused while it was scheduled; afterwards the campaign was published with its schedule cleared and the scheduler entry gone; no token or upload address in the logs.

Not walked: manual crop, MOV and 4K files, recording-audio file deletion, and any publish not listed above. Walked: 60 fps source, a real face, manual clip from the transcript, scheduled publish, and (2026-12-02, below) format switch during processing, trim handle drag, caption styles, word correction.

Checked through the tunnel on 2026-12-02 (no post):

- Format switch while a Reel is processing: a scratch campaign (removed afterwards) held an Instagram Reel leg with a processing continuation due in an hour. The page showed "Instagram: processing the video, 40 percent done". In edit mode the Feed choice is still clickable, but the PATCH answers 409 `MEDIA_PUBLISH_IN_PROGRESS`, the page shows "This post is being published. Wait for the result before changing it." and Reel stays selected; the leg was unchanged. Small gap: the format choices are not disabled while a leg is processing.
- Clipping studio, on the accepted "Small Teams Are Your Advantage" clip: the trim handles drag and snap to words (end moved 2:29.1 to 2:25.5, saved); all six caption styles save, and Bold outline turns capitals on; correcting a word ("office" to "studio") saves as `{"311": "studio"}` and its undo button clears it. An unsaved trim on the exported clip was cancelled and left the clip unchanged.
- Manual crop and face analysis stay disabled until the recording file is picked again on the computer, so they and the MOV and 4K files need a file pick in Chrome (the desktop browser pane cannot pick files).
- LinkedIn company page: `backend/.env` had `LINKEDIN_ORG_POSTING_ENABLED` off and `frontend/.env` had `NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED=false`; both are now overridden to on in git-ignored local files (`backend/.env.tunnel.local`, `frontend/.env.production.local`, `frontend/.env.development.local`). The LinkedIn connection was redone and targets the FastiAds page (organization 119064214) with `w_organization_social` and `rw_organization_admin`. Production needs the same two flags on before company page posting works there.

Live brand posts through the tunnel on 2026-12-02, each approved by the owner with its exact text, sent one platform at a time through the owner's session (`POST /campaigns/{id}/publish` with one platform), each job ran once and completed, and each leg kept only `publish_progress` in `meta`:

- LinkedIn company page video (FastiAds): 14.5 s 1080x1920 H.264 with silent AAC, title from the file name ("FastiAds budget protection"): https://www.linkedin.com/feed/update/urn:li:ugcPost:7533947034345832448 (text and video checked on LinkedIn).
- LinkedIn company page document (FastiAds): the 5 slides rendered by the app (6 pages with the cover) through the regenerate route without redraft: https://www.linkedin.com/feed/update/urn:li:ugcPost:7533947168282484736 (title, text and document viewer checked).
- Facebook Page Reel (Travylgo): https://www.facebook.com/reel/4462068654017132/ . The page needs a login, so it was checked through the Graph API: published, ready, full description, 14.5 s, no copyright match.
- X with 3 images (@fastiads): https://x.com/fastiads/status/2128181788006547833 (text and 3 images checked on X).
- Campaigns `...f1` to `...f4` hold these posts and stay. Media was made locally (text slides, no logos), stored in `campaign-videos` and `generated-images`, videos checked with `verify_stored_video`.
- Seen while uploading: `supabase_storage.upload_file` sends `.mp4` as `application/octet-stream`, which a bucket limited to video types refuses (415). The app's own video path uses signed uploads, so only server-side uploads of video would meet this.
- Seen on X: the profile's display name reads "FasiAds" (missing t). That is the account's name on X, not the app.

### Not done yet (in order, updated 2026-12-02)

1. Deferred by the owner on 2026-12-02 (resume with the tunnel, see `plan-cloudflare-tunnel-local-test.md`):
   - Threads: connect it first (separate developer app), then a test post.
   - Limits only a real account shows: Instagram PNG refusal and carousel limit (10 or 20), Threads mixed carousel order. (X with 3 images passed; 2 and 4 not tried.)
   - Clipping studio leftovers: manual crop, phone MOV and 4K files (need the file picked in Chrome).
2. Decide on finding 15 (pause gaps need silence detection) and on reaction videos (16).
3. Before release: check the production server clock is UTC or deploy `f50f849`; check the production `generated-images`, `article-images` and `campaign-documents` buckets are public; check the LinkedIn app ids match between frontend and backend in Vercel and on the server.
4. Phase 2 as listed in section 9.

Done since 2026-12-01: the Cloudflare Tunnel (plan file), live posts on X (thread, crash resume, scheduled video) and Instagram (Reel), findings 17 and 18.

### Housekeeping left

- Eight old worktree folders under `.claude/worktrees/` and seven merged working branches are still on disk.
- While listing variable names in `backend/.env`, a command printed the first characters of eight lines of `GITHUB_APP_PRIVATE_KEY` into the session. Nothing left the machine. Rotate the key if strict handling is wanted.
