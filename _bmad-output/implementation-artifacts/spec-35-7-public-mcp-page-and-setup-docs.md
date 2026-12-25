---
title: 'Public MCP page and setup docs'
type: 'feature'
created: '2026-12-24'
status: 'done'
review_loop_iteration: 0
baseline_commit: 'ba3280d3ed846ce40992dcd0df205fc4134b5d00'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/epics-mcp.md', '{project-root}/_bmad-output/planning-artifacts/ux-ai-agents-2026-12-24.md', '{project-root}/_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Nobody can learn from the website that AI agents can run PersonPress, and people who connect one have no guide outside their account.

**Approach:** A public feature page at `/mcp-server` and a guide at `/mcp-server/docs`, in the same style as the headless blog API pages. They describe the product as it is on the day all of Epic 35 ships: sign-in for Claude, ChatGPT, Grok Build (Cursor) and Claude Code, and access tokens for other apps.

## Boundaries & Constraints

**Always:**
- Say only what is true at release. Draft only is the default and nothing publishes without a person; Full access is a choice, and the page says plainly what it allows. Name what no agent can do.
- The page's H1 and title follow [Feature] + [Action] + [Platform]. The reader is a founder, coach or agency owner, not a developer; the guide may be more technical.
- Setup steps, access wording, server URL and app names come from `lib/aiApps.ts` and `lib/aiAgents.ts`, so the website and the account page cannot differ. If the pages need something those files lack, add it there.
- The list of tools in the guide comes from one data file, never typed into the page.
- The switch `NEXT_PUBLIC_AI_AGENTS_ENABLED` also controls these pages: when off they are a 404 and appear in no menu, footer, sitemap or `llms.txt`.
- Existing sentences on the website that say everything is approved by a person must stay true: change them to say it is so unless you give an agent Full access. List each one you change.
- No em-dashes, no double dashes in prose, no emoji, icons from the installed library, no AI marketing words. No invented numbers, quotes, customers or logos of other companies.

**Ask First:** a new package; a claim about a vendor that its documentation does not support.

**Never:** screenshots of other companies' products; a listing in a vendor's directory; changes under `backend/`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Switch on | `/mcp-server`, `/mcp-server/docs` | Public, indexable, static, linked from footer, sitemap and `llms.txt` | N/A |
| Switch off | Same addresses | 404, linked from nowhere | N/A |
| Signed-in visitor | Call to action | Goes to `/account/ai-agents` | N/A |
| Signed-out visitor | Call to action | Sign-up, as on the other feature pages | N/A |

</frozen-after-approval>

## Code Map

- `frontend/app/(public)/headless-blog-api/page.tsx`, `docs/page.tsx`, `ai-video-clip-maker/page.tsx` -- structure, metadata, JSON-LD, FAQ, `force-static`.
- `frontend/components/marketing/` -- public nav, `PublicFooter.tsx`, home sections, `plans.data`.
- `frontend/app/sitemap.ts`, `app/llms.txt/route.ts`, `proxy.ts` (public routes).
- `frontend/lib/aiApps.ts`, `lib/aiAgents.ts`, `lib/aiAgentsSwitch.ts`.
- `backend/app/mcp/registry.py`, `tools/` -- tool titles, levels and descriptions (read only).
- `shared/fixtures/` -- data shared by both sides.

## Tasks & Acceptance

**Execution:**
- [x] `_bmad-output/planning-artifacts/ux-mcp-page-2026-12-24.md` -- short design by Sally: sections, copy, wireframes at 1280 and 375 px, what makes this page its own.
- [x] `shared/fixtures/mcp-tools.json` -- name, title, level (draft or full) and one plain sentence per tool, grouped by what a person wants to do. Made by a small script from the registry; the orchestrator refreshes it and adds the backend check once 35-3 and 35-6 are in.
- [x] `frontend/app/(public)/mcp-server/` -- page and guide: what to ask an agent for, how to connect each app, the two levels, limits, stopping access, common problems.
- [x] Footer, sitemap, `llms.txt`, public routes, links from the account page to the guide.
- [x] Tests -- matrix rows, metadata, JSON-LD equal to the visible FAQ, copy rules, tool list complete.

**Acceptance Criteria:**
- Given the guide, when someone who has never heard of MCP follows it for their app, then every step names something they can see, checked against the vendor's current documentation.
- Given the page, when read by a careful buyer, then no sentence promises something the tools do not do.
- Given both pages, when checked with axe at 1280 and 375 px, then there are no violations and no sideways scroll.

## Verification

**Commands:** (from `frontend/`)
- `npx tsc --noEmit`, `npx vitest run`, `npm run lint` -- expected: clean, all pass, no more than 39 errors and 542 warnings
- `npm run build` with the switch on and off -- expected: both succeed; the pages are static when on

**Manual checks:**
- Browser at 1280 and 375 px, both pages, keyboard only.

## Suggested Review Order

**Signing in and coming back**
- Only fixed keys lead anywhere; each stands for one path. `frontend/lib/loginReturn.ts:14`
- Sign-up hands the key over; it is removed on arrival. `frontend/proxy.ts:65`
- Google keeps it only when onboarding comes first. `frontend/app/api/auth/google/callback/route.ts:92`

**What the pages promise**
- Copy, requests and the build guard for apps without steps. `frontend/components/marketing/mcp/mcp.data.ts:44`
- Risk wording shared with the account page. `frontend/lib/aiAgents.ts`
- Tool list, levels and limits, a copy checked against the shared file. `frontend/lib/mcpTools.json`
- Every approval promise on public pages, judged one by one. `frontend/__tests__/marketing-approval-promises.test.ts:68`

**Pages**
- `frontend/app/(public)/mcp-server/page.tsx`, `frontend/app/(public)/mcp-server/docs/page.tsx`

## Left for later stories

- 35-3: rename the tool title "Post the person's own media", then refresh both tool files.
- 35-5: steps for Claude, ChatGPT, Claude Code and Grok Build; without them a release build with the switch on fails.
- 35-6: add clips to the access sheet, requests, limits, common problems and "What does the AI app see?"; move the refresh script into the project with a backend test that compares it with the registry.
- Release: the 1 GB video limit on the pages is the backend default; check `VIDEO_UPLOAD_MAX_BYTES` on the server.
