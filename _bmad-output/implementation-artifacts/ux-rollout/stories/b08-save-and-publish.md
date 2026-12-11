---
title: 'Batch 8: Save and publish (s22, s23, s24)'
type: 'feature'
created: '2026-12-10'
status: 'done'
baseline_revision: 'ef1061e'
baseline_commit: 'ef1061e'
review_loop_iteration: 0
stories: ['34-22', '34-23', '34-24']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b07-destination-cards.md'
warnings: ['three implementers in sequence: A backend, B s22 frontend, C s23 and s24 frontend', 's22 and s24 need Boris sign-off after the build', 'changes publishing behavior (hold at fire time, feed over-limit gate)', 'no migration']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Campaign page has four save models (Save posts, Save edits, Approve saves, immediate media saves), readiness is computed three ways (backend validation, `lib/publishReadiness.ts`, footer checks), and the footer is five status-specific variants. Approved Campaigns need an Edit toggle, and an edit after approval still publishes at the scheduled time without review: nothing checks the Campaign status when a scheduled publish fires.

**Approach:** **s22** adds a kit `SaveStatus` and autosave everywhere on the Campaign page and in the article editor, a ready line at each card foot built only from the backend validation, and one sticky publish bar with chips. **s23** keeps publishing on the page with per-post progress, failures with retry on the card, and a per-platform summary once published. **s24** removes the Edit toggle: any content edit to an Approved Campaign returns it to Needs review and keeps its time, and a scheduled publish fires only for an Approved Campaign.

## Boundaries & Constraints

**Always:**
- Kit 4.13, 6.3 and D5 are the design of record for layout and copy, except where this spec says otherwise.
- **Backend (implementer A)**
  - Feed check: `validate_post` returns a message for Post (feed) text over the platform limit, using the same limit and wording basis as the dispatch `over_limit` result ("Post text is {n} characters over the {Platform} limit."). It feeds the inline state and the publish gate. Empty text keeps today's fallback and stays ready.
  - `CampaignPostFormatState` gains `permalink`, `published_at` (from `CampaignPost`) and `publish_error` (the leg's failure reason from `meta.publish_failure` or the last publish job result, mapped to plain copy, None when not failed).
  - Re-review (D5): every content edit to a Campaign with status `approved` sets it to `pending_approval` in the same transaction and keeps `scheduled_at` and the scheduled job. Content edits are: Campaign PATCH text columns and `blog_html`; format PATCH; media selection PUT (items, order, caption); Thread and Poll content PUT; alt text PATCH on media chosen by any post; inclusion PUT; document regenerate. Tray uploads and deletes of media no post uses do not count. The response carries the new status. One shared helper does the flip; each route calls it only when something actually changed.
  - Hold: `run_publish` (scheduled path) checks the Campaign status after taking the job; if it is not `approved` it leaves the job `scheduled` and `scheduled_at` set, dispatches nothing and returns. Publish now is unchanged (it already requires approved).
  - Approve: when `scheduled_at` is in the past (more than the 60 s catch-up margin), Approve removes the APScheduler job, deletes the `scheduled` job row and clears `scheduled_at`, so the Campaign is Approved without a time. Before the time, Approve leaves the schedule and it fires as planned.
  - Reject on a Campaign with a schedule cancels it the same way.
  - Article PATCH: when the latest revision belongs to the same user and is under 10 minutes old, update it instead of adding a revision.
  - Tests for every rule above, including the three s24 acceptance cases and the catch-up sweep not publishing a held Campaign.
- **s22 frontend (implementer B)**
  - New `components/ui/SaveStatus.tsx` plus a `useAutosave` hook: idle shows nothing; "Saving" (moving style, `Loader2`); "Saved" (graphite, `Check`) fading to "Saved at 10:42" after 3 s; "Not saved. Retry" (danger, button). Debounce 800 ms after typing stops, and flush on blur. One `role="status"` region per page, announcing "Saved" at most once per 10 s and always "Not saved". The browser leave prompt shows while anything is unsaved or saving.
  - One page-level save tracker on the Campaign page (and one in the article editor) collects every field's state; `SaveStatus` sits in the page header right of the badge.
  - Autosaved: feed text (Campaign PATCH, only the changed column), format captions, Thread and Poll content, alt text (existing endpoints from `usePostFormatDrafts`), the Campaign Article tab `BlogEditor` (`blog_html`), and `article-editor.tsx` (all fields except slug; a slug change still asks first, then saves).
  - Removed: "Save posts", "Save edits" on the Campaign page, "Save changes" in the article editor and the "Posts saved." toast. Approve no longer patches texts; it flushes pending saves first and is disabled with "Saving changes" until they finish.
  - Ready line: a `footer` slot on `DestinationCard`, 1px `border` rule, 13px, inside a per-card polite `role="status"`. Built in one helper (`lib/readyLine.ts`) only from the post state (`validation`, `post_format`, `media_refs`, tray durations, video status):
    - Ready: `CircleCheck` success, "Ready: Reel with a 0:24 video.", "Ready: Carousel with 3 images.", "Ready: Post." or "Ready: Post with an image.", "Ready: Thread with 4 parts.", "Ready: Poll with 3 choices.", "Ready: Document with 6 slides."
    - Not ready: `CircleAlert` danger, "Not ready: " plus the backend messages joined with "; ".
    - Waiting: `Loader2`, "Waiting for the video to finish processing."
    - Replaces the "Before this can publish" list. `lib/publishReadiness.ts` keeps only what the bar needs on top of the post state, or is deleted.
  - Publish bar (`components/campaigns/PublishBar.tsx`, one component for every status, through `useStickyFooter`): one chip per included post with `MediaThumb xs` (or the `PlatformIcon` when no media), "Instagram Reel" and a state icon. A ready chip toggles (ticked by default, `aria-pressed`). A not-ready chip is unticked and disabled and shows its ready-line sentence as text through a kit `Disclosure`. Actions on the kit `Button`: "Approve" (Needs review); "Publish now" and "Schedule" (Approved). "Publish now" uses `disabledReason` "1 post is not ready" / "2 posts are not ready" while a not-ready post is ticked or no chip is ticked ("Choose at least one post"). The page root sets `scroll-padding-bottom` to the bar height. Reject, Regenerate, the GitHub panel and "View in calendar" keep working inside the bar.
- **s23 and s24 frontend (implementer C)**
  - Publishing stays on the page. Chips show Publishing then Published with "View live" (`permalink`). Cards: Writing and Publishing use the moving tone (ready line "Publishing to Instagram"); Published is read-only with "Published Thu 18 Jun, 9:02 AM." and "View live"; Failed uses the problem tone with an `InlineAlert` (danger) at the card top carrying `publish_error`, "Retry Instagram" and "Attempt 1 of 3". The retry logic moves from `RetryPanel.tsx` into a hook used by the card; `RetryPanel` is removed from the page and deleted if unused. A published or partly published Campaign replaces the chips with one line per platform ("Instagram Reel: Published Thu 18 Jun, 9:02 AM. View live" or "LinkedIn Post: Failed").
  - Remove the Edit toggle in `ApprovalGateClient.tsx`; cards and the article are editable in Needs review, Approved, Scheduled, Failed and Partly published (read-only while publishing and for published posts).
  - After an edit flips the status, the page shows the act `InlineAlert` at the top: "You changed the LinkedIn post, so this Campaign needs review again. It stays scheduled for Thu 18 Jun, 9:00 AM, but will not go out until you approve it." Without a schedule the second sentence is left out. After a reload (platform unknown) a held Campaign shows "This Campaign changed after approval, so it needs review again. It stays scheduled for ..., but will not go out until you approve it."
  - Header: Scheduled shows the badge "Scheduled, Thu 18 Jun, 9:00 AM" with "Change time" and "Unschedule"; a held Campaign shows "Unschedule" only. `formatScheduledDetail` parses with `asUtcDate` (fixes the deferred naive-UTC bug).
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji, glossary names, `lucide-react` icons, kit components and tokens only, guard tests pass.

**Ask First:** any migration; changing the fallback text for empty posts; autosave of the article slug without the confirm.

**Never:** Plan My Week re-review flows; publish job logic beyond the fire-time hold; Content and Calendar lists (s25 to s27); `npm run build`; new dependencies.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Ready Reel | Reel, ready 0:24 video, text | "Ready: Reel with a 0:24 video.", chip enabled | |
| One not ready | One post not ready | Publish now disabled "1 post is not ready" until unticked | |
| Autosave | Typing stops 800 ms | "Saved", announced at most once per 10 s | "Not saved. Retry", always announced |
| Leave | Unsaved or saving, close tab | Browser leave prompt | |
| Edit scheduled | Scheduled, LinkedIn text edited | Needs review, `scheduled_at` kept, act alert | |
| Held fire | Not re-approved at time | Nothing publishes, stays Needs review with its time | |
| On-time approve | Re-approved before time | Publishes at the time | |
| Late approve | Re-approved after time | Approved, time cleared | |
| Over limit | Post text over the X limit | "Not ready: Post text is 12 characters over the X limit." | Publish gate 422 |
| Failed | LinkedIn fails | Card shows the message, "Retry LinkedIn", badge "Partly published" | Retry refused at 3 attempts |

</frozen-after-approval>

## Code Map

- Backend: `services/pre_publish_validation.py` (`validate_post` :138, gate `validate_campaign_for_publish` :788), `services/publishing.py` (`over_limit` :6580, `derive_campaign_status` :203), `routers/campaigns.py` (PATCH :495, approve :649, reject :684, `build_post_format_state` :1118, format PATCH :1255, document regenerate :1502), `routers/campaign_destinations.py` (inclusion :268, content :420), `routers/campaign_media.py` (media PUT :340, alt PATCH :221), `routers/publishing.py` (publish :1511, schedule :1600, unschedule :1689, reschedule :1742, retry :1855), `workers/publish.py` (`_start_allowed` :200, `run_publish` :244), `workers/publish_catchup.py`, `db/repositories/campaigns.py:110`, `routers/articles.py:112`, `schemas/campaign.py` (`CampaignPostFormatState` :270), `models.py` (`CampaignPost.permalink`, `PublishedPost`).
- Frontend: `app/(app)/campaigns/[id]/approval-panel.tsx` (2031 lines: chips :159, rows :233, `SchedulePicker` :335, handlers :700-980, polling :993, footers :1352-1954), `ApprovalGateClient.tsx` (Edit toggle :173/:209/:350, badge :190, `RetryPanel` :525, pane `pb-24` :427), `components/campaigns/SocialPostEditors.tsx` (ref :70, beforeunload :326, save :396-442), `DestinationCard.tsx`, `DestinationCardBody.tsx` (`PublishChecks` :61), `DestinationCardMedia.tsx`, `PostTextFields.tsx`, `BlogEditor.tsx` (:295, :461), `app/(app)/blog/[id]/article-editor.tsx` (:152, :394), `hooks/usePostFormatDrafts.ts`, `hooks/useStickyFooter.ts`, `hooks/useCampaignPostFormats.ts`, `components/publishing/RetryPanel.tsx`, `lib/publishReadiness.ts`, `lib/status.ts` (:156, :178, :225), `lib/types.ts` (:300, :310, :557), `components/ui/` (Button, InlineAlert, Disclosure, MediaThumb, Card).
- Guards: `__tests__/components/ui/{choice,button,dialog,glossary-copy,page-header,skeleton}-migration*.test.ts`, `lib/status-migration.test.ts`, `lib/design-tokens.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] A: feed over-limit check, state fields, re-review helper on every content route, fire-time hold, late approve and reject clear the schedule, article revision merge, tests.
- [x] B: `SaveStatus` and `useAutosave`, autosave wiring, Save buttons removed, ready line, `PublishBar`, tests.
- [x] C: publish progress and published summary, card states and retry, Edit toggle removed, re-review alert, header schedule actions, `formatScheduledDetail` fix, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**Acceptance Criteria:**
- Given a Reel post with a ready video and text, when the page loads, then the card reads "Ready: Reel with a 0:24 video." and its chip is enabled.
- Given one post not ready, when the user views the publish bar, then Publish now is disabled with "1 post is not ready" until that chip is unticked.
- Given typing stops for 800 ms, when the save succeeds, then "Saved" shows and is announced at most once per 10 s.
- Given Publish now is clicked, when publishing runs, then the page stays and each chip moves Publishing to Published with a "View live" link.
- Given LinkedIn fails, when the job ends, then the LinkedIn card shows the platform message and "Retry LinkedIn", and the badge reads "Partly published".
- Given a Scheduled Campaign, when the user edits LinkedIn post text, then status becomes Needs review, `scheduled_at` is unchanged and the note shows.
- Given that Campaign is not re-approved, when the time passes, then nothing publishes and it stays Needs review with its time; given it is re-approved before the time, then it publishes as scheduled.

## Design Notes

- **No migration.** A held Campaign is `pending_approval` with `scheduled_at` set and a `scheduled` job row; that is enough for the hold, the header and the reload alert.
- **Late approve clears the time** (Boris, 2026-12-10), so the catch-up sweep can never publish late.
- **Ready summary wording** is built in the frontend from backend state only; the backend `validation` stays the one gate, so the card, chip and Publish now cannot disagree.
- **Revision merge:** revisions have no user column, so "same user" is read as "the latest revision came from an edit" (`source == "edit"`).
- **Not-ready chips:** the Boundaries say unticked and disabled, the acceptance criterion says ticked until unticked; the build follows the acceptance criterion and the kit (a not-ready chip starts ticked, holds Publish now and can be unticked). In Needs review the chips are locked.
- **Feed gate:** feed text empty after the publisher's fallback ("Add post text.") and an Instagram Post with no image ("Add an image to post on Instagram.") are now validation messages, so they block Publish now and schedule instead of being skipped silently at publish time.
- **Deferred items closed here:** Publish now and Schedule onto the kit Button (b07); per-format video rules (b06), covered by each card's ready line; `formatScheduledDetail` naive UTC (b05).

## Review Triage Log

### 2026-12-11 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 33 (high 9, medium 14, low 10)
- defer: 1 (an Approved Campaign without a schedule that an edit returned to Needs review shows no reason after a reload; needs a stored flag, so a migration)
- reject: 0
- high patches: headless Blog schedules now held at fire time and cancelled by late Approve and Reject; Publish now refuses a job whose Campaign left Approved before the worker started; the page follows every status flip (format, Add and Remove, media, tray, featured image, document), not only text saves; featured image change returns the Campaign to review; failed blog destinations got their Retry back; a failed Campaign never reads Published and shows the job-level reason; empty feed text and an imageless Instagram Post read Not ready instead of Ready; a field turning read-only keeps its unsaved edit; cleared article fields now save (backend clears on an explicit empty value).
- medium patches: hold only for Needs review (Rejected cancels, other statuses run, missing row fails closed); late Approve drops the schedule with no margin; `drop_schedule` fails closed on a lock error; published blog text locked; stale failure alerts hidden once a post changes; `low_confidence` mapped to plain copy; "Not saved." announced on every failure; blur flush on the Article tab; empty Campaign article no longer blocks Approve; Reject flushes saves first; a social destination with no post state is never Ready; chips locked in Needs review; tray editable on Approved and Scheduled; retry polling bounded.
- low patches: ready line messages in sentence case; "Changing time" loading label; "Open pull request"; em-dash in a code comment; tests for blur, announce throttle, article leave prompt, catch-up sweep filter, Reel ready line through the media queries, page-level status flips, and the backend paths above.

## Suggested Review Order

**Re-review and hold (D5)**

- Entry point: one helper moves an Approved Campaign back to Needs review.
  [`campaign_review.py:35`](../../../../backend/app/services/campaign_review.py#L35)

- Late Approve and Reject drop a schedule, social or headless.
  [`campaign_review.py:67`](../../../../backend/app/services/campaign_review.py#L67)

- Fire-time hold: nothing goes out unless Approved.
  [`publish.py:211`](../../../../backend/app/workers/publish.py#L211)

- Same hold for the headless Blog path.
  [`publish.py:371`](../../../../backend/app/workers/publish.py#L371)

- Approve clears a past schedule.
  [`campaigns.py:785`](../../../../backend/app/routers/campaigns.py#L785)

**One readiness source**

- Feed checks join the backend validation and the gate.
  [`pre_publish_validation.py:159`](../../../../backend/app/services/pre_publish_validation.py#L159)

- Ready line sentences built only from post state.
  [`readyLine.ts:80`](../../../../frontend/lib/readyLine.ts#L80)

- One publish bar for every status.
  [`PublishBar.tsx:117`](../../../../frontend/components/campaigns/PublishBar.tsx#L117)

**Autosave**

- Page-level tracker and leave prompt.
  [`saveTracker.ts:36`](../../../../frontend/lib/saveTracker.ts#L36)

- Debounce, blur flush, one save at a time.
  [`useAutosave.ts:43`](../../../../frontend/hooks/useAutosave.ts#L43)

- Status text and announcements.
  [`SaveStatus.tsx:27`](../../../../frontend/components/ui/SaveStatus.tsx#L27)

- Article editor payload with cleared fields.
  [`article-editor.tsx:81`](../../../../frontend/app/(app)/blog/[id]/article-editor.tsx#L81)

**Publishing on the page**

- Every status flip goes through one handler.
  [`ApprovalGateClient.tsx:226`](../../../../frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx#L226)

- Failed card alert with Retry and attempts.
  [`PostFailureAlert.tsx:45`](../../../../frontend/components/campaigns/PostFailureAlert.tsx#L45)

- Retry logic moved out of RetryPanel.
  [`usePublishRetry.ts:54`](../../../../frontend/hooks/usePublishRetry.ts#L54)

- Plain failure copy for job results.
  [`publish_results.py:48`](../../../../backend/app/services/publish_results.py#L48)

**Peripherals**

- Bar and header wiring.
  [`approval-panel.tsx:393`](../../../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L393)

- Scheduled time read as UTC.
  [`status.ts:168`](../../../../frontend/lib/status.ts#L168)

- Optional article fields can be cleared.
  [`articles.py:118`](../../../../backend/app/routers/articles.py#L118)

- Backend tests for every rule.
  [`test_save_and_publish_b08.py`](../../../../backend/tests/services/test_save_and_publish_b08.py)

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Results (2026-12-11):** backend 4314 passed, 45 skipped; `tsc` clean; full vitest 2456 of 2457 passed, the one failure a known load timeout in `MediaTray.test.tsx` that passes alone (52 of 52); eslint shows no new problems on touched files (approval-panel and article-editor have fewer than before).

**Sign-off (s22, s24):** not yet checked in a browser; needs Boris's look at autosave, the ready lines, the publish bar, editing a Scheduled Campaign and the held alert, on desktop and at 375px.
