---
title: 'Story 29.8: Publish X Video'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '713e741fd04fc67b5dc06e4c4765f51d5ac5bb31'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      The stale-upload rule uses the fixed 23 hour window, not the expires_after_secs X returns.
    evidence: |-
      The engine records only refs; X documents 86400 s; a shorter live value is a live check.
    severity: low
  - summary: >-
      A failed dead-upload discard is only logged, so the next run may resume on the dead media id.
    evidence: |-
      Same best-effort pattern as the Facebook and Instagram dead-session drops.
    severity: low
  - summary: >-
      Each APPEND opens its own HTTP client (one TLS handshake per 4 MiB segment).
    evidence: |-
      Thin single-call integration functions are the project rule; a shared client is a performance change.
    severity: low
  - summary: >-
      A 429 on initialize, append or finalize fails the leg instead of rescheduling from x-rate-limit-reset.
    evidence: |-
      The 29.3 engine has no rate-limit continuation kind; the checkpoint keeps the retry cheap.
    severity: low
  - summary: >-
      Without a stored handle and with a failed lookup, the fingerprint account is empty for that run.
    evidence: |-
      The connect flow always stores the handle; only legacy rows lack it.
    severity: low
  - summary: >-
      The X branch makes one more leg lookup per publish.
    evidence: |-
      Same stray-safe pattern as 28.4; resolving the active leg once is a dispatcher refactor.
    severity: low
---

<intent-contract>

## Intent

**Problem:** X offers Feed, Poll, Thread and Multi-image only. Users cannot publish a native X video, and no format has yet exercised the 29.3 PUSH helper (chunks pushed by the worker) end to end.

**Approach:** Make `(x, video)` selectable and publishable on the 29.3 PUSH recipe: thin single-call X v2 functions (initialize, append one segment, finalize, STATUS), one registered `(x, video)` step dispatching on `action` (`init`, `upload` with `chunked_upload` calling `push_upload` on the INDEX protocol, `finalize`, `status` with `processing_wait`, `post` with `non_idempotent`), fingerprinted step names, a 23 hour stale-upload rebuild, a publisher in the 29.4 shape, routing first in the X branch of both dispatcher chains, the pair in `SINGLE_VIDEO_PAIRS` and the frontend equivalents, the post text seeded from `x_post`, the X character limit, video fit at approval and in the gate, and `LegVideoPicker` in the X section labelled "Post text".

## Boundaries & Constraints

**Always:** one platform call per step action (upload sends one segment per `send_chunk`); the worker holds at most one segment; the post is the single `non_idempotent`, terminal step; a STATUS check only when finalize returned `processing_info` that is not yet `succeeded`; `check_after_secs` passed as `retry_after_seconds`; segment size from a named constant at or below X's 5 MB guidance; token in the Authorization header only, never in a URL, step name, meta key or log; capture to `campaign_posts` only; video fit checked only at approval and in the publish and schedule gate (AD-9); plain copy without em-dash, double-dash, emoji, exclamation marks.

**Block If:** a new OAuth scope would be needed (it is not: `media.write` is already requested).

**Never:** no migration, no full video preview (29.11), no live API calls, no change to the 28.4 image upload behaviour.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | one ready MP4, finalize without `processing_info` | init, segments 0..n, finalize, no STATUS, one post; leg `published` with tweet id and `x.com/{handle}/status/{id}` | none |
| Processing | finalize `pending` | STATUS polled at the X cadence; `check_after_secs` wins; continuation with X percent | engine resumes later |
| Interrupted upload | append fails at segment k | leg failed plainly, checkpoint at k | retry resumes at k with the same media id, segments before k never re-sent |
| Upload budget | upload past 240 s | continuation `uploading` | next run continues |
| Processing failed | STATUS `failed` | plain message with X's reason when given; upload dropped | retry uploads again |
| Timeout | STATUS pending past 30 min | plain timeout message | retry starts again |
| Definite post refusal | 4xx on post | plain message, attempt marker cleared | retry posts once, no re-upload |
| Unknown post outcome | 5xx or timeout on post | `outcome_unknown` | never posted again without "Post again anyway" |
| Missing scope | 403 on a media call | "Reconnect X ..." message | user reconnects |
| Expired media | 23 hours old, STATUS 404, or post 400 naming the media | upload rebuilt (new media id, checkpoint from zero) | plain message |
| Misfit video | 21 minutes, HEVC | gate and review state show "X videos ..." messages | publish blocked |

</intent-contract>

## Code Map

- `backend/app/integrations/twitter.py` -- `initialize_video_upload`, `append_video_segment`, `finalize_video_upload`, `get_video_upload_status`, `XMediaScopeError`, `X_MEDIA_SCOPE_MESSAGE`, `_x_error_detail`; `upload_media` untouched.
- `backend/app/services/video_constraints.py` -- `X_VIDEO_SEGMENT_BYTES` (4 MiB), `X_VIDEO_MEDIA_TYPES` (mp4, mov), ingest note.
- `backend/app/services/publish_dispatch.py` -- `x_video_step`, `classify_x_video_processing`, `x_video_status`, `XVideoProcessingError`, `X_VIDEO_PROCESSING_MARK`.
- `backend/app/services/publishing.py` -- `build_x_video_step_calls`, `prune_x_video_progress`, `_publish_x_video`, `_discard_x_video_upload`, `_active_x_video_leg`, routing in both chains.
- `backend/app/services/post_formats.py`, `schemas/content_schemas.py` (`VideoContent`, version 6), `routers/campaign_media.py` (message) -- pair membership and content.
- `frontend/lib/types.ts`, `components/campaigns/FormatSelector.tsx`, `LegVideoPicker.tsx` (`captionLabel`), `SocialPostEditors.tsx`, `VideoPublishStatus.tsx` (processing percent).

## Tasks & Acceptance

**Execution:**
- Backend integration, step, plan, publisher, routing, content, formats -- per Code Map.
- `backend/tests/services/test_x_video_publish.py` -- new; selection, schema, validation and constraint tests updated for the new pair.
- Frontend types, picker, editor, status line, tests.

**Acceptance Criteria:**
- Given an approved Campaign with Video selected for X and a validated Video Asset, when it is published, then the chunked `/2/media/upload` initialize, append, finalize flow uploads it, the durable job polls processing until ready, and a single X post attaching the media id is created.
- Given the video publishes, when the orchestrator finishes, then the tweet id and permalink are captured and the leg is `published`.
- Given the video fails the X Video constraints, when validated pre-publish, then publish is blocked with a plain message naming the failed constraint.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 13 (high 0, medium 3, low 10)
- defer: 6 (high 0, medium 0, low 6)
- reject: 9 (high 0, medium 0, low 9)
- addressed_findings:
  - `[medium]` `[patch]` Every 403 on a media call read as a missing scope; now only a 403 whose detail, title or problem type names a scope or permission raises `XMediaScopeError`, any other is a plain refusal (test added).
  - `[medium]` `[patch]` `_x_media_gone` matched any "invalid media" text and threw the upload away; now only a 404 or a 400 saying the media expired (test that "Invalid media type" keeps the upload).
  - `[medium]` `[patch]` The post text was in every step name, so a text edit re-uploaded the whole video; the upload steps now hash account and video only and the post step adds the text (plan and publisher tests).
  - `[low]` `[patch]` The too-long copy promised X Premium although the gate enforces 20 minutes for everyone; Premium sentence removed.
  - `[low]` `[patch]` Any 400 from STATUS read as expired media; now only when X says expired or not found (test).
  - `[low]` `[patch]` A failing optional handle lookup failed the whole publish; it is now best effort in the plan and the permalink (test).
  - `[low]` `[patch]` A WEBM or other container read as "stored file details missing"; it now says X Video posts take MP4 or MOV (test).
  - `[low]` `[patch]` `check_after_secs` accepted booleans and had no cap; `progress_percent` was not clamped and NaN raised; both are bounded now (tests).
  - `[low]` `[patch]` The status line percent was not clamped; now 0 to 100 (test).
  - `[low]` `[patch]` Routing tests did not prove the token refresh reaches the publisher; they now assert the refreshed creds.
  - `[low]` `[patch]` Added tests for an unknown processing state, a post 403 naming a scope, a STATUS 401, a scope refusal mid-upload keeping the checkpoint, and token-free logs on error paths.
  - `[low]` `[patch]` Renamed the two tests whose names no longer matched (video is registered).
  - `[low]` `[patch]` Rewrapped the long `post_formats.py` docstring lines.

## Design Notes

Verified 2026-11-30 against docs.x.com (no page dates shown; OpenAPI spec 2.175): [chunked upload guide](https://docs.x.com/x-api/media/quickstart/media-upload-chunked), [initialize](https://docs.x.com/x-api/media/initialize-media-upload), [append](https://docs.x.com/x-api/media/append-media-upload), [finalize](https://docs.x.com/x-api/media/finalize-media-upload), [status](https://docs.x.com/x-api/media/get-media-upload-status), [rate limits](https://docs.x.com/x-api/fundamentals/rate-limits).

- Initialize `POST /2/media/upload/initialize` JSON `media_type` (video/mp4, video/quicktime, video/webm, video/mp2t ...), `total_bytes` (up to 17,179,869,184), `media_category=tweet_video`; answers `data.id`, `media_key`, `expires_after_secs` (86400 in examples).
- Append `POST /2/media/upload/{id}/append` multipart `segment_index` (0 to 9999) and `media`; "at or below 5 MB" recommended, 8 MB server maximum; answers 200 with `data.expires_at`.
- Finalize `POST /2/media/upload/{id}/finalize`; `processing_info` only when processing is needed: `state` pending, in_progress, succeeded, failed; `check_after_secs`; `progress_percent`. The v2 schema has no `error` field (the publisher still reads a v1.1-style `error.message` if present).
- Status `GET /2/media/upload?command=STATUS&media_id={id}` (command optional), same `processing_info`.
- Resume: the guide says chunks can be "paused and resumed" and failed chunks "retried individually", but documents NO way to ask which segments X holds. The engine checkpoint is the only truth; re-sending an index replaces it.
- Scope: every media endpoint needs `media.write` (OAuth 2.0 user token); posting needs `tweet.write`. The app already requests `tweet.read tweet.write users.read media.write offline.access`. No new scope; existing connections that authorised before `media.write` was added would get 403 on initialize and see the plain reconnect message.
- Post: `POST /2/tweets` with `media.media_ids`. A video longer than the account allows is refused with 403 "not allowed to post a video longer than 20 minutes"; default 20 minutes, 125 minutes for Premium or verified.
- Rate limits: initialize, append, finalize 1,875 per 15 min per user (180,000 per 24 h per app); STATUS 1,000 per 15 min per user; `POST /2/tweets` 100 per 15 min per user, 10,000 per 24 h per app.

## Verification

**Commands:**
- `backend/.venv/Scripts/python -m pytest` -- all pass
- `cd frontend; npx vitest run; npx tsc --noEmit; npm run build` -- all pass

## Auto Run Result

Status: done

**Summary.** X Video is selectable and publishable on the 29.3 PUSH recipe, the first format that pushes chunks: initialize, a chunked upload through `push_upload` (INDEX protocol, 4 MiB segments, one segment held at a time), finalize, a STATUS wait only when finalize returned `processing_info` (with `check_after_secs` as the retry hint), then one post attaching the media id as the single non_idempotent step. Tweet id and permalink are captured to `campaign_posts`. The post text comes from `x_post`, is limited by `HARD_LIMITS["x"]` and is edited in the leg video picker labelled "Post text". The push helper needed no change.

**Files.**
- `backend/app/integrations/twitter.py` -- four thin video calls, `XMediaScopeError`, error body reader.
- `backend/app/services/video_constraints.py` -- `X_VIDEO_SEGMENT_BYTES`, `X_VIDEO_MEDIA_TYPES`, ingest note.
- `backend/app/services/publish_dispatch.py` -- `x_video_step`, processing classification, STATUS wrapper, `XVideoProcessingError`.
- `backend/app/services/publishing.py` -- plan, prune, publisher, dead-upload drop, routing in both chains.
- `backend/app/services/post_formats.py`, `schemas/content_schemas.py`, `routers/campaign_media.py` -- pair membership, `VideoContent`, message.
- `frontend/lib/types.ts`, `components/campaigns/FormatSelector.tsx`, `LegVideoPicker.tsx`, `SocialPostEditors.tsx`, `VideoPublishStatus.tsx` -- Video format, Post text picker in the X section, processing percent.
- Tests: new `backend/tests/services/test_x_video_publish.py` (81 tests); format, schema and validation tests updated; frontend picker, editor and status tests.

**Review.** 13 patches applied, 6 deferred (also in deferred-work.md), 9 rejected (raw X detail in the generic "X returned N" reason, the shared pattern of every publisher; `VideoContent` inheriting the Reel shape, chosen so the shared selection route and picker work; finalize "already finalized" handling and other wording questions moved to live verification; descriptive intent-audit notes).

**Follow-up review recommended:** true (patched high 0, medium 3, low 10; score 3x3 + 10 = 19).

**Verification.** Backend pytest 2856 passed, 0 failed; frontend vitest 647 passed, 0 failed; `npx tsc --noEmit` clean; `npm run build` passed. No live API calls.

**Residual risks.** Live checks in deferred-work.md: X's exact 403 body for a missing scope, a v2 failure reason on STATUS, the expired media error on post, finalize after a lost answer, real processing times and `check_after_secs`, Premium limits.

