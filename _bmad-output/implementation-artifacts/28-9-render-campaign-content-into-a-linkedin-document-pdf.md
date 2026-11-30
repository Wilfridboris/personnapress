---
title: 'Render Campaign content into a LinkedIn Document PDF'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_commit: '097bc8f2f38ec25f66899ba8c858185f285c4027'
baseline_revision: '097bc8f2f38ec25f66899ba8c858185f285c4027'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/AGENTS.md'
warnings:
  - oversized
deferred:
  - summary: >-
      The render time bound abandons the wait but cannot stop the worker thread.
    evidence: |-
      asyncio.wait_for around asyncio.to_thread marks the leg failed after DOCUMENT_RENDER_TIMEOUT_SECONDS, but Python threads cannot be killed; a pathological render keeps using CPU until it ends. Real renders take well under a second (20 page cap), so a subprocess pool is not worth it yet.
    location: >-
      backend/app/services/document_render.py _render_with_bounds
    severity: low
  - summary: >-
      Rendered PDFs sit in a public bucket before approval, readable by anyone holding the URL.
    evidence: |-
      Same model as the campaign image pool (public article-images bucket). The URL carries the campaign and leg UUIDs plus a content hash, so it is unguessable; signed URLs would need a refresh path in the review UI and in the 28.10 publisher.
    location: >-
      backend/app/services/document_render.py DOCUMENT_BUCKET
    severity: low
  - summary: >-
      Format jobs older than the 15 minute stale window are hidden but never marked failed in the jobs table.
    evidence: |-
      Pre-existing systemic gap (deferred-work: no reaper for orphaned jobs); the review state no longer shows them as running.
    location: >-
      backend/app/db/repositories/jobs.py get_active_format_generation_job
    severity: low
  - summary: >-
      Campaign deletion through client delete or account cleanup can fail on foreign keys from campaign_posts, media_items, and published_posts.
    evidence: |-
      Pre-existing: no ON DELETE CASCADE on those FKs and delete_client and _delete_user_data never delete them. The PDF cleanup hook only runs after a successful commit, so it inherits this.
    location: >-
      backend/app/db/repositories/clients.py delete_client; backend/app/workers/cleanup.py _delete_user_data
    severity: medium
  - summary: >-
      Regenerate has no rate limit; repeated Create new slides clicks each start an LLM drafting job.
    evidence: |-
      Same as every other generation endpoint today; a per-campaign debounce belongs with a shared rate-limit policy.
    location: >-
      backend/app/routers/campaigns.py regenerate_campaign_document
    severity: low
  - summary: >-
      PDF cleanup on client deletion runs on the request path before the 204.
    evidence: |-
      Bounded (500 objects per campaign) and best effort; moving it to BackgroundTasks changes the route signature that existing tests call.
    location: >-
      backend/app/routers/clients.py delete_client_detail
    severity: low
---

# Render Campaign content into a LinkedIn Document PDF

<intent-contract>

Story 28.9 (sprint key `28-9-render-campaign-content-into-a-linkedin-document-pdf`), epic file `_bmad-output/planning-artifacts/epics-rich-media-publishing.md`:

- Given a Campaign with Document selected for LinkedIn, when the document is generated, then the Campaign content is rendered into a multi-slide PDF from a defined template, using the `document` registry shape (`title, text`) and any per-slide content.
- Given the PDF is generated, when the user reviews it in the Approval Gate, then a preview of the rendered slides is shown, and regeneration is possible before approval.
- Given rendering fails, when the error occurs, then the Campaign is not blocked on other platforms, and the user sees a plain-language error with a retry option.

Binding constraints from the caller: pure-Python PDF library (no system deps, no headless browser, no Pillow), pinned, commercial-compatible licence; render inside a durable `jobs` record, bounded in pages and time, never stuck generating; bundled open-licensed fonts, graceful glyph fallback; slides drafted in the Client voice with Anthropic and Gemini parity and a registered `(linkedin, document)` schema; no em-dash or double-dash in prompts or fixed PDF text; restrained Paper Style; no overflow; LinkedIn document limits verified and stored as named constants; PDF in Supabase Storage referenced per the media model and cleaned up with the Campaign; `document` selectable for LinkedIn but not publishable; Approval Gate gets a minimal read-only state (drafting indicator, slide count, link to the PDF); the full preview is Story 28.11.

</intent-contract>

## Intent

Let a user pick Document for LinkedIn and get, off the request path, slides drafted in their voice and rendered into a carousel-style PDF they can open and regenerate before approval, with plain errors and a retry, without blocking the Campaign's other platforms. Story 28.10 uploads and publishes it.

## Boundaries & Constraints

- No migration: `document` has been in `post_format_enum` since `9b124bc58957`; `media_items.media_type` is text. Alembic head stays `d3b8f61a2c47`.
- `(linkedin, document)` is NOT in `PUBLISHABLE_FORMATS_BY_PLATFORM`; the gate says "LinkedIn Document publishing is not available yet."
- AC2's "preview of the rendered slides" is delivered as the PDF opened in a new tab plus slide count, as the caller scoped; the in-gate slide preview is Story 28.11.

## I/O & Edge-Case Matrix

| Input | Result |
| --- | --- |
| Switch LinkedIn to Document (empty) | leg `media_refs=[]`, `meta.document_render.status=pending`, format_generation job enqueued (a running job is not reused) |
| Job runs | slides drafted (both providers), schema-validated, written by the guarded update; PDF rendered, stored, media item created, leg references it, status `ready` |
| Render or storage fails | leg `failed` with a plain message; job completes; other legs untouched |
| Job dies or goes stale (15 min) | review state reads `failed`: "Creating the PDF did not finish. Try again." |
| Try again | `POST .../document/regenerate {redraft:false}` re-renders the same slides |
| Create new slides | `{redraft:true}` clears content, drafts and renders again |
| Switch out of Document | PDF row and object deleted, `media_refs` and render state cleared before the media seed |
| Text with glyphs Geist lacks (CJK, emoji) | drawn as `?`, counted in `replaced_characters`, noted in the panel |
| Overlong slide | type shrinks to floors, then the body continues on another page; over 20 pages fails plainly |
| Client or account deleted | `campaign-documents/{campaign_id}/` removed after commit, best effort |

## Code Map

- `backend/app/services/document_pdf.py` (new): pure renderer (pydyf + fontTools, embedded Geist subset, Paper Style template, measure, wrap, shrink, split, glyph fallback, limits), `content_fingerprint`.
- `backend/app/services/document_render.py` (new): render in a thread under a timeout, store, create the `media_items` row, reference it, record state; `drop_document_items`, `delete_campaign_documents`, render state helpers.
- `backend/app/assets/fonts/Geist-Regular.ttf`, `OFL.txt` (new): bundled font and licence.
- `backend/app/services/platform_limits.py`: LinkedIn document limits and our document bounds.
- `backend/app/schemas/content_schemas.py`: `DocumentContent`, `DocumentSlide`, version 4.
- `backend/app/services/post_formats.py`: Document selectable on LinkedIn, display name.
- `backend/app/services/pre_publish_validation.py`: `_validate_document`.
- `backend/app/integrations/generation_prompts.py`, `anthropic_client.py`, `gemini.py`: `build_document_prompt`, `parse_document_draft`, `generate_document`.
- `backend/app/services/generation.py`: document drafting and rendering inside `run_format_generation`.
- `backend/app/routers/campaigns.py`: document state in `build_post_format_state`, format switch handling, `POST .../document/regenerate`.
- `backend/app/db/repositories/jobs.py`: 15 minute stale window; `media_items.py`: documents excluded from the image pool; `campaign_media.py`: a document is not deletable from the pool.
- `backend/app/integrations/supabase_storage.py`: `upload_public_bytes`, `delete_prefix`, PDF content type.
- `backend/app/routers/clients.py`, `repositories/clients.py`, `workers/cleanup.py`: PDF cleanup with the Campaign.
- `frontend/components/campaigns/DocumentRenderPanel.tsx` (new), `SocialPostEditors.tsx`, `FormatDraftingIndicator.tsx`, `FormatSelector.tsx`, `hooks/useCampaignPostFormats.ts`, `lib/api.ts`, `lib/types.ts`.

## Tasks & Acceptance

- [x] Limits verified on learn.microsoft.com and stored as constants; renderer enforces bytes and pages.
- [x] Content schema registered and validated; drafting with provider parity; prompts free of dash forms.
- [x] Renderer with bundled font, no overflow, glyph fallback, deterministic output.
- [x] Durable job path; failures recorded plainly; stale jobs never look stuck.
- [x] Storage, media model reference, superseded and switched-away PDFs removed, cleanup with the Campaign.
- [x] Selectable, not publishable.
- [x] Approval Gate minimal state with retry and regenerate.
- [x] Tests: real PDF render from fixture content (valid PDF, page count, size limit), plus service, job, route, and component tests.

## Spec Change Log

- None.

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 14 (high 2, medium 6, low 6)
- defer: 6 (medium 1, low 5)
- reject: 9
- addressed_findings:
  - `[high]` `[patch]` `_FALLBACKS` keys were mojibake (a shell rewrite double-encoded them); rewritten as ASCII escapes, test added.
  - `[high]` `[patch]` re-rendering identical slides reuses the object path, so dropping the superseded row deleted the live PDF; `drop_document_items` now keeps the new path and a discarded render never deletes the path the leg still uses.
  - `[medium]` `[patch]` switching document to a media format seeded slides from the old PDF ref; the document reset now runs before the seed, test added.
  - `[medium]` `[patch]` switching out of Document orphaned the PDF row and object; they are dropped on the switch.
  - `[medium]` `[patch]` an upload followed by a database error orphaned the object; it is deleted and the error re-raised.
  - `[medium]` `[patch]` regenerate wrote without a row lock; it now re-reads the leg `FOR UPDATE`.
  - `[medium]` `[patch]` `delete_prefix` aborted on one failed delete, looped on undeletable entries, and raised for a missing bucket; now per-file best effort, folder entries skipped, repeat listings stop, missing bucket deletes nothing; test added.
  - `[medium]` `[patch]` missing route tests for regenerate (422, 409, redraft enqueue) and the switch-out path; added.
  - `[low]` `[patch]` stale warning shown twice in the panel; filtered.
  - `[low]` `[patch]` 409 copy said "before approval" while approved campaigns are allowed; reworded.
  - `[low]` `[patch]` hard-coded prompt bounds; now `DOCUMENT_DRAFT_MIN_SLIDES` and `DOCUMENT_POST_TEXT_TARGET_CHARS`.
  - `[low]` `[patch]` faux bold leaked graphics state; text drawing is wrapped in `q`/`Q`. Docstrings corrected (body colour, job scope, normalizer).
  - `[low]` `[patch]` a slide body returned as a list was dropped; list lines are joined.
  - `[low]` `[patch]` panel `document` shadowed the DOM global (renamed); drafting indicator test now asserts the indicator.

## Design Notes

- Library: pydyf 0.13.0 (BSD-3-Clause) writes the PDF; fontTools 4.69.1 (MIT) reads metrics and subsets. Both pure Python, no Pillow (reportlab and fpdf2 both require Pillow, so they were ruled out). Commercial SaaS use is fine under both licences.
- Font: Geist Regular 1.800 (SIL OFL 1.1, Copyright 2024 The Geist Project Authors), copied from the copy Next.js already ships, so nothing was downloaded. One weight; headings use fill-and-stroke faux bold. The subset is embedded as a CIDFontType2 with Identity-H and a ToUnicode map, so text is selectable and searchable.
- Template: 540 x 675 pt (4:5), paper background, white card with 1.5pt ink border and 4pt hard offset ink shadow, square corners, ink heading and body, graphite page label "01 / 06", short highlighter bar under each heading. Cover page holds the document title; `text` (the post commentary) is not drawn.
- Bounds: 1 to 10 slides (validation), 20 rendered pages (renderer), 60 seconds (render), LinkedIn 100,000,000 bytes and 300 pages (constants, enforced).

## Verification

- `backend/.venv/Scripts/python -m pytest tests/services/test_linkedin_document_render.py` (34 passed).
- Full backend suite: 59 failed (identical to the HEAD 097bc8f baseline set), all others pass.
- Frontend: `npx vitest run` same 23 baseline failures (TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus); new `DocumentRenderPanel.test.tsx` passes; `npm run build` passes.

## Auto Run Result

Status: done

- Summary: LinkedIn Document is selectable; selecting it drafts slides in the Client voice and renders a Paper Style PDF in the durable format_generation job, stored in Supabase and referenced through `media_items` + `media_refs`; the Approval Gate shows a minimal state with the PDF link, retry, and regenerate. Publishing is Story 28.10.
- Review: 14 patches applied, 6 deferred (frontmatter and deferred-work.md), 9 rejected.
- Follow-up review recommended: true (2 high patches; score 3 x 6 + 6 = 24).
- Residual risks: no live LinkedIn upload yet (28.10); the render thread is not killable; the FK gap on campaign deletion predates this story.
