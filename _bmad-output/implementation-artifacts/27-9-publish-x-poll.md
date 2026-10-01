---
title: 'Publish X Poll'
type: 'feature'
created: '2026-10-01'
status: 'done'
review_loop_iteration: 0
baseline_commit: '8a8eb1ed889ddc548edacf4bc5f2efe5572ab3d4'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-3-per-format-content-schema-registry-and-typed-dispatch-and-step-contract.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-5-resumable-multi-step-publish-orchestration.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A user can select Poll for X, have it drafted (27.7) and validated (27.8), and reach the Approval Gate, but there is no publish path for a poll. The resumable engine (27.5) and the typed step registry (27.3) are both dormant: only `(x, feed)` is registered and `run_resumable_publish` is called from tests only. So an approved X Poll cannot actually be published.

**Approach:** Add the thin `(x, poll)` integration step (one X v2 API call posting the question, options, and duration) and wire the live `x` dispatch branch to route an active poll leg through `run_resumable_publish`, which captures the tweet id and permalink on `campaign_posts` and stamps it `published`. On X rejection the leg is set `failed` with the reason recorded, and the branch returns a failure string so the worker's single `derive_campaign_status` authority sets the Campaign status. No PublishedPost mirror for poll (campaign_posts only, by the 27.2 drift design).

## Boundaries & Constraints

**Always:**
- The `(x, poll)` step is thin: exactly one X API call, returns a `PublishStepResult`, writes nothing to `campaign_posts`. Register it under the canonical key `(Platform.x.value, PostFormat.poll)` in `publish_dispatch.py`.
- Reuse `run_resumable_publish` (27.5) for the publish and `content_schemas.PollContent` shape. The step receives `access_token` from the creds already decrypted + refreshed (`_refresh_x_token_if_needed`) inside the live `x` branch; never add a second `decrypt_credential` call site.
- Capture on `campaign_posts` only. Permalink is `https://x.com/{handle}/status/{tweet_id}` built from `creds["handle"]`; the engine already fetches it via a fault-isolated `permalink_resolver`, so a permalink failure must never block the `published` stamp.
- The poll detection runs at the TOP of the `x` branch, before the legacy `if not campaign.x_post` feed logic, and `continue`s after handling, so a poll never also posts a feed tweet.
- On X rejection: set the leg `status=failed` and record the reason under `meta.publish_failure` (`{reason, failed_at}`) via `jsonb_set` so `publish_progress` and other meta keys survive; the reason string carries no token or credential.
- Copy discipline: no em-dashes, no double-dashes, no emoji, no exclamation markers in any string or log.

**Ask First:**
- Enforcing any X poll business rule beyond what 27.8 already gates (per-option 25-char length, X's own duration range). Current design lets X reject them and records a `failed` leg; do not add a new validation layer.
- Adding any DB column or Alembic migration (design needs none).

**Never:**
- Do NOT write `PublishedPost` for a poll (confirmed by the 27.2 drift metric's feed-only scope); do NOT modify `derive_campaign_status`, `run_resumable_publish` internals, the 27.3 registry/engine contract, or feed publishing behavior.
- Do NOT implement X Thread (27.10), partial-failure retry affordances / `partially_published` badges, or the Approval-Gate poll preview (27.11).
- No frontend change in this story and no new pre-publish validation (27.8 owns it). No platform-native scheduling.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Publish active X poll | `(c, x, poll)` leg `pending` with valid content; X connected | `x_poll_step` posts question + options + duration in one call; engine stamps leg `published`, `platform_post_id`=tweet id, `permalink` set; `results["x"]="success"`; worker derives `published` | N/A |
| X rejects the poll | `create_poll_tweet` raises `PlatformError` | Engine re-raises leaving the leg `pending`; branch sets leg `failed`, records `meta.publish_failure`; `results["x"]=<plain error>`; worker derives `failed` via `derive_campaign_status` | failure recorded, nothing double-posted |
| Retry a failed poll | leg `failed`, no `publish_progress` step record | Retry re-runs the step once (idempotent engine); on success stamps `published` | resumes from first absent step; no double-post |
| Re-publish an already published poll | leg `published`; `publish_progress` has the `x_poll` record | Engine full-resume: step skipped, ref reused, re-stamps `published` | no new tweet |
| X feed (no poll leg) | active X format is feed / no poll leg | Existing `campaign.x_post` feed path runs unchanged | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/integrations/twitter.py` -- ADD `create_poll_tweet(access_token, text, options, duration_minutes) -> str`. Mirror `create_tweet` (L57): POST `https://api.twitter.com/2/tweets` with `{"text": text, "poll": {"options": options, "duration_minutes": duration_minutes}}`; same 429/401/non-201 `PlatformError` handling; return `data.id`. Reuse `get_user_handle` (L149) only as a permalink fallback.
- `backend/app/services/publish_dispatch.py` -- ADD `x_poll_step` decorated `@register_step(Platform.x.value, PostFormat.poll)` (mirror `x_feed_step` L92): call `twitter_integration.create_poll_tweet(...)`, return `PublishStepResult(ref=tweet_id)`. No state, no campaign_posts write.
- `backend/app/services/publishing.py` -- ADD `_publish_x_poll(db, campaign, creds, poll_leg) -> str` that builds the `step_calls=[{"name":"x_poll","kwargs":{access_token, question, options, duration_minutes}}]` and the `permalink_resolver` closure, calls `run_resumable_publish` (L259), returns `"success"` or, on `PlatformError`/`Exception`, calls `set_publish_failure` and returns a plain error string. WIRE it into the `x` branch of `dispatch_publish` (L1149) and `dispatch_publish_for_platform` (L954): at branch top, `poll_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.poll.value)`; if non-None, refresh creds, call `_publish_x_poll`, set `results["x"]`/return, `continue`. Read-only refs, DO NOT modify: `derive_campaign_status` (L74), `run_resumable_publish`, `_refresh_x_token_if_needed` (L113).
- `backend/app/db/repositories/campaign_posts.py` -- ADD `set_publish_failure(session, *, campaign_id, platform, post_format, reason, commit=True)`. Mirror `set_publish_progress` (L239): `sa.update` setting `status=CampaignPostStatus.failed.value` and `meta=jsonb_set(coalesce(meta,'{}'::jsonb), '{publish_failure}', cast(json.dumps({reason, failed_at}), JSONB))`, bump `updated_at`. Reuse `get_campaign_post` (L130).
- `backend/app/db/repositories/models.py` -- READ-ONLY. `PostFormat.poll` (L52), `Platform.x` (L25), `CampaignPostStatus.failed` (L63), `CampaignPost.content/meta/status/platform_post_id/permalink` (L328).
- `backend/app/schemas/content_schemas.py` -- READ-ONLY. `PollContent` (L82) is validated inside `run_resumable_publish` before the pending write.
- `backend/app/workers/publish.py` -- READ-ONLY. `run_publish` (L114) already calls `derive_campaign_status(results)` and `update_campaign_status` (L123); the poll result string flows through unchanged.
- `backend/tests/integrations/test_twitter.py`, `backend/tests/services/test_publish_dispatch.py`, `backend/tests/services/test_publishing.py`, `backend/tests/services/test_campaign_post_dual_write.py` -- test targets (see Tasks).

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/integrations/twitter.py` -- add `create_poll_tweet` (single `/2/tweets` call with a `poll` object; reuse `create_tweet`'s status handling and `data.id` extraction) -- the one X API call for a poll.
- [x] `backend/app/services/publish_dispatch.py` -- register `x_poll_step` under `(Platform.x.value, PostFormat.poll)` wrapping `create_poll_tweet` and lifting the tweet id into `PublishStepResult` -- proves the registry pair and is resolved by the engine.
- [x] `backend/app/db/repositories/campaign_posts.py` -- add `set_publish_failure` (`jsonb_set` on `meta.publish_failure` + `status=failed`, `commit` param mirroring `set_publish_progress`) -- records a failed leg without clobbering `publish_progress` or content.
- [x] `backend/app/services/publishing.py` -- add `_publish_x_poll` and wire the poll detection into both `dispatch_publish` and `dispatch_publish_for_platform` `x` branches (poll check first, then `continue`) -- routes an active poll leg through the resumable engine and maps success/failure into the per-platform results.
- [x] `backend/tests/integrations/test_twitter.py` -- assert `create_poll_tweet` sends the `poll` object and returns the id; 429/401/non-201 raise `PlatformError` (httpx mocked).
- [x] `backend/tests/services/test_publish_dispatch.py` -- assert `resolve_step("x", PostFormat.poll)` returns the step and it returns a `PublishStepResult` from a mocked `create_poll_tweet`.
- [x] `backend/tests/services/test_publishing.py` -- cover the I/O matrix for the dispatch poll branch (mock the engine / X call): poll leg routes to the engine and yields `results["x"]="success"`; X rejection sets the leg `failed` and returns an error string; a feed campaign with no poll leg is unaffected; a poll never falls into the `x_post` feed path.
- [x] `backend/tests/services/test_campaign_post_dual_write.py` -- compiled-SQL test that `set_publish_failure` emits `jsonb_set` over `coalesce(meta,'{}')` for `{publish_failure}` and sets `status='failed'` without whole-`meta` clobber.

**Acceptance Criteria:**
- Given an approved Campaign with Poll selected for X and valid poll content, when it is published, then a single `(x, poll)` step posts the question, options, and configured duration and returns a typed `PublishStepResult`, and the `campaign_posts` X leg is `published` with `platform_post_id`=tweet id and `permalink` set.
- Given the X API rejects the poll, when the failure returns, then the X `campaign_posts` leg is `status=failed` with the reason recorded (no token or credential), nothing is double-posted, and the Campaign status is derived through the existing `derive_campaign_status` authority.
- Given feed publishing, when this story ships, then `campaign.x_post` feed posting, `derive_campaign_status`, and the resumable engine internals are unchanged and no `PublishedPost` row is written for a poll.

## Design Notes

- Wiring choice: the poll path lives inside the existing `x` dispatch branch (not a new worker) so the worker's single `derive_campaign_status` + `update_campaign_status` persistence stays the one status authority. The branch only translates the engine outcome into the per-platform result string the worker already consumes.
- One-active-row (27.6) means a non-None `(c, x, poll)` leg is proof poll is the active X format, so a single `get_campaign_post` lookup is a sufficient and precise router; no format-enum plumbing needed.
- Idempotency comes for free from 27.5: `publish_progress` records the `x_poll` step, so retry/re-publish skip the API call and reuse the ref. This is why the failure path only needs to stamp `failed` and not unwind anything.
- Poll content shape (27.7): `{"question": "Which matters most for your launch?", "options": ["Speed", "Polish", "Price"], "duration_minutes": 1440}`. X maps `question -> text`, `options -> poll.options`, `duration_minutes -> poll.duration_minutes`.
- No frontend work in this story. If any UI surface turns out to need a change during implementation, route it through the `/web-uiux-architect` skill (standing user instruction); none is expected (poll preview and retry UX are 27.11).

## Verification

**Commands:**
- `cd backend && python -m pytest tests/integrations/test_twitter.py tests/services/test_publish_dispatch.py tests/services/test_publishing.py tests/services/test_campaign_post_dual_write.py -q` -- expected: new and amended tests pass.
- `cd backend && python -m pytest tests/ -q` -- expected: no regression (feed publishing, workers, `derive_campaign_status`, engine untouched).
- `cd backend && python -c "from app.services.publish_dispatch import resolve_step; from app.db.repositories.models import PostFormat, Platform; print(resolve_step(Platform.x.value, PostFormat.poll))"` -- expected: resolves the registered poll step with no circular import.

## Suggested Review Order

**The publish path (entry point)**

- Core helper: builds the one poll step-call from leg content plus a fault-isolated permalink, runs the engine, maps failure to a failed leg.
  [`publishing.py:412`](../../backend/app/services/publishing.py#L412)

- Live wiring: poll detected at the top of the x branch, routed and continued so a poll never also posts a feed tweet.
  [`publishing.py:1254`](../../backend/app/services/publishing.py#L1254)

- Retry entry point mirrors the same top-of-branch routing.
  [`publishing.py:1050`](../../backend/app/services/publishing.py#L1050)

**The thin step and the X call**

- Registered (x, poll) step: wraps the API call into a typed PublishStepResult, holds no state.
  [`publish_dispatch.py:104`](../../backend/app/services/publish_dispatch.py#L104)

- The single X v2 API call: POST /2/tweets with a poll object; X owns option and duration rejection.
  [`twitter.py:80`](../../backend/app/integrations/twitter.py#L80)

**Failure capture**

- Records status=failed plus meta.publish_failure via jsonb_set without clobbering publish_progress.
  [`campaign_posts.py:292`](../../backend/app/db/repositories/campaign_posts.py#L292)

**Tests**

- Dispatch routing: poll to engine, no feed tweet, and the question-to-text mapping guard.
  [`test_publishing.py:1403`](../../backend/tests/services/test_publishing.py#L1403)

- X poll request body plus rate-limit/unauthorized/non-201 rejection handling.
  [`test_twitter.py:116`](../../backend/tests/integrations/test_twitter.py#L116)

- Compiled-SQL guard that set_publish_failure uses jsonb_set over coalesce(meta).
  [`test_campaign_post_dual_write.py:136`](../../backend/tests/services/test_campaign_post_dual_write.py#L136)
