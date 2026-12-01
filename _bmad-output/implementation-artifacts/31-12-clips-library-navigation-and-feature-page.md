---
story: 31.12
key: 31-12-clips-library-navigation-and-feature-page
title: Clips library, navigation, and feature page
status: done
baseline_revision: 09d4a01
review_loop_iteration: 0
followup_review_recommended: true
deferred:
  - summary: >-
      Selected recording files stay in tab memory after sign-out or Client switch.
    evidence: |-
      lib/clipping/sessionFiles.ts keeps a module Map until reload; no sign-out hook clears it.
    location: >-
      frontend/lib/clipping/sessionFiles.ts
    severity: low
  - summary: >-
      The library shows clip counts, not a per-clip list; phones see counts and the transcript only.
    evidence: |-
      AC1 wording can be read as a per-clip list; the brief asked for counts by status.
    location: >-
      frontend/components/clipping/library/ClipsLibrary.tsx
    severity: low
  - summary: >-
      Feature page JSON-LD offer is price 0 (trial), as on the other feature pages.
    evidence: |-
      Blind review noted that an AggregateOffer with the plan range would be more exact.
    location: >-
      frontend/app/(public)/ai-video-clip-maker/page.tsx
    severity: low
---

# Story 31.12: Clips library, navigation, and feature page

<intent-contract>
As a user, I want one place to see recordings and clips, so that I can find and reuse them.

Acceptance criteria (epics-video-clipping.md):
- Given the app navigation, when a Client is selected, then a Clips entry lists recordings with status and, per recording, its clips with status (suggested, accepted, exported, in Campaign), with empty, loading, and error states.
- Given mobile width, when the Clips area is opened, then the library is readable using the Epic 22 mobile patterns and the editor shows the desktop-only capability message.
- Given the marketing site, when the feature page is added, then its H1 and title follow the Feature plus Action plus Platform naming rule, with metadata and JSON-LD, and no claim the product does not deliver.

Orchestrator brief (2026-12-01), summarised: step 0 fixes the clip-to-Campaign tests after the Threads video merge (tests only); routes `clients/[id]/clips` (library: name, duration, plain status, clip counts by status, created date, open, delete with confirmation, empty, loading, error, usage, open a new recording) and `clips/[recordingId]` (one step at a time: resume audio, transcribe, suggestions and studio, file kept in memory per recording, capability gate on unsupported devices, no horizontal scroll at 375 px); a Clips nav entry with icon, active state and `aria-current`; `CLIPS_ROUTES_AVAILABLE = true`; the clip-to-Campaign confirm step lets the user choose platforms (video platforms ticked, others unticked "text only" with the reason, unconnected not listed, at least one, server validates against connections); production wiring check (worker chunk, fonts, MediaPipe from own origin; `prebuild`; CSP notes as documentation unless a CSP exists); a marketing feature page claiming only what is built; housekeeping (third-party notices, gate live region, delete-clip route only if small); a real-browser check.
</intent-contract>

## Plan and decisions

See `epic-31-context.md`, section "Decisions and API Surface (Story 31.12, 2026-12-01)". Key decisions: a text-only Campaign from a clip is refused (409 `NO_VIDEO_PLATFORM`); Instagram is never offered as text only; the delete-clip route stays deferred.

## Verification

- `backend`: `C:\code\PersonnaPress\backend\.venv\Scripts\python.exe -m pytest -q` (whole tree)
- `frontend`: `npx vitest run`, `npx tsc --noEmit`, `npm run build` (boundaries test included)
- Real-browser check: harness with fake APIs under `next dev` and `next build` plus `next start` (Option B), recorded in the context doc.

## Spec Change Log

- 2026-12-01: spec file created at review time (the build ran inline from the orchestrator brief).

## Review Triage Log

### 2026-12-01 — Review pass
- note: the four reviewers read the diff from a file (`git diff 09d4a01 -- backend frontend`, about 3,250 lines) instead of having it pasted into their prompts, because of its size.
- intent_gap: 0
- bad_spec: 0
- patch: 22 (high 0, medium 7, low 15)
- defer: 3 (low 3)
- reject: 8
- addressed_findings:
  - `[medium]` `[patch]` No body and no video platform answered 422 NO_PLATFORM_SELECTED; restored 409 NO_VIDEO_PLATFORM with its message, test added.
  - `[medium]` `[patch]` A failed background refetch replaced the recording page (and unmounted the editor) or the library list with the error; cached data now stays with an out-of-date notice.
  - `[medium]` `[patch]` Library used CSS order so reading order differed from visual order on phones; restored DOM order.
  - `[medium]` `[patch]` Focus was lost after deleting a recording; focus moves to the Recordings heading and the deletion is announced.
  - `[medium]` `[patch]` H1 lacked the feature name and the title lacked the action (naming rule); both now carry Feature plus Action plus Platform, test checks each part.
  - `[medium]` `[patch]` Request body between browser and route untested; added a fetch-level test of clipCampaignApi.create and a route test that the body is a single top-level optional model.
  - `[medium]` `[patch]` Clip count query only checked for keywords; test now checks each FILTER condition, its bound value and the discarded exclusion.
  - `[low]` `[patch]` Unknown platform names reported as "not connected"; schema now refuses unknown names.
  - `[low]` `[patch]` Overlapping counts read like separate totals; line now gives the clip total split by status, then exported and in Campaign as facts.
  - `[low]` `[patch]` Raw "exported" literal in the count query; named constant tied to clip_export by a test.
  - `[low]` `[patch]` 422 for a malformed id retried with Try again; treated as not found.
  - `[low]` `[patch]` Delete 404 (already deleted elsewhere) showed an error; treated as deleted.
  - `[low]` `[patch]` "Choose a video platform" alert not re-announced and doubly referenced; remounted per click, describedby removed.
  - `[low]` `[patch]` Disabled platform reason dimmed below AA; only the name is dimmed.
  - `[low]` `[patch]` Created state did not say where video and text went; status line now does.
  - `[low]` `[patch]` Unsafe cast in the capability gate; explicit narrowing.
  - `[low]` `[patch]` Transcript scroll had no fallback outside its box and no test; fallback and test added.
  - `[low]` `[patch]` Proxy allowlist for the feature page untested; proxy test added.
  - `[low]` `[patch]` Page claims not tied to constants; test ties 15 to 90 seconds and the style count to the code.
  - `[low]` `[patch]` Feature page: Twitter image missing, no link to pricing, hover on static cards, phone FAQ overclaimed clips; all fixed.
  - `[low]` `[patch]` Recording tab title generic and no h1 while loading; tab title set from the file name, hidden h1 added.
  - `[low]` `[patch]` Mixed "Audio" and "sound" in status labels; labels use Audio throughout. Clips URL helpers consolidated in lib/routes.ts and the nav href encodes the id.

## Auto Run Result

- Summary: Clips library and recording pages mounted (the whole Epic 31 studio is now reachable), Clips navigation entry, route flag on, platform choice in the clip-to-Campaign step (server validated, text only optional, text-only Campaign refused), capability gate live region, browser-check fixes, AI Video Clip Maker feature page with sitemap, llms.txt, footer and proxy entries, context and deferred notes.
- Files: see the commits from 0bcc56e to the final Story 31.12 commit (backend recordings list counts, clip campaign selection, copy job filter, retry check; frontend routes, library components, session files, nav, gate, campaign action, feature page; tests on both sides; docs).
- Review: 22 patches applied, 3 deferred, 8 rejected (fetchAPI already sets JSON content type; publish skips empty text so unchosen platforms are clean; text-only legs unchanged from 31.10; shared client query key matches the existing pages; truncation test cosmetic; others noise).
- Follow-up review recommended: true (patched: high 0, medium 7, low 15; score 3 x 7 + 15 = 36).
- Verification: backend pytest whole tree, frontend vitest, tsc, next build, all green before the final commit (numbers in the final report); real-browser check Option B in next dev and in next build plus next start.
- Residual risks: the real server flow with a signed-in user and real face detection are not verified in a browser (see deferred-work).
