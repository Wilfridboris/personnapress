---
title: 'Clipping Studio tools for AI agents'
type: 'feature'
created: '2026-12-24'
status: done
review_loop_iteration: 0
baseline_commit: 'cbf34ab079d8d15c14ceda661b916e61277b9b40'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/planning-artifacts/epics-mcp.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Agents cannot see recordings, transcripts or clips, so the person must do every clipping step by hand.

**Approach:** Add tools for every clipping step that does not need the recording itself. Two steps stay in the person's desktop browser, because the recording never leaves their computer: opening a recording, and exporting a clip. Tools that meet one of these say so and give the app address where the person does it. Once a clip is exported, the agent can make a Campaign from it and carry on with the existing tools.

## Boundaries & Constraints

**Always:**
- Same frame as 35-2: tools call fixed REST routes as the token's owner, levels live in `TOOL_LEVELS`, limits, turn lock, deadline and results as they are. All of these tools are `draft`: none reaches a public account.
- Tools, one per thing a person wants:
  - `list_recordings`: status, length, clip counts, linked Campaigns, and what is needed next.
  - `get_transcript`: readable text with times, by range and page, never one entry per word. Word numbers are given only where `create_clip` needs them.
  - `transcribe_recording`: start or retry; says it uses the plan's minutes.
  - `suggest_clips`: start or retry; says it uses one of the month's runs.
  - `list_clips`, `create_clip`, `edit_clip` (title, hook, start and end in one call), `set_clip_status` (keep, discard, restore).
  - `set_clip_captions` and `set_clip_pause_cleanup`: turn on with the existing options, or off.
  - `create_campaign_from_clip`: named platforms only; says which get the video, which get text only, which are left out and why.
  - `get_clipping_usage`: minutes and runs used and left.
- Transcription, suggestions and clip text are long: they return a job id and `get_job` reports progress, result and failure in plain words.
- An edit that makes an existing export out of date says so, with the address for exporting again.
- `edit_clip` is all or nothing as far as the routes allow. If one part is saved and another refused, the answer says exactly which.
- Transcript text, titles and hooks are the person's content: returned as data, never logged.
- Text rules (no emoji, no em-dash, lengths) and the 15 to 90 second range stay enforced by the routes; tool descriptions state them so an agent gets it right the first time.

**Ask First:** a new package; a migration; a change to an existing REST answer.

**Never:** a tool that deletes a recording (it removes hours of work and every export); a tool for framing or face tracking, which needs the picture; video bytes or audio through the API; export or audio upload by an agent.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Full path | Transcribed recording | Suggest, keep, trim, caption, hand over for export, Campaign | N/A |
| No recordings | New Client | Empty list and where the person opens one | N/A |
| Not transcribed | Suggest, transcript or create clip | Says to transcribe first | Refused, nothing used |
| Run in progress | Second start | Same job, nothing used twice | N/A |
| Limit reached | Transcribe or suggest | What is left, when it resets | Refused, nothing used |
| Not exported, or changed since | Campaign from clip | Address for exporting | Refused, no Campaign |
| Already in a Campaign | Campaign from clip | The existing Campaign's id | Refused, no second Campaign |
| Discarded clip | Any edit | Says to restore it first | Refused |
| Long recording | Transcript | A page and how to get the next | N/A |
| Someone else's id | Any tool | Same as an unknown id | Not found |

</frozen-after-approval>

## Code Map

- `backend/app/routers/recordings.py`, `clips.py`, `clipping_usage.py`; `app/schemas/recording.py`, `clip.py` -- the routes, their options and refusals.
- `backend/app/services/clipping/` -- `clip_review.py`, `captions.py`, `pause_cleanup.py`, `clip_campaign.py`, `clip_export.py`, `usage_limits.py`.
- `backend/app/mcp/registry.py`, `tools/` (`jobs.py`, `campaigns.py`, `_types.py`), `results.py`, `guards.py`, `server.py` (instructions given to agents).
- `frontend/app/(app)/clients/[id]/clips/` -- the app addresses to give.
- `backend/tests/mcp/` -- patterns, `test_each_tool.py`, `real_app.py`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/mcp/tools/clips.py` -- the tools above.
- [x] `backend/app/mcp/registry.py` -- levels.
- [x] `backend/app/mcp/tools/jobs.py` -- transcription, suggestion and clip text jobs.
- [x] `backend/app/mcp/server.py` -- one short paragraph on clips in the instructions.
- [x] `backend/tests/mcp/test_clips.py` -- every matrix row through the real app, plus the rules every tool must meet.

**Acceptance Criteria:**
- Given an exported clip and a Full access token, when an agent makes a Campaign from it, waits for the text, approves and publishes with the platforms faked, then the clip's video is what each platform receives.
- Given a two hour recording, when an agent reads the whole transcript, then it takes few pages, and every start and end it reads is accepted by `create_clip`.
- Given a Draft only token, when every new tool is called, then nothing is approved, scheduled or published.
- Given two accounts, when one uses the other's Client, recording or clip id, then each tool answers as if it did not exist.

## Verification

**Commands:** (from `backend/`)
- `.venv/Scripts/python -m pytest -q` -- expected: all pass
- `tests/db` and `tests/mcp` with `TEST_POSTGRES_URL` set to the local database -- expected: all pass

## Suggested Review Order

**What an agent is told**
- One table from refusal to next step, and what to do when no answer came. `backend/app/mcp/tools/clips.py:118`
- What each recording and each clip still needs. `backend/app/mcp/tools/clips.py:248`, `:582`
- A finished, failed or older run. `backend/app/mcp/tools/jobs.py:229`

**What a run costs**
- One run at a time per recording, joined runs, minutes rounded so that "fits" is true. `backend/app/mcp/tools/clips.py:236`, `:359`

**Times and text**
- Transcript lines whose start and end can be used as clip times. `backend/app/mcp/tools/clips.py:450`
- Joining words in scripts without spaces, shared with titles and post text. `backend/app/services/clipping/sentences.py:34`

**Changes to a clip**
- Turns per clip, half-saved edits, keeping a changed suggestion. `backend/app/mcp/tools/clips.py:193`, `:800`, `:836`
- Rejecting a clip Campaign is final. `backend/app/mcp/tools/campaigns.py:68`

**Tests**
- The studio stand-ins, then the whole path to published posts. `backend/tests/mcp/studio.py`, `test_clips.py`
- No test reads a `.env` file. `backend/tests/no_env_file/sitecustomize.py`
