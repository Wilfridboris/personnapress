# PersonPress demo film

Remotion project for the muted, looping, captioned film in the homepage hero
(spec: `_bmad-output/implementation-artifacts/spec-homepage-demo-video.md`).
It is standalone: not part of the Next.js build.

The film is 41 s at 30 fps (1230 frames): the problem, brand voice from
a website, one idea becoming a blog post and five social posts, AI clip
suggestions from a recording, the approval gate, scheduled publishing, and an
end card with the mark and "Publish the expertise only you have." Every app
screen is a capture of the real local app, signed in as a seeded, fictional
demo account (`demo-video@example.com`, business "Example Advisory" at
`https://example.com`). Frame 0 and the last frame are the same Paper ground,
so the loop wraps cleanly. There is no audio track.

Outputs:

| File | What |
|------|------|
| `out/personpress-demo-16x9.mp4` | 1920x1080 master |
| `out/personpress-demo-4x5.mp4` | 1080x1350 phone cut |
| `out/personpress-demo-poster-16x9.png`, `-4x5.png` | posters (frame 400) |
| `frontend/public/videos/personpress-demo-16x9.mp4` | web encode, 1280x720 H.264, under 4 MB |
| `frontend/public/images/landing/personpress-demo-poster.png` | web poster, 1280x720 |

## Prerequisites

- Node 20 or later, then `npm install` here and `npx remotion browser ensure`
  (the capture uses Remotion's headless Chromium).
- Docker running local Supabase (`npx supabase start` in the repo root).
- `backend/.env.test.local` pointing at the local database and storage.
  The seed and the capture refuse to run unless the database, storage, app
  and API are on `localhost` or `127.0.0.1`.

## Command order

1. Make the fictional recording and cover image (the seed fingerprints the recording):

   ```sh
   cd video
   npm run make-recording
   ```

2. Seed the demo account. Only rows that belong to the demo user are written;
   running it again replaces them. The password is generated on the first
   run and kept in the git-ignored `video/.demo-credentials.json`, never printed.
   The three approved Campaigns are scheduled Mon, Wed and Fri of next week
   (one calendar week row, in `America/New_York`, which the capture also uses).
   The seed reads the talk script and timing from `src/recording/talk.json`,
   the same file the recording is rendered from.

   ```sh
   cd backend
   set -a && . ./.env.test.local && set +a
   .venv/Scripts/python -m scripts.seed_demo_video
   ```

   Never run `seed_local_connections.py` for this: it writes to every Client.

3. Start the API with the scheduler disabled and analytics off, on port 8001.
   `scripts/run_api_no_scheduler.py` replaces the scheduler's start and
   shutdown with no-ops before the app is imported, forces
   `ANALYTICS_ENABLED=false`, listens on 127.0.0.1 only, and refuses to start
   unless the database and storage are local. Nothing may publish or call a
   platform while capturing.

   ```sh
   cd backend
   set -a && . ./.env.test.local && set +a
   APP_URL=http://localhost:3001 .venv/Scripts/python -m scripts.run_api_no_scheduler 8001
   ```

4. Start the frontend on port 3001: `npx next dev --webpack -p 3001` in
   `frontend/`, with `NEXT_PUBLIC_API_URL` and `BACKEND_URL` set to
   `http://localhost:8001` and the backend's `JWT_SECRET` passed in.

5. Capture, then render (both URLs must be valid, local and on the same hostname):

   ```sh
   cd video
   npm run capture        # writes public/shots/*.png and src/measured.json
   npm run render:master
   npm run render:phone
   npm run still:poster
   npm run export:web     # encodes and copies the two homepage files into frontend/public
   npm run typecheck
   ```

6. Last step, always, right after the capture: stop the API from step 3 and
   remove the demo data. The seeded Campaigns are approved and scheduled and
   sit in the shared local database, so any backend with its scheduler on
   would try to publish them (with fake tokens) once they are due.
   `--remove` deletes every demo row, the uploaded cover image and the demo
   user. `video/.demo-credentials.json` stays (git-ignored), so the next seed
   reuses its password; delete it to start over.

   ```sh
   cd backend
   .venv/Scripts/python -m scripts.seed_demo_video --remove
   ```

   Rendering (step 5 after the capture) needs only the captures, not the database.

The capture never saves, approves, rejects or publishes anything. It fails
when the account holds any Client other than "Example Advisory", or when a
page shows an email address, an @handle or a platform account other than the
demo ones. It stops with a clear message when the demo account is missing
(run the seed), a page redirects or does not settle, an expected element is
not found, or the scheduled times have passed (run the seed again).

`npm run studio` previews the film. Until captures exist, each app scene shows
a labelled placeholder of the same size.

## Files

- `src/shotList.ts`: the storyboard as data (frame ranges, camera keys per
  format, focus frames, the press ring, captions, end card copy).
- `src/measured.json`: element rects from the last capture (CSS px).
- `src/Demo.tsx`, `src/shots/*`, `src/ui/*`: the film.
- `src/recording/*`: the fictional recording and the Campaign cover image;
  `talk.json` is the single source of the talk script, its timing and the
  recording format (read by the seed, the recording and `make-recording`).
- `scripts/capture.mjs`, `scripts/make-recording.mjs`, `scripts/export-web.mjs`.
- `backend/scripts/seed_demo_video.py`, `backend/scripts/run_api_no_scheduler.py`.
- `public/fonts/`: latin subsets of Inter and Playfair Display (SIL OFL 1.1,
  `public/fonts/OFL.txt`). Fonts load from these files only.
