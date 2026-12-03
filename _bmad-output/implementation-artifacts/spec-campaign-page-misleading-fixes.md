---
title: 'Campaign page: format choices and image buttons that tell the truth'
type: 'bugfix'
created: '2026-12-03'
status: 'done'
baseline_commit: 'b94230c57229b97d1f3278d8bedb0f3fea310617'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** UX review section 1, misleading items 11, 15, 16, 19 and 23 (`_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md`). Investigation on 2026-12-03 found 23 already fixed (Publish now stays on the Campaign and shows per-platform progress) and 11 fixed except a brief flash. Still present: arrow keys on the format radios save every format they pass (and can start drafting jobs); format choices stay clickable while a post is publishing, then the server refuses with 409; "Replace image" (an upload) is disabled when AI regenerations run out; the blog article editor says "Replace" when there is no featured image.

**Approach:** Make arrows move focus only, with Enter, Space or click choosing; disable the format choice while the platform's post is publishing and say why; keep upload available at the regeneration limit; label the empty-image button "Upload image"; hide the Instagram Feed image notice until the format is known.

## Boundaries & Constraints

**Always:** Keep the WCAG radiogroup roving tabindex (one tab stop, arrows wrap). `aria-checked` follows the saved value, not focus. Keep the existing 409 error toast for in-flight cases the client cannot see. No em-dash or double-dash in UI copy. Icons from lucide-react only, no emoji.

**Ask First:** Any backend change. Any change to how publish progress or the post-formats polling works.

**Never:** Touch Story B items (12, 13, 14, 17, 18, 20, 21, 22). Change regeneration limits or the Regenerate button's own disabled state. Rework item 23.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Arrow through formats | Focus on X "Single", press ArrowRight twice | Focus moves two radios on; no `onSelect`, no PATCH, saved format unchanged | N/A |
| Choose by key | Focus on a radio, press Enter or Space | `onSelect(format)` once | Existing toast on failure |
| Leg publishing | Leg `publish_activity.in_flight === true` | Radios disabled; hint "Format can't change while this post is publishing." | N/A |
| Server sees in-flight the client does not | Click a format, server returns 409 | Existing error toast | Unchanged |
| Regen limit reached | Image present, `imageRegenCount` 3 | "Replace image" enabled; Regenerate disabled as today | N/A |
| Blog with no featured image | `featured_image_url` empty | Button reads "Upload image" | N/A |
| Formats still loading | Instagram leg state undefined, no image | No Feed image notice | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/campaigns/FormatSelector.tsx` -- `moveTo` (:64-70) calls `onSelect` on every arrow ("selection follows focus"); `tabIndex` uses `activeIndex` from `value` (:59-60); `locked` hint at :137. Add a focus index state and a `publishing` prop with its own hint.
- `frontend/components/campaigns/SocialPostEditors.tsx` -- five FormatSelector calls pass `disabled={setPostFormatMutation.isPending}`: X :503-510, LinkedIn :632-639, Instagram :757-764, Facebook :840-848, Threads :919-927; leg states from `formatStateFor` (:256-295). Instagram Feed notice at :793. `handleSelectFormat` :223-250 (keep).
- `frontend/lib/types.ts:339-351` -- `publish_activity?: { phase, in_flight }` on the leg. `lib/videoPublish.ts:8` shows the `in_flight === true` check.
- `frontend/components/campaigns/ImagePanel.tsx:250-262` -- "Replace image" `disabled` includes `isAtLimit` (:53, regen count >= 3); upload path `handleReplaceImage` :88-104 never uses the regen count.
- `frontend/app/(app)/blog/[id]/article-editor.tsx:445-458` -- featured image button always "Replace"; empty state at :407-418.
- `backend/app/routers/leg_guard.py:20-27` -- read only: the 409 `MEDIA_PUBLISH_IN_PROGRESS` refusal.
- Tests: `frontend/__tests__/components/FormatSelector.test.tsx` (:113-160 assert arrows call `onSelect`, rewrite), `__tests__/components/SocialPostEditors.test.tsx`, `__tests__/components/campaigns/ImagePanel.test.tsx` (:31 only count 0). `__tests__/components/VideoPublishStatus.test.tsx` has `publish_activity` fixtures.

## Tasks & Acceptance

**Execution:**
- [x] `frontend/components/campaigns/FormatSelector.tsx` -- add `focusIndex` state (reset to `activeIndex` when `value` changes) driving `tabIndex`; `moveTo` focuses and sets `focusIndex` only; add optional `publishing` prop that disables the radios and shows the hint styled like the locked hint -- items 15, 16
- [x] `frontend/components/campaigns/SocialPostEditors.tsx` -- pass `publishing={leg?.publish_activity?.in_flight === true}` at all five call sites; add `instagramFormatState &&` to the Feed notice condition -- items 16, 11
- [x] `frontend/components/campaigns/ImagePanel.tsx` -- drop `isAtLimit` from the "Replace image" `disabled` -- item 19
- [x] `frontend/app/(app)/blog/[id]/article-editor.tsx` -- label "Upload image" when `featured_image_url` is empty -- item 19
- [x] Tests -- rewrite the FormatSelector arrow tests (focus moves, no `onSelect`; Enter and Space select); add a `publishing` test; add a SocialPostEditors in-flight case; add an ImagePanel count 3 case

**Acceptance Criteria:**
- Given a keyboard user on any format group, when they arrow across formats, then no format is saved and no drafting job starts until they press Enter or Space.
- Given the format group after a save, when the saved value changes, then the tab stop sits on the saved format.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components/FormatSelector.test.tsx __tests__/components/SocialPostEditors.test.tsx __tests__/components/campaigns/ImagePanel.test.tsx __tests__/app/campaigns` -- expected: all pass
- `cd frontend && npx tsc --noEmit` -- expected: no new errors
- `cd frontend && npx eslint components/campaigns/FormatSelector.tsx components/campaigns/SocialPostEditors.tsx components/campaigns/ImagePanel.tsx "app/(app)/blog/[id]/article-editor.tsx"` -- expected: no new errors

**Manual checks:**
- On a Campaign page, Tab to a format group, arrow across it, and confirm the network panel shows no PATCH to `post-formats` until Enter.

## Suggested Review Order

**Arrow keys move focus; Enter, Space or click chooses (item 15)**

- Entry point: arrows set the focused format and focus it, never `onSelect`.
  [`FormatSelector.tsx:92`](../../frontend/components/campaigns/FormatSelector.tsx#L92)

- Tab stop tracked by format, reset when the saved value changes.
  [`FormatSelector.tsx:70`](../../frontend/components/campaigns/FormatSelector.tsx#L70)

- Leaving the group returns the tab stop to the saved format.
  [`FormatSelector.tsx:109`](../../frontend/components/campaigns/FormatSelector.tsx#L109)

- Mouse or programmatic focus takes the tab stop.
  [`FormatSelector.tsx:134`](../../frontend/components/campaigns/FormatSelector.tsx#L134)

**Locked while publishing, and said why (item 16)**

- Hidden keyboard instruction plus the active hint describe the radiogroup.
  [`FormatSelector.tsx:87`](../../frontend/components/campaigns/FormatSelector.tsx#L87)

- Publishing hint shown only when not locked.
  [`FormatSelector.tsx:181`](../../frontend/components/campaigns/FormatSelector.tsx#L181)

- Each leg passes its own `publish_activity.in_flight` (same at all five call sites).
  [`SocialPostEditors.tsx:509`](../../frontend/components/campaigns/SocialPostEditors.tsx#L509)

**Image buttons and the Instagram notice (items 19, 11)**

- Upload no longer blocked by the AI regeneration limit.
  [`ImagePanel.tsx:253`](../../frontend/components/campaigns/ImagePanel.tsx#L253)

- Empty featured image reads "Upload image", not "Replace".
  [`article-editor.tsx:461`](../../frontend/app/(app)/blog/[id]/article-editor.tsx#L461)

- Feed notice waits only for loading, so it still shows if formats fail.
  [`SocialPostEditors.tsx:796`](../../frontend/components/campaigns/SocialPostEditors.tsx#L796)

**Tests**

- Arrow, Enter and Space, blur, list change and description tests.
  [`FormatSelector.test.tsx:113`](../../frontend/__tests__/components/FormatSelector.test.tsx#L113)

- Publishing leg disabled with hint; other legs choosable.
  [`SocialPostEditors.test.tsx:787`](../../frontend/__tests__/components/SocialPostEditors.test.tsx#L787)

- Item 11 check now waits for loaded formats.
  [`SocialPostEditors.test.tsx:326`](../../frontend/__tests__/components/SocialPostEditors.test.tsx#L326)

- Replace image enabled at the regeneration limit.
  [`ImagePanel.test.tsx:79`](../../frontend/__tests__/components/campaigns/ImagePanel.test.tsx#L79)

- Upload image vs Replace label.
  [`ArticleEditor.test.tsx:1`](../../frontend/__tests__/app/blog/ArticleEditor.test.tsx#L1)
