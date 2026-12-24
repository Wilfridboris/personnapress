# Epic 35 Context: AI agents operate PersonPress (MCP)

Decisions and story list: `../planning-artifacts/epics-mcp.md`. Findings below were read from the code on 2026-12-24 (656fa98); lines may drift.

## Proven design (throwaway test, mcp 2.4.1 with fastapi 0.135.1, starlette 1.3.1, httpx 0.28.1)

- `MCPServer(token_verifier=..., auth=AuthSettings(...)).streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)` mounted last at "/" answers `/mcp` with no redirect, plus `/.well-known/oauth-protected-resource/mcp`.
- A mounted sub-app's lifespan does not run: enter `mcp.session_manager.run()` in the existing lifespan.
- Tools call the REST routes through a small ASGI caller that returns when the response body is complete and keeps the app coroutine in a tracked task. A plain `httpx.ASGITransport` waits for BackgroundTasks to end.
- Inner calls carry a session JWT of about 60 s, a synthetic per-user client host and a per-user Authorization value, so slowapi counts per user. Routes read only `user_id` from the session. Token revocation and the user must be checked on every call.

## Rules for draft-only access

- Writes need Campaign `pending_approval` and no `scheduled_at`. Article edit and restore, approve, publish, schedule, retry, GitHub publish, headless publish and roadmap approve are full only. Rejecting a scheduled Campaign is full only.
- Approve does not check for a running generation: the tool must refuse while the Campaign's job is active.
- `POST /roadmaps` returns the roadmap id as `job_id`: poll `GET /roadmaps/{id}`.
- Omit revoice (no trial or limit check) and never send `post_again_anyway` without the human asking.

## Media

- Images: multipart through the API, 5 MB, png/jpg/webp. Video: signed Supabase upload, then confirm; exact byte size; mp4/mov. Plain PUT to the signed URL is likely but unverified.
- Media-first: stage, plan, create, wait for the copy job, approve, publish. Existing Campaign: upload, confirm, set format, set media.

## Tokens and accounts

- Model: `DeliveryToken` (`db/repositories/delivery_tokens.py`), but with a unique hash lookup, `user_id`, `scope`, `expires_at`.
- `services/account_service.py` `wipe_user` keeps an anonymized user row, so delete tokens explicitly. `services/account_export.py` needs a section and `token_hash` omitted; extend `tests/db/account_seed.py`.
- Only login checks verified email: require it when creating a token.

## Frontend

- Screen: `/account/ai-agents` with a short section on Account; no sidebar item. Reuse the flow of `components/publishing/DeliveryTokensCard.tsx`, not its raw radios, inputs or missing error state. `ChoiceGroup layout="cards"`, `Field`, `Dialog`, `ConfirmDialog`, `SectionError`, `PageHeader back`. No shared code block exists: create `components/ui/CodeBlock.tsx` with copy.
- Data: `lib/api.ts`, `lib/types.ts`, TanStack Query in client components. Copy: `BRAND_NAME`, no em-dash or double dash, sentence case; guard tests in `__tests__/components/ui/`.
- `proxy.ts` is a public allowlist; login, Google, email verification and onboarding have no return-to. Consent needs a server-held pending request, an opaque id in a short httpOnly cookie, and a frame-ancestors header.
- Public page: template `app/(public)/social-media-content-planner/page.tsx`; also proxy, sitemap, llms.txt, PublicFooter, page test.
- Checks from `frontend/`: `npx tsc --noEmit`, `npm run lint`, `npx vitest run`. A push to `main` deploys the frontend with no tests.

## Design decisions (2026-12-24, design of record: `../planning-artifacts/ux-ai-agents-2026-12-24.md`)

- Access covers every Client of the account; the copy says so. Limiting access to chosen Clients is deferred.
- Full access may have no expiry, with the warning shown.
- A password reset revokes access tokens and signed-in apps alike.
- Revoking access never cancels scheduled posts; the dialog explains it.
- The consent route needs its own handling in `proxy.ts`; login returns only to the fixed consent path, never to an address from the URL.
