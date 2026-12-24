---
title: 'MCP server and access tokens'
type: 'feature'
created: '2026-12-24'
status: 'done'
review_loop_iteration: 0
baseline_commit: '0e5b31a0d23ee2292d59c780a59d8c19fc65cf58'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-context.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-route-reference.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** AI agents cannot operate PersonPress: there is no agent interface and no credential a user can hand to one.

**Approach:** Serve a remote MCP server at `/mcp` inside the API. A user-level access token, "draft" or "full", authenticates it, and each tool calls our existing REST routes in-process as that user.

## Boundaries & Constraints

**Always:**
- Tools reach data only through the existing REST routes. Each tool names its own fixed method and path; path ids are validated as UUIDs or known platform names.
- Every request checks the token: hash match, not revoked, not expired, user exists and is verified. Raw tokens are shown once and never stored or logged.
- Every tool declares its level in one registry, and a test fails if a tool has none. A draft token calling a full tool gets a plain refusal that says a Full access token is needed.
- Draft-level Campaign writes require `pending_approval` and no `scheduled_at`.
- Tools that reach the public say so in their description and carry destructive or open-world annotations. Text from articles, sites and posts is returned as data.
- Results are compact JSON with ids and the next useful step; errors carry our code and plain message, never a traceback.

**Ask First:** changing an existing REST contract; a second process or worker.

**Never:** tools for password, account deletion or export, billing, token management, connecting or disconnecting platforms, or client deletion; a generic "call any route" tool; `revoice`; `post_again_anyway` without an explicit argument described as needing the person's own request.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| No, bad, revoked or expired token | any `/mcp` request | 401 with `WWW-Authenticate` | no tool runs |
| Draft token publishes | `publish_campaign` | refused, inner route never called | plain message |
| Draft edits a scheduled Campaign | `update_campaign_text` | refused, schedule untouched | plain message |
| Another user's id | any id tool | same not-found answer as REST | no data leaks |
| Generation started | `create_campaign` | returns ids at once; the job continues | N/A |
| Edit while publishing | any Campaign edit with a publish job open | refused at both levels, says to wait | plain message |
| Approve while generating | active job on the Campaign | refused, says to wait | plain message |
| Publish without platforms | `platforms` missing | refused: platforms must be named | plain message |
| Plan or trial limit reached | create tools | our limit message | no retry advice |
| Too many calls | over 120 a minute per token | 429 with `Retry-After` | other users unaffected |
| Account deleted, password reset | existing token | stops working at once | 401 |

</frozen-after-approval>

## Code Map

- `epic-35-route-reference.md` -- every route, field, level, sequence and side door. `epic-35-context.md` -- the proven mounting and in-process call design.
- `backend/app/main.py:28` -- lifespan (add the MCP session manager); mount last so REST routes win.
- `backend/app/core/security.py` -- `create_session_token` is fixed at 7 days: add a separate short-lived mint.
- `backend/app/db/repositories/delivery_tokens.py`, `models.py:498` -- token pattern, including the `last_used_at` throttle at `routers/public_articles.py:160`.
- `backend/app/services/account_service.py:176`, `account_export.py`, `tests/db/account_seed.py` -- must learn the new table. The password reset path is in `services/auth_service.py`.
- Video upload, checked on local Supabase: `PUT {SUPABASE_URL}/storage/v1/object/upload/sign/{bucket}/{object_name}?token={ticket token}` with `Content-Type` stores the file in one request, no other header needed. The token lives 2 hours, although tickets say 24: tell agents 2 hours. `byte_size` must be exact.
- A local Supabase and Postgres run now; `backend/.env.test.local` holds their settings (source it, never print it). Never approve or publish on the test user's Campaigns: use throwaway users and stubbed platform calls.
- `backend/tests/routers/conftest.py` replaces slowapi with no-ops: put MCP tests outside that folder.

## Tasks & Acceptance

**Execution:**
- [x] `backend/requirements.txt` -- pin `mcp==2.4.1`.
- [x] `backend/app/db/repositories/models.py`, `agent_tokens.py`, one CLI-generated migration -- `agent_tokens`: user_id, name, token_prefix, unique token_hash, scope, expires_at, revoked_at, last_used_at, created_at. Tokens are `ppa_` plus 32 random bytes.
- [x] `backend/app/routers/agent_tokens.py` -- cookie-authenticated `GET`, `POST` and `DELETE /account/agent-tokens`; name 1 to 80, scope default `draft`, `expires_in_days` 30, 90 (default), 365 or null; at most 20 active, expired and revoked ones not counted. Distinct error codes `EMAIL_NOT_VERIFIED` and `TOKEN_LIMIT_REACHED`; the list returns expired tokens too, with their dates.
- [x] `backend/app/mcp/` -- `auth.py` (verifier), `caller.py` (in-process ASGI call), `registry.py` (levels), `server.py`, and tool modules: clients and voice; campaigns, formats and content; media (existing uploads plus signed video upload and confirm, media plan and create); week plans; publishing; articles; analytics; jobs (with a wait of up to 25 s).
- [x] `backend/app/main.py`, `core/config.py` -- mount, lifespan, `MCP_ENABLED` switch, public resource URL.
- [x] `backend/app/services/account_service.py`, `account_export.py`, `auth_service.py` -- delete, export without the hash, revoke on password reset.
- [x] `backend/tests/mcp/` -- matrix rows through the real `/mcp` endpoint, plus a check that every tool's method and path exists in the app's route table.

**Acceptance Criteria:**
- Given a full token and connected accounts, when an agent follows the tool descriptions alone, then it can go from an idea to a published blog and social posts, and from a video file to a published Reel.
- Given the server instructions, when an agent reads them, then they explain clients, Campaigns, the review rule, both levels and job polling in under 400 words.
- Given `MCP_ENABLED` is off, when `/mcp` is called, then it answers 404 and nothing else changes.

## Spec Change Log

**2026-12-24, after review.** The frozen block is unchanged. Behavior that goes beyond the text above:
- Creating a token needs a session made under the account's current password (a `cred` claim in the session JWT); an older one gets 403 `SIGN_IN_AGAIN`. A password reset revokes tokens. Changing the password while signed in does not.
- Limits: 120 calls a minute per token and 240 per user over all their tokens. An address that sends 30 tokens that do not work within a minute gets 429; tokens that worked lately still pass.
- `/mcp` answers only to the host in `MCP_RESOURCE_URL`, else 421. For a local URL, any local name works.
- One deadline of 110 s covers a whole tool call. `TIMED_OUT` means nothing changed; `STILL_WORKING` means it may yet finish. The Campaign's turn is held until the route has answered.
- A Campaign cannot change while it is being written, whatever the token's level. An approval also waits for open thread, poll and document drafts.
- `services/running_work.py` keeps in-process notes of running GitHub publishes and generation jobs, because no REST answer shows them. This relies on the API being one process.
- `retry_publish` needs a recorded failure (`NO_RECORDED_FAILURE`, `OUTCOME_UNKNOWN`). Moving a schedule needs named platforms when none are stored. A blog scheduled in the web app gives `BLOG_SCHEDULED`.
- `get_analytics` and `list_week_plans` take `page` and `page_size`.
- Each changing call logs one line: token id, user id, tool, target id, outcome. Error reports about agent calls carry no variables, request data or SQL values (`core/sentry.py`).
- On shutdown the scheduler is paused first, then agent work gets up to 30 s.

## Design Notes

List all tools to both levels: a refused call that explains itself lets the agent tell the person what to change. Prefer one tool per user intent over one per route, for example `get_campaign` merges the Campaign with its post formats, and `schedule_campaign` creates or moves a schedule. Aim for at most 45 tools.

## Verification

**Commands:** (from `backend/`)
- `TEST_POSTGRES_URL=<local Postgres, migrated to head> python -m pytest tests/mcp -q` -- expected: all pass, on SQLite and on Postgres. In Git Bash, without printing the value: `export TEST_POSTGRES_URL="$(grep '^DATABASE_URL=' .env.test.local | cut -d= -f2- | tr -d '"\r')"`.
- Without `TEST_POSTGRES_URL` the same command skips every Postgres case and is **not a full run**: `list_articles`, `get_analytics`, the `status=writing` filter and the token row lock are only checked on Postgres. A full run skips only the few cases marked for the other database.
- `TEST_POSTGRES_URL=... python -m pytest tests/db -q` -- expected: all pass
- `python -m pytest -q`, split by folder in parallel -- expected: no new failures
- `alembic heads` -- expected: one head

## Suggested Review Order

**Who may call, and what for**

- Token check on every request; the raw token stops at the door.
  [`auth.py:49`](../../backend/app/mcp/auth.py#L49)

- Create, list and revoke; an old sign-in cannot create.
  [`agent_tokens.py:53`](../../backend/app/routers/agent_tokens.py#L53)

- Session claim that ties a sign-in to the current password.
  [`security.py:60`](../../backend/app/core/security.py#L60)

- One place decides which tools need Full access.
  [`registry.py:94`](../../backend/app/mcp/registry.py#L94)

**How a tool reaches the app**

- In-process call to the existing routes, with one deadline.
  [`caller.py:225`](../../backend/app/mcp/caller.py#L225)

- One change at a time per Campaign.
  [`guards.py:36`](../../backend/app/mcp/guards.py#L36)

- No edits while writing or publishing.
  [`guards.py:193`](../../backend/app/mcp/guards.py#L193)

**Publishing**

- Named platforms only, checked against connections.
  [`publishing.py:101`](../../backend/app/mcp/tools/publishing.py#L101)

- Retry needs a recorded failure.
  [`publishing.py:231`](../../backend/app/mcp/tools/publishing.py#L231)

- Notes of running GitHub publishes, in this process only.
  [`running_work.py:23`](../../backend/app/services/running_work.py#L23)

**Running it**

- Switch, mount and shutdown order.
  [`main.py:31`](../../backend/app/main.py#L31)

- Error reports about agent calls hold no content.
  [`sentry.py:27`](../../backend/app/core/sentry.py#L27)

**Tests**

- One successful call per tool.
  [`test_each_tool.py:1`](../../backend/tests/mcp/test_each_tool.py#L1)
