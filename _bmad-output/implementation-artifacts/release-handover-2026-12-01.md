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

## 4. First things to check on staging (highest risk first)

1. **Thread and poll drafts are saved.** The "write only if still empty" database update used by Epic 27 thread and poll drafting may never match on a real database (the same pattern was found broken and fixed in the clip Campaign code). Select Thread or Poll for X on a campaign and confirm the draft appears and survives a reload.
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
2. CONFIRMED DEFECT, NOT FIXED: selecting Thread for the X post runs the `format_generation` job to `complete`, but `campaign_posts.content` stays `{}`. The UI says "Thread content is drafted automatically" and shows no draft. Suspected cause: the guarded update `update_campaign_post_content_if_empty` compares against a doubly encoded JSON value and never matches (the same pattern was found and fixed in the clip Campaign code in Story 31.10). Polls and the LinkedIn document very likely share it. Fix this first.
3. The onboarding voice preview shows the model's preamble ("Here's the rewritten version in that voice:") as part of the sample. Strip it.
4. The recovery sweep's new SQL (`recover_publish_continuations`) runs without error on Postgres.
5. Onboarding, voice ingestion and campaign generation work end to end against the real AI provider.

### Not done yet (in order)

1. Fix finding 2, then finding 3.
2. Walk the rest of section 4 and section 5 locally: video upload to local Storage (resume, overwrite probe), poll and document drafting, scheduled publish validation, deletion; then the clipping studio with a real recording (transcription, suggestions, trim, pause removal, reframe on a real face, captions, export, Create Campaign).
3. Cloudflare Tunnel so Instagram, Facebook and Threads can fetch video and so platform sign-in callbacks work. Decisions and cautions:
   - Hostname: the frontend image settings already trust `*.personnapress.com`; `personpress.com` (the domain the owner named) needs one line added to `frontend/next.config.ts`.
   - Local Supabase uses its well-known default keys and this CLI version offers no supported way to change them. Before exposing it: restrict the storage hostname so that only public file reads are open to the internet and everything else is limited to the owner's IP.
   - Show the owner the exact tunnel and DNS records before creating them.
   - Register the dev callback addresses in the X, LinkedIn and Meta developer apps.
4. Real test accounts on each platform for the publish step, then section 6.
5. Phase 2 as listed in section 9.

### Housekeeping left

- Eight old worktree folders under `.claude/worktrees/` and seven merged working branches are still on disk.
- While listing variable names in `backend/.env`, a command printed the first characters of eight lines of `GITHUB_APP_PRIVATE_KEY` into the session. Nothing left the machine. Rotate the key if strict handling is wanted.
