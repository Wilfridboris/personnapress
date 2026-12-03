---
title: 'Password reset by email'
type: 'feature'
created: '2026-12-02'
status: 'done'
baseline_commit: '7e59654207fa94d7f4c52ca7b3d47b84b99faec9'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** There is no password reset: no link on login, no page, no endpoint. A user who forgets their password is locked out (UX review item 1, section 9).

**Approach:** Add "Forgot password?" on login, a request page, a reset email carrying a signed 60-minute token that dies once the password changes, a page to set a new password, and two backend endpoints. A successful reset signs the user in. No database migration.

## Boundaries & Constraints

**Always:** Same 200 response and same timing for every email on `/auth/forgot-password` (send in a fire-and-forget task, never awaited). Token is a JWT with `type: "password_reset"`, `sub` = user id, `exp` = 60 minutes, `pwf` = password fingerprint (HMAC-SHA256 of the stored `hashed_password` keyed by `JWT_SECRET`, first 16 hex chars, compared with `hmac.compare_digest`). Hash with the existing bcrypt `_hash_password`. Never log the token or reset URL. Copy: sentence case, no em dashes, no double dashes, no emojis, no "please", no "successfully"; brand is PersonnaPress. lucide-react icons only; Paper Style tokens (`bg-paper`, `text-ink`, `text-graphite`, `border-border`, `text-danger`, `text-success`), square corners, existing `Button`/`Input`.

**Ask First:** Adding a DB column or table (session versioning, token store). Changing session lifetime or `get_current_user`.

**Never:** Signing out other sessions (sessions are stateless JWTs with no version; follow-up story). A "password changed" notification email. Email prefill through the URL. Letting Google-only accounts set a password through this flow. Hand-written Alembic revisions.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Known email | Password account | 200 `{"message": ...}`; reset email with token link | Send failure logged, response unchanged |
| Unknown email | No user | Identical 200 body; no email | N/A |
| Google-only | `hashed_password` is None | Identical 200; "sign in with Google" email, no token | Same as known |
| Valid reset | Fresh token, 8 to 128 char password | Password re-hashed, `verified=True`, session cookie set, 200 `{"redirect_url": "/dashboard" or "/onboarding"}` | N/A |
| Expired token | `exp` passed | 400 `TOKEN_EXPIRED` "This reset link has expired. Request a new one." | Page shows invalid-link state |
| Reused token | Password changed since issue (fingerprint mismatch) | 400 `TOKEN_INVALID` "This reset link no longer works. Request a new one." | Same |
| Bad token | Garbage, wrong `type`, unknown user, missing | 400 `TOKEN_INVALID` (same copy) | Same |
| Weak password | Under 8 chars | Client blocks; server 422 as fallback | Inline field error |
| Mismatch | Confirm differs | Client blocks, no request | Inline field error |
| Rate limit | 6th forgot request in a minute per IP; 11th reset | 429 `RATE_LIMIT_EXCEEDED` | "Too many attempts. Wait a minute and try again." |
| Signed in | Valid session cookie | `/forgot-password` redirects to `/dashboard`; `/reset-password` stays open and its success replaces the cookie | N/A |
| Other sessions | Reset done | Existing sessions stay valid until their 7-day expiry; all older reset links die | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/routers/auth.py` -- auth routes; `resend_verification_email` (L37-42) is the model: `@limiter.limit`, `request: Request` first arg.
- `backend/app/services/auth_service.py` -- `_hash_password` L29, `_dummy_verify` L37, `_schedule_welcome_email` L51 (fire-and-forget pattern), `_err` L60, `_issue_session` L92 (cookie + redirect_url), `verify_email_token` L135 (post-verify side effects), `resend_verification` L168 (no-enumeration response), `login_user` L180 (exact-match email lookup).
- `backend/app/core/security.py` -- `create_verification_token`/`decode_verification_token` L49-65 (typed JWT pattern), `ALGORITHM`, `SESSION_EXPIRY_DAYS`. Sessions carry no version; `backend/app/core/dependencies.py` `get_current_user` decodes only (read-only).
- `backend/app/integrations/email.py` -- `build_email_html` L33, `send_verification_email` L163 (model). `settings.APP_URL` builds links.
- `backend/app/schemas/auth.py` -- `RegisterRequest` (8-char rule), `LoginRequest` (128 max).
- `backend/app/db/repositories/models.py` `User` L73 -- `hashed_password` nullable, `google_sub`, `verified` (read-only).
- `backend/app/main.py` L59 -- 429 handler shape (read-only). `backend/app/core/rate_limit.py` -- per-IP slowapi limiter (read-only).
- `backend/tests/test_auth_login.py`, `test_welcome_email.py` -- mock-db service test pattern; `tests/routers/conftest.py` stubs the limiter.
- `frontend/app/(auth)/login/LoginForm.tsx` -- password field L84-97.
- `frontend/app/(auth)/verify-email/confirm/` -- Suspense + `useSearchParams` + `safeRedirectPath` pattern to copy.
- `frontend/lib/api.ts` -- `fetchAPI` (direct to backend, `credentials: "include"`, so the backend cookie lands like login) and `APIError.code` (read-only).
- `frontend/proxy.ts` -- `isPublicRoute` list; signed-in redirect for `/login`, `/register`.
- `frontend/__tests__/app/campaigns/ApprovalPanel.test.tsx` -- vitest mocks for `next/navigation` and `@/lib/api`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/core/security.py` -- add `PASSWORD_RESET_EXPIRY_MINUTES = 60`, `password_fingerprint(hashed)`, `create_password_reset_token(user_id, hashed)`, `decode_password_reset_token(token) -> (user_id, pwf)` raising `JWTError` on wrong type or missing claims -- typed token, single use without storage.
- [x] `backend/app/schemas/auth.py` -- add `ForgotPasswordRequest(email: EmailStr)` and `ResetPasswordRequest(token: str 1..2048, password: str 8..128)`.
- [x] `backend/app/integrations/email.py` -- add `send_password_reset_email(to, token)` (link `{APP_URL}/reset-password?token=...`) and `send_password_reset_google_email(to)`, copy per Design Notes.
- [x] `backend/app/services/auth_service.py` -- add `request_password_reset(email, db)` (lookup like `login_user`, schedule the right email or nothing, fixed message) and `reset_password(token, password, db)` (decode, load user, require `hashed_password` and matching fingerprint, re-hash, set `verified`, run the `verify_email_token` side effects if newly verified, commit, return `_issue_session`).
- [x] `backend/app/routers/auth.py` -- add `POST /auth/forgot-password` (`5/minute`) and `POST /auth/reset-password` (`10/minute`).
- [x] `backend/tests/test_password_reset.py` -- new; cover every backend matrix row plus token helpers and both email builders (resend mocked).
- [x] `frontend/proxy.ts` -- add `/forgot-password` and `/reset-password` to public routes; add `/forgot-password` to the signed-in redirect.
- [x] `frontend/app/(auth)/login/LoginForm.tsx` -- put a "Forgot password?" `Link` to `/forgot-password` on the password label row, right aligned, `text-sm text-graphite underline`.
- [x] `frontend/app/(auth)/forgot-password/page.tsx` + `ForgotPasswordForm.tsx` -- new; request form and check-your-inbox state.
- [x] `frontend/app/(auth)/reset-password/page.tsx` + `ResetPasswordClient.tsx` -- new; metadata `referrer: "no-referrer"`, Suspense around the client; form, invalid-link and success states.
- [x] `frontend/__tests__/app/auth/LoginForm.test.tsx`, `ForgotPasswordForm.test.tsx`, `ResetPasswordClient.test.tsx` -- new; link present, submit payloads, inbox state, rate-limit copy, client validation blocks fetch, token error state, success redirect only to `/dashboard` or `/onboarding`.

**Acceptance Criteria:**
- Given a reset email, when its link is used once, then a second use of the same link returns `TOKEN_INVALID`.
- Given two outstanding reset links, when one is used, then the other returns `TOKEN_INVALID`.
- Given a successful reset, when the user logs in with the old password, then login returns 401 and the new password works.
- Given an unverified password account, when it completes a reset, then it is verified and lands on `/onboarding` signed in.
- Given any forgot-password request, when the response arrives, then the body has no field that differs between known, unknown and Google-only emails.

## Spec Change Log

## Design Notes

**Request page** (`/forgot-password`, title "Reset your password"): H1 "Reset your password"; "Enter the email you use for PersonnaPress. We will send you a link to choose a new password."; field "Email address"; primary "Send reset link" ("Sending..." while busy); `ArrowLeft` + "Back to log in". Empty or invalid email: "Enter your email address." Other failure: "We could not send the link. Try again."

**Check your inbox** (same route, `role="status"`, `MailCheck` icon): H1 "Check your inbox"; "If an account uses {email}, a reset link is on its way. It expires in 60 minutes."; "No email after a few minutes? Check your spam folder or send it again."; secondary "Send again" (then "Sent again."); text button "Use a different email"; "Back to log in".

**Reset page** (`/reset-password?token=`, title "Choose a new password"): fields "New password" (hint "At least 8 characters", `autoComplete="new-password"`) and "Confirm new password"; primary "Save new password" ("Saving..."). Field errors: "Use at least 8 characters." / "The passwords do not match." No token, `TOKEN_EXPIRED` or `TOKEN_INVALID`: H1 "This link no longer works", the server message, primary link "Request a new link" to `/forgot-password`, "Back to log in".

**Success:** `CircleCheck` in `text-success`, H1 "Your password is updated", "You are signed in.", primary "Continue" to the safe `redirect_url` (`router.refresh()` then `router.replace`). The session cookie is already set by the response.

**Reset email:** subject "Reset your PersonnaPress password"; heading "Reset your password"; body "We received a request to reset the password for your PersonnaPress account. The link below works once and expires in 60 minutes." then "If you did not ask for this, ignore this email. Your password stays the same." plus the plain URL; CTA "Choose a new password".

**Google-only email:** subject "How to sign in to PersonnaPress"; body "We received a request to reset the password for your PersonnaPress account. Your account signs in with Google, so there is no password to reset. Use Sign in with Google on the login page." then the ignore line; CTA "Go to log in" (`{APP_URL}/login`).

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest tests/test_password_reset.py tests/test_auth_login.py tests/test_welcome_email.py -q` -- expected: all pass
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- expected: no new failures (includes `test_alembic_autogenerate_drift`, which must stay green because no model changes)
- `cd frontend && npx vitest run __tests__/app/auth` -- expected: all pass
- `cd frontend && npx tsc --noEmit && npm run lint` -- expected: no errors

**Manual checks:**
- Local stack: request a reset, open the link from the Resend log or inbox, set a password, land signed in; reuse the link and see "This link no longer works"; send six requests in a minute and see the rate-limit copy.

## Suggested Review Order

**Token**

- Entry point: a typed 60-minute JWT that carries a fingerprint of the current password hash, so it dies once the password changes.
  [`security.py:90`](../../backend/app/core/security.py#L90)

- The fingerprint key is a subkey derived from `JWT_SECRET`, never the secret itself.
  [`security.py:75`](../../backend/app/core/security.py#L75)

- Decoding rejects a wrong type or missing claims; comparison is constant time.
  [`security.py:100`](../../backend/app/core/security.py#L100)

**Request a link**

- Same 200 body for known, unknown and Google-only emails; the send is fire and forget with a per-address cooldown.
  [`auth_service.py:242`](../../backend/app/services/auth_service.py#L242)

- Background tasks are kept referenced until done, and the token is never logged.
  [`auth_service.py:75`](../../backend/app/services/auth_service.py#L75)

- Reset email and the Google-only notice.
  [`email.py:259`](../../backend/app/integrations/email.py#L259)

**Set a new password**

- Row lock, fingerprint check, re-hash, verify, then the normal session cookie and redirect.
  [`auth_service.py:270`](../../backend/app/services/auth_service.py#L270)

- New password must fit bcrypt's 72-byte limit.
  [`auth.py:33`](../../backend/app/schemas/auth.py#L33)

- Routes with 5 and 10 per minute limits.
  [`auth.py:54`](../../backend/app/routers/auth.py#L54)

**Frontend**

- Request form, inbox state, send-again cooldown and rate-limit copy.
  [`ForgotPasswordForm.tsx:47`](../../frontend/app/(auth)/forgot-password/ForgotPasswordForm.tsx#L47)

- Token is read once then stripped from the URL; invalid-link and success states.
  [`ResetPasswordClient.tsx:76`](../../frontend/app/(auth)/reset-password/ResetPasswordClient.tsx#L76)

- Public routes, and the signed-in redirect for `/forgot-password`.
  [`proxy.ts:20`](../../frontend/proxy.ts#L20)

- 422 field errors exposed to callers.
  [`api.ts:45`](../../frontend/lib/api.ts#L45)

- "Forgot password?" link on login.
  [`LoginForm.tsx:90`](../../frontend/app/(auth)/login/LoginForm.tsx#L90)

**Tests**

- Backend matrix rows, token helpers and both emails.
  [`test_password_reset.py`](../../backend/tests/test_password_reset.py)

- Form, client and proxy cases.
  [`ResetPasswordClient.test.tsx`](../../frontend/__tests__/app/auth/ResetPasswordClient.test.tsx)
