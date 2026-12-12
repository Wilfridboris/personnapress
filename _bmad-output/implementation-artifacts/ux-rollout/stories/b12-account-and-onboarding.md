---
title: 'Batch 12: Account and onboarding (s34, s35, s36, s37)'
type: 'feature'
created: '2026-12-11'
status: 'done'
baseline_revision: '1b05a5b'
baseline_commit: '1b05a5b'
review_loop_iteration: 0
stories: ['34-34', '34-35', '34-36', '34-37']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/stories/b11-clients-and-connections.md'
warnings: ['three implementers run in parallel on disjoint files: A (backend plus s36 Account), B (s34 and s35 sign-up and onboarding), C (s37 plan state)', 'no migration', 'Boris decided 2026-12-11: keep the shipped onboarding order; change password re-issues this browser cookie only; past_due and canceled are blocked like an ended trial']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** After sign-up only an inline line says to check email, with no address and no resend. Onboarding has no counter on step 1, no heading on step 2, a second "Step N of 3" inside step 2, five different skip links (step 1 "Skip for now" quietly skips everything and leaves the user with no Client), an unstated 20-character minimum and an error that says "Go back to Step 1." with no way back. Account has no Profile section, no change password and no Billing anchor, and shows no clipping allowance. Payment due and Canceled users see no banner, the backend lets them keep working at Starter limits while the Create dialog disables them, and most limited actions show no usage until they are refused.

**Approach:** A full "Check your inbox" page after sign-up. One "N of 4" indicator, a heading, Back, "Skip this step" and "Finish later" on every onboarding step. An Account page with Profile, Plan and usage, and Billing, plus a change-password endpoint. One upgrade banner and one backend rule for every blocked state, and a quiet usage line next to every limited action.

## Boundaries & Constraints

**Always:**
- Kit components only: Field, InlineAlert, Button (`disabledReason`, `loading`), PageHeader, ConfirmDialog (`typeToConfirm`, `tone="danger"`, `irreversible`), StatusBadge `domain="subscription"`, Card. Labels from the kit glossary (section 2.8: Trial, N days left; Active; Payment due; Canceled; Trial ended). Every upgrade button reads "See plans" and goes to `/account#choose-plan`.
- Copy: no em-dash or double dash, no exclamation marks, no emoji, sentence case, lucide-react icons only, brand PersonnaPress, never "draft" for an article.
- No migration, no new dependency, no `npm run build`, no git stash. Never print or grep `backend/.env`.
- The email address is never put in a URL by new code. The sign-up form hands the address to the inbox page through `sessionStorage` (key `pp:signup-email`); `/verify-email?email=` keeps working for existing links.

**Ask First:** any change to email templates, pricing, plan limits or the onboarding step order.

**Never:** email change flow (display only), password strength rules beyond today's 8 characters, voice extraction logic, revealing whether an email is registered on resend.

### s34 Check your inbox (implementer B)

- `RegisterForm.tsx`: on success, store the address in `sessionStorage` and `router.push("/verify-email")` instead of the inline line. Move the form to Field and InlineAlert (errors from `detail.error.message`).
- `/verify-email`: reads the address from `?email=` or `sessionStorage`. Shows H1 "Check your inbox", "We sent a link to {email}. Open it to finish signing up.", a "Resend email" button and "Wrong email?". Without an address: a Field "Email" and "Send the link".
- Resend: honest states. Sending: button loading. Sent: info InlineAlert "Sent. It can take a minute to arrive." Rate limited (429): danger InlineAlert "Too many requests. Try again in a minute." Other failure: danger InlineAlert "The email was not sent. Try again." A 60 second cooldown after each send, shown on the button ("Resend in 42s") and announced politely once.
- "Wrong email?" returns to `/register` with the address prefilled from `sessionStorage`.

### s35 Onboarding (implementer B)

Shipped order stays: 1 Client, 2 Brand voice, 3 Your first notes, 4 Connect a platform.

- One indicator on all four steps: visible text "1 of 4" plus the step names (Client, Brand voice, Notes, Connect), `aria-current="step"` on the current name. `ProgressIndicator.tsx` is rewritten; `SkipLink.tsx` moves to token classes (no raw hex).
- Headings: step 1 H1 "Who are you writing for?", body "A Client is the brand you publish for. Start with yours."; step 2 H1 "Your brand voice" (body: "Reading {url}..." while reading, "Answer a few questions so PersonnaPress can write like you." for the questionnaire, "Check the brand voice, then confirm it." for review); step 3 H1 "What's on your mind this week?" with the EXP subtext; step 4 H1 "Publish what you just made" (shipped sub-line kept). Focus moves to the H1 on each step change.
- Back from step 2 (to 1, 2, 3): returns to the previous step without losing entered notes or the created Client (going back to step 1 shows the created Client's name and website and "Continue", not a second create).
- One "Skip this step" on steps 2 and 3 (to the next step). Step 4 is last, so it shows only "Finish later".
- One "Finish later" on every step:
  - Step 1: creates a default Client named after the email prefix (from `accountApi.getMe`; before the at sign, at most 60 characters, fallback "My brand"), completes onboarding and opens the Dashboard. If creating fails, a danger InlineAlert says so and the user stays on step 1. A client-limit or plan refusal shows its message with "See plans".
  - Steps 2 and 3: completes onboarding and opens `/dashboard?nudge=true` (the "Write your first Campaign" nudge).
  - Step 4: the shipped finish (`completeAndNavigate`).
- Step 2 questionnaire inside onboarding hides its own "Step N of 3" (new `VoiceQuestionnaire` prop, default keeps the counter for `VoiceSetupPage`); it keeps its inner Back and Next.
- Step 3 notes: Field with hint "At least 20 characters." and the counter "{n} / 10,000"; the submit "Write my first Campaign" uses `disabledReason="At least 20 characters."` while below the minimum (Ctrl or Cmd+Enter still respects it). The "Create a client first. Go back to Step 1." error becomes a danger InlineAlert "Create a Client first." with the action "Back to step 1" that goes there.

### s36 Account (implementer A)

**Backend:** `POST /account/password` in `routers/account.py`, body `{current_password: str (1 to 128), new_password: str (8 to 128)}`, rate limited 5/minute with `session_rate_limit_key`.
- Wrong current password: 400 `CURRENT_PASSWORD_INCORRECT` "The current password is not right." (constant-time verify).
- Account without a password (Google only): 400 `PASSWORD_NOT_SET` "This account signs in with Google. Use Forgot password on the sign-in page to set one."
- New equals current: 400 `PASSWORD_UNCHANGED` "Choose a password you have not used here."
- Success: bcrypt hash saved, this browser's session cookie re-issued (the shipped session helper), 200 `{"message": "Password changed."}`. The old password stops working at once; outstanding reset links stop working (the existing fingerprint). Other browsers stay signed in until their cookie expires (Boris, no migration).

**Frontend** `app/(app)/account/AccountClient.tsx` (and helpers), PageHeader "Account", three sections in this order, each an H2 with an anchor id:
- **Profile** `#profile`: email (display only), "Change password" form (Field current, Field new with hint "At least 8 characters.", Field confirm; errors in the field or an InlineAlert; success toast "Password changed."; hidden for accounts without a password, replaced by the sentence "You sign in with Google."), "Export data" (shipped behaviour), "Delete account" (ConfirmDialog `tone="danger"`, `irreversible`, `typeToConfirm` = the account email, consequences "Every Client, Campaign and connection", "Your plan is canceled in Stripe", password Field when the account has one; shipped endpoint and errors), Log out.
- **Plan and usage** `#choose-plan` (shipped id and picker kept): plan name, StatusBadge subscription, renewal or trial end date ("Renews 3 Feb 2027" or "Trial ends 3 Feb 2027"), every allowance as "{used} of {limit}" or "Unlimited": Campaigns, Clients, Image generations, Week plans, Clipping transcription minutes and Clip suggestion runs (from `GET /clipping/usage`; if it fails, those two rows say "Not available right now."). The shipped picker shows for trialing, trial_expired and canceled.
- **Billing** `#billing`: "Manage billing" opens the Stripe portal (shipped `/subscriptions/portal`), with a loading state and a danger InlineAlert on failure. Shown when the user has a Stripe customer (active or past_due, or whenever the portal call succeeds); otherwise "No billing yet. Choose a plan to add a payment method." with "See plans".
- Opening `/account#profile` or `#billing` scrolls that section into view after load and moves focus to its H2 (same pattern as the shipped `#choose-plan`). `lib/plans/links.ts` gains `PROFILE_HREF` and `BILLING_HREF`.
- Legal pages `(public)/privacy` and `(public)/terms`: every export or delete link points to `/account#profile`.

### s37 Plan state (implementer C, backend part by A)

**Backend (A):** `check_trial_not_expired` refuses `trial_expired`, `past_due`, `unpaid` and `canceled` with 403. Codes: `TRIAL_EXPIRED` (unchanged), `PAYMENT_DUE` ("Your last payment did not go through. Update your payment details to {action}."), `PLAN_CANCELED` ("Your plan is canceled. Choose a plan to {action}."), `detail.status` set. Every shipped call site (create, generate, publish, clips, media, week plans, clients) gets it through that one function. Reading data is never blocked. Scheduled publishes follow whatever the publish path does today for `trial_expired` (A reports which).

**Frontend (C):**
- `TrialBanner.tsx` becomes the upgrade banner for `trial_expired`, `past_due`, `unpaid` and `canceled`: full width inside the shell above the page header, pushes the page down, not dismissible, `role="status"`, `act` family, "See plans" to `/account#choose-plan`. Copy: "Your trial has ended. Choose a plan to keep creating and publishing.", "Your last payment did not go through. Update your payment details to keep creating and publishing.", "Your plan is canceled. Choose a plan to keep creating and publishing." It disappears when the subscription query reports active or trialing.
- One helper `lib/plans/blocked.ts`: `planBlockedReason(status)` (the banner sentences, short form for buttons: "Your trial has ended.", "Payment due.", "Your plan is canceled.") and `isPlanBlockedError(err)` for the three 403 codes. Every shipped handler that checks `TRIAL_EXPIRED` also accepts the other two.
- Usage lines (quiet, graphite, `text-sm`), only where a limit applies, never for Unlimited:
  - Create dialog: "7 of 10 Campaigns used this month." (shipped) and "1 of 4 week plans used this month." under Plan my week.
  - Plan My Week start: "1 of 4 week plans used this month."
  - New client in the switcher foot and the All clients header: "2 of 5 Clients used." always, not only at the limit.
  - Generate image: shipped line kept.
- Blocked actions: Create choices (shipped), Plan My Week start, New client, Generate image and the Campaign page publish and approve actions (PublishBar) are disabled with `disabledReason` from `planBlockedReason` when blocked. Data stays visible.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Sign-up succeeds | valid form | Inbox page shows the address and "Resend email" | N/A |
| Resend fails | 500 | danger InlineAlert "The email was not sent. Try again." | button usable again |
| Resend rate limited | 429 | danger InlineAlert, cooldown | N/A |
| Inbox without address | direct visit | Field "Email" and "Send the link" | N/A |
| Wrong email | click | `/register` with the address prefilled | N/A |
| Onboarding step 2 | render | "2 of 4", H1, Back, Skip this step, Finish later | N/A |
| Notes below 20 | 12 characters | submit disabled, reason "At least 20 characters." announced on focus | N/A |
| Step 1 Finish later | no Client | default Client from the email prefix, Dashboard | create fails: InlineAlert, stays |
| Change password | correct current | 200, cookie re-issued, old password refused | wrong current: field error |
| Google-only account | no password | form replaced by "You sign in with Google." | endpoint 400 `PASSWORD_NOT_SET` |
| Delete account | email typed | shipped delete, `/login?deleted=1` | shipped errors in the dialog |
| `/account#profile` | from privacy page | Profile in view, focus on its H2 | N/A |
| Clipping usage fails | 500 | two rows "Not available right now." | N/A |
| Past due | any app page | banner with "See plans"; create, generate, publish disabled with reason | backend 403 `PAYMENT_DUE` |
| Canceled | create a Campaign | backend 403 `PLAN_CANCELED`, UI shows the reason | N/A |
| 7 of 10 Campaigns | Create dialog | usage line shows | N/A |
| Unlimited plan | Create dialog | no usage line | N/A |

</frozen-after-approval>

## Code Map

- `frontend/app/(auth)/register/RegisterForm.tsx` -- inline success line at 63-69, posts to `/api/v1/auth/register`.
- `frontend/app/(auth)/verify-email/page.tsx`, `VerifyEmailClient.tsx` -- resend `POST /auth/resend-verification` (5/minute, always 200), 60 s client cooldown.
- `frontend/components/onboarding/OnboardingFlow.tsx` -- steps 1 to 4; `handleSkipAll` 570-581 (no default Client); step 2 no heading 863-883; error "Go back to Step 1." 678; notes submit 1046-1058; `MIN_BRAIN_DUMP` 24.
- `frontend/components/onboarding/ProgressIndicator.tsx`, `SkipLink.tsx`, `OnboardingPlatformStep.tsx`; `components/clients/VoiceQuestionnaire.tsx:236` "Step N of 3".
- `frontend/app/(app)/account/AccountClient.tsx`, `PlanPickerClient.tsx`; `lib/plans/links.ts`; `lib/api.ts:357-407` account and subscription APIs; `lib/clipping/usageApi.ts`.
- `backend/app/routers/account.py`, `schemas/account.py`, `services/account_service.py` (imports bcrypt helpers from `auth_service.py:40-49`); `core/rate_limit.py`.
- `backend/app/services/subscription_service.py:43-61` `check_trial_not_expired`.
- `frontend/components/layout/TrialBanner.tsx`, `AppShell.tsx:99-107`; `hooks/useSubscription.ts`; `lib/status.ts:283-311`.
- `frontend/components/create/CreateChoices.tsx:45-76`, `components/roadmap/PlanMyWeekClient.tsx:257-357`, `components/layout/ClientSwitcher.tsx:266-298`, `components/clients/AllClientsClient.tsx:85-99`, `components/campaigns/MediaTrayHeader.tsx`, `components/campaigns/PublishBar.tsx`; handlers of `TRIAL_EXPIRED` in `app/(app)/campaigns/new/page.tsx:356`, `approval-panel.tsx:727-873`, `components/media/ChooseWhereStep.tsx:268`.

## Tasks & Acceptance

**Execution:**
- [x] A: backend change-password endpoint and the blocked-status rule with tests; s36 Account page, `lib/api.ts` (`accountApi.changePassword`), `lib/plans/links.ts`, legal links, tests.
- [x] B: s34 register and inbox page; s35 onboarding indicator, headings, Back, skips, Finish later, questionnaire prop, notes hint and reason, tests (new `RegisterForm` test).
- [x] C: s37 banner, `lib/plans/blocked.ts`, usage lines, blocked actions, handlers accept the new codes, tests.
- [x] Guard tests, `tsc`, full suites, lint shows no new errors.

**File ownership:** A owns `backend/**`, `app/(app)/account/**`, `lib/api.ts`, `lib/plans/links.ts`, `app/(public)/privacy`, `app/(public)/terms`. B owns `app/(auth)/register/**`, `app/(auth)/verify-email/**`, `components/onboarding/**`, `components/clients/VoiceQuestionnaire.tsx`. C owns `components/layout/TrialBanner.tsx`, `AppShell.tsx`, `lib/plans/blocked.ts` (new), `hooks/useSubscription.ts`, `components/create/**`, `components/roadmap/PlanMyWeekClient.tsx`, `components/layout/ClientSwitcher.tsx`, `components/clients/AllClientsClient.tsx`, `components/campaigns/PublishBar.tsx`, `MediaTrayHeader.tsx`, the `TRIAL_EXPIRED` handlers named above. Each owns its tests.

**Acceptance Criteria:**
- Given a new sign-up, when it succeeds, then the page shows the address and a resend button.
- Given resend fails, when the response returns, then an InlineAlert says it was not sent.
- Given onboarding step 2, when it renders, then it shows "2 of 4", a heading and a Back button.
- Given fewer than 20 characters of notes, when the user focuses the submit, then its reason "At least 20 characters." is announced.
- Given a signed-in user, when they change password with the correct current password, then it succeeds and the old one no longer works.
- Given `/account#profile`, when opened from the privacy page, then the Profile section is in view.
- Given a past_due subscription, when any app page loads, then the banner shows with "See plans" to `/account#choose-plan`.
- Given 7 of 10 Campaigns used, when the Create dialog opens, then the usage line shows.

## Design Notes

- **Shipped onboarding order kept** (Boris): the first Campaign exists before the user is asked to connect, so step 4 can say "Publish what you just made".
- **Blocking past_due and canceled** (Boris): the design doc and the Create dialog already treated them as blocked; the backend now agrees, so the UI never offers what the server refuses.
- **No session revocation** (Boris): sessions are stateless JWT cookies; ending other sessions needs a token version column.
- **sessionStorage for the address:** keeps the email out of URLs, history and logs; old `?email=` links still work.

### Design Notes (build)

- **Blocked rule in one function:** `check_trial_not_expired` refuses `trial_expired` (`TRIAL_EXPIRED`), `past_due` and `unpaid` (`PAYMENT_DUE`), `canceled`, `incomplete_expired` and `paused` (`PLAN_CANCELED`), with `detail.status`. Every create, generate, publish, schedule, clip, media, week plan and Client create goes through it, and so do Campaign approve and week plan approve (added in review). Reads are never gated. Clipping treats `past_due` and `unpaid` as lapsed. Posts already scheduled still go out (the publish worker does not check the plan); new schedules and publish now are refused.
- **Change password:** `POST /account/password`, 5/minute per session, bcrypt in a worker thread, the 72-byte bcrypt limit as a 422 (schema and service), the session token built before the commit, so a changed password is never reported as failed. `session_token_for` was pulled out of `_issue_session`.
- **Account:** one status table decides the plan picker, Manage billing and the Stripe line on the delete dialog for every status. past_due and unpaid read "Payment due since {date}". Clipping allowances come from `GET /clipping/usage` read with `fetchAPI` in `PlanUsage.tsx`, because only the Clips area may import the clipping modules. The delete dialog matches the typed email ignoring case, and Enter confirms. Hash focus works for `#profile`, `#choose-plan` and `#billing`, also when the plan fails to load and for in-page links.
- **Sign-up:** the address travels in `sessionStorage` (`pp:signup-email`, `lib/signupEmail.ts`), cleared after verification and login. The register form has a ref guard against double submit.
- **Onboarding:** `ProgressIndicator` shows "2 of 4" and has the accessible name "Step 2 of 4: Brand voice"; `StepActions` gives Back, "Skip this step" and "Finish later". When a plan or the Client limit refuses step 1 "Finish later", onboarding still completes and `/account#choose-plan` opens (otherwise the proxy sends /account back to onboarding). Every "See plans" inside onboarding completes onboarding first. "Finish later" waits for the Clients query, so it never makes a second Client. The unreachable step 3 "Create a Client first." alert was removed, since step 3 never renders without a Client.
- **Plan state:** `lib/plans/blocked.ts` holds the reasons, `isPlanBlockedError` and `planBlockedAction`. Payment due and unpaid lead to "Update payment" (`/account#billing`); the other blocked states lead to "See plans". The banner is a labelled landmark (`section aria-label="Plan"`), not a live region.
- **Copy:** no sentence starts with the retired "Choose a plan"; the glossary allowlist is empty again.
- **Beyond the file lists:** `lib/types.ts` (`SubscriptionStatus` gains unpaid, incomplete, incomplete_expired, paused), `LoginForm.tsx` and `VerifyEmailConfirmClient.tsx` (clearing the address), `routers/clients.py` (Client create now gated), `CreateChoices.tsx` blocked action, backend approve tests.

## Review Triage Log

Three reviews: blind, edge-case hunter, acceptance auditor. 41 patches, 1 defer, 2 rejects.

**Patched (high):** a new password over 72 bytes gave a 500; an ended trial left onboarding unfinishable and "See plans" looped back; step 1 "Finish later" could create a second Client; approve, week plan approve and clipping were blocked only in the UI; the Payment due banner sent people to the picker, not Billing.

**Patched (medium and low):** password changed but reported as failed if the cookie step failed; "unchanged" copy implied a history check; `incomplete_expired` and `paused` passed the gate; picker and Billing disagreed for some statuses; "Renews" shown for Payment due; hash focus failed on plan error and in-page links; delete email became case-sensitive and lost Enter; the Stripe line shown to trial users; Google-only accounts had no way to set a password; stale `SubscriptionStatus` type; duplicate plan-code list in onboarding; dead step 3 alert; empty `?email=` blocked the fallback; a silent cooldown submit; the signup address never cleared; register double submit; a bare "2 of 4" for screen readers; the banner as a live region; the glossary phrase; missing tests (new Campaign page refusal, GitHub publish reason, All clients empty state, legal links, PlanUsage, ChangePasswordForm, StepActions, a 73-byte password).

**Deferred:** a "your password was changed" email needs a new template (in `deferred-work.md`, Boris to approve).

**Rejected:** ending other sessions on a password change and a grace period for Payment due; Boris decided both on 2026-12-11.

## Suggested Review Order

1. `backend/app/services/subscription_service.py` (the blocked rule) and its new call sites (approve, week plan approve, clients).
2. `backend/app/routers/account.py`, `services/account_service.py` `change_password`, `schemas/account.py`.
3. `frontend/lib/plans/blocked.ts`, `components/layout/TrialBanner.tsx`, the usage lines and blocked actions.
4. `frontend/app/(app)/account/AccountClient.tsx`, `ChangePasswordForm.tsx`, `PlanUsage.tsx`.
5. `frontend/app/(auth)/register/RegisterForm.tsx`, `verify-email/*`, `lib/signupEmail.ts`.
6. `frontend/components/onboarding/OnboardingFlow.tsx`, `ProgressIndicator.tsx`, `StepActions.tsx`, `onboardingHelpers.ts`.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` -- expected: pass.
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes (alone).
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

**Manual checks (Boris sign-off):**
- A real sign-up reaching the inbox page and a resend; onboarding on desktop and 375px; changing a password and signing in with the new one; the banner with a past_due test subscription.

## Verification Results

- Backend: 4602 passed, 51 skipped.
- `npx tsc --noEmit`: clean.
- `npx vitest run` (alone): 2953 of 2957. The 4 failures were real: the ClientsPage test (missing subscription mock) and the clipping bundle boundary (the Account usage block imported the clipping module). Both were fixed. The affected files then passed: 140 of 140.
- eslint on the touched files: 12 errors, all set-state-in-effect or immutability rules in effects the batch did not change. The implementers report the same count per file as at baseline.
- No migration. Not checked in a browser. Boris to sign off: a real sign-up, the inbox page and a resend; onboarding at desktop width and 375px; changing a password and signing in with the new one; the banner with a past_due test subscription.
