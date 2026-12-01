---
title: 'Story 31.9: Export with local or cloud choice, in-browser path'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
warnings: ['oversized', 'multiple-goals']
deferred: []
---

<intent-contract>

## Intent

**Problem:** An accepted clip (trim, pause cuts, crop, captions) cannot yet become a finished MP4; nothing renders, uploads or links an export, and the export choice (Local or Cloud, D-1) has no interface.

**Approach:** Build in three green checkpoints: (A) pure frame scheduling and audio mapping plus an `export-clip` media worker op that decodes the kept ranges, crops, draws captions and encodes H.264 and AAC into a fast-start MP4 through the Mediabunny adapter; (B) a clip-scoped export object on the server reusing the 29.2 sign, TUS upload, confirm and probe machinery, with a state machine, sweeps and deletion; (C) the `ExportTarget` interface (Local built, Cloud unavailable until 31.13), the export panel in `renderClipActions`, stale handling and the remembered choice.

## Boundaries & Constraints

**Always:** one timeline mapping (`timelineForClip`) drives video frames and audio samples; output spec from `getClipOutputSpec`; crop from `cropRectAt`/`placementInOutput` (null crop means `centreCrop(w, h, "9:16")`); captions from `layoutForClip` once at the export quality and `drawCaptions(ctx, layout, c)` per frame; every decoded sample closed; cancel at any point; Mediabunny only inside `mediabunnyAdapter.ts` by dynamic import; uploads on the main thread (origin guard); 404 tenant isolation, 409 for a discarded clip; a clip is never left `exporting`.

**Block If:** none (unattended; decisions recorded in Design Notes).

**Never:** render on the API host; upload the long recording; change 29.2 campaign video behaviour or its per-campaign cap; build cloud export (31.13).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Cuts | keep segments with two pauses removed | frames and audio continuous in clip time, 5 ms fades at each cut | none |
| 60 fps or VFR source | frames at uneven times | output frame n shows the latest source frame at or before its source time | none |
| Source shorter than range | decoder ends early | last frame held, audio padded with silence | none |
| Cancel | abort in decode, encode or finalize | `aborted`, every frame and audio block closed, writer cancelled | cancelled status |
| Encoder lost | encoder error mid-export | `encoder_lost` plain message with retry | clip `failed` |

</intent-contract>

## Code Map

- `frontend/lib/clipping/timeline.ts`, `clipTimeline.ts` -- the one mapping; pieces `{sourceStart, sourceEnd, clipStart, clipEnd}`.
- `frontend/lib/clipping/outputSpec.ts` -- sizes, 30 fps, bitrates, key frame interval.
- `frontend/lib/clipping/reframe/cropPath.ts` -- `cropRectAt`, `placementInOutput`, `centreCrop`, `displayedSize`.
- `frontend/lib/clipping/captions/clipCaptions.ts`, `render.ts` -- `layoutForClip`, `drawCaptions`, `createCanvasMeasurer`.
- `frontend/lib/clipping/engine.ts`, `mediabunnyAdapter.ts` -- adapter boundary; add the MP4 writer there.
- `frontend/lib/clipping/worker/{protocol,handler,workerOperations}.ts` -- add the `export-clip` op.
- `frontend/lib/clipping/export/` (new) -- `schedule.ts` (pure), `audioMapping.ts` (pure), `exportClip.ts` (pipeline), later `target.ts`.
- `backend/app/routers/clips.py`, `services/video_constraints.py`, `services/mp4_probe.py`, 29.2 video asset routes -- part B.
- `frontend/components/clipping/ClipStudioWorkspace.tsx` -- part C panel slot.

## Tasks & Acceptance

**Execution:**
- `frontend/lib/clipping/export/schedule.ts` -- output frame plan per piece and the streaming frame picker -- deterministic VFR and above-30 fps handling.
- `frontend/lib/clipping/export/audioMapping.ts` -- piece sample ranges at 48 kHz, stereo resampler with silence fill, cut fades -- sync across cuts.
- `frontend/lib/clipping/export/exportClip.ts` -- the pipeline over the adapter writer, interleaving video and audio per piece -- bounded memory and backpressure.
- `frontend/lib/clipping/engine.ts`, `mediabunnyAdapter.ts` -- `ClipWriterSupport` (hardware probe, MP4 writer with `CanvasSource` and `AudioSampleSource`, `BufferTarget`, fast start in memory) and `EngineAudioSample.readPlanar`.
- `frontend/lib/clipping/worker/*` -- `export-clip` op.
- tests under `frontend/__tests__/lib/clipping/export/`.
- Parts B and C as in the Approach.

**Acceptance Criteria:**
- Given an accepted clip and the local file, when local export runs, then a fast-start MP4 at the spec size with H.264 and AAC and the effective duration is produced in a worker with bounded memory.
- Given export completes, then it is validated, downloadable, uploaded through the main-thread resumable client, confirmed and linked to the clip.
- Given an edit after or during export, then the clip is marked stale and offers re-export.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass (parts A, B and C, `git diff 8c4f644..HEAD`)
- intent_gap: 0
- bad_spec: 0
- patch: 24 (high 3, medium 10, low 11)
- defer: 6 (medium 3, low 3)
- reject: 4
- addressed_findings:
  - `[high]` `[patch]` Fingerprint taken at start, after the render: an edit while rendering was confirmed as fresh. The browser now sends `rendered_edit`; the server fingerprints it and marks stale at start and confirm.
  - `[high]` `[patch]` A 503 on confirm made the browser call fail and delete a good upload. The browser retries confirm 3 times and never fails the export for a 503.
  - `[high]` `[patch]` A re-export deleted the last good file before the new one existed. Earlier objects are now deleted only after the new export is confirmed.
  - `[medium]` `[patch]` Clip object listing capped at 100 per recording: listing now searches for the clip's own names.
  - `[medium]` `[patch]` `_REPLACEABLE` protected failed exports forever and dropped rows with a pending delete. Now replaceable when the export is null or failed and no object delete is pending.
  - `[medium]` `[patch]` An unexpected error while signing left the export in flight (409 for 2 hours). Every sign error now fails the export with 503.
  - `[medium]` `[patch]` `pending_delete_path` was never cleared after a successful delete. The routes delete while the row is locked and keep the key only when the delete failed.
  - `[medium]` `[patch]` Confirm accepted any MP4 of the declared size. It now checks width, height and duration (1 s) against the render facts (`EXPORT_MISMATCH`).
  - `[medium]` `[patch]` The worker ignored the caption font check result; it now refuses when the font measures like the fallback.
  - `[medium]` `[patch]` The panel computed its default once; a capability decision arriving later now resets the default.
  - `[medium]` `[patch]` `copy_object` read a missing destination bucket as a missing source; a missing bucket is now an HTTP error.
  - `[medium]` `[patch]` Missing tests: client delete removes exports after commit; confirm passes the stored path and declared size to the verifier; the sweep's pending-delete query; exact export API paths and bodies.
  - `[medium]` `[patch]` Response models are validated before a rollback (a rollback expires the instance).
  - `[low]` `[patch]` `audioSamples` now reports what was written; unsafe download file names sanitised and stored exports downloaded with `?download=`; raw error text from a failed worker load replaced by a plain message; `_matches` alias removed; schema key list pinned to the service by a test; dead test code and an E402 import fixed; the replace query test checks the new conditions; confirm retry after a 503 is tested.

## Design Notes

See `## Auto Run Result` for the decisions recorded during the run (storage model, memory bound, measured export time).

## Verification

**Commands:**
- `cd frontend; npx vitest run` -- all pass
- `cd frontend; npx tsc --noEmit` -- clean
- `cd frontend; npm run build` -- passes
- `cd backend; ..\..\..\..\backend\.venv\Scripts\python -m pytest -q` -- all pass

## Auto Run Result

### Checkpoint A (in-browser export pipeline), 2026-11-30

Done: `export/schedule.ts` (frame plan from `timelineForClip`, streaming frame picker: latest source frame at or before each output frame's source time, first frame when none is that early; handles VFR and above-30 fps by skipping, below-30 fps by repeating), `export/audioMapping.ts` (piece sample ranges at 48 kHz from the same mapping, stereo linear resampler, silence fill, overlap drop, 5 ms fades at every piece edge), `export/exportClip.ts` (pipeline: per piece, video and audio decoded together and interleaved by clip time; crop drawn by scaling the whole frame so `cropRectAt` fills the output, pad and none through `placementInOutput`, null crop is `centreCrop(w, h, "9:16")`, a crop made on another displayed size is scaled; captions laid out once with `createCanvasMeasurer` on the export canvas after the worker font load, drawn per frame with `drawCaptions(ctx, layout, c)`; errors mapped to `encoder_lost`, `out_of_memory`, `cannot_encode`, `aborted`, `unknown`), adapter `clipWriter` (`probeVideoEncodeMode`: prefer-hardware then no-preference through `VideoEncoder.isConfigSupported`; `createMp4Writer`: Mediabunny `CanvasSource` H.264 with the spec bitrate and 2 s key frames, `AudioSampleSource` AAC, `Mp4OutputFormat({fastStart: "in-memory"})`, `BufferTarget`), `EngineAudioSample.readPlanar`, worker op `export-clip`.

Memory: at most one held frame, one incoming frame, one audio block and a small resampler window are alive; `addVideoFrame` and `addAudio` await Mediabunny (encoder backpressure). The muxed MP4 is buffered in memory (fast start needs the index first): about 92 MB at 1080p for the 90 s maximum. Not streamed to OPFS.

Real browser (desktop app Chromium pane, `next dev` Turbopack, classic media worker, temporary `app/dev-harness/clips` page and proxy exception, both deleted): source generated with MediaRecorder (1280x720 H.264 Baseline plus AAC 48 kHz stereo, about 28.5 fps, VFR). Export with manual crop x 0.25 at 9:16, cut 2.5 to 3.5 s, karaoke captions: 8 s source gave 6.016 s (expected 6), 1080x1920, `avc1.640428` plus `mp4a.40.2` 48 kHz stereo, 30 fps, top-level boxes `ftyp, moov, mdat` (fast start), hardware encoder. Frames drawn to a canvas: the red marker at x 0.25 fills the crop, burned-in counter matches the expected source time at every sampled clip time (c 1.0 shows 1.5, c 1.95 shows 2.4, c 2.05 shows 3.5 after the cut), karaoke highlight on the word spoken at that time, words inside the removed pause absent. **Measured: a 64 s clip at 1080p (crop, one cut, captions) exported in 29.1 s (2.2x real time, hardware H.264)**, so a 60 s clip takes about 27 s; CNFR-5 met on this machine. Not verified in the browser: cancel mid-export, encoder loss, a real 4K or 60 fps camera file, rotated sources.

Remaining: part B (server export record, storage model, upload, confirm, sweeps, deletion) and part C (ExportTarget, panel, stale handling, preference, epic context section, review).

### Final (parts B and C, review), 2026-11-30

Done. Part B (`8dff5ac`): storage model, routes, shared 29.2 verification, `copy_object`, sweep, retention; part C (`18d5d67`): `target.ts`, `exportApi.ts`, `runExport.ts`, `ClipExportPanel` in `renderClipActions`; review fixes in the final commit. Storage: public `campaign-videos` bucket, prefix `clip-exports/{client_id}/{recording_id}/{clip_id}-export-{export_id}.mp4`, facts in `clips.export`; no migration (head `d48f16ca405d`). 31.10 uses `clip_export.export_source(clip)` with `supabase_storage.copy_object`. Decisions are in `epic-31-context.md` (Story 31.9 section). Not checked in a real browser in parts B and C: the panel flow against real Storage and cancel mid-export (fakes only, see `deferred-work.md`).
