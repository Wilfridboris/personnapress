---
title: 'Publish X Multi-image'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '1bb56059b187cc5d967f80ea681d9e838bea907f'
baseline_revision: '1bb56059b187cc5d967f80ea681d9e838bea907f'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings: ['oversized']
deferred:
  - summary: >-
      X per-image alt text (media metadata endpoint) is not published; per-image text stays a PersonnaPress note.
    evidence: |-
      28.2 decided X ignores per-image text. Publishing alt text is an enhancement needing a product decision and one more thin call per image.
    location: >-
      backend/app/services/publish_dispatch.py x_multi_image_step
    severity: low
  - summary: >-
      A lost response after X created the tweet leaves it unrecorded; a retry posts again or hits duplicate content.
    evidence: |-
      Pre-existing engine design shared with X poll and thread: the record is written only after the step returns.
    location: >-
      backend/app/services/publishing.py run_resumable_publish
    severity: medium
  - summary: >-
      No run-level lock across a whole publish; overlapping runs of one leg can both upload and post.
    evidence: |-
      Same pre-existing gap as 28.3; narrowed here by the locked re-read and published re-check.
    location: >-
      backend/app/services/publishing.py _publish_x_multi_image
    severity: medium
  - summary: >-
      Media ids X rejects at post time are reused on every retry until the 23 hour window passes.
    evidence: |-
      prune_x_multi_image_progress drops by age only; live behavior of expired ids unknown.
    location: >-
      backend/app/services/publishing.py prune_x_multi_image_progress
    severity: low
  - summary: >-
      The earlier-plan stamp records the current edited content, not the content that went live.
    evidence: |-
      Inherited from the 28.3 carousel path, now in the shared helper.
    location: >-
      backend/app/services/publishing.py _stamp_published_from_earlier_plan
    severity: low
  - summary: >-
      X integration uses two hosts (api.twitter.com, api.x.com) and parses error bodies inconsistently.
    evidence: |-
      Pre-existing across integrations/twitter.py; the new call reads detail, title and errors[0].message.
    location: >-
      backend/app/integrations/twitter.py
    severity: low
---

<intent-contract>

## Intent

**Problem:** Story 28.2 made `(x, multi_image)` selectable with an ordered `media_refs` selection, but no publisher exists: the publish gate returns 422 ("X Multi-image publishing is not available yet.") and the dispatcher fails the leg.

**Approach:** Register one `(x, multi_image)` step that dispatches on an `action` kwarg (`upload`: one image through the existing chunked v2 upload; `post`: one tweet with the ordered `media_ids`), run it through `run_resumable_publish` with `refs_from`, route an active multi-image leg (stray-safe) in both dispatcher chains, and mark the pair publishable.

## Boundaries & Constraints

**Always:**
- Count range only from `X_MULTI_IMAGE_RANGE` via `media_count_range` (1 to 4). Never hardcode.
- X flow (verified 2026-11-30 against docs.x.com chunked upload guide and Create Post reference): `POST /2/media/upload/initialize` (JSON `media_type`, `total_bytes`, `media_category=tweet_image`), `POST /2/media/upload/{id}/append` (multipart `segment_index`, `media`, segments at most 5 MB), `POST /2/media/upload/{id}/finalize`; then `POST /2/tweets` with `media.media_ids` "in the order given", up to 4 photos. Reuse the existing `twitter.upload_media`; it already matches.
- `content.slides[i].caption` is never sent to X (28.2 decision). Per-image text gets explicit `SLIDE_CAPTION_LIMITS` / `SLIDE_CAPTION_HINTS` entries for `(x, multi_image)`; no UI branching.
- Resume: one progress record per upload and for the post; a retry never re-uploads a recorded image and never posts twice. Step names carry a fingerprint of the X account handle, ordered images, and caption. Unposted upload records older than 23 hours are rebuilt (X media ids expire, `expires_after_secs`).
- Capture: engine stamps `platform_post_id` (tweet id), permalink `https://x.com/{handle}/status/{id}` (best effort), status `published`; `campaign_posts` only (no `PublishedPost`). Failures mark the leg failed with a plain reason; tokens never logged or recorded.

**Block If:** none expected.

**Never:** No alt text / media metadata call, no image conversion, no new OAuth scope, no live API calls, no Approval Gate layout or attribute edits, no slides preview work (28.11), no changes to the X feed, poll, or thread paths beyond routing order.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | Approved, X multi_image leg, 3 refs, caption | 3 uploads in `media_refs` order, 1 tweet with `media_ids` in that order; leg `published` with tweet id and permalink | none |
| Too many | 5 refs | gate 422 and dispatcher failure "An X Multi-image post can have at most 4 images." | no X call |
| None selected | 0 refs | "needs between 1 and 4 images" | no X call |
| Upload fails mid-way | 2nd upload PlatformError | leg failed "X returned ...", first upload recorded | retry skips it |
| Post fails | tweet 4xx/5xx | leg failed; retry posts once, no re-upload | none |
| Edited selection | order changed after failure | old records pruned, fresh uploads | none |
| Stale uploads | unposted records over 23 hours | whole plan rebuilt | none |
| Earlier plan posted | post record from another plan | `already_published`, leg stamped with that tweet | no X call |
| Published leg | status published | `already_published`, nothing re-validated | none |
| Image unreachable | storage GET fails | plain reason "could not be loaded" | retry possible |
| Missing / non-image item | ref not in pool or video | plain reason | no X call |
| Stray multi_image row | active X leg is feed | feed path unchanged | none |

</intent-contract>

## Code Map

- `backend/app/integrations/twitter.py` L133 `upload_media` (INIT/APPEND/FINALIZE, reuse as is), L178 `create_tweet_with_media` (single id) -- add `create_tweet_with_media_ids(access_token, text, media_ids)` with `create_tweet`'s 401/429 handling.
- `backend/app/services/publish_dispatch.py` L201 `instagram_carousel_step` (pattern) -- add `(x, multi_image)` step, `XMultiImageError(PlatformError)`, image download helper (storage GET, mime from Content-Type, fallback by extension).
- `backend/app/services/publishing.py` -- L802 to L1084 carousel helpers: generalize `_resolve_carousel_images`, `prune_instagram_carousel_progress`, the earlier-plan stamp, and `_active_instagram_carousel_leg` into shared helpers (IG wrappers keep names and behavior); add `build_x_multi_image_step_calls`, `prune_x_multi_image_progress`, `_publish_x_multi_image`, `_active_x_multi_image_leg`; route at the top of the X branch in `dispatch_publish_for_platform` L1635 and `dispatch_publish` L1858 (before poll/thread). Permalink resolver as in `_publish_x_poll` L626.
- `backend/app/services/post_formats.py` L41 -- add `PostFormat.multi_image` to X publishable set.
- `backend/app/services/platform_limits.py` L119/L125 -- X entries in both slide maps.
- Tests: new `backend/tests/services/test_x_multi_image_publish.py` (pattern: `test_instagram_carousel_publish.py`); update `test_media_items_manager.py` L68 to L71, L811, L954 (X no longer gated; keep LinkedIn gated), `test_instagram_carousel_publish.py` L819 (X hint now present).

## Tasks & Acceptance

**Execution:**
- `backend/app/integrations/twitter.py` -- thin multi-id tweet call.
- `backend/app/services/publish_dispatch.py` -- registered step, plain error, download helper.
- `backend/app/services/publishing.py` -- shared helpers, plan builder, pruning, publisher, routing in both chains.
- `backend/app/services/post_formats.py`, `platform_limits.py` -- publishable, slide maps.
- Tests for every matrix row, the integration body, the step actions, the plan and fingerprint, routing in both chains, gate acceptance, and the slide maps; update tests that asserted X multi_image is gated.
- Docs: `epic-28-context.md` (Decisions and API Surface (Story 28.4)), `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with X Multi-image and 1 to 4 images, when published, then each image is uploaded through the chunked v2 flow and one post is created with the ordered `media_ids`, each step returning `PublishStepResult` and recorded in `publish_progress`.
- Given the post publishes, when the orchestrator finishes, then the leg holds the tweet id, permalink, and `published`, and Campaign status comes from `derive_campaign_status`.
- Given the composer, when X Multi-image is selected, then the format is publishable (no "Publishing soon") and the per-image text fields show the note that X does not publish per-image text.

## Spec Change Log

## Review Triage Log

### 2026-11-30 â€” Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 9 (high 0, medium 2, low 7)
- defer: 6 (high 0, medium 2, low 4)
- reject: 9 (high 0, medium 0, low 9)
- addressed_findings:
  - `[medium]` `[patch]` Published status was checked only on the dispatcher's snapshot; `_publish_x_multi_image` now returns `already_published` when the locked re-read shows the leg published (test added).
  - `[medium]` `[patch]` An earlier-plan post record without a ref would stamp the leg published with `platform_post_id=None`; such records are now ignored in both the X and Instagram publishers (test added).
  - `[low]` `[patch]` Creds without a handle fingerprinted every account as empty, so a reconnected account could reuse old media ids; the handle is now looked up once (test added).
  - `[low]` `[patch]` `create_tweet_with_media_ids` could raise a non-PlatformError on a non-JSON, non-dict, or null-data body, and read only `detail`; it now parses defensively and reads `detail`, `title`, or `errors[0].message`.
  - `[low]` `[patch]` A malformed storage URL (`httpx.InvalidURL`) escaped the plain load-failed message; now caught.
  - `[low]` `[patch]` A 200 non-image body (HTML error page), a GIF, or an image over X's 5 MB limit went to X; `_load_x_image` now refuses them with a plain message before any upload.
  - `[low]` `[patch]` Storage redirects failed as "could not be loaded"; the storage read now follows redirects.
  - `[low]` `[patch]` Verification gap: `_load_x_image` success path (header to mime, redirects) and empty body were never executed; tests added.
  - `[low]` `[patch]` Verification gap: tweet error tests asserted only the platform; they now assert status code and message per case, including 403 title and `errors[]`.
- rejected (noise): permalink resolver raising on the main path (the engine already isolates it); missing `@pytest.mark.asyncio` (asyncio auto mode; all tests ran and passed); class-level fake client state (existing suite pattern, no xdist); `continue`/`return` skipping bookkeeping (mirrors the poll and thread branches exactly); `XMultiImageError` status 422 (mirrors `InstagramCarouselError`); integration-level count guard (validated by the gate and the publisher); extra per-format lookups (same as 28.3, four keyed reads); 280 note limit "has no basis" (recorded decision: bounded at X post length, hint explains); intent-alignment notes on router and UI surfaces (unchanged code paths already covered by the 27.8 gate and 28.2 tests; the banner reads `publish_ready` from the API).

## Design Notes

The plan mirrors 28.3 with two step kinds:

```python
[{"name": "x_multi_image_upload_0_<fp>", "kwargs": {"action": "upload", "image_url": u0, ...}},
 ...,
 {"name": "x_multi_image_post_<fp>", "kwargs": {"action": "post", "text": caption, ...},
  "refs_from": {"media_ids": ["x_multi_image_upload_0_<fp>", ...]}}]
```

The `upload` action fetches the image from PersonnaPress storage, then makes the one X upload (`upload_media`). A storage fetch failure is our own error with a plain message.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest tests/services tests/test_platform_limits.py tests/test_content_schemas.py -q` -- expected: no new failures versus baseline.
- `cd frontend && npx vitest run __tests__/components/MediaItemsManager.test.tsx __tests__/components/SocialPostEditors.test.tsx __tests__/components/FormatSelector.test.tsx` -- expected: pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

Status: done

**Summary:** X Multi-image publishes. The X upload flow flagged by 28.1 was re-verified on docs.x.com (chunked upload guide, Create Post reference, 2026-11-30); the existing `twitter.upload_media` (v2 initialize, append, finalize endpoints, `tweet_image`) already matched and is reused unchanged, guarded by a contract test. A new thin `create_tweet_with_media_ids` posts one tweet with the ordered `media_ids`. One registered `(x, multi_image)` step dispatches on `action`: `upload` (storage read, then `upload_media`) and `post`. `_publish_x_multi_image` re-validates (1 to 4 from `X_MULTI_IMAGE_RANGE`), resolves pool images in `media_refs` order, fingerprints the plan (handle, images, caption) into step names, prunes out-of-plan and over-23-hour unposted uploads, and runs the engine with `refs_from={"media_ids": [...]}`; the engine stamps the tweet id, permalink, and `published` on `campaign_posts`. Both dispatcher chains route an active multi-image leg (stray-safe) before poll and thread, and the pair joined `PUBLISHABLE_FORMATS_BY_PLATFORM`. Per-image text is never sent to X; `(x, multi_image)` has its own slide limit (280) and hint, shown through the existing `media_limits` API, so no frontend code changed. 28.3 helpers were generalized (`_active_leg_with_format`, `_resolve_media_images`, `_prune_media_progress`, `_stamp_published_from_earlier_plan`) with the Instagram wrappers unchanged in behavior.

Process note: per the dispatching instructions, planning and implementation ran inline; only the four review layers ran as subagents, and their fixes were applied inline. No UI code was touched, so the web-uiux-architect skill was not needed.

**Files changed:**
- `backend/app/integrations/twitter.py` -- `create_tweet_with_media_ids`.
- `backend/app/services/publish_dispatch.py` -- `(x, multi_image)` step, `XMultiImageError`, `_load_x_image`, `_x_image_mime`.
- `backend/app/services/publishing.py` -- shared media helpers, X plan builder, pruning, publisher, routing in both chains; Instagram earlier-plan guard ignores ref-less records.
- `backend/app/services/post_formats.py` -- X multi_image publishable.
- `backend/app/services/platform_limits.py` -- `X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS`, X slide limit and hint entries.
- Tests: `backend/tests/services/test_x_multi_image_publish.py` (new, 53 tests), `test_media_items_manager.py` (gate tests moved to LinkedIn; X routes to its publisher), `test_instagram_carousel_publish.py` (X hint now present).
- Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Review:** 9 patches (medium 2, low 7), 6 deferred, 9 rejected. Follow-up review recommended: true (score 3 x 2 + 7 = 13).

**Verification:**
- `python -m pytest tests` (whole backend): 95 failed, 9 errors, 1791 passed. The failing set is identical, test by test, to HEAD `1bb5605` with the change stashed (95 failed, 9 errors; the merge added one pre-existing failure over the 94 recorded in 28.3). `tests/services` plus platform limits and content schemas: 555 passed.
- `npx vitest run` (whole frontend): 492 passed, 34 failed, all in the 6 pre-existing suites (OnboardingFlow, TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus). No merge-caused failures, so no `fix(merge)` commit was needed.
- `npm run build`: success.
- No live API calls were made.

**Residual risks:** see frontmatter `deferred` and deferred-work "Needs live account verification (Story 28.4)": live multi-image post acceptance and order, `processing_info` on image finalize, real media id expiry, lost tweet response.
