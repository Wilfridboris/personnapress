---
title: 'Publish Facebook Image Story'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: 'b19d0c200a675c7ce27613e48ea66c5e3fbb10da'
baseline_revision: 'b19d0c200a675c7ce27613e48ea66c5e3fbb10da'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings: []
deferred:
  - summary: >-
      A timeout after Meta accepted photo_stories records no publish step, so a retry can post a second Story.
    evidence: |-
      The resumable engine records a step only after a response. Same lost-response window as every Instagram, X and LinkedIn terminal step; fix it in the engine (reconcile through GET /{page-id}/stories before reposting).
    location: >-
      backend/app/services/publishing.py run_resumable_publish
    severity: medium
  - summary: >-
      Unpublished Page photos are left behind after a failed Story post or a 23-hour rebuild.
    evidence: |-
      Meta documents no lifetime for unpublished photos; no cleanup call exists. Best effort DELETE /{photo-id} later.
    location: >-
      backend/app/services/publishing.py _FB_STORY_PHOTO_REUSE_WINDOW
    severity: low
  - summary: >-
      The Facebook feed path still maps errors by HTTP status only, while the Story path normalizes Graph error codes.
    evidence: |-
      publish_facebook_page_post keeps its own 401/429 handling; changing feed wording is outside this story.
    location: >-
      backend/app/integrations/meta.py publish_facebook_page_post
    severity: low
---

<intent-contract>

## Intent

**Problem:** Facebook Pages offered Feed only. A user could not publish a single-image Facebook Story.

**Approach:** Make `story` a selectable, publishable Facebook Page format with exactly one pool image, reusing the 28.6 `story` key, `StoryContent`, media selection, no-text rule and editor. Register one `(facebook_page, story)` step dispatching on `action` (`photo`: unpublished `/{page-id}/photos`; `publish`: `/{page-id}/photo_stories`), run it through `run_resumable_publish`, read the Story link back from `/{page-id}/stories`, route an active Story leg in both Facebook dispatcher branches, and wire `FormatSelector` and `MediaItemsManager` into the Facebook editor section.

## Boundaries & Constraints

**Always:**
- Count from `FACEBOOK_STORY_RANGE` (exactly one) through `media_count_range`; never hardcode.
- Meta flow per the Page Stories API guide (checked 2026-11-30): unpublished photo upload, `photo_stories` with `photo_id`, `GET /{page-id}/stories` for the `url`.
- Text is never silently dropped (28.6 rule and note); a file type Meta refuses is blocked before publish, never converted.
- Reuse 28.6 rules: fingerprinted step names, lock-first publisher, never republish, earlier-plan stamp.
- `campaign_posts` only; plain failure reasons; tokens never logged or recorded.

**Block If:** a new OAuth permission were required (it is not: `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` are already granted).

**Never:** no new scope, no live API calls, no Graph version change, no migration, no image conversion.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path | approved, 1 image, no text | unpublished photo, photo_stories; leg published with post id and Story url | none |
| No image / two images | 0 or 2 refs | "A Facebook Story needs exactly one image." | no Meta call |
| Caption or image text | text present | "Facebook Stories do not show a caption..." | no Meta call |
| WEBP image | .webp URL | "The Story image is a WEBP file..." at gate, review state, publisher | no Meta call |
| Story call fails | 5xx | leg failed; retry reuses the uploaded photo | none |
| Token expired / refused / rate limited | 401 or code 190; 403 or 10/200/368; 429 or 4/17/32/613 | plain reconnect, refused, or wait message | leg failed |
| Stale photo | unposted photo older than 23 h | photo uploaded again | none |
| Earlier plan published on same Page | publish record with this Page tag | `already_published`, leg stamped | no Meta call |
| Page reconnected | publish record from another Page | posts to the new Page | none |
| Story url not listed | read-back misses | post id captured, permalink None | warning logged |

</intent-contract>

## Code Map

- `backend/app/integrations/meta.py` -- `upload_facebook_unpublished_photo`, `publish_facebook_photo_story`, `fetch_facebook_story_url`, `_facebook_page_error` (Graph error code normalization), `_json_dict`.
- `backend/app/services/publish_dispatch.py` -- `facebook_story_step` (`photo`, `publish`).
- `backend/app/services/publishing.py` -- `_active_facebook_story_leg`, `_facebook_page_tag`, `_facebook_story_fingerprint`, `build_facebook_story_step_calls`, `prune_facebook_story_progress`, `_facebook_story_permalink_resolver`, `_facebook_story_platform_reason`, `_publish_facebook_story`, routing in both chains.
- `backend/app/services/platform_limits.py` -- `FACEBOOK_STORY_*` constants, range entry, text note, `facebook_story_url_supported`.
- `backend/app/services/post_formats.py` -- Facebook `story` selectable and publishable, "A Facebook Story".
- `backend/app/services/pre_publish_validation.py` -- `facebook_story_image_format_violations`, `_selection_image_urls`, `media_file_violations` covers the Facebook Story.
- `frontend/components/campaigns/SocialPostEditors.tsx`, `FormatSelector.tsx` -- Facebook section renders the selector and the manager; `platformLabel` prop.

## Tasks & Acceptance

**Execution:**
- [x] Meta docs check and thin calls.
- [x] Registered step, plan, pruning, publisher, routing in both chains.
- [x] Formats, limits, text note, file-type rule.
- [x] Facebook editor wiring.
- [x] Tests: new `tests/services/test_facebook_story_publish.py` (65); updates in `test_instagram_story_publish.py`, `test_post_format_selection.py`; frontend `SocialPostEditors.test.tsx` (+3).
- [x] Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Acceptance Criteria:**
- Given an approved Campaign with Story selected for a Facebook Page and one image, when published, then the thin `(facebook_page, story)` step posts to `POST /{page-id}/photo_stories` (after the unpublished photo upload) and each action returns `PublishStepResult`.
- Given the Story publishes, when the orchestrator finishes, then the post id and the Story link are captured on `campaign_posts` and the leg is `published`.
- Given no image or more than one image, when validated pre-publish, then publish is blocked with "A Facebook Story needs exactly one image."

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 9: (high 0, medium 2, low 7)
- defer: 3: (high 0, medium 1, low 2)
- reject: 11: (high 0, medium 0, low 11)
- addressed_findings:
  - `[medium]` `[patch]` Meta reports an expired token or a refused permission as HTTP 400 with a Graph code, so the plain messages would rarely fire; `_facebook_page_error` now normalizes codes 190, 10/200/368, 4/17/32/613 (tests added).
  - `[medium]` `[patch]` A Story recorded on a previously connected Page blocked posting to the new Page; the publish step name now carries a Page tag and only same-Page records count as already published (test added).
  - `[low]` `[patch]` A non-JSON or non-object 200 body escaped as an unexpected error; `_json_dict` makes it a `PlatformError` (test added).
  - `[low]` `[patch]` The read-back asked for no fields and read one page; it now requests `post_id,url` and follows up to 3 pages (test added).
  - `[low]` `[patch]` Rate limits showed raw text; they now get a plain wait message (test added).
  - `[low]` `[patch]` No test proved the WEBP message reaches the review state; added through `post_format_file_messages` and `build_post_format_state`.
  - `[low]` `[patch]` Untested integration error paths (success without post id); added.
  - `[low]` `[patch]` Comments and docstrings understated the file rule or wrapped badly (validation comment, `campaigns.py`, `post_formats.py`); fixed.
  - `[low]` `[patch]` Import order and redundant empty-list guards in `pre_publish_validation.py`; fixed.
- rejected (noise or by design): 10 MB not enforced (the pool caps uploads at 5 MB); extensionless URL bypass (same accepted rule as 28.5, storage URLs carry extensions); stale hidden feed text kept on the campaign (by design since 28.6, restored on switch back); label without `htmlFor` in media mode (same as the Instagram section; the manager has its own labelled controls); analytics for Stories (no `PublishedPost`, metrics never read them); CREATE_CONTENT not surfaced before publish (needs a live call, mapped to a plain 403 message, listed for live verification); animated GIF behavior (moved to live verification); WEBP block called out as an addition (it is the "image limits" part of the intent); frontend tests not rendering the note and count messages (shared `MediaItemsManager` behavior covered by 28.6 tests); test helper request method; feed path not reusing the new helper (deferred instead).

## Design Notes

```python
[{"name": "fb_story_photo_<fp>", "kwargs": {"action": "photo", "image_url": url, ...}},
 {"name": "fb_story_publish_<page_tag>_<fp>", "kwargs": {"action": "publish", ...}, "refs_from": {"photo_id": "fb_story_photo_<fp>"}}]
```

`<fp>` hashes the Page, the media item id, and its URL (a Story sends no text); `<page_tag>` hashes the Page id alone.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest tests -q` -- expected: failure set identical to HEAD b19d0c2 baseline (59 failed).
- `cd backend && .venv/Scripts/python -m pytest tests/services/test_facebook_story_publish.py -q` -- expected: 65 passed.
- `cd frontend && npx vitest run __tests__/components/SocialPostEditors.test.tsx __tests__/components/FormatSelector.test.tsx __tests__/components/MediaItemsManager.test.tsx` -- expected: pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

Status: done

**Summary:** Facebook Page image Stories publish. `story` is a selectable, media-selection, publishable Facebook Page format with exactly one pool image (`FACEBOOK_STORY_RANGE`). The flow, checked against Meta's Page Stories API guide, is an unpublished `POST /{page-id}/photos` then `POST /{page-id}/photo_stories` with `photo_id`; both are thin calls behind one registered `(facebook_page, story)` step (`photo`, `publish`). `_publish_facebook_story` follows the 28.6 lock-first shape and runs the resumable engine; capture is `campaign_posts` only with the Story `post_id` and the `url` read back from `GET /{page-id}/stories`. No new permission is needed. Text is blocked with the shared no-caption rule, and a WEBP image is blocked before publish. The Facebook editor section now renders `FormatSelector` and `MediaItemsManager`.

Process note: planning and implementation ran inline per the dispatching instructions; only the four review layers ran as subagents, fed the diff through a scratch file.

**Files changed:**
- `backend/app/integrations/meta.py` -- Page photo Story calls, read-back, error normalization.
- `backend/app/services/publish_dispatch.py` -- Facebook Story step.
- `backend/app/services/publishing.py` -- plan, publisher, routing.
- `backend/app/services/platform_limits.py` -- Facebook Story constants, range, note, file check.
- `backend/app/services/post_formats.py` -- Facebook `story` selectable and publishable.
- `backend/app/services/pre_publish_validation.py` -- Facebook Story file-type rule.
- `backend/app/routers/campaigns.py` -- docstring only.
- `frontend/components/campaigns/SocialPostEditors.tsx`, `frontend/components/campaigns/FormatSelector.tsx` -- Facebook selector and manager wiring, `platformLabel`.
- Tests: `test_facebook_story_publish.py` (new), `test_instagram_story_publish.py`, `test_post_format_selection.py`, `SocialPostEditors.test.tsx`.
- Docs: `epic-28-context.md`, `deferred-work.md`, `sprint-status.yaml`.

**Review:** 9 patches (medium 2, low 7), 3 deferred, 11 rejected. Follow-up review recommended: true (score 3 x 2 + 7 = 13).

**Verification:**
- Baseline at HEAD b19d0c2 (measured before any change): backend 59 failed, 2005 passed; frontend 23 failed, 523 passed (TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus). The merge broke nothing that needed a `fix(merge)` commit.
- After: backend 59 failed, 2070 passed; the failing test ids are identical to the baseline list. Frontend 23 failed, 526 passed, same five files. `npm run build`: success.
- No live API calls were made.

**Residual risks:** see frontmatter `deferred` and deferred-work "Needs live account verification (Story 28.7)".
