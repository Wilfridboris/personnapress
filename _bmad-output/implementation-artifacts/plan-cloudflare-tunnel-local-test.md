# Plan: Cloudflare Tunnel for local publishing tests

Date: 2026-12-01. Status: Cloudflare items created on 2026-12-01 with the owner's approval (see "Created" below). The tunnel has not been run; local settings, callback addresses and test accounts are still to do.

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

## Local settings (git-ignored override files only)

Backend, added to `.env.test.local`:

- `APP_URL=https://app.personpress.com`
- `SUPABASE_PUBLIC_URL=https://media.personpress.com`
- `SUPABASE_URL=http://localhost:54321` (unchanged)
- `COOKIE_DOMAIN` unset or empty (cookie for this host only)
- A new `JWT_SECRET` and `CREDENTIAL_ENCRYPTION_KEY` used only here, so a local session or stored token is never valid in production. The frontend needs the same `JWT_SECRET`. Existing placeholder connections must be seeded again.
- Blank `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET`, unless they are confirmed test keys.

Frontend, at build time: `NEXT_PUBLIC_APP_URL` and `NEXT_PUBLIC_API_URL` set to `https://app.personpress.com`; `BACKEND_URL=http://localhost:8000`; `SUPABASE_PUBLIC_URL=https://media.personpress.com`.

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
