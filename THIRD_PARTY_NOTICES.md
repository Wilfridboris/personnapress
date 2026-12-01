# Third-party notices

Third-party code and model files shipped with the PersonnaPress web app that are not ordinary npm dependencies of the build tooling. Each is used unmodified under the licence named. Full licence texts: `third_party_licenses/Apache-2.0.txt` and `third_party_licenses/MPL-2.0.txt`. Neither MediaPipe package nor the model ships a NOTICE file.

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
