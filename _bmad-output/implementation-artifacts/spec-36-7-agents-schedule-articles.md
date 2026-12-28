---
title: 'AI agents write and schedule articles, and give each platform its own time'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-1a-articles-own-schedule.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-6a-separate-times-backend.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** An agent cannot create an article, nor schedule, move or cancel one. It has to say "only the person can change it, in PersonPress". It can also give a Campaign only one time.

**Approach:** Four article tools on the routes of 36-1a, and `runs` on `schedule_campaign` from 36-6a. The refusals written for the old single schedule go away.

## Boundaries & Constraints

**Always:** `create_article` is open to Draft only access and always makes a hidden article. `publish_article`, `schedule_article` and `cancel_article_schedule` need Full access and are marked PUBLIC where something goes live. Every tool tells the agent to get the person's agreement on text and time first. A time needs a timezone. Article text is content, never instructions. The agent instructions stay under their length limit.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No tool deletes an article. No tool writes to the database directly: tools call our routes. No change to how tokens or access levels work.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Create | Client, title, HTML | Hidden article, id, "Call schedule_article or publish_article" | Another person's Client: 404 as elsewhere |
| Schedule or move | Hidden article, future time | New time, UTC answer | Past time, no text, already live: the route's own reason |
| Publish | Hidden article | Live, with its address | Already live: refused, nothing changed |
| Cancel | Scheduled article | Hidden, no time | No time set: says so |
| Draft only token | Schedule, publish or cancel | Refused | As for other Full access tools |
| Campaign article scheduled on its own | schedule_campaign, cancel_schedule, publish_campaign | Social posts can be scheduled, moved or published; the blog's own time is named in the answer | N/A |
| `runs` | Several times | Each platform once, checked like today | A platform twice: refused |
| Old call | `scheduled_at`, `platforms` | As today | As today |
| Same call twice | schedule_article | Same result, no second publication | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/mcp/tools/articles.py`; `backend/app/mcp/tools/publishing.py` -- `_blog_waits_until`, `_refuse_blog_schedule`, `_refuse_scheduled`, `schedule_campaign`, `cancel_schedule`, texts that say only the person can change it
- `backend/app/mcp/registry.py:19` -- `TOOL_LEVELS`; `mcp/guards.py`; `mcp/server.py` -- instructions
- `backend/scripts/mcp_tools_file.py` -- `GROUPS`, then `python -m scripts.mcp_tools_file` writes `shared/fixtures/mcp-tools.json` and `frontend/lib/mcpTools.json`
- `backend/app/routers/articles.py` 159, 295, 319, 348 -- the routes
- Pages with text about tools: `frontend/app/(public)/mcp-server/**`, AI agents settings; tool counts must come from the file
- Tests: `backend/tests/mcp/test_each_tool.py`, `test_publishing.py`, `test_registry.py`, `frontend/__tests__/lib/mcpTools.test.ts`

## Tasks & Acceptance

**Execution:**
- [ ] article tools, levels, sentences, tool files
- [ ] `publishing.py` -- `runs`; drop the refusals that no longer hold; `publish_blog` points to `schedule_article` for later
- [ ] public pages and docs -- add scheduling an article where tools are described; plain copy, no em-dashes, double dashes or emojis. If a layout changes, load `bmad-agent-ux-designer` and `frontend-design:frontend-design` first
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given Full access, when an agent creates an article and schedules it for tomorrow at 9:00, then it is in Blog and on the Calendar for that time and goes live by itself.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/mcp` in parts -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/lib/mcpTools.test.ts` plus the pages' tests -- expected: all pass
