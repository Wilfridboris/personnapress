---
title: 'Story 31.7: Vertical reframe'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: 'a8817363c3ff26d3a22241152a846e2ab312af62'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized']
---

# Story 31.7: Vertical reframe

<intent-contract>

## Intent

**Problem:** A horizontal recording cut into a short clip is the wrong shape for Reels, Shorts and TikTok; the speaker must stay in frame at 9:16 (or 1:1, 16:9).

**Approach:** Sample frames across the clip's kept source ranges in the media worker, detect faces with a self-hosted in-browser detector (MediaPipe BlazeFace short-range), pick the dominant subject, smooth a stable camera path, and store it on `clips.crop` keyed by SOURCE time. The user can pick the aspect, re-run analysis, or set a fixed manual position (slider or drag on the player overlay); manual wins at export. A pure evaluator (`cropCentreAt`, `cropRectAt`) is shared with export (31.9) and mirrored in Python (31.13) through a JSON fixture.

## Boundaries & Constraints

**Always:** CA-2 (analysis in the worker, cancellable, every frame closed); CA-6 (detector code, WASM and model served from the app origin, loaded lazily only when analysis runs; no absolute URL in clipping code; cross-origin requests refused in the worker); CA-7 tenant isolation; any crop change sets `export_stale` when an export exists; 409 `CLIP_DISCARDED`; Paper Style, 44 px targets, bounded polite status line, no em-dash or double-dash, icons from lucide-react.

**Block If:** none.

**Never:** a second time mapping (use `timelineForClip`, `sourceRangesForClip`); a migration (`clips.crop` exists); the export itself (31.9).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Landscape to 9:16 | faces found | `fit: crop`, eased keyframe path following the dominant face | none |
| No face in clip | detector runs, nothing found | empty path, centre crop, `analysis.status: no_faces` | plain line |
| Detector cannot load | WASM or model missing | centre crop, `detector_unavailable`, notice | plain line |
| Already at aspect | 1920x1080 to 16:9 | `fit: none`, no crop, detector not loaded | none |
| Target wider than source | 1080x1920 to 16:9 or 1:1 | `fit: pad`, whole frame with bars | none |
| Manual | slider or drag | `mode: manual`, `manual_x`; wins at export | save error shown |
| Gaps / stray detection | missing frames, one outlier | camera holds | none |
| Cancel | user cancels | worker op cancelled, frames closed, crop unchanged | "Analysis cancelled" |
| Invalid crop body | bad aspect, unsorted path, > 2000 keyframes, NaN | refused | 422 |
| Discarded clip | PUT or DELETE | refused | 409 `CLIP_DISCARDED` |
| Foreign tenant | other Client, recording or clip | refused | 404 |

</intent-contract>

## Code Map

- `frontend/lib/clipping/reframe/cropPath.ts` -- crop format v1, `fitFor`, `cropRectForCentre`, `evaluateCropPath`, `cropCentreAt`, `cropRectAt`, `placementInOutput`, `displayedSize`, `parseClipCrop`.
- `frontend/lib/clipping/reframe/smoothing.ts` -- `planReframeSamples`, `choosePrimarySubjects`, `smoothCropPath`.
- `frontend/lib/clipping/reframe/detector.ts`, `mediapipeDetector.ts`, `originGuard.ts`, `analyzeReframe.ts` -- detector interface, MediaPipe implementation, same-origin guard, worker op body.
- `frontend/lib/clipping/worker/{protocol,handler,media.worker}.ts` -- op `analyze-reframe`.
- `frontend/lib/clipping/reframe/reframeApi.ts`, `reframeStore.ts` -- HTTP calls, status lines, shared overlay state.
- `frontend/components/clipping/reframe/{CropOverlay,ReframeControl}.tsx`, `frontend/components/clipping/ClipStudioWorkspace.tsx` -- UI and slot wiring.
- `backend/app/schemas/clip.py` (`ClipCropRequest`), `backend/app/services/clipping/reframe.py` (`store_crop`), `backend/app/routers/clips.py` (`PUT`/`DELETE .../crop`).
- `shared/fixtures/clipping/crop_path_cases.json` -- evaluation fixture for 31.9 and 31.13.
- `frontend/scripts/copy-reframe-assets.mjs`, `frontend/public/vendor/mediapipe/`, `frontend/proxy.ts` (matcher skips `vendor/`), `THIRD_PARTY_NOTICES.md`.

## Tasks & Acceptance

- [x] Crop maths and smoothing with tests (`__tests__/lib/clipping/reframe.test.ts`, `reframeFixture.test.ts`).
- [x] Server routes with tests (`backend/tests/routers/test_clip_crop_routes.py`).
- [x] Detector integration and worker op with fake detector tests (`reframeWorker.test.ts`); boundaries test extended.
- [x] UI via the workspace slots (`__tests__/components/clipping/Reframe.test.tsx`).
- [x] Real browser check with a temporary harness (deleted).

**Acceptance Criteria:**
- Given a clip and a target aspect, when reframe analysis runs in a worker, then sampled frames are analysed with the self-hosted detector, a smoothed path is stored on the clip, and a centre crop is used when no face is found.
- Given the computed crop, when the user disagrees, then a fixed position can be set with a preview overlay and the override wins at export.
- Given a source already at the target aspect, when analysed, then no crop is applied.
- Given the detector, when loaded, then it loads lazily only when reframe is used, from the app's own origin, and its absence degrades to a centre crop with a notice.

## Design Notes

See "Decisions and API Surface (Story 31.7)" in `epic-31-context.md` (detector comparison, crop shape, time base, smoothing constants, odd aspects, verification).

## Verification

Real browser (desktop app Chromium pane, `next dev`, Turbopack): a canvas-recorded VP8 WebM (no face) was analysed through the real worker. The detector loaded from `http://localhost:3107/vendor/mediapipe/...` (WASM and model fetches logged as same-origin by a temporary guard log), ran on all 5 sampled frames (`status: no_faces`, about 0.5 to 1.2 s including load), and MediaPipe's usage logger POST to its Google endpoint was refused by the guard. The page's resource list held only the app origin. Not verified: detection of a real face (no licensed face test asset), a production build route (no route mounts the worker until 31.12), a true module worker (Turbopack emits a classic worker).

## Auto Run Result

Status: done

Review (4 parallel reviewers: blind, edge case, verification gap, intent alignment). Fixed: server checks `fit` against source and aspect, refuses `manual_x` on pad or none, checks ascending times after rounding and stores with half-up rounding; detector closed when cancel lands during load; extra frames ignored; no video size is a plain `no_video_track` error; keyframe cap thins evenly and keeps the end; "more than one person" needs two faces in the same frame; `parseClipCrop` validates ranges, order and analysis; origin guard also covers importScripts, XMLHttpRequest, sendBeacon and WebSocket; copy script fails loudly and the redundant postinstall hook was dropped; saves run in order and always reach the workspace, pending slider saves are dropped by later actions and rebuilt from the latest clip, drafts are cleared on unsaved commits and lost pointer capture, status line set only after a successful save and changes at most every 10 percent, slider follows the playhead without per-frame renders, radio groups have arrow keys and one tab stop, one media worker per workspace; overlay crop memoised; next.config caching for the vendor folder; licence texts added. New tests: adapter conversion with mocked MediaPipe, production worker wiring, workspace composition, guard APIs, rotated source, cancel during load, ordered saves after unmount. Deferred with reasons in deferred-work.md (real face check, export and mount are 31.9 and 31.12, model card re-read, HTTP-level route tests, stale-path hint, upload from main thread, future CSP).
