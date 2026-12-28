---
title: 'Verifying an email no longer keeps a password chosen by somebody else'
type: 'bugfix'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'b8d73653c412a9e029655308de3770bc0572ff39'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** Anyone can register somebody else's address with their own password. When the owner clicks the link in the email, the account is verified with that password still working, so the stranger can sign in. The link also signs in whoever opens it, again and again, for 24 hours, and it acts on page load, so a mail scanner can trigger it.

**Approach:** Opening the link changes nothing. The browser that signed up confirms with one click. Any other browser gives the password chosen at sign-up, or sets a new one. A verified account is never signed in by the link.

## Boundaries & Constraints

**Always:** The password that works after verification belongs to a person who controls the inbox and either signed up in this browser, knew the password, or set it now. GET never verifies and never signs in. Setting a new password here revokes agent tokens and OAuth connections, exactly like a password reset. Welcome email and contact side effects run once, at first verification. The AI-app return (`login_return`) and onboarding redirects keep working.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Do not log tokens or passwords. Do not change Google sign-in or the reset flow. No database migration. Do not end ordinary sessions of other accounts. No em-dashes, double dashes or emojis in copy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Same browser | Unverified, sign-up cookie matches the user and the current password | One click verifies, keeps the password, signs in | N/A |
| Other browser, knows the password | No cookie, right password | Verifies, signs in | Wrong password: 401, stays unverified |
| Did not sign up | No cookie, new password | Password replaced, old one refused, agent access revoked, verified, signed in | Same rules as reset (8 characters, 72 bytes) |
| Nothing given | No cookie, no password | 403 `PASSWORD_REQUIRED`, account untouched | The page shows the form |
| Cookie of another account | Cookie for user A, link of user B | Treated as no cookie | N/A |
| Already verified | Valid link again | 200 `already_verified`, no session, link to Log in | N/A |
| Expired, forged, or account deleted and made again | Token does not name this user id | 400 as today, with resend | N/A |
| Link sent before this release | Token with the email only | Same rules as a new link | N/A |
| Mail scanner | GET on the page or on the API | Nothing changes | GET answers 405 or 410 |
| Two clicks at once | Same token twice | One verification, one welcome email | Row lock |
| Register with a password over 72 bytes | 73 bytes | 422 with the reset page's message | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/services/auth_service.py` -- register 167-189, `verify_email_token` 192-222 (signs in again at 214-215), resend 225-234, reset 259-329 (row lock 302-307, revocation), login 332-369, Google 372-422 (read only)
- `backend/app/core/security.py` -- email token 100-116 (email, type, 24 h); password fingerprint 127-164 to reuse for the cookie
- `backend/app/routers/auth.py` -- register 36, `GET /auth/verify-email` 42; rate limits
- `backend/app/schemas/auth.py` -- `RegisterRequest` line 6 has no 72-byte rule; reuse the reset validator
- `backend/app/integrations/email.py` -- verification email near 165
- `frontend/app/(auth)/register/RegisterForm.tsx:63` -- calls the API without `credentials: "include"`; a cookie would not be stored
- `frontend/app/(auth)/verify-email/confirm/` -- `VerifyEmailConfirmClient.tsx:21-45` verifies on load through `frontend/app/api/auth/verify-email/route.ts`
- `frontend/app/(auth)/reset-password/` -- `ResetPasswordClient.tsx` form to copy; `page.tsx:9` no-referrer; line 96 removes the token from the address
- `frontend/proxy.ts` -- `login_return`
- Tests: `backend/tests/test_welcome_email.py:104-135`, `test_password_reset.py`, `test_google_sign_in.py` (its `world` fixture), `frontend/__tests__/app/auth/{RegisterForm,VerifyEmailClient,VerifyEmailConfirmClient,signUpReturn}.test.tsx`

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/core/security.py` -- put the user id in the email token; add a signed sign-up cookie value (user id, password fingerprint, 24 h)
- [x] `backend/app/services/auth_service.py` -- one verify function for the matrix, under a row lock; look up emails without regard to case in register, login and resend, as reset does
- [x] `backend/app/routers/auth.py`, `schemas/auth.py` -- `POST /auth/verify-email` {token, password?, new_password?}, 10 a minute; GET made inert; register sets the cookie (httpOnly, lax, secure in production, `COOKIE_DOMAIN`), verify clears it; 72-byte rule; resend cooldown per address like reset
- [x] `backend/app/integrations/email.py` -- add "If you did not sign up, ignore this email."
- [x] `frontend/app/(auth)/**`, `frontend/app/api/auth/verify-email/route.ts` -- "Confirm your email" button; on `PASSWORD_REQUIRED` a form titled "Enter the password you chose", with "Set a new password instead"; verified accounts get a Log in link; no-referrer and token removed from the address. Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills and use the existing kit components
- [x] tests -- every matrix row at route level, and the page states

**Acceptance Criteria:**
- Given a stranger registered my address, when I open the link and set a password, then the stranger's password is refused.
- Given I sign up and open the link in the same browser, when I click once, then I land where I land today.
- Given the page is opened and nothing is clicked, then no request that changes the account is sent.

## Spec Change Log

## Design Notes

- The page posts straight to the API, as the reset page does. Through the Next.js route every person would share one address in the limit of 10 a minute. That route now only answers GET with 410 and "Reload this page to confirm your email.", for a page still open from the earlier release.
- **Release order: backend first, website straight after.** In between, the old page calls GET on the API, which answers 410 with "Reload this page in a minute." and changes nothing. The other way round, the new page would post to an API that has no such route.
- The sign-up cookie belongs to the API's host alone, not to `COOKIE_DOMAIN` as the task above says: a sibling subdomain could plant one. On https it is named `__Host-signup_browser`, on http `signup_browser`. `APP_URL` decides which.
- Sign-ups for one address, whatever its capitals, wait for each other on a Postgres advisory lock. No migration, so the database itself still accepts two spellings.
- A sign-up for an address that nobody confirmed yet still answers 400 `EMAIL_ALREADY_EXISTS`, with `detail.awaiting_confirmation`. The form then offers a new link.
- `get_current_user` refuses a token without `user_id`, so a link or a cookie signed with the same key is no session anywhere.
- `/verify-email?new=1` asks for the address first, and never says that a link was sent before one was asked for.
- A new password wins over a password, and a password over the cookie: what the person types is always checked.
- The cookie is cleared only when it names the account of the link. A sign-up for another account in the same browser keeps its one click.
- The id in the link is the claim `uid`, never `user_id`, which is what a session is read by.
- The 403 `PASSWORD_REQUIRED` carries the address, which the link names already, so the page can say whose password it asks for.
- Should two accounts differ only by case, the one written as typed comes first, then a verified one. A login takes one with a password before all that. New accounts keep the address as typed; Google sign-in still looks for the exact address.
- A failed verification email logs the user id and the error class only. The old log line put the link's variables in error reports.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/test_welcome_email.py tests/test_password_reset.py tests/test_google_sign_in.py` plus the new file -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/app/auth __tests__/proxyLoginReturn.test.ts` -- expected: all pass

## Suggested Review Order

1. `backend/app/services/auth_service.py` -- `verify_email`: the order new password, password, sign-up cookie, under the row lock
2. `backend/app/core/security.py` -- the link token (`uid`, never `user_id`) and the host-only sign-up cookie
3. `backend/app/core/dependencies.py` -- a session must carry `user_id`
4. `backend/app/services/auth_service.py` -- register (lock, waiting accounts), login lookup, resend after the response
5. `frontend/app/(auth)/verify-email/confirm/VerifyEmailConfirmClient.tsx` -- the states, checked by Sally
6. `backend/tests/test_verify_email.py`

Release: backend first, website straight after.
