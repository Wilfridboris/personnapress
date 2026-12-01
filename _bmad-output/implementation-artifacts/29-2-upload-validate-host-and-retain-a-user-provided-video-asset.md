---
title: 'Story 29.2: Upload, validate, host, and retain a user-provided Video Asset'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '4052d48502b9b7bfa9028ec4129488ae09d63210'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      Pending uploads are publicly readable before confirm because the campaign-videos bucket is public.
    evidence: |-
      Platforms pull the public URL; a private staging bucket promoted by a cross-bucket move needs live verification.
    location: >-
      backend/app/services/video_assets.py
    severity: medium
  - summary: >-
      An object written after its pending row was removed is never swept.
    evidence: |-
      The sweeper finds objects only through pending rows; cancel now sends a TUS DELETE for the common case.
    location: >-
      backend/app/services/video_assets.py
    severity: low
  - summary: >-
      The sign route is not rate limited.
    evidence: |-
      No media upload route is rate limited; only voice transcription is.
    location: >-
      backend/app/routers/campaign_videos.py
    severity: low
  - summary: >-
      The signed upload token lives about 2 hours while the pending row lives 24 hours.
    evidence: |-
      Supabase default lifetime; a slow upload fails with a plain expired message.
    location: >-
      frontend/lib/videoUpload.ts
    severity: low
  - summary: >-
      The probe is tested on generated box fixtures only, not real encoder output.
    evidence: |-
      No binary videos are committed; check real exports during the 29.4 live publish.
    location: >-
      backend/tests/test_mp4_probe.py
    severity: low
  - summary: >-
      No page-level test renders the panel inside SocialPostEditors or ApprovalGateClient.
    evidence: |-
      The panel is tested alone; 29.11 owns the format-aware Approval Gate layout and its page tests.
    location: >-
      frontend/components/campaigns/SocialPostEditors.tsx
    severity: low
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

## Spec Change Log

## Review Triage Log

### 2026-11-30 - Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 27 (high 3, medium 10, low 14)
- defer: 6 (medium 1, low 5)
- reject: 4 (low 4)
- addressed_findings:
  - `[high]` `[patch]` The panel deleted an upload after a 503 confirm; it now keeps it and offers Check again.
  - `[high]` `[patch]` read_range mapped every 400 to a missing object, so a token error deleted a good upload; only a not-found body counts now, and a 206 starting elsewhere is an error.
  - `[high]` `[patch]` Confirm raced delete and a second confirm; it now takes the campaign media lock and re-reads the row.
  - `[medium]` `[patch]` Sign held the advisory lock across Storage calls; the row is committed first and removed again if signing fails.
  - `[medium]` `[patch]` Replace at the 5-video maximum always failed; sign takes `replaces_id`, which is not counted.
  - `[medium]` `[patch]` A dismissed file picker left a stale replace target; it is now a ref reset on every choose.
  - `[medium]` `[patch]` The client counted expired pending rows toward the maximum; it now counts what the server counts.
  - `[medium]` `[patch]` A MOV named .mp4 was stored under an MP4 URL; confirm refuses it with a plain rename message.
  - `[medium]` `[patch]` 64-bit unknown durations and the mdhd fallback sentinel are now treated as unset.
  - `[medium]` `[patch]` A compatible brand overrode a known non-MP4 major brand; only an unknown major brand falls back now.
  - `[medium]` `[patch]` Legacy QuickTime without ftyp was refused; it reads as MOV.
  - `[medium]` `[patch]` Pending uploads on a campaign that locked mid-upload lingered; confirm drops them and cancel is always allowed.
  - `[medium]` `[patch]` The browser duration check was missing; the panel notes when no connected format accepts the length.
  - `[low]` `[patch]` has_audio defaulted to True when missing; now False.
  - `[low]` `[patch]` Mixed tkhd and coded dimensions; the coded size is used for both.
  - `[low]` `[patch]` Probe parsing blocked the event loop; moov parsing runs in a thread.
  - `[low]` `[patch]` ensure_public_bucket raised on network errors; it now logs.
  - `[low]` `[patch]` The live region announced every chunk; it changes every 10 percent and on phase changes.
  - `[low]` `[patch]` Cancel was unavailable while reading; added, plus a TUS termination DELETE and a beforeunload warning.
  - `[low]` `[patch]` The retry wait ignored cancel; it is abortable. The create POST retries transient failures; 401 and 403 say the link expired; a 204 offset is trusted as sent.
  - `[low]` `[patch]` connected_video_formats ran after the row commit; it runs first.
  - `[low]` `[patch]` VIDEO_NOT_FOUND status mismatch (422 versus 404) is now 404; VideoAsset.status is a Literal; upload_type renamed uploadTypeFor; delete_campaign_videos accepts any iterable.
  - `[low]` `[patch]` Missing tests added: sweeper cutoff value, pending items in the cap, non-MP4 container at confirm, pool DELETE 404 for a video, ready payload metadata, sign cross-tenant 404, panel cancel, Replace order, 503 keep, Check again, tiny-box bound detail.

## Auto Run Result

Status: done. Commits: fd10f7f (implementation) and the review-fix commit after it.

**Summary.** Browser-to-Storage resumable (TUS) upload with a server-signed token for one server-chosen path in the public `campaign-videos` bucket; confirm reads bounded byte ranges (the first 64 KiB, then box headers and the moov, 8 MiB budget) and parses MP4/MOV boxes in pure Python; a `media_items` row (`media_type="video"`) holds the verified facts; per-format fit from `validate_video` for connected platforms with the Facebook blocker; videos stay out of the image pool; retention with client and account deletion plus an hourly sweep of unconfirmed uploads; `CampaignVideoPanel` in the composer and Approval Gate. MP4 and MOV only (stated in the UI, the API messages, and here). No format selectable or publishable. No migration.

**Files.** Backend: `services/mp4_probe.py` (new parser), `services/video_assets.py` (new service), `routers/campaign_videos.py` (new routes), `schemas/video_assets.py` (new), `integrations/supabase_storage.py` (signed upload, range read, bucket settings), `services/video_constraints.py` (upload rules, `video_metadata_from_meta`), `db/repositories/media_items.py` and `routers/campaign_media.py` (videos out of the pool), `routers/clients.py`, `workers/cleanup.py`, `scheduler/scheduler.py` (retention, sweep), `core/config.py` (`SUPABASE_ANON_KEY`, `VIDEO_UPLOAD_MAX_BYTES`), `main.py`. Frontend: `lib/videoUpload.ts` (TUS client), `components/campaigns/CampaignVideoPanel.tsx`, `hooks/useCampaignVideos.ts`, `lib/api.ts`, `lib/types.ts`, `components/campaigns/SocialPostEditors.tsx` (mount). Tests: `tests/test_mp4_probe.py`, `tests/services/test_campaign_videos.py`, `tests/test_supabase_storage_video.py`, `__tests__/lib/videoUpload.test.ts`, `__tests__/components/CampaignVideoPanel.test.tsx`.

**Review.** 27 patches applied (3 high, 10 medium, 14 low), 6 deferred (deferred-work.md and frontmatter), 4 rejected (the `byte_size <= 0` guard is kept for direct service calls; the bucket must stay public for platform pulls; leg references to a video belong to 29.4 onward by the hard constraints; there is no per-campaign delete path in the product). Follow-up review recommended: true (3 high patched; score 3 x 10 + 14 = 44).

**Verification.** Backend pytest whole tree: 2513 passed, 0 failed (was 2430). Frontend vitest: 608 passed, 0 failed (was 586). `npx tsc --noEmit` clean. `npm run build` passes. Every I/O matrix row has a passing test (sign happy and refused, confirm happy and refused, expired pending sweep, campaign deletion).

**Residual risks.** Live Supabase behaviour is unverified (signed TUS with `x-signature`, the project per-file limit, Range and ETag, the bucket update path); see "Needs live account verification (Story 29.2)" in deferred-work.md. The parser is tested on generated boxes only.

## Design Notes

See "Decisions and API Surface (Story 29.2)" in `epic-29-context.md`.

## Verification

**Commands:**
- `backend/.venv/Scripts/python -m pytest -q` -- all pass.
- `cd frontend && npx vitest run && npx tsc --noEmit && npm run build` -- all pass.
