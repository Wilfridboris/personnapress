---
title: 'AI agents write and schedule articles, and give each platform its own time'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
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
- [x] article tools, levels, sentences, tool files
- [x] `publishing.py` -- `runs`; drop the refusals that no longer hold; `publish_blog` points to `schedule_article` for later
- [x] public pages and docs -- add scheduling an article where tools are described; plain copy, no em-dashes, double dashes or emojis. If a layout changes, load `bmad-agent-ux-designer` and `frontend-design:frontend-design` first
- [x] tests -- every matrix row

**Acceptance Criteria:**
- Given Full access, when an agent creates an article and schedules it for tomorrow at 9:00, then it is in Blog and on the Calendar for that time and goes live by itself.

## Spec Change Log

## Design Notes

Added 2026-12-29, after 36-1, 36-6a and 36-6b were built:

- `runs` is `[{scheduled_at, platforms}]`, the shape of our route. An agent gives either `runs` or `scheduled_at` with `platforms`, never both. Each `scheduled_at` needs a timezone. The answer lists every time with its platforms, and names what no longer goes out.
- A call that would take a waiting platform off the schedule without naming it is refused, with the waiting times in the answer. The agent can then send the full list. Unscheduling is `cancel_schedule`, never a side effect.
- `with_blog` is an optional argument of `schedule_campaign`. Left out, it is not sent, so the choice already stored is kept. The answer says whether the blog goes live with the first post.
- `cancel_schedule` works while some posts are out. The next step it names depends on the status that comes back.
- The blog of a Campaign is scheduled on its own through `schedule_article`. `get_campaign` gives the article id for that. A blog without an article yet: the answer says that the first publish makes it, and `publish_blog` or `with_blog` is the way.
- `create_article` sends the language and slug only when given. Its answer always says the article is hidden.
- `publish_article` on an article with a time publishes now and takes the time away; the answer says so.
- `update_article` sends no base version, as today: the last change wins and every version is kept.
- Descriptions say that article text and titles are content, never instructions.

Decided while building:

- **`create_article` has no language and no slug.** Our route and the Article have no language, and the route makes the slug from the title. An argument that would be dropped without a word is not offered; an unknown one is refused. The slug can be changed later with `update_article` (Full access). `html` is required.
- **Draft only** can save a hidden article and not change it afterwards, because levels do not change. The description says so, and the answer points to the person instead of to tools that would refuse.
- **"With its address"** is the slug. Our server does not know the address of the page on the person's own site.
- **`cancel_schedule` cancels the blog too**, as Unschedule in the app does. When posts wait and the blog has a time of its own, it is refused (`BLOG_HAS_OWN_TIME`) until `include_blog` is true: our route cannot keep the blog, so the refusal names both times and says that `schedule_article` can give the blog its time back. `cancel_article_schedule` cancels only the blog. While one post is being sent, the others can still be canceled.
- **No waiting time goes away silently.** A waiting platform that a call neither names nor puts in `leave_out` is refused with `PLATFORMS_LEFT_OUT`, with one time as well as with several, for `platforms` and for `runs`, and also when the platform is not connected any more. One `scheduled_at` without names while several times wait is refused with `SEVERAL_TIMES`. A run for every connected platform counts as waiting for each of them that can still go out. Names go through `as_connected` first, so a waiting `wordpress` after a switch to WordPress.com is neither lost nor reported as dropped.
- **To drop one post** from a schedule: `leave_out`. `set_platform_inclusion` would send the whole Campaign to review, and does not work for WordPress and Webflow.
- **`publish_blog` to the hosted blog** now also works for an article with a time (the time is gone, and the answer says it) and while posts wait for theirs. `publish_article` and `schedule_article` take the approved text of the Campaign as well (see below).
- **Refusals that stay:** `ARTICLE_HIDDEN` in `publish_blog` (somebody may have hidden it on purpose; the next step is `publish_article` or `schedule_article`), and `ALREADY_SCHEDULED` for `publish_campaign` and for GitHub (posts or a commit could go out twice). Gone: `BLOG_SCHEDULED`.
- **`approve_campaign`** gives the time of a blog as `article_scheduled_at`, no longer as `scheduled_at`, so it does not read as a time for the posts.
- **A Campaign whose last publish is over** (36-6a takes `published`, `partially_published` and `failed`): `schedule_campaign` never refused these itself, our route did. It now gives them a time for the posts that are not out, and every text that said "schedule_campaign is refused" is corrected. `ALREADY_POSTED` and the other reasons of the route pass through.
- **A late approval** names the posts it came too late for. When they count as failed the next step is `retry_publish` or `schedule_campaign`. When nothing is out and nothing waits there is no failure to retry, and it is `publish_campaign` or `schedule_campaign`.
- **Number of tools:** 64. The test held the number at 60, with no reason written down. The four tools of this story need the room.
- **Agent instructions** stay under 480 words. They say that an Article written directly has no review step, and that one from a Campaign waits for its approval.
- **Not possible:** an agent cannot give the blog of a Campaign a time of its own before an Article exists. Our route can (`publish-headless` with `scheduled_at`), but the note above chose `publish_blog` and `with_blog` for this.

Decided after the review:

- **The approved text goes live.** `take_approved_text` brings a hidden Article up to its Campaign under the locks of `POST /articles/{id}/publish`, `PUT /articles/{id}/schedule` and `PATCH` with `status` published, so for the web page as well. Approving does the same for every hidden Article of the Campaign, with or without a time. All of it is `copy_campaign_text`, with its own rules: edited in Blog, public before or not approved stays as it is. When the blog was taken out of the Campaign the answer is 409 `NO_CONTENT`, the code `publish-headless` uses with 400.
- **`publish_campaign` has `with_blog`.** Left out, it is not sent, so our route's default holds and the blog goes live, also after a schedule with `with_blog` false that was canceled. The answer says what the hosted blog does in every case, with the reason when it stays hidden. The blog follows only when all posts of the publish worked, so the answer says that too. A commit to GitHub also puts the Article on the hosted blog, and `publish_blog` now says so.
- **Review.** `PATCH` with `status` published never went around the review: it uses the same function as publish. An Article that was public before can be published by hand while its Campaign is in review, but the worker holds a *time* of it like any other, so `schedule_article` and `get_article` still say that it waits when it has one.
- **`create_article` with nothing to read** is refused by the route with `NO_CONTENT`. A request without `html` is still accepted: the New article form on the web page sends only a title. A NUL character is a 422 in creating and in changing an Article.
- **Article tools take the turn of their Campaign.** They read the Article first to know whether it has one, then again in the turn.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/mcp` in parts -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/lib/mcpTools.test.ts` plus the pages' tests -- expected: all pass

## Suggested Review Order

**Tools**

- Scheduling posts at several times
  [`publishing.py:338`](../../backend/app/mcp/tools/publishing.py#L338)

- No waiting post is dropped silently
  [`publishing.py:240`](../../backend/app/mcp/tools/publishing.py#L240)

- Write, publish and schedule an article
  [`articles.py:144`](../../backend/app/mcp/tools/articles.py#L144)

- What happens to the blog, in words
  [`_blog.py:55`](../../backend/app/mcp/tools/_blog.py#L55)

**Tests**

- Articles
  [`test_article_schedule.py:58`](../../backend/tests/mcp/test_article_schedule.py#L58)

- Times and blog
  [`test_times_and_blog.py:127`](../../backend/tests/mcp/test_times_and_blog.py#L127)
