---
title: 'YouTube on the post card, in lists, clips and for AI agents'
type: 'feature'
created: '2026-12-30'
status: 'done'
baseline_commit: 'cf5eb7c82d4c8c3b517241fc583f8c31725bd220'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-youtube-shorts-2026-12-30.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The server can publish a YouTube Short (32-5), but a person cannot see, write or check one in the app, a clip does not offer it properly, and an AI agent cannot make one.

**Approach:** Build the screens of UX parts B and C (without C3) inside the existing destination cards and lists, and give the agent tools the same fields and rules. The server's rules stay the only truth: the screens show what it says.

## Boundaries & Constraints

**Always:**
- All text comes word for word from the UX file. No option of the children's question is selected before somebody answers it, on the channel or on the post.
- YouTube has no plain post: while its state is missing, the card shows the loading or error line, never a "Post text" field.
- What a person types is never lost or silently changed. A field with an error is not saved and says why; the last good value stays on the server.
- A Short that YouTube has, or may have, never gets a button that sends it again with one press. Only the existing "Post again anyway" does.
- Without the YouTube keys, or without a connected channel, every page looks and works as before, apart from the lines the UX file names.
- Agents follow the same rules as people: title required, the children's question asked of their person when the channel has no answer, a full token to publish.
- Existing kit components, icons through `PlatformIcon`, 44px touch targets, keyboard and screen reader support as in B7 and B8, at 375px without sideways scrolling.

**Ask First:** any new dependency; any change to how another platform's card looks or saves.

**Never:** the public pages of C3 (separate change on release day), YouTube numbers, a cover, YouTube in Plan My Week or onboarding, drawing YouTube's own interface around the preview.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Add YouTube | Campaign with a video, channel connected | Card with format line, media, title from the clip or Campaign, choices of B1 | Without a video: offered only when one can be added (C2) |
| Edit texts | Typing in title or description | Saved after 800 ms and at once on blur | B2 field errors; not saved |
| Long description | 4,500 to 5,000 bytes, accents and emoji included | "Almost at YouTube's limit." | Over 5,000 bytes: B2 error |
| Choose visibility, children, altered | One press | Saved at once, announced | Failed save: back to the saved value and the B1 sentence |
| Both edited quickly | Text typed while a choice is saving | Both are kept | A late answer never overwrites newer typing |
| Approved Campaign | Any of the five fields changed | Goes back to Needs review | N/A |
| Publishing | Upload, processing, done | B4 lines; phase changes announced, not each percent | N/A |
| Failed before YouTube had it | B5 first table | Reason and "Retry YouTube"; limit cases show no attempt count | N/A |
| Refused or removed by YouTube | Server blocks the retry | Reason, "Open YouTube Studio", no retry until the video changes | N/A |
| Result unknown | Existing unknown state | Existing alert with "Open {channel} on YouTube" | N/A |
| Published | Public, unlisted, private, still processing | B6 lines and "View live" | N/A |
| Clip or "Post my media" | Wide, long, several or no videos | Row disabled with the C2 reason; YouTube never ticked for the person in a clip | N/A |
| Agent | Sets a Short, reads it, publishes | Same fields, clauses and refusals as the page | Missing answer: "Say if this video is made for kids." |
| Agent moves a scheduled Campaign with a Short | YouTube is in the waiting run, or connected with a ready Short and the run names no platforms | YouTube can be named, kept or left out like the others | Never dropped without saying so |

</frozen-after-approval>

## Code Map

Paths under `frontend/` unless noted.

- `components/campaigns/SocialPostEditors.tsx` -- `FEED_FIELDS`, `FEED_FALLBACKS`, `shown`, saving, adding a platform; every platform has a feed text here
- `components/campaigns/DestinationCardBody.tsx` -- `!state || format === "feed"` falls back to the Campaign text
- `components/campaigns/PostTextFields.tsx` (`SHORT_TEXTAREA_CLASS`, `POST_TEXTAREA_CLASS`), `TrialReelControl.tsx`, `DestinationCardMedia.tsx`, `DestinationCardFormat.tsx`, `VideoFormatPreview.tsx`, `VideoPreviewPlayer.tsx`, `VideoPublishStatus.tsx`, `PostFailureAlert.tsx`
- `hooks/usePostFormatDrafts.ts`, `lib/postDrafts.ts` -- drafts and saves through the media PUT, which takes `title`, `caption` (description), `visibility`, `made_for_kids`, `altered_content`
- `lib/destinationCard.ts`, `calendarEntries.ts`, `contentList.ts`, `accountLink.ts`, `postMetrics.ts`, `platformLimits.ts`, `publishReadiness.ts`, `readyLine.ts` -- platform lists, names, limits; the last two already know `short`
- `app/(app)/campaigns/[id]/ApprovalGateClient.tsx` (connected map, mobile tabs), `approval-panel.tsx`, `components/campaigns/PublishBar.tsx`
- `components/media/ChooseWhereStep.tsx`, `components/clipping/export/ClipCampaignAction.tsx`, `components/analytics/PostMetricsTable.tsx`
- `backend/app/services/clipping/clip_campaign.py`, `clip_copy.py`, `media_campaign.py` -- destination lists and their reasons
- `backend/app/services/youtube_short.py` -- the clauses and field errors; `backend/app/schemas/campaign.py` -- `still_processing`, `SetMediaSelectionRequest`
- `backend/app/mcp/tools/_types.py` (`SocialPlatform`, `PublishPlatform`), `post_formats.py`, `media.py`, `campaigns.py`, `publishing.py`, `clips.py` -- agent names, fields and descriptions; `week_plans.py` stays without YouTube

## Tasks & Acceptance

**Execution:**
- [x] `components/campaigns/` (one new component for the Short's fields), `hooks/`, `lib/postDrafts.ts`, `lib/platformLimits.ts` -- the editable card of B1, B2, B7, B8
- [x] preview, publish status, failure, unknown and published states -- B3 to B6. `videoFrameFor` is `vertical` for `short`, a square video gets bars; `platformLabel` in `approval-panel.tsx` knows YouTube; `still_processing` shown
- [x] platform lists, filters, calendar, tray, schedule picker, metrics notes -- C2
- [x] `ChooseWhereStep.tsx`, `ClipCampaignAction.tsx` and their backend lists -- C2 rows and reasons
- [x] agent tools -- names, fields, descriptions, refusals; tool descriptions say what the person must be asked. `get_client` and the tool types name the same platforms; `mcp/tools/publishing.py` (about 201 to 211) reschedules a waiting Short
- [x] tests -- one per matrix row, a test that no choice for children is preselected, one that other platforms' cards save exactly the same requests as before, and agent tests through the real tool call
- [x] browser check against a pretend API at 1280 and 375 px -- every state of B1 to B6 and C2, the connection card and dialog of 32-4 with a changed channel, keyboard only, screenshots looked at

**Acceptance Criteria:**
- Given a connected channel and a vertical video, when a person adds YouTube, fills the title, approves and publishes using only the keyboard, then each step works and is announced.
- Given a Short that YouTube refused, when the person reloads the page, then no button sends the same video again.
- Given an agent with a draft token, when it tries to publish a Short, then it is refused like for every other platform.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit`, `npx vitest run`, `npm run lint` -- expected: clean, clean, no more than 35 errors and none in changed lines
- `cd backend && python -m pytest -k "youtube or short or clip or media or mcp or agent" -o tmp_path_retention_policy=none --basetemp <own folder>` -- expected: all pass
- full backend suite in at most 4 parts when backend files changed -- expected: no failure that the baseline does not have

**Working rules on this computer:**
- Do not commit, push or deploy. Never print or search `backend/.env`. Read `frontend/node_modules/next/dist/docs/` before Next.js code. No em-dash, double-dash or emoji in copy and comments.
- Little disk space: check it before full suites, use `-o tmp_path_retention_policy=none`, delete your own leftovers.
- Run independent checks at the same time, at most 4 backend parts, each with its own database and `--basetemp`. Python: `backend/.venv`. Postgres binaries, to be left in place: `C:/Users/boris/AppData/Local/Temp/claude/s/092984983578/scratchpad/pgbin`.
- `next dev --webpack` works for the browser check; Turbopack answers 404 on sign-in callbacks. Use free ports and stop only programs you started, by process id.
- Known on the baseline: `test_connecting_is_limited_per_account` depends on test order; `test_the_clips_own_video_goes_out_on_every_platform[postgres]` can run out of time under load.

## Suggested Review Order

**Never send a Short twice**

- Which refusal the card explains, and when Retry comes back.
  [`youtube_publish.py:465`](../../backend/app/services/youtube_publish.py#L465)

- The card reads that signal, never the words of a message.
  [`SocialPostEditors.tsx:775`](../../frontend/components/campaigns/SocialPostEditors.tsx#L775)

- Unknown result: private Shorts show only in YouTube Studio.
  [`UnknownResult.tsx:131`](../../frontend/components/campaigns/UnknownResult.tsx#L131)

- The same advice for an agent, with the Short's visibility.
  [`_types.py:49`](../../backend/app/mcp/tools/_types.py#L49)

**Saving**

- One save at a time, 30 seconds each, late answers ignored.
  [`postQueue.ts:30`](../../frontend/lib/postQueue.ts#L30)

- Only what changed is sent, never the video.
  [`useSaveShort.ts:18`](../../frontend/hooks/useSaveShort.ts#L18)

- The server keeps the video when none is named.
  [`campaign_media.py:609`](../../backend/app/routers/campaign_media.py#L609)

- Publish, Schedule and Retry wait for every save, on all platforms.
  [`approval-panel.tsx:1078`](../../frontend/app/%28app%29/campaigns/%5Bid%5D/approval-panel.tsx#L1078)

**The card**

- Title, description and three choices; children's answer never preselected.
  [`YouTubePostFields.tsx:72`](../../frontend/components/campaigns/YouTubePostFields.tsx#L72)

- Limits, lines and choices in words, in one place.
  [`shortPost.ts:28`](../../frontend/lib/shortPost.ts#L28)

- What YouTube was told about children, or nothing when nobody knows.
  [`youtube_publish.py:480`](../../backend/app/services/youtube_publish.py#L480)

**AI agents**

- What an agent must ask its person, and never guess.
  [`_types.py:38`](../../backend/app/mcp/tools/_types.py#L38)

- All fields of a Short in one tool.
  [`media.py:127`](../../backend/app/mcp/tools/media.py#L127)

- Why a Short cannot go out, and the next step.
  [`publishing.py:293`](../../backend/app/mcp/tools/publishing.py#L293)

- A Short without a time is said, not dropped.
  [`campaigns.py:144`](../../backend/app/mcp/tools/campaigns.py#L144)

**Clips and own media**

- The reason why a video is no Short.
  [`youtube_short.py:60`](../../backend/app/services/youtube_short.py#L60)

**Tests**

- The real cards against a pretend server, one block per matrix row.
  [`YouTubeShort.test.tsx:1`](../../frontend/__tests__/components/YouTubeShort.test.tsx#L1)

- Agents through the real tool call; one video at the end.
  [`test_youtube_agents.py:274`](../../backend/tests/mcp/test_youtube_agents.py#L274)
