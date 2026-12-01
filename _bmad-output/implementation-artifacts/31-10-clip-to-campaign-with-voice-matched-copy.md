---
title: 'Story 31.10: Clip to Campaign with voice-matched copy'
type: 'feature'
created: '2026-12-01'
status: 'done'
review_loop_iteration: 1
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-31-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-29-context.md'
warnings: ['oversized', 'multiple-goals']
deferred:
  - 'Selection rules composed from shared primitives, not one extracted service (see deferred-work.md)'
  - 'No Postgres-backed tests for lock, FK and guarded writes (no harness)'
  - '27.7 guarded update JSONB cast to verify'
---

# Story 31.10: Clip to Campaign with voice-matched copy

## Intent

An exported, fresh clip becomes a normal pending social-only Campaign in one action: the export is copied into the Campaign as a ready Video Asset, each connected platform with a publishable video format the clip fits gets that format and the video, and the platform post texts are drafted from the clip's transcript in the Client voice by a durable job through the existing social generation path. Nothing publishes without approval.

## Acceptance Criteria

- Given an exported, non-stale clip not in a Campaign, when the user chooses Create Campaign, then a pending social-only Campaign is created with the clip's video attached, and every connected platform with a publishable video format the video fits has that format selected with the video (Reel before Video before Story), the others listed with plain reasons.
- Given a clip that is not exported, stale, discarded, or already in a Campaign, when Create Campaign is requested, then the server answers 409 with a plain message (with the Campaign id when linked) and creates nothing.
- Given two clicks at once, when both requests run, then the clip row lock lets one create the Campaign and the other gets the 409 with that id.
- Given a storage or database failure at any point, when creation stops, then no Campaign row and no copied object remain.
- Given the created Campaign, when the copy job runs, then every platform text is drafted from the clip transcript with the Brand Voice Profile through the same prompt path for Anthropic and Gemini, within the hard limits, with no em dash or double hyphen, written only where the text is still empty (columns) or still the seed (video legs).
- Given a failed draft, when the Campaign is opened, then it is usable with empty text and offers "Write the post text".
- Given a clip in a Campaign, when the export panel shows, then it offers Open Campaign instead of Create Campaign; the Campaign page shows "Made from a clip" and links to the recording only when the Clips route exists.

## Code Map

- `backend/alembic/versions/20261201_0010_e7b2c4a91d30_clip_campaign_origin.py` (migration `e7b2c4a91d30`, down `d48f16ca405d`)
- `backend/app/services/clipping/clip_campaign.py` (plan, checks, create)
- `backend/app/services/clipping/clip_copy.py`, `backend/app/workers/clip_copy.py` (copy job)
- `backend/app/routers/clips.py` (GET/POST `.../clips/{clip_id}/campaign`), `backend/app/routers/campaigns.py` (retry, approve/regenerate/revoice guards)
- `backend/app/integrations/generation_prompts.py` (`SOURCE_MODE_CLIP_TRANSCRIPT`, `build_clip_source_text`, `apply_source_mode`, `scrub_dashes`), `anthropic_client.py`, `gemini.py` (`source_mode`)
- `backend/app/schemas/campaign.py` (`CampaignOrigin`), `backend/app/schemas/clip.py`, `backend/app/db/repositories/models.py`
- `frontend/lib/clipping/campaignApi.ts`, `frontend/components/clipping/export/ClipCampaignAction.tsx`, `ClipExportPanel.tsx`
- `frontend/lib/routes.ts`, `frontend/components/campaigns/CampaignOriginNote.tsx`, `app/(app)/campaigns/[id]/page.tsx`, `components/campaigns/CampaignList.tsx`, `lib/types.ts`, `lib/api.ts`

## Design Notes

See "Decisions and API Surface (Story 31.10)" in `epic-31-context.md`. Decisions made unattended: a Campaign is refused when no connected platform takes the video (`NO_VIDEO_PLATFORM`); skipped platforms still get their text as feed posts and the confirm step says so; the campaign-count gate runs after the storage copy so the subscription row lock never spans a network call; approve waits for the copy job; regenerate and revoice are refused for clip Campaigns; the recording link is hidden until Story 31.12 sets `CLIPS_ROUTES_AVAILABLE`.

## Tasks & Acceptance

- [x] Migration, model and schema origin; clip video FK
- [x] Service and routes with every refusal, lock, gates, failure cleanup
- [x] Copy job with source mode, provider parity, guarded writes, dedup, claim, retry route
- [x] Export panel action and Campaign origin note
- [x] Review (two parallel reviewers); all findings fixed or deferred with reason

## Spec Change Log

- Review: leg caption guard compared a doubly encoded JSON string (fixed: dict compare); campaign-count lock moved after the copy; regenerate/revoice/approve guards; retry dedup lock, atomic job claim, stale job failed; empty plan refused; in-flight legs skipped; clip `updated_at`; cancel cleanup; meta `etag`/`mime_type`; dash scrubbing spacing; `NOTHING_TO_DRAFT`; frontend focus management, server clip merge, retry status and resync, no needless refresh, single stale message.

## Auto Run Result

Status: done
Tests: backend, frontend vitest, tsc and production build green (numbers in the commit report).
