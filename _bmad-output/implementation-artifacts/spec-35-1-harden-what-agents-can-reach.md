---
title: 'Harden what agents can reach'
type: 'bugfix'
created: '2026-12-24'
status: 'done'
review_loop_iteration: 0
baseline_commit: 68498e4b124f9271389d05f9e020ff2d5dba4d11
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Before AI agents get access, three existing gaps must close: the brand voice scraper fetches any address it is given (server-side request forgery), storage object paths are built from raw upload file names, and three operations change an approved post without sending it back to review.

**Approach:** Add a guarded public-web fetch and use it for scraping, make every storage object path safe in one place, and apply the existing `return_to_review` rule to the three missed operations.

## Boundaries & Constraints

**Always:**
- The connection goes to the exact address that was checked, so a DNS answer that changes between check and connect cannot help. This holds for every redirect hop.
- Certificate verification stays on and uses the original host name.
- A Campaign's status change commits in the same transaction as the edit that caused it; the scheduled time and job stay (Story 34-24 rule).
- User messages are plain, without em-dashes or double dashes, and never reveal the blocked address.

**Ask First:** any database migration; any change to publish or schedule behaviour beyond the return to review.

**Never:** loosen `app/core/safe_fetch.py` or its host allow-list; edit private attributes of httpx objects; change who may upload or how many files.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Normal site | public http or https site, redirect to www | same text as today | N/A |
| Private target | host is or resolves (any answer) to a non-public address | no connection opened | `ScrapingError`, plain message |
| Redirect to private | public page redirects to an internal address | refused at that hop | `ScrapingError` |
| Odd URL | other scheme, credentials, port other than 80 or 443 | refused | `ScrapingError` |
| Huge or slow page | body over 5 MB, or the whole scrape over 90 s | stopped while streaming | root page: `ScrapingError`; a blog post: skipped |
| Traversal name | `../<other>/x.txt`, `..\x.md`, `a/b.txt` | that file refused, others still upload | per-file `errors[]` entry |
| Special characters | `50% plan #2?.md` | stored, listed and deleted under that exact name | N/A |
| Approved, video replaced or deleted | a leg's media changed | Campaign returns to `pending_approval`, `scheduled_at` kept | N/A |
| Approved, video unused | no leg changed | status unchanged | N/A |
| Approved, missing text drafted | at least one text written | returns to `pending_approval` | nothing written: unchanged |

</frozen-after-approval>

## Code Map

- `backend/app/services/ingestion.py:135` -- `scrape_website`; root page then up to 10 posts, 5 at a time, `follow_redirects=True`, no address check, no size cap. Only caller: `app/workers/ingest.py:73`, which turns `ScrapingError` into the job message.
- `backend/app/core/safe_fetch.py` -- reuse `is_public_address`; read-only otherwise. It resolves separately from connecting, so do not copy that part.
- `backend/app/integrations/supabase_storage.py:49` -- `_storage_url(path)`; every object call builds `/object/.../{bucket}/{path}` from it. `public_object_url` :37 builds public links that are stored in the database.
- `backend/app/routers/files.py:105,189` -- upload and delete use `f"{client_id}/{filename}"`.
- `backend/app/services/video_assets.py:563` `_swap_replaced_video`, `:612` `delete_video_asset` (calls `strip_media_ref_from_posts`) -- no return to review. Both hold the campaign media lock.
- `backend/app/services/clipping/clip_copy.py:222,241` `write_texts`, `write_leg_captions` return what they wrote; find their caller in the copy worker. Texts are written with Core updates, so re-read the Campaign status under a row lock before deciding.
- `backend/app/services/campaign_review.py:35` -- `return_to_review(db, campaign)`: reuse as is; does not commit.
- `backend/tests/test_ingestion_service.py:128-300` patches `httpx.AsyncClient`; `tests/test_files_router.py`, `tests/test_supabase_storage_video.py`, `tests/test_safe_fetch.py` show local style.

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/core/public_fetch.py` -- new: an `httpx.AsyncBaseTransport` that resolves, requires every answer to be public, then sends to that address with the original Host header and `sni_hostname`; plus a client factory (no environment proxies, no connection reuse, at most 5 redirects) and a capped streaming read -- story 35-3 reuses this for link imports.
- [x] `backend/app/services/ingestion.py` -- scrape through it with the size and total time caps.
- [x] `backend/app/integrations/supabase_storage.py` -- one helper that percent-encodes each segment and refuses empty, `.` and `..` segments, used by every object path; existing stored public links must stay byte-identical for paths the app generates.
- [x] `backend/app/routers/files.py` -- refuse names with a slash, backslash, control character or only dots, per file.
- [x] `backend/app/services/video_assets.py`, `backend/app/services/clipping/clip_copy.py` and its worker -- return to review when something really changed.
- [x] `backend/tests/` -- cover every matrix row, including a real local TLS-free server proving that the pinned address is the one connected to.

**Acceptance Criteria:**
- Given a host whose DNS answer is public when checked and private afterwards, when it is fetched, then only the checked address is ever connected to.
- Given an approved and scheduled Campaign whose video is replaced, when its time comes, then the scheduled run holds instead of publishing.
- Given the full backend suite, when it runs, then no test that passed before fails.

## Spec Change Log

- 2026-12-24, review patches (no loopback): file names are kept under a reversible safe key (`content_files.py`) because Supabase refuses `%`, `#`, `~` and accented letters; the Campaign is locked before its posts in every writer of both; scraper survives malformed links and charsets, follows the redirected host, and parses in its own bounded pool; the page learns the new status after a replace. The Code Map was wrong that the ingest worker reports `ScrapingError` to the user: it only logs it (deferred).
- Checked on local Supabase and Postgres: exact names stored, listed, read and deleted; row lock blocks a second writer and allows child inserts; 124 database tests pass.

## Design Notes

Send to the address by copying the request with `url.copy_with(host=address)`, keeping `Host` and setting `extensions["sni_hostname"]` to the original name. Return the response against the original request, so httpx resolves relative redirects on the original host.

## Verification

**Commands:** (from `backend/`)
- `python -m pytest tests/test_ingestion_service.py tests/test_files_router.py tests/test_safe_fetch.py -q` -- expected: all pass
- `python -m pytest -q` split by folder and run in parallel -- expected: same failures as the baseline, or none

## Suggested Review Order

**Safe website fetch**

- Resolves once, checks every address, connects only to those.
  [`public_fetch.py:136`](../../backend/app/core/public_fetch.py#L136)

- Scrape with page, time and parse limits.
  [`ingestion.py:288`](../../backend/app/services/ingestion.py#L288)

**Storage paths and file names**

- The one way an object path gets into a URL.
  [`supabase_storage.py:64`](../../backend/app/integrations/supabase_storage.py#L64)

- Reversible safe key for names Supabase refuses.
  [`content_files.py:67`](../../backend/app/services/content_files.py#L67)

- Upload refuses unsafe names per file.
  [`files.py:108`](../../backend/app/routers/files.py#L108)

**Return to review**

- Re-reads the status under the Campaign lock.
  [`campaign_review.py:47`](../../backend/app/services/campaign_review.py#L47)

- Replaced video moves an Approved Campaign back to review.
  [`video_assets.py:573`](../../backend/app/services/video_assets.py#L573)

- Delete re-checks posts and status under their locks.
  [`video_assets.py:624`](../../backend/app/services/video_assets.py#L624)

**Page and tests**

- The page follows the new status after a replace.
  [`useMediaTrayUploads.ts:72`](../../frontend/hooks/useMediaTrayUploads.ts#L72)

- Real local servers prove the pinned address.
  [`test_public_fetch.py:90`](../../backend/tests/test_public_fetch.py#L90)

