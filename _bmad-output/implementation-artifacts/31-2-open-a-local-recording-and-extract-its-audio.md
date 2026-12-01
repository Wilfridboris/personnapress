---
title: 'Story 31.2: Open a local recording and extract its audio'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: '881c34d1263cd162bf3060022241508394f7e12a'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics-video-clipping.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      A browser PUT still in flight can re-create an audio object after abandon or delete; no orphan-prefix sweep exists.
    evidence: |-
      Signed upload URLs stay valid for 2 hours; abandon and DELETE remove the prefix but cannot revoke the URL.
    location: >-
      backend/app/workers/recording_cleanup.py
    severity: medium
  - summary: >-
      The WAV fallback holds every part of a long recording in the worker until upload (about 460 MB for 4 hours).
    evidence: |-
      extractAudio returns all parts at once; Opus (normal path) is about 1.8 MB per 10 minutes.
    location: >-
      frontend/lib/clipping/audioExtract.ts
    severity: medium
  - summary: >-
      Live Supabase signed upload, object info shape, and bucket limit enforcement are not exercised.
    evidence: |-
      Storage helpers are tested against a fake httpx client only; no live storage calls were allowed.
    location: >-
      backend/app/integrations/supabase_storage.py
    severity: medium
  - summary: >-
      31.1 deferrals still open: computeDuration on cue-less WebM and MKV, and real large, MOV, WebM, MKV, rotated recordings.
    evidence: |-
      The 31.2 browser check used a generated 25 second MP4.
    severity: medium
  - summary: >-
      Resume re-extracts and re-sends parts whose Opus byte size differs between runs.
    evidence: |-
      _same_plan keeps a confirmation only when start, length, and byte size match.
    location: >-
      backend/app/routers/recordings.py
    severity: low
  - summary: >-
      Client deletion removes each recording's audio prefix sequentially inside the request.
    evidence: |-
      Up to 500 recordings per client; one list-and-delete round trip set each.
    location: >-
      backend/app/routers/clients.py
    severity: low
  - summary: >-
      No HTTP-level or PostgreSQL test for the recordings router and sweep SQL.
    evidence: |-
      Tests call route functions with mocked sessions; sweep predicates are checked by compiling SQL.
    severity: low
  - summary: >-
      Upsert signed URLs allow replacing a confirmed part within 2 hours; complete re-checks, 31.3 should check size again.
    evidence: |-
      create_signed_upload_url uses x-upsert so a failed part can be re-sent.
    location: >-
      backend/app/integrations/supabase_storage.py
    severity: low
---

<intent-contract>

## Intent

**Problem:** A user must be able to pick a long local recording for a Client, have it checked and registered by metadata only, and have only its audio prepared (mono speech format, split under OpenAI's per-file limit with exact offsets) and uploaded privately, so Story 31.3 can transcribe it. Returning users reopen the same recording by re-selecting the file.

**Approach:** Backend: a `source_recordings` table with a state machine, a client-scoped router (create from probe, get, list, fingerprint match, signed upload targets per audio part, confirm part, mark audio ready, delete), limits in one config module, a private Supabase bucket written only through server-chosen signed upload paths, and a cleanup sweep. Browser: in `frontend/lib/clipping/` a sampled-bytes fingerprint, per-file open decision from the probe's decodable flags, a worker `extract-audio` operation that resamples to 16 kHz mono and encodes fixed-length parts (Opus in WebM, WAV fallback), a resumable part uploader, an orchestrator, and a minimal Paper Style open-recording component.

## Boundaries & Constraints

**Always:** Tenant isolation on every route (404 for a recording or client the caller does not own) and in every storage path (`{client_id}/{recording_id}/part-NNN.ext`, chosen by the server); the video file never leaves the browser; status never stuck (sweep moves stale `created` and `audio_uploading` rows to `failed` and deletes their audio); limits only from `app/services/clipping_limits.py`; audio parts under 25 MB (OpenAI limit) with a safety margin; part offsets exact in samples; plain copy, no emoji, em-dash or double-dash; 44px targets; `aria-live="polite"` status line; 31.1 boundary rules stay green.

**Block If:** none (no human available; decisions recorded below).

**Never:** No transcription (31.3), no Clips page or navigation (31.12), no transcript display, no plan tiers (31.11 plugs into the limits hook), no change to `alembic/env.py`, no live storage or OpenAI calls in tests.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Open valid file | MP4 with decodable AAC, under limit | fingerprint, probe, match or create row, extract, upload parts, audio_ready | n/a |
| No audio | probe hasAudio false | rejected before any network call | plain message |
| Undecodable audio | audioDecodable false | rejected | plain message |
| Over limit | duration > max | rejected in browser and 422 on create | plain message |
| Returning user, same file | fingerprint matches an existing row | existing recording reopened, upload skipped if audio ready, resumed if partial | n/a |
| Same name, different content | fingerprint differs, a row with same file name and size exists | new recording; message explains the file differs | n/a |
| Cancel | abort during extract or upload | worker op cancelled, in-flight upload aborted, row marked failed server-side | `aborted` |
| Confirm wrong object | size over limit or wrong content type | 422, object deleted | plain message |
| Other tenant | foreign client or recording id | 404 | n/a |
| Stale upload | audio_uploading older than window | sweep: failed, audio deleted | logged |

</intent-contract>

## Code Map

- `backend/app/db/repositories/models.py` -- add `SourceRecording` (pattern: `MediaItem`).
- `backend/alembic/versions/` -- new migration after `d3b8f61a2c47`.
- `backend/app/routers/recordings.py` -- new router, ownership as `images._get_owned_client` but 404 for foreign; register in `app/main.py`.
- `backend/app/integrations/supabase_storage.py` -- add `create_signed_upload_url`, `object_info`, private bucket ensure with size and MIME limits.
- `backend/app/services/clipping_limits.py` -- limits config and `get_clipping_limits(user)` hook for 31.11.
- `backend/app/workers/cleanup.py`, `backend/app/scheduler/scheduler.py` -- recording audio sweep; account deletion removes recordings.
- `frontend/lib/clipping/engine.ts` -- `EngineAudioSample.readMono()`; optional adapter `audioEncoder`.
- `frontend/lib/clipping/mediabunnyAdapter.ts` -- implement `readMono` and Opus/WebM part writer (only Mediabunny importer).
- `frontend/lib/clipping/{fingerprint,openDecision,audioExtract,wav,recordingsApi,audioUpload,openRecording}.ts` -- new modules.
- `frontend/lib/clipping/worker/{protocol,handler}.ts` -- `extract-audio` op.
- `frontend/components/clipping/OpenRecording.tsx` -- open-recording flow UI.
- Tests: `backend/tests/routers/test_recordings.py`, `backend/tests/workers/test_recording_cleanup.py`, `frontend/__tests__/lib/clipping/*`, `frontend/__tests__/components/OpenRecording.test.tsx`.

## Tasks & Acceptance

**Execution:**
- backend model, migration, limits, storage helpers, router, sweep, tests.
- frontend fingerprint, open decision, resampler and part splitter, WAV writer, Opus writer in adapter, worker op, API client, uploader, orchestrator, component, tests.
- `epic-31-context.md` -- append the Story 31.2 section.

**Acceptance Criteria:**
- Given the open-recording component for a Client, when a user selects a video, then it is fingerprinted and probed, a `source_recordings` row is created from metadata only, and nothing else leaves the browser before extraction.
- Given a file with no audio, undecodable audio, or over the duration limit, when selected, then it is rejected with a plain message.
- Given a valid file, when extraction runs in the worker, then audio is 16 kHz mono in fixed 600 s parts, each under the size limit, uploaded with progress and cancel, and the recording becomes `audio_ready`.
- Given a returning user, when the same file is selected, then the existing recording is reopened; a different file with the same name is explained.
- Given audio parts, when the retention window passes (or 31.3 calls the deletion path after transcription), then the sweep deletes them.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 29 (high 1, medium 12, low 16)
- defer: 8 (high 0, medium 4, low 4)
- reject: 6 (high 0, medium 0, low 6)
- addressed_findings:
  - `[high]` `[patch]` A changed plan deleted stored parts, then a signing failure rolled back and left confirmed parts with no objects: the cleared bookkeeping is committed before signing, and `complete` re-checks every object.
  - `[medium]` `[patch]` `release_recording_audio` cleared parts even when the storage delete failed, so the leftover sweep could never run: `delete_audio_objects` re-lists and reports; parts are kept (unconfirmed) when objects remain.
  - `[medium]` `[patch]` A plan far shorter than the recording was accepted: lower coverage bound added; extraction pads trailing silence to the probed duration.
  - `[medium]` `[patch]` A part replaced or removed after confirm could reach `audio_ready`: `complete` re-checks size and type of every object and unconfirms bad ones (409).
  - `[medium]` `[patch]` The sweep lost its row locks after the first commit: ids first, then each row re-selected `FOR UPDATE SKIP LOCKED` in its own transaction; the id is captured before the try.
  - `[medium]` `[patch]` `PartSplitter` copied the 30 s window on every block: chunk queue, one copy per part.
  - `[medium]` `[patch]` A timestamp jump allocated one huge silence buffer: silence is written in 10 s chunks.
  - `[medium]` `[patch]` Upload ignored parts added by a target refresh: the loop follows the latest targets.
  - `[medium]` `[patch]` A stalled PUT hung forever: 15 minute XHR timeout, then retry.
  - `[medium]` `[patch]` `DELETE` removed audio before the row commit: row first, then audio.
  - `[medium]` `[patch]` Account-deletion audio and sweep predicates were untested: order test for `_phase2_delete`, SQLite test for `_recording_audio_keys`, compiled-SQL test of the three sweep phases.
  - `[medium]` `[patch]` The UI stayed busy when Cancel landed after completion: the finished result is shown.
  - `[medium]` `[patch]` `recordingsApi` paths and `xhrPutBlob` status, timeout, and abort mapping were untested: added.
  - `[low]` `[patch]` `InvalidTransitionError` became a 500: mapped to 409 `RECORDING_STATE_CONFLICT`.
  - `[low]` `[patch]` Bucket cache ignored the size limit and the docstring was wrong: cache keyed by settings, docstring corrected; signing runs concurrently.
  - `[low]` `[patch]` The Opus writer leaked when `finish` failed: output cancelled on failure.
  - `[low]` `[patch]` File names over 255 characters failed validation: shortened on the client, extension kept.
  - `[low]` `[patch]` A cancel right after the row was created, or a failed extraction, left the row in progress: both abandon it now.
  - `[low]` `[patch]` The worker ref kept a terminated worker after unmount: cleared.
  - `[low]` `[patch]` Copy said "your plan" before plans exist: it now names the limit.
  - `[low]` `[patch]` The memory note understated WAV memory: corrected.
  - `[low]` `[patch]` Server refusals after the upload started lost their message: kept as the `upload_failed` message.
  - `[low]` `[patch]` Small timestamp gaps could accumulate drift: gaps are measured against samples written; drift test added.
  - `[low]` `[patch]` Tests did not check the `upload_failed` code or the commit-then-audio order on client delete: added.
  - `[low]` `[patch]` The retention phase used a helper named `stale_upload_cutoff`: renamed `hours_ago`.
  - `[low]` `[patch]` New imports in `routers/clients.py` were out of place: moved.
  - `[low]` `[patch]` A duplicated SourceRecording count in the account-deletion test: folded into the model loop.
  - `[low]` `[patch]` Sweep error logging read an expired ORM attribute after rollback: logs the captured id.
  - `[low]` `[patch]` Opus quality used `new Quality(24000)`, a quality factor not a bitrate, so Opus was never chosen (found by the browser harness): `new Quality({ bitrate })`.

## Design Notes

Recorded at the end of the run in Auto Run Result and in `epic-31-context.md`.

## Verification

**Commands:** `npx vitest run`, `npx tsc --noEmit`, `npm run build` (frontend); `python -m pytest` (backend).

## Auto Run Result

Status: done

**Summary.** Open a local recording for a Client and prepare its audio: `source_recordings` table and migration, a client-scoped recordings router with a state machine, server-chosen private storage paths with signed direct uploads, confirm and complete checks, an hourly sweep, and limits in one module. In the browser: a sampled-bytes fingerprint, a per-file open decision from the probe's decodable flags, a worker `extract-audio` op (16 kHz mono, Opus in WebM at 24 kbps or WAV, silence-aware parts up to 600 s with exact sample offsets), a resumable uploader, an orchestrator, and a Paper Style `OpenRecording` component (not mounted; 31.12 mounts it).

**Decisions.** OpenAI limit verified 2026-11-30 in the official speech-to-text guide ("Files can be up to 25 MB") and the create transcription reference (flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav, webm; word timestamps need `verbose_json` plus `timestamp_granularities[]=word`). Part cap 20,000,000 bytes. Opus at 16 kHz mono 24 kbps is about 1.8 MB per 10 minutes; the WAV fallback is 19.2 MB per 10 minutes. Parts: at most 600 s, cut at the quietest 100 ms frame in the last 30 s, no overlap, offsets `startSample / 16000` on the source clock. Fingerprint `v1:<size>:<sha256>` over the size plus 16 sampled 64 KiB ranges (at most 1 MiB read). Migration `c1a5e2d7b934`, down_revision `d3b8f61a2c47` (re-chain at merge). Full API surface in `epic-31-context.md`.

**Files changed.**
- Backend: `app/db/repositories/models.py` (SourceRecording, status enum), `alembic/versions/20261130_1700_c1a5e2d7b934_add_source_recordings.py`, `app/db/repositories/source_recordings.py`, `app/schemas/recording.py`, `app/services/clipping_limits.py`, `app/services/recordings.py` (state machine, audio release), `app/routers/recordings.py`, `app/integrations/supabase_storage.py` (private bucket, signed upload URL, object info), `app/workers/recording_cleanup.py`, `app/scheduler/scheduler.py` (hourly sweep), `app/main.py`, `app/routers/clients.py`, `app/db/repositories/clients.py`, `app/workers/cleanup.py` (client and account deletion remove recordings and audio).
- Frontend: `lib/clipping/{fingerprint,openDecision,audioExtract,audioUpload,recordingsApi,openRecording}.ts` (new), `engine.ts`, `mediabunnyAdapter.ts`, `worker/{protocol,handler}.ts`, `index.ts`; `components/clipping/OpenRecording.tsx`.
- Tests: `backend/tests/routers/test_recordings.py`, `tests/workers/test_recording_cleanup.py` (new), `tests/test_client_edit_delete.py`, `tests/db/test_campaign_deletion_children.py`, `tests/workers/test_cleanup.py`; `frontend/__tests__/lib/clipping/{audioExtract,openRecording}.test.ts`, `__tests__/components/OpenRecording.test.tsx` (new), `fakes.ts`, `mediabunnyAdapter.test.ts`.
- `epic-31-context.md` (Story 31.2 section appended), `deferred-work.md` (appended), `sprint-status.yaml` (this story only).

**Review.** 29 patches applied (high 1, medium 12, low 16), 8 deferred, 6 rejected (no Clips page or clips to reopen yet and no server-side decode check: out of scope per the brief; the migration's re-chain note is correct for this branch; a single-case parametrize; storage calls under the row lock now run concurrently and the remainder is acceptable). Follow-up review recommended: true (a high patch; score 3 x 12 + 16 = 52).

**Verification.**
- Real browser (Claude desktop app Chromium browser pane, `next dev` with Turbopack, temporary public route removed before commit): generated a 25 s 320x240 H.264 plus AAC 48 kHz stereo MP4 (328,165 bytes) with a 0.4 s silence every 4 s; fingerprint computed; probe through the module worker returned mp4, 25.003 s, 10 fps, AAC decodable. `extract-audio` with a 10 s part maximum: Opus in WebM chosen automatically, 3 parts cut at 7.75 s and 15.8 s (inside the silences), 124,000 + 128,800 + 147,243 samples = 400,043 (25.0027 s, the probed duration), 26 to 31 KB each, `audio/webm`, each decoded by the browser at its length plus at most 15 ms of Opus end padding; forced WAV gave identical boundaries and exact decoded lengths; abort returned `aborted`. The harness found that `new Quality(24000)` is a quality factor, so Opus was never chosen; fixed to `new Quality({ bitrate })` and re-run. Not verified in a browser: uploads to real Supabase (no live storage), real long or MOV, WebM, MKV recordings, the component in a page.
- `npx vitest run`: 49 files, 785 passed, 0 failed (719 before). `npx tsc --noEmit` clean. eslint clean on the clipping files. `npm run build` passes. Backend `pytest` whole tree: 2443 passed, 0 failed (2375 before).

**Residual risks.** See `deferred`: late PUT orphans, WAV fallback memory, live Supabase unverified, real-file coverage.
