---
title: 'Trial Reels and video covers (screens)'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-8a-trial-reels-covers-backend.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Customers cannot choose a cover for a video or post a Trial Reel.

**Approach:** The post card of a video gets a "Cover" control: pick a frame of the video, or use your own image. An Instagram Reel also gets a "Trial Reel" switch.

## Boundaries & Constraints

**Always:** Load the `bmad-agent-ux-designer` (Sally) and `frontend-design:frontend-design` skills before writing any UI; the existing kit is the design of record. The frame is saved as a JPEG through the existing image upload. One cover per post, with "Use this cover for all video posts in this Campaign". Works by keyboard and on a phone. Icons from lucide-react.

**Ask First:** nothing.

**Never:** Do not use the clip engine for this. Do not show a cover control for Facebook, Threads or Stories. "Use this cover for all video posts" says which platforms take it. No em-dashes, double dashes or emojis in copy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Pick a frame | Slider moved | The frame shows as the cover in the post's shape; Save uploads it | Upload fails: message, choice kept |
| Own image | PNG, WEBP or JPG | Made a JPEG in the browser, at most 5 MB | Unreadable file: plain message |
| Browser cannot play the video | Codec not supported | Only "Use your own image" is offered, with the reason | N/A |
| Remove cover | Cover set | Back to the platform's own choice | N/A |
| Trial Reel on | Instagram Reel | "Shown to people who do not follow you."; two choices; the Feed checkbox is hidden | N/A |
| Posted trial | Published | Label "Trial Reel" and the line for its choice | N/A |
| Posted without cover | Reported by the API | "Posted without your cover." | N/A |
| Locked post | Published or being posted | Cover and trial shown, not editable | N/A |

</frozen-after-approval>

## Code Map

- `frontend/components/campaigns/DestinationCardMedia.tsx` -- `save` 135, `feedChoice` 192, checkbox 341-352
- `frontend/components/campaigns/VideoFormatPreview.tsx:154-160`, `VideoPreviewPlayer.tsx` (native video, no `crossOrigin`, no `poster`; detects codecs it cannot play)
- `frontend/lib/types.ts:128-132`, `lib/api.ts:306`, `hooks/useCampaignMedia.ts:57-75`, `lib/mcpTools.json`
- Stored videos answer `Access-Control-Allow-Origin: *` (checked 2026-12-28), so a canvas can read frames with `crossOrigin="anonymous"`
- Tests: `frontend/__tests__/components/{DestinationCardMedia,VideoFormatPreview,SocialPostEditors}.test.tsx`, `__tests__/lib/campaignMediaApi.test.ts`

## Tasks & Acceptance

**Execution:**
- [ ] a cover picker component -- video, slider, canvas, `toBlob("image/jpeg", 0.9)`, own image
- [ ] `DestinationCardMedia.tsx`, `VideoFormatPreview.tsx` -- cover and Trial Reel controls and labels; the cover is the video's `poster`
- [ ] types, API client, hook -- the three fields; send only what changed
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given a Reel, when I move the slider and save, then the preview shows that frame and the post keeps it after a reload.

## Design Notes

Trial choices: "I share it with everyone myself, in Instagram" (`manual`) and "Instagram shares it if it does well" (`auto`). After posting: "To share it with everyone, open it in the Instagram app." and "Instagram decides from its views in the first 72 hours."

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass
