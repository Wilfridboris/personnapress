---
title: 'Fix double-encoded JSONB writes in campaign_posts'
type: 'bugfix'
created: '2026-12-01'
status: 'done'
baseline_commit: 'ba93a2f6a1739ddd86494aa9eae897832d8a5fcf'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/release-handover-2026-12-01.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Six statements in `campaign_posts.py` bind values as `sa.cast(json.dumps(x), JSONB)`. SQLAlchemy encodes the value a second time, so Postgres receives a JSON string instead of an object or array. Drafts for Thread, Poll and LinkedIn Document are never saved, and every publish record in `meta` (progress, failure, claim, attempt, continuation, checkpoint, timeout) is stored as text the publisher cannot read. Tests miss this because they mock the session or compile SQL without running it.

**Approach:** Pass the Python value straight to a JSONB-typed expression so it is encoded once, in one shared helper used at all six places. Prove it with tests that run the repository functions on a real Postgres database.

## Boundaries & Constraints

**Always:** Encode once. Keep each statement's WHERE guard, `jsonb_set` path, commit and rollback convention, and session synchronization behaviour unchanged. Postgres tests refuse any host other than localhost or 127.0.0.1, skip when no test URL is set, and remove only the rows they create.

**Ask First:** Any change to publish engine logic in `services/publishing.py`, any schema migration, any backfill of existing rows.

**Never:** Touch production or the database named in `backend/.env`. Publish to a live social account. Fix the onboarding preamble here (separate goal, next in the resume order). No data repair: `main` has none of this code, and the branch was never deployed.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Draft into empty leg | content `{}` | 1 row updated, content is the object | N/A |
| Draft into filled leg | content non-empty | 0 rows, content unchanged | N/A |
| Draft after format switch | leg has another format | 0 rows, no row inserted | N/A |
| Record progress | list of steps | `meta.publish_progress` is an array; other keys survive | Rollback and re-raise |
| Record failure | reason text | status failed; `meta.publish_failure` is an object | Rollback and re-raise |
| Claim held by another run | unexpired claim, other token | Not acquired | N/A |
| Claim renew, release, expiry | same token; or expired | Renewed; released; taken over when expired | N/A |
| Attempt, continuation | dict value | Object in `meta`; due continuation found by the sweep query | N/A |
| Stranded leg sweep | progress array, stale row | Leg listed; query does not error on array length | N/A |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/campaign_posts.py` -- all six sites: `update_campaign_post_content_if_empty` (:113), `set_publish_progress` (:337), `set_publish_failure` (:387), `acquire_publish_claim` (:508), `set_publish_attempt` (:565), `set_publish_meta` (:635). `set_publish_progress` docstring describes the broken encoding and needs correcting; `import json` becomes unused.
- `backend/app/services/clipping/clip_copy.py:221` -- read-only: same bug already fixed there with a plain dict.
- `backend/app/services/generation.py:676` `run_format_generation` -- read-only caller; treats 0 rows as "superseded" and completes the job, which is why the failure is silent.
- `backend/app/services/publishing.py:653` -- read-only reader: `list(meta["publish_progress"])` on a string yields characters, so recorded steps are not recognised on resume; :655 ignores a non-dict attempt.
- `backend/tests/services/test_campaign_post_dual_write.py:102`, `test_video_publish_foundation.py:560` -- existing compile-only tests.
- `backend/tests/db/` -- home for new tests. `backend/tests/conftest.py` stubs psycopg2; asyncpg is real.

Evidence, local Postgres 17: `jsonb_typeof(cast(json.dumps({}), JSONB))` is `string`; `cast({}, JSONB)` is `object`. With the current code: draft write returns 0, claim renew returns False, release removes nothing, the continuation sweep returns an empty list.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/db/repositories/campaign_posts.py` -- add a private helper returning `sa.cast(value, JSONB)` with a short comment on why the value is never pre-serialized; use it at all six sites; correct the docstring; drop the unused import -- a cast (not a bare `== {}`) keeps the WHERE clause unevaluable in Python, so session synchronization stays as today.
- [x] `backend/tests/db/test_campaign_posts_postgres.py` -- new opt-in tests (env `TEST_POSTGRES_URL`) covering every matrix row on a real database -- the only level that catches this.
- [x] `backend/tests/db/test_campaign_posts_jsonb_encoding.py` -- always-run test: each of the six statements binds a dict or list that the Postgres JSONB processor encodes exactly once -- protects runs without Postgres.
- [x] `_bmad-output/implementation-artifacts/release-handover-2026-12-01.md` -- mark finding 2 fixed, record the wider impact and the test command.

**Acceptance Criteria:**
- Given the local app, when Thread for X is selected, then the draft appears and survives a reload; the same holds for an X Poll and a LinkedIn Document (with its PDF rendered).
- Given the previous code, when the new Postgres tests run against it, then they fail.
- Given no `TEST_POSTGRES_URL`, when the full backend suite runs, then it passes and the Postgres tests are skipped.

## Verification

**Commands** (from `backend`):
- `.venv/Scripts/python -m pytest -q` -- expected: no failures
- `TEST_POSTGRES_URL=<local url> .venv/Scripts/python -m pytest -q tests/db/test_campaign_posts_postgres.py` -- expected: all pass, none skipped

**Manual checks:**
- Browser walk of Thread, Poll and Document drafting on the local app, with a reload after each.

## Suggested Review Order

**Encoding**

- Single place every JSONB value is bound, once, and only from dict or list.
  [`campaign_posts.py:32`](../../backend/app/db/repositories/campaign_posts.py#L32)

- Cleans characters Postgres refuses, so a failure record is never lost.
  [`campaign_posts.py:14`](../../backend/app/db/repositories/campaign_posts.py#L14)

**Where it is used**

- Draft guard: an empty leg now matches, so drafts are saved.
  [`campaign_posts.py:142`](../../backend/app/db/repositories/campaign_posts.py#L142)

- Publish claim: holder can renew, release; expiry works.
  [`campaign_posts.py:537`](../../backend/app/db/repositories/campaign_posts.py#L537)

- Recorded steps become a real array, readable on resume.
  [`campaign_posts.py:366`](../../backend/app/db/repositories/campaign_posts.py#L366)

**Tests**

- Runs the real functions on local Postgres only.
  [`test_campaign_posts_postgres.py:50`](../../backend/tests/db/test_campaign_posts_postgres.py#L50)

- Always-run check that each value is encoded once.
  [`test_campaign_posts_jsonb_encoding.py:41`](../../backend/tests/db/test_campaign_posts_jsonb_encoding.py#L41)
