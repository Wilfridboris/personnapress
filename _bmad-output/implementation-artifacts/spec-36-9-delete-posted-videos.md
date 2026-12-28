---
title: 'A video is deleted from storage 7 days after it was posted'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris asked for this rule and delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Campaign videos are never deleted, and storage holds 1 GB in all. When it is full, nobody can upload.

**Approach:** Seven days after a video was posted everywhere it was meant to go, its file is deleted. The item stays, marked `removed`, so the app can say what happened. The clip export it was copied from goes too.

## Boundaries & Constraints

**Always:**
- A file is deleted only when all of these are true, checked again under lock: the item is ready; a published post uses it; every included post that uses it is published (platforms taken out of the Campaign do not count); each has a `published_at`; the latest is at least 7 days old; no post is in flight or has an unknown result; the Campaign has no open or waiting publish.
- The 7 days count from the later of the post and the release date, so customers see the notice for 7 days before the first deletion.
- Mark and commit first, delete the file after. A failed file deletion is tried again on the next run.
- Lock order as in `delete_video_asset`: Campaign media, item, posts.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Do not delete a video that was never posted, or whose post is pending or failed; count them in the log. Do not delete images, or anything on a social platform. No email to customers. No database migration. Do not run it against live data while building.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Posted everywhere | Last post 7 days old | `removed`, `removed_at`, no URL, file deleted, clip export deleted | File deletion fails: tried again next run |
| One post pending or failed | Another posted | Kept | N/A |
| Platform taken out | Its post never went out | Does not hold the video back | N/A |
| Missing post time | Old row | Kept, counted | N/A |
| Before the start date plus 7 days | Any | Nothing deleted; counts and bytes logged | N/A |
| Switched off | `VIDEO_RETENTION_ENABLED=False` | Counts only | N/A |
| Edit at the same moment | Video chosen for a new post | The edit wins and the video stays, or the edit is refused with the reason | N/A |
| Chosen again after deletion | Selection or publish | Refused: 422 `MEDIA_VIDEO_REMOVED` | "This video was deleted 7 days after it was posted. Upload it again to use it in another post." |
| Preview | Removed video | Cover or neutral tile, date, and links to the live posts; no player | N/A |
| Media tray | Removed video | "Deleted", no Replace; does not count toward the limit of 5 | N/A |
| Export and AI agents | Removed video | Listed as `removed` without a URL | N/A |
| Many videos | More than one batch | 20 per hourly run | One failure does not stop the others |

</frozen-after-approval>

## Code Map

- `backend/app/services/video_assets.py` -- `is_pending` 153 (**removed would read as pending and the sweep would delete the row**), 270-281, 600, `delete_video_asset` 651, orphan sweep near 745 (**lists only the first 25 folders; later ones are never reached: page through them**)
- `backend/app/workers/cleanup.py:50` -- hourly block, own try, rollback and Sentry report
- `backend/app/integrations/supabase_storage.py:525` -- `remove_object`
- `backend/app/routers/campaign_media.py:477`; `backend/app/routers/campaigns.py` near 1640 -- the format switch does **not** take the media lock: take it first
- `backend/app/services/pre_publish_validation.py:606`, `publishing.py:2244`, `video_publish.py:665` (`include_attempt=True`)
- `backend/app/schemas/video_assets.py:47` (Literal), `services/account_export.py:148` (drops the item), `mcp/tools/media.py:43`
- `backend/app/services/clipping/clip_export.py:489`, `clip_campaign.py:257-323` (the export is a second copy; no screen plays it)
- `frontend/lib/mediaTray.ts:100` (unknown status shows as ready), `components/campaigns/VideoFormatPreview.tsx:117`
- `frontend/app/(public)/privacy/page.tsx:211-216` (says data is kept for the lifetime of the account), `mcp-server/docs/page.tsx:277`, `ai-video-clip-maker/page.tsx`

## Tasks & Acceptance

**Execution:**
- [ ] `video_assets.py` -- `is_removed`, the rule, the sweep, retry of failed deletions, orphan sweep over all folders
- [ ] `core/config.py` -- `VIDEO_RETENTION_ENABLED=True`, `VIDEO_RETENTION_DAYS=7`, `VIDEO_RETENTION_STARTS_AT` (the release date, set at release)
- [ ] readers in the Code Map -- understand `removed`
- [ ] frontend -- preview, tray, and "We delete videos 7 days after they are posted. Keep your own copy." next to each video upload. Load the `bmad-agent-ux-designer` (Sally) and `frontend-design:frontend-design` skills first; the existing kit is the design of record
- [ ] Privacy, AI agents docs, clip maker FAQ -- the text below
- [ ] tests -- every matrix row

**Acceptance Criteria:**
- Given a video posted on two platforms, when one was posted 8 days ago and the other 3 days ago, then it is kept for 4 more days.
- Given the release was today, then nothing is deleted for 7 days.

## Design Notes

Privacy, section 4: "Videos you upload are deleted from our storage 7 days after they are posted everywhere you chose. The posts themselves stay on your social accounts."

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "video or media or clip or export or cleanup or sweep"` -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass
