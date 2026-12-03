---
title: 'One status set with lib/status.ts and a single StatusBadge'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: 'a0e3cab66e9714fdf18e3147f93e1cdb16756886'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
warnings: ['oversized']
deferred:
  - summary: >-
      Status text outside the story's file list is still hand-rolled and outside lib/status.ts.
    evidence: |-
      components/roadmap/PostCard.tsx has uppercase PUBLISHED and FAILED chips; components/calendar/ContentCalendar.tsx writes its own Published and Scheduled text; approval-panel.tsx has a ROW_STATUS_TEXT map; RetryPanel rows say Published. Pre-existing, not in s03's Files list; natural owners are the Plan My Week, Calendar and Campaign page stories.
    location: >-
      frontend/components/roadmap/PostCard.tsx, frontend/components/calendar/ContentCalendar.tsx, frontend/app/(app)/campaigns/[id]/approval-panel.tsx
    severity: medium
  - summary: >-
      The older "PR opened / View PR" link in approval-panel uses the PR address as href without an http(s) check.
    evidence: |-
      approval-panel.tsx around line 1624 renders <a href={prDisplayUrl}> unchecked; pre-existing. The new PullRequestLink checks the scheme, this older link does not.
    location: >-
      frontend/app/(app)/campaigns/[id]/approval-panel.tsx:1624
    severity: low
---

<intent-contract>

## Intent

**Problem:** Six status badge implementations (`components/ui/StatusBadge.tsx`, `SubscriptionStatusBadge.tsx`, local maps in `ApprovalGateClient.tsx`, `blog-list.tsx`, `RoadmapListClient.tsx`, the CampaignList "Generating" chip) use different words, uppercase labels and colours; an approved week plan reads "Scheduled", a failed Campaign reads "Generation Failed" in the badge.

**Approach:** Add `frontend/lib/status.ts` holding the Kit section 2 mapping tables (one per domain) and derive helpers, rebuild `components/ui/StatusBadge.tsx` to Kit 4.2 (`domain`, `status`, `size`, `detail`), delete `SubscriptionStatusBadge.tsx`, and migrate the story's file list onto them. `pr_open` stops being a status and becomes a "Pull request open" link.

## Boundaries & Constraints

**Always:**
- Labels, families and icons exactly as Kit 2.1 to 2.8 (sentence case, no uppercase, no tracking). Families: Act (`bg-highlighter`, 1px solid `border-ink`, `text-ink`), Moving (`bg-paper`, 1px **dashed** `border-ink`, `text-ink`, `Loader2` with `motion-safe:animate-spin`), Waiting (`bg-white`, solid ink border), Done (`bg-success text-white`), Problem (`bg-danger text-white`), Closed (transparent, `border-border`, `text-graphite`, line-through on the label only, except entries marked plain: post Not included, connection Not connected, subscription Canceled, recording Audio expired), Partly (`bg-white`, `border-danger`, `text-danger`, `TriangleAlert`). Sizes: `sm` 22px, `md` 26px tall, `px-2`, radius 2px, `text-label`, icons `size-3` and `aria-hidden`. Tokens only, no raw hex.
- `campaignDisplayStatus` first-match order of Kit 2.2: Writing (`generation_job_status` pending/in_progress) > Publishing (`isPublishJobOpen(publish_job)` from `lib/publishJob.ts`) > Failed > Partly published > Published > Rejected > Scheduled (approved and `publish_job.status === "scheduled"` or `scheduled_at` in the future; detail = formatted `scheduled_at`) > Approved > Needs review. It returns `{ key, detail? }`; helpers take an optional `now` for tests.
- `lib/status.ts` exports `STATUS_CONFIG` (the per-domain tables, the only `STATUS_CONFIG` in `frontend/` source), `statusLabel(domain, key)`, `StatusDomain`, `StatusFamily`, and helpers `campaignDisplayStatus`, `postDisplayStatus`, `planDisplayStatus`, `recordingDisplayStatus`, `subscriptionDisplayStatus`, `formatScheduledDetail`. Clip, export and connection tables exist for later stories; no page uses them here.
- The badge is a plain `span`: text always present, no `role="status"`, no live region; unknown keys render nothing.
- Scheduled detail format "Thu 18 Jun, 9:00 AM" (local time): rendered inside the badge after the label as ", {detail}". Trial label "Trial" with detail "N days left" ("1 day left", "ends today" at 0) from `billing_cycle_end`, matching `hooks/useSubscription.ts:useTrialDaysRemaining` rounding.
- Campaign page: the badge does not carry the reason; a `p` under the H1 does. Failed with no `publish_job`: "Writing failed. Delete this Campaign and start a new one from your notes." (replaces the page-level "Content generation failed" banner in `app/(app)/campaigns/[id]/page.tsx`, so it is said once). Failed with a `publish_job`: "Publishing failed. See what went wrong and retry below." when `error_details` parses, else "Publishing failed.".
- Keep all existing behaviour: optimistic `displayStatus`, Edit toggle, RetryPanel conditions, CampaignList filter values sent to the backend, row click, links.
- Copy rules: no em-dash, double-dash, emoji, exclamation marks; never "Draft" for articles.

**Block If:** none expected.

**Never:**
- Migrate clip, recording or connection badges (`ClipReviewList`, recording pages, `PlatformConnectionCard`): s41, s42, s32. No Content row redesign (s26), no backend change.
- Add a "Scheduled" filter option to CampaignList: the backend list filters only on stored `Campaign.status`, so a Scheduled filter would be wrong; s25 owns list filters. Filter labels and the real `partially_published` option change here.
- Change other copy owned by glossary stories ("Campaign approved" footer text, "This plan is already scheduled.", "Back to Campaigns", "Social Campaign" titles, "Facebook Page" in RetryPanel rows).
- Run `npm run build`; add dependencies or Framer Motion.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Writing | `generation_job_status: "in_progress"`, status `pending_approval` | key `writing`, Moving badge "Writing", dashed border, spinner `motion-safe:animate-spin` | Writing wins over every other rule |
| Publishing | `publish_job.status: "in_progress"`, status `failed` | `publishing` | Also when status failed and every error_details value is `already_publishing` |
| Scheduled | approved, `scheduled_at` tomorrow 09:00, no publish_job | `scheduled`, detail "Thu 18 Jun, 9:00 AM" form; badge text "Scheduled, ..." | Past `scheduled_at` and no scheduled job: `approved` |
| Scheduled by job | approved, `publish_job.status: "scheduled"`, `scheduled_at: null` | `scheduled`, no detail | |
| Week plan | `approved` / `ready` / `generating` / `pending` / `failed` | Approved / Needs review / Writing / Writing / Failed | Unknown status: badge renders nothing |
| Article | `hidden` / `published` | Hidden (Waiting, `EyeOff`) / Published (Done, `CircleCheck`) | |
| Subscription | trialing with end in 9 days; `trial_expired`; `past_due` | "Trial, 9 days left"; "Trial ended" (Problem); "Payment due" (Act) | Unparseable end date: "Trial" with no detail |
| Post | `{status:"pending", included:true, videoReady:false}`; `{included:false}` | Processing video; Not included (Closed, no line-through) | Otherwise inherits the Campaign key |
| Recording | `audio_uploading`, `transcription_failed`, `audio_expired` | Uploading, Failed, Audio expired (no line-through) | |

</intent-contract>

## Code Map

- `frontend/components/ui/StatusBadge.tsx` -- current: `status: CampaignStatus | "pr_open"`, uppercase labels. Exported from `components/ui/index.ts`. Importers: `CampaignList.tsx:10,179`, `ApprovalGateClient.tsx:19,200` (pr_open), `approval-panel.tsx:25,1422` (pr_open).
- `frontend/components/ui/SubscriptionStatusBadge.tsx` -- delete; only importer `app/(app)/account/AccountClient.tsx:13,82` (`PlanDetails`, casts `subscription.status`).
- `frontend/lib/publishJob.ts:isPublishJobOpen` -- reuse for the Publishing rule. `lib/types.ts`: `Campaign` (540: `generation_job_status`, `status`, `scheduled_at`, `publish_job?: {status, error_details}`), `RoadmapStatus` (404), `ArticleStatus` (786), `SubscriptionStatus` (1), `SubscriptionResponse.billing_cycle_end` (738).
- Backend facts: list response has `generation_job_status` and `scheduled_at` but no `publish_job`; detail response has `publish_job` but `generation_job_status` null, so ApprovalGateClient passes `generation_job_status: "in_progress"` when `jobIsActive`. Scheduled publish jobs use status `scheduled` (`backend/app/db/repositories/jobs.py:124`).
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx:28-35,122-125,197-216` -- local `STATUS_CONFIG`, "Publishing Failed" override, header badge span and pr_open badge. `displayStatus` is optimistic state set by `ApprovalPanel.onOptimisticStatus`.
- `frontend/app/(app)/campaigns/[id]/page.tsx:86,104-108` -- `isFailed` banner "Content generation failed..." to remove (reason line moves under the H1).
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx:1411,1422` -- `hasPrOpen && <StatusBadge status="pr_open" />` beside "Campaign approved"; becomes the PR link using `campaign.github_pr_url`.
- `frontend/app/(app)/blog/blog-list.tsx:22-37,58` -- local `StatusBadge` with raw hex; replace with kit badge, domain `article`.
- `frontend/components/roadmap/RoadmapListClient.tsx:11-21,100-112` -- local `STATUS_CONFIG`/`getStatusConfig`; replace with `planDisplayStatus`.
- `frontend/components/publishing/RetryPanel.tsx:92,135-137` -- header "Partially published"/"Publishing failed" in an uppercase h2; label from `statusLabel("campaign","partly_published")`, h2 sentence case (`text-sm font-medium text-ink`).
- `frontend/components/campaigns/CampaignList.tsx:17-24,168-181` -- `FILTER_OPTIONS` labels; the hand-built "Generating" chip (`role="status"`, aria-label "Campaign is being generated") plus `StatusBadge` become one `StatusBadge domain="campaign"` from `campaignDisplayStatus`.
- `frontend/app/(app)/account/PlanPickerClient.tsx:106-115` -- "Current trial" marker (uppercase mono); `AccountClient.tsx:311` renders it with `currentTier`. Add optional `trialEnded` prop; `AccountClient` passes `subscription.status === "trial_expired"`.
- Tests to update: `__tests__/components/campaigns/CampaignList.test.tsx` (105, 244-281, 365: "PENDING APPROVAL", "Generating", role status; note filter tab and badge both read "Needs review", so scope queries to the row strip), `__tests__/app/campaigns/ApprovalGateClient.test.tsx:422-452`, `__tests__/components/publishing/RetryPanel.test.tsx:230-259`, `__tests__/app/account/PlanPickerClient.test.tsx`. Vitest + jsdom, `@` alias to `frontend/`.

## Tasks & Acceptance

**Execution:**
- `frontend/lib/status.ts` -- new: tables and helpers per Boundaries and Matrix -- one mapping per object.
- `frontend/components/ui/StatusBadge.tsx` -- rewrite to Kit 4.2 props using `lib/status.ts`; family classes and icons as above -- one badge.
- `frontend/components/ui/SubscriptionStatusBadge.tsx` -- delete -- replaced.
- `frontend/components/campaigns/PullRequestLink.tsx` -- new: external `a` "Pull request open" (`target="_blank"`, `rel="noopener noreferrer"`, sr-only "(opens in a new tab)", underline, `text-label`) -- pr_open is a link, not a status.
- `frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- drop local map; badge from `campaignDisplayStatus({...campaign, status: displayStatus, generation_job_status})` with `size="md"` and detail; reason line under the H1; `PullRequestLink` -- Kit 2.2.
- `frontend/app/(app)/campaigns/[id]/page.tsx` -- remove the generation-failed banner -- reason said once.
- `frontend/app/(app)/campaigns/[id]/approval-panel.tsx` -- `PullRequestLink` replaces the pr_open badge; drop the `StatusBadge` import.
- `frontend/app/(app)/blog/blog-list.tsx`, `frontend/components/roadmap/RoadmapListClient.tsx`, `frontend/components/publishing/RetryPanel.tsx`, `frontend/components/campaigns/CampaignList.tsx`, `frontend/app/(app)/account/AccountClient.tsx`, `frontend/app/(app)/account/PlanPickerClient.tsx` -- migrate as in the Code Map; CampaignList filters: All, Needs review, Approved, Published, Partly published (`partially_published`), Failed, Rejected; PlanPickerClient marker reads "Trial ended" when `trialEnded`, both markers sentence case `text-label text-graphite`.
- `frontend/__tests__/lib/status.test.ts` -- every Matrix row, rule order, plain vs struck Closed, detail formatting, unknown keys.
- `frontend/__tests__/components/ui/StatusBadge.test.tsx` -- label, detail text, family classes (dashed for Moving), sizes, spinner `motion-safe:animate-spin`, no `role`, unknown key renders nothing.
- `frontend/__tests__/lib/status-migration.test.ts` -- source scan of `app`, `components`, `hooks`, `lib`: `STATUS_CONFIG` only in `lib/status.ts`; `SubscriptionStatusBadge` file gone and unreferenced; no "Draft" string in `app/(app)/blog`, `app/(app)/articles`, `components/blog` (build the searched identifiers from parts so the test file does not match itself).
- Existing tests listed in the Code Map -- update to the new labels and queries.

**Acceptance Criteria:**
- Given a Campaign with status approved and a future scheduled_at, when its badge renders on the Campaign page or Content list, then it reads "Scheduled" with the time as detail.
- Given a week plan with status approved, when listed, then it reads "Approved", never "Scheduled".
- Given an article with status hidden, when listed, then the badge reads "Hidden" and no string "Draft" exists in the article UI.
- Given grep for STATUS_CONFIG in frontend source, when run, then only `lib/status.ts` matches.
- Given a Campaign whose writing failed, when its page opens, then the badge reads "Failed" and the line under the title reads "Writing failed. Delete this Campaign and start a new one from your notes."
- Given an approved Campaign with a GitHub pull request, when its page renders, then a "Pull request open" link to the PR shows next to the badge.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 15 (high 1, medium 2, low 12)
- defer: 2 (high 0, medium 1, low 1)
- reject: 16 (high 0, medium 3, low 13)
- addressed_findings:
  - `[high]` `[patch]` Failed generation with a job id in the URL read "Writing" forever and hid the failure line: the in_progress override now skips failed Campaigns; tested.
  - `[medium]` `[patch]` Scheduled detail formatted on the server timezone could cause a hydration mismatch: detail renders only after hydration (`useSyncExternalStore`).
  - `[medium]` `[patch]` `PullRequestLink` put an unchecked backend URL in href: renders only http(s) URLs; new PullRequestLink tests.
  - `[low]` `[patch]` Pending post inheriting rejected or partly_published had no post entry: post `rejected` entry added, partly_published maps to post failed; tested.
  - `[low]` `[patch]` Scheduled job with a past `scheduled_at` showed a past time: detail dropped; tested.
  - `[low]` `[patch]` Failure line now uses server status too and only promises the retry panel for non-empty error details; `{}` case tested.
  - `[low]` `[patch]` `formatScheduledDetail` rebuilt from `formatToParts` (no fragile comma and invisible-character replace).
  - `[low]` `[patch]` Key lookups use `Object.hasOwn`; tested with constructor and toString.
  - `[low]` `[patch]` Trial rounding shared via `trialDaysRemaining`, used by `useTrialDaysRemaining`.
  - `[low]` `[patch]` `status.test.ts` no longer names STATUS_CONFIG, so a grep over frontend/ matches only `lib/status.ts`.
  - `[low]` `[patch]` Consumer tests added: AccountClient (trialEnded, badge text), RoadmapListClient rows, BlogList badges, ApprovalPanel PR link.

## Design Notes

Family styling lives in `StatusBadge`; `lib/status.ts` stays framework-free except Lucide icon references (`icon?: LucideIcon` per entry). Shape:

```ts
type Entry = { label: string; family: StatusFamily; icon?: LucideIcon; plain?: boolean };
export const STATUS_CONFIG: Record<StatusDomain, Record<string, Entry>> = { campaign: { needs_review: { label: "Needs review", family: "act", icon: Eye }, ... }, ... };
```

`formatScheduledDetail(iso)`: `Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" })` gives "Thu 18 Jun"; time from `en-US` `{ hour: "numeric", minute: "2-digit" }` gives "9:00 AM"; join with ", ". Invalid date returns undefined.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/lib/status.test.ts __tests__/components/ui/StatusBadge.test.tsx __tests__/lib/status-migration.test.ts` -- expected: pass.
- `cd frontend && npx vitest run` -- expected: full suite passes.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx eslint lib/status.ts components/ui/StatusBadge.tsx components/campaigns components/roadmap/RoadmapListClient.tsx components/publishing/RetryPanel.tsx "app/(app)/campaigns/[id]" "app/(app)/blog/blog-list.tsx" "app/(app)/account" __tests__/lib __tests__/components/ui` -- expected: no new errors versus baseline.
- `cd frontend && grep -rn STATUS_CONFIG app components hooks lib` -- expected: only `lib/status.ts`.

## Auto Run Result

Status: done (changes left uncommitted in the working tree, as the caller instructed; the workflow's commit and clean-tree finalize steps were skipped on that instruction).

**Summary:** One status set. `frontend/lib/status.ts` holds the Kit 2.1 to 2.8 tables for nine domains (campaign, post, plan, clip, export, recording, article, connection, subscription) and the derive helpers; `StatusBadge` is rebuilt to Kit 4.2 (domain, status, size sm/md, detail, families with dashed Moving border, spinner only under motion-safe, plain span, line-through on Closed labels only). `SubscriptionStatusBadge` is deleted. The Campaign page, Content list, Blog list, Plan My Week list, RetryPanel header and Account page all render through it; pr_open is now a "Pull request open" link.

**Files changed (under `frontend/`):**
- `lib/status.ts` (new) -- tables, `STATUS_CONFIG`, `statusLabel`, `statusEntry`, `campaignDisplayStatus`, `postDisplayStatus`, `planDisplayStatus`, `recordingDisplayStatus`, `subscriptionDisplayStatus`, `formatScheduledDetail`, `trialDaysRemaining`.
- `components/ui/StatusBadge.tsx` -- Kit 4.2 badge.
- `components/ui/SubscriptionStatusBadge.tsx` -- deleted.
- `components/campaigns/PullRequestLink.tsx` (new) -- external "Pull request open" link, http(s) only.
- `app/(app)/campaigns/[id]/ApprovalGateClient.tsx` -- badge from `campaignDisplayStatus` (Writing while a job runs, Scheduled with time after hydration), failure reason line under the title, PR link.
- `app/(app)/campaigns/[id]/page.tsx` -- generation-failed banner removed (reason said once, under the title).
- `app/(app)/campaigns/[id]/approval-panel.tsx` -- PR link replaces the pr_open badge.
- `components/campaigns/CampaignList.tsx` -- one badge replaces the Generating chip; filters All, Needs review, Approved, Published, Partly published, Failed, Rejected.
- `app/(app)/blog/blog-list.tsx` -- article badge from the kit.
- `components/roadmap/RoadmapListClient.tsx` -- approved week plan reads Approved.
- `components/publishing/RetryPanel.tsx` -- header "Partly published", sentence case.
- `app/(app)/account/AccountClient.tsx`, `app/(app)/account/PlanPickerClient.tsx` -- subscription badge, `trialEnded` marker "Trial ended", sentence-case markers.
- `hooks/useSubscription.ts` -- uses shared `trialDaysRemaining`.
- Tests: new `__tests__/lib/status.test.ts`, `__tests__/lib/status-migration.test.ts`, `__tests__/components/ui/StatusBadge.test.tsx`, `__tests__/components/campaigns/PullRequestLink.test.tsx`, `__tests__/app/blog/BlogList.test.tsx`; updated CampaignList, ApprovalGateClient, ApprovalPanel, RetryPanel, PlanPickerClient, AccountClient, RoadmapListClient tests.

**Review:** 15 patches applied (high 1, medium 2, low 12), 2 deferred, 16 rejected. Follow-up review recommended: true (score 1 high; 3x2 + 12 = 18).

**Verification (after the fixes):**
- `npx tsc --noEmit`: pass.
- `npx vitest run` (full suite, run alone): 129 files, 1863 tests pass.
- `grep -rn STATUS_CONFIG --include=*.ts --include=*.tsx . --exclude-dir=node_modules --exclude-dir=.next`: only `lib/status.ts`.
- eslint on touched files: 6 findings, all pre-existing patterns on unchanged logic (PlanPickerClient:75, ApprovalGateClient set-state-in-effect, approval-panel 567/682/870, RetryPanel:70); nothing new.
- `npm run build` not run (caller instruction). No browser check.

**Residual risks:**
- Unknown backend statuses render no badge (by Kit 4.2); a new backend status would show nothing until mapped.
- The Scheduled filter is not offered: the backend filters stored status only (s25 owns list filters). The Approved filter therefore also lists Scheduled rows.
- Failure copy deviates from the kit wording on purpose ("Delete this Campaign and start a new one from your notes."; generic publishing line) because no retry-from-notes action exists.
- Clip, export, connection tables and `postDisplayStatus`, `recordingDisplayStatus` have no consumer yet (later stories).
- Long "Scheduled, ..." badges do not wrap; checked only in jsdom, not at 375px.
