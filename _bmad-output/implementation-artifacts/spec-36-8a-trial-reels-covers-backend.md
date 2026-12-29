---
title: 'Trial Reels and video covers (backend and AI agents)'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Every video goes out with the cover the platform picks, and an Instagram Reel cannot be tried on people who do not follow the account.

**Approach:** A video post stores three choices next to `share_to_feed`: `cover_media_id` (a JPEG in the Campaign's image pool), `cover_offset_ms` (the frame it came from) and `trial` (`manual`, `auto` or null). Instagram takes all three in its container. X and LinkedIn take the cover in an extra step before the post step. Facebook has no cover: it needs `pages_manage_engagement`, which Boris decided on 2026-12-28 not to request.

## Boundaries & Constraints

**Always:**
- A cover never blocks, repeats or fails a post. When it cannot be used the post goes out without it, and the post says "Posted without your cover."
- A refused Trial Reel is never posted as a normal Reel. It fails with a plain reason.
- No retry after a timeout or an unknown result.
- When cover and trial are not set, requests and fingerprints are byte for byte what they are today, so a post in progress during the release keeps its container.
- In the PUT, a field left out keeps its value; an explicit null clears it. Saving a caption keeps all three. Choosing another video clears the cover.
- `trial` exists on Instagram Reels only. Facebook, Threads and Stories have no cover.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No new Meta permission. No claim that a trial was shared with everyone: Meta does not tell us. No server-side video decoding. Nothing is posted to a real account.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Instagram cover | JPEG chosen | `cover_url` in the container; `thumb_offset` only when there is an offset and no image | 2207004, 2207005, 2207009, 2207052 or 2207057: container built once more without the cover |
| Trial Reel | `manual` or `auto` | `trial_params` with `MANUAL` or `SS_PERFORMANCE`, JSON encoded in the form | Too few followers, or limit reached (matched on text, at container or publish): plain reasons below |
| X | Cover | Uploaded as `tweet_image` before the post; `media.preview_media_id` | Upload fails: post without it. Definite 4xx naming the preview: once more without it |
| LinkedIn | Cover | `uploadThumbnail: true`; PUT to `thumbnailUploadUrl` between upload and finalize, no Authorization, `media-type-family: STILLIMAGE` | Fails or no URL: finalize without it |
| Facebook, Threads, Story | Cover sent in the PUT | Not stored | 422 with a plain message |
| Bad cover on save | Not in this Campaign, not JPEG, over 5 MB, offset outside the video | Nothing saved | 422 with a plain message |
| Cover image deleted | Pending post uses it | Cover cleared | Published or in-flight post uses it: 409 |
| Resume after a restart | Cover changed on X | Video not uploaded again | N/A |
| Old rows | Content stored before this release | Read as no cover and no trial | N/A |
| Clip caption written later | Seed stored before the release | Caption still written | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/schemas/content_schemas.py` -- version 6 near 32, `ReelContent` near 171, `VideoContent`; `extra="forbid"`
- `backend/app/schemas/campaign.py:459-469`; `backend/app/routers/campaign_media.py` 369-531 (**rebuilds content from two keys at 519-531**), image delete 283-330
- `backend/app/routers/campaigns.py:1714`, `backend/app/services/clipping/clip_copy.py` 141 and 235-280 (exact comparison with the seed)
- `backend/app/services/publishing.py` -- engine 530-1040, `_reel_fingerprint` 2483, Instagram 2498-2660, X video 4342 and 4460, LinkedIn video 5471 and 5627
- `backend/app/services/publish_dispatch.py` -- 634-674, 1479, 1628-1641 (JPEG helpers), 2125-2134 (sealed session), 2249
- `backend/app/integrations/meta.py` 340-418, `twitter.py:204`, `linkedin.py:419-438`
- `backend/app/db/repositories/campaign_posts.py:661` -- `set_publish_meta`
- `backend/app/mcp/tools/media.py:129-141`; tool list made by `python -m scripts.mcp_tools_file`

## Tasks & Acceptance

**Execution:**
- [x] schemas, selection route, image delete, seeds -- as in the matrix; content schema version 7
- [x] Instagram -- container fields and longer fingerprint only when set; the rebuild without cover sits in the publisher, not in a step
- [x] X (cover in the post fingerprint only), LinkedIn (cover in the upload fingerprint; thumbnail URL optional in the sealed session); no Facebook code
- [x] API -- post detail returns the three fields, whether this platform takes a cover, and whether the cover was left out
- [x] AI agents -- `set_post_media` takes `cover_image_id` and `trial_reel` (`manual`, `auto`, `off`); tool files made again
- [x] tests -- every matrix row; also: an unknown X result is never retried

**Acceptance Criteria:**
- Given a Reel with neither cover nor trial, then the request to Instagram is the same as before this story.
- Given a trial that Instagram refuses, then nothing is posted and the reason tells the customer what to do.

## Design Notes

Reasons shown to the customer:
- "Instagram does not allow Trial Reels on this account yet. It needs a public account with enough followers. Turn off Trial Reel to post it normally."
- "This account reached Instagram's limit for Trial Reels. Try again in a day or two, or turn off Trial Reel."

Documented on 2026-12-28: `trial_params` (Instagram media reference), `cover_url` over `thumb_offset`, X `preview_media_id`, LinkedIn `uploadThumbnail` (202611). Eligibility and error texts come from third parties, so any other refusal keeps Instagram's own message. Rolling back after version 7 rows exist makes them invalid for the old code: fix forward, or follow the rule in `docs/launch-runbook.md`.

Decided while building (2026-12-28):
- The three keys are stored only when they are set. Content without a cover or a trial keeps its version 6 shape, so seeds still match and only rows that use a choice are affected by a rollback.
- Whether the cover was left out needs no new stored state. The recorded publish steps show it: a cover step with an empty ref, or a step whose name holds `nocover_` (`services/video_cover.py`).
- Instagram fetches the cover while it processes the video, so a container with a cover that ends in `ERROR` is also built once more without it. Nothing was posted at that point.
- X is retried without the cover when a definite 4xx names the preview, or a 400 is about the media and does not say it expired. Only `detail`, `title` and `errors[].message` are read, without the post's own text.
- A cover file is read and checked when it is chosen, not again when only the caption is saved. The post step on X and LinkedIn checks it once more.
- Replacing the video file of a post, or deleting the video, also clears its cover. The trial stays.

Decided after the reviews (2026-12-28):
- The frame belongs to its image. A new `cover_media_id` without `cover_offset_ms`, or `cover_media_id: null`, also clears the stored offset. This is the one exception to "a field left out keeps its value". The same image sent again keeps its frame. On Instagram, `cover_media_id: null` with an offset stores the frame alone.
- On X and LinkedIn an offset without an image is refused: 422 `COVER_IMAGE_REQUIRED`. A cover whose file was not checked, because the post changed in between, is refused under the lock: 409 `COVER_NOT_CHECKED`.
- A cover key in stored content that cannot be used is read as "no cover". An invalid `trial` still stops the post.
- Instagram falls back on every definite refusal of a container with a cover, except sign-in, rate limits, 408 and a recognised trial refusal. LinkedIn reads the JPEG before it asks for a thumbnail, and uploads once more under `nocover_` names when it refuses the upload, fails to process it, or never finishes. That costs a second video upload.
- Before the second build the post is locked and read again. Published, in progress or changed content ends the run: "This post was changed while it was being published. Nothing was posted. Review it and publish again."
- A second build is never started while `publish_attempt` is stored. An open attempt also keeps every publish record, however old, so an unknown result cannot lead to a new container. This now holds for every format, see the next section.
- `share_to_feed` is still sent with `trial_params`. Meta's reference says `trial_params` goes along with the parameters of a Reel and says nothing about the two together. No documented field says whether a published Reel is a trial, so there is no read-back. The first real Trial Reel is checked by hand (`docs/launch-runbook.md`).
- An image cannot be replaced under the same id: nothing changes `MediaItem.url` after creation, and uploads never overwrite a stored file. The fingerprints use the id or URL alone.

A post with an unknown result is never made again (follow-up, 2026-12-28):
- Before: records older than 23 hours were dropped even while `publish_attempt` was open. The next run made a new container, read it as ready, took that for "the first post never went out", and posted a second time. An edit that was taken back did the same.
- Now `_records_to_resume` (and `_plan_to_run` for posts with a cover) keeps every record while an attempt is open. The engine also stops with "result unknown" when a step before the attempted post has no record. This covers posts whose records the release before already dropped, and every format added later.
- "Post again anyway" still works: it removes the attempt, so old containers and uploads are dropped and made new.

| Platform and format | State |
|---|---|
| Instagram Carousel, image Story, video Story | had the gap, fixed now |
| Threads Video, Threads Carousel | had the gap, fixed now |
| Instagram Reel | had the gap, closed in the round before |
| Facebook Reel, video Story | no second post possible: only "this video is live" settles the result. It opened a new upload and lost the first one. Now it asks about the first video and marks the post as published |
| Facebook photo Story, X Multi-image, X Video, LinkedIn Multi-image, Document, Video | no second post possible: nothing can settle the result, so the customer is asked. The files were uploaded again for nothing (X Video and LinkedIn Video until the round before). Not any more |
| X Poll, LinkedIn Poll, X Thread | not possible: there is nothing to prepare before a post, and nothing drops records by age |
| Plain Post (feed) on X, LinkedIn, Instagram, Facebook, Threads | had another gap, fixed now, see the next section |

- The first caption UPDATE for clips has the same "not published and not in flight" conditions as the second one.

### A plain Post is not sent twice either (follow-up, 2026-12-28)

Before: a plain Post recorded nothing before it was sent, and a lost answer was an ordinary failure, so a retry could post it twice. On X and LinkedIn, a lost answer to a Post with an image was followed at once by the same Post without the image.

Now one function, `_publish_feed` in `services/publishing.py`, sends it for both dispatchers and all five platforms:
- It takes the same claim as the other formats (5 minutes, renewed before the post) and commits `meta.publish_attempt` before the request. A run that finds an attempt sends nothing and ends as `outcome_unknown`. "Post again anyway" removes the attempt, as for the other formats.
- The claim and the attempt are on a `campaign_posts` row with format `feed`. Most plain Posts have no such row, so it is made for the publish and removed when the result is known, unless it holds content, files or a published post. After a success or an ordinary failure the database is as it was before this change. No migration.
- Once the public request was tried, its result is unknown unless we know better. Known: never connected, our own error before sending (the database, a file), or a 4xx other than 408, also when its body is a web page. Graph codes -1, 1 and 2 and `is_transient: true` are unknown even with a 4xx, except Meta's rate limits (429, codes 4, 17, 32 and 613), which refuse the post before it is made.
- A success without a readable id is unknown on X, Instagram, Facebook and Threads. On LinkedIn the status 201 alone is the success: its id comes in a header, and a post without it is stored as published without an id.
- Only the request that makes the post public can end as unknown. Instagram and Threads prepare a container first, and LinkedIn reads who is posting. Errors from those requests are marked by `nothing_public_yet` (`integrations/public_request.py`) and stay ordinary failures.
- X and LinkedIn send the text without the image only when the image could not be loaded or uploaded, or when the platform's own words name the image as the reason of the refusal. Every other refusal fails the Post, and a retry sends it with its image. Never after a duplicate refusal, and never on a run the customer started with "Post again anyway". Facebook, Instagram and Threads never had a Post without the image.
- "Post again anyway" moves the attempt to `meta.publish_sent_before`. If the platform then refuses the post as a duplicate, the first one is live: the result stays `outcome_unknown`, the row stays, and the card asks the customer to choose "It is live". A first post that is refused as a duplicate is an ordinary failure with its own sentence.
- A database error stops only its own platform. The later ones are still sent, and no card shows the text of an exception.
- Once the post is out, nothing turns it into a failure. Before, a failed write of the post's id could.
- A run that was killed leaves a `pending` row. `leg_publish_error` now gives that card the "may already be live" text when the job says `outcome_unknown`, because the card offers "Post again anyway" only next to that text. This also helps the other formats.

### "It is live" (follow-up, 2026-12-28)

The customer has two ways out of `outcome_unknown`: "Post again anyway" (retry with `post_again_anyway`) and "It is live": `POST /api/v1/campaigns/{campaign_id}/publish/confirm-live` with `{"platform": "x"}`. The code is `services/confirm_live.py`. It works for every platform and format, blogs included, and sends nothing to any platform.
- Allowed while the platform's last result is `outcome_unknown` or its post has an open attempt, and no publish of the Campaign runs. Otherwise 409. A second call gives the same answer as the first.
- It writes `success` into the publish job, marks the post as published at the time of the attempt, closes the attempt, notes `confirmed_live` on the post and on the job, works out the Campaign status over all results, and lets the Blog follow through the same function as a normal success (`with_blog` is kept). Other results stay.
- A platform with that note is never sent again: a schedule that still waited ends as `already_published`.
- The post has no platform id, so there are no numbers for it (`post_unknown`), and the check for missing copies leaves it out. Only a Thread keeps the id of its first part.
- `GET /campaigns/{id}` returns `unknown_result_platforms`: the platforms whose last post may be live, over every finished publish and every open attempt, and `[]` while a publish runs. It is the one source for both buttons. The retry, the next publish and the agent tools use the same rule (`platforms_with_unknown_result`), and the post cards show their reason from it. Before, the page and the agents read only the newest job, so a later publish to another platform hid the unknown one.
- A platform with an unknown result can be removed from the Campaign. The post, its attempt and the unknown result on its job stay, so adding it back sends nothing. Confirming a removed platform puts it back. Its format stays locked until the customer has decided.
- The Campaign list (`GET /campaigns`, which the calendar uses too) and the posts of a week plan (`GET /roadmaps/{id}`) return the same field for every Campaign, in three queries however many there are, because a status of `failed` there would hide that a post may be live. The agent tools `list_campaigns` and `get_week_plan` name it only where it is not empty. The Dashboard needs it nowhere: its rows are waiting, scheduled or published.
- AI agents have no tool for it. Their tools say that the person can confirm it on the Campaign page.

### Where a post is out already (follow-up, 2026-12-28)

`get_published_platforms_for_campaigns` is the one answer for the screens and for sending: the successes of every finished publish job, the posts a person confirmed, and `published_posts`. The last one is new. A retry that worked used to wipe the results of its job, so "Publish to more platforms" could send a plain Post again. Both dispatchers leave out every platform it names, whatever the status of the Campaign. A row in `published_posts` is written only with the id the platform gave for a live post, in the same transaction as the post row, and is deleted only with its Campaign or Client. X and the blog sites never had such rows: see the known limit and the query in `docs/launch-runbook.md`.

Known limit of "It is live": confirming a Thread whose unknown part was not the last one does not send the parts after it.

Not done: asking the platform whether the post exists. Instagram and Threads can say so for a container, but its id is not recorded for a plain Post. The other three have no cheap and certain answer. The customer decides.

Known limits: a kill while Instagram or Threads still prepares the container also ends as unknown, although nothing is public (the recovery said the same before). X keeps no copy of a plain Post, so a kill between the end of the X Post and the end of the whole run gives `outcome_unknown` for X.

### Removed platforms, refused images and one job's view (second review, 2026-12-28)

- A platform whose post is out cannot be removed from the Campaign: 409 `POST_PUBLISHED`, also when only a publish result, a person's word or `published_posts` says so. Before, the removal deleted the result, which for X is the only record, and a plain retry after adding it back sent the post again.
- Removing a platform deletes its plain failure from the newest job, never an unknown result (`is_lasting_result`). Neither does a retry of another platform. Where the status of the Campaign is worked out, removed platforms are left out instead.
- `dispatch_publish` holds a platform whose last result is unknown. The routes refuse it already, but a schedule for every platform can be older than the moment the platform came back. A retry goes through `dispatch_publish_for_platform`, where the person has decided.
- `campaign_status_after` replaces `derive_campaign_status` wherever one job sets the status of the Campaign: publish, retry, continuation, stranded posts, the recovery after a restart, a schedule that is too late, and a removal. It leaves out removed platforms, and gives `partially_published` instead of `failed` when a post of an earlier publish or the Blog is out. A Blog on GitHub is known only from the status `published`.
- The recovery locks the Campaign before the job, as everything else does. The other order could end in a deadlock with "It is live".
- An error from X or LinkedIn carries `words`: every reason in the answer (X: title, detail and message, at the top and in `errors`; LinkedIn: message, description and code, at the top and per field), without the text of the post and without quoted or bracketed values. The check for a refused image and the one for a duplicate read those, and a duplicate wins. For an image post on LinkedIn the codes `INVALID_URN_ID` and `INVALID_URN_TYPE` mean the image.

### A cover is not a picture of the Campaign (follow-up, 2026-12-28)

`cover_only_ids` in `services/video_cover.py` decides it once: an image a post uses as its cover, or one that still has the name the cover screen gave it (a replaced cover, which no post names any more). Never the featured image, nor an image any post uses as media. "Cover for ..." counts only with a video's file name or "the video" after it, because a person can write "Cover for our spring guide" about an ordinary image.
- The Campaign list no longer takes such an image as the thumbnail; the next image or the video is shown.
- The text job for a person's own media neither sends it to the model nor counts or names it.
- `GET /campaigns/{id}/media-items` gives `cover_only` on every item, and the agent tool `list_campaign_media` passes it on.

A replaced cover that the person gave another alt text cannot be recognised, and counts as an ordinary image.

`not_being_published` uses only `->` and `->>`, so the caption update also runs on SQLite (the agent tests). `tests/db/test_not_being_published.py` checks the same rows on both databases and in Python.

## Spec Change Log

- 2026-12-28, independent review of the plain Post change: image fallback, duplicate refusals, the rule for unknown results, database errors, results of platforms without a row in the Campaign list, and the new action "It is live". See Design Notes.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/services tests/test_content_schemas.py -k "reel or video or content or clip or media"` and `tests/mcp` -- expected: all pass

**Results on the code after the reviews (2026-12-28), one test process at a time:**
- With `TEST_POSTGRES_URL` on a database of its own, migrated to head: `tests/db/test_campaign_posts_postgres.py`, the new `tests/db/test_video_covers_postgres.py` (16 tests) and `tests/services/test_video_covers_and_trials.py` (185 tests) -- 245 passed.
- `tests/routers` -- 888 passed.
- `tests/services tests/workers tests/test_content_schemas.py tests/test_format_generation.py tests/db/test_campaign_posts_jsonb_encoding.py` -- 2543 passed.
- `tests/mcp` -- 944 passed, 852 skipped, 10 failed. The ten, all in `test_startup.py`, could not import `keep_latest_revision` while another story was editing `articles.py`. Run again after that edit: all ten passed. The skipped tests were not run.
- The tests on a real database fail when the second read of the post, the publish claim, the locked read in the route or the caption's conditions are taken away.
- The rollback query and update in `docs/launch-runbook.md` were run on that database, and the results were checked against the content schema of the release before.

**Results after the follow-up on unknown results (2026-12-28):**
- On a real database: `tests/db/test_campaign_posts_postgres.py`, `tests/db/test_video_covers_postgres.py` and the new `tests/db/test_unknown_publish_result_postgres.py` (58 tests, 14 publishers against a fake platform that remembers what it posted; about 4 minutes) -- 124 passed.
- `tests/services tests/workers` -- 2462 passed, 3 failed. The three are in `test_article_repository.py` and belong to the revision changes another story is making in `articles.py`.
- With the old rule put back in the test process, five formats posted twice: Instagram Carousel, image Story and video Story, Threads Video and Threads Carousel.
- The step plans, fingerprints and age rules of every format without a cover or trial are the same code as in the release before.

**Results after the review of the plain Post change (2026-12-28), one test process at a time:**
- `tests/routers tests/services tests/workers tests/integrations` with the Campaign router and list, Meta, connection health, Dashboard and catch-up tests -- 4085 passed.
- On a real database: twelve files of `tests/db` -- 702 passed, 5 failed. The five expected a second send or an unknown result where `published_posts` now says that the post is out. Adapted, and `test_plain_post_postgres.py` run again: all passed.
- `tests/mcp/test_confirm_live.py` and `test_publishing.py` on SQLite and Postgres -- 167 passed, 1 skipped (a Postgres query on SQLite).
- `tests/mcp` without a real database -- 1014 passed, 915 skipped, 1 failed: the agent instructions were over their word limit. Shortened, and `test_registry.py` and `test_tools_file.py` run again: passed.

**Results after the follow-ups on plain Posts and on covers in the pool (2026-12-28):**
- On a real database: `test_campaign_posts`, `test_video_covers`, `test_unknown_publish_result`, the new `test_plain_post_postgres.py` (166 tests), `test_campaign_list_postgres.py` and the new `test_not_being_published.py` -- 298 passed.
- `tests/services tests/workers tests/integrations` with the Meta, connection health and Campaign list tests -- 2890 passed, 1 skipped.
- `tests/routers` with the Campaign router, platform limits and content schema tests -- 1040 passed.
- `tests/mcp` without a real database -- 965 passed, 864 skipped, 1 failed: `publish_campaign` in `test_each_tool.py`, while another story was editing that tool's test. Run again: passed.
- Plain Posts compared with the release before in 144 cases (five platforms, both dispatchers, with and without an image, accepted, upload failed, refused): the same requests and results.
- Taking away one rule at a time in the test process (the attempt, the claim, the reload, the "unknown" rule, the image rule) makes tests fail each time.

**Results after the second review (2026-12-28), one test process at a time:**
- All tests outside `tests/mcp` and `tests/db` -- 5787 passed, 79 skipped. `tests/services` and `tests/workers` run again after another story's later edits: all passed but one, `test_publish_gate_accepts_valid_and_blocks_five_images`, where the new check for removed videos (36-9) reads a mocked session.
- `tests/db` on a real database, in two parts. One test waited for a send that is now held, and two late caption tests used a claim that had expired in the long run. The three tests were adapted and passed when run again.
- `tests/mcp` without a real database -- 1041 passed, 944 skipped, 3 failed: `test_startup.py`, while another story was adding `deletion_dates` to `video_retention.py`. Run again: passed.
- `test_confirm_live.py`, `test_publishing.py`, `test_jobs.py` and `test_video_covers_postgres.py` with SQLite and Postgres -- 293 passed, 1 skipped, 2 failed: the test about deleting a confirmed video, after the rule of 36-9 changed. It now checks both cases, with and without the note of what was sent, and passes.
- Plain Posts in 66 cases (X and LinkedIn, eleven earlier results, two states of the Campaign and the retry) compared with the release before: a first post, a plain failure, a skipped, interrupted or over-limit result is sent as before.

## Suggested Review Order

**Covers**

- Where a cover is kept
  [`video_cover.py:53`](../../backend/app/services/video_cover.py#L53)

- Reading it before sending
  [`video_cover.py:116`](../../backend/app/services/video_cover.py#L116)

**No double post**

- A person says it is live
  [`confirm_live.py:91`](../../backend/app/services/confirm_live.py#L91)

**Tests**

- Covers
  [`test_video_covers_postgres.py:118`](../../backend/tests/db/test_video_covers_postgres.py#L118)

- Unknown results
  [`test_unknown_publish_result_postgres.py:268`](../../backend/tests/db/test_unknown_publish_result_postgres.py#L268)
