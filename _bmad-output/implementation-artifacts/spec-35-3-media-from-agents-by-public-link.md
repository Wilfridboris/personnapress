---
title: 'Images and videos from agents'
type: 'feature'
created: '2026-12-24'
status: 'done'
review_loop_iteration: 0
baseline_commit: 'da1b79f0f0dedc251befc0a58e23c671765b20d0'
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/epic-35-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** An agent can add a video only if it can send an HTTP PUT request itself, and it cannot add an image at all. ChatGPT and other hosted agents cannot send files, so they cannot post the person's media.

**Approach:** One tool imports an image or a video from a public link in the background. Two more tools let an agent that can send files upload an image. The results are the same media tokens and media ids that the existing tools already take.

## Boundaries & Constraints

**Always:**
- Fetch only through `public_web_client`, inside an `asyncio.timeout` that covers connect, redirects and the whole body. Count bytes while reading and stop at the limit: the existing video limit, or 5 MB for an image.
- Decide the type from the content, never from the name, the link or the `Content-Type` header. Accept only what the app accepts today (PNG, JPG, WEBP, MP4, MOV).
- Reuse the existing sign, confirm, stage and append functions, so limits, checks, clean-up and locks stay in one place. Check again that the Campaign can be edited when the file is ready to be added.
- A video never sits whole in memory. No database session or Campaign lock is held during a download or an upload to storage.
- Never store or log the link: it can hold a secret. Error text never says what an address resolved to or whether an internal host exists.
- Every import ends as `complete` or `failed` with a plain reason, also after a restart.
- An unchecked file is never public: agent image uploads go to a private bucket first.
- Both access levels can use these tools, under the same Campaign rules as `start_video_upload`.

**Ask First:** a new database table or column; a new paid service.

**Never:** download from video platforms (YouTube, TikTok, Instagram); sign in to Drive or Dropbox; convert or resize media; file contents inside tool arguments; screens for the web app.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Video for a new Campaign | link, `client_id` | `job_id`; the finished job gives `media_token`, size and duration | N/A |
| Media for an existing Campaign | link, `campaign_id` | The finished job gives `media_id`; the file is in the Campaign's media and in no post | N/A |
| Both ids, or neither | | No job | 422 `INVALID_INPUT` |
| Link without `Content-Length`, or with a wrong one | | Works; real bytes count | Cut transfer: failed, "The download did not finish." |
| Too large | declared or while reading | Stops at once, nothing stored | failed, names the limit |
| Web page behind the link (Drive or Dropbox view page) | HTML | Nothing stored | failed, "That link opens a web page, not the file. Use a link that downloads the file directly." |
| Private, loopback or non-http address, also after a redirect | | No connection | failed, one neutral message |
| 404, 403, timeout | | Nothing stored | failed, says the link could not be opened and may need to be public |
| Campaign approved or deleted during the import | | Nothing added, stored object removed | failed, says why |
| Too many at once | 3 open imports for the user | No job | 429 `TOO_MANY_IMPORTS` |
| API restarts during an import | | Job becomes failed, temporary file gone | "The import was interrupted. Start it again." |
| Image upload | PUT, then confirm | `media_token` or `media_id` | Wrong type or size: 422 and the object is removed |

</frozen-after-approval>

## Code Map

- `backend/app/core/public_fetch.py` -- guarded client. `read_capped` returns bytes in memory: fine for images, not for videos.
- `backend/app/services/video_assets.py` -- `sign_video_upload`, `confirm_video_upload`, `max_upload_bytes`, `tombstone_video_upload`.
- `backend/app/services/media_staging.py` -- `sign_video`, `confirm_video`, `stage_image`, `read_token`, sweep.
- `backend/app/services/mp4_probe.py` -- `probe_mp4(read, size, ...)`; `read` can be a local file.
- `backend/app/integrations/supabase_storage.py` -- `ensure_private_bucket`, `create_signed_upload_url`, `download_file`, `object_info`; `upload_file` takes bytes.
- `backend/app/routers/media_campaigns.py`, `campaign_media.py`, `images.py` -- owner checks, limits, `append_media_item`, magic-byte checks.
- `backend/app/routers/jobs.py`, `app/db/repositories/models.py` (`Job`) -- ownership through `client_id`; `result` is JSON.
- `backend/app/workers/cleanup.py`, `app/scheduler/scheduler.py` -- hourly sweeps.
- `backend/app/mcp/tools/media.py`, `jobs.py`, `guards.py` -- tools to extend.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/media_import.py` -- new worker: download to a temporary file, identify, sign, stream to storage, confirm; for images check, then stage or append. At most two downloads at once in the process, the rest wait. Refuse when free disk space would fall under a safe margin. Always delete the temporary file.
- [x] `backend/app/integrations/supabase_storage.py` -- streamed upload from a file with a known length.
- [x] `backend/app/routers/media_imports.py`, `app/schemas/media_import.py`, `main.py` -- `POST /clients/{client_id}/media-imports` and `POST /campaigns/{campaign_id}/media-imports` (202 with `job_id`), and start and confirm routes for image uploads for both targets. Limits per user.
- [x] `backend/app/workers/cleanup.py`, `app/scheduler/scheduler.py` -- fail `media_import` jobs left open by a restart, soon after start-up, without touching running ones; sweep unconfirmed image uploads.
- [x] `backend/app/mcp/tools/media.py`, `jobs.py` -- `import_media_from_link`, `start_image_upload`, `confirm_image_upload`; `get_job` returns the media result and the right `next`. `start_video_upload` points agents that cannot send files to the link tool.
- [x] `backend/tests/` -- every matrix row, with a local HTTP server or fake transport; tools through `/mcp`; memory stays flat for a large video.
- [x] `_bmad-output/implementation-artifacts/epic-35-route-reference.md` -- new routes.

**Acceptance Criteria:**
- Given a hosted agent and a public MP4 link, when it imports it, plans and creates a media Campaign, then a Reel is ready for review without the agent sending any file.
- Given an imported image, when `set_post_media` is called with its id, then the post uses it.
- Given any failed import, when storage, the media list and the temporary folder are checked, then nothing is left behind.
- Given the logs and the `jobs` row of an import, when searched, then the link does not appear.
- Given the web app's own uploads, when used after this change, then they behave as before.

## Design Notes

A temporary file, not a direct stream: storage signing needs the exact size, many links do not give one, and a wrong file is refused before anything is stored.

`media_import` jobs carry `client_id` and `user_id`, so `GET /jobs/{id}` already checks the owner. The result holds the media token, which works only for that user and Client and expires after 24 hours.

One process runs the API, so an open import that this process is not running was interrupted.

## Verification

**Commands:** (from `backend/`)
- `python -m pytest tests/mcp -q`, without and with `TEST_POSTGRES_URL` -- expected: all pass; skips only without it
- `python -m pytest -q`, split by folder in parallel -- expected: no new failures

**Manual checks:**
- On local Supabase: import a real public MP4 of 50 MB or more and an image, both targets, then look at the stored objects, the job row and the temporary folder.

## Suggested Review Order

**Who owns an import**
- Sign of life, conditional end, then the delete. `backend/app/services/media_import.py:241`
- One function ends a job; a video that is ready is never taken back. `backend/app/services/media_import.py:585`
- Clean-up of imports without a sign. `backend/app/workers/cleanup.py:82`

**The download**
- Guarded fetch, byte, time and speed limits, what the file really is. `backend/app/services/media_download.py:1`
- Large files to Storage in parts, with resume. `backend/app/integrations/supabase_storage.py:202`

**Uploads by an agent**
- Private folder per person, confirm, sweep. `backend/app/services/image_uploads.py:1`
- Tools and what they tell the agent. `backend/app/mcp/tools/media.py:64`

**Release day**
- Settings and checks. `docs/launch-runbook.md` (3.3b)
