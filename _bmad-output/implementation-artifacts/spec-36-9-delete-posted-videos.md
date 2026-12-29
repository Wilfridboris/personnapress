---
title: 'A video is deleted from storage 7 days after it was posted'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris asked for this rule and delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Campaign videos are never deleted, and storage holds 1 GB in all. When it is full, nobody can upload.

**Approach:** Seven days after a video was posted everywhere it was meant to go, its file is deleted. The item stays, marked `removed`, so the app can say what happened. The clip export it was copied from goes too.

## Boundaries & Constraints

**Always:**
- A file is deleted only when all of these are true, checked again under lock: the item is ready; a published post uses it; every included post that uses it is published (platforms taken out of the Campaign do not count); each has a `published_at`; nothing has needed the video for 7 days; no post is in flight or has an unknown result; the Campaign has no open or waiting publish.
- The 7 days count from the latest of three moments: the last post, the start date, and the moment an active run first found that nothing needs the video any more (`meta.done_since`). A condition that fails again, or a rule that is not active, clears the note. So a customer always sees the date for 7 days before a file goes.
- Mark and commit first, delete the file after. A failed file deletion is tried again on the next run.
- Lock order as in `delete_video_asset`: Campaign media, item, posts.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Do not delete a video that was never posted, or whose post is pending or failed; count them in the log. Do not delete images, or anything on a social platform. No email to customers. No database migration. Do not run it against live data while building.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Posted everywhere | Noted as done 7 days ago | `removed`, `removed_at`, no URL, file deleted, clip export deleted | File deletion fails: tried again next run |
| One post pending or failed | Another posted | Kept | N/A |
| Platform taken out | Its post never went out | Does not hold the video back | N/A |
| Missing post time | Old row | Kept, counted | N/A |
| First found done | Every condition except the time is met, rule active | `done_since` noted; goes 7 days later, however old the post is | N/A |
| Needed again | A condition fails after `done_since` was noted | The note is cleared; the 7 days start anew later | N/A |
| Before the start date plus 7 days | Any | Nothing deleted; counts and bytes logged | N/A |
| Not active | Switched off, before the start date, no storage, or storage of another project | Counts only; notes are cleared; marked files wait too | N/A |
| Another video chosen after sending | Post published, the sent media are recorded | Only the video that was really sent counts as posted | No record and unclear: the video stays |
| Unknown result | Media change, Replace or Remove on that post | Refused; the message names "It is live" and "Post again anyway" | 409 |
| The week before | Done, date known | `deletes_at`; "Will be deleted on 4 Jan 2027." and Download | N/A |
| Leftover files | File without a row, older than 7 days | At most 20 per run, only when active, the project matches and at least half of the folders are known | Otherwise nothing is deleted and it is reported |
| Edit at the same moment | Video chosen for a new post | The edit wins and the video stays, or the edit is refused with the reason | N/A |
| Chosen again after deletion | Selection or publish | Refused: 422 `MEDIA_VIDEO_REMOVED` | "This video was deleted after it was posted. Upload it again to use it here." |
| Preview | Removed video | Cover or neutral tile, date, and links to the live posts; no player | N/A |
| Media tray | Removed video | "Deleted"; Replace only while a post that is not out still holds it; does not count toward the limit of 5 | N/A |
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
- [x] `video_assets.py` -- `is_removed`, the rule, the sweep, retry of failed deletions, orphan sweep over all folders
- [x] `core/config.py` -- `VIDEO_RETENTION_ENABLED=True`, `VIDEO_RETENTION_DAYS=7`, `VIDEO_RETENTION_STARTS_AT` (the release date, set at release)
- [x] readers in the Code Map -- understand `removed`
- [x] frontend -- preview, tray, and "We delete videos 7 days after they are posted. Keep your own copy." next to each video upload. Load the `bmad-agent-ux-designer` (Sally) and `frontend-design:frontend-design` skills first; the existing kit is the design of record
- [x] Privacy, AI agents docs, clip maker FAQ -- the text below
- [x] tests -- every matrix row

**Acceptance Criteria:**
- Given a video posted on two platforms, when one was posted 8 days ago and the other 3 days ago, then it is kept for 4 more days.
- Given the release was today, then nothing is deleted for 7 days.

## Design Notes

Privacy, section 4: "Videos you upload are deleted from our storage 7 days after they are posted everywhere you chose. When a posted video was made from a clip, the finished export of that clip is deleted too. A clip you have not posted yet is kept. This does not change the posts on your social accounts."

Decisions made while building (2026-12-28):

- **Where it lives.** The rule, the marking, the file deletion and the counts are in `services/video_retention.py`; the sweep of leftover files in `services/video_leftovers.py`; the check that storage and database are one project in `services/storage_project.py`; the words for a removed video in `services/video_removed.py`. `video_assets.py` keeps the readers. The hourly block in `workers/cleanup.py` calls it.
- **What counts as posted.** The ids of the media are written on the post with each attempt (`meta.sent_media`), and only those prove that a video went out. A post without that record counts with its selection, except when a person confirmed it, or a later run found it posted already and stamped it: then nobody can tell what went out, and the video stays. Each record of a post in `publish_progress` also names its media, so a post that a later run finds counts with the video it had, not with the last attempt (a refused try on another Facebook Page, for example). A definite refusal takes `sent_media` off again when no post is on record; an unknown result does not. A selection left behind on a text post proves nothing. A pending or failed included post that holds the video keeps it, also when its format is now text, except a plain Post that went out: its row stays pending, and only the result of the publish says so. Old rows of a format the platform no longer has can exist (the key is Campaign, platform and format); only the active row holds the video back.
- **In flight and unknown results** are checked for the whole Campaign, also on platforms taken out, and also when only the publish job knows of it. Meanwhile the media of that post cannot change: choosing media, Replace and Remove are refused, and the card shows its media without actions and holds its format. An open publish is any publish or scheduled publish job that is pending, scheduled or running, or a Campaign with a scheduled time. This covers the waiting runs of 36-6.
- **Locks.** The media lock is waited for 3 seconds at most; the row locks are not waited for at all. When something is busy the video waits for the next run, so a customer's request is never held up or deadlocked. The format switch now takes the media lock first.
- **Start date.** Only `YYYY-MM-DD` (the end of that UTC day) or a time with its zone is read. Empty, unreadable or earlier than 2026-12-28: only counting. `VIDEO_RETENTION_DAYS` below 7 counts as 7. Above 7 works, but the texts on the screens say 7.
- **Not active** (switched off, not started, no storage, or storage and database of two projects): counts only, and the next run clears the notes, so every video starts its 7 days again. Files that were marked earlier are not deleted either until it is on again.
- **The note** `done_since` is written under the same locks as the deletion, does not touch `updated_at`, and does not count as an edit. At most 500 are written per run. A run that finds a row held skips it until the next run.
- **A note has to be confirmed.** Every active run writes `done_seen` on the noted videos that are still done. A note that is not confirmed for 3 hours (`NOTE_FRESH`) does not count, on the page, in the scan and under the locks: nobody was looking, so a post may have needed the video in between. The next run starts the 7 days again. This covers an outage and a restored backup without a manual step. A row that is held is not confirmed, which only makes its note older. The page can therefore lose a date and show a later one.
- **The promised days** are kept in the note (`done_days`). The larger of them and the setting counts, and every run writes the larger one, so no date becomes earlier.
- **A shared file** is its own reason and uses up no tries. A marked file that is still stored after a day is reported to Sentry.
- **The path** stays on the row until the file is gone; that is what the retry works from. A file is deleted only when the path belongs to the item itself and no other row names it.
- **Clip export.** Released only when it was finished before the copy was made, so a newer export of the same clip stays. The existing sweep of clip exports deletes the file. Other clips and the recording are not touched.
- **Leftover files.** One helper holds all the brakes: the rule is active; the project of `SUPABASE_URL` is in the user or host of `DATABASE_URL`, and its query names no other host or user; at least half of the listed Campaign folders exist in this database; the file is named by an id, is older than 7 days, and no row that is not `removed` has that id; at most 20 per run. The folders are a random choice each run and no transaction is open during storage calls. A custom domain in `SUPABASE_URL` therefore stops all deletion (in the runbook).
- **Removed video in the app.** The row keeps shape, length and file name. Its one action is Replace, while a post that is not out still holds it: the row stays for the published posts, and the others move to the new video. It has no cover, trial or feed choices. Published posts are not checked again, so a removed video does not block "Publish to more platforms". A platform that is taken back in with the video is refused with the reason.
- **The notice** stands in the media tray and picker where a platform or format takes video, "Add a video" in the week plan, "Post my media", and the box where a clip becomes a Campaign. Not where a recording is opened: a recording is not stored.
- **Seeing it beforehand.** `backend/scripts/video_retention_preview.py` lists what would be deleted, how much space that frees and why the rest stays. It also counts the leftover files. Its database session is read-only, and from storage it only reads the list of files.
- **At release** (runbook, "The release that deletes posted videos"): set `VIDEO_RETENTION_STARTS_AT`, and update the effective date of the Privacy page and `GUIDE_MODIFIED`.

- **Story.** A removed Story has no link, and other cards do not link to it, because it shows for 24 hours only. "View live" on the card and in the publish bar also goes for a Story older than 24 hours.
- **An upload that is still running when the picker is closed** stays in Media and does not go into the post, as before this story.

## Spec Change Log

- 2026-12-28, after four reviews, decided by the coordinator: the 7 days count from the moment nothing needs the video any more (`done_since`), not from the post. Changed: the first two rules under "Always" and the matrix rows on time.
- 2026-12-28: the frozen sentence for a removed video no longer says "7 days after it was posted" or "in another post": a video that is older when it goes made the first untrue, and the same post can be meant by the second. Replace on a removed video was added.
- 2026-12-29, after a second attack on the rule, decided by the coordinator: a note counts only while the hourly runs confirm it, and it keeps the number of days it promised. The manual step after a restored backup is gone.

## Verification

**Required before a release** (the locks and races only show on Postgres; use an empty throwaway database with the migrations applied, never a live one):
- `cd backend && export DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:54999/retention_check TEST_POSTGRES_URL=postgresql+asyncpg://postgres@127.0.0.1:54999/retention_check && .venv/Scripts/python -m alembic upgrade head && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/db/test_video_retention_postgres.py` -- expected: all pass, none skipped

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "video or media or clip or export or cleanup or sweep"` -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run` -- expected: all pass

## Suggested Review Order

**What may be deleted**

- Off unless a start date is set
  [`video_retention.py:202`](../../backend/app/services/video_retention.py#L202)

- Only our own file
  [`video_retention.py:258`](../../backend/app/services/video_retention.py#L258)

- Storage and database are one project
  [`storage_project.py:45`](../../backend/app/services/storage_project.py#L45)

**Leftovers**

- Files no Campaign knows
  [`video_leftovers.py:116`](../../backend/app/services/video_leftovers.py#L116)

**Before the release**

- Shows what would go, deletes nothing
  [`video_retention_preview.py:52`](../../backend/scripts/video_retention_preview.py#L52)

**Tests**

- Postgres
  [`test_video_retention_postgres.py:226`](../../backend/tests/db/test_video_retention_postgres.py#L226)
