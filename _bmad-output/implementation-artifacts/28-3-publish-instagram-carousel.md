---
title: 'Publish Instagram Carousel'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: 'b521f5f8df9bf41c6319b57b8760b8f39377794d'
baseline_revision: 'b521f5f8df9bf41c6319b57b8760b8f39377794d'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings: ['oversized']
deferred:
  - summary: >-
      Instagram accepts only JPEG images, but the pool accepts PNG and WEBP and generated images are PNG; no conversion or pre-publish check was added.
    evidence: |-
      Meta content publishing doc: "JPEG is the only image format supported." Pre-existing: the single-image feed path has always sent PNG. Decide after live verification.
    location: >-
      backend/app/routers/images.py read_validated_image; backend/app/services/image.py
    severity: medium
  - summary: >-
      Aspect ratio, 8 MB size, first-image cropping and the content_publishing_limit quota are not checked before containers are created.
    evidence: |-
      IG User Media reference image specifications; the pool stores no image dimensions.
    location: >-
      backend/app/services/publishing.py _resolve_carousel_images
    severity: low
  - summary: >-
      No run-level lock across a whole resumable publish; overlapping runs of one leg can both create containers.
    evidence: |-
      Pre-existing engine design shared with X poll and thread (commit after every step). 28.3 narrows it by re-reading progress under for_update before pruning.
    location: >-
      backend/app/services/publishing.py run_resumable_publish
    severity: medium
  - summary: >-
      A lost response after a successful media_publish leaves the carousel live but unrecorded; the retry fails with a plain "already published" message instead of capturing the media id.
    evidence: |-
      No duplicate is posted (the parent container reads PUBLISHED), but recovering the media id needs live verification of the container read-back.
    location: >-
      backend/app/services/publish_dispatch.py _await_instagram_container_ready
    severity: low
  - summary: >-
      The readiness wait (up to 4 minutes) runs inline in the publish job, delaying platforms dispatched after Instagram.
    evidence: |-
      dispatch_publish loops platforms sequentially. No row lock is held during the wait.
    location: >-
      backend/app/services/publish_dispatch.py INSTAGRAM_CONTAINER_POLL_*
    severity: low
  - summary: >-
      Child containers are not polled before the parent is created; fine for images, video children (out of scope) would need it.
    evidence: |-
      Meta's carousel flow polls before publish; only the parent is polled.
    location: >-
      backend/app/services/publishing.py build_instagram_carousel_step_calls
    severity: low
---

<intent-contract>

## Intent

**Problem:** Story 28.2 made `(instagram, carousel)` selectable with an ordered `media_refs` selection, but no publisher exists: the publish gate returns 422 and the dispatcher fails the leg.

**Approach:** Add thin single-call Meta integration functions and one registered `(instagram, carousel)` step that runs the Meta flow (child containers, parent container, bounded status poll, publish) through `run_resumable_publish`, route an active carousel leg to it in both dispatcher chains, and mark the format publishable.

## Boundaries & Constraints

**Always:**
- Count range comes only from `INSTAGRAM_CAROUSEL_RANGE` via `media_count_range` (2 to 20, Meta docs 2026-11-30; supersedes the planning value 10). Never hardcode.
- Meta flow (verified 2026-11-30, content-publishing and IG User Media reference): child `POST /{ig-user-id}/media` with `image_url`, `is_carousel_item=true`, optional `alt_text` (children take no caption); parent `POST /{ig-user-id}/media` with `media_type=CAROUSEL`, `children` (comma-separated ids, up to 20), `caption`; status `GET /{container-id}?fields=status_code` (FINISHED, IN_PROGRESS, ERROR, EXPIRED, PUBLISHED; containers expire after 24 hours); publish `POST /{ig-user-id}/media_publish` with `creation_id`.
- `content.slides[i].caption` becomes child `i`'s `alt_text` (Instagram supports alt text on carousel images, up to 1,000 characters; there is no per-slide visible caption). The slide-caption limit for this format is `INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS = 1000`, enforced in `validate_post`, exposed to the UI, and the UI says the per-image text is published as alt text.
- Each integration function makes exactly one external call and returns ids only; the status poll loop is bounded (interval and max checks are named constants) and lives in the dispatch layer, not in `integrations/meta.py`.
- Resume: progress is recorded per step; a retry never recreates a recorded container and never calls `media_publish` twice for a recorded publish. Step names carry a fingerprint of the ordered images, alt text, and caption so an edited selection never reuses old containers. Unpublished container records older than 23 hours are dropped before a retry (containers expire at 24 hours).
- Capture: the engine stamps `platform_post_id` (published media id) and permalink (`fetch_instagram_permalink`) on `campaign_posts` with status `published`; failures set the leg failed with a plain reason and never log tokens.
- Non-feed format: writes `campaign_posts` only (no `PublishedPost` row).

**Block If:** none expected.

**Never:** No JPEG conversion pipeline, no video children, no new OAuth scope, no `instagram_business_*` names, no Graph version bump, no live API calls, no Approval Gate layout class edits, no slides preview redesign (28.11).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | Approved, IG carousel leg, 3 refs, caption | 3 child calls in `media_refs` order (alt text from slides), 1 parent call with ordered children, ready check, 1 publish; leg `published` with media id and permalink | none |
| Count out of range | 1 or 21 refs | publish gate 422 and dispatcher fails leg naming "between 2 and 20 images" / "at most 20" | no Meta call |
| Alt text too long | slide caption 1,001 chars | validation message names the 1000 character limit | publish blocked |
| Container error | status ERROR or EXPIRED | leg failed with a plain reason | progress kept for children |
| Poll timeout | never FINISHED within the bound | leg failed "did not finish processing" | retry resumes |
| Retry after partial | children recorded, parent failed | children not recreated | none |
| Edited selection before retry | order changed after failure | old records pruned, new containers built | none |
| Stale containers | unpublished records over 23 hours old | dropped, rebuilt | none |
| Missing pool item | a ref no longer in the pool or not an image | leg failed with a plain reason | no Meta call |
| Feed leg active | Instagram feed | existing feed path unchanged | none |

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py` -- add `create_instagram_carousel_item`, `create_instagram_carousel_container`, `get_instagram_container_status`, `publish_instagram_container` (pattern: `publish_instagram_feed_post` L142, `_extract_error`).
- `backend/app/services/publish_dispatch.py` -- registry; add `(instagram, carousel)` step with `action` kwarg (item, container, await_ready, publish) and the bounded `_await_instagram_container_ready`.
- `backend/app/services/publishing.py` -- `run_resumable_publish` L279: add generic `refs_from` injection (kwarg <- ref or list of refs of earlier named steps), validated before any write. `_reject_if_invalid` L516 is X-only: generalize with `platform` and `media_refs`. Add `_publish_instagram_carousel` modeled on `_publish_x_thread` L636; route in `dispatch_publish_for_platform` L1366 and `dispatch_publish` L1602 using `pick_active_campaign_post` (stray-safe, `isinstance(CampaignPost)` like `_reject_unpublishable_format` L468).
- `backend/app/db/repositories/media_items.py` `get_media_items_by_ids` L146 -- resolve refs to URLs.
- `backend/app/services/post_formats.py` L40 -- add carousel to Instagram publishable set.
- `backend/app/services/platform_limits.py` -- `INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS`, `slide_caption_limit(platform, fmt)`, `slide_caption_hint(platform, fmt)`.
- `backend/app/services/pre_publish_validation.py` L135 `_validate_media_post` -- slide limit via `slide_caption_limit`.
- `backend/app/schemas/campaign.py` L119 `MediaLimits`, `backend/app/routers/campaigns.py` L599 `_media_limits_for` -- add `slide_caption_max_chars`, `slide_caption_hint`.
- `frontend/lib/types.ts` L45 `MediaLimits`; `frontend/components/campaigns/MediaItemsManager.tsx` L173 to L470 -- slide limit and hint.
- Tests: `backend/tests/services/test_resumable_publish.py`, `test_publishing.py`, `test_media_items_manager.py`, `test_post_format_selection.py`; `frontend/__tests__/components/MediaItemsManager.test.tsx`.

## Tasks & Acceptance

**Execution:**
- `backend/app/integrations/meta.py` -- four thin functions.
- `backend/app/services/publish_dispatch.py` -- registered step and bounded wait.
- `backend/app/services/publishing.py` -- `refs_from`, generalized guard, carousel publisher with fingerprinted step names and progress pruning, routing in both chains.
- `backend/app/services/platform_limits.py`, `post_formats.py`, `pre_publish_validation.py`, `schemas/campaign.py`, `routers/campaigns.py` -- limits, publishable, validation, API fields.
- `frontend/lib/types.ts`, `MediaItemsManager.tsx` -- slide limit from API, alt text hint.
- Tests for every matrix row plus engine `refs_from` and the API fields; update tests that asserted carousel is not publishable.
- Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with an Instagram Carousel of 2 to 20 images, when published, then thin `(instagram, carousel)` steps create the child containers, the parent, poll until finished, and publish, each returning `PublishStepResult`, and `publish_progress` holds one record per step.
- Given the carousel publishes, when the orchestrator finishes, then the leg holds the media id, permalink, and status `published`, and the Campaign status comes from `derive_campaign_status`.
- Given the composer, when an Instagram Carousel is selected, then the format shows as publishable and each image text field shows the 1,000 character alt text limit and explains it is published as alt text.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 14 (high 1, medium 6, low 7)
- defer: 6 (high 0, medium 2, low 4)
- reject: 7 (high 0, medium 0, low 7)
- addressed_findings:
  - `[high]` `[patch]` A published carousel leg re-dispatched after its media changed would fail validation and be flipped to failed; `_publish_instagram_carousel` now returns `already_published` for a published leg before any validation or Meta call.
  - `[medium]` `[patch]` `already_published` for a publish recorded under an earlier plan left the leg pending or failed; it now stamps the leg published with that media id and permalink and clears the failure.
  - `[medium]` `[patch]` Progress pruning used the dispatcher's unlocked snapshot; it now re-reads the leg with `for_update=True` before pruning.
  - `[medium]` `[patch]` Poll constants contradicted Meta's guidance (30 s x 10); now 60 s x 5 (at most 4 minutes), with a test tying them to the docs.
  - `[medium]` `[patch]` Plan fingerprint omitted the Instagram account; a reconnected account now gets fresh step names (test added).
  - `[medium]` `[patch]` MediaItemsManager re-sent a saved per-image text that is over the new 1,000 limit on reorder; it now sends no caption in that case.
  - `[medium]` `[patch]` Verification gap: no test exercised `save()` with the 1,000 limit; added a reorder test with an over-limit draft and an over-limit saved value.
  - `[low]` `[patch]` Own container states (ERROR, EXPIRED, PUBLISHED, timeout) surfaced as "instagram returned 422/408: ..."; new `InstagramCarouselError` keeps the plain message alone.
  - `[low]` `[patch]` `refs_from` could silently overwrite a static kwarg or the chained reply id; now a plan-time `ValueError` (test added).
  - `[low]` `[patch]` `_reject_if_invalid` defaulted `platform` to X; it is now a required keyword and X callers pass it; docstring updated.
  - `[low]` `[patch]` Unexpected exceptions exposed internal text in the failure reason; now a fixed plain message, details only in logs (test added).
  - `[low]` `[patch]` Per-image counter had no warning state; it now turns Danger at 95 percent like the caption counter (test added).
  - `[low]` `[patch]` Double UUID parse in `_resolve_carousel_images` removed.
  - `[low]` `[patch]` Frontend fixture still described Instagram Carousel as not publishable; default is now publishable and the "not available yet" note has its own test.
- rejected (noise): signed or rotating URLs in the fingerprint (pool URLs are stable public storage URLs); alt text counted differently from Meta (Instagram counts plain length, sent text is the stripped value); hint visible with no images selected (intentional guidance); one query per format in `_active_instagram_carousel_leg` (two formats); Instagram feed fallback untested (the routing test sets `image_url` and asserts no feed call); "Caption for image N" label (shared across platforms, the linked hint explains alt text, 28.11 noted); row lock held during the readiness wait (the engine commits after every step, so no lock is held).

## Design Notes

The engine resolves one step per `(platform, format)`; the carousel step therefore dispatches on an `action` kwarg to one thin integration call each. Ref plumbing is generic so 28.4 (upload N media then one tweet) and 28.5 (upload N images then one post) reuse it:

```python
{"name": "ig_carousel_container_<fp>", "kwargs": {"action": "container", "caption": c, ...},
 "refs_from": {"children": ["ig_carousel_item_<id>_<h>", ...]}}
```

## Verification

**Commands:**
- `cd backend && python -m pytest tests/services tests/test_content_schemas.py tests/test_platform_limits.py tests/test_campaigns_router.py tests/test_publishing_router.py -q` -- expected: no new failures versus baseline.
- `cd frontend && npx vitest run __tests__/components/MediaItemsManager.test.tsx __tests__/components/SocialPostEditors.test.tsx __tests__/components/FormatSelector.test.tsx` -- expected: pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

Status: done

**Summary:** Instagram Carousel publishes. Four thin Meta calls in `integrations/meta.py` (child item container with `is_carousel_item=true` and optional `alt_text`, parent `CAROUSEL` container with ordered `children` and `caption`, container status read, `media_publish`) back one registered `(instagram, carousel)` step that dispatches on an `action` kwarg; the only multi-call action is a bounded readiness poll (60 s, at most 5 checks, per Meta's guidance). The resumable engine gained generic `refs_from` ref injection (child ids into the parent, parent id into ready and publish), validated before any write. `_publish_instagram_carousel` re-validates the leg, resolves `media_refs` to pool images in order, fingerprints the plan (account, images, alt text, caption) into step names, prunes out-of-plan and over-23-hour unpublished progress, and runs the engine, which stamps the media id, permalink and `published` on `campaign_posts`. Both dispatcher chains route an active carousel leg (stray-safe) before the legacy feed branch, and `(instagram, carousel)` joined `PUBLISHABLE_FORMATS_BY_PLATFORM`. Decision: per-image text (`slides[i].caption`) is published as the child's `alt_text`, capped at 1,000 characters; the API exposes `media_limits.slide_caption_max_chars` and `slide_caption_hint`, and the Media Items manager shows the 1,000 counter, a 95 percent warning, and a note that the text is published as alt text. Range stays 2 to 20 (`INSTAGRAM_CAROUSEL_RANGE`), superseding the epic's 2 to 10.

Process note: per the dispatching instructions, planning and implementation ran inline (no implementation subagent); only the four review layers ran as subagents, and their fixes were applied inline.

**Files changed:**
- `backend/app/integrations/meta.py` -- four thin carousel calls.
- `backend/app/services/publish_dispatch.py` -- `(instagram, carousel)` step, bounded readiness poll, `InstagramCarouselError`.
- `backend/app/services/publishing.py` -- engine `refs_from`; `_reject_if_invalid` takes a required `platform` and `media_refs`; carousel plan builder, pruning, image resolution, publisher, active-leg routing in both chains.
- `backend/app/services/platform_limits.py` -- `INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS`, `slide_caption_limit`, `slide_caption_hint`.
- `backend/app/services/post_formats.py` -- Instagram carousel publishable.
- `backend/app/services/pre_publish_validation.py` -- per-image text limit via `slide_caption_limit`.
- `backend/app/schemas/campaign.py`, `backend/app/routers/campaigns.py` -- `MediaLimits.slide_caption_max_chars` and `slide_caption_hint`.
- `frontend/lib/types.ts`, `frontend/components/campaigns/MediaItemsManager.tsx` -- per-image limit from the API, warning state, alt text note, over-limit saved value never re-sent.
- Tests: `backend/tests/services/test_instagram_carousel_publish.py` (new, 47 tests), `backend/tests/services/test_media_items_manager.py` (28.2 gate tests moved to multi_image; carousel now publishable), `frontend/__tests__/components/MediaItemsManager.test.tsx`.
- Docs: `epic-28-context.md` (Decisions and API Surface (Story 28.3)), `deferred-work.md`, `sprint-status.yaml`.

**Review:** 14 patches applied (high 1, medium 6, low 7), 6 deferred, 7 rejected. Follow-up review recommended: true (a high-severity finding was patched; score 3 x 6 + 7 = 25).

**Verification:**
- `python -m pytest tests` (whole backend tree): 94 failed, 9 errors, 1738 passed. Failures and errors are identical in count to the HEAD baseline (94 and 9); none touch the changed modules (the publishing-router failures are the pre-existing GitHub and Webflow ones). Before the change the targeted set had 8 failures; after, the same 8.
- `npx vitest run` (whole frontend): 388 passed, 32 failed, all in the 6 pre-existing failing suites (OnboardingFlow, TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus), within the baseline of 34. The touched suites (MediaItemsManager, SocialPostEditors, FormatSelector, campaignMediaApi) pass: 90 of 90.
- `npm run build`: success.
- Meta flow verified against the content publishing guide and the IG User Media reference on 2026-11-30; no live API call was made.

**Residual risks:** see frontmatter `deferred` and deferred-work "Needs live account verification (Story 28.3)": JPEG-only rule versus PNG pool images, live alt text and cap acceptance, overlapping runs, lost `media_publish` response.
