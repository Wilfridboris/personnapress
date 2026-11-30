---
title: 'Story 29.2: Upload, validate, host, and retain a user-provided Video Asset'
type: 'feature'
created: '2026-11-30'
status: 'in-progress'
baseline_commit: '4052d48502b9b7bfa9028ec4129488ae09d63210'
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** Video formats (29.4 onward) need a hosted, validated Video Asset, but nothing lets a user attach a video to a Campaign, and the small API host must not process or proxy video bytes.

**Approach:** The browser uploads straight to Supabase Storage with a server-issued, single-path signed token over the resumable (TUS) protocol; the API then confirms by reading only bounded byte ranges of the stored object, parsing the MP4/MOV box structure in pure Python, and registering a `media_items` row (`media_type="video"`, verified `meta`). Per-format fit comes from `validate_video` for every connected video-capable format; nothing becomes selectable or publishable.

## Boundaries & Constraints

**Always:** server chooses bucket and path (`campaign-videos/{campaign_id}/{item_id}.{ext}`, public bucket); MP4 and MOV only (extension, MIME, and parsed ftyp brand); major brand passed to `normalize_container`; a hard byte budget on every probe; ownership 404 on every route; editable statuses as the media pool; videos excluded from the image pool list, count, and pool DELETE (like documents); every video limit lives in `video_constraints.py`; plain messages, no em-dash, double-dash, emoji, or exclamation marks; UI numbers only from the API.

**Block If:** none (decisions recorded below).

**Never:** ffmpeg/ffprobe, transcoding, reading a whole video, proxying bytes through the API, client-chosen paths, adding any video format to `VALID_FORMATS_BY_PLATFORM` or `PUBLISHABLE_FORMATS_BY_PLATFORM`, live API or storage calls in tests, a migration (no schema change is needed).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Sign | owned editable campaign, `clip.mp4`, `video/mp4`, size under cap | 201, pending `media_items` row with `meta.status="pending"` and `expires_at`, TUS endpoint, bucket, object name, token, chunk size | none |
| Sign refused | `.avi`, `video/webm`, size 0 or over cap, too many videos, locked campaign | 422 plain message (409 for status) | nothing stored |
| Confirm ok | object present, moov at start or end | row `meta.status="ready"` with duration, width, height, rotation, container, codecs, frame rate, byte size, has_audio, bucket, path, etag; per-format fits | none |
| Confirm refused | object missing, size mismatch, not MP4/MOV, no video track, unreadable boxes, moov over budget | 422 plain message | object and row deleted |
| Expired pending | pending row older than its expiry | sweeper deletes object and row | best effort, logged |
| Campaign deleted | client or account deletion | rows deleted with children; `campaign-videos/{campaign_id}/` prefix deleted after commit | best effort |

</intent-contract>

## Code Map

- `backend/app/services/video_constraints.py` -- the only home for upload limits: accepted upload containers, MIME types, extensions, default cap, `video_upload_max_bytes()`.
- `backend/app/services/mp4_probe.py` (new) -- pure-Python ISO BMFF/QuickTime box parser over an async range reader with a hard byte budget.
- `backend/app/integrations/supabase_storage.py` -- add `create_signed_upload`, `read_range`, `ensure_bucket_settings`; REST via httpx like the rest of the module.
- `backend/app/services/video_assets.py` (new) -- sign, confirm, delete, fit list, sweep, campaign cleanup.
- `backend/app/routers/campaign_videos.py` (new) + `app/main.py` registration -- routes.
- `backend/app/db/repositories/media_items.py` -- exclude `video` from the image pool list and count; `routers/campaign_media.py` pool DELETE 404s a video.
- `backend/app/routers/clients.py`, `backend/app/workers/cleanup.py`, `backend/app/scheduler/scheduler.py` -- retention and the orphan sweeper.
- `frontend/lib/videoUpload.ts` (new, dependency-free TUS client), `frontend/lib/api.ts`, `frontend/lib/types.ts`, `frontend/hooks/useCampaignVideos.ts`, `frontend/components/campaigns/CampaignVideoPanel.tsx`, mounted in `SocialPostEditors.tsx` after the campaign image.

## Tasks & Acceptance

**Execution:**
- `backend/app/services/mp4_probe.py` + `tests/test_mp4_probe.py` -- parser with generated fixture bytes.
- `backend/app/services/video_assets.py`, router, storage helpers + `tests/test_campaign_videos.py` -- sign, confirm, delete, fits, sweep, retention.
- Frontend panel, hook, TUS client + vitest tests.

**Acceptance Criteria:**
- Given the composer or Approval Gate, when the panel renders, then accepted file types, codecs, size, and length come from the API, a cleared-audio note shows, and progress is a bounded `aria-live="polite"` monospace line with Cancel and Replace.
- Given a ready video, when the list is fetched, then each connected video-capable format shows whether it fits with `validate_video` messages, and Facebook shows its `video_format_blocker` message.
- Given an unconfirmed upload past its expiry, when the cleanup scheduler runs, then the object and row are gone.

## Design Notes

See "Decisions and API Surface (Story 29.2)" in `epic-29-context.md`.

## Verification

**Commands:**
- `backend/.venv/Scripts/python -m pytest -q` -- all pass.
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build` -- all pass.
