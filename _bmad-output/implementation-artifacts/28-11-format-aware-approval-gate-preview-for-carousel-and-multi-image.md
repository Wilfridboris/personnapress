---
title: 'Story 28.11: Format-aware Approval Gate preview for carousel and multi-image'
type: 'feature'
created: '2026-11-30'
status: 'done'
review_loop_iteration: 0
followup_review_recommended: true
baseline_revision: '6a8af81dbc34f748d7de385a343bb4b2de011288'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-28-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-11-format-aware-approval-gate-preview-for-thread-and-poll.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-22-3-approval-gate-mobile-layout.md'
  - '{project-root}/AGENTS.md'
warnings: []
deferred:
  - summary: >-
      DocumentRenderPanel still filters the hard-coded sentence "The PDF is still being created." out of the validation list.
    evidence: |-
      Same two-source pattern this story removed for the stale sentence; the rendering message is built in backend/app/routers/campaigns.py _document_messages. Pre-existing from 28.9 and outside the stale single-sourcing asked for here.
    location: >-
      frontend/components/campaigns/DocumentRenderPanel.tsx otherMessages
    severity: low
  - summary: >-
      Poll duration labels are still kept in FormatDraftPreview instead of being read from the payload.
    evidence: |-
      Deferred since 28.8. Reading them needs a new per-leg state field and a FormatDraftPreview prop; the caller allowed leaving it deferred when not a small change.
    location: >-
      frontend/components/campaigns/FormatDraftPreview.tsx POLL_DURATION_LABELS
    severity: low
  - summary: >-
      No page-level test renders the previews through ApprovalGateClient with its mobile tab strip.
    evidence: |-
      Component tests cover each preview and the SocialPostEditors mounting; the 375px and desktop checks ran in a real browser on a temporary harness page, not on the authenticated gate with live data.
    location: >-
      frontend/__tests__/app/campaigns/ApprovalGateClient.test.tsx
    severity: low
---

<intent-contract>

## Intent

**Problem:** At the Approval Gate a reviewer of an Instagram Carousel, X or LinkedIn Multi-image, Instagram or Facebook image Story, or LinkedIn Document sees the Media Items manager's edit list (or a PDF link only) rather than what each platform will publish, and once the campaign leaves editable pending the manager collapses into a plain read-only list. Publish readiness per leg is scattered.

**Approach:** Add a read-only, format-aware preview for every Epic 28 media format inside the existing `SocialPostEditors` platform sections, plus a slide-by-slide Document preview inside `DocumentRenderPanel`, each with a plain-language publish readiness verdict from `GET /campaigns/{id}/post-formats`. Read-only (or a locked leg) shows the preview alone with every check listed; editable shows the preview above the Media Items manager with a summary verdict. Backend: one payload field, `document.stale_message`, so the stale sentence has one source.

## Boundaries & Constraints

**Always:** data from TanStack Query only (`useCampaignPostFormats`, `useCampaignMediaItems`); slides in `media_refs` order; Instagram per-image text labelled "Image description (alt text)"; X per-image text never shown as if sent; LinkedIn per-image text labelled alt text; Stories one 9:16 frame with the plain no-caption note (`media_limits.text_note`); Document slides as HTML in the PDF's visual language, keeping "Open the PDF", `data-document-published`, the failure alert, stale and replaced-character notes; keyboard operable viewers (buttons with names, arrow keys, Home and End, position via `aria-live="polite"`, no auto-advance, no slide animation); 44px targets; no horizontal scroll at 375px; Paper Style; lucide-react icons only; no em-dash, double-dash, emoji, or exclamation marker in copy; `data-social-section` and Epic 22 mobile classes unchanged; plain `<img>` like `MediaItemsManager` (pool URLs live on any storage host, and media keeps its own aspect ratio).

**Block If:** none expected.

**Never:** enable edits or poll a job in read-only; rasterise the PDF; migrations; change publish, validation, or dispatch logic; edit `FormatDraftPreview` thread or poll behaviour.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| IG Carousel | carousel leg, refs [c,a,b], slide texts | Slides in ref order, "Image N of 3" live, Prev/Next and arrow keys, "Image description (alt text)", caption | Missing pool item shows "Image unavailable" |
| X Multi-image | multi_image on x | X grid in order, numbered, hint from `slide_caption_hint`, per-image text not shown | n/a |
| LinkedIn Multi-image | multi_image on linkedin | Ordered images with "Alt text" per image | Empty alt reads "No alt text." |
| Story | story on instagram or facebook_page | One 9:16 frame and the `text_note` | Empty selection reads "No images are selected for this post yet." |
| Document | document leg with content | Cover plus slides, "Page N of M", Open the PDF kept | Stale shows `stale_message` once, never duplicated from validation |
| Read-only or locked | readOnly or leg locked | Preview alone, full checks, no manager | n/a |
| Editable | pending, unlocked | Preview with summary verdict above the manager | n/a |
| Readiness | publish_ready, validation, status | "Ready to publish", "Needs attention" with messages, "Published on X.", or "not available yet" | n/a |

</intent-contract>

## Code Map

- `frontend/components/campaigns/SlideViewer.tsx` -- NEW shared one-at-a-time viewer (carousel region, slide group, aria-disabled ends so focus stays, polite position).
- `frontend/components/campaigns/MediaFormatPreview.tsx` -- NEW per-format preview for carousel, multi_image (X grid, LinkedIn list), story.
- `frontend/components/campaigns/PublishReadiness.tsx` -- NEW readiness verdict (`full` lists messages, `summary` points to the list below).
- `frontend/components/campaigns/DocumentSlidePreview.tsx` -- NEW Document slides as HTML (paper page, `01 / 0N` label, white card, ink border, 4px shadow, highlighter bar).
- `frontend/components/campaigns/SocialPostEditors.tsx` -- `MediaPostSection` wraps preview and (editable, unlocked) `MediaItemsManager` for X, LinkedIn, Instagram, Facebook media legs.
- `frontend/components/campaigns/DocumentRenderPanel.tsx` -- mounts `DocumentSlidePreview` and a summary `PublishReadiness`; stale sentence from `document.stale_message`.
- `backend/app/schemas/campaign.py` `DocumentRenderInfo.stale_message`; `backend/app/routers/campaigns.py` `document_render_info` sets it to `DOCUMENT_PDF_STALE_MESSAGE` when stale.
- `frontend/lib/types.ts` -- `DocumentRenderInfo.stale_message`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/schemas/campaign.py`, `backend/app/routers/campaigns.py` -- add and fill `stale_message` -- single-source the stale sentence.
- [x] `frontend/components/campaigns/{SlideViewer,MediaFormatPreview,PublishReadiness,DocumentSlidePreview}.tsx` -- new preview components.
- [x] `frontend/components/campaigns/SocialPostEditors.tsx`, `DocumentRenderPanel.tsx` -- mount them.
- [x] Tests: `__tests__/components/MediaFormatPreview.test.tsx` (new), `DocumentRenderPanel.test.tsx`, `SocialPostEditors.test.tsx`, `backend/tests/services/test_linkedin_document_render.py`.

**Acceptance Criteria:**
- Given a carousel or multi-image leg, when the Approval Gate renders in any state, then the ordered images show as the platform will publish them, with per-image text labelled for that platform, within the existing layout at `lg` and single column below.
- Given a LinkedIn Document leg, when the gate renders, then the slides preview in the same area as the PDF state, and the stale sentence comes from the API.
- Given the preview, then data is fetched client-side with TanStack Query and no copy contains em-dashes, double-dashes, or emoji.

## Spec Change Log

## Review Triage Log

### 2026-11-30 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 15 (high 0, medium 8, low 7)
- defer: 3 (high 0, medium 0, low 3)
- reject: 7 (high 0, medium 0, low 7)
- addressed_findings:
  - `[medium]` `[patch]` PublishReadiness said "Ready to publish" on a failed leg; it now names a failed last attempt and says the post can be published again (the Document panel keeps its own alert, `showFailure={false}`).
  - `[medium]` `[patch]` Summary verdict duplicated the manager's "not available yet" notice and the Story text note; summary mode now leaves both to the manager, and says "listed below" only when messages exist.
  - `[medium]` `[patch]` Arrow keys needed a focused nav button; the viewer is now focusable (`tabIndex=0`, focus ring) with the key hint linked by `aria-describedby`.
  - `[medium]` `[patch]` Viewer index survived a new selection or redraft; keyed on refs or slide titles so it restarts at the first slide.
  - `[medium]` `[patch]` X grid had no explicit rows for 2 and 4 images and showed more than X allows; rows set, preview capped at `media_limits.max_items` with a plain over-limit note.
  - `[medium]` `[patch]` Document preview showed newer slides than a stale PDF with no marker; a note now says the PDF was made from an earlier version.
  - `[medium]` `[patch]` "Page N of M" counted PDF-like pages; the viewer position counts preview pages and the card label reads Cover or Slide N.
  - `[medium]` `[patch]` Test gaps: stale and failed Document paths with publish_ready true, selection shrink, X 2 and 4 grids and cap, failed leg, pool error, summary mode, published `stale_message` None (backend).
  - `[low]` `[patch]` Index-qualified keys for media refs and validation messages.
  - `[low]` `[patch]` A failed pool query now reads "Images could not load", not "Image unavailable".
  - `[low]` `[patch]` Empty per-image text says nothing is sent to Instagram or LinkedIn with that image.
  - `[low]` `[patch]` Removed the dead `readOnly` prop passed to the editable manager.
  - `[low]` `[patch]` A Story with more than one selected image says only one is published.
  - `[low]` `[patch]` An invalid verdict with no messages no longer shows a heading over an empty list.
  - `[low]` `[patch]` Read-only Document test narrowed to action buttons (the viewer adds Previous and Next).

## Design Notes

Read-only or locked legs show the preview alone: the read-only Media Items list it replaces repeated the same images and checks, and the preview now carries the full check list. Images use plain `<img>`, as the Media Items manager does: pool URLs live on storage hosts and media keeps its own aspect ratio, which `next/image` would need explicit sizes for. `stale_message` is filled only while `stale` is true; when an older payload lacks it, the sentence still reaches the user through the validation list, which is no longer filtered by wording.

Planning and implementation ran inline (caller instruction: builders are time-boxed; sub-agents only for review), so this spec was written alongside the code rather than before it.

Poll duration labels: still kept in `FormatDraftPreview` (deferred from 28.8). Reading them from the payload needs a new per-leg field on the state and a `FormatDraftPreview` prop; left deferred to keep this story to the media previews.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/MediaFormatPreview.test.tsx __tests__/components/DocumentRenderPanel.test.tsx __tests__/components/SocialPostEditors.test.tsx` -- expected: pass.
- `cd backend && .venv/Scripts/python -m pytest tests/services/test_linkedin_document_render.py tests/services/test_linkedin_document_publish.py -q` -- expected: pass.
- `cd frontend && npm run build` -- expected: success.

## Auto Run Result

**Summary.** Format-aware, read-only-capable Approval Gate previews for every Epic 28 media format, plus a slide-by-slide LinkedIn Document preview and a plain publish readiness verdict per leg. Backend adds one payload field (`document.stale_message`); no migration.

**Files changed.**
- `frontend/components/campaigns/SlideViewer.tsx` (new): one slide at a time, named Previous and Next buttons (aria-disabled at the ends), arrow keys and Home and End, polite position, no auto-advance or animation.
- `frontend/components/campaigns/MediaFormatPreview.tsx` (new): Instagram Carousel slides, X grid, LinkedIn ordered images with alt text, 9:16 Story frame.
- `frontend/components/campaigns/PublishReadiness.tsx` (new): published, failed, not available, ready, or needs attention.
- `frontend/components/campaigns/DocumentSlidePreview.tsx` (new): HTML slides in the PDF visual language.
- `frontend/components/campaigns/SocialPostEditors.tsx`: `MediaPostSection` mounts the preview (and the manager while editable and unlocked) for X, LinkedIn, Instagram, Facebook media legs.
- `frontend/components/campaigns/DocumentRenderPanel.tsx`: slide preview, readiness summary, stale sentence from the payload.
- `frontend/lib/types.ts`, `backend/app/schemas/campaign.py`, `backend/app/routers/campaigns.py`: `stale_message`.
- Tests: `MediaFormatPreview.test.tsx` (new, 12), `DocumentRenderPanel.test.tsx`, `SocialPostEditors.test.tsx`, two backend document test files.

**Review.** 15 patches applied (8 medium, 7 low), 3 deferred (low), 7 rejected (hard-coded shadow hex used across the codebase, blank Document title impossible by schema, locked legs losing the read-only manager by design, X and Story alt text sources consistent with the publishers, frontend-first deploy fallback already covered by the validation list, backend constant em-dash check, page-level layout tests covered by the deferred item). Follow-up review recommended: true (score 3 x 8 + 7 = 31).

**Verification.**
- Frontend touched tests: 112 passed (MediaFormatPreview, DocumentRenderPanel, SocialPostEditors, MediaItemsManager). Full suite: 23 failed, 558 passed; the 23 are the baseline files (TrialBanner, TrialNudgeToast, AnalyticsDashboard, PlatformConnectionCard, useJobStatus).
- Backend: document render and publish tests 65 passed; post-format, media, Story, poll, multi-image service tests 328 passed; full suite 59 failed, 2177 passed (baseline 59).
- `npm run build`: success. ESLint clean on new and changed component files (SocialPostEditors keeps its pre-existing set-state-in-effect errors).
- Browser: a temporary harness page (deleted) rendered every preview with seeded pool data on `next dev`. At 375px: no horizontal scroll (scrollWidth 375), nav buttons 44 by 44, Story frame 240 by 427 (9:16), keyboard focus on the Document viewer plus ArrowRight moved to Page 2 of 3. At 1280px the LinkedIn list shows two columns. The authenticated Approval Gate with live data was not exercised.

**Residual risks.** Live platform rendering can still differ from the preview (crop rules, PDF page splits). The X grid crops images like X does; other formats keep the image's own aspect ratio.
