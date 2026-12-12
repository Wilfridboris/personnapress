---
title: 'Batch 14: Clip studio (s41, s42)'
type: 'feature'
created: '2026-12-12'
status: 'done'
baseline_revision: 'cfc7ea3'
baseline_commit: 'cfc7ea3'
review_loop_iteration: 0
stories: ['34-41', '34-42']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b13-plan-my-week.md'
warnings: ['three implementers in parallel on disjoint files: A (backend restore), B (s41 stepper and page), C (s42 controls, file banner, list)', 'no migration', 's41 is a human checkpoint: Boris browser sign-off', 'boundary test: no http(s):// text in any clipping file; no file outside the Clips area may mention lib/clipping or components/clipping']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The recording page stacks about twelve panels. Transcribe and Find clips are two manual clicks, the Campaign action is hidden until an export exists, the recording file lives only in memory (lost on reload, and reframe and export ask for it with no picker of their own), many controls are disabled without a reason, and Keep changes nothing visible in the list.

**Approach:** A six-step stepper with one emphasised next action: 1 Prepare, 2 Transcribe and find clips (one button runs both), 3 Pick clips, 4 Edit (tabs Trim, Clean up, Reframe, Captions), 5 Export, 6 Post (visible from the start). One sticky banner with a picker whenever the file is needed, which also reopens a remembered file handle where the browser allows. A one-line reason next to every disabled control. Kept clips group at the top; discard shows an Undo toast that returns the clip to its previous status. Recording, clip and export statuses use StatusBadge.

## Boundaries & Constraints

**Always:**
- Kit only: Button (`disabledReason`, `loading`), StatusBadge (`domain="recording"`, `"clip"`, `"export"`), Tabs, InlineAlert, PageHeader, Toast with Undo (kit 4.8, 10 s). Labels from kit 2.5.
- Copy: no em-dash or double dash, no exclamation marks, no emoji, sentence case, lucide-react icons only, brand PersonnaPress. "Keep" and "Kept", never "Accept".
- Boundary rules in `__tests__/lib/clipping/boundaries.test.ts` stay green: no `http://` or `https://` text in any clipping file (comments included); nothing outside `lib/clipping/`, `components/clipping/` and `app/**/clips/**` mentions those paths; mediabunny and mediapipe import rules unchanged.
- No migration, no new dependency (IndexedDB through the browser API directly), no `npm run build`, no git stash. Never print or grep `backend/.env`.
- Existing plan gates and refusal copy for transcription and find clips stay (`limitRefusal`, "See plans").

**Ask First:** cloud export, any change to suggestion scoring or replacement, storing anything other than the file handle.

**Never:** storing the video bytes in the browser; uploading the source video; changing what Find clips again replaces.

### Backend (implementer A)

- `POST /clients/{c}/recordings/{r}/clips/{id}/restore` accepts an optional body `{"to": "suggested" | "accepted"}`; default stays `accepted` (shipped behaviour). `to: "suggested"` is allowed only for a discarded clip and sets it back to `suggested` (the Undo path). Tenant checks unchanged. Update the docstring in `services/clipping/clip_review.py` (Undo returns to the previous status; a later Restore still keeps the clip). Tests.

### s41 stepper and page (implementer B)

- `RecordingPage.tsx`: six steps in an `<ol>` with `aria-current="step"` on the current step; every step heading visible and reachable; the current step decides which single primary action is emphasised (one `Button variant="primary"` on the page at a time).
  - Current step: no audio yet → 1; audio ready, transcribing, or suggestions not yet found or running → 2; clips exist and none selected → 3; a clip selected → 4 (the user can move between 3, 4, 5, 6 by clicking a step); 5 and 6 are reached from 4 ("Next: Export", "Next: Post").
  - Step 2: one button "Transcribe and find clips". It starts transcription, then starts find clips automatically when transcription ends (existing endpoints in sequence, guarded against a double start; skipped when the suggestion allowance is used up, with the shipped refusal line). A transcribed recording with no run yet shows "Find clips" in step 2. Progress lines from the shipped status components.
  - Step 3: the clip list (C's ClipReviewList) and player.
  - Step 4: kit Tabs "Trim", "Clean up", "Reframe", "Captions" around the shipped controls (Trim includes title and hook; panels stay mounted).
  - Step 5: the export panel with export StatusBadge (Exporting, Exported, Export failed).
  - Step 6 "Post": visible from the start. With no export: "Export the clip first." and a link to step 5. With an export: "Make a Campaign from this clip" (the shipped `ClipCampaignAction`, lifted out of the export panel). A clip in a Campaign shows "In a Campaign: {title}" linking to it (kit 2.5).
- Recording StatusBadge in the PageHeader via `recordingDisplayStatus`; `font-serif` replaced by `font-display`.
- Discard in the workspace shows the toast "Clip discarded." with Undo (calls restore with the clip's previous status); Keep and Restore keep the status-line notice.
- Renders C's file banner (below) at the top of the workspace, sticky.
- Migrates the raw buttons in B's files to Button. Fixes the known ClipStudioWorkspace flake (import the module once at the top of the test, or a longer timeout).

### s42 controls, file banner and list (implementer C)

- File handle store (new `lib/clipping/fileHandles.ts`): where `window.showOpenFilePicker` exists, the picker uses it and stores the `FileSystemFileHandle` per recording id in IndexedDB (database `pp-clipping`, store `handles`); `reopen(recordingId)` calls `queryPermission`/`requestPermission({mode:"read"})` on a user click and returns the File; `forget(recordingId)` on recording delete. Elsewhere, a plain `<input type=file>`. Update the `sessionFiles.ts` comment (handle only, never the bytes). The fingerprint check stays: a reopened file that does not match shows the shipped mismatch message.
- `FileNeededBanner` (new, in `components/clipping/`): one sticky banner when the step in view needs the file (preview, reframe analysis, export) and none is loaded: "This step needs the recording file." with "Reopen {name}" (when a handle is stored) or "Choose the file". The per-control "Select the recording file..." texts become the disabled reason pointing at the banner. Exposes props for B to place it.
- A one-line reason next to every disabled control in C's files via Button `disabledReason` (for example "Save is off until you change the range.", "Analyse faces needs the recording file.", "Discarded clips cannot be edited.").
- `ClipReviewList.tsx`: StatusBadge clip domain (To review, Kept, Discarded) through a new `clipDisplayStatus` helper; groups "Kept" at the top, then "To review", then "Discarded", each with a heading and count; Keep, Discard, Restore as Button.
- `lib/status.ts`: `clipDisplayStatus(status)` and `exportDisplayStatus(clip, running)`; tests.
- `lib/clipping/clipsApi.ts`: `restore(…, to?)`; grouped sort helper.
- Migrates the raw buttons in C's files to Button.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Transcribed recording, clips found | page load | step 3 current, only its primary action emphasised | N/A |
| Audio ready | click "Transcribe and find clips" | transcription runs, then find clips starts by itself | shipped refusal lines |
| Allowance used up | transcription ends | no find-clips start; refusal line with "See plans" | N/A |
| No export | step 6 | "Export the clip first." | N/A |
| Exported clip | step 6 | "Make a Campaign from this clip" | N/A |
| Reload on Edit, Chrome | handle stored | banner "Reopen {name}", one click, permission, file back | permission denied: picker |
| Reload, Firefox | no handle API | banner "Choose the file" | mismatch message |
| Keep a clip | list | clip moves to the Kept group at the top | refusal notice |
| Discard a To review clip, Undo | within 10 s | back to To review | refusal toast |
| Disabled control | any | one-line reason shown next to it | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/clipping/library/RecordingPage.tsx` -- 3-step stage today (`recordingStage`, `lib/clipping/library.ts:12-24`), meta line without badge 147-161, `font-serif` 196.
- `frontend/components/clipping/ClipStudioWorkspace.tsx` -- slots for overlay, settings, actions.
- `frontend/components/clipping/ClipReviewWorkspace.tsx` -- 3-column grid 303, `changeStatus` 234-251, file picker 372-426, edit stack 432-460.
- `frontend/components/clipping/TranscriptionStatus.tsx`, `ClipSuggestionStatus.tsx` -- start, poll, `onTranscribed` (also fires on load), `onComplete`.
- `frontend/components/clipping/export/ClipExportPanel.tsx`, `ClipCampaignAction.tsx` (mounted only when exported, 396-404).
- `frontend/lib/clipping/sessionFiles.ts` -- in-memory Map; `ClipsLibrary.tsx:131,315`.
- `frontend/components/clipping/ClipReviewList.tsx` -- label map 18-22, actions 77-115.
- Disabled controls: ClipDetailsForm, ClipPlayer, ClipTrimControl, PauseCleanupControl, reframe/ReframeControl (349 `!file`), ReviewTranscript, TranscriptView, ClippingUsage, OpenRecording.
- `frontend/lib/status.ts` -- `STATUS_CONFIG.clip/export/recording`, `recordingDisplayStatus` 267-281.
- `backend/app/routers/clips.py:457` restore; `backend/app/services/clipping/clip_review.py:83-89`.

## Tasks & Acceptance

**Execution:**
- [x] A: restore `to` body, docstring, tests.
- [x] B: stepper, chained step 2, tabs, export and Post steps, recording badge, discard Undo toast, banner placement, Button migration in B's files, flake fix, tests.
- [x] C: file handle store, FileNeededBanner, disabled reasons, grouped list with badges, status helpers, clipsApi restore, Button migration in C's files, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**File ownership:** A owns `backend/**`. B owns `library/RecordingPage.tsx`, `ClipStudioWorkspace.tsx`, `ClipReviewWorkspace.tsx`, `TranscriptionStatus.tsx`, `ClipSuggestionStatus.tsx`, `OpenRecording.tsx`, `export/ClipExportPanel.tsx`, `export/ClipCampaignAction.tsx`, `lib/clipping/library.ts`, and new step files it creates. C owns `ClipReviewList.tsx`, `ClipDetailsForm.tsx`, `ClipPlayer.tsx`, `ClipTrimControl.tsx`, `PauseCleanupControl.tsx`, `reframe/ReframeControl.tsx`, `captions/CaptionControl.tsx`, `ReviewTranscript.tsx`, `TranscriptView.tsx`, `ClippingUsage.tsx`, `ClippingCapabilityMessage.tsx`, `library/ClipsLibrary.tsx`, `lib/clipping/sessionFiles.ts`, `lib/clipping/clipsApi.ts`, `lib/status.ts`, new `lib/clipping/fileHandles.ts` and `FileNeededBanner.tsx`. Each owns its tests. B uses C's exports (`FileNeededBanner`, `clipDisplayStatus`, `exportDisplayStatus`, `reviewApi.restore(…, to)`) by the names above; until they land, B reads them defensively and C keeps existing props working.

**Acceptance Criteria:**
- Given a transcribed recording, when the page loads, then step 3 is current and only its primary action is emphasised.
- Given no export yet, when the user views step 6, then it reads "Export the clip first".
- Given a reload on the Edit step, when the file is needed, then the sticky banner offers the picker and, where supported, reopens the remembered file after permission.
- Given the user keeps a clip, when the list renders, then it appears in the Kept group at the top.

## Design Notes

- **Undo returns the previous status** (Boris): a discarded To review clip goes back to To review; Restore from the Discarded group later still makes it Kept, so a restored clip is never deleted by a new run.
- **Remember the file handle** (Boris): only the handle, per recording, in this browser; never the video bytes; forgotten when the recording is deleted. Supersedes the earlier "never persisted" note for the handle only.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Manual checks (Boris sign-off, s41 checkpoint):**
- A new recording through all six steps in Chrome; a reload on Edit with Reopen; the same in Firefox with the picker; discard and Undo; 375 px.

## Design Notes (build)

- Steps: the automatic step is null while clips and suggestion status load ("Loading the clips."); a step the user chose is dropped only when the automatic step moves past it. Steps 3 to 6 before a transcript point to Prepare or Transcribe. The chosen clip lives in `?clip=`, so a reload returns to Edit with the banner offering Reopen.
- "Transcribe and find clips" intent is kept per recording in sessionStorage (`personnapress.clipChain.{id}`), set only after the start succeeds and cleared on refusal or failure.
- Undo to To review: the backend restores `suggested` only for an untouched suggestion (`updated_at == created_at` plus no stored edits, export or Campaign; discard no longer bumps `updated_at` for such a clip); anything else comes back Kept, so user work is never deleted by a new run.
- File handles: IndexedDB `pp-clipping/handles`, key `sha256(account email):recordingId` (no user id reaches the browser; the hash stays local); nothing offered when the user cannot be read; forgotten on recording delete; a mismatched reopen is forgotten.
- Pickers never call `click()` after an await; they ask the user to click again.

## Review Triage Log

Three reviews (blind, edge-case hunter, acceptance auditor). About 45 findings patched, 0 deferred, 3 rejected:
- Rejected: hide resting reasons until the user acts (the spec requires a reason next to every disabled control); migrate caption and reframe radio and switch buttons to Button (choice controls, allowed by the guard); stepper items as Button (navigation, not actions).
- Main patches: Undo never demotes an edited clip; step jumps and the Post loop; chain survives reload; `?clip=`; picker fallback without lost activation; handles scoped to the user and IndexedDB connection leak; reasons on every remaining disabled control; live region for banner notes; focus by `data-clip-id`; toast names the clip and Undo reports what happened; Campaign title through TanStack Query with a gone state; heading levels; tests for mismatch forget, OpenRecording remember, delete forget, Keep refusal, export badge during a run.

## Verification Results

- Backend: 4705 passed, 51 skipped.
- `npx tsc --noEmit`: clean.
- `npx vitest run`: 205 files, 3096 tests passed.
- eslint on touched source files: one error, `ClippingUsage.tsx` set-state-in-effect, present at baseline.
- Copy scan of added strings: no em-dash, double dash, exclamation mark, "draft" or "Accept".
- Not done: browser checks (Boris s41 checkpoint).
