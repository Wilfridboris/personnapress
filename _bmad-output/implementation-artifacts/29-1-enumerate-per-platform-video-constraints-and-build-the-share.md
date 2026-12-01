---
status: done
baseline_revision: 07df311943f4b60420ae031eed70e4fd1546fc1b
review_loop_iteration: 0
followup_review_recommended: true
deferred:
  - summary: >-
      video_format_blocker has no runtime call site; the phase gate is enforced by a test over PUBLISHABLE_FORMATS_BY_PLATFORM.
    evidence: |-
      No video format is publishable yet; each format story (29.4 to 29.10) wires the blocker into its own pre-publish check.
    location: >-
      backend/app/services/video_constraints.py video_format_blocker
    severity: medium
  - summary: >-
      video_limits is attached to image Story legs too, because the payload builder does no media lookup.
    evidence: |-
      Story 29.2 knows the selected item's media_type and should gate it; the UI ignores video_limits for an image Story until then.
    location: >-
      backend/app/routers/campaigns.py _video_limits_for
    severity: low
  - summary: >-
      The ffprobe family name is read as MP4 and cannot tell MOV from MP4.
    evidence: |-
      Only the 29.2 probe can pass the major brand; documented in epic-29-context.md.
    location: >-
      backend/app/services/video_constraints.py _CONTAINER_ALIASES
    severity: low
  - summary: >-
      The hardcoded-limit guard is a heuristic and can miss small values in unrelated wording.
    evidence: |-
      A stricter scan would flag ordinary timeouts and sizes; code review keeps the AD-9 rule.
    location: >-
      backend/tests/test_video_constraints_guard.py
    severity: low
---

# Story 29.1: Enumerate per-platform video constraints and build the shared constraint-map

<intent-contract>
Story 29.1 "Enumerate per-platform video constraints and build the shared constraint-map" (Epic 29, sprint key 29-1-enumerate-per-platform-video-constraints-and-build-the-share), built unattended on feat/rich-media-publishing.

1. Verify, from current official docs with URL and date, the video constraints for Instagram Reel, Instagram video Story, Facebook Reel, Facebook video Story, X video, LinkedIn native video, Threads video and Threads carousel media: containers, video and audio codecs, min and max duration, aspect range and recommendation, min and max dimensions, frame rate, max file size, max bitrate if documented, ingest method (pull URL or push chunks), permissions versus existing grants (record any new scope, change none), processing status endpoint and wait guidance. Silent or contradictory docs go on a "Needs live account verification" list.
2. Also record TikTok video and YouTube Shorts as "planned, Epic 32" without registering them as platforms or formats.
3. One typed, frozen constraint-map keyed by (platform, post_format) in or next to platform_limits.py, with a lookup and a pure validation function over probed metadata (duration, width, height, container, video codec, audio codec, frame rate, byte size, has-audio) returning plain-language violations naming the failed constraint (no em-dash, no double-dash). Single source, with a test that fails if another backend module hardcodes a video limit. Expose the map to the frontend through an API payload consistent with how media_limits is delivered.
4. Decide the video post_format keys against the existing enum (reel, story, video exist since 9b124bc58957); decide how image and video Stories are told apart. Migration only if truly missing. Nothing selectable or publishable yet.
5. Implement the "format blocked while its constraints are incomplete" AC as data (a completeness flag per entry) with a helper later stories check, and a test.
Also: create epic-29-context.md in the shape of epic-28-context.md with a "Verification Results (Story 29.1)" section; deferred items to the end of deferred-work.md; sprint-status story done and epic-29 in-progress; one commit.
</intent-contract>

## Acceptance Criteria

- Given OQ-7, when the docs are reviewed for each video format, then duration, aspect ratio, dimensions, codec and container, and maximum file size are recorded for Instagram Reel and Story, Facebook Reel and Story, X Video, LinkedIn Native Video, and Threads video (Verification Results in epic-29-context.md; values in `video_constraints.py`).
- Given the values, when the module is built, then it exposes the constraints keyed by `(platform, post_format)` as the single source for the 29.2 validator and any publish-time guard, and no other module hardcodes a video limit (guard test).
- Given the phase gate, when the map is incomplete for a format, then that format is blocked (`complete`, `video_format_blocker`, and a test over `PUBLISHABLE_FORMATS_BY_PLATFORM`).

## Code Map

- `backend/app/services/video_constraints.py` (new): `VideoConstraints`, `VideoMetadata`, `IngestMethod`, `DocSource`, the eight Epic 29 entries in `VIDEO_CONSTRAINTS`, planned `TIKTOK_VIDEO` and `YOUTUBE_SHORT` in `PLANNED_VIDEO_CONSTRAINTS`, `video_constraints`, `planned_video_constraints`, `video_constraints_complete`, `video_format_blocker`, `validate_video`, `check_video`, `normalize_container`, `normalize_codec`, `requirements_summary`, `video_limits_payload`, `format_duration`, `format_bytes`.
- `backend/app/services/platform_limits.py`: `THREADS_CAROUSEL_RANGE` (2 to 20), not in `MEDIA_COUNT_RANGES`.
- `backend/app/schemas/campaign.py`: `VideoLimits`; `CampaignPostFormatState.video_limits`.
- `backend/app/routers/campaigns.py`: `_video_limits_for` next to `_media_limits_for`; the post-format state carries `video_limits`.
- `frontend/lib/types.ts`: `VideoLimits` and `CampaignPostFormatState.video_limits` (type only).
- `backend/tests/test_video_constraints.py`, `backend/tests/test_video_constraints_guard.py` (new).
- `_bmad-output/implementation-artifacts/epic-29-context.md` (new).

## Design Notes

See "Verification Results (Story 29.1, 2026-11-30)" and "Decisions and API Surface (Story 29.1, 2026-11-30)" in `epic-29-context.md`. Key decisions: a new module next to `platform_limits.py` rather than growing it; strict decimal sizes; a `None` rule is not enforced; contradictory docs resolved toward the stricter documented value unless that would refuse ordinary phone video (then not enforced and listed for live verification); one `story` key for image and video Stories, split by the selected item's `media_type`; no migration; `video_limits` on the post-format state like `media_limits`.

## Verification

- `backend/.venv/Scripts/python.exe -m pytest -q` (whole backend tree)
- `frontend`: `npx tsc --noEmit`, `npx vitest run`, `npm run build`

## Spec Change Log

(none)

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 28: (high 0, medium 8, low 20)
- defer: 4: (high 0, medium 1, low 3)
- reject: 3
- addressed_findings:
  - `[medium]` `[patch]` No test covered `video_limits` on the router path; added `test_post_format_state_carries_video_limits_on_story_legs_only` (Instagram and Facebook Story legs, feed leg None).
  - `[medium]` `[patch]` `min_bytes` was enforced but missing from the payload, schema, TS type and summary; added everywhere ("75 KB to 500 MB").
  - `[medium]` `[patch]` NaN or infinite probe values passed every comparison; `_readable` now reports them as unreadable.
  - `[medium]` `[patch]` Over-limit messages could read the same as the limit ("15 minutes ... at most 15 minutes", "300 MB ... up to 300 MB"); durations round up when over a maximum and sizes fall back to exact bytes.
  - `[medium]` `[patch]` The "Needs live account verification (Story 29.1)" list was referenced but not written; added to deferred-work.md.
  - `[medium]` `[patch]` 23.976 FPS was refused on Facebook with a message printing "24"; added `FRAME_RATE_TOLERANCE` (0.03) and three-decimal rate wording.
  - `[medium]` `[patch]` The summary hid enforced pixel and shape-range rules; one summary line per enforced rule family now.
  - `[medium]` `[patch]` `validate_video` returned [] for incomplete entries; it now appends the blocker sentence (`check_video` stays rule-only).
  - `[low]` `[patch]` Ranged shapes had no tolerance (1078x1920 refused on LinkedIn); relative tolerance at both ends; `_shape` made relative too.
  - `[low]` `[patch]` MP4 brands (mp41, mp42, iso2 to iso6, avc1, dash), 3GP brands and MIME parameters were not normalized; added.
  - `[low]` `[patch]` Lookups now accept Platform enums; maps are read-only (`MappingProxyType`); non-positive ratios refused in `__post_init__`.
  - `[low]` `[patch]` Payload sent the raw `mp4a` alias; codec lists normalized and the alias removed from the LinkedIn entry.
  - `[low]` `[patch]` Guard: reads with utf-8-sig, folds number expressions, catches lowercase names and string collections, counts only whole expressions, ignores timeouts unless the line talks about duration or length; six new fixture tests.
  - `[low]` `[patch]` `THREADS_CAROUSEL_VIDEO` built with `dataclasses.replace(THREADS_VIDEO, ...)`; test asserts they match.
  - `[low]` `[patch]` Wording: "an MP4", "a MOV", "0.97 seconds", "50 bytes" (not "0 KB").
  - `[low]` `[patch]` Tests: checked-on date from the constant, exclamation marks checked, clearer style loop, complete-entry list includes LinkedIn and Threads carousel, too-tall and LinkedIn width cases.
  - `[low]` `[patch]` Naming: `container_labels` renamed `container_summary`; TS `VideoLimits` numbers are required and nullable; schema and TS comments say image Stories ignore `video_limits`.

## Auto Run Result

**Summary.** OQ-7 resolved from current official docs (no live calls). New single constraint-map `backend/app/services/video_constraints.py` keyed by `(platform, post_format)` for the eight Epic 29 pairs plus planned Epic 32 TikTok and YouTube Shorts entries, with a pure `validate_video`, the `video_format_blocker` phase gate (Facebook Reel and Story blocked: no documented maximum file size), normalization helpers, a plain summary, and the `video_limits` payload on the post-format state. No migration, no new scopes, nothing selectable or publishable.

**Files.**
- `backend/app/services/video_constraints.py`: the constraint-map, validation, gate, payload.
- `backend/app/services/platform_limits.py`: `THREADS_CAROUSEL_RANGE`.
- `backend/app/schemas/campaign.py`: `VideoLimits`, `CampaignPostFormatState.video_limits`.
- `backend/app/routers/campaigns.py`: `_video_limits_for` wired into `build_post_format_state`.
- `frontend/lib/types.ts`: `VideoLimits` type and state field.
- `backend/tests/test_video_constraints.py`, `backend/tests/test_video_constraints_guard.py`: 55 tests.
- `_bmad-output/implementation-artifacts/epic-29-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Review.** 28 patches applied (8 medium, 20 low), 4 deferred to deferred-work.md (runtime call site for the blocker, image Story legs carrying `video_limits`, ffprobe family ambiguity, guard heuristic limits), 3 rejected (enforce media-type gating now, wire the blocker into a runtime path now, fetch more docs for unenforced recommendations).

**Follow-up review recommended:** true (patched medium 8, low 20; score 3 x 8 + 20 = 44).

**Verification.** After the review patches: backend whole tree pytest 2430 passed, 0 failed (baseline 2375 plus 55 new); frontend `npx tsc --noEmit` clean; `npx vitest run` 586 passed, 0 failed; `npm run build` succeeded. No live API calls.

**Residual risks.** Values come from docs only; the live verification list in deferred-work.md names the open points (Facebook file size, X dimensions, LinkedIn organic specs, wait times).
