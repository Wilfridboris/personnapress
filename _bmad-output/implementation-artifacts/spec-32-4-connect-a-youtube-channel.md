---
title: 'Connect a YouTube channel'
type: 'feature'
created: '2026-12-30'
status: 'done'
baseline_commit: '0f6b47164161bfd75817cfa161ff8535b9367560'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/ux-youtube-shorts-2026-12-30.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated the decisions for YouTube Shorts on 2026-12-30 and keeps the approval of the release">

## Intent

**Problem:** A user cannot connect YouTube. Shorts (32-5, 32-6) and Google's verification video both need a working connect flow first.

**Approach:** Add `youtube` as a platform with its own Google OAuth keys. The Connections tab can connect, name the channel, ask once whether it is made for kids, reconnect and disconnect. A daily check keeps Google's data rules. Screens and copy follow sections A, C1 and C5 of the UX file word for word.

## Boundaries & Constraints

**Always:**
- Scopes: `youtube.upload` and `youtube.readonly`. Offline access, `prompt=consent select_account`, PKCE S256 and state.
- Keys `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` live on the backend only; the backend builds the Google address. Google login code and keys stay untouched.
- No token, code or secret in a log, error, Sentry event, URL or response. Tokens only inside `encrypted_credentials`.
- `made_for_kids` is null until the user answers; never guessed or carried to another channel.
- Until 32-5, a connected YouTube changes nothing about Campaigns, schedules, media, clips or publish results.
- Every route checks that the Client belongs to the user.

**Ask First:** changing how another platform connects or disconnects; any live call to Google.

**Never:** uploading, the `short` format, post fields, marketing text (32-5, 32-6); onboarding; TikTok; refactoring `publishing.py`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Connect | Both scopes, channel found | Saved; dialog opens, then back to the origin | N/A |
| Reconnect, same channel, answered | same `channel_id` | Answer kept, no dialog | N/A |
| Reconnect, other channel | new `channel_id` | Answer reset, dialog names the new channel | N/A |
| Upload box unticked | read scope only | Saved, health `missing_permission`, warning toast, no dialog | N/A |
| Read box unticked, no refresh token, or no channel | code accepted | Nothing saved, an existing connection stays as it was | A5 message; new grant revoked only if this user has no YouTube connection at all |
| Google unreachable or refuses | any step | Nothing saved | A5 message |
| No keys | list, start | `youtube_available: false`, calm card, no button; start answers without an address and the user lands on the A5 message | N/A |
| Disconnect | sole use of the channel | Row deleted, grant revoked | Google does not confirm: still deleted, warning toast |
| Disconnect, another Client of this user has the same channel | shared | Row deleted, grant kept, dialog says so | N/A |
| Delete Client or account | YouTube connected | Grants revoked after the commit, by the same rule | Best effort, never blocks the delete |
| Daily check, Google answers | any connection | Channel name and handle refreshed | Network, 429, 5xx: nothing changes |
| Daily check, refresh refused | access removed at Google | Marked `refresh_failed`; row deleted once refused for 14 days | Marks clear when a refresh works |

</frozen-after-approval>

## Code Map

Backend (`backend/app/`)
- `db/repositories/models.py:25` -- `Platform`. Enum migration pattern: `alembic/versions/20260731_0001_*_add_meta_platforms.py`; create the file with the Alembic CLI.
- `core/config.py:110` -- keys, trimmed like `_github_app_value`.
- `integrations/threads_auth.py`, `integrations/github.py:195-240` -- models for one-call integration functions and a revoke that never raises. `core/sentry.py` `unrecorded_requests`, `mark_private`.
- `routers/publishing.py` -- `ALL_PLATFORMS:114`, `_extract_identifier:137`, list `:212`, `_SAFE_ERROR_MSGS:420`, Threads callback `:1014`, GitHub `start`/`callback` `:1437` (backend-built address, rate limit), disconnect `:2909` (204 for all others). Keep new logic in `services/youtube_connection.py`; routes stay thin.
- `services/connection_health.py:34,52` -- permission names and required scopes; `is_refresh_refused`.
- `db/repositories/platform_connections.py` -- `upsert_connection`, `mark_reconnect_needed` (guarded by `updated_at`), `clear_reconnect_mark`; `reconnect_marked_at` dates the 14 days.
- `services/account_service.py` -- `WipeTargets`, `collect_wipe_targets`, `cleanup_after_wipe`: used by Client delete and account delete.
- `services/publishing.py` `connected_publish_targets` -- the one rule for publish targets; leave YouTube out here until 32-5.
- `scheduler/scheduler.py`, `workers/` -- where daily jobs are registered.

Frontend (`frontend/`)
- `app/api/auth/threads/*` (cookie, errors, return), `lib/githubStart.ts` (asks the backend for the address, PKCE, session cookie), `lib/oauthState.ts` (`oauthPagePickerUrl:228`, provider sets), `lib/oauthError.ts`.
- `components/publishing/PlatformConnectionsClient.tsx`, `PlatformConnectionCard.tsx`, `lib/connectionCard.ts`, `components/ui/{Modal,ChoiceGroup,Disclosure,InlineAlert,ConfirmDialog,PlatformIcon}.tsx`, `lib/types.ts`.
- `app/(public)/privacy/page.tsx`, `app/(public)/terms/page.tsx`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/models.py` and a new Alembic migration -- add `youtube` to the enum.
- [x] `backend/app/core/config.py`, `backend/.env.example`, `docs/launch-runbook.md` -- the two keys, redirect address `{APP_URL}/api/auth/youtube/callback`, Google Cloud steps, and "set the app to In production before customers connect".
- [x] `backend/app/integrations/youtube_auth.py` -- exchange, refresh, revoke, read own channel (`channels.list` part snippet, mine).
- [x] `backend/app/services/youtube_connection.py`, `backend/app/routers/publishing.py`, `backend/app/services/connection_health.py` -- start, callback, `PATCH .../connections/youtube/settings` (`made_for_kids`), disconnect, list fields (`youtube_available`, channel fields, `made_for_kids`, whether another Client shares the channel).
- [x] `backend/app/services/account_service.py` -- revoke on Client and account delete.
- [x] `backend/app/workers/youtube_check.py` and the scheduler -- the daily check.
- [x] `backend/app/services/publishing.py` -- leave YouTube out of publish targets for now.
- [x] `frontend/app/api/auth/youtube/{route,callback/route}.ts`, `frontend/lib/{oauthState,connectionCard,types,youtube}.ts` -- sign-in, returns, all copy.
- [x] `frontend/components/publishing/{YouTubeAudienceDialog,PlatformConnectionCard,PlatformConnectionsClient}.tsx`, `frontend/components/ui/PlatformIcon.tsx` -- card, question, disconnect, mark.
- [x] `frontend/app/(public)/{privacy,terms}/page.tsx` -- section C5.
- [x] Tests beside the existing ones for every row of the matrix, ownership on each route, no secrets in logs, and the untouched publish path.

**Acceptance Criteria:**
- Given a sign-in started from a Campaign or "Post my media", when it ends by an answer, "Answer later" or an error, then the user arrives where the UX file says.
- Given a Client with YouTube and other platforms connected, when a Campaign is published or scheduled without naming platforms, then results are the same as without YouTube.
- Given only a keyboard and a 375px screen, when connecting and answering, then focus and announcements follow A7 and every target is 44px.
- Given any other platform, when connected or disconnected, then responses are unchanged.

## Spec Change Log

## Design Notes

Revoking at Google ends the whole grant of that Google account for our app, not one token. That is why a shared channel keeps its grant and a failed reconnect must not revoke. UX line A6-2 becomes "Another client uses this channel, so PersonPress keeps its access at Google for that client." when the channel is shared. Two channels of one Google account cannot be told apart from ours; line A6-4 covers them.

The disconnect answer for YouTube says whether Google confirmed, was not asked (shared), or did not confirm; other platforms keep 204.

## Verification

**Commands:**
- `cd backend && python -m pytest tests -q -k "youtube or connection or account or wipe or migration"` -- expected: pass
- `cd frontend && npx tsc --noEmit && npm run lint && npx vitest run __tests__/components/publishing __tests__/lib __tests__/app` -- expected: pass
- `cd backend && alembic heads` -- expected: one head
- Run independent checks at the same time, backend and frontend side by side. Split the full backend suite into at most 4 parts, each with its own database, its own `--basetemp` and `-o tmp_path_retention_policy=none`; check free disk first and remove only your own leftovers afterwards.

**Manual checks:**
- The YouTube mark in `PlatformIcon` uses the path from YouTube's own icon file (YouTube API branding guidelines). If that file cannot be fetched, say so in the report instead of drawing one.

## Suggested Review Order

**Access at Google**

- Entry point: one place saves, answers and ends a channel's access.
  [`youtube_connection.py:191`](../../backend/app/services/youtube_connection.py#L191)

- One lock per person, so two Clients never both keep or end one access.
  [`youtube_connection.py:124`](../../backend/app/services/youtube_connection.py#L124)

- A failed sign-in ends the new access only when nothing uses it.
  [`youtube_connection.py:214`](../../backend/app/services/youtube_connection.py#L214)

- Our copy goes first, whatever Google answers.
  [`youtube_connection.py:294`](../../backend/app/services/youtube_connection.py#L294)

- Thin Google calls; errors carry Google's code, never its text or a token.
  [`youtube_auth.py:33`](../../backend/app/integrations/youtube_auth.py#L33)

**The 30-day rule**

- Reads each channel daily, and deletes what was not read for 28 days.
  [`youtube_check.py:54`](../../backend/app/workers/youtube_check.py#L54)

- Deleting a Client or account ends the access after the commit.
  [`account_service.py:258`](../../backend/app/services/account_service.py#L258)

**Connecting in the app**

- Turns the server's answer into where the person lands.
  [`route.ts:18`](../../frontend/app/api/auth/youtube/callback/route.ts#L18)

- The question for children: no default, tied to one channel.
  [`YouTubeAudienceDialog.tsx:31`](../../frontend/components/publishing/YouTubeAudienceDialog.tsx#L31)

- Asks the question, then continues the visit.
  [`PlatformConnectionsClient.tsx:258`](../../frontend/components/publishing/PlatformConnectionsClient.tsx#L258)

**Not a place to post yet**

- Publishing treats YouTube as not connected until 32-5.
  [`post_formats.py:147`](../../backend/app/services/post_formats.py#L147)

- Its twin in the web app.
  [`connectionCard.ts:31`](../../frontend/lib/connectionCard.ts#L31)

**Supporting changes**

- Adds the value to the enum; the only migration.
  [`20261230_0240_3b1c9606adc7_add_youtube_to_platform.py:21`](../../backend/alembic/versions/20261230_0240_3b1c9606adc7_add_youtube_to_platform.py#L21)

- What people are told about their Google data.
  [`page.tsx:280`](../../frontend/app/%28public%29/privacy/page.tsx#L280)

- Google setup, step by step.
  [`launch-runbook.md:393`](../../docs/launch-runbook.md#L393)

- Sign-in, locks, daily check and deletes against real Postgres.
  [`test_youtube_connection.py:3`](../../backend/tests/db/test_youtube_connection.py#L3)
