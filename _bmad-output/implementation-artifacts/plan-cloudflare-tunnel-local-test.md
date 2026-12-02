# Plan: Cloudflare Tunnel for local publishing tests

Date: 2026-12-01. Status: Cloudflare items created on 2026-12-01 with the owner's approval (see "Created" below). Local settings are done. 

## Goal

Let Instagram, Facebook and Threads fetch test media from the local machine, and let platform sign-in return to the local app, without exposing anything else and without touching production.

## What was found

- `personpress.com`: active in the owner's Cloudflare account, Free plan, no DNS records. Safe to use. SSL "Full", minimum TLS 1.0, no custom rules, Bot Fight Mode off.
- `personnapress.com`: production (Vercel, API droplet, Google mail, Resend). **Not changed by this plan.**
- One tunnel exists, `fastiads-staging` (down), from another project. Left alone.
- Zero Trust is already set up. The only sign-in method is "Cloudflare account, members only", which is enough: no new identity provider.
- `cloudflared` is not installed on this machine.
- Platform sign-in is a browser redirect. No platform server needs to reach the app, so the app can sit behind a login.
- Only Instagram, Facebook and Threads fetch from us, and only public media files, with GET or HEAD. X and LinkedIn receive pushed files.
- Local Supabase uses well-known default keys. Its API must never be reachable from the internet.

## Created (2026-12-01)

- Access application "PersonnaPress local app" on `app.personpress.com`, one allow policy (owner's email), Cloudflare sign-in only, 24 hours.
- Two block rules and one cache bypass rule for `media.personpress.com`; Always Use HTTPS on; minimum TLS 1.2. The path rule also covers the raw path, `%5c` and `%25`.
- Tunnel `personnapress-local` with the rules below (token never read), status inactive.
- CNAME records `app` and `media`, proxied.

Checked from outside with the tunnel stopped: `app` (page, API, callback, forged header) goes to the login; `media` answers 403 for every other path, method and path trick, and a tunnel error (530) for allowed public paths; other names do not resolve. `personnapress.com`: 15 records, none changed. Not checked yet: the owner's login, and everything that needs the tunnel running.

## Checked with the tunnel running (2026-12-01)

- Media: video range 206, video HEAD, image and PDF 200. Refused: every Storage API, REST and auth path and every write, also with the local service key; path tricks 403; double slashes 404 at the tunnel.
- App: every page, API route, callback, documentation path, forged login header and forged cookie goes to the Cloudflare login; nothing reached the API log.
- `cloudflared` runs by hand, not as a service; two connections. Windows Firewall is on, the network is Public, and no inbound rule named for Docker exists.
- The owner's Cloudflare login and the test login work; dashboard, campaigns, campaign review (image, video, 8 fit checks, PDF) and connections load through the tunnel with no API error.
- Upload from `https://app.personpress.com` to `localhost:54321`: the desktop app's browser pane denies local network access, so it fails there. Not tried in Chrome, which asks first. The local test media was pointed at `media.personpress.com` in the local database instead (`campaigns.image_url`, `media_items.url`, `campaign_posts.meta`, `clips.export`), so it only loads while the tunnel runs; replace the address back for localhost mode.
- Not checked: a real recording-audio object (none is stored; its path is refused).

## First live publish (2026-12-01)

- X connected as @fastiads through the tunnel. Meta connected as Travylgo (Instagram and Facebook Page); nothing posted there.
- Two-post test thread ("Testing a scheduled post tool, please ignore. 1 of 2" and "2 of 2"), approved by the owner, published to X only: https://x.com/fastiads/status/2127922721631739918
- Each post sent once, in order, replying to the first (checked on X). `publish_progress` stored as an array with both steps; no publish claim or attempt left behind; job complete; no token in the logs; no errors.
- Thread text cannot be edited in the app; it was set in the local database for this test.
- The campaign shows "published" although only X was published (only X was asked for).
- Instagram Reel on Travylgo, approved by the owner: the 40 s 1080x1920 test video, caption "Test post, please ignore": https://www.instagram.com/reel/DgbRhrhv7_H/ (checked on Instagram). Instagram fetched the video through `media.personpress.com`. Container created, processing not finished on the first check, so the publish was saved as a continuation and the recovery sweep finished it about a minute later (about 70 s in total). Afterwards only `publish_progress` (an array) remains in `meta`: no continuation, checkpoint, claim or attempt; job complete; no token or media address in the logs.
- A published campaign cannot change its Instagram format in the app; the Reel leg was set in the local database for this test.
- **Crash during a thread (X, @fastiads, two posts marked as a resume test):** a temporary database trigger paused the run just before post 2 (removed afterwards); the API was then killed. After the restart nothing resumed on its own. A second publish within 15 minutes was refused ("already being published") and posted nothing. After the crashed run's lock expired, a new X-only publish sent only post 2, as a reply to post 1. On X each post appears once, in one thread: https://x.com/fastiads/status/2127929644741492986
- **Found:** (1) the publish job of the crashed run stays "in progress" for good; nothing closes it. (2) The campaign page says only "Approved" with "Publish now", nothing about post 1 being live or about the 15-minute wait. (3) "Publish now" publishes to every connected platform, so a recovery from the page would also post to the other platforms.

## Design

| Public name | Goes to | Who can reach it |
|---|---|---|
| `app.personpress.com/api/v1/*` | `http://127.0.0.1:8000` (API) | The owner only, through Cloudflare Access |
| `app.personpress.com/*` | `http://127.0.0.1:3000` (frontend) | The owner only, through Cloudflare Access |
| `media.personpress.com` public object paths of 4 buckets | `http://127.0.0.1:54321` (Storage) | Anyone, GET and HEAD only |
| Anything else | Answer 404 | Nobody |

Why this shape:

- App and API share one hostname, so the session cookie, CORS and the Access login work without cross-site problems.
- Uploads and all Storage API calls stay on `localhost:54321`. The service key never leaves the machine, and no IP allow list is needed.

## Exact Cloudflare changes (zone `personpress.com` only)

### 1. Tunnel

Name `personnapress-local`, configuration managed in Cloudflare. Rules, in order:

```yaml
ingress:
  - hostname: app.personpress.com
    path: ^/api/v1(/|$)
    service: http://127.0.0.1:8000
    originRequest: { access: { required: true, teamName: calm-truth-4dd1, audTag: [<Access app tag>] } }
  - hostname: app.personpress.com
    service: http://127.0.0.1:3000
    originRequest: { access: { required: true, teamName: calm-truth-4dd1, audTag: [<Access app tag>] } }
  - hostname: media.personpress.com
    path: ^/storage/v1/object/public/(generated-images|article-images|campaign-videos|campaign-documents)/
    service: http://127.0.0.1:54321
  - service: http_status:404
```

`access.required` makes the tunnel itself refuse requests without a valid login, so a mistake in the Access app does not expose the app.

### 2. DNS records

| Type | Name | Content | Proxy |
|---|---|---|---|
| CNAME | `app` | `<tunnel id>.cfargotunnel.com` | On |
| CNAME | `media` | `<tunnel id>.cfargotunnel.com` | On |

### 3. Access application

- Self-hosted, `app.personpress.com`, session 24 hours.
- One policy: Allow, email equals the owner's Cloudflare account email.
- No application on `media`.
- Create this **before** the DNS records.

### 4. Firewall rule (action: Block)

```
http.host eq "media.personpress.com" and not (
  http.request.method in {"GET" "HEAD"} and (
    starts_with(http.request.uri.path, "/storage/v1/object/public/generated-images/") or
    starts_with(http.request.uri.path, "/storage/v1/object/public/article-images/") or
    starts_with(http.request.uri.path, "/storage/v1/object/public/campaign-videos/") or
    starts_with(http.request.uri.path, "/storage/v1/object/public/campaign-documents/")
  )
)
```

Plus a second block rule for the same host when the path contains `..`, `%2e` or `%2f`.

### 5. Zone settings

- Cache rule: bypass for `media.personpress.com` (a deleted file disappears at once).
- Always Use HTTPS: on. Minimum TLS: 1.2.
- Keep Bot Fight Mode off; it can block Meta's fetchers.

Cost: none on the current plans.

## Code changes (done 2026-12-01)

1. `SUPABASE_PUBLIC_URL` (optional origin, checked at startup): used only to build and recognise public links. Uploads and Storage API calls keep `SUPABASE_URL`. Empty means no change.
2. The `generated-images` bucket was created private on a fresh project, so every campaign image link answered 400. Buckets that hold public links are now created public, and a private one is made public at the next upload (only the flag is sent; its limits stay). Checked on local Storage: an existing campaign image went from 400 to 200, `recording-audio` stayed private. In production this does nothing if the buckets are already public; if one is private, the first public upload after deployment makes it public.
3. `next.config.ts` trusts images from the host of `SUPABASE_PUBLIC_URL` (public object paths only); the frontend build needs the same value. Use a production build for tunnel tests (`next build`, `next start`), so `allowedDevOrigins` is not needed.

Still to do by hand when switching: links stored so far start with `http://localhost:54321`. Upload new test media, or rewrite the local rows once.

## Local settings (done 2026-12-01, git-ignored files only)

| File | Used when | Holds |
|---|---|---|
| `backend/.env.test.local` | Always, locally | Local database and storage, plus new local-only `JWT_SECRET` and `CREDENTIAL_ENCRYPTION_KEY`, blank Stripe keys |
| `backend/.env.tunnel.local` | Loaded after it, tunnel mode only | `APP_URL`, `SUPABASE_PUBLIC_URL` |
| `frontend/.env.development.local` | `next dev` | The same `JWT_SECRET`; disabled Stripe and Resend keys |
| `frontend/.env.production.local` | Any local `next build` and `next start` | The same, plus the tunnel addresses |

While `frontend/.env.production.local` exists, every local production build uses the tunnel addresses. Remove or rename it for other local builds. If `JWT_SECRET` changes, change it in all three files that hold it. The placeholder connections were seeded again (5 of 5 readable with the new key).

Checked: login, API and frontend accept the same session in both modes; public links use `media.personpress.com` while Storage calls stay on localhost; X, LinkedIn, Meta and Threads sign-in return to `https://app.personpress.com/api/auth/<platform>/callback`; no localhost address or key in the browser files of the tunnel build.

### Start in tunnel mode

Stop the localhost backend and dev server first (same ports).

```
cd backend
set -a && . ./.env.test.local && . ./.env.tunnel.local && set +a
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```
cd frontend
npx next build
npx next start -H 127.0.0.1 -p 3000
```

```
cloudflared tunnel run
```

`cloudflared` reads the token from the `TUNNEL_TOKEN` user variable. Run it only during tests.

## Callback addresses the owner adds in each developer portal

Add, do not replace. The production addresses stay.

| Platform | Address |
|---|---|
| X | `https://app.personpress.com/api/auth/x/callback` |
| LinkedIn | `https://app.personpress.com/api/auth/linkedin/callback` |
| Meta (Instagram, Facebook) | `https://app.personpress.com/api/auth/meta/callback`, and `personpress.com` under App Domains |
| Threads | `https://app.personpress.com/api/auth/threads/callback` |

Not needed for this test: Google, WordPress.com, GitHub.

## Order of work

1. Owner approves this plan.
2. Code changes 1 to 3, tests, commit. Done.
3. Install `cloudflared` (`winget install --id Cloudflare.cloudflared`). The owner runs or approves it.
4. Create the Access application, the firewall rules and the zone settings.
5. Create the tunnel and its rules. The owner copies the tunnel token from the dashboard into a user environment variable; it is never printed, committed or stored in the repository.
6. Create the two DNS records.
7. Start: Supabase, API, frontend, then `cloudflared tunnel run`. Run the tunnel only during tests; do not install it as a service.
8. Run the checks below. Only then add the callback addresses.
9. Connect **test accounts only**, then publish with the owner's go-ahead for each post.

## Checks before any platform is connected

| Check | Expected |
|---|---|
| `app.` without login (page, and `/api/v1/clients`) | Access login or refusal; nothing reaches the local log |
| `app.` after login | App loads, session works, uploads work |
| `media.` public video, image, PDF | 200; a ranged request answers 206 |
| `media.` `/storage/v1/object/list/...`, `/storage/v1/bucket`, `/rest/v1/`, `/rest-admin/v1/`, `/auth/v1/` | Blocked, also with the default service key |
| `media.` `/storage/v1/object/public/recording-audio/...` | Blocked |
| `media.` POST, PUT, DELETE on a public path | Blocked |
| `media.` path tricks (`..`, `%2e%2e`, `%2f`) | Blocked |
| Any other `*.personpress.com` name | Does not resolve |
| `personnapress.com` records | Same as before |

## Lessons for the next session (2026-12-01)

1. **Start order:** Supabase; the API with `.env.test.local` then `.env.tunnel.local`; the frontend as a production build (`npx next build`, then `next start -H 127.0.0.1 -p 3000`); then `cloudflared tunnel --no-autoupdate run`, which reads `TUNNEL_TOKEN` from the user environment. Stop the localhost dev servers first (same ports).
2. **Rebuild and restart:** `NEXT_PUBLIC_*` values are fixed at build time, so rebuild after any frontend env change. The API reads `backend/.env` once at start, so restart it after editing that file.
3. **Server-side calls:** frontend server code must use `BACKEND_URL`. The public API address is behind the Cloudflare login and answers with a login page (this broke the client, brand voice and account pages; fixed in `d8e7180`).
4. **Same OAuth app on both sides:** the frontend sign-in request and the backend token exchange must use the same app id. LinkedIn failed when only `backend/.env` was changed; the local frontend override files now carry the id.
5. **LinkedIn scope:** the old LinkedIn app lacked `r_member_postAnalytics` and LinkedIn refused the whole sign-in. `NEXT_PUBLIC_LINKEDIN_MEMBER_ANALYTICS_SCOPE=false` can leave it out; it is on (the new app has it).
6. **Uploads:** the desktop app's browser pane denies local network access, so uploads from `https://app.personpress.com` to `localhost:54321` fail there. Use Chrome (it asks), or reuse stored media.
7. **Stored media links** were rewritten to `https://media.personpress.com/...` in the local database (`campaigns.image_url`, `media_items.url`, `campaign_posts.meta`, `clips.export`). They load only while the tunnel runs; replace the address back for localhost mode.
8. **Publish one platform at a time** with `POST /api/v1/campaigns/{id}/publish` and `{"platforms": ["x"]}` through the signed-in session. A publish without a platform list also targets placeholder connections.
9. **App gaps met while testing:** thread text cannot be edited in the app, and a campaign counted as published cannot change a platform's format. For the tests these were set in the local database after checking them with the app's own rules.
10. **Lost answers:** when a publish call returns nothing, check the job and `campaign_posts` before doing anything; never resend.
11. **Real accounts:** X @fastiads and Instagram and Facebook Page Travylgo are real brand accounts. Post only clearly marked test content, with the owner approving the exact text and platform each time. LinkedIn is on the new app; Threads is not connected.
12. **Sign-in:** the Cloudflare login lasts 24 hours; the PersonnaPress test login is `LOCAL_TEST_EMAIL` and `LOCAL_TEST_PASSWORD` in `backend/.env.test.local`. Typing either is the owner's step.
13. **Scratch campaigns for tests (added 2026-12-02):** copy an existing campaign row in SQL with a fixed id (`00000000-0000-4000-8000-0000000000xx`), set its status, and add the legs and media rows the test needs (validate content with `validate_content` and check the leg through `GET /campaigns/{id}/post-formats` before publishing). Remove scratch rows afterwards unless they hold real posts. The campaign `...dd` ("SCHEDULE TEST") holds the scheduled X video and stays.
14. **Simulating a crash mid-publish without guessing the timing:** a temporary trigger on `campaign_posts` that runs `pg_sleep` when `meta.publish_attempt.step` becomes the step to stop before (for example `x_thread_1`), then kill the API process (`Stop-Process` on the uvicorn command line), `pg_terminate_backend` the sleeping session, drop the trigger and function, restart. Always confirm `pg_trigger` and `pg_proc` hold no `zz_test%` rows afterwards.
15. **Simulating a crashed state with no post at all:** insert a pending leg with `publish_progress` and an expired `publish_claim`, plus an `in_progress` publish job started 20 minutes ago with `result.targets`. Holding the claim (a future `expires_at`) checks that nothing is closed and that publishing is refused; expiring it lets the sweep close the job within two minutes.
16. **Scheduled publish:** schedule through `POST /campaigns/{id}/publish/schedule` with an ISO time a few minutes ahead and `{"platforms": ["x"]}`; check `apscheduler_jobs.next_run_time` matches (`to_timestamp`). Before `f50f849` naive times were stored hours late on a non-UTC host. Reschedule with `PUT` on the same path.
17. **Checking a post really went out:** open the permalink in a background browser tab and read the page (X shows the thread and the video; Instagram shows the caption without a login). Count duplicates on the profile page.
18. **Long waits:** wait for a lock expiry or a schedule with a background command (`until [ "$(date -u +%s)" -ge <epoch> ]; do sleep 20; done`) instead of a foreground loop, which times out at 10 minutes.
19. **The running frontend is a build:** every frontend code change needs `next build` and a restart of `next start` before it shows in the tunnel; a page that answers 404 right after an API restart was only loaded while the API was down.
20. **Stopping:** stop `cloudflared`, the API and `next start`, then `npx supabase stop` (keeps data). Nothing is reachable from outside while `cloudflared` is stopped.

## Risks and limits

- **Local network ports:** Docker publishes 54321 (Supabase API) and 54322 (Postgres, default password) on every network interface. The tunnel does not expose them, but other devices on the same network may reach them unless Windows Firewall blocks it. Check before testing on shared Wi-Fi.
- **Browser prompt:** a page on `https://app.personpress.com` that uploads to `localhost:54321` makes Chrome ask for local network access. Allow it. If uploads still fail, the fallback is a third Access-protected path for the two upload endpoints only.
- **Public test media:** anyone with the exact link can open a test file while the tunnel runs. Use only media that may be public.
- **Real apps:** sign-in uses the real X, LinkedIn and Meta apps. Posts on test accounts are real posts and count toward app limits.
- **Instagram and Facebook** may need the test accounts added as testers if an app is in development mode.
- The computer must stay awake while a platform is fetching.

## Undo

Stop `cloudflared`; delete the two DNS records, the tunnel, the Access application and the rules; remove the callback addresses; remove the override settings. The zone returns to empty.

## Decisions for the owner

1. Hostnames `app.personpress.com` and `media.personpress.com`: approved.
2. Code changes: approved and done.
3. Cloudflare items in steps 4 to 6: approved and created.
4. Confirm which test accounts to use on each platform.
