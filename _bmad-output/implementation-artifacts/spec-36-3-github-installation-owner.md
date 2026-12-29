---
title: 'Connecting GitHub proves the person can use the installation'
type: 'bugfix'
created: '2026-12-28'
status: 'in-review'
baseline_commit: 'd4df5fd9cb8d6160f91844de010247dd2d484285'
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
- [x] `backend/alembic/versions/` -- made with `alembic revision -m`; one nullable column for the proof time on `users`
- [x] `backend/app/integrations/github.py` -- exchange code, list installations and writable repositories, read one installation's age
- [x] `backend/app/routers/publishing.py` -- start (gives the authorize address or none), callback, proof rule on connect, repository rule
- [x] frontend files above -- flow, chooser, honest approval text ("Come back and click Connect again once an owner approved it."). Load the `bmad-agent-ux-designer` and `frontend-design:frontend-design` skills
- [x] `docs/launch-runbook.md` -- owner steps: client secret, exact Callback URL, keep the Setup URL and "Redirect on update", leave the option off; removing the secret is the way back
- [x] tests -- every matrix row, plus the uninstall webhook

**Acceptance Criteria:**
- Given the secret is set, when anybody posts a number they cannot prove, then nothing is stored.
- Given the secret is not set, when a customer connects a fresh installation, then it works as today.
- Given a connection from before this change, when it publishes, then nothing is asked.

## Spec Change Log

## Design Notes

- **One address for both returns.** The Callback URL and the Setup URL are both `/api/auth/github/callback`; the state cookie says which return is expected. A `code` counts only when the cookie holds a PKCE verifier.
- **The page asks for the outcome.** The callback leaves the code in an HttpOnly cookie and goes to `/clients/{id}/connections?github=<flow>`; the page then posts to `/api/auth/github/finish`. The choice token holds the writable repositories, which do not fit in a cookie or an address.
- **The writable list is kept.** The user token is gone after the sign-in, so the repositories are stored in the connection's encrypted credential (`writable_repos`, id and name) with the time GitHub confirmed them (`writable_at`). Offered = that list cut to what the installation still has, matched by GitHub's id.
- **Reconnect after every connection was removed.** The number is still proven, but the list went with the connection, so connecting asks for the sign-in at once.
- **"Refresh this list or use another GitHub account"** under the repository list always shows the chooser. Without it, somebody with a proven personal account could never reach an organization that was approved later.
- **Accounts that cannot be used** (read only, suspended) stay in the chooser with the reason. An organization that refuses its list (single sign-on, for example) or does not answer in time says that instead, and the others still count. Only a failed exchange or a failed list of installations ends the sign-in with 502.
- **Update without a state** stores nothing while the secret is not set, because the number would be unproven. When one Client waits on the install page, the browser goes to its Connections page, which loads the repositories again.
- **Without the secret** "new" means: not the account's number and not in one of the person's connections. `select_github_repo` then checks the installation's own list.
- **Proof belongs to one number.** Storing another number without a sign-in clears it.

Decided after the reviews of 2026-12-28:

- **A. Proof lasts 30 days** for connecting and reconnecting. After that the answer is 403 `GITHUB_PROOF_REQUIRED` and the page starts the sign-in. Connecting again does not make it younger. Existing connections keep publishing and are never asked.
- **B. One refusal without the secret.** An unknown number that is in use, too old or unreadable gets the same status, code (`GITHUB_INSTALLATION_NOT_ACCEPTED`) and text; the reason is only in the log. The connect and callback routes allow 10 requests a minute for each person. The backend warns at startup when the GitHub App has no client secret.
- **C. Nobody is revoked.** `docs/launch-runbook.md` has a read-only query that lists installations used by more than one account, to look at before the release.
- **D. When an account connects by itself:** GitHub lists exactly one account, it can be used, and no chosen repository would be replaced. Otherwise the person chooses, and every account that cannot be used says why. The same installation keeps its repository and settings while the repository is still allowed.
- **The stored list counts with or without the secret,** so removing the secret opens no other repository.
- **The choice token is encrypted** with the credential key, not a signed JWT: it names private repositories, and it can never pass for a session.
- **The start is a click on our own page.** The start route refuses any other `Sec-Fetch-Site`. After an install the callback starts the sign-in itself, because a redirect that began at github.com looks cross-site.
- **Every sign-in has its own cookies,** named after its state, so two tabs do not break each other.
- **Answers from GitHub change only their own fields.** The credential is read again under a lock (`app/services/github_connection.py`); 409 `GITHUB_CONNECTION_CHANGED` when the installation changed meanwhile.
- **Approval text.** "GitHub asked an owner of the organization to approve PersonPress. Once they have, come back and click Connect GitHub." It stays on the card, per Client and per browser, until GitHub is connected.

Decided after the design review of 2026-12-28:

- **Results stand in the card.** The address carries only a key (`?github=<key>`), never a text, so a link cannot put words on the page. Only success is a toast.
- **`github_account`** in the connection list names the account from the chosen repository, or else from the login stored at the sign-in. Connections from before show no account until a repository is chosen.
- **Another repository starts clean.** "Change where it posts" can switch the repository of a working connection, so choosing one with another GitHub id drops the framework, the folder and the direct commit setting of the old one. A renamed repository keeps them.
- **`missing`** in the callback answer is the installation number GitHub does not list yet, or null. The next check sends it along, only to preselect.

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python -m pytest -q -p no:cacheprovider tests/db/test_github_installation_owner.py tests/routers/test_publishing.py tests/routers/test_webhooks.py tests/test_connection_health.py` -- expected: all pass
- `cd frontend && npx tsc --noEmit && npx vitest run __tests__/app/api/auth __tests__/components/publishing` -- expected: all pass

## Suggested Review Order

**Ownership**

- Which accounts a person really controls on GitHub
  [`github_sign_in.py:135`](../../backend/app/services/github_sign_in.py#L135)

- How long that proof counts
  [`github_sign_in.py:111`](../../backend/app/services/github_sign_in.py#L111)

- One lock for every change of the connection
  [`github_connection.py:44`](../../backend/app/services/github_connection.py#L44)

**Tests**

- Attacks and races
  [`test_github_sign_in.py:279`](../../backend/tests/db/test_github_sign_in.py#L279)
