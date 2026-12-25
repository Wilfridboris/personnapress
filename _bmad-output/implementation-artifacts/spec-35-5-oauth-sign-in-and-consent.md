---
title: 'Sign-in for AI apps, with a consent page'
type: 'feature'
created: '2026-12-24'
status: done
review_loop_iteration: 0
baseline_commit: 'cbf34ab079d8d15c14ceda661b916e61277b9b40'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/ux-ai-agents-2026-12-24.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md', '{project-root}/_bmad-output/implementation-artifacts/spec-35-4-ai-agents-screen.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** ChatGPT and Claude connect to a server by signing in, not with a pasted token, and Grok Build (formerly Cursor) ignores a pasted token when a server offers sign-in. Today none of them can connect.

**Approach:** Make the API an OAuth 2.1 authorization server for its own `/mcp`, on the MCP SDK's route handlers with our provider. The person decides on a consent page in the web app (section 4 of Sally's design) and sees and disconnects apps on the AI agents page (section 3). Those sections' acceptance lists are part of this story.

## Boundaries & Constraints

**Always:**
- Only the authorization code flow with PKCE S256. Dynamic client registration is open, because all three vendors support it.
- Nobody gets access without a signed-in, verified person pressing Allow on a page that shows the real redirect address. The level is what the person chose, never what the app asked for; Draft only is preselected. The token answer states the level given.
- Codes and tokens are random, stored only as hashes, and never logged. A code works once, for one minute, for the same app, redirect address and PKCE verifier. Using a code twice ends the access it created.
- Access tokens last one hour. Refresh tokens rotate, and a connection unused for 90 days expires. A replaced refresh token still works for two minutes, for answers lost on the way; after that, using it ends the connection.
- Allow needs the same proof as creating a token: a sign-in newer than the last password reset. A password reset ends every connection, account deletion removes them, account export lists them without secrets.
- Redirect addresses: `https`, `http` on loopback only, or an app link. Never `javascript`, `data`, `file` or similar. Exact match, except the port on loopback. An invalid app or address shows an error page and never redirects.
- `resource`, when sent, must be our MCP address. The same limits, levels and audit line as access tokens apply on `/mcp`.
- Allow and Cancel are POSTs checked for same origin. The consent page forbids framing.
- With `MCP_ENABLED` off, none of these routes exist.

**Ask First:** a new package; accepting an app without showing consent; any change to normal sign-in beyond the fixed return to consent.

**Never:** a level editor; approving known apps automatically; OpenID Connect or user info; Client ID Metadata Documents (logged for later); contact with the real vendors' accounts.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Connect | Register, authorize, log in, Allow | Code to the app, tokens, `/mcp` works at the chosen level, a row under Connected apps | N/A |
| Cancel | | `access_denied` with `state` to the app | Nothing created |
| Request over 10 minutes old, or already decided | Allow | "This request has expired" | No access |
| Unknown request or app, or a wrong redirect address | | "This request is not valid", no link or redirect | N/A |
| Signed out, unverified, not onboarded, plan blocked | | The design's states in 4.3 | N/A |
| Refresh | Valid; replaced under 2 minutes ago; replaced earlier | New pair; new pair; `invalid_grant` and connection ended | RFC 6749 codes |
| Disconnect | | Next call 401 | Scheduled posts stay |
| 20 connected apps | Allow | Consent says to disconnect one first | No access |
| Many people behind one vendor address | Expired tokens, new tokens | Nobody is locked out by another person's expired token | Unknown tokens still count |

</frozen-after-approval>

## Code Map

- SDK `mcp/server/auth/`: `provider.py` (`OAuthAuthorizationServerProvider`), `routes.py` (`create_auth_routes`), `handlers/`. Its register handler refuses scopes outside `valid_scopes`; `OAuthClientMetadata.validate_redirect_uri` is an exact match.
- `backend/app/mcp/auth.py`, `server.py` -- verifier, `hash_bearer`, `FailedTokens`, mount. The token shape check knows only `ppa_`.
- `backend/app/db/repositories/agent_tokens.py`, `models.py`, `app/routers/agent_tokens.py` -- patterns to follow, and the sign-in check.
- `backend/app/services/auth_service.py`, `account_service.py`, `account_export.py`, `tests/db/account_seed.py` -- reset, deletion, export.
- `backend/tests/db/test_public_api_closed_postgres.py` -- new tables must stay closed to the public API.
- `frontend/proxy.ts`, `lib/loginReturn.ts`, `app/api/auth/google/*`, `lib/aiApps.ts`, `lib/aiAgents.ts`, `app/(app)/account/ai-agents/`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/alembic/versions/`, `models.py`, `app/db/repositories/` -- apps, pending requests, connections and their tokens; clean-up of old requests, tokens and apps nobody connected.
- [x] `backend/app/mcp/oauth.py`, `auth.py`, `server.py` -- provider, routes, discovery documents, verifier for both token kinds, limits for register and token.
- [x] `backend/app/routers/` -- read a pending request, allow, cancel; list and disconnect connected apps.
- [x] `frontend/app/oauth/` -- entry route that puts the request id in a short httpOnly cookie, and the consent page with every state; `proxy.ts`, login and Google return.
- [x] `frontend/app/(app)/account/ai-agents/`, `lib/aiApps.ts` -- Connected apps; sign-in steps for Claude, ChatGPT, Grok Build and Claude Code, checked against current vendor documentation. "Another app" keeps both ways. The Account summary counts apps too.
- [x] Tests -- every matrix row and acceptance item; the full flow with the SDK's own OAuth client against the real app.

**Acceptance Criteria:**
- Given the SDK's OAuth client, when it is given only the server URL, then it finds the sign-in, registers, and after Allow calls a tool.
- Given a Draft only connection whose app asked for full access, when it calls `publish_campaign`, then it is refused and is not sent to sign in again.
- Given two refreshes at the same moment, when both answers arrive, then the connection still works.
- Given a normal sign-in with no pending request, when it completes, then it behaves as before.

## Design Notes

The authorize handler can only answer with a redirect, so it stores the request and redirects to an entry route in the web app, which sets the cookie and moves on to `/oauth/consent`. The id is random, lives 10 minutes and grants nothing by itself.

Vendor facts, read 2026-12-24 from their documentation:
- ChatGPT: without the RFC 9207 `iss` promise it uses `https://chatgpt.com/connector/oauth/{id}`, which it registers itself. Sends `resource`. So do not advertise `iss` support.
- Claude: `https://claude.ai/api/mcp/auth_callback`; reads only the first authorization server; allows 10 seconds for discovery, registration and token; refreshes 5 minutes early; needs a 401 with `WWW-Authenticate`. Claude Code uses loopback with any port.
- Grok Build: `https://www.cursor.com/agents/mcp/oauth/callback` and `http://localhost:8787/callback`; public client.

A signed-out tab, an expired token and a fresh token all come from shared vendor addresses. So a token that is known but expired or revoked is not a guess and does not count as a failed attempt, and a token just issued counts as known.

## Verification

**Commands:**
- `python -m pytest tests/mcp -q` from `backend/`, without and with `TEST_POSTGRES_URL` -- expected: all pass; skips only without it
- `npx tsc --noEmit`, `npx vitest run`, `npm run lint` from `frontend/` -- expected: clean, all pass, no new problems

**Manual checks:**
- Browser at 1280 and 375 px against the local backend: the full flow with an MCP client, every state in 4.3, sign-in by password.
- Real Claude, ChatGPT and Grok Build: only after release or through the user's tunnel, with the user.

## Suggested Review Order

**Who may answer a request**
- One use link, a key in the browser, the account and app shown must be the ones answered for. `backend/app/routers/oauth.py:150`, `:205`
- The cookie and the calls to the API from our own web server. `frontend/lib/oauthRequest.ts`

**Codes and tokens**
- Exchange, refresh with two minutes of grace, reuse ends the connection. `backend/app/db/repositories/oauth.py:249`, `:314`
- What is counted, and that junk never holds up a real code. `backend/app/mcp/oauth.py:357`

**What an app may call itself and where it may live**
- Names and addresses. `backend/app/services/oauth_apps.py:39`, `:95`

**What the person sees**
- The consent page and every end state. `frontend/app/oauth/consent/ConsentClient.tsx`, `frontend/lib/consent.ts`
- Connected apps. `frontend/components/agents/ConnectedApps.tsx`

**What is kept, and for how long**
- Clean-up, then the Privacy words that a test ties to it. `backend/app/db/repositories/oauth.py:439`, `frontend/app/(public)/privacy/page.tsx`
- Migration with row level security. `backend/alembic/versions/20261224_2141_9ac297d38b03_add_oauth_sign_in.py`

**Attacks, as tests**
- `backend/tests/mcp/test_sign_in_attacks.py`, `test_sign_in_rules.py`
