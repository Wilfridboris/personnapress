---
title: 'Upload and publish a LinkedIn Document post'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '35456843eeb3c7f609bdcd6eaf6103f6d5e10df5'
baseline_revision: '35456843eeb3c7f609bdcd6eaf6103f6d5e10df5'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
deferred:
  - summary: >-
      The row lock is released after the upload step commits, so two concurrent publishes of one Document leg could both wait and post.
    evidence: |-
      The engine commits after every recorded step (same as the Instagram carousel and Story waits since 28.3). The window is the readiness wait. A run-level publish lock is already a deferred Epic 28 item (28.3, 28.4).
    location: >-
      backend/app/services/publishing.py run_resumable_publish
    severity: medium
  - summary: >-
      A post call that times out after LinkedIn created the post records nothing, so a retry can post a second Document.
    evidence: |-
      Shared by every engine publisher (lost response, deferred since 28.3 and 28.4); needs an idempotency or read-back design across formats.
    location: >-
      backend/app/services/publish_dispatch.py linkedin_document_step post
    severity: medium
  - summary: >-
      The readiness wait (up to 300 seconds) runs inline in the publish job and delays the other platforms of the same Campaign.
    evidence: |-
      Same inline pattern as the Instagram container wait (up to 4 minutes). Moving waits to a follow-up job is an engine-level change.
    location: >-
      backend/app/services/publish_dispatch.py _await_linkedin_document_ready
    severity: low
---

# Upload and publish a LinkedIn Document post

<intent-contract>

Story 28.10 (sprint key `28-10-upload-and-publish-a-linkedin-document-post`), epic file `_bmad-output/planning-artifacts/epics-rich-media-publishing.md`:

- Given an approved Campaign with a rendered Document PDF from Story 28.9, when it is published, then thin steps upload the PDF and publish it as a Document post via `rest/posts` with a document reference, returning typed `PublishStepResult` values.
- Given the target is an organization page, when the Campaign is published, then it publishes on the current Development tier, and if the org lacks Community Management Standard approval the user sees a clear pre-publish message and a personal-profile fallback option.
- Given the document publishes, when the orchestrator finishes, then the post ID and permalink are captured on `campaign_posts` and status is set to `published`, with resume progress recorded per step.

Binding plan from the caller (from the 28.9 contract): require render `ready`, `media_refs == [media_item_id]`, and a matching `content_hash` before any LinkedIn call, at the gate and inline review state too; bytes from storage checked against `LINKEDIN_DOCUMENT_MAX_BYTES` / `MAX_PAGES`; initializeUpload plus PUT; bounded poll with named constants and a distinct timeout reason; `content.media {title, id}` with escaped commentary; `(linkedin, document)` publishable, registered, and routed in both chains after the poll check; lock-first publisher using the 28.8 shared LinkedIn helpers; capture to `campaign_posts` only; DocumentRenderPanel updated only for publish state.

</intent-contract>

## Intent

Publish the PDF rendered by Story 28.9 as a LinkedIn Document post for a member or an organization page, resumably and never twice, and refuse plainly when the PDF is not the one the slides describe.

## Boundaries & Constraints

- No migration (Alembic head stays `d3b8f61a2c47`); `document` and `DocumentContent` exist since 28.9.
- No live LinkedIn calls; real-account checks are listed under "Needs live account verification (Story 28.10)" in `deferred-work.md`.
- The full in-gate slide preview stays Story 28.11.

## I/O & Edge-Case Matrix

| Input | Result |
| --- | --- |
| Ready, referenced, current PDF; member connection | upload (owner `urn:li:person:*`), wait for AVAILABLE, post; leg `published` with URN and feed permalink |
| Organization connection with a page | owner and author `urn:li:organization:{id}`, no member lookup |
| Organization without a page | fails before any call with `LINKEDIN_ORG_MISSING` |
| 403 on an organization upload or post | `LINKEDIN_ORG_FORBIDDEN` (Community Management or admin, profile fallback via Connections) |
| Render pending or failed | gate, review state, and publisher: "not ready ... Wait for it to finish, or if it stopped, create the PDF again" |
| `media_refs` no longer the rendered item | "no longer attached ... Create the PDF again" |
| Slides or title edited after render | "The slides changed after the PDF was made. Create the PDF again before publishing." |
| Commentary edited after render | allowed (commentary is not drawn in the PDF) |
| Stored bytes differ from the recorded sha256 | refused before upload, "no longer matches the slides" |
| Still PROCESSING after 300 s | leg `failed`, distinct timeout reason, upload kept for the retry |
| PROCESSING_FAILED, 404 on status, or still WAITING_UPLOAD at the end | upload discarded, retry uploads again |
| 429 or 5xx on one status check | checked again inside the bound |
| Post step already recorded (any plan) | stamped published before validation or any LinkedIn call; the gate skips the PDF rule for it |
| Unposted upload older than 23 h, or a new PDF, author, title, or text | plan rebuilt (fingerprinted step names) |

## Code Map

- `backend/app/integrations/linkedin.py`: `upload_document` (initializeUpload plus PUT, LinkedIn https host check before the token is sent, JSON guards, network errors as plain 503), `get_document_status` (URL-encoded URN), `create_document_post` (`content.media`, little-text commentary).
- `backend/app/services/publish_dispatch.py`: `LinkedInDocumentError(discard_upload)`, poll constants, messages, `pdf_page_count`, `_load_linkedin_document`, `_await_linkedin_document_ready`, registered `linkedin_document_step` (`upload`, `await_ready`, `post`).
- `backend/app/services/document_render.py`: `document_publish_blocker`, `document_post_recorded`, messages, `DOCUMENT_POST_STEP_PREFIX`.
- `backend/app/services/publishing.py`: `build_linkedin_document_step_calls`, `prune_linkedin_document_progress`, `_resolve_linkedin_document_pdf`, `_discard_linkedin_document_upload`, `_publish_linkedin_document`, `_active_linkedin_document_leg`, routing in both chains.
- `backend/app/services/post_formats.py`: `(linkedin, document)` publishable.
- `backend/app/services/pre_publish_validation.py`: the gate applies the blocker to the active document leg.
- `backend/app/routers/campaigns.py`, `schemas/campaign.py`: `DocumentRenderInfo.published / permalink / publish_error`; review messages include the blocker.
- `frontend/components/campaigns/DocumentRenderPanel.tsx`, `lib/types.ts`: published state with the LinkedIn link, failure alert, regenerate hidden once published.
- Tests: `backend/tests/services/test_linkedin_document_publish.py` (new, 31), four existing test files flipped to "publishable", `frontend/__tests__/components/DocumentRenderPanel.test.tsx` (+2).

## Tasks & Acceptance

- [x] LinkedIn Documents API and Posts API checked on learn.microsoft.com (2026-11-30).
- [x] Thin calls and one registered step returning `PublishStepResult`.
- [x] Shared blocker at the gate, review state, and publisher.
- [x] Lock-first publisher, member and organization authors, fingerprints, rebuild, discard, never republish.
- [x] Routing in both chains after the poll check; publishable.
- [x] Panel shows published link and failure reason.
- [x] Tests for every row of the matrix.

## Spec Change Log

- None.

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 14 (high 1, medium 6, low 7)
- defer: 3 (medium 2, low 1)
- reject: 12
- addressed_findings:
  - `[high]` `[patch]` the gate checked the PDF on a document row even when another row was the platform's active leg; now only the active leg (`pick_active_campaign_post`) is checked.
  - `[medium]` `[patch]` a leg with a recorded post was blocked forever by the gate when the slides changed afterwards; the gate now leaves it to the publisher, which stamps it.
  - `[medium]` `[patch]` one 429 or 5xx status check failed the whole publish; transient statuses are checked again inside the bound, network errors read as 503.
  - `[medium]` `[patch]` a 404 on the status check, or a document still WAITING_UPLOAD at the end, kept a dead upload for every retry; both now discard it.
  - `[medium]` `[patch]` the bearer token was sent to any `uploadUrl` host; only https LinkedIn hosts are accepted.
  - `[medium]` `[patch]` storage errors outside httpx surfaced as "failed unexpectedly"; any storage failure now falls back to the public URL, then a plain load message.
  - `[medium]` `[patch]` `pdf_page_count` missed streams without a newline before `endstream`, inflated without a cap, and ran on the event loop; fixed (regex, 5 MB cap per stream, `to_thread`).
  - `[low]` `[patch]` a non-object initializeUpload body raised `AttributeError`; guarded.
  - `[low]` `[patch]` the gate told the user to recreate a PDF that was still being made; wording now says to wait or recreate.
  - `[low]` `[patch]` size and page messages gave no fix; they now say to shorten or remove slides and create the PDF again.
  - `[low]` `[patch]` an old publish failure stayed on the panel after a newer PDF; hidden once a render is newer than the failure or in progress.
  - `[low]` `[patch]` misleading `discard_upload` on load errors (nothing recorded yet); removed and the docstring corrected.
  - `[low]` `[patch]` single 60 s timeout for the PDF PUT; write timeout raised to 180 s.
  - `[low]` `[patch]` discarded document URNs were not logged; now logged.

Rejected (noise or already covered): stagger block repetition (matches the existing branches), the `format_not_publishable_message` assertion (documents the helper), MB rounding (the constant is decimal 100,000,000), `commentary` None (schema default is ""), the stale sentence duplicated in the panel (pre-existing from 28.9), regenerate on a published leg (the 28.9 route already returns 409 `DOCUMENT_LOCKED`), gate size and page checks from recorded values (the renderer already caps at 20 pages and 100,000,000 bytes), proactive Community Management message (decided in 28.5: approval cannot be detected without a live call; reactive message plus the Connections destination switch), "Development tier" (no tier-specific behavior exists or is needed), router-level 422 test (the shared `validate_campaign_for_publish` is what both routes call), `PublishedPost` never written (the engine never writes it), live API fidelity (listed for live verification).

## Design Notes

- Upload is ONE step that makes two LinkedIn calls (initializeUpload, PUT), mirroring `upload_image`: the `uploadUrl` is not a ref the engine can carry to a resumed PUT, and an initialized document that never gets bytes is never posted, so re-running both is safe.
- The PUT sends the bearer token, as the Documents API sample does, but only to an https `*.linkedin.com` host.
- Wait: first check immediate, then every `LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS` (5) for at most `LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS` (300). LinkedIn documents no processing time.
- Fingerprints: upload = author + PDF sha256 (an edited title or commentary keeps the upload); post = author + sha256 + title + commentary.
- The sha256 recorded by the render is checked against the downloaded bytes, so the page count recorded at render time is trustworthy; `pdf_page_count` is a second, independent check.
- A recorded post is checked BEFORE validation (unlike 28.8, which validates first) so a live post is never failed because the slides were edited afterwards.

## Verification

- `backend/.venv/Scripts/python -m pytest tests/services/test_linkedin_document_publish.py` (31 passed).
- `pytest tests/services tests/routers`: 11 failed, all in `tests/routers` and identical to the HEAD 3545684 baseline (checked in a HEAD worktree).
- Full backend suite: 59 failed (baseline 59; failing files unchanged).
- Frontend `npx vitest run`: 23 failed in TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus (baseline); `DocumentRenderPanel.test.tsx` 8 passed; `npm run build` passes.

## Auto Run Result

Status: done

- Summary: LinkedIn Document is publishable. The publisher checks the rendered PDF (ready, referenced, current), uploads it through the Documents API, waits for AVAILABLE within a bound, and posts `content.media {title, id}` for a member or an organization page, resumably and never twice. The gate and the review state apply the same PDF rule; the Approval Gate panel shows the published link or the failure reason.
- Review: 14 patches applied, 3 deferred (frontmatter and deferred-work.md), 12 rejected.
- Follow-up review recommended: true (1 high patch; score 3 x 6 + 7 = 25).
- Residual risks: no live LinkedIn call was made; concurrent publish and lost post responses share the engine-wide gaps already deferred.
