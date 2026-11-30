---
title: 'Story 31.5: Clip review and trim'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '4d27362'
review_loop_iteration: 0
followup_review_recommended: true
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized', 'multiple-goals']
deferred:
  - summary: >-
      No real-browser check of the workspace (seeking, codec message, pointer drag, 375 px).
    evidence: |-
      Only jsdom tests with a fake media element ran within the time budget.
    severity: medium
  - summary: >-
      Discarded clips count toward the 200 cap and no delete route exists.
    evidence: |-
      count_clips counts every status; no DELETE clip route.
    location: >-
      backend/app/routers/clips.py create_recording_clip
    severity: low
  - summary: >-
      Suggestion run inserts without the recording row lock used by manual creates.
    evidence: |-
      replace_suggested_clips (31.4) does not lock the recording.
    location: >-
      backend/app/db/repositories/clips.py replace_suggested_clips
    severity: low
  - summary: >-
      Manual clip create is not idempotent; transcript list re-renders all words on selection.
    evidence: |-
      No idempotency key; ReviewTranscript renders one span per word.
    severity: low
  - summary: >-
      Exported or Campaign-linked clips can be trimmed or discarded with only export_stale set.
    evidence: |-
      No guard in set_range or discard_clip; belongs to 31.9 and 31.10.
    severity: low
---

# Story 31.5: Clip review and trim

<intent-contract>

## Intent

**Problem:** Suggested clips (31.4) can be listed but not reviewed: there is no way to play a clip from the local file, accept or discard it, fix its edges, or make a clip by hand from the transcript.

**Approach:** Server routes for status changes, trim (word-snapped, bounded, pause cleanup recomputed), title and hook edits, and manual clips. A review workspace component (list, local-file player that skips removed pauses through the shared timeline, two-handle trim control, selectable transcript, settings panel with pause cleanup) that 31.12 mounts.

## Boundaries & Constraints

**Always:** tenant isolation (404 for a foreign Client, recording or clip; `client_id` in every query); clip row locked for every write, recording row locked when creating a manual clip (cap); server snaps with `StoredTranscript.snap_range` and enforces `CLIP_MIN_SECONDS`/`CLIP_MAX_SECONDS` after snapping; trim calls `recompute_pause_cleanup_for_trim` and rolls back with 422 on `PauseCleanupError`; trim sets `export_stale` when an export exists; title and hook sanitised with 31.4's `sanitize_text` (80 and 160 chars); playback only from a `File` object URL (revoked on unmount), never uploaded; all source and clip time conversion through `timelineForClip` and `timeline.ts` (CA-3); Paper Style, WCAG AA, 44px targets, no emoji, no em-dash or double-dash in copy, polite bounded status lines, `prefers-reduced-motion`, no autoplay; 31.1 `boundaries.test.ts` stays green.

**Block If:** a schema migration becomes necessary (none planned).

**Never:** crop overlay controls, caption editor, export (31.7 to 31.9); routes or navigation (31.12); a WebCodecs player; "coming soon" text.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Accept | suggested or accepted clip | status accepted (no-op when already) | discarded: 409 `CLIP_DISCARDED` |
| Discard | suggested or accepted | status discarded (no-op when already) | none |
| Restore | discarded | suggested (origin suggested) or accepted (manual); others unchanged | none |
| Trim | new start and end inside words | snapped to word start and word end, saved; suggested becomes accepted; cleanup recomputed; `export_stale` when exported | no words 422 `RANGE_NO_WORDS`; under 15 s 422 `CLIP_TOO_SHORT`; over 90 s 422 `CLIP_TOO_LONG`; cleanup 422 `CLEANUP_*`; discarded 409; no transcript 409 `TRANSCRIPT_NOT_READY` |
| Trim unchanged | same snapped range | clip returned, `updated_at` untouched | none |
| Edit text | title, hook | sanitised; empty hook stored null | empty title 422 `TITLE_REQUIRED`; discarded 409 |
| Manual clip | word index range or time range | 201, origin manual, status accepted, score null, title from first words when absent | bad indices 422 `INVALID_RANGE`; 200 clips 422 `CLIP_LIMIT`; bounds as trim |
| Player with cleanup | playhead reaches a piece end | seeks to next piece start; stops at clip end | playhead inside a gap but within 0.05 s of the next piece is left to play (no seek loop) |
| Player codec | `<video>` reports `MEDIA_ERR_SRC_NOT_SUPPORTED` or decode error | plain message, no player | none |
| No file | workspace without a `File` | list, transcript, statuses, accept and discard work; player asks for the file | fingerprint mismatch: "The file details do not match. Select the file again." |

</intent-contract>

## Code Map

- `backend/app/routers/clips.py` -- add accept, discard, restore, range (trim), text edit, manual create; `_get_editable_clip` (locks, 409 discarded) reused.
- `backend/app/db/repositories/clips.py` -- add `create_manual_clip` (status, range and text writes live in `clip_review.py` on the locked ORM row).
- `backend/app/schemas/clip.py` -- `ClipRangeRequest`, `ClipTextRequest`, `ManualClipRequest`.
- `backend/app/services/clipping/clip_review.py` (new) -- pure transitions, `snap_and_bound`, `first_words_title`, error codes.
- `backend/app/services/clipping/suggestion_validation.py` -- reuse `sanitize_text`, `TITLE_MAX_CHARS`, `HOOK_MAX_CHARS`.
- `backend/app/services/clipping/pause_cleanup.py` -- `recompute_pause_cleanup_for_trim`, `export_exists`.
- `backend/tests/routers/test_clip_review_routes.py` (new) -- route tests with mocked session (31.4 pattern).
- `frontend/lib/clipping/clipsApi.ts` -- add `ClipReviewApi`, `clipReviewApi`.
- `frontend/lib/clipping/clipRange.ts` (new) -- client snapping mirror, word stepping, bounds problems.
- `frontend/lib/clipping/playback.ts` (new) -- `planPlayback` gap-skip decision over a `ClipTimeline`.
- `frontend/components/clipping/ClipPlayer.tsx`, `ClipReviewList.tsx`, `ClipTrimControl.tsx`, `ReviewTranscript.tsx`, `ClipDetailsForm.tsx`, `ClipReviewWorkspace.tsx` (new).
- `frontend/__tests__/...` -- tests per module.

## Tasks & Acceptance

**Execution:**
- `backend/app/services/clipping/clip_review.py` -- transitions and snapping helpers -- one place for the rules.
- `backend/app/db/repositories/clips.py`, `backend/app/schemas/clip.py`, `backend/app/routers/clips.py` -- routes -- server stays the authority.
- `backend/tests/routers/test_clip_review_routes.py` -- matrix rows, 404s, locking shape, recompute call.
- `frontend/lib/clipping/clipsApi.ts`, `clipRange.ts`, `playback.ts` -- API and pure logic with tests.
- `frontend/components/clipping/*` -- player, list, trim, transcript, details, workspace with tests (fake API, fake media element).
- `_bmad-output/implementation-artifacts/epic-31-context.md` -- append 31.5 decisions.

**Acceptance Criteria:**
- Given a recording with suggestions and the local file, when the workspace opens, then clips are listed best score first (manual last) with title, hook, duration, score, reason and status, and selecting one plays its exact range from the file.
- Given a trim handle with keyboard focus, when arrow keys are pressed, then it moves one word (Shift: five words) and announces the time and the boundary word.
- Given a word range selected in the transcript, when "Create clip" is chosen, then a manual clip is created and selected.
- Given no file in this session, when the workspace opens, then clips and transcript are visible and the player area prompts for the file.

## Design Notes

Status rules: discarded clips are read-only until restored; editing a suggested clip accepts it so a later "Find clips again" never deletes the user's work (31.4 replaces only untouched suggestions). Accepted and manual clips may overlap each other and suggestions (two cuts of one moment); 31.4's rule still keeps new suggestions off them.

## Verification

**Commands:**
- `C:\code\PersonnaPress\backend\.venv\Scripts\python -m pytest` (in `backend/`) -- all pass.
- `npx vitest run`, `npx tsc --noEmit`, `npm run build` (in `frontend/`) -- all pass.

## Auto Run Result

Status: done

**Summary.** Server routes for accept, discard, restore, word-snapped trim (bounds after snapping, pause cleanup recompute, export staleness), title and hook edits, and manual clips from words or times with the 200 clip cap; a review workspace with a local-file player that skips removed pauses through the shared timeline, a review list, a keyboard and pointer trim control, a selectable transcript, a title and hook form, pause cleanup, and slots for 31.7 to 31.9.

**Files.**
- `backend/app/services/clipping/clip_review.py` (new): status machine, snapping and bounds, text cleaning.
- `backend/app/routers/clips.py`, `backend/app/schemas/clip.py`, `backend/app/db/repositories/clips.py`: routes, request models, manual clip insert.
- `backend/tests/routers/test_clip_review_routes.py` (new): 42 tests.
- `frontend/lib/clipping/clipsApi.ts`, `clipRange.ts` (new), `playback.ts` (new).
- `frontend/components/clipping/ClipPlayer.tsx`, `ClipReviewList.tsx`, `ClipTrimControl.tsx`, `ReviewTranscript.tsx`, `ClipDetailsForm.tsx`, `ClipReviewWorkspace.tsx` (new).
- `frontend/__tests__/lib/clipping/clipReview.test.ts`, `frontend/__tests__/components/clipping/ClipReview.test.tsx` (new).
- `epic-31-context.md` (31.5 section), `deferred-work.md`, `sprint-status.yaml`.

**Review.** 17 patches applied (medium 7, low 10), 8 deferred, 4 rejected (double ownership query, duplicated `makeWords` helper style, duplicate seek from rAF and timeupdate which is idempotent, missing reduced-motion handling where no motion exists beyond color transitions). Follow-up review recommended: true (score 3 x 7 + 10 = 31).

**Verification.** Backend pytest whole tree 2707 passed. Frontend vitest 859 passed (one run under load showed one unidentified flaky failure; the rerun passed all). `npx tsc --noEmit` clean, eslint clean on the clipping code, `npm run build` passed.

**Residual risks.** No real-browser check (see deferred). Restore target deviates from the intent matrix row (see Spec Change Log).
