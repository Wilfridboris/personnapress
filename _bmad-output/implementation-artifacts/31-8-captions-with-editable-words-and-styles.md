---
title: 'Story 31.8: Captions with editable words and styles'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_revision: 'bd01709e85f371dd365ad60ed595be93be3be3c5'
review_loop_iteration: 1
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md']
warnings: ['oversized']
---

# Story 31.8: Captions with editable words and styles

<intent-contract>

## Intent

**Problem:** Short clips are mostly watched without sound; they need burned-in captions the user can correct and style, and the browser preview, the browser export (31.9) and the cloud export (31.13) must draw exactly the same captions.

**Approach:** Store caption settings and word corrections on `clips.captions` (version 1). A pure, deterministic layout engine turns the clip's transcript words (corrected, on the clip timeline after pause cuts) into cues with lines, word boxes and highlight windows, measured through an injected measurer and pinned by a shared JSON fixture for the Python mirror. One canvas renderer draws a cue at a clip time in output pixels; the preview calls it scaled over the crop window, the export will call it per frame. Six style presets are data. Inter (OFL) is bundled and served from the app's own origin, loaded on the main thread and in the media worker before drawing.

## Boundaries & Constraints

- CA-3: every time goes through `mapSourceRangeToClip` / `timelineForClip`; CA-6: fonts are committed files under `public/fonts/captions/`, no runtime CDN.
- The source transcript is never modified; corrections never change timing.
- Server validates: v1 shape, known style id, enums, at most 1000 corrections, 40 code points per correction after cleaning (controls, bidi overrides, lone surrogates dropped), indexes without leading zeros inside the clip's trim word range; 409 discarded, 404 foreign; `export_stale` only when what an export draws changes.
- No migration (`clips.captions` exists). Manual line breaks deferred.

## I/O & Edge-Case Matrix

| Case | Result |
| --- | --- |
| Word inside a removed pause | dropped from the cues; its correction is kept (trim range) |
| Word straddling a cut | spans first kept part start to last kept part end |
| Empty correction | word hidden, its slot goes to the previous word's highlight |
| Every word hidden | no cues |
| Word wider than the frame | cue font shrinks to fit (min 12 px) |
| Very fast speech | max two lines and 3.5 s per cue; every word gets a highlight window |
| Single word | one cue, at least 0.6 s, clamped to the clip end |
| Opening bracket, closing punctuation, `%` | attached to the next or previous word |
| Non-Latin outside Inter subsets, emoji | drawn with the platform fallback font (seen in Chromium) |
| Fonts fail (Latin) | preview not drawn; plain message; worker op fails so export cannot proceed |
| Discarded clip | editor read-only |

</intent-contract>

## Code Map

- `backend/app/schemas/clip.py`: `ClipCaptionsRequest`, `CAPTION_STYLE_IDS`, `clean_caption_text`, caps.
- `backend/app/services/clipping/captions.py`: `store_captions`, `out_of_range_corrections`.
- `backend/app/routers/clips.py`: `PUT` and `DELETE .../clips/{clip_id}/captions`.
- `frontend/lib/clipping/captions/`: `model.ts`, `styles.ts`, `fonts.ts`, `layout.ts`, `render.ts`, `clipCaptions.ts`, `captionsApi.ts`, `captionsStore.ts`.
- `frontend/lib/clipping/worker/`: op `caption-fonts` (`prepareWorkerCaptionFonts`).
- `frontend/components/clipping/captions/CaptionOverlay.tsx`, `CaptionControl.tsx`; wired in `ClipStudioWorkspace.tsx`; `ClipPlayer` ref handle `seekClip`; slot context gains `segments`, `seekClip`.
- `shared/fixtures/clipping/caption_layout_cases.json`; `frontend/public/fonts/captions/*.woff2`; `THIRD_PARTY_NOTICES.md`, `third_party_licenses/OFL-1.1-Inter.txt`.

## Tasks & Acceptance

- [x] Data model v1 and routes with tests (validation, cleaning, range, stale, 409, 404).
- [x] Layout engine with fake measurer tests and shared fixture (vitest exact match, pytest shape check).
- [x] Six presets incl. word highlight (colour plus underline) and high contrast; Inter bundled, licence recorded.
- [x] Renderer with a recording fake context (draw order, highlight follows time, boxes, scale, shadow).
- [x] Preview overlay drawn from store listeners and a ResizeObserver, inside the crop window.
- [x] Editor: switch, style radio group drawn by the real renderer, position, size, capitals, word editor grouped by cue, inline correction, undo one or all, polite bounded status, cue seeks the player.
- [x] Real browser check of fonts (main thread and worker) and every preset over light and dark backgrounds.

## Design Notes

Layout algorithm is documented at the top of `layout.ts` precisely enough to re-implement (rounding named: `roundHalfUp`, `round2`, `roundTime`; explicit whitespace set; punctuation attachment by explicit sets). Captions are laid out over the whole output frame, also for a padded fit (bars are at the sides). The editor groups words by the uncorrected layout so groups do not move while editing. Saves are queued per clip in the captions store, so a change flushed on unmount still lands before the next editor's saves.

## Verification

- Backend: whole tree green; `tests/routers/test_clip_caption_routes.py` 28 tests.
- Frontend: whole vitest suite green; `npx tsc --noEmit` clean; `npm run build` passes.
- Real browser (desktop app Chromium pane, `next dev`, Turbopack, temporary harness page since deleted): main-thread `FontFace` load of all seven subsets from `localhost` in about 30 to 80 ms; the `caption-fonts` op in the classic Turbopack media worker loaded the faces and measured "Watch this part" at 900 weight 100 px as 770.07 px against 838.67 px for plain sans-serif (the real font is in use in the worker). Every preset was drawn over a light and a dark gradient and looked at in screenshots: all legible; the first outline width (0.2 of the font size) crowded word spacing in capitals, so it was reduced to 0.15. Accented Latin and Cyrillic draw in Inter; Japanese and an emoji drew with the system fallback fonts. Not looked at: the live overlay on a real playing video in the workspace (nothing mounts the workspace until 31.12), and the editor UI itself in a browser.

## Auto Run Result

Status: done
Review: two parallel reviewers (adversarial; edge cases and contracts). All findings fixed except right-to-left and no-space scripts, preview clipping of padded output to the player box,, which are in deferred-work with reasons.
