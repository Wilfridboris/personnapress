# Epic 32 Context: TikTok and YouTube Shorts Publishing

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Add TikTok (format `video`) and YouTube (format `short`) as two new publishing destinations on top of the existing video foundation (video constraint-map, Video Asset, durable publish job). Users connect an account per Client, approve a Campaign, and post the same vertical video or exported clip there with copy in the Client's voice. Code is built and tested against mocked APIs; going live also needs developer apps and platform approvals that only the owner can obtain.

## Stories

- Story 32.1: Add TikTok and YouTube as platforms
- Story 32.2: Connect a TikTok account
- Story 32.3: Publish a video to TikTok
- Story 32.4: Connect a YouTube channel
- Story 32.5: Publish a YouTube Short
- Story 32.6: Approval Gate preview and clip pre-selection for TikTok and YouTube

## Requirements & Constraints

- **Verify before building.** OAuth scopes, upload flow, video limits, rate and quota limits, and audit rules must be checked against current official documentation and recorded with sources before any publisher work.
- **Existing platforms are unaffected.** Adding the enum values needs a migration (CLI-generated); `short` is a new post format value, `video` already exists.
- **Missing app credentials are a normal state.** The connection card reads as not yet available, with no broken flow.
- **Connections:** tokens encrypted per Client with the existing token encryption, automatic refresh, and disconnect that revokes access. TikTok uses PKCE and state. YouTube requests only the verified upload scope and shows the channel name.
- **TikTok posting:** the required creator-facing controls (privacy level, interaction settings, disclosure) are shown in the composer and validated before publish. Restrictions on an unaudited app appear as a clear notice, not a failure.
- **YouTube posting:** sets title, description, and privacy status; captures video id and permalink. Duration and aspect are enforced before publish. Quota exhaustion fails the leg with its own distinct reason and can be retried later.
- **Nothing publishes without approval.** Tenant isolation applies to every table, route, and storage path. No token or upload URL may appear in logs, metrics, or stored progress.
- **AI drafting** keeps Anthropic and Gemini parity and stays within each platform's text limits.

Platform facts recorded so far (re-verify in 32.1):

| | TikTok video | YouTube Short |
| --- | --- | --- |
| Length | up to 10 min; a creator may be limited to 3 or 5 | up to 3 min |
| Shape | aspect not documented; 360 to 4096 px a side | square or vertical |
| Size | 4 GB | 256 GB |
| Files | MP4, WEBM, MOV; H.264, H.265, VP8, VP9; 23 to 60 fps | `video/*`; containers, codecs, dimensions not documented |
| Upload | file chunks of 5 to 64 MB; pull by URL needs a verified domain | resumable `videos.insert`; no Shorts flag, length and shape decide |
| Scope | `video.publish` | `youtube.upload` |
| Limits | status check 30 per minute; until audited, posts are private and at most 5 people can post in 24 hours | 100 uploads per day |

Open questions:

- Are uploads from an unverified Google project forced private? The sources seen so far conflict.
- Does the upload scope alone allow reading the channel name and the processing status? If not, the "upload scope only" rule conflicts with showing the channel name and needs a decision.
- How should the undocumented limits in the table be filled, so the constraint entries count as complete?

## Technical Decisions

- **Shared publisher template first.** The binding rule from the scaling epic (Story 33.0): the common sequence (lock the leg, stamp an already recorded post, validate, resolve media, build fingerprinted steps, run the resumable engine, capture the result, map errors) lives in one template, with one routing table keyed by platform and post format used by both dispatch paths. Publisher modules are split by platform. Each new publisher is only a plan, thin integration calls, and an error mapping, registered in that table, never a copy of the sequence. As of 2026-12-30 Story 33.0 is still in the backlog.
- **One constraint-map.** All video limits live there; validators, exports, and the UI read it and never hardcode values. Planned TikTok and YouTube entries exist but are incomplete and not selectable; complete and promote them. An incomplete entry blocks the format.
- **Push upload recipe.** Plan steps: open session, chunked upload, finalize if the platform needs it, processing wait, then the post step. TikTok adds a creator-info query before the session. Use the existing chunk helper (offset protocol available for resumable sessions) and processing-wait steps; never add a second engine or hold a worker for minutes. A step cannot be non-idempotent and also a chunked upload or processing wait; this matters where the upload itself creates the post.
- **Resume and timeouts.** Progress is recorded in `publish_progress` so a retry resumes without double posting. Waits are bounded per platform; a timeout fails the leg with a distinct reason and never leaves it pending.
- **Layering.** Integration functions make one external call and return the typed step result. Orchestration, decryption, status, and permalink capture belong to the publishing service. APScheduler is the only scheduler; do not use native platform scheduling.
- **Content shapes** for each format come from the versioned schema registry. New fields (title, description, privacy, TikTok controls) are registry changes, not ad-hoc keys.
- **In-flight guard.** Any new route that changes a leg or its media must call the shared in-flight refusal before writing. Fire-time validation and format-switch cleanup apply to the new formats too.
- **No media processing on the API host.** Videos are finished files supplied by the user or exported from a clip.
- **Storage reality.** Uploads are currently capped at 50 MB by the storage plan, far below both platforms' limits.

## UX & Interaction Patterns

- The Approval Gate shows a 9:16 video preview using the existing player and format preview: caption for TikTok, title and description for YouTube. The player never autoplays.
- Publishing status uses the existing single status line per leg, with text (not color alone) and `aria-live="polite"`.
- Paper Style, WCAG AA, 44px touch targets, installed icon library only, no emoji, no em-dash or double-dash in copy, reduced motion respected. Visible brand name is PersonPress.
- Any AI-content or disclosure setting is the user's own choice, off by default, and never set by the product itself.

## Cross-Story Dependencies

- Story 33.0 comes before the publishers (32.3, 32.5). Story 32.1 comes before everything else in this epic.
- Agreed order: YouTube first (32.1, 32.4, 32.5, YouTube part of 32.6), then TikTok (32.2, 32.3, TikTok part of 32.6).
- 32.2 enables 32.3, and 32.4 enables 32.5. 32.6 builds on the Epic 29 previews and the clip-to-Campaign flow, which picks up newly registered publishable video formats at run time.
- Owner actions outside the code: a Google Cloud project with the YouTube Data API, consent screen verification, and quota; a TikTok developer app with Content Posting API access. TikTok's audit needs a working posting screen first. Live checks on real accounts follow.
