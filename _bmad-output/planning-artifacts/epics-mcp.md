# Epic 35: AI agents operate PersonPress (MCP)

Intent (Boris, 2026-12-24): "i want the mcp feature, so ai agent can handle everything in personpress". Video posting from day one. Orchestrated story by story on `feat/mcp-server`.

## Decisions

- A remote MCP server at `/mcp` inside the FastAPI process, on the official `mcp` Python SDK, stateless with JSON responses.
- Tools call the existing REST routes in-process, as the token's user, so ownership checks, plan limits and publish guards are reused and never rewritten.
- Each access is "Draft only" (default) or "Full access" (also approves, schedules, publishes and edits live articles).
- Never available to an agent at any level: password, account deletion or export, billing, creating tokens, connecting or disconnecting platforms, deleting a client.
- All plans, trial included, with the existing limits.
- Draft-only writes need a Campaign in `pending_approval` with no scheduled time.

## Stories

- 35-1 Harden what agents can reach: safe website fetch, safe storage paths, no approved post changed without a new review.
- 35-2 MCP server and access tokens (backend): token model and routes, `/mcp`, tools for clients, voice, campaigns, post formats, video upload, Plan My Week, publishing, articles and analytics.
- 35-3 Media from agents: import an image or a video from a public link, for agents that cannot upload files.
- 35-4 AI agents screen: create, copy once, revoke, setup steps per AI app (Sally, frontend-design).
- 35-5 OAuth sign-in with a consent page, for ChatGPT and one-click connectors.
- 35-6 Clipping Studio tools for the steps that do not need the browser.
- 35-7 Public MCP page and setup docs.
