---
title: 'Connecting GitHub proves the person can use the installation'
type: 'bugfix'
created: '2026-12-28'
status: 'ready-for-dev'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent; Boris delegated approval for Epic 36 on 2026-12-28">

## Intent

**Problem:** `POST /clients/{id}/connections/github` accepts any installation number that no other customer uses, so somebody can claim a stranger's new installation and publish to its repositories. An installation that an organization owner approves later never connects.

**Approach:** Run GitHub's normal user sign-in ourselves. The backend exchanges the code, reads which installations and repositories this person can write to, throws the user token away, and accepts only those. It switches on when `GITHUB_APP_CLIENT_SECRET` is set; without it today's flow stays, narrowed.

## Boundaries & Constraints

**Always:** The proof is checked in the backend, also on a direct POST. State and PKCE on the flow we start. The user token is never stored or logged. Existing connections keep publishing; an unproven stored number is asked to prove itself once, at the next connect. Only repositories with push permission are offered and accepted.

**Ask First:** nothing; decide and record in Design Notes.

**Never:** Do not require GitHub's "Request user authorization during installation" option (it switches the Setup URL off). Do not trust `installation_id` from an address except to preselect. Do not revoke or disconnect anybody. No em-dashes, double dashes or emojis in copy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Secret set, one installation | Valid code and state | Connected, proven, repositories the person can push to | N/A |
| Several installations | Valid code | The person chooses; the choice carries a signed token (10 min) bound to the user | A number not in the token: 403 |
| None yet | Valid code, empty list | Sent to the install page, then back through sign-in | N/A |
| Direct POST of a number | Secret set, no proof | 403 `GITHUB_PROOF_REQUIRED` | The page starts the sign-in |
| Reconnect | Number already proven for this user | Connects with no new sign-in | N/A |
| Organization approved later | Requester clicks Connect again | The installation is listed and connects | N/A |
| Two people of one organization | Both prove access | Both connect; no 409 | N/A |
| Bad code | GitHub answers 200 with an error body | 502 with a plain reason, nothing stored | N/A |
| State missing or wrong | Callback, also `setup_action=update` | Refused, or sign-in starts again once | N/A |
| Repository not on the list | `select_github_repo` with another name | 403 | N/A |
| Secret not set | New number | Old rules, plus: the installation must be under 60 minutes old | 403 with a plain reason, warning in the log |

</frozen-after-approval>

## Code Map

- `backend/app/routers/publishing.py` -- installation id 1062, `_belongs_to_somebody_else` 1109-1134, `connect_github` 1137-1189 (resets the repository at 1170), `select_github_repo` 1192, repository list, X callback 385-430 (PKCE pattern to copy)
- `backend/app/integrations/github.py` -- app JWT, installation token, calls
- `backend/app/core/config.py:97-100` -- GitHub settings; add `GITHUB_APP_CLIENT_SECRET` (optional) and name it in `backend/.env.example`
- `backend/app/db/repositories/models.py` -- `users.github_installation_id`; add when it was proven
- `backend/app/routers/webhooks.py:52-113` -- `installation.deleted` clears the number; clear the proof too
- `frontend/app/api/auth/github/route.ts`, `callback/route.ts` (state-less update exception at line 30), `frontend/components/publishing/GitHubConnect.tsx:163-181`, `PlatformConnectionsClient.tsx:126` (approval text)
- Tests: `backend/tests/db/test_github_installation_owner.py`, `backend/tests/routers/test_publishing.py:49-120,246-350`, `frontend/__tests__/app/api/auth/{githubInUse,connectionStateLost}.test.ts`
- GitHub: `GET /user/installations`, `GET /user/installations/{id}/repositories` (`permissions.push`), both paged; https://docs.github.com/en/rest/apps/installations

## Tasks & Acceptance

**Execution:**
- [ ] `backend/alembic/versions/` -- made with `alembic revision -m`; one nullable column for the proof time on `users`
- [ ] `backend/app/integrations/github.py` -- exchange code, list installations and writable repositories, read one installation's age
- [ ] `backend/app/routers/publishing.py` -- start (gives the authorize address or none), callback, proof rule on connect, repository rule
- [ ] frontend files above -- flow, chooser, honest approval text ("Come back and click Connect again once an owner approved it."). Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills
- [ ] `docs/launch-runbook.md` -- owner steps: client secret, exact Callback URL, keep the Setup URL and "Redirect on update", leave the option off; removing the secret is the way back
- [ ] tests -- every matrix row, plus the uninstall webhook

**Acceptance Criteria:**
- Given the secret is set, when anybody posts a number they cannot prove, then nothing is stored.
- Given the secret is not set, when a customer connects a fresh installation, then it works as today.
- Given a connection from before this change, when it publishes, then nothing is asked.

## Spec Change Log

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/db/test_github_installation_owner.py tests/routers/test_publishing.py tests/routers/test_webhooks.py tests/test_connection_health.py` -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/app/api/auth __tests__/components/publishing` -- expected: all pass
