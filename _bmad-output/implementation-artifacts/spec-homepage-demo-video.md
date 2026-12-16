---
title: 'Homepage hero demo video (Remotion, captured from the real app)'
type: 'feature'
created: '2026-12-14'
status: 'done'
baseline_commit: '706c216ebf260b7f1af203672e02b0bd5a53c5bc'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-homepage-seo-aeo-geo-restructure.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The homepage hero shows a static dashboard screenshot, so a visitor never sees the problem PersonPress solves or what they get from it. `HeroDemo` already takes a video; none exists.

**Approach:** Build a Remotion project in `video/` (same structure as Referscope's `C:\code\sourceplus\video`): Playwright captures the real local app signed in as a seeded demo account, Remotion animates the captures into a muted, looping, captioned film of about 40 s (16:9 master, 4:5 phone cut, poster), and the web-encoded master plus poster are wired into `Hero.tsx`.

## Boundaries & Constraints

**Always:** Story order: problem (an expert with ideas but no time, a stack of separate writing, clip and scheduling tools), then brand voice from a URL, one idea becomes a blog post plus posts for LinkedIn, X, Instagram, Facebook and Threads, AI clip suggestions from a recording, the approval gate, scheduled publishing, end card with the BrandMark and "Publish the expertise only you have." Brand tokens: Paper #F9F9F6, Ink #111111, Graphite #555555, Highlighter #FFF1B8, Border #E5E5E5; Playfair Display headlines, Inter body, fonts loaded from local files (no web fetch at render). Only shipped features (Shipped facts in the context spec). Demo data is fictional and generic, its website is `https://example.com`. Deterministic frame-based animation; captions readable (at least 2 s each, one at a time). Seed and capture refuse to run unless the database and app are on localhost. Backend for capture runs with the scheduler disabled and `ANALYTICS_ENABLED=false`; every seeded `scheduled_at` is in the future.

**Ask First:** Any change to `HeroDemo`/`HeroDemoVideo` behaviour beyond passing props. Showing any real client, account, handle or email in frame.

**Never:** Publish, approve-and-publish, or call any real platform while capturing. Touch existing users, clients or connections (never run `seed_local_connections.py`, which writes to every client). Commit credentials, captures of real data, or the demo password. Em-dash, double-dash, emoji, invented customers, testimonials or numbers. Voiceover or music. Push, PR, merge.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Visitor, motion allowed | homepage at 1280px or 375px | muted 16:9 video autoplays and loops, pause button works | poster shows until the video loads |
| Visitor, reduced motion | `prefers-reduced-motion: reduce` | poster image only, no video element | N/A |
| Seed against non-local DB | `DATABASE_URL` host not localhost/127.0.0.1 | script exits non-zero, writes nothing | message names the host |
| Seed run twice | demo user exists | demo rows replaced, no duplicates, other users untouched | N/A |
| Capture before seed | demo user missing | capture exits with a clear message | N/A |

</frozen-after-approval>

## Code Map

- `C:\code\sourceplus\video\` -- reference: `package.json` scripts (`capture`, `studio`, `render:master`, `render:phone`, `still:poster`), `remotion.config.ts` (jpeg frames, concurrency 2), `src/camera.ts` (keyed scale/pan, cover clamp), `src/ui/Caption.tsx`, `src/ui/ShotImage.tsx` (placeholder when a capture is missing), `src/fonts.ts` (FontFace + delayRender), `scripts/capture.mjs` (playwright-core with the Remotion chrome-headless-shell, HIDE_CSS, Turbopack "restart" websocket filter, fixed clock, privacy check, writes `measured.json`), `scripts/loop.mjs` (bundled ffmpeg encode + budgets). Reuse the patterns, not Referscope's brand.
- `frontend/components/marketing/home/Hero.tsx:5-48` -- poster constants and the `HeroDemo` call; add `videoSrc`, switch poster constants to the new poster.
- `frontend/components/marketing/home/HeroDemo.tsx`, `HeroDemoVideo.tsx` -- already muted, loop, playsInline, autoplay, pause button, reduced-motion poster; single `src` (MP4).
- `frontend/__tests__/components/marketing/HeroDemo.test.tsx`, `frontend/__tests__/app/HomePage.test.tsx` -- extend for the hero now passing a video.
- `frontend/components/brand/BrandMark.tsx:5` -- `BRAND_MARK_PATH`; the mark is this path plus the same path rotated 180 degrees in a 100x100 viewBox.
- Screens (signed in): `/clients/{id}?tab=voice` (`components/clients/ClientDetail.tsx`; profile JSON shape `frontend/lib/types.ts:569-614`; never `low_confidence`), `/campaigns/{id}` (`ApprovalGateClient.tsx`, `components/campaigns/SocialPostEditors.tsx:107-116`; a platform card shows only with a `platform_connections` row; Approve bar `approval-panel.tsx`), `/clients/{id}/clips/{recordingId}` (`RecordingPage.tsx`, `ClipReviewList`; recording `status='transcribed'`; the player needs the file set via `setInputFiles` whose fingerprint (`frontend/lib/clipping/fingerprint.ts`) equals `source_recordings.fingerprint`, else a "needs the recording file" banner), `/calendar` (`ContentCalendar.tsx`; active client from localStorage `personapress-active-client`; approved + future `scheduled_at` shows as Scheduled).
- `backend/app/db/repositories/models.py` -- `users` :73, `subscriptions` :90, `clients` :110, `platform_connections` :130, `campaigns` :193, `source_recordings` :565, `source_transcripts` :617, `clips` :746 (check constraints). `backend/scripts/seed_local_connections.py` -- local-only guard and `encrypt_credential`/`upsert_connection` pattern to reuse for the demo client only.
- Login: `POST /api/v1/auth/login`, cookie `session`; `frontend/proxy.ts` needs `verified` and `onboarding_completed` true in the DB before login. Subscription `active`, `plan_tier='agency'`, future `billing_cycle_end` (avoids the trial toast).
- Local servers: memory note on worktree servers (backend 8001 via a launcher that no-ops `scheduler.start`, frontend `next dev --webpack -p 3001` with `NEXT_PUBLIC_API_URL` and `JWT_SECRET`); local Supabase in Docker at `http://localhost:54321`, env in `C:\code\PersonnaPress\backend\.env.test.local` (never print it).

## Tasks & Acceptance

**Execution:**
- [x] `backend/scripts/seed_demo_video.py` -- local-only idempotent seed: demo user (`demo-video@example.com`, verified, onboarded, active agency subscription), password generated at first run and written to git-ignored `video/.demo-credentials.json`; one client with a full voice profile from `https://example.com`; fake-token connections for x, linkedin, instagram, facebook_page, threads on that client only; one `pending_approval` campaign with brain dump, blog and the five social posts; two or three approved campaigns scheduled in the coming week; one transcribed recording with transcript and four suggested clips -- every capture needs real rows. The email is `demo-video@example.com`, not a `.test` address: the API validates sign-in emails with pydantic `EmailStr`, which rejects special-use domains such as `.test`, so that account could not sign in; `example.com` is a reserved documentation domain (RFC 2606), so it stays fictional.
- [x] `video/` -- Remotion project: `package.json` (scripts `seed` note, `capture`, `studio`, `typecheck`, `render:master`, `render:phone`, `still:poster`, `export:web`), `remotion.config.ts`, `tsconfig.json`, `src/` (tokens, fonts from local woff2 with OFL text, formats, camera, shot list with frame ranges and captions, shots, end card with the mark), `scripts/capture.mjs` (signs in with the demo credentials, hides dev overlays, freezes the clock, privacy check fails on any email other than the demo one, writes `public/shots/*.png` and `src/measured.json`), `scripts/make-recording.mjs` (generates the demo recording file the seed fingerprints), `scripts/export-web.mjs` (encodes the master to H.264 MP4 1280x720 under 4 MB and the poster PNG 1280x720, copies them to the frontend), `README.md` (prerequisites and exact command order), `.gitignore` (node_modules, out, shots PNGs, credentials) -- the documented pipeline.
- [x] `frontend/public/videos/personpress-demo-16x9.mp4`, `frontend/public/images/landing/personpress-demo-poster.png` -- exported assets.
- [x] `frontend/components/marketing/home/Hero.tsx` -- pass `videoSrc`; poster constants point to the new poster (1280x720) with alt text describing the film.
- [x] `frontend/__tests__/app/HomePage.test.tsx` -- the hero renders a muted looping video with the new src and poster.

**Acceptance Criteria:**
- Given the seeded local app, when `npm run capture` then `npm run render:master`, `render:phone` and `still:poster` run in `video/`, then the MP4s (1920x1080 and 1080x1350, about 40 s, no audio track) and posters exist and show real app screens, not placeholders.
- Given the film, when it plays, then each caption is readable, the end card shows the mark and the tagline, and no frame contains an em-dash, double-dash, emoji, real person, real account or number not in the seed.
- Given the homepage at 1280px and 375px, when it loads, then the video plays muted and loops; with reduced motion only the poster shows.
- Given `frontend/`, when `npx tsc --noEmit`, `npx vitest run` and `npm run build` run, then all pass; `npm run typecheck` passes in `video/`.

## Design Notes

Storyboard, 30 fps, about 1230 frames: S1 0-6 s problem, kinetic type on Paper ("You have the ideas. Not the hours.") then four generic tool cards (writing, clips, scheduling, a notes doc) pile up ("Four tools, none of them in your voice."); S2 6-12 s voice tab, camera eases to the tone list ("PersonPress learns your voice from your website."); S3 12-22 s campaign page, slow pan blog to platform cards ("One idea becomes a blog post and posts for five networks."); S4 22-28 s clip review list ("Upload a recording. AI suggests the clips."); S5 28-32 s approve bar, press ring on Approve ("Nothing goes live until you approve it."); S6 32-37 s calendar week ("Approved posts publish on schedule."); S7 37-41 s end card, mark draws in, Playfair tagline, `personpress.com`. The last frames fade to the same Paper ground as frame 0 so the loop wraps cleanly. Captions: Ink card, Paper text, Inter 600, bottom-left; a Highlighter underline on one key word per caption at most.

## Verification

**Commands:**
- `cd video && npm run typecheck` -- expected: no errors.
- `cd frontend && npx tsc --noEmit && npx vitest run && npm run build` -- expected: all pass.

**Manual checks:**
- Watch the master at full size and the phone cut at phone size; scrub every caption.
- Browser preview of `/` at 1280px and 375px, then with reduced motion emulated.

## Suggested Review Order

**Homepage wiring**

- Entry point: the hero passes the film and its new poster to the existing slot.
  [`Hero.tsx:51`](../../frontend/components/marketing/home/Hero.tsx#L51)

- The proxy matcher skips /videos and mp4/webm so signed-out visitors can load the film.
  [`proxy.ts:93`](../../frontend/proxy.ts#L93)

- VideoObject JSON-LD describes the film for search and answer engines.
  [`page.tsx:158`](../../frontend/app/page.tsx#L158)

**Demo data safety**

- Local-only guard on the settings the session and storage actually use.
  [`seed_demo_video.py:76`](../../backend/scripts/seed_demo_video.py#L76)

- Deletes only demo-owned rows, children first through FK metadata.
  [`seed_demo_video.py:419`](../../backend/scripts/seed_demo_video.py#L419)

- Schedules land in one future week row, DST safe, so capture frames one row.
  [`seed_demo_video.py:375`](../../backend/scripts/seed_demo_video.py#L375)

- API launcher with the scheduler and analytics off, so nothing publishes during capture.
  [`run_api_no_scheduler.py:3`](../../backend/scripts/run_api_no_scheduler.py#L3)

**Capture and film**

- Privacy check fails on any non-demo email, handle or Client in frame.
  [`capture.mjs:210`](../../video/scripts/capture.mjs#L210)

- The storyboard as data: frame ranges and captions.
  [`shotList.ts:35`](../../video/src/shotList.ts#L35)

- Layers the scenes, captions and end card for both formats.
  [`Demo.tsx:19`](../../video/src/Demo.tsx#L19)

- Two-pass H.264 web encode to the 4 MB budget, copied into the frontend.
  [`export-web.mjs:42`](../../video/scripts/export-web.mjs#L42)

- Exact command order for a re-capture and re-render.
  [`README.md:35`](../../video/README.md#L35)

**Tests**

- Matcher keeps the film public and protected routes guarded.
  [`proxyMatcher.test.ts:17`](../../frontend/__tests__/proxyMatcher.test.ts#L17)

- Hero renders the muted looping film with its poster.
  [`HomePage.test.tsx:66`](../../frontend/__tests__/app/HomePage.test.tsx#L66)

- Seed guard, transcript, clip and schedule checks.
  [`test_seed_demo_video.py:33`](../../backend/tests/test_seed_demo_video.py#L33)
