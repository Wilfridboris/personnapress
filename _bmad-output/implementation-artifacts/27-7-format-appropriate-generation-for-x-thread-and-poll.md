---
title: 'Story 27.7: Format-appropriate generation for X thread and poll'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
baseline_commit: '406b7caa4a48d8031c471f2189b7b58579bebd49'
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 27.6 lets a user pick Thread or Poll for X, but the composer only shows "drafted in the next step" and leaves `campaign_posts.content` empty. Nothing produces the format-shaped content, so rich formats cannot be reviewed or published.

**Approach:** Selecting Thread or Poll for X auto-starts a background job that drafts the format in the Client's voice, validates it against the Story 27.3 content-schema registry, and writes it to `campaign_posts.content`. The composer shows a format-appropriate typewriter while drafting runs, then a minimal read-only draft.

## Boundaries & Constraints

**Always:**
- Thread = ordered posts, each aimed within X's 280 limit (`platform_limits.HARD_LIMITS["x"]`); Poll = question + 2 to 4 options + `duration_minutes`. Both in the Client's brand voice (reuse BVP + voice-samples injection).
- Validate every draft via `content_schemas.validate_content(post_format, data)` before writing; write only through `upsert_campaign_post` with `status="pending"`.
- Drafting is a job (`job_type="format_generation"`) dispatched as a BackgroundTask and polled via `useJobStatus`, mirroring the existing generation+typewriter pattern.
- Both providers (`anthropic_client`, `gemini`) expose identical `generate_thread`/`generate_poll` signatures so the `_llm` abstraction stays provider-agnostic.
- No em-dashes, double-dashes, emoji, or exclamation markers in generated content or UI copy (Paper Style).
- Route all new/changed frontend UI through `/web-uiux-architect` (user instruction).

**Ask First:**
- Any edit to the 27.3 registry shapes or a `CONTENT_SCHEMA_VERSION` bump.
- Adding a DB column or Alembic migration (current design needs none — the worker derives its target from `campaign_posts`).

**Never:**
- No pre-publish business-rule validation (option count, duration bounds, per-post blocking) — Story 27.8. Shape-only here.
- No publish/integration steps (27.9/27.10); no rich Approval-Gate preview and no editable thread/poll editors (27.11) — read-only confirmation only.
- Do not touch `run_generation_pipeline` feed/blog generation, the legacy `Campaign` social columns, or `set_post_format`'s one-active-row rule.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Behavior | Error Handling |
|----------|--------------|-------------------|----------------|
| Select Thread for X | PATCH sets `thread`, content reset to `{}` | Job created, PATCH returns `job_id`; worker drafts ordered posts, validates `ThreadContent`, upserts `content`, status `pending` | LLM/validation failure -> job `failed`, content stays `{}` |
| Select Poll for X | PATCH sets `poll`, content reset | Worker drafts question + 2 to 4 options + `duration_minutes`, validates `PollContent`, upserts | Same as above |
| Drafting in progress | Job pending/in_progress | Composer shows typewriter cycling format messages, `aria-live="polite"`, reduced-motion pulse fallback | Job `failed` -> inline plain error, no raw API codes |
| Draft complete | `content` populated | Composer renders read-only draft (thread: posts + per-post counts; poll: question/options/duration) | n/a |
| Re-select same / switch format | unchanged -> no-op; changed -> content reset | No-op raises no job; a real change drafts the new format, stale draft discarded | n/a |

</frozen-after-approval>

## Code Map

Backend:
- `backend/app/integrations/generation_prompts.py` -- voice helpers `_build_voice_injection`, `build_voice_for_surface("x")` (L215), `_build_samples_block`; ADD thread/poll prompt builders.
- `backend/app/integrations/anthropic_client.py` -- mirror `generate_social` (L376): `_call`/`_strip_fences`/json/`_repair_post("x",..)` (L62). ADD `generate_thread`, `generate_poll`.
- `backend/app/integrations/gemini.py` -- `generate_social` (L547). ADD matching `generate_thread`, `generate_poll`.
- `backend/app/schemas/content_schemas.py` -- `validate_content` (L124), `ThreadContent`/`PollContent` (read-only).
- `backend/app/services/generation.py` -- reuse `_llm_with_retry` (L67), `_fail_job` (L595). ADD `run_format_generation(job_id, db)`.
- `backend/app/workers/generate.py` -- mirror `run_generation` (L23). ADD `run_format_generation(job_id)` (own session).
- `backend/app/db/repositories/campaign_posts.py` -- `upsert_campaign_post` (L15), `list_campaign_posts_for_campaign` (L243) (used as-is).
- `backend/app/db/repositories/jobs.py` -- `create_job(job_type=...)` (L12) (used as-is).
- `backend/app/routers/campaigns.py` -- EDIT `set_campaign_post_format` PATCH (L633) and `get_campaign_post_formats` GET (L579); BackgroundTask pattern at `create_campaign` (L167-173).
- `backend/app/schemas/campaign.py` -- `CampaignPostFormatState` (L109): ADD optional `content`, `status`, `job_id`.

Frontend:
- `frontend/components/campaigns/SocialPostEditors.tsx` -- non-feed placeholder branch (L258-264) and `handleSelectFormat` (L109): EDIT.
- `frontend/components/campaigns/TypewriterAnimation.tsx` -- reused as-is (has `aria-live` + reduced-motion).
- `frontend/hooks/useCampaignPostFormats.ts` -- mutation returns `job_id`; query refetched on completion.
- `frontend/hooks/useJobStatus.ts` -- poll the format job (as-is).
- `frontend/lib/types.ts` -- `CampaignPostFormatState` (L21): ADD `content`,`status`,`job_id` + `ThreadContent`/`PollContent`.
- `frontend/lib/api.ts` -- `getPostFormats`/`setPostFormat` (L181-187): return types gain the new fields.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/integrations/generation_prompts.py` -- add thread/poll prompt builders that inject BVP voice (reuse helpers), instruct ordered thread posts each under 280 chars and a poll question + 2 to 4 concise options + a sensible `duration_minutes`, forbidding em-dashes/double-dashes/emoji.
- [x] `backend/app/integrations/anthropic_client.py` -- add `generate_thread`/`generate_poll` returning the registry shapes; parse JSON, strip em-dashes, repair over-limit thread posts via `_repair_post("x",..)`.
- [x] `backend/app/integrations/gemini.py` -- add `generate_thread`/`generate_poll` with identical signatures and return shapes.
- [x] `backend/app/services/generation.py` -- add `run_format_generation(job_id, db)`: load job+campaign+client BVP; for each campaign_posts leg with `post_format in {thread,poll}` and empty content, call the matching `_llm` fn under `_llm_with_retry`, `validate_content`, `upsert_campaign_post(status="pending")`; mark job `complete`; on error `_fail_job`.
- [x] `backend/app/workers/generate.py` -- add `run_format_generation(job_id)` opening its own `AsyncSessionLocal` and calling the service.
- [x] `backend/app/routers/campaigns.py` -- `set_campaign_post_format`: accept `BackgroundTasks`; after `set_post_format`, when the new format is thread/poll and the surviving row's content is empty, `create_job(job_type="format_generation", campaign_id=..)`, commit, schedule `run_format_generation`, return `job_id`. `get_campaign_post_formats`: include each leg's `content` and `status`.
- [x] `backend/app/schemas/campaign.py` -- add optional `content: dict | None`, `status: str | None`, `job_id: uuid.UUID | None` to `CampaignPostFormatState`.
- [x] `frontend/lib/types.ts` -- extend `CampaignPostFormatState` with `content`,`status`,`job_id`; add `ThreadContent`/`PollContent`.
- [x] `frontend/components/campaigns/FormatDraftingIndicator.tsx` (new) -- `{jobId, format}`: poll `useJobStatus`, render `TypewriterAnimation` with thread/poll message arrays + cycling index; `onComplete` -> parent refetch. (`/web-uiux-architect`)
- [x] `frontend/components/campaigns/FormatDraftPreview.tsx` (new) -- `{format, content}`: minimal read-only render (thread: posts + `countChars("x",..)`; poll: question/options/duration). (`/web-uiux-architect`)
- [x] `frontend/components/campaigns/SocialPostEditors.tsx` -- replace the non-feed placeholder with drafting indicator while the job runs, else the read-only draft; capture `job_id` from the `setPostFormat` result and invalidate the post-formats query on completion.
- [x] `backend/app/tests` -- unit-test the I/O matrix: thread/poll shape + `validate_content` round-trip (LLM mocked); `run_format_generation` upserts content and completes the job; an LLM/validation failure fails the job without writing content.

**Acceptance Criteria:**
- Given Thread is selected for X, when drafting completes, then the X leg's `content` is a valid `ThreadContent` (ordered `posts`) in the Client's voice and the composer shows the posts read-only.
- Given Poll is selected for X, when drafting completes, then `content` is a valid `PollContent` (question + 2 to 4 options + `duration_minutes`) in the Client's voice, shown read-only.
- Given drafting is in progress, when the composer shows state, then the typewriter cycles format-appropriate messages, uses `aria-live="polite"`, and falls back to a pulse under `prefers-reduced-motion`.
- Given any generated content or UI string, when inspected, then no em-dashes, double-dashes, emoji, or raw API error codes.

## Design Notes

Auto-trigger: the PATCH route both sets the format and enqueues the draft job, returning `job_id` so the client polls immediately. The worker derives its target from `campaign_posts` (the non-feed leg with empty content) at run time, so rapid format switches converge on the current format and no Job column/migration is needed.

Poll content shape (bounds are 27.8): `{"question": "Which matters most for your launch?", "options": ["Speed", "Polish", "Price"], "duration_minutes": 1440}`

## Verification

**Commands:**
- `cd backend && python -m pytest tests -k "format_generation or content_schema or thread or poll or post_format" -q` -- expected: pass.
- `cd frontend && npx eslint <changed files> && npx tsc --noEmit` -- expected: lint clean; tsc introduces no new errors (6 pre-existing test-file errors remain).

**Manual:**
- X connected, select Thread: typewriter "Drafting your thread...", then ordered read-only posts; repeat for Poll. Toggle OS reduced-motion and confirm the pulse fallback.

## Suggested Review Order

**Generation orchestration (entry point)**

- Core worker: drafts each empty thread/poll leg, validates via the registry, writes with the race guard.
  [`generation.py:606`](../../backend/app/services/generation.py#L606)

- Thin worker entry opening its own session, dispatched as a BackgroundTask.
  [`generate.py:79`](../../backend/app/workers/generate.py#L79)

- PATCH auto-enqueues one draft job (dedup reuses an in-flight one) and returns its job_id.
  [`campaigns.py:727`](../../backend/app/routers/campaigns.py#L727)

**Content generation (voice-shaped LLM output)**

- Thread/poll prompt builders inject brand voice plus format rules.
  [`generation_prompts.py:837`](../../backend/app/integrations/generation_prompts.py#L837)

- Anthropic generate_thread/generate_poll return the registry shapes and repair over-limit posts.
  [`anthropic_client.py:686`](../../backend/app/integrations/anthropic_client.py#L686)

- Gemini provider parity (same signatures, None-text guarded).
  [`gemini.py:870`](../../backend/app/integrations/gemini.py#L870)

**Persistence, status, and the format-switch race guard**

- Guarded update-only write: never inserts, so a mid-draft format switch cannot create a stray row.
  [`campaign_posts.py:81`](../../backend/app/db/repositories/campaign_posts.py#L81)

- Resume query: the most recent in-flight draft job for a campaign.
  [`jobs.py:178`](../../backend/app/db/repositories/jobs.py#L178)

- GET surfaces content/status/job_id so a reloaded composer resumes polling.
  [`campaigns.py:612`](../../backend/app/routers/campaigns.py#L612)

- Response schema gains optional content/status/job_id.
  [`campaign.py:109`](../../backend/app/schemas/campaign.py#L109)

**Frontend composer wiring**

- Three-state X branch: drafting indicator, then read-only preview, then fallback note.
  [`SocialPostEditors.tsx:288`](../../frontend/components/campaigns/SocialPostEditors.tsx#L288)

- Drafting-state derivation from the job id and leg content (with GET-reload fallback).
  [`SocialPostEditors.tsx:152`](../../frontend/components/campaigns/SocialPostEditors.tsx#L152)

- Format-aware typewriter; resolves on completion or on a polling error.
  [`FormatDraftingIndicator.tsx:39`](../../frontend/components/campaigns/FormatDraftingIndicator.tsx#L39)

- Read-only thread/poll render with per-post counts and a duration guard.
  [`FormatDraftPreview.tsx:41`](../../frontend/components/campaigns/FormatDraftPreview.tsx#L41)

- Thread/poll content types and the new CampaignPostFormatState fields.
  [`types.ts:25`](../../frontend/lib/types.ts#L25)

**Tests (supporting)**

- Generation, provider parity, and the race-guard supersede case.
  [`test_format_generation.py:1`](../../backend/tests/test_format_generation.py#L1)

- PATCH enqueue/dedup and GET resume coverage.
  [`test_post_format_selection.py:1`](../../backend/tests/services/test_post_format_selection.py#L1)

- Composer branch selection plus the two component unit tests.
  [`SocialPostEditors.test.tsx:1`](../../frontend/__tests__/components/SocialPostEditors.test.tsx#L1)
