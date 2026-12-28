---
title: 'Each post format is asked for the numbers it has'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-5a-metrics-on-every-post.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Each platform is asked for one fixed list of numbers. One number a format does not have makes the whole call fail, so a Story or a Reel would show nothing.

**Approach:** One table, keyed by platform and format, holds a core list and an optional list. When a platform refuses a number, the call is made once more with the core list only.

## Boundaries & Constraints

**Always:** Every refusal becomes a reason the screen can explain. Stories are read on every sweep for 24 hours, then never again. Counts that a platform does not give are null, never 0. A refused number is reported to Sentry once per kind, without tokens or post text.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** No new permission is requested. The app has `instagram_manage_insights` and `read_insights`; Boris decided on 2026-12-28 not to ask for `pages_manage_engagement`, which Meta lists for the Reel edge, so a refusal there is expected and must not tell the customer to reconnect. No X metrics. No LinkedIn `videoAnalytics` (needs a permission we do not have). No call to a real account.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Instagram feed, carousel | Published | `views,reach,likes,comments,saved,shares` | Core only on refusal |
| Instagram Reel | Published | The same plus `total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time` as optional | Core only on refusal |
| Instagram Story | Under 24 h old | `views,reach,replies,shares,total_interactions`; replies stored as comments | Code 10 with "Not enough viewers": `not_enough_viewers` |
| Story over | Over 24 h old | Not read; last numbers stay | `story_ended` when there are none |
| Facebook post, multi-image | Published | `post_media_view`, reach from `post_total_media_view_unique` | Core only on refusal |
| Facebook Reel | Video id | `/{video_id}/video_insights`: `blue_reels_play_count`, average watch, likes and social actions (maps are summed) | Refused: read the video's own basic fields with `pages_read_engagement` when the docs list them (views, likes, comments); nothing there either: `reel_stats_unsupported` |
| Facebook Story | Published | Best effort | Plain reason |
| Threads, all formats | Published | `views,likes,replies,reposts,quotes`, `shares` optional | Core only on refusal |
| LinkedIn member video | Setting on, `post_format='video'` | Watch time divided by plays | Never called for other formats |
| Invalid metric, code 100 | Any | Retry once with core, then `metric_unsupported` | Not `no_data_yet` |
| Watch time under 100 | Instagram | Kept in raw, not shown: Meta does not state the unit | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/integrations/meta_metrics.py` -- set at 83, `_ig_unavailable_reason` 426 (code 100 reads as `no_data_yet`, code 10 as `permission_missing`), out-of-date "speculative" comments
- `backend/app/integrations/linkedin_metrics.py`; `backend/app/core/config.py:123` -- `LINKEDIN_MEMBER_METRICS_ENABLED`
- `backend/app/workers/analytics.py:43` -- `CADENCE`; `is_due` 56 (a 60-minute interval really means 90); sweep every 30 min in `scheduler/scheduler.py`; Stories use 20 min
- Tests: `backend/tests/test_meta_metrics.py` (636, 707, 796), `test_linkedin_metrics.py` (374, 646)

## Tasks & Acceptance

**Execution:**
- [ ] a metric table module used by both metrics files -- core, optional, endpoint, column mapping (plays and views to `impressions`)
- [ ] fallback, reasons (`metric_unsupported`, `not_enough_viewers`, `story_ended`, `post_stats_unsupported`, `reel_stats_unsupported`), Story cadence
- [ ] `docs/meta-app-setup-and-approval.md` -- which permission each number needs: `instagram_manage_insights`, `read_insights`; and that `pages_manage_engagement` is not requested, with what is lost without it
- [ ] tests -- every matrix row, asserting the exact requested names

**Acceptance Criteria:**
- Given Meta retires one optional number, then every other number of that post is still stored.

## Design Notes

Docs read 2026-12-28: Instagram media insights, Facebook insights and video_insights, Threads insights, LinkedIn member video statistics (202611). Left out on purpose: `post_impressions_unique` on Reels (retired June 2026) and `navigation` (needs a breakdown).

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "metrics or analytics"` -- expected: all pass
