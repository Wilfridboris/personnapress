# Epic 31 Context: Video Clipping Studio

<!-- Generated from planning artifacts. Regenerate with compile-epic-context if planning docs change. -->
<!-- The "Decisions and API Surface (Story 31.1, 2026-11-30)" section is hand-recorded; carry it over verbatim on any regeneration (also recorded in 31-1-browser-media-engine-foundation.md and deferred-work.md). -->
<!-- Later stories: APPEND your own "Decisions and API Surface (Story 31.N, date)" section at the end and add a matching comment line above. Preserve every earlier section verbatim; never rewrite or delete them. -->

## Goal

Turn one long local recording (podcast, webinar, tutorial, call) into several short vertical clips that are captioned, reframed, and ready to publish through the existing Approval Gate, with post text in the Client's voice. The long recording never leaves the browser: only its extracted audio (for transcription) and the finished short clips are uploaded. Rendering never happens on the PersonnaPress API host.

## Stories

- Story 31.1: Browser media engine foundation
- Story 31.2: Open a local recording and extract its audio
- Story 31.3: Word-level transcription behind a provider interface
- Story 31.4: AI clip suggestions
- Story 31.5: Clip review and trim
- Story 31.6: Pause cleanup
- Story 31.7: Vertical reframe
- Story 31.8: Captions with editable words and styles
- Story 31.9: Export with local or cloud choice, in-browser path
- Story 31.10: Clip to Campaign with voice-matched copy
- Story 31.11: Clipping usage limits by plan
- Story 31.12: Clips library, navigation, and feature page
- Story 31.13: Cloud export on Modal

31.1 to 31.3 are an ordered foundation; 31.4 to 31.9 build the clip pipeline; 31.10 to 31.12 connect it to the product. Depends on Epic 29 Stories 29.1 (video constraint-map), 29.2 (Video Asset upload, hosting, retention), and 29.3 (durable video publish job).

## Requirements & Constraints

- D-1: Rendering never happens on the API host. Each export runs locally in the browser (WebCodecs plus the pinned muxing library, hardware encoder preferred) or in the cloud on Modal; the user chooses per export. Default is Local when a hardware encoder is reported, Cloud otherwise; both are offered when available. The publish path stays render-free.
- D-2: The long recording is never uploaded. Only the audio track (for transcription) and finished short clips leave the browser.
- D-3: Transcription uses OpenAI `whisper-1` with word timestamps behind one provider interface (`TRANSCRIPTION_PROVIDER`, default `openai`). No second provider in this epic.
- D-4: A finished clip is an ordinary Video Asset (29.2), published by the unchanged Epic 29 steps.
- D-5: The editor is desktop only at launch (Chromium first). Unsupported browsers and phones get a clear capability message, never a broken editor. Cloud export covers machines that cannot encode locally.
- D-6: No import from a YouTube URL. Local file only.
- D-7: Clips publish to TikTok and YouTube Shorts as well as the Epic 29 video formats (Epic 32).
- CA-1: All media code lives in `frontend/lib/clipping/` behind small typed modules; UI components never call WebCodecs directly.
- CA-2: Heavy work runs in Web Workers; the main thread stays responsive; every long step is cancellable.
- CA-3: One shared timeline-mapping function converts source time to clip time (trim plus pause cuts); captions, preview, and export all use it.
- CA-4: Server work is limited to receiving extracted audio, transcription, clip suggestion, clip metadata, usage metering, and the Epic 29 Video Asset path. Each long server step is a durable `jobs` record.
- CA-5: Output limits (duration, size, aspect, codec) come from the Story 29.1 constraint-map; export validates against it before upload.
- CA-6: Third-party model or WASM files are self-hosted and loaded lazily only inside the Clips area; nothing is fetched from a third-party CDN at runtime.
- CA-7: Tenant isolation on every table, route, and storage path.
- CNFR: no record left processing after failure or cancel; Paper Style, WCAG AA, 44px targets, no emoji, no em-dash or double-dash, bounded non-spinner status lines with `aria-live="polite"`, `prefers-reduced-motion`; Anthropic and Gemini parity for LLM features; bounded memory (stream frames, never hold a whole clip); a 60 second clip exports in under 60 seconds with hardware encoding (target).
- Out of scope: multi-track timeline, B-roll, overlays, music, AI generation, faceless video, public API, phone editing.

## Technical Decisions

- Media library, worker plumbing, capability rules, timeline mapping, and the shared output spec: see Decisions and API Surface (Story 31.1).
- Server tables planned: `source_recordings` (31.2), `source_transcripts` (31.3), `clips` (31.4 onward). Cloud export: `backend/modal_app/render_clip.py` (31.13) consumes the same output spec as local export.
- Clip edit description (keep-segments, crop path, caption lines and style) is stored on the clip and is the input to both renderers.

## UX & Interaction Patterns

- Paper Style: rounded-none, `border-[1.5px] border-ink`, hard `shadow-[4px_4px_0px_#111111]`, no pill shapes.
- Status lines are bounded monospace text with `aria-live="polite"`, not spinners.
- Range handles are keyboard operable and announce values (31.5).
- Mobile: the library is readable with Epic 22 patterns; the editor shows the desktop-only capability message (31.12).
- Copy is plain, calm, and names what is needed; no em-dash, double-dash, emoji, or exclamation marks.

## Cross-Story Dependencies

- 31.1 precedes everything in the epic. 31.2 needs probe and audio decode; 31.5 range playback; 31.6 the timeline mapping; 31.7 frame sampling; 31.8 one caption renderer on the mapped timeline; 31.9 encode and mux in the worker; 31.13 the shared output spec.
- 31.9 and 31.13 need Epic 29 (29.1 constraint-map, 29.2 Video Asset). 31.10 needs Epic 29 video formats. 31.11 extends `subscription_service`. Epic 32 adds TikTok and YouTube.

## Decisions and API Surface (Story 31.1, 2026-11-30)

**Library: Mediabunny, pinned exactly at `1.66.0`** (MPL-2.0; published 2026-11-13; zero dependencies; pure TypeScript). Chosen over mp4-muxer plus mp4box.js (mp4-muxer is deprecated in favour of Mediabunny, MP4 only), web-demuxer (demux only, LGPL FFmpeg-derived WASM), and ffmpeg.wasm (GPL core, large WASM, whole-file memory). It reads MP4, MOV, WebM, and MKV by byte ranges from a `File` (`BlobSource`), decodes through WebCodecs, and writes fast-start MP4 with H.264 and AAC. Full comparison with sources in `31-1-browser-media-engine-foundation.md`. Bump only to a version at least two weeks old, and re-run the browser harness check when you do.

**Bundle and loading rules (enforced by `__tests__/lib/clipping/boundaries.test.ts`).**
- `mediabunny` is imported only in `lib/clipping/mediabunnyAdapter.ts`, and only by dynamic `import("mediabunny")`. Other code uses the adapter interface in `engine.ts`. Story 31.9 (encode and mux) must add its Mediabunny use to the adapter (or a sibling module that the boundary test then allows), still dynamic.
- Nothing outside `lib/clipping/`, `components/clipping/`, and an `app/**/clips/` route may import `lib/clipping` or `components/clipping`; `client.ts` may only be loaded by dynamic import; no absolute URL may appear in clipping code. The Clips area (31.12) must load the client lazily: `const { createMediaWorkerClient } = await import("@/lib/clipping/client")` inside a client component effect or handler.
- Workers: `client.ts` creates `new Worker(new URL("./worker/media.worker.ts", import.meta.url), { type: "module", name: "personnapress-media" })`. Keep this expression literal; Turbopack (and webpack) detect it and emit the worker as a separate chunk on the app's own origin (CA-6). `client.ts` imports `client-only`.

**Public API (`frontend/lib/clipping/`).**
- `timeline.ts` (CA-3, the ONLY mapping): `buildClipTimeline(trim, keepSegments?) -> ClipTimeline {trim, pieces[{sourceStart, sourceEnd, clipStart, clipEnd}], duration}`; `sourceToClipTime(timeline, t, snapToCut = false) -> number | null`; `clipToSourceTime(timeline, c) -> number | null`; `mapSourceRangeToClip(timeline, range) -> TimeRange[]` (word timing for captions; parts that straddle a removed pause merge); `sourceRangesForClip(timeline)` (what to decode for preview and export); `roundTime`. Conventions: seconds, rounded to whole microseconds; half-open ranges except the clip end maps to itself; `keepSegments` null or undefined means continuous, `[]` means nothing kept; segments are clamped to the trim, sorted, and overlapping or touching ones merged; a cut boundary in clip time maps to the start of the next piece; `RangeError` on non-finite, negative, or reversed input. 31.6 stores keep-segments and calls `buildClipTimeline`; 31.5, 31.8, 31.9, and 31.13 (via the edit description) must read through it and never re-derive the mapping.
- `outputSpec.ts` (shared with 31.13): `getClipOutputSpec(aspect = "9:16", quality = "1080p") -> ClipOutputSpec` with width, height (9:16 1080x1920 or 720x1280; 1:1 1080 or 720 square; 16:9 1920x1080 or 1280x720), 30 fps, MP4 fast start, H.264 High `avc1.640028` (8 Mbps at 1080p, 4 Mbps at 720p, key frame every 2 s), AAC-LC `mp4a.40.2` 48 kHz stereo 128 kbps. 31.13 mirrors these values in Python with a test that compares them. Platform limits stay in the 29.1 constraint-map (CA-5).
- `capabilities.ts`: `detectClippingCapabilities(env, timeoutMs = 5000) -> ClippingCapabilities` (H.264 decode at 1920x1080, AAC decode, H.264 encode at 1080x1920 and 720x1280 each `{supported, hardware}` via `no-preference` and `prefer-hardware` probes, AAC encode, `hardwareEncoder`, plus webCodecs, worker, offscreenCanvas, mobile); a throwing or hanging probe counts as unsupported. `decideClippingSupport(caps) -> ClippingSupport`: `{status: "full", preferredExport: "local" | "cloud", localQuality: "1080p" | "720p"}`, `{status: "local_export_unavailable", reason: "no_video_encode" | "no_audio_encode" | "no_offscreen_canvas", message}`, or `{status: "unsupported", reason: "mobile_device" | "no_webcodecs" | "no_worker" | "no_video_decode" | "no_audio_decode" | "check_failed", message}`. `preferredExport` is "local" only when a hardware encoder is reported, and `localQuality` is then the highest quality that hardware covers (1080p, else 720p); with no hardware it is "cloud" and `localQuality` is the best software quality. 31.9 preselects from these (D-1) and still measures the real encode rate. `checkFailedSupport()` is the decision when detection itself throws. `hasWorker` means module workers are supported (`supportsModuleWorker(scope)` reads the `type` option of a throwaway worker). `createBrowserCodecEnvironment(scope?)` reads the real globals; `isMobileNavigator(nav)` is pure. `CLIPPING_REQUIREMENT` is the "what you need" phrase.
- `engine.ts`: `MediaEngineAdapter.open(file) -> MediaInputHandle {readProbe, videoSamples(start, end), videoSamplesAt(timestamps), audioSamples(start, end), dispose}`; `EngineVideoSample {timestamp, duration, displayWidth, displayHeight, toVideoFrame(), draw(ctx, dx, dy, dw?, dh?), close()}`; `EngineAudioSample {timestamp, duration, sampleRate, numberOfChannels, numberOfFrames, toAudioData(), close()}`; `ClippingError {code, message}` with codes `unsupported_file`, `no_video_track`, `no_audio_track`, `cannot_decode`, `invalid_range`, `aborted`, `worker_failed`, `unknown` and plain messages (`plainClippingMessage(code)`); `toClippingError` hides unknown error details.
- `mediabunnyAdapter.ts`: `createMediabunnyAdapter()` (formats MP4, QTFF/MOV, Matroska, WebM; frame rate from the first 120 packets; `normaliseRotation` snaps to 0, 90, 180, 270; use after `dispose()` throws a plain error; `draw` needs both or neither destination size). Tested against a mocked `mediabunny` in `__tests__/lib/clipping/mediabunnyAdapter.test.ts`.
- `probe.ts`: `probeMediaFile(file, adapter) -> ProbeResult {fileName, byteSize, container, mimeType, duration, width, height (display, rotation applied), rotation, frameRate (3 decimals or null), videoCodec, videoDecodable, hasAudio, audioCodec, audioDecodable, audioSampleRate, audioChannels}`; `probeHandle(handle, file)` for an already open handle. A file without video throws `no_video_track`; 31.2 rejects no-audio, undecodable, and over-limit files using these fields.
- `decodeStream.ts`: `decodeVideoRange(handle, range, {signal, onProgress})`, `decodeAudioRange(...)`, `sampleVideoFrames(handle, timestamps, opts)` (31.7 face sampling; yields null where no frame), and `guardSampleStream(source, opts)` for new pipelines. Ownership: the consumer closes every yielded sample (and any `VideoFrame` or `AudioData` it derives); on abort the stream closes undelivered samples and throws `ClippingError("aborted")` without waiting for a pending decode; breaking a loop shuts the decoder down before the loop exits, so the handle can be disposed right after. Progress always ends at 1, also when the media ends before the range does.
- `worker/protocol.ts`: `MediaWorkerOperations` maps op to `{params, result}`; today `probe` (`{file}` to `ProbeResult`) and `decode-summary` (`{file, track, range, maxSamples?}` to sample count, first and last timestamp, frame size; diagnostics). Messages: request, cancel; progress (0 to 1, throttled to 1 percent steps), result, error (`code`, plain `message`), cancelled. Runtime guards `isMainToWorkerMessage`, `isWorkerToMainMessage`. To add an op (31.2 `extract-audio`, 31.7 `analyse-reframe`, 31.9 `export-clip`): add it to `MediaWorkerOperations` and the `OPS` list, then a handler in `createDefaultOperations`.
- `worker/handler.ts`: `createMediaWorkerHandler({operations, post})` (one AbortController per request; a duplicate in-flight request id is ignored; unexpected errors are logged to the worker console and reach the main thread only as a plain `unknown` message; ops check the signal between steps, but a single Mediabunny read cannot be interrupted), `createDefaultOperations(adapter)`. `worker/media.worker.ts` wires it to the worker scope.
- `client.ts`: `createMediaWorkerClient(createWorker?) -> {run(op, params, {signal, onProgress}), terminate()}`; the worker is created lazily on the first `run`; abort sends `cancel` and rejects at once with `aborted`; a worker `error` or `messageerror` rejects every pending request with `worker_failed` and the next `run` starts a new worker; a worker that cannot be created, or a `postMessage` that throws, rejects with `worker_failed`.
- `index.ts` re-exports the pure modules and types only (not the client).

**UI.** `components/clipping/ClippingCapabilityGate.tsx` (`children(support)` render prop, rendered only for `full` or `local_export_unavailable`; injectable `detect`, read once per check so an inline function does not re-run it; bounded monospace status line with `aria-live="polite"` while checking; a failed check renders `check_failed`; focus moves to the message heading after "Check again") and `ClippingCapabilityMessage.tsx` (Paper Style card, a labelled region with a `useId` heading, reason-specific heading, the plain message, "What you need: a current desktop version of Chrome or Edge, on a laptop or desktop computer.", a 44px "Check again" button). 31.12 wraps the editor in the gate; a cloud-only note for `local_export_unavailable` belongs to 31.9's export panel (the gate passes the decision through).

**Verification notes.** Engine modules are tested in vitest through fakes in `__tests__/lib/clipping/fakes.ts` (`fakeEnvironment`, `fakeHandle`, `fakeAdapter`); reuse them. The real path (Mediabunny, WebCodecs, the module worker emitted by Turbopack as `turbopack-worker-*.js` on the app origin) was checked once in the desktop app's Chromium browser pane with a temporary harness page; results are in the story file. Not yet verified: multi-gigabyte files, real MOV, WebM, and MKV recordings, and the worker chunk in a production build (no route loads the client until 31.12); see deferred-work.
