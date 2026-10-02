---
title: 'Story 27.11: Format-aware Approval Gate preview for thread and poll'
type: 'feature'
created: '2026-10-01'
status: 'done'
review_loop_iteration: 0
baseline_commit: 'a88014a285b4ff17df43fc70eeef85bcfa161522'
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** In the Approval Gate's read-only states (approved, published, partially_published, or re-viewed without editing) an X Thread or Poll campaign shows an empty feed textarea instead of its format preview. `SocialPostEditors` fetches Post Format state only when editable (`formatsEnabled = !readOnly`), so a reviewer cannot see the thread or poll as it will publish once the campaign leaves the editable pending state. For social-only campaigns a thread/poll X leg with an empty legacy `x_post` hides the X section entirely.

**Approach:** Decouple the format-aware preview from edit mode: fetch Post Format state regardless of read-only, render the existing `FormatDraftPreview` for a non-feed X leg in read-only too, and show the X section whenever a non-feed leg has content even if the legacy feed column is empty. Edit-only affordances (format selector, drafting indicator with job polling) stay gated behind editable mode. No backend change.

## Boundaries & Constraints

**Always:**
- Reuse the existing `FormatDraftPreview` (thread as ordered posts with per-post N/280; poll as question + 2 to 4 options + duration) and `useCampaignPostFormats` TanStack Query hook. Do not re-derive format rules or character limits in the gate.
- Preview renders inside the existing Approval Gate two-panel layout (two columns at `lg`, single column below); no layout framework change.
- Status and format conveyed by text and labelled icons, never color alone (WCAG 2.2 AA preserved).
- No em-dashes, double-dashes, emoji, or exclamation markers in any new or changed copy (Paper Style).
- Route any new or changed UI through the `/web-uiux-architect` skill (standing user instruction).

**Ask First:**
- Any backend change to `GET /campaigns/{id}/post-formats` or its response shape (the endpoint already returns `content`/`post_format`/`validation` for approved and published campaigns — confirm before changing).
- Surfacing `meta.publish_failure` or adding retry UX to the preview (that is a separate deferred backend concern, not this story).

**Never:**
- No editable thread/poll editors, no add/remove/reorder of thread posts or poll options, no inline poll-duration control. This story is preview-only.
- Do not change the feed textarea read-only or editable rendering, the `FormatSelector`, `FormatDraftingIndicator`, or any publish/validation/backend logic.
- Do not poll a `format_generation` job in read-only mode.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Read-only gate, X = Thread, content drafted | approved/published/partially_published; GET returns thread content | X section renders `FormatDraftPreview` ordered posts with per-post N/280; no selector, no feed textarea, no job polling | GET fails -> no preview, no crash |
| Read-only gate, X = Poll, content drafted | read-only campaign; GET returns poll content | X section shows question, 2 to 4 options, and duration label | GET fails -> no preview, no crash |
| Social-only, X = Thread/Poll, legacy `x_post` empty, read-only | non-feed X leg with content, `campaign.x_post` null | X section shown (visibility no longer keyed only on legacy `x_post`) and renders the preview | n/a |
| Read-only gate, X non-feed, content empty | drafted content missing | Neutral static note; no empty feed textarea, no job polling | n/a |
| Editable gate / feed campaign | isPending or isEditing true; or X format feed | Unchanged from today (selector + drafting + live preview; or feed textarea) | unchanged |

</frozen-after-approval>

## Code Map

- `frontend/components/campaigns/SocialPostEditors.tsx` -- THE change. `formatsEnabled = !readOnly` (L105) suppresses the format fetch in read-only; `xIsNonFeed ? (xIsDrafting ? <FormatDraftingIndicator> : xHasDraft ? <FormatDraftPreview> : <note>) : <feed textarea>` branch (L287-351); X-section visibility guard `showXSection !== false` (L267); `FormatSelector` already `!readOnly`-gated (L277).
- `frontend/components/campaigns/FormatDraftPreview.tsx` -- REUSE AS-IS. Read-only thread/poll render with per-post counts, poll question/options/duration label, and inline validation. Already Paper Style, text-not-color-alone.
- `frontend/hooks/useCampaignPostFormats.ts` -- REUSE. `useCampaignPostFormats(campaignId, enabled)` (L9) gated by `enabled`; `GET /campaigns/{id}/post-formats` returns `post_format`/`content`/`validation`/`locked`.
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- CONTEXT ONLY, no change expected. Renders `SocialPostEditors` in the `aside` (L223-240) with `readOnly={!isPending && !isEditing}` (L233), `showXSection` from `campaign.x_post` (L234); two-panel grid L153-157.
- `frontend/__tests__/components/SocialPostEditors.test.tsx` -- existing branch/component tests to extend for the read-only preview. (`lib/types.ts` and `lib/platformLimits.ts` are read-only references for the content types and `countChars`.)

## Tasks & Acceptance

**Execution:**
- [x] `frontend/components/campaigns/SocialPostEditors.tsx` -- fetch Post Format state in both modes (`formatsEnabled = true` or equivalent) so the preview renders in read-only; render `FormatDraftPreview` for a non-feed X leg with content in both editable and read-only states; keep `FormatSelector` and the job-polling `FormatDraftingIndicator` behind `!readOnly` (read-only must not poll a job); in read-only with a non-feed leg and no content, show the existing neutral note, never an empty feed textarea; show the X section when a non-feed X leg has content even if `showXSection` was false because legacy `x_post` is empty. (`/web-uiux-architect`)
- [x] `frontend/__tests__/components/SocialPostEditors.test.tsx` -- add the I/O matrix cases: read-only + thread leg renders `FormatDraftPreview` ordered posts with per-post counts and no selector/textarea/polling; read-only + poll renders question/options/duration; social-only read-only with empty `x_post` but a thread leg still shows the X section; editable mode is unchanged.

**Acceptance Criteria:**
- Given a Campaign with Thread selected for X that is past the editable state (approved, published, or partially_published), when the Approval Gate renders, then the thread is previewed as an ordered sequence of posts each showing its per-post character use, inside the existing two-panel layout, with no empty feed textarea.
- Given a Campaign with Poll selected for X in a read-only gate state, when the gate renders, then the poll preview shows the question, the 2 to 4 options, and the configured duration.
- Given any gate state, when the preview is shown, then its data comes from the client-side `useCampaignPostFormats` query, status and format are conveyed by text and labelled icons (not color alone), and no copy contains em-dashes, double-dashes, or emoji.
- Given the editable pending or Edit state, when the gate renders, then the format selector, drafting indicator, and live preview behave exactly as before this story.

## Design Notes

The rich preview (`FormatDraftPreview`) and fetch hook already exist from Stories 27.7/27.8, so this is mostly one toggle plus the read-only render path. Prefer making the format fetch unconditional and letting the existing non-feed branch render in read-only over building a new preview section in `ApprovalGateClient`. Keep the job-polling indicator out of read-only (a terminal campaign has no in-flight draft). The social-only visibility fix matters because a thread/poll X leg leaves `campaign.x_post` empty, so the current `!!campaign.x_post` heuristic hides the X section for exactly the campaigns this story previews.

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no new type errors across `SocialPostEditors` and the gate.
- `cd frontend && npx vitest run __tests__/components/SocialPostEditors.test.tsx __tests__/app/campaigns/ApprovalGateClient.test.tsx` -- expected: new read-only preview cases pass, existing cases still pass.
- `cd frontend && npx eslint components/campaigns/SocialPostEditors.tsx` -- expected: clean.

**Manual checks:**
- Open an approved (and separately a published) X Thread campaign in the Approval Gate: the thread shows as ordered posts with per-post counts, no empty X textarea, no format selector. Repeat with a Poll campaign and confirm question/options/duration. Confirm a social-only thread campaign with no legacy feed text still shows the X section.

## Suggested Review Order

**The preview-in-read-only toggle (entry point)**

- The one change that makes the format fetch unconditional, so the preview renders once a campaign leaves editable pending.
  [`SocialPostEditors.tsx:107`](../../frontend/components/campaigns/SocialPostEditors.tsx#L107)

- Keeps job polling editable-only: a terminal campaign never polls a format_generation job.
  [`SocialPostEditors.tsx:156`](../../frontend/components/campaigns/SocialPostEditors.tsx#L156)

**X-section visibility fix**

- Forces the X section visible when a non-feed leg has content, so a social-only thread/poll with empty legacy x_post is not hidden.
  [`SocialPostEditors.tsx:198`](../../frontend/components/campaigns/SocialPostEditors.tsx#L198)

- The section guard now reads the effective flag.
  [`SocialPostEditors.tsx:277`](../../frontend/components/campaigns/SocialPostEditors.tsx#L277)

**Tests**

- Six Story 27.11 cases covering the I/O matrix: read-only thread/poll preview, no polling, social-only visibility, feed-hidden, editable unchanged.
  [`SocialPostEditors.test.tsx:419`](../../frontend/__tests__/components/SocialPostEditors.test.tsx#L419)
