---
title: 'Story 29.9: Publish LinkedIn Native Video'
type: 'feature'
created: '2026-11-30'
status: 'done'
baseline_commit: '57613e1fb96640c4dc75324ae8fdfb60de252ff9'
review_loop_iteration: 1
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
warnings: ['oversized']
deferred:
  - summary: >-
      The video media title is the Campaign title (else the file name) and is not editable yet.
    evidence: |-
      The composer says so in plain words; an editable title needs a content schema field and UI.
    severity: low
  - summary: >-
      The organization approval message appears after LinkedIn refuses, not as a new pre-publish check.
    evidence: |-
      LinkedIn offers no read that tells whether the app has Community Management approval; the Connections notice from Epic 28 is the pre-publish surface.
    severity: low
  - summary: >-
      A dropped upload (expired, failed, timed out) stays on LinkedIn as an unposted video.
    evidence: |-
      The Videos API documents no delete for an unposted video.
    severity: low
  - summary: >-
      The sealed init ref grows with the file (one upload URL per 4 MB part, compressed and encrypted).
    evidence: |-
      About 125 URLs for 500 MB; acceptable in JSONB; a separate session store would be an engine change.
    severity: low
---

<intent-contract>

## Intent

**Problem:** LinkedIn offers Feed, Multi-image, Poll and Document only. Users cannot publish native video to a LinkedIn profile or organization page.

**Approach:** Make `(linkedin, video)` selectable and publishable on the 29.3 PUSH recipe, copying the 29.8 shape: thin single-call Videos API functions (initializeUpload, one part PUT returning its ETag, finalizeUpload, status read, the video post), one registered `(linkedin, video)` step (`init`, `upload` with `chunked_upload` calling `push_upload` on the INDEX protocol, `finalize`, `status` with `processing_wait`, `post` with `non_idempotent`), a split fingerprint, a rebuild rule for expired upload URLs, a publisher in the 29.4/29.8 shape with member and organization authors through the shared Epic 28 helpers, routing first in the LinkedIn branch of both dispatcher chains, the pair in `SINGLE_VIDEO_PAIRS`, the post text seeded from `linkedin_post` and limited by `HARD_LIMITS["linkedin"]`, the video fit at approval and in the gate, and `LegVideoPicker` in the LinkedIn section labelled "Post text".

## Boundaries & Constraints

**Always:** one platform call per step action (upload sends one part per `send_chunk`); the worker holds at most one part; part ranges are the documented 4,194,304-byte layout and LinkedIn's instructions must match it; upload URLs only on an https `*.linkedin.com` host, and no token is sent to them at all (the Videos API sample sends none); upload URLs and the upload token never in the clear in meta, logs or metrics; the post is the single `non_idempotent`, terminal step; capture to `campaign_posts` only with the raw post URN and `https://www.linkedin.com/feed/update/{urn}`; video fit checked only at approval and in the publish and schedule gate (AD-9); plain copy without em-dash, double-dash, emoji, exclamation marks.

**Block If:** a new OAuth scope would be needed (it is not: `w_member_social` and `w_organization_social` are already requested).

**Never:** no migration, no full video preview (29.11), no live API calls, no change to the 28.x image or document flows.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy path, member | one ready MP4, status AVAILABLE | init (owner `urn:li:person:...`), parts 0..n, finalize with the ETags in order, one post; leg `published` with the URN and feed permalink | none |
| Organization | target organization with a page | owner and author `urn:li:organization:{id}`, no member lookup | 403 shows the Community Management message with the personal-profile fallback |
| Organization without page | target organization, no org id | plain "choose a page or your personal profile" | nothing sent |
| Processing | PROCESSING or WAITING_UPLOAD | polled at 15 s, continuation up to 30 min | timeout drops the upload, plain message |
| Interrupted upload | part k fails | leg failed plainly, checkpoint at k with k ETags | retry resumes at k, parts before k never re-sent |
| Upload budget | upload past 240 s | continuation `uploading` | next run continues |
| URLs expired | recorded expiry passed (15 min margin) or 401/403 on a part or 400 EXPIRED_UPLOAD_URL | upload dropped | retry initializes a new video and starts from part 0 |
| Processing failed | PROCESSING_FAILED | plain message plus LinkedIn's cleaned reason; upload dropped | retry uploads again |
| Definite post refusal | 4xx on post | plain message, attempt marker cleared | retry posts once, no re-upload |
| Unknown post outcome | 5xx or timeout on post | `outcome_unknown` | never posted again without "Post again anyway" |
| Scope 403 (member) | 403 naming a permission or scope | "Reconnect LinkedIn ..." | other 403s read as a plain refusal |
| Foreign upload host | initializeUpload answers a non-LinkedIn URL | refused before any byte is sent | plain failure |
| Misfit video | MOV, HEVC, under 75 KB | gate and review state show "LinkedIn videos ..." messages | publish blocked |

</intent-contract>

## Code Map

- `backend/app/integrations/linkedin.py`: `initialize_video_upload`, `upload_video_part`, `finalize_video_upload`, `get_video_status`, `create_video_post`; `LinkedInVideoScopeError`, `LinkedInUploadUrlExpiredError`, `LINKEDIN_VIDEO_SCOPE_MESSAGE`.
- `backend/app/services/publish_dispatch.py`: `linkedin_video_step` (registered for `(linkedin, video)`), sealed session (`seal_linkedin_video_session`, `open_linkedin_video_session`, `LinkedInVideoSession`), `linkedin_video_part_layout`, `classify_linkedin_video_status`, `linkedin_video_status`, `LinkedInVideoError`, `LinkedInVideoProcessingError`, plain messages.
- `backend/app/services/publishing.py`: `build_linkedin_video_step_calls`, `prune_linkedin_video_progress` (rebuild rule), `_discard_linkedin_video_upload`, `linkedin_video_title`, `_publish_linkedin_video`, `_active_linkedin_video_leg`, routing in `dispatch_publish` and `dispatch_publish_for_platform`.
- `backend/app/services/post_formats.py`: LinkedIn `video` in `VALID_FORMATS_BY_PLATFORM`, `PUBLISHABLE_FORMATS_BY_PLATFORM`, `SINGLE_VIDEO_PAIRS`, `_MEDIA_POST_SUBJECTS`.
- `backend/app/services/video_constraints.py`: `LINKEDIN_VIDEO_PART_BYTES` (4,194,304).
- `frontend/components/campaigns/SocialPostEditors.tsx`: `LegVideoPicker` in `data-social-section="linkedin"` with "Post text", no Feed choice, and the title note.
- Tests: `backend/tests/services/test_linkedin_video_publish.py` (89 tests), updated format-list assertions in 4 existing test files, one new `SocialPostEditors` test.

## Tasks & Acceptance

- [x] Thin Videos API integration functions with host check, ETag, expiry and scope errors.
- [x] Registered step on the PUSH recipe; sealed session; ETags carried to finalize in the upload step's ref.
- [x] Plan with split fingerprint; rebuild rule; dead-upload drop.
- [x] Publisher in the 29.4/29.8 shape; member and organization authors; capture to `campaign_posts`.
- [x] Routing at the top of the LinkedIn branch in both chains with the 5 second stagger.
- [x] Selectable and publishable; seeded from `linkedin_post`; limit and fit gates.
- [x] Frontend picker mounted in the LinkedIn section.
- [x] Review: all findings fixed or deferred with a reason.

AC1 (thin steps upload and post via `rest/posts` with the durable job): covered by the engine tests. AC2 (organization): org author through `resolve_linkedin_author`, org 403 shows `LINKEDIN_ORG_FORBIDDEN` (Community Management, personal-profile fallback in Connections), missing page fails before any call. AC3 (post id and permalink, `published`): publisher happy path.

## Spec Change Log

- Review iteration 1: finalize no longer applies the 15 minute expiry margin; a refused repeat finalize is settled by one status read; a 403 on a part PUT and any 2xx are handled; data faults read as "did not finish cleanly" instead of "links expired"; the checkpoint guard on ETag count; timeouts drop the upload; LinkedIn's failure reason is cleaned for user copy; 5xx reads plainly; the prune pins naive UTC; the discard locks the row and clears the checkpoint; a dedicated `_LINKEDIN_VIDEO_REUSE_WINDOW`; the title is stated in the composer.

## Review Triage Log

Four reviewers (blind hunter, edge case hunter, verification gap, intent alignment) on the full diff.

- Fixed: finalize inside the margin threw away a finished upload; repeat finalize after a lost answer could never succeed; misleading "expired" message for checkpoint faults; technical 503 text reaching users; 403 on a pre-signed part URL not treated as expired; checkpoint left behind on discard and unlocked read; `send_chunk` could misplace ETags; title chosen silently (now stated in the composer); progress-line test used the wrong checkpoint shape (now the real INDEX checkpoint); a tautological assertion; missing tests (part expiry discard and retry, finalized prune with an expired session, weak ETag, 400 and 403 expiry on a part, malformed init answers, 401 init, discard keeping a recorded post, timeout drop, plain 5xx, finalize in the margin, refused repeat finalize, reason cleaning, non-finite expiry); unbounded and unclean `processingFailureReason`; WAITING_UPLOAD stuck for every retry (timeout now drops the upload and WAITING_UPLOAD is logged on its own); naive datetime `.timestamp()`; non-finite `uploadUrlsExpireAt`; status GET non-transport httpx errors; status GET sent a Content-Type; image reuse constant borrowed; `base64` imported in functions; broad `except Exception` on session open; types docblock reflow; confusing test variable name.
- Deferred with reason (deferred-work.md): editable title; pre-publish organization approval check; unposted videos left on LinkedIn; sealed ref size; the 5 second stagger on the new branch is not separately tested (a Campaign has one LinkedIn leg, so the stagger only applies across platforms in the loop, as in 28.x).
- Decided (intent alignment): the organization message follows the Epic 28 reading (message on refusal plus the Connections notice); a scope 403 on an organization target reads as the organization message, since the cause and the fix (page role or Community Management approval, or switch to the profile) are the same.

## Design Notes

- **Part ranges are derived, not stored.** The Videos API documents the layout ("The first entry is byte range: 0 - 4194303, the next one with 4194304 - 8388607 and so on"). `LINKEDIN_VIDEO_PART_BYTES` lives in the constraint-map; the init step compares LinkedIn's instructions with `linkedin_video_part_layout(size, part)` and refuses any other layout before a byte is sent, so `push_upload` can use a fixed `chunk_size` unchanged.
- **Upload URLs travel in the init ref, sealed.** Only refs pass between steps. The init ref is `{video URN}|{sealed}` where sealed is `encrypt_credential(base64(zlib(json{t: uploadToken, e: uploadUrlsExpireAt, u: [urls]})))` (AES-256-GCM with the credential key, as stored platform tokens are). Nothing in the clear in meta, logs or metrics; the URN stays readable.
- **ETags travel in the upload ref.** `send_chunk` returns `{"etags": [...]}` (checkpoint state, guarded so the count always equals the part index); the upload step's ref is the compact JSON ETag list, so finalize reads it after the engine clears the checkpoint.
- **No change to `push_upload` or the engine.**
- **Rebuild rule.** Before finalize, an init session that cannot be read or expires within 15 minutes drops every unposted upload record (new video URN, so the checkpoint restarts from zero). A 401 or 403 on a part, a 400 EXPIRED_UPLOAD_URL, PROCESSING_FAILED, a 404 on status and a timeout also drop it. After finalize the URLs are no longer needed, so the finalized video is kept. 23 hour reuse window as for other LinkedIn uploads.
- **Title.** `content.media.title` is the Campaign title, else the file name without extension, at most 200 characters; the composer says "LinkedIn shows the campaign title as the video title."
- **Permissions.** `w_member_social` (member) and `w_organization_social` with ADMINISTRATOR, DIRECT_SPONSORED_CONTENT_POSTER or CONTENT_ADMIN (Videos API: ADMIN or DSC for a company owner); both already requested; no new scope.

## Verification

- Backend `pytest` whole tree, frontend `vitest`, `npx tsc --noEmit`, `npm run build`: see Auto Run Result.
- No live API calls; the LinkedIn side is a fake HTTP client and `FakeLinkedIn` over the real engine on the 29.3 fake clock.

## Auto Run Result

Status: done. Docs verified 2026-11-30 on learn.microsoft.com: Videos API (updated 2026-03-02, li-lms-2026-01 to 2026-11) and Posts API (updated 2026-05-13). LinkedIn-Version 202602 is in range (202601 sunsets 2027-01-15).
