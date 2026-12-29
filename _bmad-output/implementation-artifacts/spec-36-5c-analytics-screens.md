---
title: 'Analytics shows every format'
type: 'feature'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md', '{project-root}/_bmad-output/implementation-artifacts/spec-36-5b-metrics-per-format.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** The Analytics page names only a platform, speaks of LinkedIn in messages about every platform, and has no place for watch time or Stories.

**Approach:** Each row says its format, shows the numbers that format has, and explains a missing number in words that fit its platform.

## Boundaries & Constraints

**Always:** Load the `bmad-agent-ux-designer` (Sally) and `frontend-design:frontend-design` skills before writing any UI; the existing kit is the design of record. For any chart or number tile, also load `dataviz`. A number a platform does not give is left out or explained, never shown as 0. Works on a phone and by keyboard.

**Ask First:** nothing.

**Never:** No new charts, filters or date ranges. No API call in a server component. No em-dashes, double dashes or emojis in copy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Any post | `post_format` | "Instagram Reel", "LinkedIn Document" beside the icon | Unknown format: platform only |
| Reel or video | Average watch time given | "4.2 s average watch time" | Absent: left out |
| Story | Under 24 h | Replies instead of comments; likes only if the platform gives them | N/A |
| Story over | Over 24 h | "Ended" instead of a live link; last numbers stay | No numbers: "This Story ended before its numbers were ready.", with the cause and a reconnect link when the last reading failed on the connection |
| Trial Reel | Post content says trial | "Trial" next to the format | N/A |
| Permission missing | Any platform | Names that platform, with a link to reconnect it, and one alert for the platform above the totals | Story over or post past 90 days: no link, "These are the last numbers" |
| Not connected | `not_connected` | "Threads is not connected, so PersonPress cannot read the numbers of this post." with "Connect Threads". No alert above the totals: somebody disconnected it | N/A |
| Facebook Reel refused | `reel_stats_unsupported` | "Facebook does not share numbers for this Reel with PersonPress." No reconnect link | N/A |
| X post | Published | Not in the list. Under it: "X posts are not in this list. PersonPress does not show their numbers yet." | N/A |
| No posts | New Client | Text that fits all platforms, not only Meta | N/A |
| Old numbers, new problem | Numbers and a reason | Numbers shown, reason as a note in words that fit beside numbers | N/A |
| One request fails | Totals or posts | The other half stays, with "Try again" for the one that failed | Refresh fails: old numbers stay, "The latest numbers did not load." |

</frozen-after-approval>

## Code Map

- `frontend/app/(app)/analytics/AnalyticsDashboard.tsx` -- empty state says "Publish a post to Meta"
- `frontend/components/analytics/{PostMetricsTable,MetricsSummaryCards,PlatformUnavailableState}.tsx` -- `REASON_COPY` names LinkedIn everywhere; out-of-date footnote at the end of the table
- `frontend/hooks/usePostMetrics.ts` -- types; `frontend/lib/formatHint.ts:12` -- `FORMAT_LABELS`
- New from 36-5a: reasons `org_total_only`, `post_stats_unsupported`, `post_unknown` (published, but we have no id or time of the post) and `too_old` (older than 90 days, never read); the last two never go away. `freshest_captured_at` and `captured_at` are now the newest reading with numbers; `last_checked_at` (summary, list and each post) is the newest of all. `no_data_yet` now also comes from Meta
- Tests: `frontend/__tests__/components/analytics/{AnalyticsDashboard,PlatformUnavailableState,PostMetricsTable}.test.tsx`

## Tasks & Acceptance

**Execution:**
- [x] the files above -- rows, notes, reasons for every code the API can return
- [x] tests -- every matrix row, and a test that each reason code has its own text

**Acceptance Criteria:**
- Given a Client with a feed post, a Reel and a Story, then the page shows three rows, each with its format and only the numbers it has.

## Design Notes

- **Reasons are visible text** under the title of the post, no longer behind an info button: the popup was cut off inside the scrolling table and was the only explanation. Words and rules are in `frontend/lib/postMetrics.ts`. `backend/tests/test_metric_reason_parity.py` reads the codes from the backend source and fails when one has no text, or when the page and `FIXED_BY_RECONNECT` disagree.
- **Beside numbers** every reason has its own text (`beside`, required by the type), because "no numbers" would be wrong there. Numbers of an earlier reading get their date. A Facebook Reel without impressions says only that, whatever the reason, unless a reconnect is needed.
- **No new numbers any more:** once a Story is over or a post is past 90 days, the page asks for no reconnect. The reasons that wait or need a connection become "These are the last numbers".
- **Connection problems** are said once for each platform in an alert above the totals. The rows stay calm: grey icon, the sentence and the link.
- **Phone and tablet:** below 1280 px the table becomes one block per post. The table roles are written out, and an empty cell is never `display: none`, so a screen reader hears each number under its own header. A post with numbers keeps the empty place of a missing one.
- **Missing numbers** are left out: no "N/A", dash or 0. "Not given" shows only where the people reached or the watch time would stand alone under Impressions. Engagements lower than their parts are left out.
- **Time** moves on every minute on an open page (`hooks/useNow.ts`), so "10 minutes ago" and "Ended" stay true.
- **Best post** comes first and is twice as wide. The fields of the end of 36-5 (`campaign_id`, `trial`, `published_at` of the best post, `posts_total`, `posts_with_impressions`, `last_reason`) may be absent for the moment of a release.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/components/analytics` -- expected: all pass

## Suggested Review Order

**Screens**

- One row per post, with its format
  [`PostMetricsTable.tsx:235`](../../frontend/components/analytics/PostMetricsTable.tsx#L235)

- The totals
  [`MetricsSummaryCards.tsx:67`](../../frontend/components/analytics/MetricsSummaryCards.tsx#L67)

**Tests**

- Table
  [`PostMetricsTable.test.tsx:1`](../../frontend/__tests__/components/analytics/PostMetricsTable.test.tsx#L1)
