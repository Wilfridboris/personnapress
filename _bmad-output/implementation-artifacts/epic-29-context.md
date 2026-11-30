# Epic 29 Context: Video Upload and Video Formats

<!-- Generated from planning artifacts (epics-rich-media-publishing.md Epic 29, PRD rich-media-publishing-2026-09-19 OQ-7 and FR-15 to FR-23, ARCHITECTURE-SPINE AD-6 to AD-14) by Story 29.1. Regenerate with compile-epic-context if planning docs change. -->
<!-- The "Verification Results (Story 29.1, 2026-11-30)" and "Decisions and API Surface (Story 29.1, 2026-11-30)" sections are hand-recorded epic notes, not derived from planning docs. Carry them over verbatim on any regeneration (also recorded in 29-1-enumerate-per-platform-video-constraints-and-build-the-share.md and deferred-work.md). -->
<!-- Every later story appends its own "Decisions and API Surface (Story 29.N, date)" section at the end and adds a matching carry-over comment here. Preserve all of them, and the Epic 28 "Engine guarantees" pointer, on any regeneration. -->

Glossary: OQ-7 is the PRD open question "What are the per-platform video upload constraints the validator (FR-15) must enforce?", resolved by Story 29.1. AD-n are the rich-media architecture decisions in `planning-artifacts/architecture/architecture-PersonnaPress-rich-media-2026-09-19/ARCHITECTURE-SPINE.md`. "Needs live account verification" is a list in `deferred-work.md` under the Story 29.1 section.

## Goal

Unlock every video format by accepting a complete user-uploaded video (audio already embedded), validating it against per-platform constraints, storing and hosting it, and publishing it through a single durable, processing-aware job. After this epic a user can publish Instagram Reels, Instagram and Facebook video Stories, Facebook Reels, X Video, LinkedIn Native Video, and Threads video and carousel. There is no server-side video assembly, rendering, transcoding, or audio mixing. Phase 3 of Rich-Media Publishing.

## Stories

- Story 29.1: Enumerate per-platform video constraints and build the shared constraint-map
- Story 29.2: Upload, validate, host, and retain a user-provided Video Asset
- Story 29.3: Durable, processing-aware video publish job
- Story 29.4: Publish Instagram Reel
- Story 29.5: Publish Instagram Video Story
- Story 29.6: Publish Facebook Reel
- Story 29.7: Publish Facebook Video Story
- Story 29.8: Publish X Video
- Story 29.9: Publish LinkedIn Native Video
- Story 29.10: Publish Threads Video and Carousel
- Story 29.11: Format-aware Approval Gate preview for Reel and video formats

29.1 to 29.3 are an ordered sub-foundation and precede every format story.

## Requirements & Constraints

- AD-7: video is a user-provided upload; no assembly, render, or audio mixing in v1. AD-8: the MP4 lives in Supabase Storage as a public CDN URL for platform pull ingestion and as the source for chunked pushes. No audio or cleared-audio handling; the user is responsible for licensing, and the upload control shows a plain warning to use cleared audio.
- AD-9: video is validated at upload and approval time, never at scheduled fire time. Every limit comes from ONE constraint-map module that the upload validator and every publish-time guard read; no validator hardcodes its own limit. Implemented by Story 29.1 as `backend/app/services/video_constraints.py`.
- AD-11: one durable `jobs` record per video publish does the upload and polls platform processing, resumable via `publish_progress`; polling is bounded by a per-platform max wait and cadence; on timeout the leg is `failed` with a distinct timeout reason, never left pending; one structured log line and a `(platform, post_format, step)` metric per step, no token in any payload.
- AD-12: the MP4 is retained while its Campaign exists and deleted with it or by the existing cleanup scheduler.
- AD-10: scheduling only through APScheduler. Facebook `video_state=SCHEDULED` / `scheduled_publish_time` must never be wired.
- AD-14 dispatch keys use canonical enum values: Facebook video is `(facebook_page, reel)`.
- Validation messages are plain: no raw API codes, no em-dash, no double-dash, no emoji, no exclamation marks; they name the failed rule and the limit.
- No new OAuth scope for any Epic 29 format (AR-19, confirmed by 29.1 below); connected users never reconnect. Instagram needs a Business account.
- LinkedIn org-page video ships on the Development tier; if the org lacks Community Management approval, show the plain pre-publish message and the personal-profile fallback (as Epic 28 did).
- Every publish captures post id and permalink and ends in a definite per-platform status; non-feed formats write `campaign_posts` only.
- Alembic: use the CLI; a hand-written revision id is acceptable (the deploy script autogenerates). Single head is `d3b8f61a2c47`; Story 29.1 added no migration.

## Technical Decisions

- Dispatch (AD-6): a new format is a thin integration function plus a `register_step` entry plus routing in both dispatcher chains plus its pair in `PUBLISHABLE_FORMATS_BY_PLATFORM`. Thin steps make one external call and return `PublishStepResult`.
- Engine guarantees from Epic 28 (`epic-28-context.md`, "Engine guarantees") apply to every Epic 29 publisher: run-level claim, `non_idempotent` attempt marker on the post-creating step only, optional reconcile, `claim_ttl_seconds` above the longest single step, catch `PublishHalted` first.
- Content shapes (AD-13): feed, reel, story, video are `text, caption?`. The video Story reuses `story` and `StoryContent` from Story 28.6 (media only, no caption on Instagram and Facebook Stories); the publisher widens its image-only media check to accept a video item.
- Platform flows (decided by the ingest method recorded per entry): Instagram Reel and Story and Threads pull our public URL through a container; Facebook Reel and Story use a start, upload, finish session on `rupload.facebook.com` (bytes or a hosted `file_url`); X and LinkedIn take pushed chunks or parts.
- API versions: Meta Graph latest is v27.0 (code uses v25.0, supported until 2028-07-29); LinkedIn 202602 is inside the Videos API range li-lms-2026-01 to 2026-11 (202601 sunsets 2027-01-15, so plan the bump); X API v2 `/2/media/upload/{initialize,append,finalize}`.

## UX & Interaction Patterns

- Video upload control (UX-DR4): shows accepted file type, video format, size and length up front from the API (`video_limits.summary`), inline validation messages at upload and approval, a non-technical cleared-audio warning, monospace for raw system status.
- Processing status (UX-DR8): bounded, non-spinner monospace status line, `aria-live="polite"`, clear timeout copy, respects `prefers-reduced-motion`.
- Approval Gate (29.11): playable video preview with its caption inside the existing two-panel layout at `lg`, single column below; data through TanStack Query; server components do session and auth only.
- Paper Style, WCAG 2.2 AA, 44px targets, visible labels, status never by color alone; no em-dash, double-dash, emoji.

## Cross-Story Dependencies

- 29.1 (this map) gates every format story: a format whose entry is incomplete stays blocked (`video_format_blocker`). Today Facebook Reel and Facebook video Story are incomplete (no documented maximum file size), so 29.6 and 29.7 must first fill `max_bytes` from a Meta source or a live check.
- 29.2 (upload, probe, validate, host) needs 29.1; 29.3 (durable job) needs 29.2; 29.4 to 29.10 need 29.3; 29.11 needs 29.2 and 29.3.
- Epic 32 (TikTok and YouTube Shorts) reuses the map: its entries are pre-recorded as planned.

## Verification Results (Story 29.1, 2026-11-30)

Checked against current official documentation only; no live API calls, no account creation. "Not shown" means the page carries no date. Sizes are read strictly (1 MB = 1,000,000 bytes).

| Format (key) | Containers | Video / audio | Length | Shape (w:h) | Pixels | FPS | Max size | Ingest |
|---|---|---|---|---|---|---|---|---|
| Instagram Reel `(instagram, reel)` | MP4, MOV (moov first, no edit lists) | H.264, HEVC / AAC up to 48 kHz | 3 s to 15 min | 0.01:1 to 10:1, 9:16 recommended | max width 1920 | 23 to 60 | 300 MB (VBR up to 25 Mbps) | pull URL (`video_url`; resumable push also documented) |
| Instagram video Story `(instagram, story)` | MP4, MOV | H.264, HEVC / AAC | 3 s to 60 s | 0.1:1 to 10:1, 9:16 recommended | max width 1920 | 23 to 60 | 100 MB | pull URL |
| Facebook Reel `(facebook_page, reel)` | MP4 (recommended) | H.264, H.265, VP9, AV1 / AAC LC 48 kHz stereo | 3 s to 90 s | 9:16 | min 540x960, 1080x1920 recommended | 24 to 60 fixed | NOT DOCUMENTED | upload session (start, rupload bytes or `file_url`, finish) |
| Facebook video Story `(facebook_page, story)` | MP4 (recommended) | as Reel | 3 s to 60 s | 9:16 | min 540x960 | 24 to 60 | NOT DOCUMENTED (10 MB is photos only) | upload session |
| X video `(x, video)` | MP4, MOV, WEBM, MPEG-TS (initialize media types) | H.264 High recommended / AAC LC (no HE-AAC) | 0.5 s to 20 min (Premium 125 min) | 1:3 to 3:1 | min 32x32; max 1280x1024 listed but contradicts the 720x1280 recommendation | up to 60 | 8 GB (Premium 16 GB) | push chunks (initialize, append up to 5 MB, finalize, STATUS) |
| LinkedIn video `(linkedin, video)` | MP4 | H.264, VP8 / AAC (ads spec) | 3 s to 30 min | 9:16 to 16:9 (ads spec) | 360 to 1920 a side (ads spec) | "under 30" in ads spec, not enforced | 75 KB to 500 MB (initializeUpload says 5 GB) | push chunks (4 MB parts, ETags, finalizeUpload) |
| Threads video `(threads, video)` | MP4, MOV | H.264, HEVC / AAC | over 0 s to 5 min | 0.01:1 to 10:1, 9:16 recommended | max width 1920 | 23 to 60 | 1 GB (VBR up to 100 Mbps) | pull URL |
| Threads carousel video `(threads, carousel)` | as Threads video, per item; 2 to 20 items, images and videos mixed | | | | | | | pull URL (item containers, parent, publish) |
| Planned, Epic 32: TikTok `(tiktok, video)` | MP4, WEBM, MOV | H.264, H.265, VP8, VP9 / not documented | up to 10 min (creator may be 3 or 5) | not documented | 360 to 4096 a side | 23 to 60 | 4 GB | push chunks (FILE_UPLOAD 5 to 64 MB chunks; PULL needs a verified domain) |
| Planned, Epic 32: YouTube Short `(youtube, short)` | `video/*` | not documented | up to 3 min | square or vertical | not documented | not documented | 256 GB | push (resumable `videos.insert`) |

Sources (all read 2026-11-30): Instagram [IG User Media reference](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media) (not shown; latest API v27.0) and [content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing); Facebook [Reels Publishing](https://developers.facebook.com/docs/video-api/guides/reels-publishing) and [Page Stories API](https://developers.facebook.com/docs/page-stories-api) (not shown); X [best practices](https://docs.x.com/x-api/media/quickstart/best-practices), [media introduction](https://docs.x.com/x-api/media/introduction), [chunked upload](https://docs.x.com/x-api/media/quickstart/media-upload-chunked), [initialize](https://docs.x.com/x-api/media/initialize-media-upload) (not shown); LinkedIn [Videos API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api) (updated 2026-03-02, li-lms-2026-01 to 2026-11) and the [Video Ads specification](https://www.linkedin.com/help/lms/answer/a424737/video-ads-advertising-specifications) it links to; Threads [overview media specs](https://developers.facebook.com/docs/threads/overview), [posts](https://developers.facebook.com/docs/threads/posts), [troubleshooting](https://developers.facebook.com/docs/threads/troubleshooting) (not shown); TikTok [media transfer](https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide) (2026-11-26), [direct post](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post) (2026-11-25), [post status](https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status) (2026-11-26); YouTube [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert) and [Shorts length help](https://support.google.com/youtube/answer/15424877) (not shown).

**Permissions versus existing connections.** Instagram Reel and Story: `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (Facebook Login for Business config, already granted). Facebook Reel and Story: `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` plus the CREATE_CONTENT task on the Page (already granted). X: `tweet.write`, `media.write`, `offline.access` (requested today in `frontend/app/api/auth/x/route.ts`). LinkedIn: `w_member_social`, `w_organization_social` (requested today; org uploads need ADMIN or DSC on the Page). Threads: `threads_basic`, `threads_content_publish` (requested today). **No new scope for any Epic 29 format.** New platforms only: TikTok `video.publish`; YouTube `https://www.googleapis.com/auth/youtube.upload` (Epic 32 adds them; nothing changed here).

**Processing status and wait guidance.** Instagram: `GET /{container}?fields=status_code`, about once a minute for at most 5 minutes, containers expire after 24 hours. Facebook: `GET /{video-id}?fields=status` (`video_status`, `uploading_phase`, `processing_phase`, `publishing_phase`); no cadence documented; 30 API-published Reels per Page per 24 hours. X: STATUS only when finalize returns `processing_info`; wait `check_after_secs`; no max wait documented. LinkedIn: `GET /rest/videos/{urn}` status PROCESSING, PROCESSING_FAILED (`processingFailureReason`), AVAILABLE, WAITING_UPLOAD; upload URLs expire (typically 30 days); no cadence documented. Threads: wait about 30 seconds before publishing, then `?fields=status,error_message` once a minute for at most 5 minutes. TikTok: `POST /v2/post/publish/status/fetch/`, 30 requests per minute, averages under 30 s for 512 MB to over 2 min for 4 GB. Story 29.3 sets the per-platform max wait from these.

**Blocking status.** Complete (format stories may proceed): Instagram Reel, Instagram video Story, X video, LinkedIn video, Threads video, Threads carousel video. Incomplete (blocked by `video_format_blocker` until filled): Facebook Reel and Facebook video Story (`max_bytes`). Planned entries (TikTok aspect ratio; YouTube containers, codecs, dimensions) are incomplete and are Epic 32's to fill.

## Decisions and API Surface (Story 29.1, 2026-11-30)

**Module.** `backend/app/services/video_constraints.py` is the constraint-map (AD-9), next to `platform_limits.py` and following its pattern (named constants, frozen dataclasses, one dict keyed by `(platform, post_format)` strings, small lookup functions, no ORM imports). It is the ONLY place a video limit may live: `tests/test_video_constraints_guard.py` fails when any other module under `backend/app` assigns a literal (number, number expression, or string collection) to a name in any case containing "video" plus a limit word, writes one of the map's byte limits (number or expression such as `300 * 1_000_000`) on a statement that mentions video or reel, or writes one of its length limits on a statement that mentions video or reel together with duration or length. Timeouts such as `claim_ttl_seconds=300` are not flagged. It is a heuristic: small values (3, 60, 1920) in unrelated wording can still slip by, so reviews must keep the rule too. Image rules stay in `platform_limits.py`; `THREADS_CAROUSEL_RANGE` (2 to 20) was added there for 29.10, deliberately NOT in `MEDIA_COUNT_RANGES` yet.

**Types.** `VideoConstraints` (frozen; `containers`, `video_codecs`, `audio_codecs` frozensets of normalized names; min and max duration seconds, aspect ratio as width divided by height, width, height, frame rate, bytes; `max_video_bitrate_bps` recorded, not enforced; `ingest: IngestMethod` (`pull_url`, `push_chunks`, `upload_session`) and `ingest_note`; `required_scopes`, `new_scopes`; `status_check`, `poll_interval_seconds`, `max_wait_seconds`; `sources: tuple[DocSource]`; `missing`; `notes`; `planned_epic`; properties `complete`, `key`). A `None` rule is not enforced. `min_bytes` exists (LinkedIn 75 KB). Shapes get `ASPECT_RATIO_TOLERANCE` (1 percent, relative) at a single required ratio (Facebook 9:16) and at each end of a range (so 1078x1920 reads as 9:16). Frame rates get `FRAME_RATE_TOLERANCE` (0.03, absolute) so 23.976, 29.97 and 59.94 count as 24, 30 and 60. The maps are read-only (`MappingProxyType`); `THREADS_CAROUSEL_VIDEO` is `dataclasses.replace(THREADS_VIDEO, ...)` so the two cannot drift. `VideoMetadata` (frozen): `duration_seconds`, `width`, `height` (displayed size, after rotation), `container`, `video_codec`, `audio_codec`, `frame_rate`, `byte_size`, `has_audio`.

**Functions later stories must use.**
- `video_constraints(platform, post_format) -> VideoConstraints | None` (string or enum format; registered Epic 29 pairs only).
- `validate_video(platform, post_format, metadata) -> list[str]`: pure; empty means the video fits; one plain message per failed rule, naming the value and the limit ("This video is 3 minutes 20 seconds long. Instagram video Stories can be at most 1 minute long."). A value just over a limit never reads like the limit ("15 minutes 1 second", "300,040,000 bytes"). Unreadable metadata (None, zero, NaN, infinite) is reported ("We could not read how long this video is..."), never passed. Silent video (`has_audio=False`) skips the sound check. For an incomplete entry the `video_format_blocker` sentence is appended, so an empty list always means publishable as far as the known rules go. `check_video(entry, metadata)` checks an explicit entry's known rules only (no completeness sentence).
- `normalize_container`, `normalize_codec`: map probe names and MIME types (parameters dropped) to short names: ffprobe `mov,mp4,m4a,3gp,3g2,mj2` and the MP4 brands `isom`, `iso2` to `iso6`, `mp41`, `mp42`, `avc1`, `dash` to `mp4`; `qt` or `quicktime` to `mov`; `matroska,webm` to `webm`; `3gp4` to `3gp6` to `3gp`; codecs `avc1` to `h264`, `hvc1`/`hev1`/`h265` to `hevc`, `mp4a` to `aac`. The ffprobe family name cannot tell MOV from MP4 and is read as MP4, so 29.2 MUST pass the major brand whenever the probe has one (otherwise a MOV could pass the MP4-only Facebook and LinkedIn checks).
- `video_constraints_complete(platform, fmt)` and `video_format_blocker(platform, fmt) -> str | None` (the phase gate, AC 3). Each video format story MUST see `video_format_blocker` return None before adding its pair to `PUBLISHABLE_FORMATS_BY_PLATFORM`; `test_every_publishable_video_format_has_complete_constraints` fails otherwise.
- `requirements_summary(entry) -> list[str]` and `video_limits_payload(platform, fmt) -> dict | None`.
- `planned_video_constraints(platform, fmt)` for the Epic 32 entries `TIKTOK_VIDEO` and `YOUTUBE_SHORT` (`PLANNED_VIDEO_CONSTRAINTS`); `video_constraints` never returns them and their platforms are not in `Platform` or `VALID_FORMATS_BY_PLATFORM`.
- Formatting helpers `format_duration`, `format_bytes` (decimal units, matching how platforms state limits).

**Format keys (no migration).** `post_format_enum` has had `reel`, `story`, `video`, and `carousel` since migration `9b124bc58957`. Keys: `(instagram, reel)` 29.4, `(instagram, story)` 29.5, `(facebook_page, reel)` 29.6, `(facebook_page, story)` 29.7, `(x, video)` 29.8, `(linkedin, video)` 29.9, `(threads, video)` and `(threads, carousel)` 29.10. Image Story versus video Story: the SAME `story` key, told apart by the `media_type` of the one selected media item (`image` uses the Epic 28 image publisher and `platform_limits`; `video` uses this map and the 29.5/29.7 video publisher). Epic 32 will add `tiktok` (format `video`) and `youtube` (format `short`, a new enum value) by migration. Alembic head unchanged: `d3b8f61a2c47`.

**Not selectable, not publishable.** No `reel` or `video` format and no Threads `carousel` was added to `VALID_FORMATS_BY_PLATFORM` or `PUBLISHABLE_FORMATS_BY_PLATFORM`; a test asserts it. Each format story adds its own pair (with `register_step`, routing, and its `MEDIA_SELECTION_FORMATS` membership).

**API surface.** `CampaignPostFormatState.video_limits: VideoLimits | null` (schema `app/schemas/campaign.py`, built by `_video_limits_for` in `routers/campaigns.py` next to `_media_limits_for`), so the rules travel with the leg exactly like `media_limits`. Fields (all present, numbers nullable): `label`, `containers`, `container_summary`, `video_codecs` and `audio_codecs` (normalized), min and max duration seconds, `min_bytes`, `max_bytes`, min and max aspect ratio, `recommended_aspect_ratio` ("9:16"), min and max width and height, min and max frame rate, `complete`, `summary`, one line per enforced rule family so nothing the validator refuses is hidden (for Instagram Reels: "MP4 or MOV file", "H.264 or HEVC (H.265) video with AAC sound", "Up to 300 MB", "3 seconds to 15 minutes long", "Shapes from 1:100 to 10:1 (width to height)", "Vertical 9:16 works best", "At most 1,920 pixels wide", "23 to 60 frames per second"). It is set for every pair in the map: today the Instagram and Facebook Story legs; Reel and Video legs once selectable. On a Story leg it applies only when the selected item is a video; an image Story keeps its rules in `media_limits` and the UI ignores `video_limits` (decided, not gated in code: the payload builder has no media lookup). The state test `test_post_format_state_carries_video_limits_on_story_legs_only` covers the router path. Frontend type `VideoLimits` and `CampaignPostFormatState.video_limits` in `frontend/lib/types.ts`; no component reads it yet (29.2 does).

**Not enforced (recorded only).** Bitrates, audio sample rate and channels, closed GOP and moov placement, LinkedIn frame rate, X maximum dimensions, TikTok per-creator length. 29.2 decides whether the probe checks any of them; if so, add the rule to the map, never to the validator.
