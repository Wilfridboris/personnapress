---
title: 'Story 31.1: Browser media engine foundation'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics-video-clipping.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      Capability probes cover H.264 and AAC only; VP8, VP9, AV1, Opus and Vorbis inputs are not probed and a browser without AAC decode is blocked even for a WebM/Opus file.
    evidence: |-
      capabilities.ts probes avc1.640028 and mp4a.40.2 only; the per-file canDecode result exists in ProbeResult for 31.2 to use.
    location: >-
      frontend/lib/clipping/capabilities.ts
    severity: medium
  - summary: >-
      computeDuration on a cue-less WebM or MKV may read far into a multi-gigabyte file.
    evidence: |-
      mediabunnyAdapter.readProbe always calls input.computeDuration(); not measured on large files.
    location: >-
      frontend/lib/clipping/mediabunnyAdapter.ts
    severity: medium
  - summary: >-
      Real multi-gigabyte files and real MOV, WebM, MKV recordings were not exercised; the browser check used a generated 2 second MP4.
    evidence: |-
      Harness results below; Story 31.2 owns a real-file check.
    severity: medium
  - summary: >-
      A single Mediabunny read cannot be interrupted; worker ops check the signal only between steps.
    evidence: |-
      MediaEngineAdapter.open and readProbe take no AbortSignal.
    location: >-
      frontend/lib/clipping/worker/handler.ts
    severity: low
  - summary: >-
      The worker chunk in a production build is unverified until a route loads the client (Story 31.12).
    evidence: |-
      npm run build passes, but no route imports lib/clipping/client yet; dev Turbopack emitted turbopack-worker-*.js.
    severity: low
  - summary: >-
      Output spec is not yet checked against the Story 29.1 constraint-map (31.9) or mirrored in Python (31.13).
    evidence: |-
      CA-5 places limits in the constraint-map; no cross-check test exists yet.
    location: >-
      frontend/lib/clipping/outputSpec.ts
    severity: low
  - summary: >-
      No third-party notices file records the bundled MPL-2.0 Mediabunny.
    evidence: |-
      The repository has no notices file to update.
    severity: low
  - summary: >-
      The unsupported message is not announced by a live region when it replaces the checking status line.
    evidence: |-
      Focus moves to its heading only after Check again; revisit when 31.12 mounts the gate.
    location: >-
      frontend/components/clipping/ClippingCapabilityGate.tsx
    severity: low
---

<intent-contract>

## Intent

**Problem:** Epic 31 (Video Clipping Studio) needs one tested in-browser media base before any clipping feature: capability detection, a probe, a streamed demux and decode abstraction that runs in a worker, and the single shared timeline mapping (CA-3). Unsupported browsers must fail with a clear message, never a broken editor.

**Approach:** Pick and pin one maintained, permissively licensed WebCodecs media library, wrap it behind a small adapter interface in `frontend/lib/clipping/`, build pure modules (timeline mapping, output spec, capability decision) and worker plumbing (typed protocol, handler, module worker entry, main-thread client), plus a Paper Style capability gate and message. Record D-1 to D-7 and CA-1 to CA-7 as an addendum to the rich-media architecture spine.

## Boundaries & Constraints

**Always:** All media code under `frontend/lib/clipping/` (CA-1); heavy work in a module worker, cancellable by `AbortSignal` (CA-2); one timeline-mapping module (CA-3); no third-party CDN loads, the library is bundled from npm (CA-6); the library is loaded only by dynamic import inside the worker path; nothing in `lib/clipping` is imported by any existing route; consumers close every yielded frame; plain copy with no emoji, em-dash, or double-dash; 44px targets; WCAG AA.

**Block If:** No maintained library with an acceptable licence (MIT, Apache-2.0, BSD, MPL-2.0) can demux MP4, MOV, WebM, MKV and mux MP4 with H.264 and AAC.

**Never:** No Clips page, navigation, upload, or editor UI (31.12 and later). No backend change. No rendering on the API host. No GPL, AGPL, or static-linked LGPL code. No whole-file reads.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Probe | Local MP4/MOV/WebM/MKV `File` | duration, width, height, rotation, frame rate, codecs, has-audio, container, byte size | Unknown container: `unsupported_file`; no video: `no_video_track` |
| Decode range | handle, `[start, end)`, signal | async frames in order, progress 0 to 1 | Invalid range: `invalid_range`; abort: `aborted`, undelivered frames closed |
| Worker crash | pending requests | all reject `worker_failed`; next request starts a new worker | plain message |
| Unsupported browser | no WebCodecs, phone, no H.264/AAC decode | capability message naming a current desktop Chrome or Edge, no editor | detection failure also unsupported |
| No local encode | decode ok, H.264 or AAC encode or OffscreenCanvas missing | `local_export_unavailable` (cloud only) | n/a |
| Timeline | trim, keep-segments null, empty, overlapping, adjacent, out of trim | merged pieces, contiguous clip time, microsecond rounding | `RangeError` on non-finite or reversed input |

</intent-contract>

## Code Map

- `frontend/lib/clipping/timeline.ts` -- CA-3 mapping: `buildClipTimeline`, `sourceToClipTime`, `clipToSourceTime`, `mapSourceRangeToClip`, `sourceRangesForClip`, `roundTime`.
- `frontend/lib/clipping/outputSpec.ts` -- shared output spec for 31.9 and 31.13: `getClipOutputSpec(aspect, quality)`, codec string constants.
- `frontend/lib/clipping/capabilities.ts` -- `detectClippingCapabilities(env)`, `decideClippingSupport(caps)`, `createBrowserCodecEnvironment()`, `isMobileNavigator()`.
- `frontend/lib/clipping/engine.ts` -- adapter interface (`MediaEngineAdapter`, `MediaInputHandle`, sample types), `ClippingError` with plain messages.
- `frontend/lib/clipping/mediabunnyAdapter.ts` -- the only Mediabunny importer (dynamic import, `BlobSource` ranged reads).
- `frontend/lib/clipping/probe.ts`, `decodeStream.ts` -- `probeMediaFile`, `decodeVideoRange`, `decodeAudioRange`, `sampleVideoFrames`, `guardSampleStream`.
- `frontend/lib/clipping/worker/{protocol,handler,media.worker}.ts`, `client.ts` -- typed worker protocol, handler, module worker entry, `createMediaWorkerClient`.
- `frontend/components/clipping/ClippingCapabilityGate.tsx`, `ClippingCapabilityMessage.tsx` -- the gate for the future Clips area.
- Reference style: `frontend/components/campaigns/DocumentSlidePreview.tsx` (Paper Style border and offset shadow), `frontend/proxy.ts` (route auth).

## Tasks & Acceptance

**Execution:**
- `frontend/package.json`, `package-lock.json` -- pin `mediabunny` 1.66.0 exactly -- library decision below.
- `frontend/lib/clipping/*` -- build the modules in the Code Map -- CA-1 to CA-3, CA-6.
- `frontend/components/clipping/*` -- gate and message -- D-5.
- `frontend/__tests__/lib/clipping/*`, `frontend/__tests__/components/ClippingCapabilityGate.test.tsx` -- fakes-based engine tests, pure logic tests, bundle-boundary test.
- `_bmad-output/planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md` -- append the Epic 31 addendum.
- `_bmad-output/implementation-artifacts/epic-31-context.md` -- create with a Decisions and API Surface (Story 31.1) section.

**Acceptance Criteria:**
- Given D-1 to D-7 and CA-1 to CA-7, when the foundation lands, then they are recorded as an addendum to the rich-media spine stating the no-rendering-on-the-API-host invariant is unchanged.
- Given `frontend/lib/clipping/`, when built, then it exposes capability detection, a probe, and a demux and decode stream abstraction using one pinned permissively licensed library.
- Given a browser or device lacking a required capability, when the gate renders, then a message names what is needed and no editor is rendered.
- Given vitest with jsdom, when run, then engine modules are tested through fakes and timeline and capability decisions directly.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 22 (high 0, medium 9, low 13)
- defer: 8 (high 0, medium 3, low 5)
- reject: 6 (high 0, medium 0, low 6)
- addressed_findings:
  - `[medium]` `[patch]` Local default could pick a software 1080p encode when only 720p had hardware: `decideClippingSupport` now picks `localQuality` from the hardware-covered quality and `preferredExport` local only then.
  - `[medium]` `[patch]` `run()` threw synchronously when the worker could not be created: now rejects with `worker_failed`.
  - `[medium]` `[patch]` `messageerror` left requests hanging: the client now fails pending requests on it.
  - `[medium]` `[patch]` `hasWorker` ignored module-worker support: `supportsModuleWorker` probes the `type` option.
  - `[medium]` `[patch]` A duplicate request id rejected the live request: the handler now ignores it.
  - `[medium]` `[patch]` Probe ignored cancellation: probe and decode-summary check the signal after open and between steps.
  - `[medium]` `[patch]` The handle could be disposed while the decoder was still closing: `guardSampleStream` awaits `return()` after a clean break (not on abort).
  - `[medium]` `[patch]` The real adapter had no automated test: added `mediabunnyAdapter.test.ts` with a mocked library (container mapping, unsupported format, probe fields, cleanup, dispose guard, rotation).
  - `[medium]` `[patch]` Harness results were not recorded although the context file said so: recorded below.
  - `[low]` `[patch]` Progress could stop below 1 when media ended early, and never fired for empty timestamp lists: both fixed.
  - `[low]` `[patch]` Use after dispose and half-specified `draw` sizes: plain error and RangeError.
  - `[low]` `[patch]` Android tablets in desktop mode passed as desktop: Linux plus touch (not X11 or CrOS) now counts as mobile.
  - `[low]` `[patch]` Gate re-ran detection when the parent passed a new inline `detect`: read through a ref, effect keyed on retries only.
  - `[low]` `[patch]` A failed check was labelled as missing WebCodecs: new `check_failed` reason and `checkFailedSupport()`.
  - `[low]` `[patch]` Focus was lost after "Check again": the heading takes focus when the message returns.
  - `[low]` `[patch]` Fixed heading id and `role="alert"` on the card: `useId` and a labelled region.
  - `[low]` `[patch]` Gate's dynamic import was undone by the message's static import: the gate imports the small pure module statically; the boundary test now also covers `components/clipping`.
  - `[low]` `[patch]` Boundary test too loose: allowed importers narrowed to `app/**/clips/`, client must be dynamically imported, no absolute URL at all in clipping code.
  - `[low]` `[patch]` Unknown worker errors left no trail: logged to the worker console, still plain on the main thread.
  - `[low]` `[patch]` Missing tests for progress throttling, hardware-only encoder support, `postMessage` throwing, worker creation failing, sampling abort.
  - `[low]` `[patch]` "Zero dependencies" claim corrected; spine addendum gained `TRANSCRIPTION_PROVIDER` and a trailing newline; deferred-work gained the Story 31.1 section the context file cites.
  - `[low]` `[patch]` epic-31-context.md updated for all of the above.

## Design Notes

**Library decision (researched 2026-11-30).** Candidates compared:

| Library | Licence | Recency | Containers | Notes |
|---|---|---|---|---|
| **Mediabunny** 1.66.0 | MPL-2.0 (file-level copyleft, fine to bundle unmodified) | 1.66.5 on 2026-11-26; 1.66.0 published 2026-11-13 | Read and write MP4, MOV, WebM, MKV (plus MP3, WAV, Ogg, ADTS, FLAC, TS) | Pure TypeScript, no runtime dependencies (it pulls in only `@types/dom-webcodecs` and `@types/dom-mediacapture-transform`), tree-shakable, lazy ranged reads (`BlobSource`), WebCodecs decode and encode sinks and sources, runs in workers, typed. Unpacked 11.9 MB on npm but only used parts are bundled. |
| mp4-muxer plus mp4box.js | MIT plus BSD-3-Clause | mp4-muxer deprecated on npm ("superseded by Mediabunny"); mp4box 2.6.0 updated 2026-11-20 | MP4 only in and out | Two libraries, no WebM or MKV demux, no decode helpers. |
| web-demuxer | MIT core, but `lib/` holds FFmpeg-derived code under LGPL | 4.0.0, metadata modified 2025-12-20 | Many (WASM FFmpeg demuxer) | Demux only (no muxing), WASM file to self-host, LGPL portion. |
| ffmpeg.wasm (`@ffmpeg/ffmpeg` 0.12.15, `@ffmpeg/core` GPL-2.0-or-later) | MIT wrapper, GPL core | wrapper modified 2025-04-07 | Everything | GPL core excluded by licence; ~30 MB WASM; whole-file in-memory FS, no hardware encode. Fallback consideration only. |

Decision: **Mediabunny, pinned at exactly 1.66.0** (published 2026-11-13, at least two weeks before 2026-11-30). One library covers demux (all four input containers), WebCodecs decode, encode, and fast-start MP4 muxing with H.264 and AAC, with bounded memory on large local files. Sources (checked 2026-11-30): npm registry metadata (`npm view mediabunny`, `mp4-muxer`, `mp4box`, `web-demuxer`, `@ffmpeg/ffmpeg`, `@ffmpeg/core`), https://mediabunny.dev/guide/introduction, https://github.com/Vanilagy/mediabunny, https://github.com/bilibili/web-demuxer (licence note).

**Worker bundling.** `client.ts` creates `new Worker(new URL("./worker/media.worker.ts", import.meta.url), { type: "module" })`; Turbopack detects this form (Next 16 docs, `08-turbopack.md`, magic comments section lists `new Worker()` among supported expressions) and emits the worker as its own chunk on the app origin. Mediabunny is imported only through `import("mediabunny")` in `mediabunnyAdapter.ts`, which only the worker imports. `client.ts` imports `client-only`, so a server import fails the build. A boundary test enforces all of this.

**Hardware encoder signal.** `isConfigSupported` with `hardwareAcceleration: "prefer-hardware"` is the hint used for the Local or Cloud default; Story 31.9 still measures the real encode rate (D-1).

## Verification

**Commands:**
- `npx vitest run` (in `frontend/`) -- expected: all pass (586 before plus the new tests).
- `npx tsc --noEmit` -- expected: clean.
- `npm run build` -- expected: passes.

**Manual checks:**
- A temporary harness page in a real Chromium browser generates an MP4 with Mediabunny, probes it and decodes frames and audio through the worker, then is deleted before commit.

## Auto Run Result

Status: done

**Summary.** Browser media engine foundation for Epic 31: Mediabunny 1.66.0 pinned; `frontend/lib/clipping/` with timeline mapping (CA-3), shared output spec, capability detection and decision, adapter boundary, probe, demux and decode streams, typed worker protocol, worker handler and entry, main-thread client; a Paper Style capability gate and message; the Epic 31 addendum on the rich-media spine; `epic-31-context.md`.

**Files changed.**
- `frontend/package.json`, `frontend/package-lock.json`: `mediabunny` 1.66.0 (exact).
- `frontend/lib/clipping/{timeline,outputSpec,capabilities,engine,mediabunnyAdapter,probe,decodeStream,client,index}.ts`, `worker/{protocol,handler,media.worker}.ts`: the engine.
- `frontend/components/clipping/ClippingCapabilityGate.tsx`, `ClippingCapabilityMessage.tsx`: gate and message (not mounted anywhere; 31.12 mounts them).
- `frontend/__tests__/lib/clipping/*` (timeline, capabilities, engine, worker, mediabunnyAdapter, boundaries, fakes) and `frontend/__tests__/components/ClippingCapabilityGate.test.tsx`.
- `_bmad-output/planning-artifacts/architecture/.../ARCHITECTURE-SPINE.md`: appended addendum.
- `_bmad-output/implementation-artifacts/epic-31-context.md` (new), this story file, `deferred-work.md` (appended), `sprint-status.yaml` (31-1 done, epic-31 in-progress).

**Review.** 22 patches applied (0 high, 9 medium, 13 low), 8 deferred, 6 rejected (lockfile "missing" was only excluded from the review diff; the banned-dash regex uses `—–` escapes and only looked garbled in the diff file's encoding; `bg-white` card matches existing Paper Style cards; the repeated requirement line is intentional; contrast uses existing ink and graphite tokens; D-1 to D-7 wording follows the brief). Follow-up review recommended: true (score 3 x 9 + 13 = 40).

**Verification.**
- Real browser (Claude desktop app Chromium browser pane, 2026-11-30, `next dev` with Turbopack on a temporary public route, removed before commit): capabilities all true including hardware H.264 encode at 1080x1920 and 720x1280, decision `full`; generated a 2 second 640x360 H.264 plus AAC MP4 (40,514 bytes) with Mediabunny in the page; through the module worker: probe returned container mp4, duration 2.005 s, 640x360, rotation 0, 30 fps, avc plus aac 48 kHz stereo; video decode of 0.5 to 1.5 s returned 30 frames (first 0.5, last 1.467) with progress reaching 100; audio decode returned 94 blocks; abort returned `aborted`; a 1,000 byte junk file returned `unsupported_file`. The worker loaded from `/_next/static/chunks/turbopack-worker-...js` on the app origin.
- Only through fakes or mocks: abort timing, ownership and cleanup, throttling, client crash handling, the adapter's container and error mapping, all capability decisions, the gate.
- `npx vitest run`: 46 files, 719 passed, 0 failed (586 before plus 133 new); `npx tsc --noEmit` clean; eslint clean on the new files; `npm run build` passes.

**Residual risks.** See the `deferred` frontmatter: non-H.264/AAC inputs, duration scans on cue-less MKV/WebM, no real large-file run yet, production worker chunk unverified until 31.12.
