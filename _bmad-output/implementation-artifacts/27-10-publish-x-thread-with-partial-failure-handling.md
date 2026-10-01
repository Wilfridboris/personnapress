---
title: 'Publish X Thread with partial-failure handling'
type: 'feature'
created: '2026-10-01'
status: 'done'
review_loop_iteration: 0
baseline_commit: '079fb9e9b9e6664f0fe76cfced7eb47197022825'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-3-per-format-content-schema-registry-and-typed-dispatch-and-step-contract.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-5-resumable-multi-step-publish-orchestration.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-9-publish-x-poll.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A user can select Thread for X, have it drafted (27.7) and validated (27.8), and reach the Approval Gate, but there is no publish path for a thread. Only `(x, feed)` and `(x, poll)` are registered; an approved X Thread cannot publish, and a thread that fails partway (or a multi-platform campaign where one platform fails) has no recovery UI.

**Approach:** Add the thin `(x, thread)` step (one X v2 reply-chained tweet per post) and a `_publish_x_thread` helper that drives `run_resumable_publish` with one step per post. The engine already tracks each completed step's ref, so each post after the root replies to the previous one, and a mid-thread failure leaves the posted tweets recorded in `publish_progress` so a retry resumes from the first unposted tweet with no duplicates. Wire thread detection into both X dispatch branches (mirroring the poll leg). On the frontend, recognize the already-derived `partially_published` status so the existing per-platform `RetryPanel` (with attempt count) appears for partial publishes, not only full failures.

## Boundaries & Constraints

**Always:**
- The `(x, thread)` step is thin: exactly one `create_tweet` call per post, returns a `PublishStepResult`, writes nothing to `campaign_posts`. Register under the canonical key `(Platform.x.value, PostFormat.thread)`.
- Reply chaining is the engine's job, not the step's: each thread `step_call` carries `chain_from_prior: True`; `run_resumable_publish` passes the prior completed step's ref as `in_reply_to_tweet_id` (None for the root post). This is the ONE sanctioned, additive engine change. Feed and poll `step_calls` omit the flag, so their behavior is byte-for-byte unchanged.
- A thread's canonical `platform_post_id` and permalink are the ROOT (first) tweet. Add an optional `primary_ref_index: int = -1` to `run_resumable_publish`; thread passes `0`. Default `-1` preserves the current terminal-ref behavior for feed/poll exactly.
- Resume and idempotency come from `publish_progress`: retry resumes at the first post absent from progress; an already-posted tweet is never re-sent. On a full resume the original `published_at` is preserved.
- Thread detection runs at the TOP of the `x` branch, directly after the poll check, in BOTH `dispatch_publish` and `dispatch_publish_for_platform`, and `continue`s / returns so a thread never also posts a feed tweet.
- On any mid-thread or publish failure: set the X leg `status=failed` via `set_publish_failure` (reason carries no token or credential), preserving `publish_progress`, and return a plain error string so the single `derive_campaign_status` authority sets the Campaign status. `creds` are already decrypted and refreshed by the caller (`_refresh_x_token_if_needed`); never add a second decrypt or refresh call.
- Frontend: add `partially_published` as a TEXT-labelled status (never color alone); render the existing `RetryPanel` for `partially_published` as well as `failed`, and sync it into `displayStatus`. Reuse the existing per-platform retry and "Attempt N of 3" UI unchanged. Paper Style: `rounded-none`, lucide-react icons only, and no em-dashes, double-dashes, emoji, or exclamation markers in any string or log.

**Ask First:**
- Adding any DB column or Alembic migration. The design needs none: `CampaignPostStatus.failed`, the `partially_published` Campaign status, and `Job.attempt_count` all already exist.
- Enforcing any X thread business rule (max posts, per-post length) beyond what 27.8 already gates. Current design lets X reject and records a `failed` leg.
- Changing how `Job.attempt_count` is incremented. The attempt-count display is shared with the existing feed-failure retry path; its increment semantics are pre-existing and out of this story's scope.

**Never:**
- Do NOT modify `derive_campaign_status`, the 27.3 registry/step-contract shape, or feed/poll publishing behavior. Do NOT write a `PublishedPost` row for a thread (campaign_posts only, by the 27.2 drift-metric design).
- Do NOT implement the 27.11 thread/poll Approval-Gate PREVIEW, a Thread editor, or any new pre-publish validation (27.8 owns it).
- No platform-native scheduling (APScheduler only). No new `decrypt_credential` call site.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Publish full thread | `(c, x, thread)` leg `pending`, valid `ThreadContent` with N posts; X connected | N steps `x_thread_0..N-1` run in order; post 0 is a root tweet, each later post replies to the prior tweet id; each success appends a `publish_progress` record; leg stamped `published`, `platform_post_id`/permalink = ROOT tweet; `results["x"]="success"`; worker derives `published` | N/A |
| Mid-thread post fails | Post k of N raises `PlatformError` | Engine re-raises; posts `0..k-1` stay recorded in `publish_progress`; leg set `failed` with `meta.publish_failure` reason; nothing double-posted; `results["x"]=<plain error>` | failure recorded, no duplicate tweets |
| Retry failed / partial thread | X leg `failed`, `publish_progress` has posts `0..k-1` | Engine skips recorded posts, reuses their refs, chains post k from post `k-1`'s ref, finishes remaining posts, stamps `published` | resumes at first absent step; no double-post |
| Multi-platform partial publish | X thread succeeds + LinkedIn fails (or X thread fails + LinkedIn succeeds) | `derive_campaign_status` returns `partially_published`; Approval Gate shows the `partially_published` text badge and the per-platform `RetryPanel` with attempt count | failed platform retryable from the gate |
| Re-publish an already-published thread | leg `published`; `publish_progress` has all N records | Full resume: every step skipped, refs reused, leg re-stamped `published`, original `published_at` kept | no new tweets |
| Feed / poll campaign (no thread leg) | active X format is feed or poll / no thread leg | Poll check or existing `campaign.x_post` feed path runs unchanged | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/integrations/twitter.py` -- ADD optional `in_reply_to_tweet_id: str | None = None` to `create_tweet` (L57): when truthy, add `"reply": {"in_reply_to_tweet_id": in_reply_to_tweet_id}` to the POST body; keep all 429/401/non-201 `PlatformError` handling and `data.id` extraction. Optional kwarg keeps the positional feed and `create_tweet_with_media` (L165) callers working. Reuse `get_user_handle` (L189) as the permalink fallback.
- `backend/app/services/publish_dispatch.py` -- ADD `x_thread_step(access_token, text, in_reply_to_tweet_id=None) -> PublishStepResult` decorated `@register_step(Platform.x.value, PostFormat.thread)` (mirror `x_poll_step` L104): one `create_tweet(..., in_reply_to_tweet_id=...)` call, lift the tweet id into `PublishStepResult`. No state, no campaign_posts write. `PublishStepResult` (L20), `register_step`/`resolve_step` (L61/L79) are read-only.
- `backend/app/services/publishing.py` --
  - `run_resumable_publish` (L260): the ONE additive engine change. In the step loop (L357-376), before `await step(**kwargs)`, copy kwargs and, when `step_call.get("chain_from_prior")`, set `kwargs["in_reply_to_tweet_id"] = terminal_ref` (None before the first live step). After the loop, select `primary_ref = progress[primary_ref_index]["ref"]` (new param, default `-1`; fall back to `terminal_ref` if `progress` empty) and use it for both the `permalink_resolver` input and the `platform_post_id` stamp (L384-408). Unique-name validation (L315-317) still holds (`x_thread_0`, `x_thread_1`, ... are distinct).
  - ADD `_publish_x_thread(db, campaign, creds, thread_leg) -> str` (mirror `_publish_x_poll` L412): build one `step_call` per `ThreadContent` post (`name=f"x_thread_{i}"`, `kwargs={access_token, text}`, `chain_from_prior=True`), the same fault-isolated `_permalink_resolver` closure, call `run_resumable_publish(..., post_format=PostFormat.thread, primary_ref_index=0)`, return `"success"` or, on `PlatformError`/`Exception`, call `set_publish_failure` and return a plain error string.
  - WIRE thread detection into the `x` branch of `dispatch_publish` (L1248-1258) and `dispatch_publish_for_platform` (L1045-1053): directly after the poll check, `thread_leg = await get_campaign_post(db, campaign_id, "x", PostFormat.thread.value)`; if non-None, refresh creds, call `_publish_x_thread`, set `results["x"]` / return, then `continue`. Read-only: `derive_campaign_status` (L75), `_refresh_x_token_if_needed` (L114).
- `backend/app/db/repositories/campaign_posts.py` -- READ-ONLY reuse: `set_publish_failure` (L292), `set_publish_progress` (L239), `get_campaign_post` (L130), `upsert_campaign_post`.
- `backend/app/schemas/content_schemas.py` -- READ-ONLY. `ThreadContent`/`ThreadPost` (L52-79) already validate inside `run_resumable_publish`.
- `backend/app/db/repositories/models.py` -- READ-ONLY. `PostFormat.thread`, `Platform.x`, `CampaignPostStatus.failed`.
- `backend/app/workers/publish.py` (L114) + `backend/app/workers/publish_retry.py` (L17) -- READ-ONLY. Already call `derive_campaign_status` + `update_campaign_status`; the thread result string and `partially_published` derivation flow through unchanged. Retry route already calls `dispatch_publish_for_platform`.
- `frontend/lib/types.ts` -- ADD `"partially_published"` to the `CampaignStatus` union (~L8).
- `frontend/components/ui/StatusBadge.tsx` -- ADD a `partially_published` entry to `STATUS_CONFIG` (L11-36): label `"PARTIALLY PUBLISHED"`, Paper Style amber classes; text label is the primary signal.
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- extend the `displayStatus` sync effect (L80-84) to include `partially_published`, and the `RetryPanel` render guard (L239) to `displayStatus === "failed" || displayStatus === "partially_published"`.
- `frontend/components/publishing/RetryPanel.tsx` -- make the header copy (L92-94, currently "Publishing failed") reflect a partial publish when some platforms succeeded; keep per-platform rows, "Attempt N of 3" (L118), and retry buttons unchanged.
- Tests: `backend/tests/integrations/test_twitter.py`, `backend/tests/services/test_publish_dispatch.py`, `backend/tests/services/test_publishing.py` (poll anchors ~L1403-1524 to mirror), `backend/tests/services/test_campaign_post_dual_write.py`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/integrations/twitter.py` -- add optional `in_reply_to_tweet_id` to `create_tweet`, emitting the X v2 `reply` object only when present -- the one API change enabling thread chaining without touching feed callers.
- [x] `backend/app/services/publish_dispatch.py` -- register `x_thread_step` under `(Platform.x.value, PostFormat.thread)` wrapping `create_tweet` with the optional reply id -- proves the registry pair and is resolved once per leg by the engine.
- [x] `backend/app/services/publishing.py` -- add `chain_from_prior` prior-ref injection and the `primary_ref_index` root-ref selection to `run_resumable_publish`; add `_publish_x_thread`; wire thread detection into both `x` dispatch branches (thread check after the poll check, then `continue`/return) -- routes an active thread leg through the resumable engine with reply chaining and maps success/failure to the per-platform result.
- [x] `frontend/lib/types.ts` + `frontend/components/ui/StatusBadge.tsx` + `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` (local `STATUS_CONFIG`) -- add `partially_published` to the status union and BOTH badge configs (text label, Paper Style, no color-alone) -- the frontend names the already-derived partial status in both badge surfaces.
- [x] `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` + `frontend/components/publishing/RetryPanel.tsx` -- render the existing `RetryPanel` for `partially_published` as well as `failed`, sync it into `displayStatus`, and adjust the panel header for the partial case -- a partially-published campaign shows the per-platform retry affordance with attempt count.
- [x] `backend/tests/integrations/test_twitter.py` -- assert `create_tweet` adds the `reply` object only when `in_reply_to_tweet_id` is given and omits it otherwise; 429/401/non-201 still raise `PlatformError` (httpx mocked).
- [x] `backend/tests/services/test_publish_dispatch.py` -- assert `resolve_step("x", PostFormat.thread)` returns the step and it returns a `PublishStepResult` from a mocked `create_tweet`.
- [x] `backend/tests/services/test_publishing.py` + `backend/tests/services/test_resumable_publish.py` -- cover: full multi-step thread publishes in order with each post replying to the prior ref and the ROOT tweet stamped as `platform_post_id`; a mid-thread failure retains `publish_progress`, sets the leg `failed`, and returns an error string; a retry resumes from the first absent post and re-chains with no duplicate call for recorded posts; the dispatch `x` branch routes an active thread leg to the engine and never posts a feed tweet; a feed/poll campaign with no thread leg is unaffected.
- [x] `frontend/__tests__/components/publishing/RetryPanel.test.tsx` + `frontend/__tests__/app/campaigns/ApprovalGateClient.test.tsx` -- assert the partial-vs-failed header and that a `partially_published` campaign renders the `PARTIALLY PUBLISHED` badge plus the per-platform retry affordance with attempt count (matrix row 4).

**Acceptance Criteria:**
- Given an approved Campaign with Thread selected for X and valid thread content, when it is published, then the posts publish in order each replying to the previous via the chaining flow, each successful post appends a `publish_progress` record, and the X `campaign_posts` leg is `published` with `platform_post_id`/permalink set to the ROOT tweet.
- Given a mid-thread post fails, when the failure occurs, then the already-published posts are retained in `publish_progress`, the X leg is `status=failed` with the reason recorded (no token or credential), nothing is double-posted, and a retry resumes from the first unpublished post via the existing per-platform retry route.
- Given a thread campaign that published on some but not all of its platforms, when campaign status is derived, then it resolves to `partially_published` through the existing `derive_campaign_status` authority, and the Approval Gate shows the `partially_published` text badge plus the per-platform retry affordance with attempt count, status conveyed by text and not color alone.
- Given feed and poll publishing, when this story ships, then `(x, feed)`/`(x, poll)` behavior, `derive_campaign_status`, and no-thread-leg campaigns are unchanged, and no `PublishedPost` row is written for a thread.

## Design Notes

- Why the engine already supports chaining with a tiny change: `run_resumable_publish` sets `terminal_ref` to each completed step's ref (both for freshly-run and resumed steps). Injecting that into the next chained step's kwargs gives correct reply targets on first run AND on resume (after skipping recorded posts, `terminal_ref` is the last posted tweet). The step stays thin; the orchestrator owns the chain.
- Root vs terminal ref: X shows the whole thread from the first tweet, so the root is the shareable permalink and the id analytics should track. `primary_ref_index=0` selects it; the `-1` default leaves single-step poll/feed on their terminal ref unchanged.
- Thread content shape (27.7): `{"posts": [{"text": "..."}, {"text": "..."}]}`. Built into `step_calls` as `[{"name":"x_thread_0","kwargs":{access_token, text},"chain_from_prior":True}, {"name":"x_thread_1", ...}]`.
- Single-platform X threads that fail mid-way derive to `failed` (not `partially_published`) and already surface the existing failed-state `RetryPanel`; the `partially_published` work only adds the cross-platform partial case. The per-platform rows and "Attempt N of 3" UI already exist and are reused as-is.
- The frontend change is intentionally small (a status-union value, one `STATUS_CONFIG` badge entry mirroring the existing five, and two render-guard extensions) and reuses the existing `RetryPanel` with no new visual design. For any styling or visual-polish decision that does arise, route it through the `/web-uiux-architect` skill (standing user instruction) so Paper Style, WCAG, and text-not-color-alone are upheld.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/integrations/test_twitter.py tests/services/test_publish_dispatch.py tests/services/test_publishing.py tests/services/test_campaign_post_dual_write.py -q` -- expected: new and amended tests pass.
- `cd backend && python -m pytest tests/ -q` -- expected: no regression (feed/poll publishing, workers, `derive_campaign_status`, engine resume untouched for the default path).
- `cd backend && python -c "from app.services.publish_dispatch import resolve_step; from app.db.repositories.models import PostFormat, Platform; print(resolve_step(Platform.x.value, PostFormat.thread))"` -- expected: resolves the registered thread step with no circular import.
- `cd frontend && npx tsc --noEmit` -- expected: the `partially_published` status type-checks across the union, badge, and gate.

**Manual checks:**
- With a two-platform campaign (X Thread + one other) where one platform is forced to fail, the Approval Gate shows the `PARTIALLY PUBLISHED` badge and a per-platform Retry button; retrying the failed platform clears it.

## Suggested Review Order

**The thread publish path (entry point)**

- Core helper: builds one chained step per post from the thread leg, runs the engine, maps success/failure to the per-platform result.
  [`publishing.py:529`](../../backend/app/services/publishing.py#L529)

- The one additive engine change: injects the prior completed tweet id into each chained step (reply target; None for the root).
  [`publishing.py:376`](../../backend/app/services/publishing.py#L376)

- Root-ref selection: a thread stamps the ROOT (first) tweet as `platform_post_id`/permalink via `primary_ref_index`, with an out-of-range guard.
  [`publishing.py:405`](../../backend/app/services/publishing.py#L405)

- Live wiring: thread detected at the top of the x branch (after poll), routed and continued so a thread never also posts a feed tweet.
  [`publishing.py:1389`](../../backend/app/services/publishing.py#L1389)

- Retry entry point mirrors the same top-of-branch routing for a single-platform retry.
  [`publishing.py:1177`](../../backend/app/services/publishing.py#L1177)

**The thin step and the X call**

- Registered `(x, thread)` step: wraps one `create_tweet` with the optional reply id into a typed `PublishStepResult`, holds no state.
  [`publish_dispatch.py:125`](../../backend/app/services/publish_dispatch.py#L125)

- The X v2 call gains an optional reply object, emitted only when a reply target is present (feed/media callers unchanged).
  [`twitter.py:60`](../../backend/app/integrations/twitter.py#L60)

**Frontend partial-publish surfacing**

- Gate renders the existing `RetryPanel` for `partially_published` as well as `failed`, and syncs the terminal status.
  [`ApprovalGateClient.tsx:244`](../../frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx#L244)

- The gate's local badge config gains `partially_published` (text label, no color-alone) — the defect the row-4 test caught.
  [`ApprovalGateClient.tsx:27`](../../frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx#L27)

- Retry panel header reflects a partial publish when some platforms succeeded and others did not.
  [`RetryPanel.tsx:66`](../../frontend/components/publishing/RetryPanel.tsx#L66)

- Status union and badge additions (compiler-enforced).
  [`types.ts:12`](../../frontend/lib/types.ts#L12)

**Tests**

- Engine-level thread chaining, ROOT stamp, retry re-chain, and mid-post failure.
  [`test_resumable_publish.py:556`](../../backend/tests/services/test_resumable_publish.py#L556)

- Dispatch routing: thread to engine, failure to failed-leg, and feed unaffected with no thread leg.
  [`test_publishing.py:1553`](../../backend/tests/services/test_publishing.py#L1553)

- Row 4 frontend: `PARTIALLY PUBLISHED` badge plus per-platform retry affordance with attempt count.
  [`ApprovalGateClient.test.tsx`](../../frontend/__tests__/app/campaigns/ApprovalGateClient.test.tsx)
