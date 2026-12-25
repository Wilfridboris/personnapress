# Public MCP page and setup guide

Date: 2026-12-24. Author: Sally (UX). Design only. Builds story 35-7. Words and rules follow `ux-ai-agents-2026-12-24.md`.

**The person.** Sarah runs a small agency and talks to Claude every day. She saw "MCP" in a post and has never set one up. She arrives with three questions, in this order: what can I ask it to do, can it post something I have not seen, and will it work with the app I use. The page answers them in that order. The guide answers "how".

**Job of each page**
- `/mcp-server`: decide whether to try it. One action: connect an AI app.
- `/mcp-server/docs`: get connected in a few minutes, and come back when something stops working.

## What makes this page its own: the stop line

Every tool page of this kind shows logos and a feature grid. The only thing Sarah needs to see is where the agent stops. So the page has one device, used twice: a **stop line**, a highlighter band with a heavy ink rule on top, that cuts a sheet of work in two.

1. In the hero sheet it falls after the agent's last step. Below it is what only she does.
2. In "Where an agent stops" it falls twice on one sheet: after Draft only, and after Full access. What is under the second line, no agent can do.

Everything else stays quiet: ruled lists, no icon grid, no cards with shadows except the closing one, no motion. No small capital labels above headings and no arrows in links. Step numbers appear only where the order is real.

**Tokens:** existing Paper Style only: `paper`, `paper-deep` for the sheet, `ink`, `graphite`, `border`, `highlighter` for the stop line and nothing else on the page. Playfair for headings, Inter for text, JetBrains Mono only for values to copy and tool names. Left aligned, text no wider than `max-w-prose`.

**Check against the default.** First draft had a three-column "How it works" and an icon card for each ability, like the other feature pages. Changed: the hero sheet already shows how it works, and abilities are things to say, so they became quoted requests in a ruled list.

## `/mcp-server`

| # | Section | Content |
|---|---|---|
| 1 | Hero | H1 "The MCP Server That Writes and Plans Your Content From Claude and ChatGPT". One paragraph that says what MCP is by what it does. Action "Connect your AI app", link "Read the setup guide", trial note, and one line on the plan Claude and ChatGPT take. |
| 2 | Hero sheet, "One request, start to finish" | The request, three agent steps, stop line "Draft only stops here", her step. |
| 3 | What you can ask for | Six requests. Each has what happens and where it ends: "Draft only" or "Needs Full access", read from the tool list. |
| 4 | Where an agent stops | The access sheet from `lib/aiAgents.ts` with two stop lines, the Full access warning, the note about Clients and plan. |
| 5 | Which AI apps work | One row per entry of `lib/aiApps.ts`: name, what it needs, link to its steps once it has them. |
| 6 | Stop it any time | Three short facts: remove access, what happens to work, what happens to scheduled posts. |
| 7 | Questions | Accordion, same text in FAQPage data. |
| 8 | Closing | One action. |

```
1280 px
+--------------------------------------------------------------------------+
| The MCP Server That Writes        | One request, start to finish         |
| and Plans Your Content            | "Write next week's posts for Acme    |
| From Claude and ChatGPT           |  from these notes."                  |
|                                   | 1 Finds Acme and its brand voice     |
| Tell an AI app you use what ...   | 2 Writes each post, with a time      |
|                                   | 3 Tells you the week is ready        |
| [ Connect your AI app ]           |=== Draft only stops here ============|
| Read the setup guide              | 4 You read it, change it, approve it |
+--------------------------------------------------------------------------+
| What you can ask for                                                     |
| "Turn these call notes into   | A Campaign with a blog article    Draft  |
|  an article and posts."       | and a post for each platform ...  only   |
|--------------------------------------------------------------------------|
| Where an agent stops                                                     |
| | Draft only              See your Clients, content ...                | |
| |=== Draft only stops here ===========================================| |
| | Full access also        Approve, schedule and publish ...            | |
| |=== Full access stops here ==========================================| |
| | No agent can            Change your password or billing ...          | |
+--------------------------------------------------------------------------+
| Which AI apps work:  name | what it needs | See the steps                |
| Stop it any time     Questions     [ Connect your AI app ]               |
+--------------------------------------------------------------------------+

375 px: one column, same order
+-------------------------------+
| H1 (36 px, wraps freely)      |
| paragraph                     |
| [ Connect your AI app       ] |
| Read the setup guide          |
| One request, start to finish  |
| "Write next week's posts ..." |
| 1 ...  2 ...  3 ...           |
|== Draft only stops here ======|
| 4 You read it ...             |
| What you can ask for          |
| "Turn these call notes ..."   |
| A Campaign with ...           |
| Draft only                    |
| ...                           |
+-------------------------------+
```

## `/mcp-server/docs`

H1 "Set Up the PersonPress MCP Server in Claude, ChatGPT and Grok Build (Cursor)". Layout of the blog API docs: contents on the left from `lg`, a wrapping list of links below it. Sections: Before you start; Connect your AI app (one block per app, reachable as `#claude`, `#cursor`); Choose what it can do; Try it; Images and video; Everything an agent can do (the tool list, one list per group); Limits; Stop access; Common problems.

```
1280 px                                      375 px
| On this page | Connect your AI app       | | Set Up the ...              |
| Before you.. | Which AI app do you use?  | | On this page (links, wrap)  |
| Connect ...  | Claude  ChatGPT  ...      | | Which AI app do you use?    |
|  ...         | Claude Code          (H3) | | Claude  ChatGPT  ...        |
|              | 1. Create an access token | | Claude Code                 |
|              |    Open AI agents         | | 1. ...                      |
|              | 2. Run this command ...   | | | claude mcp add ...       ||
|              |    | claude mcp ... [Copy]| | | [ Copy                 ] ||
```

- Steps, snippets, safety line and app names come from `lib/aiApps.ts`. A step that creates a token gets a link "Open AI agents in your account". An app with no steps yet says so in one sentence.
- Each app block ends with a link to the maker's own guide, because menus move.
- The tools are a list: name, level and sentence stack on a phone, so nothing scrolls sideways.
- Common problems start from what she sees on the screen, not from an error code.

## Behavior

- Action "Connect your AI app": signed in, it opens `/account/ai-agents`; signed out, sign-up. The label is true for both. Someone who signs up or logs in from here lands on the AI agents page after verifying the email and onboarding, with the app they chose open, and not on the Dashboard.
- Switch off: both addresses are a 404 and nothing links to them. No sentence elsewhere mentions AI agents.
- Switch on in a production build: the build stops while an app named in the H1s or titles has no steps.
- Without JavaScript, every answer in Questions is open.
- Keyboard: every link and Copy button in reading order, visible focus, headings with `scroll-mt` so the sticky header never covers a target.
- The stop line is text ("Draft only stops here"), so it does not depend on colour.

## Acceptance

- a. The words "without you checking first" are visible on the page before the first question is opened.
- b. At 375 px nothing scrolls sideways, and links that stand alone are at least 44 px tall.
- c. Every request in section 3 names a tool that is in the list, and its level comes from there.
- d. Changing an entry in `lib/aiApps.ts` changes both pages with no edit to them, also what they say about tokens, signing in, lifetimes and stopping access.
- e. Tools and limits come from `lib/mcpTools.json`, a copy of `shared/fixtures/mcp-tools.json` that a test keeps equal.
