---
title: 'Account: delete account and retire Settings'
type: 'feature'
created: '2026-12-02'
status: 'done'
baseline_commit: 'b83627b911869659198fb99dac46266fa2f31240'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md', '{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Users cannot delete their account, yet the privacy and terms pages send them to a Settings page that is a developer placeholder (UX review items 4 and 5). Account is unreachable whenever the subscription request fails: it redirects to /login, which bounces back to /dashboard. Deleting a client also fails if it has plans, articles or delivery tokens, because no delete path removes those rows and their foreign keys have no cascade.

**Approach:** Add "Delete account" to Account, confirmed with the typed email plus the password when the account has one. Back it with a new `/account` router and an account service that reuses and completes the existing trial-expiry wipe. Load the plan on the client and show an inline error instead of redirecting. Remove Settings, redirect `/settings` to `/account`, and point the legal pages to Account with accurate wording.

## Boundaries & Constraints

**Always:**
- **Delete model:** keep the existing one. Delete all data rows and stored files, then anonymize the `users` row using the `_anonymize_user` logic.
- **One shared helper** serves account delete, the trial-expiry cron and client delete.
- **Stripe first:** cancel any active subscription immediately with `stripe.Subscription.cancel` (no refund) before touching data. If Stripe fails, abort with 502 `BILLING_CANCEL_FAILED` and delete nothing.
- **Clean-up:**
  - Remove the deleted campaigns' APScheduler jobs, ignoring `JobLookupError`.
  - Clear the session cookie on success.
  - After commit, send the "account deleted" email fire-and-forget, to the address captured before anonymizing.
  - Audit with ids only, never the email.
- **Copy:** sentence case. No em dashes, double dashes or emojis; no "please" or "successfully". The brand is PersonnaPress.
- **UI:** lucide icons, Paper Style tokens, and the existing `Button` and `ConfirmModal`.

**Ask First:**
- Any DB migration or new column, including session revocation, an audit table or cascades.
- Changing `get_current_user`.
- Deleting the Stripe customer, or issuing refunds.

**Never:**
- Data export (its own spec, next).
- Revoking other sessions (the logged follow-up story).
- Revoking OAuth grants at the providers.
- Removing the Resend audience contact.
- Changing the trial-expiry schedule or its emails.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Delete, password account | Matching email (case-insensitive) and correct password | Stripe cancelled if active; data and files gone; user anonymized; cookie cleared; 200 `{"redirect_url": "/login?deleted=1"}` | N/A |
| Delete, Google-only | `hashed_password` None, matching email, no password | Same as above | N/A |
| Wrong confirmation | Email mismatch, or wrong or missing password | 400 `CONFIRMATION_FAILED` "The email or password does not match this account." Nothing deleted | Inline error in the dialog |
| Stripe failure | Cancel raises | 502 `BILLING_CANCEL_FAILED` "We could not cancel your subscription, so nothing was deleted. Try again or contact support." | Inline error |
| Rich client | Client with roadmaps, articles and revisions, delivery tokens, jobs | Client delete and account delete both succeed | N/A |
| Plan fails to load | `/subscriptions/me` returns 404 or 5xx | Account shows "We could not load your plan." with Try again; Log out, Delete and Support still work | N/A |
| Rate limit | 6th delete attempt in a minute | 429 | "Too many attempts. Wait a minute and try again." |
| Old link | GET `/settings` | Permanent redirect to `/account` | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/workers/cleanup.py:109-225`: `_phase2_delete`, `_recording_audio_keys`, `_delete_user_data` and `_anonymize_user` make up the wipe to extract. `tests/workers/test_cleanup.py` imports these private names, so keep aliases or update the test.
- `backend/app/db/repositories/clients.py:89-140`: `delete_client` misses roadmaps, articles, article_revisions and delivery_tokens. `campaigns.py:19-37` (`delete_campaign_children`) is the ordered-delete precedent.
- `backend/app/db/repositories/models.py`: these FKs have no `ondelete`:
  - `Roadmap` L153 (`user_id`, `client_id`)
  - `Job` L253
  - `Article` L282 (`client_id`, `campaign_id`)
  - `DeliveryToken` L475
  - `ArticleRevision` L492 (`article_id`)
- Storage not cleaned today (use `supabase_storage.delete_prefix` L274, best effort):
  - `brand-content/{client_id}/` (`routers/files.py:34`)
  - `article-images/{client_id}/` (`routers/images.py:31`)
  - `generated-images/{campaign_id}/` (`services/image.py:247`)
- `backend/app/routers/publishing.py:1710-1713`: the `remove_job` plus `JobLookupError` pattern. Job ids are `str(job.id)` and `headless_{campaign_id}` (`publish_catchup.py:82`).
- `backend/app/services/subscription_service.py:425-458`: uses `stripe_sdk` directly. `Subscription.stripe_sub_id` (`models.py:90`) is usually NULL while trialing.
- `backend/app/services/auth_service.py`: `_verify_password` L44, `logout_user` L104 (cookie deletion), fire-and-forget email L75-97.
- `backend/app/integrations/email.py:186-206`: `send_deletion_warning_email` is the model for the new email.
- `backend/app/main.py:69-87`: router mounting.
- `frontend/app/(app)/account/page.tsx:20-37`: the server fetch and the `/login` redirect (the bug). `AccountClient.tsx` has the portal button, `logout(router)` and the support link. TanStack Query is already set up in `frontend/app/providers.tsx`.
- `frontend/components/ui/ConfirmModal.tsx`: has no `children` and cannot disable confirm. It is tested at `__tests__/components/ui/Modal.test.tsx:164`.
- `frontend/app/(app)/settings/page.tsx`: the placeholder. `app/robots.ts:17` lists `/settings`. There is no nav link.
- `frontend/app/(public)/privacy/page.tsx:178-189, 216-262` and `terms/page.tsx:110-114`: the Settings links and the deletion claims.
- Tests:
  - `tests/conftest.py` stubs stripe, resend and the scheduler.
  - `tests/db/test_campaign_deletion_children.py` is the Postgres FK-order template.
  - `__tests__/components/ClientDetail.test.tsx` is the vitest mock pattern.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/clients.py`: add `delete_client_rows(session, client_ids) -> campaign_ids`, deleting in this FK-safe order:
  1. generation_logs
  2. jobs (by campaign and by client)
  3. platform_connections
  4. article_revisions, then articles
  5. campaign children, then campaigns
  6. roadmaps
  7. delivery_tokens
  8. recordings
  9. clients

  `delete_client` calls it.
- [x] `backend/app/services/account_service.py` (new):
  - `wipe_user(db, user_id)`: collect storage keys, call `delete_client_rows`, delete the user's remaining roadmaps, jobs, generation_logs and subscriptions, then anonymize.
  - `cleanup_after_wipe(...)`: clean all seven storage locations and remove the scheduler jobs.
  - `delete_account(user_id, email, password, db)`.
- [x] `backend/app/workers/cleanup.py`: `_phase2_delete` calls `wipe_user` and `cleanup_after_wipe`.
- [x] `backend/app/routers/account.py` and `main.py`: add `GET /account/me` (returns `{email, has_password}`) and `POST /account/delete` (5 per minute).
- [x] `backend/app/schemas/account.py`: `DeleteAccountRequest(email: EmailStr, password: str | None, max 128)`.
- [x] `backend/app/integrations/email.py`: add `send_account_deleted_email(to)`.
- [x] `backend/tests/test_account_service.py`, `tests/routers/test_account.py`, `tests/db/test_account_deletion.py`: cover every backend matrix row. The Postgres test seeds a client with every child table and checks client delete too.
- [x] `frontend/components/ui/ConfirmModal.tsx`: add optional `children` and `confirmDisabled` props.
- [x] `frontend/app/(app)/account/page.tsx` and `AccountClient.tsx`:
  - The page only checks the session.
  - The client loads the plan and `/account/me` with TanStack Query and shows the error state.
  - Add the sections described in Design Notes.
- [x] `frontend/app/(auth)/login/LoginForm.tsx`: with `?deleted=1`, show "Your account is deleted." as a `role="status"` line.
- [x] `frontend/app/(app)/settings/`: delete it. Add a permanent `/settings` to `/account` redirect in `next.config.ts` (check the Next 16 docs in `node_modules/next/dist/docs/`), and drop `/settings` from `robots.ts`.
- [x] `frontend/app/(public)/privacy/page.tsx` and `terms/page.tsx`: apply the Design Notes wording.
- [x] `frontend/__tests__/app/account/` and `__tests__/components/ui/`:
  - dialog gating: confirm stays disabled until the email matches
  - the password field shows only when `has_password`
  - error copy
  - the plan error state
  - the redirect after delete
  - the ConfirmModal props

**Acceptance Criteria:**
- Given a deleted account, when the old email logs in, then login returns 401, and the same email can register again.
- Given a deleted account, when the DB is queried, then no client, campaign, article, roadmap, connection, token, recording or subscription row remains for that user.
- Given the trial-expiry cron, when it deletes an account, then it uses the same helper and its existing tests pass.

## Design Notes

**Account page:**
- Under the H1, a line: "Signed in as {email}".
- Below the existing sections, separated by a rule, a "Delete account" section with this text: "Delete your account and everything in it: clients, content, connections, files and scheduled posts. Posts already published on other platforms stay there. Any paid subscription is cancelled now with no refund. This cannot be undone."
- A danger button, "Delete account", opens `ConfirmModal`:
  - title: "Delete your account?"
  - field: "Type your email to confirm"
  - field: "Password", shown only when `has_password`
  - confirm button: "Delete account" ("Deleting..." while busy), disabled until the email matches
  - errors appear inline in the dialog
- On success, clear the query cache, then `router.replace("/login?deleted=1")`.

**Email:**
- Subject: "Your PersonnaPress account is deleted"
- Body: "Your PersonnaPress account and its data are deleted. Any paid subscription was cancelled. If you did not do this, reply to this email."
- No call-to-action button.

**Legal wording:**
- Privacy, lines 216-224: "from the Account page", linked to `/account`.
- Privacy, line 239: "You can do this at any time by deleting your account on the Account page, or by contacting us."
- Privacy, line 261: "Deleting your account removes your content, connections and files and cannot be undone. We keep an anonymized record that the account existed."
- Terms, line 111: "from the Account page".

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest tests/test_account_service.py tests/routers/test_account.py tests/workers/test_cleanup.py tests/test_client_edit_delete.py -q`: all pass.
- `cd backend && .venv/Scripts/python.exe -m pytest tests/db -q` with `TEST_POSTGRES_URL` set and the backend stopped: all pass.
- `cd backend && .venv/Scripts/python.exe -m pytest -q`: no new failures, and the drift test stays green.
- `cd frontend && npx vitest run __tests__/app/account __tests__/components/ui && npx tsc --noEmit && npm run lint`: clean.

**Manual checks:**
- On the local stack, with a scratch user who has a client, an article, a plan and a token:
  - A wrong email shows the inline error.
  - A real delete lands on /login with the notice, and the rows and storage prefixes are gone.
  - `/settings` lands on `/account`.

## Suggested Review Order

**Deleting an account**

- Entry point: confirm without a lock, cancel Stripe, then lock, wipe, commit, clean up.
  [`account_service.py:320`](../../backend/app/services/account_service.py#L320)

- Every billing subscription is cancelled; partial failure marks the cancelled rows locally.
  [`account_service.py:285`](../../backend/app/services/account_service.py#L285)

- A wipe or commit failure after Stripe marks the plan canceled instead of leaving it active.
  [`account_service.py:273`](../../backend/app/services/account_service.py#L273)

- One wipe for account delete and the trial-expiry cron; anonymizes with a random address.
  [`account_service.py:167`](../../backend/app/services/account_service.py#L167)

- Storage and scheduler clean-up after commit, each step guarded so it never raises.
  [`account_service.py:213`](../../backend/app/services/account_service.py#L213)

**Shared row deletion**

- FK-safe order now covers roadmaps, articles, revisions and delivery tokens.
  [`clients.py:99`](../../backend/app/db/repositories/clients.py#L99)

- Client delete cleans up with the campaign ids the delete actually removed.
  [`clients.py:320`](../../backend/app/routers/clients.py#L320)

- The cron reuses the same wipe and clean-up.
  [`cleanup.py:121`](../../backend/app/workers/cleanup.py#L121)

- Headless job ids come from one helper shared with publishing.
  [`job_ids.py:6`](../../backend/app/scheduler/job_ids.py#L6)

**API**

- Delete endpoint, rate limited per signed-in user, clears the cookie on success.
  [`account.py:64`](../../backend/app/routers/account.py#L64)

- Rate-limit key from the session, falling back to the IP.
  [`account.py:27`](../../backend/app/routers/account.py#L27)

**Account page**

- Delete flow: one request, navigate first, then clear the cache.
  [`AccountClient.tsx:165`](../../frontend/app/(app)/account/AccountClient.tsx#L165)

- Plan error state replaces the old redirect to /login.
  [`AccountClient.tsx:200`](../../frontend/app/(app)/account/AccountClient.tsx#L200)

- Only a /login path is accepted as the post-delete redirect.
  [`AccountClient.tsx:27`](../../frontend/app/(app)/account/AccountClient.tsx#L27)

- ConfirmModal gains children and a disabled confirm.
  [`ConfirmModal.tsx:19`](../../frontend/components/ui/ConfirmModal.tsx#L19)

- Login notice shown once, then dropped from the URL.
  [`LoginForm.tsx:25`](../../frontend/app/(auth)/login/LoginForm.tsx#L25)

**Settings and legal**

- /settings redirects permanently to /account.
  [`next.config.ts:22`](../../frontend/next.config.ts#L22)

- Privacy page points to the Account page.
  [`privacy/page.tsx:218`](../../frontend/app/(public)/privacy/page.tsx#L218)

**Tests**

- Postgres and SQLite: every child table, scheduler ids, other clients' articles kept.
  [`test_account_deletion.py`](../../backend/tests/db/test_account_deletion.py)

- Service paths: confirmation, Stripe order, compensation, clean-up, email.
  [`test_account_service.py`](../../backend/tests/test_account_service.py)

- Dialog gating, double submit, navigation order, error states.
  [`AccountClient.test.tsx`](../../frontend/__tests__/app/account/AccountClient.test.tsx)
