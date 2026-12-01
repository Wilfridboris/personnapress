# Third-party notices

Third-party code and model files shipped with the PersonnaPress web app that are not ordinary npm dependencies of the build tooling. Each is used unmodified under the licence named. Full licence texts: `third_party_licenses/Apache-2.0.txt`, `third_party_licenses/MPL-2.0.txt` and `third_party_licenses/OFL-1.1-Inter.txt`. Neither MediaPipe package nor the model ships a NOTICE file.

## Mediabunny 1.66.0

- Use: reading, decoding and writing media files in the browser (Epic 31 clipping, `frontend/lib/clipping/mediabunnyAdapter.ts`).
- Licence: Mozilla Public License 2.0 (MPL-2.0).
- Source: https://github.com/Vanilagy/mediabunny (npm package `mediabunny`, pinned exactly).

## MediaPipe Tasks Vision 1.2.3

- Use: in-browser face detection for clip reframe (Story 31.7, `frontend/lib/clipping/reframe/mediapipeDetector.ts`), loaded lazily inside the media worker.
- Licence: Apache License 2.0.
- Source: https://github.com/google-ai-edge/mediapipe (npm package `@mediapipe/tasks-vision`, pinned exactly).
- Self-hosted files: `vision_wasm_internal.js` and `.wasm`, `vision_wasm_module_internal.js` and `.wasm` (about 14.7 MB per binary), copied from `node_modules` into `frontend/public/vendor/mediapipe/tasks-vision-1.2.3/` by `frontend/scripts/copy-reframe-assets.mjs` (the `predev` and `prebuild` npm scripts; the folder is gitignored).
- Note: the library contains a usage logger that posts to a Google endpoint with `fetch`. Before the library loads, the media worker refuses `fetch`, `XMLHttpRequest`, `importScripts` and `sendBeacon` requests to any other origin and removes `WebSocket` (`frontend/lib/clipping/reframe/originGuard.ts`). Checked in Chromium on 2026-11-30: the logger's POST was refused.

## BlazeFace short-range face detection model (float16, version 1)

- Use: the model run by the MediaPipe face detector.
- File: `frontend/public/vendor/mediapipe/models/blaze_face_short_range.tflite` (229,746 bytes, SHA-256 `b4578f35940bf5a1a655214a1cce5cab13eba73c1297cd78e1a04c2380b0152f`), committed.
- Licence: Apache License 2.0, as stated for the MediaPipe face detector models (model card linked below; the PDF itself was not re-read for this notice).
- Source: https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite, listed in the MediaPipe face detector guide (https://ai.google.dev/edge/mediapipe/solutions/vision/face_detector) with its model card (https://storage.googleapis.com/mediapipe-assets/MediaPipe%20BlazeFace%20Model%20Card%20(Short%20Range).pdf). Downloaded once at development time; never fetched at runtime.

## Inter (variable font) 4.x, via `@fontsource-variable/inter` 5.3.0

- Use: the caption font (Story 31.8), drawn into clip previews and exported clip frames (`frontend/lib/clipping/captions/fonts.ts`). Embedding in rendered video is permitted by the licence.
- Licence: SIL Open Font License 1.1 (OFL-1.1). Copyright 2016 The Inter Project Authors (https://github.com/rsms/inter). Full text with the copyright line: `third_party_licenses/OFL-1.1-Inter.txt` (the package's `LICENSE`, unmodified).
- Source: npm package `@fontsource-variable/inter` version 5.3.0 (published 2026-07-19), fetched once at development time with `npm pack`; not a runtime dependency.
- Self-hosted files, committed unmodified under `frontend/public/fonts/captions/` and served from the app's own origin (never a CDN): the seven `wght-normal` unicode subsets `inter-{latin,latin-ext,cyrillic,cyrillic-ext,greek,greek-ext,vietnamese}-wght-normal.woff2` (218,512 bytes in total). SHA-256: latin `3100e775e8616cd2611beecfa23a4263d7037586789b43f035236a2e6fbd4c62`, latin-ext `34b9c504cab7a73e37b746343a449132e56cf7b5481af2cb81dc74dcff25c956`, cyrillic `71d5ee93cc1e9f1d520a3a8b66456de18c7879d8df09d57fcd2eaff75fef0075`, cyrillic-ext `ca157063339ac4ad418f214f3abfed119b0798ab4d377386ce5c9e5a7a435ebd`, greek `1be3448e292fbf05ffe176fe1e43f135013d50b1e7d324ad1a558f623d3bb6f6`, greek-ext `6e9e020a25f9b56d418f2c085b1d3c09725a4da23fe693a5b463064606732190`, vietnamese `5c66f9e07e90c6d4ac4922cc68d60de26c17b1858e677fb5e603fce3952b3ff2`.
- The font is used under its own name inside the app's canvas only (family name "PersonnaPress Captions" is a local alias for loading, not a renamed or modified font).
