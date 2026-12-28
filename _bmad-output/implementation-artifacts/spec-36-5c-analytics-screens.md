---
title: 'Analytics shows every format'
type: 'feature'
created: '2026-12-28'
status: 'ready-for-dev'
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
| Reel or video | Average watch time given | "4.2 s average watch" | Absent: left out |
| Story | Under 24 h | Replies instead of comments, no likes | N/A |
| Story over | Over 24 h | "Ended" instead of a live link; last numbers stay | No numbers: "This Story ended before its numbers were ready." |
| Trial Reel | Post content says trial | "Trial" next to the format | N/A |
| Permission missing | Any platform | Names that platform, with a link to reconnect it | N/A |
| Facebook Reel refused | `reel_stats_unsupported` | "Facebook does not share numbers for this Reel with PersonPress." No reconnect link | N/A |
| X post | Published | "X does not give post numbers in PersonPress yet." | N/A |
| No posts | New Client | Text that fits all platforms, not only Meta | N/A |
| Old numbers, new problem | Numbers and a reason | Numbers shown, reason as a note | N/A |

</frozen-after-approval>

## Code Map

- `frontend/app/(app)/analytics/AnalyticsDashboard.tsx` -- empty state says "Publish a post to Meta"
- `frontend/components/analytics/{PostMetricsTable,MetricsSummaryCards,PlatformUnavailableState}.tsx` -- `REASON_COPY` names LinkedIn everywhere; out-of-date footnote at the end of the table
- `frontend/hooks/usePostMetrics.ts` -- types; `frontend/lib/formatHint.ts:12` -- `FORMAT_LABELS`
- Tests: `frontend/__tests__/components/analytics/{AnalyticsDashboard,PlatformUnavailableState,PostMetricsTable}.test.tsx`

## Tasks & Acceptance

**Execution:**
- [ ] the files above -- rows, notes, reasons for every code the API can return
- [ ] tests -- every matrix row, and a test that each reason code has its own text

**Acceptance Criteria:**
- Given a Client with a feed post, a Reel and a Story, then the page shows three rows, each with its format and only the numbers it has.

## Spec Change Log

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/components/analytics` -- expected: all pass
