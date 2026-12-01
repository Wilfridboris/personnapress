---
title: 'Story 31.6: Pause cleanup'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: 'eaad26a1235c8aa0c99be9cbf6edaf16f3743aa3'
review_loop_iteration: 0
followup_review_recommended: true
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized']
deferred:
  - summary: >-
      A cleanup change during an export can be lost when the export job finishes.
    evidence: |-
      export_stale is set while export_state is exporting; the 31.9/31.13 job does not exist yet and must keep the flag when the clip changed after it started.
    location: >-
      backend/app/services/clipping/pause_cleanup.py _store
    severity: medium
  - summary: >-
      No trim route calls recompute_pause_cleanup_for_trim yet (Story 31.5).
    evidence: |-
      The service function and its tests exist; the trim route is 31.5 scope.
    severity: medium
  - summary: >-
      No HTTP-level or PostgreSQL test for the pause cleanup routes.
    evidence: |-
      Same pattern as 31.2 to 31.4: direct route calls with a mocked session.
    severity: low
---

# Story 31.6: Pause cleanup

<intent-contract>

## Intent

**Problem:** Clips keep every long pause of the speaker, so they feel slow; there is no way to tighten them.

**Approach:** A pure server function turns the transcript words inside a clip's range into keep-segments (gaps above a threshold removed, padding kept, stretched Whisper word ends corrected), stored on the clip with its threshold; routes enable/update and disable it; one service function recomputes it when 31.5 changes the trim. The frontend turns a stored clip into a `ClipTimeline` through the existing `buildClipTimeline` (CA-3) and gets API calls plus an unmounted control. One JSON fixture read by pytest and vitest proves both sides agree.

## Boundaries & Constraints

**Always:** tenant isolation (404 for foreign Client, recording or clip, `client_id` in every query); discarded clip edits are 409 `CLIP_DISCARDED`; all constants in `clipping_limits.py`; times rounded to whole microseconds exactly like `roundTime` (half up, computed in integer microseconds); segments ordered, non-overlapping, inside the trim; never cut inside a word; any change to `keep_segments`/`pause_threshold` sets `export_stale` when an export exists (`export_state` in `exported`/`exporting` or `video_media_item_id` set); Paper Style, 44px targets, polite bounded status line, no emoji, no em-dash or double-dash, WCAG AA; `boundaries.test.ts` stays green.

**Block If:** none expected.

**Never:** a second source-to-clip mapping in the frontend; review/trim UI or the trim route (31.5); mounting the control on a page (31.12); a migration (columns exist).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| No pauses | gaps all <= threshold | one segment covering the range (leading/trailing silence under threshold kept) | none |
| One long pause | gap 2 s, threshold 0.6 | two segments, cut at word end + padding and next start - padding | none |
| Edge silence | silence > threshold at start or end | trimmed to padding before first / after last word | none |
| Stretched end | word end 3 s past its start before a pause | effective end capped at start + max word duration and at next start | none |
| Overlap / equal times | next start <= previous end | no gap, no cut, never negative | none |
| Removed piece tiny | gap - 2 x padding < minimum cut | no cut (segments merged) | none |
| Too short | kept < 15 s (CLIP_MIN_SECONDS) | refused | 422 `CLEANUP_TOO_SHORT`, plain message, clip unchanged |
| No words | no word in range | no change | 422 `CLEANUP_NO_WORDS`, plain message |
| Threshold out of bounds | 0.1 or 3.5 | refused | 422 (validation) |
| Disable | DELETE | `keep_segments` and `pause_threshold` null | none |
| Trim change (31.5) | cleanup on | recomputed for the new range, same threshold | raises `PauseCleanupError` (31.5 maps to 422) |
| Trim change (31.5) | cleanup off | `keep_segments` stays null | none |
| Foreign tenant | other user's Client/recording/clip | 404 | none |

</intent-contract>

## Code Map

- `backend/app/services/transcription/store.py` -- `StoredTranscript.word_range`, `starts`, `ends` (read only).
- `backend/app/db/repositories/source_transcripts.py` -- `load_transcript(db, client_id, recording_id)`.
- `backend/app/db/repositories/clips.py:19` -- `get_clip(..., for_update=True)`.
- `backend/app/routers/clips.py` -- add routes; reuse `_get_owned_recording`, `_error`, `_CLIP_NOT_FOUND`.
- `backend/app/schemas/clip.py` -- `ClipResponse` gains `effective_duration_seconds`, `removed_seconds`; new `PauseCleanupRequest`.
- `backend/app/services/clipping_limits.py` -- pause constants next to `CLIP_MIN_SECONDS`.
- `frontend/lib/clipping/timeline.ts` -- `buildClipTimeline` (the only mapping; read only).
- `frontend/lib/clipping/clipsApi.ts` -- add API calls and fields.
- `frontend/components/clipping/ClipSuggestionStatus.tsx` -- status line and Paper Style pattern to mirror.
- `backend/tests/routers/test_clips_router.py` -- patch-based route test pattern (`R`, `C` prefixes).

## Tasks & Acceptance

**Execution:**
- `backend/app/services/clipping_limits.py` -- pause constants.
- `backend/app/services/clipping/pause_cleanup.py` -- pure `compute_keep_segments`, `effective_duration_seconds`, `round_time`; async `enable_pause_cleanup`, `disable_pause_cleanup`, `recompute_pause_cleanup_for_trim`; `PauseCleanupError`.
- `backend/app/schemas/clip.py`, `backend/app/routers/clips.py` -- request model, computed fields, `PUT` and `DELETE .../clips/{clip_id}/pause-cleanup`.
- `shared/fixtures/clipping/pause_cleanup_cases.json` -- shared cases.
- `backend/tests/services/test_pause_cleanup.py`, `backend/tests/routers/test_clips_router.py` -- unit, fixture and route tests.
- `frontend/lib/clipping/clipTimeline.ts`, `frontend/lib/clipping/clipsApi.ts`, `frontend/components/clipping/PauseCleanupControl.tsx` -- timeline from a clip, API, control.
- `frontend/__tests__/lib/clipping/pauseCleanupFixture.test.ts`, `frontend/__tests__/components/clipping/PauseCleanupControl.test.tsx` -- fixture agreement and control tests.

**Acceptance Criteria:**
- Given a clip with words, when PUT pause-cleanup with a threshold, then the response clip has `keep_segments`, `pause_threshold`, `effective_duration_seconds` equal to the sum of segments and `removed_seconds` equal to trim length minus that.
- Given the shared fixture, when pytest and vitest run, then server keep-segments equal the expected ones and `buildClipTimeline` over them gives the expected duration and source-to-clip pairs.
- Given an exported clip, when cleanup changes, then `export_stale` is true.
- Given a discarded clip, when PUT or DELETE, then 409 `CLIP_DISCARDED`.

## Design Notes

Algorithm (integer microseconds): words in range sorted by start; each clamped to the range; effective end = min(end, start + `PAUSE_MAX_WORD_SECONDS`, next start), never below start. Leading gap = first start - clip start, gaps between words = next start - effective end, trailing gap = clip end - last effective end. A gap is cut when it is longer than the threshold and the removed part (gap minus padding on each speech side) is at least `PAUSE_MIN_CUT_SECONDS`; edge gaps keep padding on the speech side only. Segment bounds are therefore word edges plus or minus padding, never inside a word.

## Verification

**Commands:**
- `backend: C:\code\PersonnaPress\backend\.venv\Scripts\python -m pytest -q` -- expected: all pass (2603 + new).
- `frontend: npx vitest run`, `npx tsc --noEmit`, `npm run build` -- expected: green (807 + new).

## Auto Run Result

Status: done

- Summary: pure keep-segment computation from word timings (threshold, padding, stretched-end cap, edge silence, minimum cut, microsecond rounding identical to `roundTime`, minimum kept duration), stored on the clip with its threshold, export staleness, a trim recompute function for 31.5, PUT and DELETE routes with effective and removed seconds, `timelineForClip` over `buildClipTimeline`, API calls, an unmounted control, and one shared fixture read by pytest and vitest.
- Files: backend `app/services/clipping/{pause_cleanup,clip_time,__init__}.py`, `app/services/clipping_limits.py`, `app/schemas/clip.py`, `app/routers/clips.py`; tests `tests/services/test_pause_cleanup.py`, `tests/routers/test_clips_router.py`; frontend `lib/clipping/{clipTimeline,clipsApi,index}.ts`, `components/clipping/PauseCleanupControl.tsx`, tests `__tests__/lib/clipping/pauseCleanupFixture.test.ts`, `__tests__/components/clipping/PauseCleanupControl.test.tsx`; shared `shared/fixtures/clipping/pause_cleanup_cases.json`.
- Review: 20 patches (0 high, 3 medium, 17 low), 3 deferred (also in `deferred-work.md`), 5 rejected. Follow-up review recommended: true (score 3 x 3 + 17 = 26).
- Verification: backend pytest whole tree 2665 passed, 0 failed (was 2603); frontend vitest 834 passed, 0 failed (was 807); `npx tsc --noEmit` clean; eslint on changed files clean; `npm run build` passed.
- Residual risks: no HTTP or PostgreSQL run; the algorithm is untested on real Whisper transcripts; the 1.2 s word cap is a heuristic.
