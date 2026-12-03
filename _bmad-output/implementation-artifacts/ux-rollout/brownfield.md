# Brownfield facts for the UX rollout

Code state on `feat/rich-media-publishing` at 2026-12-03 that changes how stories are planned. Paths relative to `frontend/` unless they start with `backend/`. Line numbers are pointers, not contracts.

## Kit and tokens
- `components/ui/` holds: `Button`, `Card`, `ConfirmModal`, `Input`, `Modal`, `PlatformIcon`, `Skeleton`, `StatusBadge`, `SubscriptionStatusBadge`, `TagChip`, `Toast`, `BlogHtmlRenderer`, `index.ts`. None of `EmptyState`, `PageHeader`, `Field`, `InlineAlert`, `ChoiceGroup`, `NumberStepper`, `Tooltip`, `Disclosure`, `SaveStatus`, `MediaThumb` exist yet.
- `lib/status.ts` does not exist. Status labels live in each page (`ApprovalGateClient.tsx:28-35`, `blog-list.tsx:22-37`, `RoadmapListClient.tsx:10-19`, `ClipReviewList.tsx:19-21`).
- Only `app/(app)/clients/loading.tsx` exists; no section has `error.tsx`.
- `components/ui/Toast.tsx` already splits assertive errors from polite toasts and pauses on hover and focus (kit 4.8).
- `FormatSelector.tsx` already uses roving tabindex with arrows moving focus only; `ChoiceGroup` generalises it.

## Navigation
- `components/layout/nav-items.ts` lists Dashboard, Clients, Plan My Week (`CalendarDays`), Calendar, Analytics; Account uses the `Settings` icon. `sidebar.tsx` and `MobileDrawer.tsx` add "My Blog", "Connections" and "Clips" by hand.
- `ClientDetailTabs.tsx` has two tabs: "Profile & Voice" and "Connections".
- Routes that exist: `/campaigns`, `/campaigns/new`, `/campaigns/[id]`, `/articles`, `/articles/[id]`, `/calendar`, `/roadmap`, `/roadmap/new`, `/roadmap/[id]`, `/clients`, `/clients/new`, `/clients/[id]` (with `clips`, `connections`, `voice`), `/account`, `/account/support`. `/settings` is already removed. `/campaigns/new/media` does not exist.

## Account and auth
- Password reset, forgot password and verify email pages exist (`app/(auth)/`); section 1 item 1 is done.
- `/account#choose-plan` is shipped (`AccountClient.tsx:160-166`). No `#profile` or `#billing` sections exist.
- Backend `routers/account.py` has `GET /me`, `POST /delete`, `GET /export`. There is no authenticated change-password endpoint (only `forgot-password` and `reset-password` in `routers/auth.py`).

## Campaign data
- `Campaign` (`backend/app/db/repositories/models.py`) has `origin` (JSONB; clip origin shape `{"type": "clip", "clip_id", "recording_id", "title", "copy_job_id"}`), `roadmap_id`, `campaign_type` (`blog_full` default), `scheduled_at`, `updated_at`. There is no `published_at` on Campaign; publish times live in `published_posts.published_at` and publish jobs.
- A Content source ("From notes", "From media", "From a clip", "Plan My Week") can be derived from `origin` and `roadmap_id`; "From media" needs a new `origin.type` value, not a column.
- `hooks/useCalendarCampaigns.ts:14` requests `per_page: 100`, silently capping the Calendar; it places published Campaigns by `updated_at`.
- Readiness per post comes from the backend `validation` on each post (`backend/app/routers/campaigns.py:1080-1091`); format limits from `backend/app/services/video_constraints.py` and `platform_limits.py`; publishable formats from `post_formats.py:PUBLISHABLE_FORMATS_BY_PLATFORM`.

## Deferred items folded in
- Calendar (deferred-work, UX item 18): place published Campaigns by real publish time (new `published_at` on the Campaign response, from publish jobs or `published_posts`), show `pending_approval` and `partially_published` Campaigns in a separate "Waiting for review" list, remove the 100-item cap.
- Calendar accessibility (deferred-work): entry `aria-label` must name the platforms ("Published to X, Threads"); `PlatformIcon` is `aria-hidden`.
- LinkedIn org posting (deferred-work): the sign-in route still gates org scopes on `NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED` and backend `LINKEDIN_ORG_POSTING_ENABLED`; the connection-card story must show the Company Page option only when both allow it.
