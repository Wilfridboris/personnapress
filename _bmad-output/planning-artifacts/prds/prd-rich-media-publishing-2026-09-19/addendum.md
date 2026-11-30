# Addendum: Rich-Media Publishing

Downstream technical detail for architecture, solution design, and story work. The PRD states capabilities; this file holds the how, the API specifics, and the options considered. Sourced from codebase investigation and web research on 2026-09-19.

## A. Current-state implementation (baseline being extended)

| Platform | Publishes today | Endpoints | API version | Key file |
|---|---|---|---|---|
| Instagram | Feed image | `POST /{ig-user-id}/media` then `/media_publish`, poll container status | Graph v25.0 | `backend/app/integrations/meta.py` |
| Facebook Page | Text (`/feed`), image (`/photos`) | `POST /{page-id}/feed`, `POST /{page-id}/photos` | Graph v25.0 | `backend/app/integrations/meta.py` |
| Threads | Text plus optional image | `POST /{threads-user-id}/threads` then `/threads_publish` | Threads v1.0 | `backend/app/integrations/meta.py` |
| X | Text, text plus single image | `POST /2/tweets`; media via `/2/media/upload` INIT/APPEND/FINALIZE | X API v2 | `backend/app/integrations/twitter.py` |
| LinkedIn | Text (`ugcPost`), text plus image (`rest/posts`) | `POST /v2/ugcPosts`, `POST /rest/posts`, image init upload | LinkedIn 202602 (posts), 202608 (metrics) | `backend/app/integrations/linkedin.py` |

Dispatcher: `backend/app/services/publishing.py` (`dispatch_publish`, `dispatch_publish_for_platform`).
Model: `backend/app/db/repositories/models.py` (`Campaign`, `Platform` enum, `PublishedPost`).
Content fields today: `x_post`, `linkedin_post`, `instagram_caption`, `facebook_post`, `threads_post`, single shared `image_url`, `image_alt`. No `post_type`/`media_type`, no `video_url`, no multi-media.

## B. Target endpoints and flows per new format

### Instagram (Graph v25.0, container-then-publish)
- Carousel: create N child containers (`is_carousel_item=true`), then a parent container with `media_type=CAROUSEL` and `children`, then `/media_publish`.
- Story (image/video): `POST /media` with `media_type=STORIES`, then publish.
- Reel: `POST /media` with `media_type=REELS` and a public `video_url` (9:16, 5 to 90s, H.264/HEVC), poll container until FINISHED, then `/media_publish`.
- Note: a published Reel reports `media_type=VIDEO`; request `media_product_type` to distinguish. Same for Stories.

### Facebook Page (Graph v25.0)
- Reel: `POST /{page-id}/video_reels`, 3-phase (`upload_phase=start` returns video_id, upload to `rupload.facebook.com`, `upload_phase=finish&video_state=PUBLISHED`). Scheduling via `video_state=SCHEDULED` plus `scheduled_publish_time` (10 min to 29 days out).
- Story: `POST /{page-id}/photo_stories` (image) or `/{page-id}/video_stories` (video, upload-session mechanics).
- Since June 2025 all API-published Facebook video is a Reel; no plain-video option.
- Note: Facebook offers native scheduling (`video_state=SCHEDULED`, `scheduled_publish_time`). The architecture spine (AD-10) does NOT use platform-native scheduling; all scheduling goes through APScheduler. Do not wire FB native scheduling.

### X (API v2)
- Poll and Thread: pure JSON on `POST /2/tweets` (poll options; thread via `reply.in_reply_to_tweet_id` chaining). No media scope needed beyond `tweet.write`.
- Multi-image and video: existing chunked `/2/media/upload` (INIT/APPEND/FINALIZE), attach multiple `media_ids`. Video needs processing-status poll before attaching.
- Video limits: default up to 20 min / 8GB; Premium higher. Requires `media.write` (already held) and a paid API tier for volume/video.

### LinkedIn (202602)
- Multi-image: MultiImage API (non-sponsored).
- Document/PDF (carousel workaround): Documents/`rest/posts` with a document reference. Organic native carousel is sponsored-only (blocked).
- Poll: Poll API (non-sponsored).
- Native video: video upload then `rest/posts` with video reference.
- Article: `rest/posts` article fields; API will not scrape a URL, so title/thumbnail/description must be supplied.
- Org page publishing requires Community Management API Standard tier.

### Threads (v1.0)
- Video and carousel via the threads container flow with appropriate media types.

## C. Permission matrix (current scopes vs format needs)

No new OAuth scopes needed. Current scopes (from `frontend/app/api/auth/*/route.ts`):

| Platform | Current scopes | Covers new formats? |
|---|---|---|
| X | `tweet.read tweet.write users.read media.write offline.access` | Yes. `media.write` covers video; `tweet.write` covers polls/threads. |
| LinkedIn (personal) | `r_basicprofile w_member_social r_member_postAnalytics` | Yes. `w_member_social` covers all personal formats. |
| LinkedIn (org) | `+ rw_organization_admin w_organization_social` (behind `NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED`) | Yes for scope; gated by Community Management Standard tier. |
| Meta | `instagram_basic instagram_content_publish pages_show_list pages_read_engagement pages_manage_posts threads_basic threads_content_publish` (via `config_id`) | Yes. `instagram_content_publish` covers Reels/Stories/Carousel; `pages_manage_posts` covers FB Reels/Stories. |
| Threads (separate app) | `threads_basic threads_content_publish threads_manage_insights` | Yes. |

Real gates (not scopes): X paid tier (video); LinkedIn Community Management Standard (org); Instagram Business account (not Creator); LinkedIn Advertising API for sponsored carousel (avoided).

## D. Music and licensing (why "add trending music" is impossible via API)

- No platform API attaches library/trending music at publish. Audio must be baked into the video file before upload.
- Meta exposes an Instagram Audio API for search/identify only (gated), not attach-at-publish.
- Business accounts limited to Meta Sound Collection or independently licensed audio, even in-app.
- Copyright detection can silently mute API-published video carrying unlicensed audio.
- Implication: "add music" is a Video Assembly (FR-15/FR-16) feature upstream of publishing, not a publishing feature.

## E. Data model change (FR-1, FR-2, FR-3)

Needs a `post_type`/`media_type` concept per platform destination, a multi-media set (ordered) replacing single `image_url`, and a `video_url` plus metadata. Delivered via Alembic CLI migration (never hand-written revision ID). Existing single-image Campaigns migrate to a single-item media set.

## F. Options considered (for architecture)

- **Video assembly (OQ-1):** (a) server-side render from generated images plus audio (ffmpeg-style), (b) third-party video assembly service, (c) generation-provider video. Decision deferred to architecture; this is the Phase 3 gate and the largest cost/complexity driver.
- **LinkedIn carousel:** organic native carousel rejected (sponsored-only via API); Document/PDF chosen as the equivalent user outcome without Advertising API access.
