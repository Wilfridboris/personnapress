---
title: 'Account: export my data'
type: 'feature'
created: '2026-12-02'
status: 'done'
baseline_commit: 'd1e5a5898a315292c0d4653ee8ab4a1a19e40eae'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Users cannot get a copy of their data. The privacy page promises a machine-readable export, but the only way to get one is to email support. The export was split off from account delete (`spec-account-delete.md`).

**Approach:** Add `GET /account/export`, which returns one JSON file of everything the signed-in user owns. Secrets and internal storage details are left out, and media are given as links. An "Export my data" button on the Account page downloads it. The privacy page points to it.

## Boundaries & Constraints

**Always:**
- **Response:** an attachment named `personnapress-export-YYYY-MM-DD.json` (UTC date), sent with `Cache-Control: no-store`.
- **Rate limit:** 5 per hour, keyed by `session_rate_limit_key`.
- **Shape:** the top level holds `format_version: 1`, `exported_at`, `account`, `subscription`, `usage` and `clients`.
  - Each client holds its connections, delivery tokens, roadmaps, campaigns (with their posts, media items and published posts with metrics), articles (with revisions), recordings (with their transcript) and clips.
- **Never in the file:**
  - `hashed_password`, `google_sub`, `stripe_customer_id`, `stripe_sub_id`, `github_installation_id`
  - `encrypted_credentials`, `token_hash`
  - `MediaItem.meta`, `PostMetric.raw`, `SourceRecording.audio_parts`, `fingerprint`
  - Clip export internal keys, `Job.result`
  - `CampaignPost.meta.publish_progress`
- **Account flags:** the account section uses `has_password`, `google_linked` and `github_linked` instead of the identifier fields.
- **Media:**
  - Public URLs only: campaign images, article images, media items, clip exports and documents.
  - Media items appear only when their status is ready or missing.
  - Recording audio and uploaded brand files are not included.
- **Transcripts:** `text` and `segments` only. Word-level timings are left out.
- **Encoding:** use Pydantic `model_dump(mode="json")` or the same encoding, never plain `json.dumps` on rows.
- **Copy:** sentence case. No em dashes, double dashes or emojis. Never "please" or "successfully".

**Ask First:**
- A size cap or a streamed, background or emailed export.
- Including word timings, jobs or generation logs.
- Any DB migration.

**Never:**
- Signed URLs for private buckets.
- A zip file.
- Changing the CORS config.
- Exporting another user's data. Every query is scoped through the user's own clients or `user_id`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Full export | Signed in, a client with rows in every child table | 200 attachment with every section; none of the planted secret or internal values appear anywhere in the body | N/A |
| No clients | New account | 200 with `clients: []`, plus account, subscription and usage | N/A |
| No subscription row | Subscription deleted | 200 with `subscription: null` | N/A |
| Other users | A second user with data | None of their rows appear | N/A |
| Rate limit | 6th export in an hour | 429 `RATE_LIMIT_EXCEEDED` | "Too many exports. Try again in an hour." |
| Not signed in | No session | 401 | N/A |
| Download fails | Network or 5xx | Nothing saved | "We could not prepare your export. Try again." |

</frozen-after-approval>

## Code Map

- `backend/app/routers/account.py:27-71` -- `session_rate_limit_key`, `_user_id()`, and the decorator pattern on `/delete`.
- `backend/app/services/account_service.py:101-125` -- ownership queries: jobs by user, client or campaign. Reuse this scoping style for `export_account(db, user_id) -> dict`.
- `backend/app/db/repositories/models.py` -- the field inventory:
  - User 73
  - Subscription 90
  - Client 110
  - PlatformConnection 130
  - Roadmap 153
  - Campaign 178
  - Article 282
  - PublishedPost 318
  - CampaignPost 336
  - MediaItem 408
  - PostMetric 439
  - DeliveryToken 475
  - ArticleRevision 492
  - SourceRecording 532
  - SourceTranscript 586
  - TranscriptionUsage 656
  - Clip 702
  - ClipSuggestionUsage 786
- Safe shapes to reuse:
  - `schemas/clip.py:27` ClipResponse strips the internal export keys.
  - `schemas/campaign.py:299` MediaItemResponse leaves out `meta`.
  - `schemas/article.py:83` ArticleResponse.
  - `schemas/client.py:142` DeliveryTokenResponse. Compute `revoked` from `revoked_at`.
  - `schemas/recording.py:61` RecordingResponse strips the audio paths but still includes `fingerprint`, so drop it.
  - Do not reuse `schemas/job.py` JobResponse: it includes `result`.
- `backend/app/services/clipping/clip_export.py:86` -- `INTERNAL_EXPORT_KEYS`.
- `backend/app/main.py:49-64` -- CORS has no `expose_headers`, so the frontend names the file itself. Also the 429 body.
- `frontend/app/(app)/account/AccountClient.tsx:253-262` -- the new section goes between Help & Support and Delete account. Use the existing `<section aria-labelledby>` and `SECTION_LABEL` h2 pattern.
- `frontend/lib/api.ts:236-258, 313-320` -- the `campaignMediaApi.upload` raw-fetch precedent (`API_BASE`, `credentials: "include"`, `apiErrorFromBody`), and `accountApi`.
- `frontend/components/clipping/export/ClipExportPanel.tsx:54-55, 99-100, 205` -- object URL helpers that can be injected for tests.
- `frontend/app/(public)/privacy/page.tsx:234-247` -- the Access and Portability lines.
- Tests:
  - `backend/tests/db/test_account_deletion.py:50-168`: `db` fixture, `_TABLES`, `_seed`. They do not yet cover SourceTranscript, Clip, `stripe_customer_id`, MediaItem `meta.storage_path`, Clip `export.storage_path`, `audio_parts` or `Job.result`.
  - `tests/routers/test_account.py:29-81, 164-226`: the app fixture and the 429 loop.
  - `frontend/__tests__/app/account/AccountClient.test.tsx:20-43` and `__tests__/lib/accountApi.test.ts`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/services/account_export.py` -- new. Add `export_account(db, user_id) -> dict`, which loads each table once with `IN` queries and assembles the shape. Add a module constant listing the omitted fields, documented once. Log the byte size and the user id, never the email.
- [x] `backend/app/routers/account.py` -- add `GET /account/export` with a 5/hour limit, returning `Response` with the attachment headers.
- [x] `backend/tests/db/` -- move `_seed`, `_TABLES` and the `db` fixture into a shared helper (for example `tests/db/account_seed.py`) and import it from `test_account_deletion.py`.
  - Extend the seed to cover SourceTranscript, Clip, `stripe_customer_id`, `meta.storage_path`, `export.storage_path`, `audio_parts` and `Job.result`, each with a distinctive planted value.
- [x] `backend/tests/db/test_account_export.py` -- cover the full export, no clients, no subscription and the other-users rows.
  - Assert that no planted secret or internal value appears anywhere in the serialized body.
  - Run on SQLite, and on Postgres when it is configured.
- [x] `backend/tests/routers/test_account.py` -- cover the attachment headers, the 401, the 6th call returning 429, and the mount check for `GET /api/v1/account/export`.
- [x] `frontend/lib/api.ts` -- add `accountApi.exportData(): Promise<Blob>` as a raw fetch. On an error, throw `apiErrorFromBody`.
- [x] `frontend/app/(app)/account/AccountClient.tsx` -- add the "Your data" section from Design Notes, with an injectable object URL helper.
- [x] `frontend/app/(public)/privacy/page.tsx` -- add the portability wording from Design Notes.
- [x] `frontend/__tests__/lib/accountApi.test.ts`, `__tests__/app/account/AccountClient.test.tsx` -- cover the request, the blob download with its file name, the busy state, the 429 message and the failure message.

**Acceptance Criteria:**
- Given an export file, when it is parsed, then every client's campaigns, articles with revisions, roadmaps, recordings with transcripts and clips are present with their text content.
- Given a deleted account (spec-account-delete), when the old session calls the export, then no former data appears.

## Design Notes

**"Your data" section:**
- Heading: "Your data".
- Text: "Download a copy of your account, clients, campaigns, articles, plans, transcripts and clips as a JSON file. Images, videos and documents are included as links. Recording audio and uploaded brand files are not included."
- Button: secondary, "Export my data". While busy it reads "Preparing..." and is disabled.
- On success, save the blob as `personnapress-export-YYYY-MM-DD.json` (local date) through an `<a download>` click, then revoke the object URL.
- Errors appear inline with `role="alert"`.

**Privacy wording:**
- Line 247 becomes: "**Portability**: download a machine-readable copy of your data from the [Account page](/account), or ask us for one".

## Verification

**Commands:**
- `cd backend && .venv/Scripts/python.exe -m pytest tests/db/test_account_export.py tests/db/test_account_deletion.py tests/routers/test_account.py -q` -- expected: all pass
- `cd backend && TEST_POSTGRES_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:54322/postgres .venv/Scripts/python.exe -m pytest tests/db -q` (stop the local API first and say so in the report) -- expected: all pass
- `cd backend && .venv/Scripts/python.exe -m pytest -q` -- expected: no new failures
- `cd frontend && npx vitest run __tests__/app/account __tests__/lib/accountApi.test.ts && npx tsc --noEmit` -- expected: clean; lint is clean on the touched files

**Manual checks:**
- Sign in as a scratch user, click Export my data, open the file, and confirm the sections are there and no secret is present.

## Suggested Review Order

**What goes in the file**

- Entry point: one snapshot, every table scoped through the user's clients or user id.
  [`account_export.py:274`](../../backend/app/services/account_export.py#L274)

- Explicit allow-list per section; nothing new reaches the file by accident.
  [`account_export.py:91`](../../backend/app/services/account_export.py#L91)

- Omitted fields documented once and checked by a test.
  [`account_export.py:74`](../../backend/app/services/account_export.py#L74)

- Post meta keeps only public document render facts.
  [`account_export.py:206`](../../backend/app/services/account_export.py#L206)

- Clip export records cut to public keys; drops fingerprint and render facts.
  [`account_export.py:225`](../../backend/app/services/account_export.py#L225)

- A bad legacy row is skipped and logged by id, not fatal.
  [`account_export.py:171`](../../backend/app/services/account_export.py#L171)

- Read-only REPEATABLE READ on Postgres for a consistent export.
  [`account_export.py:256`](../../backend/app/services/account_export.py#L256)

**Delivery**

- Attachment with no-store, 5 per hour per signed-in user.
  [`account.py:80`](../../backend/app/routers/account.py#L80)

- Serialised once; size and user id logged, never the email.
  [`account_export.py:448`](../../backend/app/services/account_export.py#L448)

**Account page**

- Raw fetch: 401, non-JSON and body-read failures become typed errors.
  [`api.ts:328`](../../frontend/lib/api.ts#L328)

- One export at a time, UTC file name, delayed URL revoke, status line.
  [`AccountClient.tsx:187`](../../frontend/app/(app)/account/AccountClient.tsx#L187)

- Privacy page Portability points to the Account page.
  [`privacy/page.tsx:246`](../../frontend/app/(public)/privacy/page.tsx#L246)

**Tests**

- Shared seed plants a recognisable value in every secret and internal field.
  [`account_seed.py`](../../backend/tests/db/account_seed.py)

- Export sections, key sets, other users, deleted account, bad rows.
  [`test_account_export.py`](../../backend/tests/db/test_account_export.py)
