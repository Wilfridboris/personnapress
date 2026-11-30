---
title: 'Publish LinkedIn Multi-image'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: 'db9c7454b9b77898c1f2a0c9f86522a89ed1bb74'
baseline_revision: 'db9c7454b9b77898c1f2a0c9f86522a89ed1bb74'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings: ['oversized']
deferred:
  - summary: >-
      LinkedIn analytics read PublishedPost only, so multi-image posts (campaign_posts only) get no metrics.
    evidence: |-
      app/integrations/linkedin_metrics.py takes list[PublishedPost]; same gap as Instagram carousel and X multi-image.
    location: >-
      backend/app/integrations/linkedin_metrics.py
    severity: medium
  - summary: >-
      Post commentary is sent unescaped although LinkedIn little text reserves characters such as parentheses and @.
    evidence: |-
      Pre-existing in create_post_with_image (feed); the new call follows the same pattern.
    location: >-
      backend/app/integrations/linkedin.py create_multi_image_post
    severity: medium
  - summary: >-
      A lost response after LinkedIn created the post leaves it unrecorded; a retry posts again.
    evidence: |-
      Engine records a step only after it returns; shared with X multi-image, poll and thread.
    location: >-
      backend/app/services/publishing.py run_resumable_publish
    severity: medium
  - summary: >-
      No run-level lock across a whole publish; the leg row lock spans the uploads and the post.
    evidence: |-
      Same pattern as 28.3 and 28.4.
    location: >-
      backend/app/services/publishing.py _publish_linkedin_multi_image
    severity: medium
  - summary: >-
      Uploads are fingerprinted as one ordered set, so changing one image re-uploads all of them.
    evidence: |-
      _linkedin_upload_fingerprint hashes the whole ordered list; enhancement.
    location: >-
      backend/app/services/publishing.py _linkedin_upload_fingerprint
    severity: low
  - summary: >-
      The 5 second LinkedIn stagger is duplicated across two branches and the multi-image stagger has no test.
    evidence: |-
      dispatch_publish LinkedIn branch.
    location: >-
      backend/app/services/publishing.py dispatch_publish
    severity: low
  - summary: >-
      The gate checks files by URL extension; an extensionless WEBP is caught only at publish time.
    evidence: |-
      Pool uploads and generated images always carry an extension today.
    location: >-
      backend/app/services/platform_limits.py linkedin_multi_image_url_supported
    severity: low
---

<intent-contract>

## Intent

**Problem:** Story 28.2 made `(linkedin, multi_image)` selectable with an ordered `media_refs` selection, but no publisher existed: the gate returned 422 ("LinkedIn Multi-image publishing is not available yet.") and the dispatcher failed the leg.

**Approach:** Register one `(linkedin, multi_image)` step dispatching on `action` (`upload`: storage read with format and pixel checks, then the existing `upload_image`; `post`: one MultiImage post with the ordered image URNs and alt texts), run it through `run_resumable_publish` with `refs_from`, support member and organization authors, route an active multi-image leg (stray-safe) in both dispatcher chains, block WEBP with a plain message, and mark the pair publishable.

## Boundaries & Constraints

**Always:**
- Count range only from `LINKEDIN_MULTI_IMAGE_RANGE` via `media_count_range` (2 to 20). Pixel limit strict (`<`), formats from `LINKEDIN_MULTI_IMAGE_FORMATS` (lowercased), GIF frames from `LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES`, alt text from `LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS`. Never hardcode.
- API per 28.1: `POST /rest/posts` with `content.multiImage.images[{id, altText}]`, `urn:li:image` URNs, `LinkedIn-Version: 202602`, non-sponsored; author `urn:li:person:{id}` or `urn:li:organization:{org_id}` per the connection's `target`.
- `content.slides[i].caption` becomes image i's altText through `SLIDE_CAPTION_LIMITS` / `SLIDE_CAPTION_HINTS`; no UI branching.
- Resume: one progress record per upload and for the post; never re-upload a recorded image, never post twice, never republish a published leg; fingerprinted step names (author, ordered images, alt text, caption); re-check published after the locked re-read.
- Capture on `campaign_posts` only: post URN, permalink `https://www.linkedin.com/feed/update/{urn}`, status published. Plain failure reasons; tokens never logged or recorded.

**Block If:** none expected.

**Never:** no image conversion library, no new OAuth scope, no live API calls, no account creation, no frontend layout or attribute edits, no slides preview work (28.11), no changes to the LinkedIn feed path beyond routing order.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Member happy path | approved, 3 refs, caption, alt texts | 3 uploads owned by the member in `media_refs` order, 1 MultiImage post with ordered `{id, altText}`; leg published with URN and permalink | none |
| Organization | `target=organization`, `org_id` | uploads and post as `urn:li:organization:{org_id}`, no member lookup | none |
| Org without approval | 403 on upload or post | plain message naming Community Management approval and the personal-profile fallback in Connections | nothing posted |
| Org without org_id | `target=organization`, no `org_id` | plain failure, never posts to the profile | no LinkedIn call |
| Out of range | 1 or 21 refs | gate 422 and publisher failure naming 2 to 20 | no LinkedIn call |
| WEBP | `.webp` pool item | "Image N is a WEBP file..." at gate, inline review state, and publisher | no LinkedIn call |
| Upload refused locally | non image bytes, pixels at limit, GIF over 250 frames | plain message naming the image | no upload |
| Upload fails mid-way | 2nd upload error | leg failed, first upload recorded | retry skips it |
| Post fails | 4xx/5xx | leg failed; retry posts once without re-upload | none |
| Alt text edit after failure | slides changed | uploads reused, new post plan | none |
| Earlier plan posted | post record from another plan (even empty URN) | `already_published`, leg stamped | no LinkedIn call |
| Published leg | status published (snapshot or locked re-read) | `already_published` | none |
| Expired token | 401 | plain reconnect message | none |
| Stray multi_image row | active leg is feed | feed path unchanged | none |

</intent-contract>

## Code Map

- `backend/app/integrations/linkedin.py` -- `upload_image` gains `content_type`; new `create_multi_image_post`, `_error_message`.
- `backend/app/services/publish_dispatch.py` -- `(linkedin, multi_image)` step, `LinkedInMultiImageError`, `linkedin_image_message`, `_load_linkedin_image`, `_sniff_image_format`, `_image_dimensions`, `_jpeg_dimensions`, `_gif_frame_count`.
- `backend/app/services/publishing.py` -- `build_linkedin_multi_image_step_calls`, two fingerprints, `prune_linkedin_multi_image_progress`, `_active_linkedin_multi_image_leg`, `_publish_linkedin_multi_image`, `linkedin_permalink`, routing at the top of both LinkedIn branches.
- `backend/app/services/pre_publish_validation.py` -- `linkedin_image_format_violations`, `media_file_violations` (gate).
- `backend/app/routers/campaigns.py`, `campaign_media.py` -- `post_format_file_messages` feeds `build_post_format_state(extra_messages=...)` for inline review validation.
- `backend/app/services/platform_limits.py` -- LinkedIn slide limit and hint, `image_url_extension`, `linkedin_multi_image_url_supported`.
- `backend/app/services/post_formats.py` -- LinkedIn multi_image publishable.

## Tasks & Acceptance

**Execution:**
- [x] Thin MultiImage post call and upload content type.
- [x] Registered step, plain error class, image loader with format, pixel, and frame checks.
- [x] Plan builder, fingerprints, pruning, publisher, routing in both chains.
- [x] Publishable pair, slide maps, WEBP block at gate, inline state, and publisher.
- [x] Tests: new `tests/services/test_linkedin_multi_image_publish.py` (81 tests); gate tests in `test_media_items_manager.py` moved to a synthetic gate; `test_instagram_carousel_publish.py` LinkedIn limit now 4,086.
- [x] Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with LinkedIn Multi-image and 2 to 20 images, when published, then each image is uploaded and one non-sponsored MultiImage post is created through the thin step, each step returning `PublishStepResult` and recorded in `publish_progress`, and the leg holds the URN, permalink, and `published`.
- Given an organization target, when published, then it posts as the organization; if LinkedIn refuses the page (403), the user sees a plain message naming Community Management approval and the personal-profile fallback (switch the destination in Connections).
- Given a count outside 2 to 20, when validated pre-publish, then publish is blocked with a message naming the range.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 17 (high 0, medium 3, low 14)
- defer: 7 (high 0, medium 4, low 3)
- reject: 11 (high 0, medium 0, low 11)
- addressed_findings:
  - `[medium]` `[patch]` An earlier-plan post record with an empty URN (201 without `x-restli-id`) was ignored, allowing a second post; any recorded post step now counts as posted (test updated).
  - `[medium]` `[patch]` An organization target without `org_id` posted silently to the member profile; it now fails with a plain message (test added).
  - `[medium]` `[patch]` WEBP showed only at the publish gate; the review surface now shows it inline through `post_format_file_messages` and `build_post_format_state(extra_messages=...)`, best effort (test added).
  - `[low]` `[patch]` One malformed ref disabled the gate file check for every image; only that ref is skipped now (test added).
  - `[low]` `[patch]` A video item got the "not a JPG, PNG, or GIF file" message; non-image items are left to the publisher's own reason (test added).
  - `[low]` `[patch]` A URL with no path read the host TLD as an extension; parsing now uses `urlsplit` (test added).
  - `[low]` `[patch]` `.jfif` and `.jpe` JPEG files were refused at the gate; accepted now (test added).
  - `[low]` `[patch]` Whitespace-only alt text was sent; it is stripped and omitted (test added).
  - `[low]` `[patch]` `LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES` was never enforced; `_gif_frame_count` refuses GIFs over 250 frames (tests added).
  - `[low]` `[patch]` An unreadable header skipped the pixel check silently; it is now logged and covered by a test.
  - `[low]` `[patch]` Upload-time refusals did not say which image failed; the step receives `image_number` and messages read "Image N in this LinkedIn Multi-image post ...".
  - `[low]` `[patch]` The load failure always said "Try publishing again"; it now says to replace a removed image.
  - `[low]` `[patch]` The too-large copy said "under 36 million pixels"; it now states the exact limit.
  - `[low]` `[patch]` The new 401 copy used a spaced hyphen and the publisher showed "LinkedIn returned 401"; the copy is plain and 401 maps to a reconnect message.
  - `[low]` `[patch]` `post_formats.py` docstring sentence was missing a clause break.
  - `[low]` `[patch]` Verification gap: progressive JPEG (SOF2) dimensions were untested; test added.
  - `[low]` `[patch]` Verification gap: the non-WEBP gate wording was untested; test added.
- rejected (noise): unbounded storage download and redirects (URLs are PersonnaPress storage written by the app; pool images are capped at 5 MB); private `_get_linkedin_author_urn` and hardcoded `LinkedIn-Version` (pre-existing module pattern, version bump already tracked); 426/429 handling (no retries in any publisher by design); "constants not defined" (they exist since 28.1); one constant for extensions and sniffed formats (the set holds both `jpg` and `jpeg`, test-covered); `publish_ready` vs violations (field means the format is publishable today, per 28.2); class-level fake client state and naive test datetimes (existing suite pattern, no xdist, `utcnow` is naive); pre-publish Community Management detection (needs a live call; decision recorded, live item listed); image `AVAILABLE` polling (listed for live verification; feed path posts immediately); Development tier handling (no tier-specific API surface).

## Design Notes

```python
[{"name": "li_multi_image_upload_0_<upload_fp>", "kwargs": {"action": "upload", "image_url": u0, "image_number": 1, ...}},
 ...,
 {"name": "li_multi_image_post_<post_fp>",
  "kwargs": {"action": "post", "author": "urn:li:person:p1", "text": caption, "alt_texts": [a0, ...], ...},
  "refs_from": {"image_urns": ["li_multi_image_upload_0_<upload_fp>", ...]}}]
```

`upload_fp` covers author and ordered images only, so an alt text or caption edit after a failed post keeps the recorded uploads; `post_fp` covers everything the post sends.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest tests -q` -- expected: failure set identical to HEAD baseline (95 failed, 9 errors).
- `cd backend && .venv/Scripts/python -m pytest tests/services/test_linkedin_multi_image_publish.py tests/services/test_media_items_manager.py tests/services/test_instagram_carousel_publish.py -q` -- expected: pass.
- `cd frontend && npx vitest run __tests__/components/MediaItemsManager.test.tsx __tests__/components/FormatSelector.test.tsx` -- expected: pass (no frontend code changed).

## Auto Run Result

Status: done

**Summary:** LinkedIn Multi-image publishes for member profiles and organization pages. A new thin `create_multi_image_post` sends one non-sponsored `POST /rest/posts` with `content.multiImage.images[{id, altText}]`; the existing `upload_image` is reused per image with a new `content_type` parameter. One registered `(linkedin, multi_image)` step dispatches on `action` (`upload`: storage read that sniffs the format from bytes, refuses anything but JPG, PNG, GIF, images at or over 36,152,320 pixels, and GIFs over 250 frames, naming the image; `post`). `_publish_linkedin_multi_image` re-validates (2 to 20, caption, alt text 4,086), resolves pool images in order, blocks WEBP before any LinkedIn call, resolves the author (organization page or member), re-checks published under the row lock, applies upload and post fingerprints, prunes stale or out-of-plan progress, and runs the engine; capture is `campaign_posts` only (URN, feed permalink, published). A 403 on an organization maps to a plain Community Management message with the personal-profile fallback via Connections. WEBP is blocked (not converted) at the publish gate, inline in the review validation, in the publisher, and in the upload step. Both dispatcher chains route an active multi-image leg before the `linkedin_post` null check, keeping the 5 second stagger. The pair joined `PUBLISHABLE_FORMATS_BY_PLATFORM`; the 28.2 gate tests now use a synthetic gate.

Process note: per the dispatching instructions, planning and implementation ran inline; only the four review layers ran as subagents, fed the diff through a scratch file. No frontend code changed (the hint and limit reach `MediaItemsManager` through `media_limits`), so the web-uiux-architect skill and the frontend build were not needed.

**Files changed:**
- `backend/app/integrations/linkedin.py` -- `create_multi_image_post`, `_error_message`, `upload_image(content_type=)`.
- `backend/app/services/publish_dispatch.py` -- LinkedIn step, error class, image loader and checks.
- `backend/app/services/publishing.py` -- plan, fingerprints, pruning, publisher, routing.
- `backend/app/services/pre_publish_validation.py` -- WEBP and file-type violations, `media_file_violations`.
- `backend/app/routers/campaigns.py`, `backend/app/routers/campaign_media.py` -- inline file messages in the post-format state.
- `backend/app/services/platform_limits.py` -- LinkedIn slide limit and hint, URL extension helpers.
- `backend/app/services/post_formats.py` -- LinkedIn multi_image publishable.
- Tests: `test_linkedin_multi_image_publish.py` (new, 81), `test_media_items_manager.py`, `test_instagram_carousel_publish.py`.
- Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Review:** 17 patches (medium 3, low 14), 7 deferred, 11 rejected. Follow-up review recommended: true (score 3 x 3 + 14 = 23).

**Verification:**
- `python -m pytest tests` (whole backend): 95 failed, 9 errors, 1872 passed; the failing set is identical, test by test, to HEAD `db9c745` with the change stashed.
- `npx vitest run` MediaItemsManager and FormatSelector: 36 passed. No frontend code changed, so no build was needed.
- No live API calls were made.

**Residual risks:** see frontmatter `deferred` and deferred-work "Needs live account verification (Story 28.5)": live member and organization acceptance and order, Development tier and Community Management behavior, image AVAILABLE timing, URN form, unused upload retention, live errors for limits and reserved characters.
