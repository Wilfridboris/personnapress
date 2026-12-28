---
title: 'Trial Reels and video covers (backend and AI agents)'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Every video goes out with the cover the platform picks, and an Instagram Reel cannot be tried on people who do not follow the account.

**Approach:** A video post stores three choices next to `share_to_feed`: `cover_media_id` (a JPEG in the Campaign's image pool), `cover_offset_ms` (the frame it came from) and `trial` (`manual`, `auto` or null). Instagram takes all three in its container. X and LinkedIn take the cover in an extra step before the post step. Facebook does the same behind a setting that is off.

## Boundaries & Constraints

**Always:**
- A cover never blocks, repeats or fails a post. When it cannot be used the post goes out without it, and the post says "Posted without your cover."
- A refused Trial Reel is never posted as a normal Reel. It fails with a plain reason.
- No retry after a timeout or an unknown result.
- When cover and trial are not set, requests and fingerprints are byte for byte what they are today, so a post in progress during the release keeps its container.
- In the PUT, a field left out keeps its value; an explicit null clears it. Saving a caption keeps all three. Choosing another video clears the cover.
- `trial` exists on Instagram Reels only. Threads and Stories have no cover.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No new Meta permission. No claim that a trial was shared with everyone: Meta does not tell us. No server-side video decoding. Nothing is posted to a real account.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Instagram cover | JPEG chosen | `cover_url` in the container; `thumb_offset` only when there is an offset and no image | 2207004, 2207005, 2207009, 2207052 or 2207057: container built once more without the cover |
| Trial Reel | `manual` or `auto` | `trial_params` with `MANUAL` or `SS_PERFORMANCE`, JSON encoded in the form | Too few followers, or limit reached (matched on text, at container or publish): plain reasons below |
| X | Cover | Uploaded as `tweet_image` before the post; `media.preview_media_id` | Upload fails: post without it. Definite 4xx naming the preview: once more without it |
| LinkedIn | Cover | `uploadThumbnail: true`; PUT to `thumbnailUploadUrl` between upload and finalize, no Authorization, `media-type-family: STILLIMAGE` | Fails or no URL: finalize without it |
| Facebook | Setting off (default) | Cover not sent, and the API says so for this post | Setting on: step before finish; a refusal posts without it |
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
- `backend/app/services/publishing.py` -- engine 530-1040, `_reel_fingerprint` 2483, Instagram 2498-2660, Facebook Reel 3783 and 3903, X video 4342 and 4460, LinkedIn video 5471 and 5627
- `backend/app/services/publish_dispatch.py` -- 634-674, 1166, 1479, 1628-1641 (JPEG helpers), 2125-2134 (sealed session), 2249
- `backend/app/integrations/meta.py` 340-418, `twitter.py:204`, `linkedin.py:419-438`
- `backend/app/db/repositories/campaign_posts.py:661` -- `set_publish_meta`
- `backend/app/mcp/tools/media.py:129-141`; tool list made by `python -m scripts.mcp_tools_file`

## Tasks & Acceptance

**Execution:**
- [ ] schemas, selection route, image delete, seeds -- as in the matrix; content schema version 7
- [ ] Instagram -- container fields and longer fingerprint only when set; the rebuild without cover sits in the publisher, not in a step
- [ ] X (cover in the post fingerprint only), LinkedIn (cover in the upload fingerprint; thumbnail URL optional in the sealed session), Facebook (own step name, `FACEBOOK_REEL_COVER_ENABLED=False`)
- [ ] API -- post detail returns the three fields, whether this platform takes a cover, and whether the cover was left out
- [ ] AI agents -- `set_post_media` takes `cover_image_id` and `trial_reel` (`manual`, `auto`, `off`); tool files made again
- [ ] tests -- every matrix row; also: an unknown X result is never retried

**Acceptance Criteria:**
- Given a Reel with neither cover nor trial, then the request to Instagram is the same as before this story.
- Given a trial that Instagram refuses, then nothing is posted and the reason tells the customer what to do.

## Design Notes

Reasons shown to the customer:
- "Instagram does not allow Trial Reels on this account yet. It needs a public account with enough followers. Turn off Trial Reel to post it normally."
- "This account reached Instagram's limit for Trial Reels. Try again in a day or two, or turn off Trial Reel."

Documented on 2026-12-28: `trial_params` (Instagram media reference), `cover_url` over `thumb_offset`, X `preview_media_id`, LinkedIn `uploadThumbnail` (202611). Eligibility and error texts come from third parties, so any other refusal keeps Instagram's own message. Rolling back after version 7 rows exist makes them invalid for the old code: fix forward.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/services tests/test_content_schemas.py -k "reel or video or content or clip or media"` and `tests/mcp` -- expected: all pass
