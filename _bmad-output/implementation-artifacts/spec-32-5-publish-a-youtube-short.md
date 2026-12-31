---
title: 'Publish a YouTube Short'
type: 'feature'
created: '2026-12-30'
status: 'done'
baseline_commit: 'de97b902ce90e65e95ff7920f9bdb6b807e8699f'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-32-context.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-youtube-shorts-2026-12-30.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A Client can connect a YouTube channel (32-4), but no Campaign can post there: YouTube has no format, no publisher and no limits.

**Approach:** Add the format `short` (one video, title, description, visibility, made for kids, altered content) and a publisher that uses the existing resumable engine. The server decides everything: what is valid, what is sent, what a retry may do. The post card, clips and AI agents follow in 32-6; all three parts are released together.

## Boundaries & Constraints

**Always:**
- Before YouTube has the whole video, a retry is safe. From the moment the last piece is sent, no retry, second run, continuation or restart may create a second video. Only "Post again anyway" may.
- Send exactly the title, description and choices the person approved. Add nothing, strip nothing at publish time.
- `made_for_kids` comes from the post, else from the channel's stored answer. Without either, the post is not ready and nothing is sent. Altered content is sent as chosen and never set by us.
- The upload session address works like a password: store it encrypted, never log it, never return it, never put it in an error.
- Sentences for people come word for word from the UX file, B2, B4 and B5. Never quote Google's text.
- All existing gates apply: readiness, approval, schedule, plan, removed platform, video removed after 7 days, claims and unknown results.

**Ask First:** any call to the real YouTube API; any change to what another platform sends.

**Never:** a cover, a playlist, `publishAt`, tags, a category choice, numbers from YouTube, deleting or changing a video on YouTube, a refactor of `publishing.py` (33-0), an automatic retry after the daily limit.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | Ready Short, public | One video; leg published with the video id and `https://www.youtube.com/shorts/{id}` | N/A |
| Upload cut off | Network lost, or process restarted, before the last piece | Continues from the offset YouTube reports | Session gone (404): start a new session, nothing was posted |
| Last piece, no answer | Timeout or 5xx after sending it | Ask the session: finished gives the video id; unfinished is an ordinary failure | Cannot tell: `outcome_unknown` |
| Still processing at the maximum wait | YouTube has the video | Published, marked "still processing" | Never a timeout failure |
| Status cannot be read | 401, 403, 5xx or network error on the status call | Keep waiting; at the maximum, published | Never failed because of a read |
| Processing failed or video removed | `failed` or `rejected` | Failed, B5 sentence with the plain reason | Retry with the same video is refused with the same sentence and sends nothing; allowed once the video on the post has changed |
| Daily limit of the app | `quotaExceeded` on start | Failed, "was not sent. Retry after {time}." | Does not use up one of the three attempts |
| Channel's own limit | `uploadLimitExceeded` | Failed, "Retry tomorrow." | Does not use up an attempt |
| Sign-in ended | `invalid_grant` or 401 | Failed, reconnect sentence; connection marked | N/A |
| Edited after a failure | Title changed before YouTube had the video | New session with the new text | Old session is never finished |
| Not valid | No title, over 100 characters, `<` or `>`, description over 5,000 bytes, no answer for children, video wider than tall or over 3:00 | Not ready, B2 clauses in order | Publish and schedule refused with the same reasons |

</frozen-after-approval>

## Code Map

Paths are under `backend/app` unless noted.

- `db/repositories/models.py` -- `PostFormat`, stored as Postgres `post_format_enum`; `alembic/versions/20261130_1200_a7c2e9d41f38_*` is the pattern for adding a value
- `services/post_formats.py` -- `VALID_`/`PUBLISHABLE_FORMATS_BY_PLATFORM`, `MEDIA_SELECTION_FORMATS`, `SINGLE_VIDEO_PAIRS`, names; `NOT_PUBLISHED_YET` holds YouTube back
- `schemas/content_schemas.py` -- `ReelContent`, `VideoContent`, `CONTENT_SCHEMAS`
- `services/video_constraints.py` -- `YOUTUBE_SHORT` in `PLANNED_VIDEO_CONSTRAINTS` lacks containers, codecs and dimensions
- `services/pre_publish_validation.py`, `services/platform_limits.py` -- readiness clauses and text limits
- `services/publishing.py` -- `run_resumable_publish`, `_publish_x_video` with `build_x_video_step_calls` (closest model), `_stamp_if_already_posted`, `_publish_halted`, `_refresh_threads_token_if_needed`, both dispatchers
- `services/publish_dispatch.py` -- `x_video_step`, `register_step`, `register_reconcile`
- `services/video_publish.py` -- `push_upload` with `ChunkProtocol.OFFSET` and `server_offset`, `_PLATFORM_WAIT_OVERRIDES`, timeout sentences
- `integrations/youtube_auth.py`, `services/youtube_connection.py` -- `GoogleError`, refresh, `credential_with`, the channel's answer
- `routers/publishing.py` (retry route, `attempt_count`), `workers/publish.py`, `workers/publish_continuation.py`, `services/publish_results.py`
- `routers/campaign_media.py`, `routers/campaigns.py`, `services/media_campaign.py`, `services/clipping/clip_copy.py` -- where a leg's content is created, edited and seeded
- `frontend/lib/connectionCard.ts` -- `takesPosts()`, the frontend twin of `NOT_PUBLISHED_YET`

## Tasks & Acceptance

**Execution:**
- [x] `db/repositories/models.py`, `alembic/versions/` -- add `short` to the enum; one head, safe to run on the live table
- [x] `schemas/content_schemas.py` -- `ShortContent`: `title`, `caption` as the description, `visibility` (public by default), `made_for_kids` (optional, no default answer), `altered_content` (false); a stored draft may be incomplete, readiness decides
- [x] `services/post_formats.py`, `services/video_constraints.py` -- register `(youtube, short)`; complete the limits from Google's own pages, naming the source; remove `NOT_PUBLISHED_YET` and `takesPosts()` with every use
- [x] `services/pre_publish_validation.py` -- B2 clauses and the ready line with the visibility
- [x] content routes and seeding -- save every field; seed title and description as in UX B1; any change sends an approved Campaign back to review
- [x] `integrations/youtube_video.py` (new) -- thin calls: start a session, send a piece, ask the session, read the status; plain error classes; no address or token in any message
- [x] `services/youtube_publish.py` (new) -- the step plan, the step, the reconcile and `publish_short`; `publishing.py` gets only the dispatcher branches
- [x] retry route and workers -- limit failures give the attempt back; a refused or removed video blocks a retry until the video changes
- [x] tests -- one per matrix row, plus: a crash after each step resumes without a second video; two runs at once; edited text; no secret in logs, progress or API answers; other platforms' plans unchanged
- [x] `docs/launch-runbook.md` -- the daily limit of 100 uploads for all customers together, and how to ask Google for more

**Acceptance Criteria:**
- Given a pretend YouTube server, when any single call fails, hangs or answers twice, then the server never holds two videos for one approved post without "Post again anyway".
- Given three days in a row at the daily limit, when the person retries on the fourth, then the retry is accepted.
- Given a Client without YouTube, when Campaigns are listed, approved, scheduled and published, then every answer is the same as before this story.

## Spec Change Log

## Design Notes

A YouTube upload has no separate "publish" call: the video exists once the last byte arrives. The engine does not allow a chunked step to be the post-creating step, so the plan splits the file:

1. `yt_short_start_{fp}`: open the session with all metadata. Ref: the encrypted address.
2. `yt_short_upload_{fp}` (`chunked_upload`, offset protocol): everything except the last piece. Left out when the file fits in one piece.
3. `yt_short_finish_{fp}` (`non_idempotent`): ask for the offset, send the rest. Ref: the video id. Reconcile asks the session.
4. `yt_short_ready_{fp}` (`processing_wait`): read the status. The leg's post id is the ref of step 3.

`fp` covers channel, stored file and every text and choice, because step 1 fixes them. Pieces are multiples of 256 KB.

Step 3 leaves a "posted" record, and `_stamp_if_already_posted` turns such a record into "published" on the next run. A video that failed or was removed must therefore be remembered on the leg (video id, media id, reason) and checked first.

## Verification

**Commands:**
- `cd backend && python -m pytest -k "youtube or short or publish or video or format or validation" -o tmp_path_retention_policy=none --basetemp <own folder>` -- expected: all pass
- full backend suite in at most 4 parts, each with its own database -- expected: no failure that the baseline does not have
- `cd backend && alembic heads`, and `alembic upgrade head` on a throwaway Postgres -- expected: one head, clean upgrade
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: clean

**Working rules on this computer:**
- Do not commit, push or deploy. Never print or search `backend/.env`. Migrations only through the Alembic CLI. Comments and copy without em-dash or double-dash, no emoji.
- The disk has about 8 GB free: check it before the full suite, always use `-o tmp_path_retention_policy=none`, and delete your own leftovers. Media tests refuse to run on a full disk; patch `shutil.disk_usage` in a throwaway pytest plugin then.
- Run independent checks at the same time, in at most 4 backend parts, each with its own database and `--basetemp`. Use the Python in `backend/.venv`. Postgres binaries for a throwaway server: `C:/Users/boris/AppData/Local/Temp/claude/s/092984983578/scratchpad/pgbin`; use your own data folder and port, and leave those binaries in place.
- Stop only programs you started, by process id.
- Known on the baseline: `tests/integrations/test_wordpress_public_only.py::test_connecting_is_limited_per_account` depends on test order, and `tests/mcp/test_clips.py::test_the_clips_own_video_goes_out_on_every_platform[postgres]` can run out of time under load. Lint reports 35 errors and 540 warnings.
- New tests must be able to fail: break the code briefly for the tests that guard against a second video, and restore it.

## Suggested Review Order

**Never a second video**

- Entry point: one run for a Short, from the lock to the result.
  [`youtube_publish.py:667`](../../backend/app/services/youtube_publish.py#L667)

- Splits the upload, so that only the last piece can create the video.
  [`youtube_publish.py:376`](../../backend/app/services/youtube_publish.py#L376)

- Sends the last piece only when no session may hold a video.
  [`youtube_publish.py:281`](../../backend/app/services/youtube_publish.py#L281)

- Asks the sessions of earlier versions; an unclear answer stops everything.
  [`youtube_publish.py:204`](../../backend/app/services/youtube_publish.py#L204)

- After a lost answer: found, not created, or nobody knows.
  [`youtube_publish.py:344`](../../backend/app/services/youtube_publish.py#L344)

- A Short that YouTube has is published, even when nobody waits for it.
  [`youtube_publish.py:613`](../../backend/app/services/youtube_publish.py#L613)

**Google's side**

- Thin calls; no address, token or Google text in an error.
  [`youtube_video.py:84`](../../backend/app/integrations/youtube_video.py#L84)

- A renewed token goes only to the sign-in it came from.
  [`youtube_connection.py:153`](../../backend/app/services/youtube_connection.py#L153)

- Keeps the upload address out of error reports.
  [`sentry.py:23`](../../backend/app/core/sentry.py#L23)

**Limits**

- A place per account and day, taken under one lock.
  [`youtube_allowance.py:52`](../../backend/app/services/youtube_allowance.py#L52)

- A limit gives the attempt back.
  [`publish_retry.py:70`](../../backend/app/workers/publish_retry.py#L70)

**What makes a Short ready**

- The clauses for texts, and for the channel's answer.
  [`youtube_short.py:52`](../../backend/app/services/youtube_short.py#L52)

- A video that YouTube refused cannot go out again.
  [`youtube_publish.py:451`](../../backend/app/services/youtube_publish.py#L451)

- Title, choices and refusals of the content route.
  [`campaign_media.py:511`](../../backend/app/routers/campaign_media.py#L511)

**Other platforms stay the same**

- A connected YouTube without a Short takes no part.
  [`publishing.py:7339`](../../backend/app/services/publishing.py#L7339)

- The recovery does not settle a Short that is still being asked about.
  [`publish_continuation.py:602`](../../backend/app/workers/publish_continuation.py#L602)

**Supporting changes**

- Adds the format to the live enum.
  [`20261230_1241_62dcd1ec8579_add_short_to_post_format.py:1`](../../backend/alembic/versions/20261230_1241_62dcd1ec8579_add_short_to_post_format.py#L1)

- One new table, closed to the public API.
  [`20261230_1812_afb45f8b7aab_add_youtube_upload_days.py:27`](../../backend/alembic/versions/20261230_1812_afb45f8b7aab_add_youtube_upload_days.py#L27)

- Ten faults on every call, and still one video.
  [`test_youtube_short.py:143`](../../backend/tests/mcp/test_youtube_short.py#L143)

- First real Short, daily limit and how to run the tests.
  [`launch-runbook.md:414`](../../docs/launch-runbook.md#L414)
