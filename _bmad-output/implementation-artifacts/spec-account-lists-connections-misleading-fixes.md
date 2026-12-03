---
title: 'Account, lists and connections: messages and links that tell the truth'
type: 'bugfix'
created: '2026-12-03'
status: 'done'
baseline_commit: '963046dd13a706729eae1c82b3d8716b6c541108'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** UX review section 1, misleading items 12, 13, 14, 17, 20, 21, 22 (`_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md`; item 18 split out to `deferred-work.md`). "Skip this step" submits the voice questionnaire with typed links; "Resend" says sent even when the request failed; a failed disconnect closes silently; the Campaign list shows the Client's current connections on published rows; upgrade links go to three places and `#choose-plan` exists only for trial users; with the build-time LinkedIn flag off, "Personal Account" saves nothing; the trial banner sits under the fixed sidebar and top bar and is announced on every load.

**Approach:** Small frontend fixes per item: honest labels and states, one upgrade destination that always exists, the LinkedIn card no longer reads the build-time flag, the banner moves inside the shell.

## Boundaries & Constraints

**Always:** No em-dash or double-dash in UI copy. lucide-react icons only, no emoji. Error text from `APIError.message` when present. Resend success wording stays non-committal (the backend hides send failures on purpose).

**Ask First:** Any backend change. Any change to Stripe checkout or portal behaviour.

**Never:** Item 18 (Calendar). The LinkedIn OAuth route's use of `NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED` (`frontend/app/api/auth/linkedin/route.ts:26`, it guards which scopes sign-in requests). The backend `upgrade_url`. Public marketing pages.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Skip links | Step 3 with a typed URL, click "Skip links and submit" | Submits with `reference_urls: []` | Existing submit error handling |
| Resend ok | 200 | "If that address is registered and unverified, a new email is on its way."; cooldown starts | N/A |
| Resend limited | 429 | "Too many requests. Wait a minute, then try again."; no cooldown recorded | N/A |
| Resend fails | other non-ok or network error | "We could not send the email. Try again." | No cooldown recorded |
| Disconnect fails | disconnect rejects | Modal stays open with a `role="alert"` line (API message, else "Could not disconnect. Try again.") | Retry from the modal |
| Published row | `published_platforms: ["x"]`, Client also has LinkedIn | Only the X icon | N/A |
| Partly published | `partially_published`, `published_platforms: ["x"]` | X icon shown | N/A |
| Paying user upgrades | status `active` or `past_due`, opens `/account#choose-plan` | Lands on the block with id `choose-plan`; button reads "Change plan" and opens the portal | Existing portal error |
| Cancelled user | status `canceled` | Plan picker shown at `#choose-plan` | Existing checkout error |
| LinkedIn Personal | Target `organization`, pick Personal Account | Saves target `personal` | Existing `targetError` |

</frozen-after-approval>

## Code Map

- `frontend/components/clients/VoiceQuestionnaire.tsx` -- Skip button :168-174, `handleSkipStep3` :225 calls `handleSubmit` (:209-223) with typed URLs.
- `frontend/app/(auth)/verify-email/VerifyEmailClient.tsx:24-45` -- never checks `res.ok`; `catch` also sets "sent". `apiErrorFromBody` in `frontend/lib/api.ts:27`; `ForgotPasswordForm` has a similar pattern. Backend 429 body `{"error":{"code":"RATE_LIMIT_EXCEEDED"}}`.
- `frontend/components/publishing/PlatformConnectionCard.tsx` -- `handleDisconnect` :195-209 swallows errors (:204-206), modal :693-716; inline errors use `role="alert"` (:433-435). Build-time flag `orgPostingEnabled` :61, used at :148, :247, :324, :345-371, :378, :438. `connection.linkedin_org_capable === false` already shows a reconnect hint (:247).
- `frontend/components/campaigns/CampaignList.tsx` -- `usePlatformConnections` :7, `connectedPlatforms` :48-52, icons :221-229. Use `campaign.published_platforms` (`lib/types.ts:545`), as `ContentCalendar.tsx:111-114` does.
- Upgrade links: `CHOOSE_PLAN_HREF` in `frontend/lib/clipping/usageApi.ts:54`; strays `frontend/components/roadmap/PlanMyWeekClient.tsx:406,614` (`/pricing`), `frontend/app/(app)/campaigns/new/page.tsx:446` (`/account`); hard-coded `/account#choose-plan` in ImagePanel, CreateClientForm, UpgradePromptModal, ClientSwitcher, TrialBanner, TrialNudgeToast.
- `frontend/app/(app)/account/AccountClient.tsx:155-156` -- `showPlanPicker` (trialing, trial_expired); :293-303 picker or "Manage subscription". `PlanPickerClient.tsx:79` holds `id="choose-plan"`. Checkout refuses only `active` (`backend/app/services/subscription_service.py:481`).
- `frontend/app/(app)/layout.tsx:16-17` renders `<TrialBanner />` before `<AppShell>`; `frontend/components/layout/AppShell.tsx:65-80` `<main>` with the content div; `TrialBanner.tsx:12-13` `role="alert"`, plain `<a>`.
- Tests: `__tests__/components/publishing/PlatformConnectionCard.test.tsx` (disconnect :141-161, :242-300; env flag :301-343), `__tests__/components/campaigns/CampaignList.test.tsx` (mocks `usePlatformConnections` :27-32), `__tests__/app/account/AccountClient.test.tsx`, `__tests__/components/TrialBanner.test.tsx` (asserts `role=alert` :58-65). No tests yet for VoiceQuestionnaire or VerifyEmailClient.

## Tasks & Acceptance

**Execution:**
- [x] `VoiceQuestionnaire.tsx` -- relabel "Skip links and submit"; submit with `reference_urls: []` -- item 12
- [x] `VerifyEmailClient.tsx` -- check `res.ok`; success, rate-limited and error states per matrix; record the cooldown only on success -- item 13
- [x] `PlatformConnectionCard.tsx` -- disconnect error inside the open modal; remove the build-time flag (always the "on" behaviour; Personal always saves when the target changes) -- items 14, 21
- [x] `CampaignList.tsx` -- icons from `published_platforms` for published and partially published rows; drop `usePlatformConnections` -- item 17
- [x] Move `CHOOSE_PLAN_HREF` to `frontend/lib/plans.ts` (re-export from `usageApi.ts`); use it for every signed-in upgrade link above -- item 20
- [x] `AccountClient.tsx` -- picker for trialing, trial_expired and canceled; otherwise wrap the portal button in an element with `id="choose-plan"` and label it "Change plan"; once the plan loads, scroll to `#choose-plan` when it is the URL hash -- item 20
- [x] `layout.tsx`, `AppShell.tsx`, `TrialBanner.tsx` -- render the banner inside `<main>` above the content; a labelled `<section>` with no live role; `next/link` -- item 22
- [x] Tests -- new VoiceQuestionnaire and VerifyEmailClient tests; update PlatformConnectionCard, CampaignList, AccountClient and TrialBanner tests for every matrix row

**Acceptance Criteria:**
- Given any signed-in page with an upgrade link, when it is followed, then it opens `/account#choose-plan` and that element exists for every subscription status.
- Given an expired trial, when any app page loads, then the banner is fully visible next to the sidebar and below the mobile top bar, and is not announced as an alert.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components __tests__/app` -- expected: all pass (the ClipStudioWorkspace flake is known; rerun it alone if it fails)
- `cd frontend && npx tsc --noEmit` -- expected: no errors
- `cd frontend && npx eslint` on the changed files -- expected: no new errors

## Suggested Review Order

**One upgrade destination that always exists (item 20)**

- Entry point: the single upgrade target every signed-in link now uses.
  [`links.ts:6`](../../frontend/lib/plans/links.ts#L6)

- Picker for trial, expired and cancelled; cancelled shows no "Current trial".
  [`AccountClient.tsx:159`](../../frontend/app/(app)/account/AccountClient.tsx#L159)

- Scroll to the target only once it renders, then mark done.
  [`AccountClient.tsx:169`](../../frontend/app/(app)/account/AccountClient.tsx#L169)

- Paying users land on "Change plan", offset for the mobile top bar.
  [`AccountClient.tsx:315`](../../frontend/app/(app)/account/AccountClient.tsx#L315)

- Former /pricing link now goes to the same target.
  [`PlanMyWeekClient.tsx:407`](../../frontend/components/roadmap/PlanMyWeekClient.tsx#L407)

**Honest messages (items 12, 13, 14)**

- Ref guard, trimmed address, status per response; cooldown only after a 200.
  [`VerifyEmailClient.tsx:19`](../../frontend/app/(auth)/verify-email/VerifyEmailClient.tsx#L19)

- Failed disconnect keeps the dialog open; refresh failure is not a disconnect failure.
  [`PlatformConnectionCard.tsx:203`](../../frontend/components/publishing/PlatformConnectionCard.tsx#L203)

- Skip says what it does and sends no links.
  [`VoiceQuestionnaire.tsx:175`](../../frontend/components/clients/VoiceQuestionnaire.tsx#L175)

**Where things went, and what can be chosen (items 17, 21)**

- Row icons come from where the Campaign actually published.
  [`CampaignList.tsx:216`](../../frontend/components/campaigns/CampaignList.tsx#L216)

- Company Page no longer gated by the build-time flag; Personal always saves.
  [`PlatformConnectionCard.tsx:146`](../../frontend/components/publishing/PlatformConnectionCard.tsx#L146)

**Trial banner inside the shell (item 22)**

- Rendered inside main, so the sidebar and mobile top bar never cover it.
  [`AppShell.tsx:78`](../../frontend/components/layout/AppShell.tsx#L78)

- A labelled section, not an alert; client-side link.
  [`TrialBanner.tsx:13`](../../frontend/components/layout/TrialBanner.tsx#L13)

**Tests**

- Resend states, in-flight guard, cooldown and trimming.
  [`VerifyEmailClient.test.tsx:1`](../../frontend/__tests__/app/auth/VerifyEmailClient.test.tsx#L1)

- Skip sends no links and cannot double submit.
  [`VoiceQuestionnaire.test.tsx:1`](../../frontend/__tests__/components/clients/VoiceQuestionnaire.test.tsx#L1)

- Picker per status, Change plan block and scroll.
  [`AccountClient.test.tsx:1`](../../frontend/__tests__/app/account/AccountClient.test.tsx#L1)
