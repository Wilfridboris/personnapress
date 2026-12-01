# PersonnaPress Video Clipping Studio - Epic Breakdown

Planned 2026-11-30. Extends `epics-rich-media-publishing.md` (Epics 27 to 30). Depends on Epic 29 Stories 29.1 (video constraint-map), 29.2 (Video Asset upload, hosting, retention) and 29.3 (durable video publish job).

## Overview

Turn one long recording (podcast, webinar, tutorial, call recording) into several short vertical clips that are captioned, reframed, and ready to publish through the existing Approval Gate, with the post text written in the Client's voice. This is the core loop of long-to-short clipping tools, joined to what PersonnaPress already does: voice-matched copy, approval, scheduling, and multi-platform publishing.

## Decisions (owner-confirmed 2026-11-30: optimise for cost efficiency and performance; new accounts are acceptable)

- D-1. **Rendering never happens on the PersonnaPress API host.** The host is small. Each export runs in one of two places, chosen by the user per export: locally in the browser (WebCodecs with a maintained MP4 muxing library, on the user's hardware encoder) or in the cloud on Modal (pay-per-second serverless compute, scale to zero). The default is local when the browser reports a hardware encoder and cloud when it does not; both options are always offered when available. The publish path stays render-free.
- D-2. **The long recording is never uploaded.** The browser reads the local file, extracts only the audio track for transcription, and uploads only finished short clips. This removes long-video storage and upload time.
- D-3. **Transcription uses OpenAI as the main provider** (`whisper-1` with word timestamps, existing `OPENAI_API_KEY`), behind one provider interface so another provider can be added by configuration later. No second provider is built in this epic.
- D-4. A finished clip is stored as an ordinary Video Asset (Story 29.2) and published by the unchanged Epic 29 steps.
- D-5. The editor (preview, trim, reframe, captions) is a desktop feature at launch (Chromium-based browsers first). Unsupported browsers and phones get a clear capability message, never a broken editor. Cloud export covers machines that cannot encode locally.
- D-7. Clips publish to TikTok and YouTube Shorts as well as the Epic 29 video formats (Epic 32).
- D-8 (owner-confirmed 2026-11-30). **Two ways to work, chosen per recording.** Local mode (D-1, D-2): the browser does the work and the long recording is never uploaded. Hands-off cloud mode (Story 31.14): the user uploads the whole recording and the cloud pipeline on Modal does everything (audio extraction, transcription, suggestions, reframe, captions, render) with nothing required of the browser after the upload. The default follows device capability (capable desktop: local; weak device, phone, or unsupported browser: cloud) and the user can always switch. D-2 therefore applies to local mode only. The PersonnaPress API host still does no media processing in either mode.
- D-9. Cloud export and cloud mode run face tracking on Modal with the same open model, so a weak device is not left with a centre crop.
- D-10. Import from a YouTube link (Story 31.15) is optional, built behind a setting that is off by default, and requires the user to confirm they own the video. It supersedes D-6 only when the owner enables it. Risks recorded: it conflicts with YouTube's terms of service, and downloads from cloud servers are unreliable.
- D-6. No import from a YouTube URL (conflicts with YouTube terms of service). Local file only.

## Architecture rules for this epic

- CA-1. All media processing code lives in `frontend/lib/clipping/` behind small typed modules (probe, audio extraction, timeline mapping, reframe, captions, export). UI components never call WebCodecs directly.
- CA-2. Heavy work runs in Web Workers; the main thread stays responsive and every long step is cancellable.
- CA-3. One shared timeline-mapping function converts source time to clip time (trim plus pause cuts). Captions, preview, and export all use it.
- CA-4. Server responsibilities are limited to: receiving the extracted audio, transcription, clip suggestion, persisting clip metadata, usage metering, and the Epic 29 Video Asset path. Each long server step is a durable `jobs` record.
- CA-5. All output limits (duration, size, aspect, codec) come from the Story 29.1 constraint-map; the export validates against it before upload.
- CA-6. Third-party model or WASM files are self-hosted with the app and loaded lazily only inside the Clips area; nothing is fetched from a third-party CDN at runtime.
- CA-7. Tenant isolation on every table, route, and storage path.

## Out of scope for this epic

- Multi-track timeline editor, B-roll library, overlays, music.
- AI image, voice, and video generation, faceless video.
- Public API, SDK, CLI, MCP server.
- Editing on phones.

## Functional Requirements

- CFR-1. A user can open a long local recording for a Client without uploading it.
- CFR-2. The system transcribes the recording's audio with word-level timestamps.
- CFR-3. The system proposes ranked short clip candidates with start, end, title, hook, and a reason.
- CFR-4. A user can review candidates, play each range, accept or discard, and adjust start and end.
- CFR-5. A user can remove pauses from a clip automatically.
- CFR-6. A clip can be reframed to 9:16 (also 1:1 and 16:9) with an automatic subject-aware crop and a manual override.
- CFR-7. A clip can carry burned-in captions with editable words and a chosen style.
- CFR-8. A clip exports in the browser to a publish-ready MP4 that can be downloaded and is uploaded as a Video Asset.
- CFR-9. An exported clip becomes a Campaign in one action, with platform post text drafted in the Client voice from the clip transcript, and the video pre-attached in the right format.
- CFR-10. Transcription usage is metered per plan and blocked with a clear message at the limit.
- CFR-11. A user can browse recordings and clips per Client and reopen a recording by re-selecting the same file.

## Non-Functional Requirements

- CNFR-1. A failed or cancelled step never leaves a record stuck in a processing state.
- CNFR-2. UI follows Paper Style, WCAG AA, 44px touch targets, no emoji, no em-dash or double-dash in copy, bounded non-spinner status lines with `aria-live="polite"`, and respects `prefers-reduced-motion`.
- CNFR-3. LLM features keep Anthropic and Gemini parity.
- CNFR-4. Memory stays bounded on long files: frames are decoded and encoded as a stream, never held as a whole clip in memory.
- CNFR-5. A 60-second clip exports in under 60 seconds on a typical desktop with hardware encoding (target, measured in the export story).

## Epic 31: Video Clipping Studio

Stories 31.1 to 31.3 are an ordered foundation. 31.4 to 31.9 build the clip pipeline. 31.10 to 31.12 connect it to the product.

### Story 31.1: Browser media engine foundation

As a platform engineer,
I want a typed in-browser media engine with capability detection,
So that every clipping feature builds on one tested base and unsupported browsers fail clearly.

**Acceptance Criteria:**

**Given** decisions D-1 to D-6 and rules CA-1 to CA-7
**When** the foundation lands
**Then** they are recorded as an addendum to the rich-media architecture spine, stating that the no-server-rendering invariant is unchanged

**Given** `frontend/lib/clipping/`
**When** built
**Then** it exposes: capability detection (WebCodecs video and audio encode and decode, required codecs), a probe that returns duration, dimensions, frame rate, and has-audio for a local file, and a demux and decode stream abstraction, using one maintained, permissively licensed media library pinned in `package.json`

**Given** a browser or device that lacks a required capability
**When** the Clips area opens
**Then** a clear message names what is needed and no editor is rendered

**Given** unit tests
**When** run in the existing test runner (no WebCodecs available)
**Then** engine modules are tested through injected fakes, and pure logic (timeline mapping, capability decisions) is tested directly

### Story 31.2: Open a local recording and extract its audio

As a user,
I want to pick a long recording and have its audio prepared,
So that it can be transcribed without uploading the whole video.

**Acceptance Criteria:**

**Given** the Clips area for a Client
**When** a user selects a local video file
**Then** it is probed, a `source_recordings` row is created (client, owner, file name, size, duration, dimensions, a content fingerprint computed from sampled bytes, status), and nothing but metadata leaves the browser yet

**Given** a selected file
**When** it has no audio track, cannot be decoded, or exceeds the plan's duration limit
**Then** it is rejected with a clear non-technical message

**Given** a valid file
**When** audio extraction runs in a worker
**Then** the audio track is converted to a compact mono speech format, split into parts under the transcription provider's size limit, and uploaded resumably to private Supabase Storage with progress shown and cancel available

**Given** a previously opened recording
**When** the user returns and selects a file
**Then** the fingerprint is matched and the existing recording and its clips are reopened; a mismatch is explained

**Given** uploaded audio
**When** transcription completes or the retention window passes
**Then** the audio parts are deleted by the existing cleanup scheduler

### Story 31.3: Word-level transcription behind a provider interface

As a user,
I want my recording transcribed with word timing quickly and cheaply,
So that clips, captions, and pause removal can be computed.

**Acceptance Criteria:**

**Given** `services/transcription/`
**When** built
**Then** a `TranscriptionProvider` protocol returns ordered words with start and end times, with one OpenAI implementation (`whisper-1`, word timestamp granularity) selected by `TRANSCRIPTION_PROVIDER` (default `openai`)

**Given** the OpenAI implementation
**When** written
**Then** the word-timestamp request shape and the file size limit are verified against OpenAI's current official API reference and recorded in the story

**Given** uploaded audio parts
**When** the transcription job runs
**Then** parts are sent in bounded parallel, part offsets are merged into one ordered word list stored in `source_transcripts`, and completed parts are not re-sent on retry

**Given** the existing voice brain-dump transcription
**When** this story lands
**Then** its behaviour and model are unchanged

**Given** provider keys
**When** logged or returned
**Then** no key or token appears in any log line or response

### Story 31.4: AI clip suggestions

As a user,
I want the system to find the best short moments,
So that I do not scrub through the whole recording.

**Acceptance Criteria:**

**Given** a completed transcript
**When** the suggestion job runs
**Then** the LLM returns ranked candidates, each with start and end snapped to word boundaries, a duration within configured bounds (default 15 to 90 seconds), a title, a hook line, a score, and a one-sentence reason, validated by a Pydantic schema, with Anthropic and Gemini parity

**Given** a long transcript
**When** it exceeds one context window
**Then** it is processed in overlapping windows and candidates are de-duplicated by time overlap

**Given** candidates
**When** stored
**Then** each becomes a `clips` row in `suggested` status linked to the recording

**Given** invalid or overlapping LLM output
**When** validated
**Then** bad candidates are dropped and the job succeeds if at least one valid candidate remains; otherwise it fails with a clear reason

### Story 31.5: Clip review and trim

As a user,
I want to review, play, and trim suggested clips,
So that I keep only the good ones and fix their edges.

**Acceptance Criteria:**

**Given** a recording with suggestions and the local file open
**When** the user opens it
**Then** candidates are listed by score with title, hook, duration, and reason, and each plays its exact range from the local file

**Given** a candidate
**When** the user accepts, discards, or adjusts start and end (range handles or transcript word selection)
**Then** the change persists, edges snap to word boundaries, and bounds are validated server-side

**Given** the transcript
**When** the user selects a word range and chooses create clip
**Then** a manual clip is created

**Given** keyboard-only use
**When** adjusting a range
**Then** handles are operable with arrow keys and announce their value

**Given** the recording metadata is loaded but the local file is not selected in this session
**When** the page opens
**Then** clips and transcript are visible and the user is prompted to select the file to preview or export

### Story 31.6: Pause cleanup

As a user,
I want long pauses removed from a clip,
So that it feels tight.

**Acceptance Criteria:**

**Given** a clip and its word timings
**When** pause cleanup is enabled with a threshold (default 0.6 seconds)
**Then** a keep-segment list is computed from inter-word gaps with a small padding, stored on the clip, and reflected in the clip's effective duration

**Given** the keep-segment list
**When** preview plays, captions are built, or the clip exports
**Then** all three use the shared timeline-mapping function (CA-3)

**Given** cleanup is toggled off
**When** saved
**Then** the clip returns to its continuous range

### Story 31.7: Vertical reframe

As a user,
I want a horizontal recording reframed to vertical,
So that the speaker stays in frame on short-form platforms.

**Acceptance Criteria:**

**Given** a clip and a target aspect (9:16 default, 1:1, 16:9)
**When** reframe analysis runs in a worker
**Then** sampled frames are analysed for the primary face with a self-hosted in-browser detector, a smoothed horizontal crop path is produced and stored on the clip, and it falls back to a centre crop when no face is found

**Given** the computed crop
**When** the user disagrees
**Then** they can set a fixed crop position with a preview overlay, and the override wins at export

**Given** a source already at the target aspect
**When** analysed
**Then** no crop is applied

**Given** the detector
**When** loaded
**Then** it loads lazily only when reframe is used, from the app's own origin (CA-6), and its absence degrades to centre crop with a notice

### Story 31.8: Captions with editable words and styles

As a user,
I want burned-in captions I can correct and style,
So that clips are watchable without sound.

**Acceptance Criteria:**

**Given** a clip
**When** captions are enabled
**Then** caption lines are built from word timings (short lines, max characters per line by aspect) on the mapped timeline

**Given** the caption editor
**When** the user corrects a word
**Then** the correction is stored on the clip without changing timing, and the source transcript is untouched

**Given** caption styles
**When** the user picks one of the built-in presets (at least six, including a word-highlight style)
**Then** the choice is stored, and one caption renderer draws both the live preview and the export frames so they match

**Given** fonts
**When** captions render
**Then** fonts are bundled with the app under a licence that permits embedding, and loaded before the first frame is drawn

### Story 31.9: Export with local or cloud choice, in-browser path

As a user,
I want each clip exported to a finished file, on my computer or in the cloud,
So that I can download it or publish it.

**Acceptance Criteria:**

**Given** an accepted clip
**When** the user opens export
**Then** an `ExportTarget` interface offers Local and Cloud, with Local preselected when a hardware encoder is detected and Cloud preselected otherwise, the choice is remembered per user, and Cloud is shown as unavailable with a reason when it is not configured (Story 31.13)

**Given** a slow local export
**When** software encoding is in use or the measured encode rate is below real time
**Then** the user is offered 720p output or a switch to Cloud

**Given** an accepted clip and the local file
**When** the user chooses local export
**Then** a worker decodes the keep-segments, applies the crop path, draws captions, and encodes H.264 video and AAC audio at 1080 by 1920 (or the target aspect equivalent) into a fast-start MP4, streaming frames with bounded memory, preferring hardware encoding

**Given** the exported file
**When** export completes
**Then** it is validated against the Story 29.1 constraint-map, offered for download, uploaded through the Story 29.2 Video Asset path, and linked to the clip

**Given** export fails, is cancelled, or the tab loses the encoder
**When** it ends
**Then** the clip shows a clear state with a retry action and is never left processing

**Given** an edit after export
**When** trim, cleanup, crop, or captions change
**Then** the clip is marked stale and offers re-export

**Given** export in progress
**When** shown
**Then** a bounded monospace status line with percent progress is displayed, `aria-live="polite"`, with a warning to keep the tab open, and the measured export time for a 60-second clip is recorded in the story

### Story 31.10: Clip to Campaign with voice-matched copy

As a user,
I want an exported clip to become a Campaign in one action,
So that it flows through approval, scheduling, and publishing like everything else.

**Acceptance Criteria:**

**Given** an exported clip
**When** the user chooses create Campaign
**Then** a Campaign is created for the Client with the clip's Video Asset attached and, for each connected video-capable platform, the matching video Post Format pre-selected (Instagram Reel, Facebook Reel, X Video, LinkedIn Native Video, Threads video) subject to constraint-map validation

**Given** the clip transcript
**When** the Campaign is created
**Then** platform post text is drafted in the Client voice from the clip transcript using the existing generation pipeline and character limits, with Anthropic and Gemini parity

**Given** the created Campaign
**When** opened
**Then** it is in the normal pending state at the Approval Gate, and no publish happens without approval

**Given** a clip already linked to a Campaign
**When** viewed
**Then** it links to that Campaign instead of creating a duplicate

### Story 31.11: Clipping usage limits by plan

As the business,
I want transcription metered by plan,
So that cost is bounded.

**Acceptance Criteria:**

**Given** the subscription tiers
**When** limits are defined
**Then** each tier has monthly transcription minutes and a maximum recording duration in one config, enforced in `subscription_service`

**Given** a user at the limit
**When** they start a transcription
**Then** it is blocked server-side with a clear message and an upgrade path, and usage is shown in the Clips area

**Given** a failed transcription
**When** usage is counted
**Then** failed minutes are not charged

### Story 31.12: Clips library, navigation, and feature page

As a user,
I want one place to see recordings and clips,
So that I can find and reuse them.

**Acceptance Criteria:**

**Given** the app navigation
**When** a Client is selected
**Then** a Clips entry lists recordings with status and, per recording, its clips with status (suggested, accepted, exported, in Campaign), with empty, loading, and error states

**Given** mobile width
**When** the Clips area is opened
**Then** the library is readable using the Epic 22 mobile patterns and the editor shows the desktop-only capability message

**Given** the marketing site
**When** the feature page is added
**Then** its H1 and title follow the Feature plus Action plus Platform naming rule, with metadata and JSON-LD, and no claim the product does not deliver

### Story 31.13: Cloud export on Modal

As a user,
I want to export a clip in the cloud,
So that a slow computer or a closed tab does not stop me.

**Acceptance Criteria:**

**Given** the user chooses Cloud export with the local file open
**When** export starts
**Then** the browser uploads only the clip's source segment (stream-copied around the clip range, not the whole recording) plus the clip's edit description (keep-segments, crop path, caption lines and style) to private Supabase Storage, and a durable `jobs` record is created

**Given** the job
**When** the backend dispatches it
**Then** a Modal function (`backend/modal_app/render_clip.py`, ffmpeg in its image, argument lists only, all caption text escaped) renders the same output spec as local export, writes the MP4 to storage through a short-lived signed URL, and reports completion to a signed callback endpoint; the PersonnaPress API host does no media processing

**Given** local and cloud export
**When** the same clip is exported both ways
**Then** both follow one shared output spec (dimensions, codec, caption layout) defined once and consumed by both renderers

**Given** the result
**When** the job completes
**Then** it is validated against the Story 29.1 constraint-map, stored as a Video Asset, linked to the clip, and the uploaded source segment is deleted; the user may close the tab after upload and sees the result on return

**Given** a failed, timed-out, or cancelled cloud job
**When** it ends
**Then** the clip shows a clear state with retry, is never left processing, and the source segment is deleted

**Given** cost control
**When** cloud exports run
**Then** they are metered per plan (Story 31.11 gains a monthly cloud export allowance), bounded by a per-job time limit, and limited in concurrency per user

**Given** `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` are not set
**When** the app runs
**Then** Cloud export is reported unavailable, Local export works, and tests run against a fake dispatcher

**Given** a clip whose crop mode is automatic and which has no stored crop path (the browser could not analyse it)
**When** it is exported in the cloud
**Then** the Modal function runs face tracking on the uploaded segment with the same open model and the same smoothing rules as the browser (one shared path format and fixture), stores the resulting crop path on the clip, and renders with it; a manual crop position always wins

### Story 31.14: Hands-off cloud mode

As a user who wants everything handled for me,
I want to upload a recording and come back to finished clips,
So that my device does no heavy work.

**Acceptance Criteria:**

**Given** the Clips area
**When** a user starts a new recording
**Then** they choose Local or Cloud, with the default set from device capability (capable desktop: Local; weak device, phone, or unsupported browser: Cloud), a plain one-line explanation of each, and the choice is changeable

**Given** Cloud mode
**When** the user selects a file
**Then** the whole recording uploads resumably from the browser directly to private storage (reusing the Story 29.2 upload client and the Story 31.2 limits and state machine; never through the API host), and the user may close the tab once the upload completes

**Given** an uploaded recording
**When** the cloud pipeline runs
**Then** one durable job drives these stages on Modal and the existing services, each resumable and reported as a stage with progress: probe and audio extraction on Modal; transcription (Story 31.3); clip suggestions (Story 31.4); for the top N suggestions (configurable, default 5): pause cleanup with the default threshold, face-tracked reframe to 9:16, captions in the default style, render to the shared output spec, validation against the Story 29.1 constraint-map, storage as Video Assets linked to their clips

**Given** the pipeline finishes
**When** the user returns
**Then** the rendered clips are listed ready to review, download, and send to a Campaign (Story 31.10), the remaining suggestions can be rendered on request, and any clip can still be opened in the browser editor on a capable device

**Given** cost control
**When** cloud mode is used
**Then** it is metered per plan (Story 31.11 gains a monthly cloud processing allowance and a maximum recording size and duration for cloud mode), availability by plan is one configuration, and the uploaded source recording is deleted as soon as its clips are rendered or after a retention window, whichever comes first

**Given** a stage fails or times out
**When** the job ends
**Then** the recording shows which stage failed in plain language with a retry that resumes from that stage, nothing is left processing, and finished clips are kept

**Given** Modal is not configured
**When** the app runs
**Then** Cloud mode is shown as unavailable with a reason and Local mode works

### Story 31.15: Import from a YouTube link (optional, off by default)

As a user,
I want to paste a YouTube link instead of uploading a file,
So that I can clip a video that is already published.

**Acceptance Criteria:**

**Given** the setting `YOUTUBE_IMPORT_ENABLED` is false (the default)
**When** the app runs
**Then** no YouTube import control is shown and the route refuses

**Given** the setting is enabled
**When** a user pastes a link in Cloud mode
**Then** they must confirm that they own the video or have the right to reuse it before the import starts, the confirmation is stored with the recording, and only single public videos within the plan's duration limit are accepted (no playlists, no live streams)

**Given** a confirmed link
**When** the import runs
**Then** the download happens only inside the Modal function (never on the API host), the result enters the Story 31.14 pipeline as an uploaded recording, and a failed or blocked download ends with a plain message asking the user to upload the file instead

**Given** the recorded risks (D-10)
**When** the feature is documented
**Then** the settings documentation states the terms-of-service conflict and the reliability limits plainly

## Epic 32: TikTok and YouTube Shorts Publishing

Adds two video destinations on top of the Epic 29 video foundation (constraint-map, Video Asset, durable publish job). Build after Epic 29. All platform facts are verified against current official documentation in Story 32.1 before publisher stories start. Code is built and tested against mocked APIs; going live needs the developer apps listed under Deferred.

### Story 32.1: Add TikTok and YouTube as platforms

As a platform engineer,
I want TikTok and YouTube registered as platforms with verified constraints,
So that connection, validation, and publishing can be added without special cases.

**Acceptance Criteria:**

**Given** current official TikTok Content Posting API and YouTube Data API documentation
**When** reviewed
**Then** OAuth scopes, upload flow, video constraints (duration, aspect, size, codec), rate and quota limits, and audit or verification requirements are recorded with sources

**Given** the platform enum, `VALID_FORMATS_BY_PLATFORM`, and the constraint-map
**When** extended
**Then** `tiktok` (format `video`) and `youtube` (format `short`) exist with their constraints in the single constraint-map, a migration adds the enum values, and existing platforms are unaffected

### Story 32.2: Connect a TikTok account

As a user,
I want to connect a TikTok account for a Client,
So that I can publish videos to it.

**Acceptance Criteria:**

**Given** the Connections page
**When** the user connects TikTok
**Then** an OAuth flow with PKCE and state stores encrypted tokens per Client using the existing token encryption, with refresh handling and a disconnect action that revokes access

**Given** missing TikTok app credentials
**When** the page loads
**Then** the TikTok card shows as not yet available, with no broken flow

### Story 32.3: Publish a video to TikTok

As a user,
I want to publish a clip to TikTok,
So that my short video reaches that audience.

**Acceptance Criteria:**

**Given** an approved Campaign with a TikTok video leg
**When** publish runs
**Then** it uses the Story 29.3 durable video job with thin TikTok steps (query creator info, initialise upload, transfer, poll status), resumable via `publish_progress`, capturing post id and permalink when available

**Given** TikTok requirements for direct posting
**When** the composer shows a TikTok leg
**Then** the required creator-facing controls verified in Story 32.1 (privacy level, interaction settings, disclosure) are present and validated before publish

**Given** an unaudited app
**When** documented restrictions apply
**Then** they are surfaced as a clear notice, not a failure

### Story 32.4: Connect a YouTube channel

As a user,
I want to connect a YouTube channel for a Client,
So that I can publish Shorts to it.

**Acceptance Criteria:**

**Given** the Connections page
**When** the user connects YouTube
**Then** a Google OAuth flow requests only the upload scope verified in Story 32.1, stores encrypted tokens per Client with refresh handling, shows the channel name, and supports disconnect with revocation

**Given** missing Google app credentials
**When** the page loads
**Then** the YouTube card shows as not yet available

### Story 32.5: Publish a YouTube Short

As a user,
I want to publish a clip as a YouTube Short,
So that my short video reaches that audience.

**Acceptance Criteria:**

**Given** an approved Campaign with a YouTube short leg
**When** publish runs
**Then** it uses the Story 29.3 durable video job with a resumable upload session, resumable via `publish_progress`, sets title, description, and privacy status, and captures the video id and permalink

**Given** the Shorts rules verified in Story 32.1
**When** validation runs
**Then** duration and aspect are enforced from the constraint-map before publish

**Given** quota exhaustion
**When** the API rejects the upload
**Then** the leg fails with a distinct quota reason and a retry is possible later

### Story 32.6: Approval Gate preview and clip pre-selection for TikTok and YouTube

As a user,
I want TikTok and YouTube legs to preview and pre-select like other video formats,
So that clips flow to them without extra steps.

**Acceptance Criteria:**

**Given** a Campaign with a TikTok or YouTube leg
**When** shown at the Approval Gate
**Then** a format-aware vertical video preview with caption or title and description fields is rendered, consistent with Story 29.11

**Given** Story 31.10 clip to Campaign
**When** TikTok or YouTube is connected
**Then** the matching format is pre-selected and post text is drafted in the Client voice within each platform's limits

## Deferred, needs accounts or external approval

- Modal account, `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`, and a first deploy of the render function (until then, export is local only).
- TikTok: a TikTok for Developers app with Content Posting API access and its audit for public posting.
- YouTube: a Google Cloud project with the YouTube Data API enabled, OAuth consent screen verification, and quota.
- Live end-to-end check of exported clips against real platform accounts.

## Epic 33: Platform Scaling (phase 2)

Planned 2026-11-30 at the owner's request, after comparing the architecture with queue-and-worker designs used by scheduling and clipping products. Not part of the first release. Build before the product has many concurrent users.

### Story 33.1: Separate worker process with a durable job queue

As the operator,
I want background jobs to run in their own process from a durable queue,
So that a restart of the API never loses a running job and the scheduler runs in exactly one place.

**Acceptance Criteria:**

**Given** jobs that run inside the API process today (transcription, clip suggestions, format generation, publish, continuations, sweeps)
**When** this story lands
**Then** they are enqueued durably and executed by a separate worker process (its own systemd unit), the API process runs no scheduler, and a job interrupted by a restart is picked up again without user action

**Given** the choice of queue
**When** decided
**Then** a Postgres-backed queue is preferred over adding Redis unless measured load requires otherwise, the decision is recorded with reasons, and existing engine guarantees (run-level claim, attempt marker, continuation recovery) keep working unchanged

**Given** more than one API process or worker
**When** they run together
**Then** no sweep or scheduled job runs twice, proven by a test

**Given** deployment
**When** `deploy.sh` and `backend/deploy` are updated
**Then** the worker unit is installed and restarted with the API, and a health check reports queue depth and oldest job age

### Story 33.2: Cloudflare R2 for video and recording files

As the business,
I want large media stored where downloads are not billed,
So that cloud processing and platform fetches of video do not drive storage cost.

**Acceptance Criteria:**

**Given** the storage integration
**When** this story lands
**Then** video assets, cloud-mode source recordings and rendered clips are stored through one storage interface with an R2 implementation selected by configuration, while images and documents may stay on Supabase

**Given** direct browser uploads, ranged reads, signed URLs and public URLs that platforms fetch
**When** R2 is selected
**Then** each works against R2 (multipart or resumable upload, Range reads, public or signed delivery on an allowed host), and the media URL allowlist and safe-fetch rules accept the configured R2 host only

**Given** files already stored on Supabase
**When** R2 is enabled
**Then** existing files keep working from their current location and a documented, resumable migration script can move them

**Given** R2 is not configured
**When** the app runs
**Then** everything keeps using Supabase

### Story 33.3: Per-plan concurrency limits for cloud jobs

As the business,
I want each plan to have a limit on simultaneous cloud jobs,
So that a few users cannot queue unbounded cloud work.

**Acceptance Criteria:**

**Given** the subscription tiers
**When** limits are defined
**Then** each tier has a maximum number of simultaneous cloud exports and cloud-mode pipelines in one configuration, enforced when a job is enqueued

**Given** a user at the limit
**When** they start another cloud job
**Then** it is queued with a visible position or refused with a plain message, by configuration, and never silently dropped

**Given** a global safety cap
**When** total running cloud jobs reach it
**Then** new jobs wait in the queue and the operator-facing health check shows it

### Story 33.0: Shared publisher template (do this first in phase 2, before Epic 32)

As the engineering owner,
I want every format publisher built from one shared template,
So that a guard added once applies to all formats and new platforms do not copy a five-thousand-line pattern.

Recorded 2026-11-30 from the Epic 28 and Epic 29 retrospectives: `publishing.py` grew from 1,613 to 5,982 lines across the two epics, and both high-severity defects found in the Epic 29 retrospective were guards present on one path and missing on its siblings.

**Acceptance Criteria:**

**Given** the format publishers built in Epics 27 to 29
**When** this story lands
**Then** the shared sequence (lock the leg first, stamp an already recorded post, validate, resolve media, build fingerprinted steps, run the resumable engine, capture the result, map errors to plain messages) lives in one template, and each format supplies only its plan, its thin integration calls and its error mapping

**Given** the two dispatcher chains (`dispatch_publish` and `dispatch_publish_for_platform`)
**When** refactored
**Then** there is one routing table keyed by platform and post format, used by both, with one-active-format semantics in one place

**Given** behaviour
**When** the refactor is complete
**Then** every existing publisher test passes unchanged in meaning, no user-visible behaviour changes, and the modules are split by platform so no single file holds more than one platform's publishers

**Given** Epic 32
**When** TikTok and YouTube publishers are added afterwards
**Then** each is a plan plus thin calls registered in the routing table, with no copy of the shared sequence
