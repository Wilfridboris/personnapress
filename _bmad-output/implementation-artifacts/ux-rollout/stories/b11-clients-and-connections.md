---
title: 'Batch 11: Clients and connections (s31, s32, s33)'
type: 'feature'
created: '2026-12-11'
status: 'done'
baseline_revision: 'daf04ce'
baseline_commit: 'daf04ce'
review_loop_iteration: 0
stories: ['34-31', '34-32', '34-33']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b10-post-my-media.md'
warnings: ['implementer A builds the backend and migration first; then B (s31 Client area) and C (s32 and s33 cards and returns) run in parallel on disjoint files', 'one add-only migration approved by Boris 2026-12-11', 's33 needs Boris browser sign-off']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A Client's profile, voice and connections are split across a two-tab page with no voice preview, there is no client list, "Skip for now" goes somewhere else, deleting a Client undersells what it removes and switches Clients silently. Connection cards are built four ways, OAuth values stay in the URL and always land on Connections, and a broken connection shows Connected until a publish fails.

**Approach:** **s31** gives the Client three kit tabs (Profile, Brand voice, Connections), an "All clients" page, an honest "Skip for now", and a delete dialog listing what goes with type-to-confirm and a toast naming the new active Client. **s32** puts every connection on one card pattern, gates LinkedIn Company Page on what can work, clears OAuth values after the toast and returns OAuth to where it started. **s33** stores token expiry, granted permissions and a reconnect mark (one add-only migration) and shows "Reconnect needed" and "Missing permission".

## Boundaries & Constraints

**Always:**
- Kit 2.7 (connection statuses), section 3 and D9 (Client item and tabs, All clients), 4.4 (ConfirmDialog with typeToConfirm) and 4.6 (Card) are the design of record.
- **Backend (implementer A)**
  - **Migration (Boris, 2026-12-11), add-only:** one Alembic revision on `platform_connections`, down revision `f3c7a1d9e5b2`, adding nullable `token_expires_at` (timestamptz), `granted_scopes` (JSONB list of strings), `reconnect_reason` (text) and `reconnect_marked_at` (timestamptz). No drops, no data rewrite; `downgrade` drops only these four columns. The model and the autogenerate drift test match.
  - **Writing the fields:** every OAuth callback and token refresh sets `token_expires_at` from the provider's lifetime when known (LinkedIn `expires_in`; X access tokens with a refresh token count as renewable and store no blocking expiry; Threads `token_acquired_at` plus 60 days, renewed on refresh; Meta page tokens and WordPress.com none) and `granted_scopes` from the granted scope string when the provider returns one. A successful sign-in or refresh clears `reconnect_reason` and `reconnect_marked_at`.
  - **Marking reconnect needed (Boris, 2026-12-11):** a token past `token_expires_at` with no refresh path, a failed X or Threads token refresh, or a publish the platform refuses as signed out (HTTP 401 mapped in `services/publishing.py`) sets `reconnect_reason` (`expired`, `refresh_failed`, `signed_out`) and `reconnect_marked_at`. Marking never blocks or fails the publish path itself; a failure to mark is logged.
  - **Required permissions per platform** in one backend constant: X `tweet.write`, `users.read`, `offline.access`, `media.write`; LinkedIn `w_member_social`, plus `w_organization_social` when the target is a Company Page; Threads `threads_basic`, `threads_content_publish`. Platforms with no stored scopes (Meta, WordPress, WordPress.com, Webflow, GitHub) are never judged missing.
  - **Status API:** each connected item in `GET /clients/{id}/connections` gains `health` (`connected` | `reconnect_needed` | `missing_permission`; reconnect wins), `reconnect_reason`, `token_expires_at`, and `missing_permissions` (plain names, e.g. "Upload media to X"). The response also gains `linkedin_org_posting_enabled` (the backend `LINKEDIN_ORG_POSTING_ENABLED`). Frontend types follow in `lib/types.ts`.
  - Tests: the migration (adds only, downgrade symmetrical, drift test), each callback and refresh writing the fields, each marking path including a failed mark not breaking a publish, clearing on reconnect, health and missing permissions per platform, the org flag.
- **s31 Client area (implementer B):** `components/clients/ClientDetailTabs.tsx`, `ClientDetail.tsx`, `app/(app)/clients/page.tsx` and `ClientsRedirectClient.tsx`, `CreateClientForm.tsx`, `components/layout/ClientSwitcher.tsx`, and their tests.
  - Three tabs on the kit `Tabs` (arrow keys, Home and End): **Profile** (edit name and website, Danger zone), **Brand voice** (status, preview, upload and samples), **Connections** (the existing connections component). The tab follows `?tab=profile|voice|connections` so links can open it; default Profile.
  - Brand voice when ready (Boris, 2026-12-11): a preview from the profile's stored anchor sentence (first of `voice_anchor_sentences`, else a signature phrase), with "Edit" (to the existing voice setup) and "Show another example", which calls the existing AI preview and shows its sentence or a plain error. Replaces "Voice profile has been generated.". Not ready: the current setup prompts.
  - `/clients` becomes **All clients**: `PageHeader` "All clients" with "New client", a list of the user's Clients as kit Cards (name, website, Campaign count, brand voice status, which is active) linking to each Client; selecting one makes it active. `?error=connection_not_finished` keeps its notice. The switcher's foot gains "All clients" beside "New client".
  - New client "Skip for now" goes back to where the user came from (All clients, or the Dashboard when they have no Client), and its label says so ("Back to All clients" or "Back to Dashboard").
  - Delete client uses `ConfirmDialog` `tone="danger"`, `irreversible`, `typeToConfirm` (the Client name), and `consequences` with real counts: "12 Campaigns and their posts", "The brand voice and its 4 samples", "3 connections and their tokens", plus "Uploaded files and images". Deleting the active Client switches to the next one and shows a toast "Deleted Acme. Beta Co is now your active Client." (or "Deleted Acme. Add a Client to keep going." when none is left), then opens All clients.
- **s32 and s33 cards and returns (implementer C):** `components/publishing/PlatformConnectionCard.tsx`, `PlatformConnectionsClient.tsx`, `GitHubConnect.tsx`, `lib/oauthState.ts`, `app/api/auth/*`, `components/SocialPostEditors.tsx` (its Connect link only), and their tests.
  - One card pattern on kit `Card`: `PlatformIcon`, platform name, account and where it posts ("LinkedIn, FastiAds page", "X, @fastiads", "WordPress, blog.example.com"), `StatusBadge domain="connection"` with the health status, one primary action (Connect, Reconnect {Platform}, or the platform's setup action), and a quiet "Disconnect" that opens `ConfirmDialog` danger with consequences ("Scheduled posts to LinkedIn will not go out.", "The access token is deleted from PersonnaPress.") and, for GitHub, that the app installation stays. Inline forms (WordPress, Webflow) open inside the same card. No `window.confirm`, no plain Modal for destructive actions.
  - Meta as three cards (Instagram, Facebook, Threads): Instagram and Facebook share one "Connect Facebook and Instagram" sign-in, the card text says so; the beta lock keeps working.
  - LinkedIn Company Page is offered only when the sign-in requests the organisation scopes (`NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED`) and the backend reports `linkedin_org_posting_enabled`; otherwise the card says inline "Posting to a Company Page is not available yet." Never in a tooltip.
  - **Health:** "Reconnect needed" (act) with primary "Reconnect {Platform}" and a line from the reason ("The sign-in expired.", "PersonnaPress could not renew the sign-in.", "{Platform} signed PersonnaPress out."); "Missing permission" (act) naming what is missing and "Reconnect {Platform}" to grant it.
  - **OAuth values:** after the toast for `success` or `error`, remove them from the URL with `router.replace` (keep other params), so a reload shows no toast.
  - **Return to origin:** `OAuthReturnTo` gains `connections` (the Client's Connections tab, `/clients/{id}?tab=connections`) and `campaign` (with a UUID-validated campaign id stored in the state cookie, returning to `/campaigns/{id}`), beside `onboarding` and `media`. Start routes for X, LinkedIn, Meta, Threads and WordPress.com accept them; GitHub keeps today's return. The Connections tab links pass `connections`; the Campaign page Connect link passes `campaign` with its id. Unknown values keep today's behaviour; never a free URL.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji, glossary names, `lucide-react` icons, kit components and tokens, guard tests pass.

**Ask First:** any second migration or a column change beyond the four; revoking tokens at the provider; email notifications.

**Never:** dropping or rewriting data; new dependencies; `npm run build`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Voice ready | Client with a ready brand voice | Brand voice tab shows a preview sentence and "Edit" | AI example fails: plain error, stored sentence stays |
| Delete active | User deletes the active Client | Toast names the Client now active; All clients opens | Delete fails: error in the dialog |
| Delete dialog | Client with 12 Campaigns, 4 samples, 3 connections | Lists those counts, irreversible, confirm after typing the name | |
| Skip | New client from All clients, Skip for now | Returns to All clients | |
| OAuth success | Redirect with `success=linkedin` | Toast, URL cleared, reload shows no toast | |
| Return | OAuth from Post my media step 2 | Returns to step 2 | |
| Return | Connect from a Campaign page | Returns to that Campaign page | Bad campaign id in state: Connections tab |
| Expired | LinkedIn token past expiry, no refresh | Card "Reconnect needed", "Reconnect LinkedIn" | |
| Refresh failed | X refresh fails | Card "Reconnect needed" | Publish path unaffected |
| Missing scope | X without `media.write` | Card "Missing permission", names it, Reconnect X | |
| Migration | Run on a copy of production schema | Adds four columns, drops nothing | |

</frozen-after-approval>

## Code Map

- Backend: `db/repositories/models.py` (`PlatformConnection` :130), `db/repositories/platform_connections.py` (`upsert_connection` :30), `routers/publishing.py` (list :161-221, `_linkedin_capabilities` :74-91, callbacks X :334, LinkedIn :378, WordPress.com :597, Meta :632, select page :763, Threads :860, GitHub :1006, delete :2001), `services/publishing.py` (`_refresh_x_token_if_needed` :242, `_refresh_threads_token_if_needed` :261, 401 mapping :2711, :3203, :3719, :4290, :4568, :5455), `core/config.py:108`, `alembic/versions/20261210_1200_f3c7a1d9e5b2_*.py`, `tests/test_alembic_autogenerate_drift.py`.
- Frontend s31: `components/clients/ClientDetailTabs.tsx`, `ClientDetail.tsx` (voice ready :463-478, delete :292-304 and :556-566), `ClientsRedirectClient.tsx`, `CreateClientForm.tsx:131`, `components/layout/ClientSwitcher.tsx:269`, `lib/stores/useClientStore.ts` (`removeClient` :50), `lib/stores/useUIStore.ts` (`addToast`), `components/ui/Tabs.tsx`, `ConfirmDialog.tsx`, `lib/api.ts:119` (`voicePreview`), `lib/types.ts` (`ClientResponse` :431, `ExpandedBrandVoiceProfile` :525).
- Frontend s32 and s33: `components/publishing/PlatformConnectionCard.tsx`, `PlatformConnectionsClient.tsx` (params :98-120, Meta :320-406), `GitHubConnect.tsx`, `lib/oauthState.ts`, `app/api/auth/{x,linkedin,meta,threads,wordpress-com}/route.ts` and callbacks, `components/SocialPostEditors.tsx:478`, `lib/status.ts:116` (connection domain), `lib/types.ts:883` (`PlatformConnectionStatus`).
- Tests: backend `test_publishing_router.py`, `routers/test_publishing.py`, `services/test_publishing.py`, `test_client_edit_delete.py`; frontend `components/ClientDetail.test.tsx`, `components/clients/*`, `app/clients/ClientsPage.test.tsx`, `components/layout/ClientSwitcher.test.tsx`, `components/publishing/*`, `lib/oauthState.test.ts`, `app/api/auth/*`, `components/media/*`.

## Tasks & Acceptance

**Execution:**
- [x] A: migration, model, field writes on callbacks and refresh, marking, required permissions, status API, types, tests.
- [x] B: s31 tabs, Brand voice preview, All clients, Skip for now, delete dialog and toast, switcher link, tests.
- [x] C: s32 card pattern, Meta cards, LinkedIn gate, Disconnect dialogs, URL clearing, return keys; s33 health rendering, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors, migration reviewed for drops.

**Acceptance Criteria:**
- Given a Client with a ready brand voice, when the Brand voice tab opens, then a preview sentence and "Edit" show.
- Given the user deletes the active Client, when it completes, then a toast says which Client is now active.
- Given an OAuth success redirect, when the toast shows, then the URL no longer carries the success value and a reload shows no toast.
- Given OAuth started from Post my media step 2, when it completes, then the user returns to step 2.
- Given a LinkedIn token past expiry with failed refresh, when Connections loads, then the card shows "Reconnect needed" with "Reconnect LinkedIn".
- Given the migration runs on a copy of the production schema, when reviewed, then it only adds columns and drops nothing.

## Design Notes

- **Why columns, not the credentials blob:** the list endpoint can read health without decrypting every connection, and the fields are visible to support queries.
- **X renews itself:** an X access token lasts about two hours and is refreshed before each publish, so its expiry alone never means Reconnect needed; only a failed refresh does.
- **Unknown scopes are not missing:** old rows and providers that return no scope string show Connected until the next sign-in stores scopes.
- **Stored preview first:** the AI preview costs a call and is rate limited, so it runs only when asked.

### Design Notes (build)

- **Migration `a9d4c6e2b7f1`** (down revision `f3c7a1d9e5b2`): four nullable `add_column` calls on `platform_connections` (`token_expires_at`, `granted_scopes` JSONB, `reconnect_reason`, `reconnect_marked_at`); the downgrade drops only those four. No CHECK constraint, no data rewrite.
- **Health writes use their own session.** Marks and clears from publish and refresh paths open a short session from `async_session_factory`, commit on their own, roll back on failure and never raise, so a publish's pending work is never committed early and the caller's session is never left needing a rollback. They return True only when the UPDATE matched a row.
- **Sign-in clears the mark in the same commit as the new credentials.** `upsert_connection` takes `token_expires_at`, `granted_scopes` and `clear_reconnect`. A LinkedIn target change and a GitHub repo pick keep the mark.
- **GET `/connections` is read-only.** It reports `expired` from `token_expires_at` and writes nothing.
- **What marks a connection:** a refused X or Threads refresh (400, 401, 403 only; 429, 0, 200, 5xx and network errors never mark) marks `refresh_failed`. A publish refused with HTTP 401, or a Meta Graph error code 190 at any status, marks `signed_out`. A successful publish clears `refresh_failed` or `signed_out`. A mark or clear applies only while the row's `updated_at` matches the row the publish loaded, so a fresh reconnect is never marked by an old token.
- **Threads through Meta page selection** stores `token_acquired_at` and the 60 day expiry, like the Threads callback.
- **Required permissions:** `w_organization_social` only when the LinkedIn target is a Company Page and `LINKEDIN_ORG_POSTING_ENABLED` is on. Threads never stores scopes, so it never shows Missing permission.
- **Client area:** kit Tabs with `?tab=` written by `history.replaceState`. `AllClientsClient.tsx` replaces `ClientsRedirectClient.tsx`. The delete dialog's connection count ignores stale replies and never blocks Delete. The Brand voice preview resets when a rebuild finishes. The Connections tab renders `PlatformConnectionsClient embedded`, so the page has one H1.
- **Cards:** `ConnectionCardShell.tsx` and `lib/connectionCard.ts`. `OAuthLinkButton` is a plain anchor, so an OAuth start route is never prefetched; it has the kit focus ring and a 44px target. There is an expiry warning when a sign-in ends within 14 days. LinkedIn Company Page needs both flags; a missing backend flag means off, onboarding included.
- **Returns:** `OAuthReturnTo` adds `connections` and `campaign` (UUID only, checked at start and callback). A Campaign success lands on `/campaigns/{id}?connected={provider}` and shows "LinkedIn is connected.". The approval panel's Connect links also pass the Campaign. The WordPress.com start route now filters `return_to`. GitHub keeps its return. OAuth params are cleared with `history.replaceState`, never `router.replace`.
- **Beyond the file lists:** `connections/page.tsx` reads `campaign_id`; `approval-panel.tsx` Connect links; `ApprovalGateClient.tsx` reads `connected`; `OnboardingPlatformStep.tsx` passes the LinkedIn flag; `integrations/meta.py` keeps the Graph error code; `lib/api.ts` return type.

## Review Triage Log

Three reviews ran in parallel: blind, edge-case hunter and acceptance auditor. 41 patches, 0 defers, 3 rejects.

**Patched (high):** a health write committed the caller's transaction and could leave it unusable; the sign-in clear was a separate write that could leave a stale mark; a GET wrote and committed; a rate limit or malformed refresh reply marked the connection; Meta sign-outs (code 190) were never caught; Threads through Meta never got an expiry; an old token's failure could mark a fresh reconnect; URL clearing used `router.replace` (server refetch, known loop pattern).

**Patched (medium and low):** LinkedIn org scope required while Company Pages are off; a success left `refresh_failed` in place; a no-row update returned True; dead X expiry code; the Campaign return gave no confirmation; the approval panel Connect links skipped the Campaign return; the onboarding LinkedIn card ignored the backend flag; the Company Page target contradicted the "not available" line; a missing org name said "your profile"; the OAuth link lost its focus ring and was 32px; there was no expiry warning; the GitHub reason named "GitHub", not "GitHub Pages"; Facebook "page page"; two H1s on the Client page; the delete count blocked Delete, raced on reopen and outlived the dialog; All clients had no retry when the first load failed; Skip for now showed the wrong target before the store loaded; the voice preview kept an old example after a rebuild; the `ClientsRedirectClient` name; the loading label; missing tests for the Campaign entry link, the gate in onboarding, commit failure, 429 and code 190.

**Rejected:**
- A CHECK constraint on `reconnect_reason`: Boris approved four add-only columns, and the code validates the value.
- A GitHub return to the tab or the Campaign: the spec keeps GitHub's return.
- A server check that a returned Campaign belongs to the Client: the id comes from the user's own link, is UUID-checked, and the Campaign page enforces access.

**Known gap:** the delete dialog ignores a late count reply but cannot cancel the request, because `listConnections` takes no `RequestInit`.

## Suggested Review Order

1. `backend/alembic/versions/20261211_1200_a9d4c6e2b7f1_add_connection_health_to_platform_connections.py`
2. `backend/app/services/connection_health.py`, `backend/app/db/repositories/platform_connections.py`
3. `backend/app/services/publishing.py` (refresh, signed-out marks, race guard), `backend/app/routers/publishing.py` (callbacks, list)
4. `frontend/lib/oauthState.ts`, `frontend/app/api/auth/*`
5. `frontend/components/publishing/ConnectionCardShell.tsx`, `PlatformConnectionCard.tsx`, `PlatformConnectionsClient.tsx`, `lib/connectionCard.ts`
6. `frontend/components/clients/ClientDetailTabs.tsx`, `ClientDetail.tsx`, `BrandVoicePreview.tsx`, `AllClientsClient.tsx`, `CreateClientForm.tsx`

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.
- Read the new migration file: only `add_column` in `upgrade`, only those `drop_column` in `downgrade`.

**Manual checks (Boris sign-off):**
- Connections tab with a real expired or revoked connection shows Reconnect needed; desktop and 375px card layout.

## Verification Results

- Backend: 4559 passed, 51 skipped.
- `npx tsc --noEmit`: clean.
- `npx vitest run` (alone): 2764 of 2766. The 2 failures were MediaTray, a known load flake; `MediaTray.test.tsx` alone: 52 of 52.
- eslint on the touched files: 4 errors, all existing set-state-in-effect, none on lines this batch changed (`PlatformConnectionsClient.tsx`, the Meta picker effect; `approval-panel.tsx:634`; `ClientDetail.tsx` 2, down from 3 at baseline).
- Migration read: `upgrade` has only the four `add_column` calls, `downgrade` drops only those four, down revision `f3c7a1d9e5b2`. It has not been run against any database.
- Not checked in a browser. Boris to sign off: the Client tabs and All clients; a real expired or revoked connection showing Reconnect needed; Connect from a Campaign returning with "is connected."; desktop and 375px.
