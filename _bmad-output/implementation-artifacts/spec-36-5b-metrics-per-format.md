---
title: 'Each post format is asked for the numbers it has'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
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
- `backend/app/workers/analytics.py:43` -- `CADENCE`; `is_due` 56 (a 60-minute interval really means 90); sweep every 30 min in `scheduler/scheduler.py`; Stories use 20 min. Since 36-5a `CADENCE_BY_FORMAT` takes a list for one format, and the sweep stops after its last bucket: put the Story there
- Tests: `backend/tests/test_meta_metrics.py` (636, 707, 796), `test_linkedin_metrics.py` (374, 646)

## Tasks & Acceptance

**Execution:**
- [x] a metric table module used by both metrics files -- core, optional, endpoint, column mapping (plays and views to `impressions`)
- [x] fallback, reasons (`metric_unsupported`, `not_enough_viewers`, `story_ended`, `post_stats_unsupported`, `reel_stats_unsupported`), Story cadence
- [x] `docs/meta-app-setup-and-approval.md` -- which permission each number needs: `instagram_manage_insights`, `read_insights`; and that `pages_manage_engagement` is not requested, with what is lost without it
- [x] tests -- every matrix row, asserting the exact requested names

**Acceptance Criteria:**
- Given Meta retires one optional number, then every other number of that post is still stored.

## Design Notes

Docs read 2026-12-28: Instagram media insights, Facebook insights and video_insights, Threads insights, LinkedIn member video statistics (202611). Left out on purpose: `post_impressions_unique` on Reels (retired June 2026) and `navigation` (needs a breakdown).

- **The table:** `backend/app/integrations/metric_table.py`. LinkedIn has the same numbers for every format, so its three lists are by who posted: page, member, member video. A column is made of groups of numbers: the first group that was given is added up.
- **After a refusal:** one more call with the core list. Then the optional numbers, and a core list that is refused too, are asked for one by one, so one retired number costs only itself. What was refused is left out for 24 hours, in this process: per platform, format and number; per post when a post gives nothing at all; per connection for the numbers of Facebook Reels. `raw._refused` names it.
- **Code 100** is general. It is a retired number only when Meta's message speaks of a metric; otherwise the reason is `unknown`. Subcode 33 is no such object. Subcode 2108006 is a post older than the business account: Meta's reference has no entry, other documentation says such posts never get numbers, so it is `post_stats_unsupported`.
- **Partial readings:** a sum with a part missing for a passing reason (rate limit, server error, no answer) is null, so the last full sum stays. A part that is refused for good is left out. Every partial reading has a reason: `unknown`, or `no_data_yet` when Meta left the number out of a good answer (its documentation says it does that instead of answering 0).
- **Passing troubles** are stored as a reading with `raw._temporary`, also when there was no answer at all. The sweep does not count them for the cadence; the post rests `min(interval, max(50 min, interval / 24))`. A rate limit ends that Client's batch for the platform.
- **Reconnect:** a reading with `token_expired`, `permission_missing`, `scope_missing`, `member_scope_missing`, `consent_revoked` or `not_connected` stops counting once `platform_connections.updated_at` is newer. That column changes only when credentials are stored.
- **`not_connected`** is made when the numbers are read, if there is no connection. The sweep stores it when a connection is there but cannot be read, such as a LinkedIn page without its id.
- **Which are optional, where the matrix does not say:** `total_interactions` on a Story, views and reach on a Facebook post, `post_total_media_view_unique` on a Facebook Story, `post_video_avg_time_watched` on a Facebook Reel.
- **Reach is never stored as views** any more, now that it has its own column.
- **Facebook periods:** asked with `period=lifetime`; an item of another period is ignored.
- **Zero:** a 0 that the platform gives is stored as 0. Null means "not given".
- **Engagements of Instagram Stories and Reels:** `total_interactions`, else the sum of the parts. Meta answers 0 replies for every Story made in Europe or Japan, so 0 is stored as null.
- **Small Stories:** Meta refuses the call when any value is below 5, so views and reach are asked for alone. The reason `not_enough_viewers` stands beside them.
- **Facebook Stories** never have engagements, and do not lower the engagement rate: it counts only posts that have both numbers.
- **Facebook Reel:** when its insights are refused or empty, the likes and comments of the video itself are read. The documentation lists no field with views. After a refusal the reason is `reel_stats_unsupported`, beside the numbers too. `COMMENT` and `SHARE` of `post_video_social_actions` fill the two columns when Meta sends a map.
- **Comments:** `comments.limit(0).summary(true)`, and only counts are kept in `raw`. Migration `01ec99fa7a64` and the first sweep remove the texts that the old release stored.
- **Threads `shares`** is added to `reposts` in the shares column and in the engagements.
- **LinkedIn:** a failing number of a member post costs only the columns it is part of. A failing video call costs only the average watch time. A play counts from 2 seconds on and the watch time includes loops, so the average can be longer than the video. A negative like count is not stored.
- **Watch time of an Instagram Reel** stays in `raw` when it is below 100 or far from total watch time divided by views.
- **`story_ended`** is made when the numbers are read, not stored. It is the reason of every Story without numbers after 24 hours, except `post_unknown`. `last_reason` then has the reason of the last reading, unless a reconnect has fixed it since. The sweep stops 10 minutes before the 24 hours are over.
- **Names and marks of a post:** the title comes from `campaign_list_title`, as everywhere else. `trial` comes from the stored content (36-8a). The best post has engagements above 0; a tie goes to the newer one.
- **Error reports:** once a day per platform, format and number, with only names, the code and the position. No frame variables go to Sentry (`include_local_variables=False`), the handlers log the type and place of an error and nothing else, and every request with a token in its address is hidden from Sentry.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests -k "metrics or analytics"` -- expected: all pass
- With `TEST_POSTGRES_URL` set to a migrated, disposable database: `tests/db/test_post_metrics_postgres.py` -- expected: all pass

## Suggested Review Order

**One table**

- What each platform and format can report
  [`metric_table.py:264`](../../backend/app/integrations/metric_table.py#L264)

- A refused number is not a zero
  [`metric_table.py:301`](../../backend/app/integrations/metric_table.py#L301)

- Reading Meta
  [`meta_metrics.py:145`](../../backend/app/integrations/meta_metrics.py#L145)

**Tests**

- Per format
  [`test_metrics_per_format.py:147`](../../backend/tests/test_metrics_per_format.py#L147)
