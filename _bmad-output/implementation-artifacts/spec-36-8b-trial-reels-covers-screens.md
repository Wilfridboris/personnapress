---
title: 'Trial Reels and video covers (screens)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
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
| Own image | PNG, WEBP or JPG | Made a JPEG in the browser, at most 5 MB | Unreadable file: names the file, says that the cover has not changed |
| Browser cannot play the video | Codec not supported | Only "Use your own image" is offered, with the reason | N/A |
| Video cannot be reached | Offline, gone, or no answer in 15 seconds | Only "Use your own image", with the connection as the reason | A late answer still makes the frames ready |
| Long video | More than a minute | Larger steps: 0.5 s, 1 s from 5 minutes, 5 s from 30 minutes | N/A |
| Use for all video posts | Checkbox on | Names the posts it reaches and, only where it applies, another video, a replaced cover, no video yet, no cover on that platform | A post refuses: which are saved, which not, each reason on its own line, "Close" and "Try again" |
| Old tab | The post has another video by now | Nothing is saved: "This post has another video now. Choose its cover again." | Posts cannot be read: nothing is saved, with the reason |
| Video changed | Picker, Remove from post, Replace in Media, week plan | "The cover was removed because the video changed. Choose a new one if you want." | N/A |
| Format switch | Cover or trial set | Asks first and names what is removed, on the Campaign page and in the week plan | N/A |
| Remove cover | Cover set | Back to the platform's own choice; also offered when the videos did not load | N/A |
| Trial Reel on | Instagram Reel with a video | "Post as a Trial Reel" with who sees it, two choices, and who can use it; the Feed checkbox is hidden | Save fails: goes back, with the reason |
| Posted trial | Published | Label "Trial Reel" and the line for its choice, above the player | N/A |
| Posted without cover | Reported by the API | "Posted without your cover. X picked one instead." | N/A |
| Locked post | Published or being posted | Cover and trial shown, not editable | N/A |
| Cover image in Media | Used as a cover | Counted apart from use as a post image; its working name is never public alt text | Part of a published post: Remove is off, with the reason |

</frozen-after-approval>

## Code Map

- `frontend/components/campaigns/DestinationCardMedia.tsx` -- `save` 135, `feedChoice` 192, checkbox 341-352
- `frontend/components/campaigns/VideoFormatPreview.tsx:154-160`, `VideoPreviewPlayer.tsx` (native video, no `crossOrigin`, no `poster`; detects codecs it cannot play)
- `frontend/lib/types.ts:128-132`, `lib/api.ts:306`, `hooks/useCampaignMedia.ts:57-75`, `lib/mcpTools.json`
- Stored videos answer `Access-Control-Allow-Origin: *` (checked 2026-12-28), so a canvas can read frames with `crossOrigin="anonymous"`
- Tests: `frontend/__tests__/components/{DestinationCardMedia,VideoFormatPreview,SocialPostEditors}.test.tsx`, `__tests__/lib/campaignMediaApi.test.ts`

## Tasks & Acceptance

**Execution:**
- [x] a cover picker component -- video, slider, canvas, `toBlob("image/jpeg", 0.9)`, own image
- [x] `DestinationCardMedia.tsx`, `VideoFormatPreview.tsx` -- cover and Trial Reel controls and labels; the cover is the video's `poster`
- [x] types, API client, hook -- the three fields; send only what changed
- [x] tests -- every matrix row

**Acceptance Criteria:**
- Given a Reel, when I move the slider and save, then the preview shows that frame and the post keeps it after a reload.

## Design Notes

Trial choices: "I share it with everyone myself, in Instagram" (`manual`) and "Instagram shares it if it does well" (`auto`). After posting: "Shown to people who do not follow you until you share it with everyone in the Instagram app." and "Shown first to people who do not follow you. Instagram shares it with everyone if it does well in its first 72 hours."

As built (2026-12-28, after the review round):

- **Where:** `VideoCoverControl` (the row in the card), `VideoCoverDialog` (the picker), `TrialReelControl`, and `lib/videoCover.ts` (the JPEG, the rules for other posts, the words).
- **The cover file:** a frame and an own image are both drawn on a canvas and uploaded as a JPEG, at most 1920 on the longest side and at most 5 MB. Transparent parts become white.
- **Every save reads the posts first** (cover, Remove cover, trial, Feed choice), so an old tab never puts an earlier video back. If the other posts no longer match the line under the checkbox, the save stops and asks to read it again.
- **A failed save** keeps the dialog and the choice. An image already uploaded is not uploaded again, unless the server says the Campaign no longer has it.
- **Images the dialog uploaded** and no post uses are removed after a save and on Cancel. An image that was there before is never removed.
- **"Use this cover for all video posts in this Campaign"** sends the moment only to posts with the same video; the others get the image alone. Saved on several posts: a success toast names them, and the review notice says "the covers of 3 posts".
- **The saved cover** shows in the dialog as the image it is, until the slider moves. A frame and an own image are both kept while switching between them.
- **Phones:** the first frame is asked for at 0.001 s; if there is no picture at Save, the video plays and stops inside the tap; after a seek the picture waits for the painted frame (at most 0.3 s). One canvas, emptied after use.
- **Error code 4** means "not supported" or "not there", so the address is asked for one byte before the words are chosen. The preview player does the same.
- **Cover images in Media** are named ("Frame at 0:04.2 of clip.mp4", "Cover for clip.mp4") and show "Used in: Instagram Reel cover". They never become a post image or the featured image on their own. Made the featured image, such a name or a file name is sent as an empty alt text and the customer is asked for one. A cover from an earlier visit that was replaced stays in Media as "Not used yet".
- **Remove and Replace in Media** know covers: Remove says that the platform will pick the cover instead; Replace makes a JPEG for the cover only, and a post image keeps its own file. Only posts that take a cover, are not published and did not leave it out count.
- **Trial Reel** is the kit's checkbox (the kit has no switch) and starts with `manual`, where nothing happens without the customer. The Feed question and the Feed sentence hide while it is on.
- **Before posting** a locked preview says "You share it with everyone yourself, in Instagram." or "Instagram shares it with everyone if it does well."; the two lines above show only once the post is published. The ready line says "Trial Reel".
- **"Posted without your cover."** also takes the cover off the preview, since the post does not have it.
- **Review:** saving a cover or a trial tells the page like every other media save. The media picker did not do that; it does now, because another video clears the cover.
- **Plan My Week** shows the cover and the trial of a post, and has no control for them.
- **Card header on a phone:** the status goes under the name, so a scheduled time never pushes it away.
- **Not tested on a real iPhone:** the Safari points are covered by tests and by Chromium only.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass

## Suggested Review Order

**Screens**

- Choose a frame or an image
  [`VideoCoverDialog.tsx:41`](../../frontend/components/campaigns/VideoCoverDialog.tsx#L41)

- Trial Reel
  [`TrialReelControl.tsx:9`](../../frontend/components/campaigns/TrialReelControl.tsx#L9)

- Limits and words
  [`videoCover.ts:12`](../../frontend/lib/videoCover.ts#L12)

**Tests**

- Both
  [`VideoCoverAndTrial.test.tsx:1`](../../frontend/__tests__/components/VideoCoverAndTrial.test.tsx#L1)
