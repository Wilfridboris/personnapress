---
title: 'AI agents screen'
type: 'feature'
created: '2026-12-24'
status: 'done'
review_loop_iteration: 0
baseline_commit: '38b8a04'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/ux-ai-agents-2026-12-24.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The backend can issue access tokens for AI agents, but a person has no screen to create one, set up their AI app, see what has access, or stop it.

**Approach:** Build sections 1, 2 and 5 of Sally's design (`ux-ai-agents-2026-12-24.md`), the design of record: an "AI agents" section on Account and the page `/account/ai-agents`. Its acceptance lists (1a to 1d, 2a to 2j, and section 5) are this story's acceptance criteria.

## Boundaries & Constraints

**Always:**
- Follow the design's copy, states, focus rules and components. Existing kit components first; new shared ones only where the design names them (`lib/aiAgents.ts`, `lib/aiApps.ts`, `AccessLevelChoice`, `components/ui/CodeBlock.tsx`).
- The raw token lives in component state only, and is cleared on close.
- Every "verify at build time" item is checked against the vendor's current official documentation. If it cannot be confirmed, use wording that names no menu.
- Copy has no em-dashes, no double dashes in prose and no emoji. Icons come from the installed library. The product name comes from `BRAND_NAME`.
- Read the matching guide in `node_modules/next/dist/docs/` before writing routes. Load data with TanStack Query in client components, not in server components.

**Ask First:** a new npm package; a change to the design's wording about risk.

**Never:** section 3 and 4 (35-5); sign-in steps for Claude and ChatGPT (show the "not available yet" line the design gives); changes under `backend/`, where another agent is working.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Create, unchanged form | Name only | Sends `draft`, `expires_in_days: 90`; shows the token once | N/A |
| Old sign-in after a password reset | 403 `SIGN_IN_AGAIN` | Dialog keeps the entries | "Sign in again to create a token." with a link that comes back to this page |
| Email not verified, limit, 429, no response | 403 `EMAIL_NOT_VERIFIED`, 409 `TOKEN_LIMIT_REACHED`, 429, network | The design's table in 2.4 | Entries kept |
| Server switched off | Token routes answer, `/mcp` does not | See Design Notes | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/schemas/agent_token.py`, `app/routers/agent_tokens.py` -- the contract (read only): `GET/POST /api/v1/account/agent-tokens`, `DELETE /api/v1/account/agent-tokens/{id}`.
- `frontend/app/(app)/account/` -- `AccountSection`, `SECTION_IDS`; `frontend/lib/plans/links.ts`.
- `frontend/components/ui/` -- `ChoiceGroup`, `Dialog`, `ConfirmDialog`, `InlineAlert`, `Card`, `EmptyState`, `SkeletonGroup`, `Disclosure`, `Field`.
- `frontend/lib/status.ts` -- add the `access` domain. `frontend/lib/` date helpers (`asUtcDate`).
- `frontend/proxy.ts` -- session handling on routes.

## Tasks & Acceptance

**Execution:**
- [x] `frontend/lib/aiAgents.ts`, `lib/aiApps.ts`, API client and query hooks -- shared copy, app list, data.
- [x] `frontend/components/ui/CodeBlock.tsx`, `AccessLevelChoice` -- shared components.
- [x] `frontend/app/(app)/account/` -- the section and the `ai-agents` page with `loading.tsx` and `error.tsx`.
- [x] Tests -- every matrix row and every acceptance item that a component test can prove.

**Acceptance Criteria:**
- Given the design's acceptance items for sections 1, 2 and 5, when each is checked, then it holds, or the report says which could not be proven and why.
- Given a password change, when the token list is read, then the text says that changing the password keeps AI apps connected and that resetting it turns every token off.

## Design Notes

Two facts settled after the design was written. A password change made while signed in keeps tokens working; only a reset turns them off. Creating a token needs a sign-in newer than the last password reset.

The server URL is `NEXT_PUBLIC_API_URL` plus `/mcp`. The server is off in production until its switch is set, so the section and the page also need a frontend switch, `NEXT_PUBLIC_AI_AGENTS_ENABLED`: when it is not `true`, the section is hidden and the page is a 404. Add it to the example env file.

## Verification

**Commands:** (from `frontend/`)
- `npx tsc --noEmit` -- expected: clean
- `npx vitest run` -- expected: all pass
- `npm run lint` -- expected: no more than the 39 errors and 543 warnings that were there before, none in new files

**Manual checks:**
- Browser at 1280 px and 375 px, keyboard only, with the API stubbed: create, copy, close without copying, revoke, expired and limit states.

## Suggested Review Order

**Sign-in, which touches every account**

- Only fixed keys lead anywhere, and none while the switch is off.
  [`loginReturn.ts:18`](../../frontend/lib/loginReturn.ts#L18)

- Login opens while signed in, only with a valid key.
  [`proxy.ts:81`](../../frontend/proxy.ts#L81)

- Google failures return to where the person came from.
  [`route.ts:20`](../../frontend/app/api/auth/google/callback/route.ts#L20)

- A new sign-in clears the last account's data.
  [`auth.ts:17`](../../frontend/lib/auth.ts#L17)

**The page**

- Lists, creates, replaces and revokes tokens.
  [`AiAgentsClient.tsx:77`](../../frontend/app/(app)/account/ai-agents/AiAgentsClient.tsx#L77)

- Shared wording about what agents may do.
  [`aiAgents.ts:47`](../../frontend/lib/aiAgents.ts#L47)

- One entry per AI app; 35-5 changes only this.
  [`aiApps.ts:114`](../../frontend/lib/aiApps.ts#L114)

**The token**

- Shown once, guarded against closing and leaving.
  [`RevealTokenDialog.tsx:22`](../../frontend/components/agents/RevealTokenDialog.tsx#L22)

- What each failed create or revoke may claim.
  [`aiAgents.ts:240`](../../frontend/lib/aiAgents.ts#L240)

- Copies exactly and says when it could not.
  [`CodeBlock.tsx:42`](../../frontend/components/ui/CodeBlock.tsx#L42)
