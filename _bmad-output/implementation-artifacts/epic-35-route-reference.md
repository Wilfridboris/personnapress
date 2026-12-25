# MCP-over-REST reference (read-only; nothing changed)

Paths are relative to `C:\code\PersonnaPress\backend\app\`. Findings come from reading code, except three marked **[ran]**. Nothing was tested against live Supabase or production.

## Verdict
In-process ASGI reuse is viable: routes read only `user_id` from the session cookie. Five things must be designed around:
1. **BackgroundTasks block an `httpx.ASGITransport` call until the job ends [ran]**: a 1.5 s task made a 202 take 1.5 s, with and without BaseHTTPMiddleware.
2. "Edit returns the Campaign to review" covers most edits but **not all** (side doors below).
3. Rate limits would pool all MCP users under one address.
4. `/mcp` redirects to `/mcp/` with a 307 when mounted **[ran]**.
5. Account deletion anonymizes the user row, so an FK cascade will not remove tokens.

## 1. Routes (prefix `/api/v1`)
D = draft is safe. F = must be full. D* = draft with a precondition.

**Clients, voice, files** (`routers/clients.py`, `files.py`, `images.py`, `publishing.py`)

| Route | Fields | Result | Lvl |
|---|---|---|---|
| GET `/clients` :116, `/clients/{id}` :191, `/{id}/dashboard` :241 | none | `brand_voice_profile_status` ready/analyzing/incomplete; plan limits | D |
| POST `/clients` :155 | name 1-255, website_url? | 201; `job_id` if URL given | D |
| PATCH `/clients/{id}` :340 | name, website_url, confirm_url_change, brand_voice_profile (dict) | A confirmed URL change **sets the voice profile to null** and re-ingests | D, but consider hiding the URL change |
| POST `/{id}/ingest` :450, `/{id}/questionnaire` :494 | questionnaire: tone_sliders{formal_casual, professional_friendly, concise_elaborate: 1-5}, sample_texts[], reference_urls[] (put in the prompt as text, not fetched) | 202 job; returns an already running ingestion job | D |
| POST `/{id}/voice-preview` :849 | none | Immediate (10 s LLM timeout); 404 `NO_BVP`; 502 | D |
| PATCH `/{id}/roadmap-config` :649 | counts 0-14, blog_enabled, images_enabled, timezone? | 409 `PLAN_GENERATING` | D |
| POST/GET/DELETE `/{id}/files` files.py:105/161/189 | multipart `files`; .txt/.md/.docx; 5 MB; 10 files | Immediate, per-file `errors[]` | D |
| POST `/{id}/images` images.py:157 | multipart `file`; png/jpg/webp; 5 MB; magic bytes | `{url, path}` | D |
| GET `/clients/{id}/connections` publishing.py:168 | none | platform, connected, account_identifier, health | D |

**Jobs:** GET `/jobs/{id}` (jobs.py:18). Statuses: `pending`, `in_progress`, `scheduled`, `complete`, `failed`; also `error_details`, `result`.

**Campaigns** (`routers/campaigns.py`)

| Route | Fields / rules | Lvl |
|---|---|---|
| POST `/campaigns` :290 | client_id; brain_dump 20-10000; target_keyword ≤200; target_audience, secondary_keywords ≤500; campaign_type `blog_full`/`social_only`; skip_image; target_word_count `300-500`/`600-1000`/`1500-2500`; article_template `standard`/`how-to`/`listicle`/`thought-leadership`; generation_mode `generate`/`assist`. 202 `{campaign_id, job_id}` | D |
| GET `/campaigns` :371, `/{id}` :560, `/{id}/post-formats` :1491 | The last returns per-platform `validation`, `format_limits`, `media_refs`, `job_id`, `included` | D |
| PATCH `/{id}` :649 | blog_html ≤200k, blog_title ≤300, x/linkedin/facebook/threads_post and instagram_caption ≤5000. Status pending_approval/approved/failed/partially_published | D* |
| PATCH `/{id}/image` :752 | image_url (own storage only), image_alt ≤500. **No status check** | D* |
| POST `/{id}/image/regenerate` :808 | Synchronous image generation; counted limits | D* |
| POST `/{id}/approve` :857 | From pending_approval | **F** |
| POST `/{id}/reject` :903 | **Cancels a kept schedule** | F if scheduled |
| POST `/{id}/restore` :980 | Week-plan posts only; back to pending | D |
| POST `/{id}/regenerate` :1018, `/revoice` :1073 | New Campaign, 202. **revoice has no trial or Campaign-limit check** | D (omit revoice) |
| POST `/{id}/clip-copy` :331 | Drafts empty text for media Campaigns | D* |
| PATCH `/{id}/post-formats/{platform}` :1559 | `post_format`; may return `job_id` for thread/poll/document | D* |
| POST `.../{platform}/document/regenerate` :1818 | redraft bool; 202 | D* |
| PUT `.../{platform}/content` campaign_destinations.py:426 | Thread `{posts:[{text}]}` or Poll `{question, options, duration_minutes}` | D* |
| PUT `.../{platform}/inclusion` campaign_destinations.py:272 | `included` | D*/F |
| PUT `.../{platform}/media` campaign_media.py:372 | items[{media_item_id, caption?}] ≤50, caption?, share_to_feed? | D* |
| `/{id}/media-items` GET/POST/PATCH/DELETE campaign_media.py:154/166/228/301 | POST multipart `file`, `alt`; pool max 100 | D* |
| `/{id}/videos` GET, `/uploads`, `/{item}/confirm`, DELETE campaign_videos.py:74/92/133/172 | See section 3 | D* |

**Media-first** (`routers/media_campaigns.py`, prefix `/clients/{id}`): `media-staging/images` :96, `media-staging/videos/uploads` :119, `media-staging/videos/{sid}/confirm` :146, DELETE `media-staging` :178, `media-campaigns/plan` :200, `media-campaigns` :219. All D.

**Media an agent brings** (`routers/media_imports.py`, added by 35-3): all D, same Campaign rules as a video upload. Nothing here changes a post.

| Route | Fields | Result |
|---|---|---|
| POST `/clients/{id}/media-imports` | `link` (public http or https, ≤8192) | 202 `{job_id}`. The finished `media_import` job's `result`: kind, byte_size, media_token, expires_at, and for a video duration_seconds, width, height |
| POST `/campaigns/{id}/media-imports` | `link` | 202 `{job_id}`. The finished job's `result`: campaign_id, media_id, kind, byte_size, and the video facts. The file is in the Campaign's media and in no post |
| POST `/clients/{id}/image-uploads`, `/campaigns/{id}/image-uploads` | filename, content_type `image/png`/`image/jpeg`/`image/webp` | 201 `{upload: {method: PUT, url, headers, expires_in_minutes}, upload_token}`. Private bucket `image-uploads` |
| POST `/clients/{id}/image-uploads/confirm` | upload_token | Same shape as a staged image: `{token, url, name, staged_id, expires_at}` |
| POST `/campaigns/{id}/image-uploads/confirm` | upload_token | The media item. A repeat returns the same one |

- Imports: 3 open ones per user (429 `TOO_MANY_IMPORTS`), one of them running and the others waiting, 2 running in the whole process. 60 in 24 h per user (429 `DAILY_IMPORT_LIMIT`), 20 starts a minute. A Campaign full of both kinds is refused at the start (422 `MEDIA_FULL`), a full kind once the type is known. A failed job has its plain reason in `error_details`. The link is never stored or logged.
- An import may take 15 minutes to download and 15 to store, and stops below 1 MB a minute. The server must send the file as it is (no `Content-Encoding`). Files over 6 MB go to Storage in parts of 6 MB.
- Image uploads: 60 calls a minute per user, and at most 120 starts an hour on each start route. Path `unchecked/{user_id}/{upload_id}`. Wrong type, empty or over 5 MB: 422 and the file is deleted. A full Campaign (422 `MEDIA_POOL_FULL`) and a Storage error (503 `STORAGE_UNAVAILABLE`) keep it, so it can be confirmed again. Not confirmed: swept after about 4 h.
- A worker writes a sign of life on its job every 30 s. `media_import_recovery` (scheduler, at the start and every 2 minutes) fails imports whose sign is older than 3 minutes and unchanged in two runs in a row, and deletes what they stored, so after a crash a job can stay open for about 7 minutes. A normal stop ends them at once. The file of a failed import is deleted again 5 minutes later, or until Storage confirms it. Notes for this are in the job's `result` under names that start with `_`; `GET /jobs/{id}` leaves them out. The same clean-up covers confirmed Campaign images, through a short `image_upload` job.
- Temporary files are in `MEDIA_IMPORT_DIR` (empty: `/var/tmp`). An import is refused when less than 1 GB would stay free there for a video, or 100 MB for an image.

**Publishing** (`routers/publishing.py`): all **F**

| Route | Requires / fields |
|---|---|
| POST `/campaigns/{id}/publish` :1619 | approved/published; `platforms?`; 202 job |
| POST / PUT / DELETE `.../publish/schedule` :1708 / :1854 / :1797 | `scheduled_at` with timezone, `platforms?`. No platforms (or `[]`) means **all connected** |
| POST `.../publish/retry` :1967 | platform, `post_again_anyway`; failed/partially_published; max 3 attempts. Never set the override without a human |
| POST `.../publish/github` :1418 | mode `pr`/`commit`, author?, categories?; approved. No trial check |
| POST `.../publish-headless` :2128 | `scheduled_at?`; immediate; makes a public Article |

**Roadmaps** (`routers/roadmaps.py`): GET list :324, POST :370 (D), GET one :423, POST `/{id}/approve` :504 (**F**: approves *and* schedules the whole week).

**Articles** (`routers/articles.py`): reads :78, :118, :210, :230 are D. **PATCH :138 and revision restore :253 are F.**

**Analytics** (`routers/analytics.py`): `/analytics/clients/{id}/summary` :37 and `/posts` :53. D.

### Side doors for a draft token
Scheduled runs hold when the Campaign is `pending_approval` (`workers/publish.py:211`), and most edits call `return_to_review` (`services/campaign_review.py:35`). Exceptions:

1. **Video replace.** An upload with `replaces_id`, then confirm, swaps the video in unpublished legs with **no return_to_review** (`services/video_assets.py:563`; route campaign_videos.py:133). A scheduled, approved post could go out with an unapproved video.
2. **Video delete** strips it from approved legs with no return to review (`video_assets.py:612`).
3. **clip-copy on an approved Campaign** writes empty columns and captions without return to review (`services/clipping/clip_copy.py:222-285`).
4. **Article PATCH** can set `status: published` and edits live content at once. Editing a *hidden* article waiting on a scheduled headless publish does not touch the Campaign, so the edit goes live unapproved. Restore has the same effect.
5. **Inclusion=false** on a failed/partially_published Campaign can flip it to `published` and create an Article, which defaults to published (campaign_destinations.py:203, :327; `services/articles.py:74`).
6. **Edits to a scheduled Campaign** never publish, but they silently hold the post past its time. Reject cancels it.
7. Edits to failed/partially_published Campaigns do not return to review, so a later full-level retry sends them.
8. `approve` blocks only on an active clip-copy job. An ordinary Campaign can be approved while generation is still running, so the tool should wait for the job.

**Suggested rule:** draft writes require `status == pending_approval` and `scheduled_at is None`. Article writes are full. Also fix 1-3 in the service layer: a tool-side pre-read is not atomic, and the web UI has the same gap.

## 2. Sequences

**Brain dump to blog plus social**
1. POST `/campaigns`: the Campaign is `pending_approval` from the start. Poll the job to `complete` (a failed job leaves the Campaign `pending_approval`).
2. GET Campaign and post-formats; edit.
3. [F] approve → `approved`.
4. [F] publish → job → `published`, `partially_published` or `failed`.
- Publishing a blog Campaign also creates the hosted Article. GitHub is a separate call.

**Media-first, images**
1. Stage each image → `token` (24 h).
2. Plan `{items:[tokens]}` (≤20 images, ≤5 videos) → per platform: `formats`, `chosen_format`, `text_only`, `reason`.
3. Create `{items, platforms:[{platform, post_format}], text_only:[], note ≤2000}` → `{campaign_id, job_id}`. Idempotent by staged id: 201 new, 200 repeat.
4. The copy job writes text; approve returns 409 `CLIP_COPY_RUNNING` until it ends. Then approve and publish.
- Expired tokens: 410 `STAGED_FILE_EXPIRED` with `detail.tokens`.

**Media-first, video**
1. POST `media-staging/videos/uploads` `{filename, content_type, byte_size}` → `staged_id`, `upload` ticket, `upload_token` (pending).
2. Upload the bytes to Storage.
3. Confirm `{upload_token}` → ready `token` plus duration, width, height.
4. Plan, create, wait for the job, approve, publish.

**Add video to an existing Campaign**
1. POST `/campaigns/{id}/videos/uploads` → `item.id`, ticket.
2. Upload, then confirm → `fits[]` per connected format.
3. PATCH format: `reel` (Instagram, Facebook), `video` (X, LinkedIn, Threads), `story` (Instagram, Facebook: one image or video). Threads `carousel` can mix both.
4. PUT media with the item id. The video must be `ready`. An Approved Campaign returns to review.
- A week-plan post accepts this only while its plan is `ready` or the post was left unscheduled (`routers/plan_post_guard.py`).

**Plan My Week**
1. POST `/roadmaps`: client_id, brain_dump 20-10000, linkedin/twitter/facebook/instagram_count 0-14, blog_enabled, generate_images, week_start_date?, timezone?.
2. **Poll GET `/roadmaps/{id}`, not `/jobs`**: the returned `job_id` is the roadmap id. `pending` → `generating` → `ready` or `failed`.
3. Edit posts through Campaign routes; reject or restore.
4. [F] approve `{excluded_campaign_ids}` → counts plus `unscheduled[{campaign_id, reason}]`. Excluded posts become `rejected`; posts with a missing or unfit video stay in review.

## 3. Uploads

| | Images | Video |
|---|---|---|
| Path | Multipart through the API | Direct to Supabase; bytes never touch the API |
| Limits | 5 MB; png/jpg/webp; magic bytes | mp4/mov; extension and MIME must agree; default cap 1 GB, overridable by `VIDEO_UPLOAD_MAX_BYTES`; 5 per Campaign |
| Expiry | 24 h staging | 24 h pending |

- **Ticket:** endpoint `/storage/v1/upload/resumable/sign`, bucket, object_name, token, content_type, chunk_size 6 MiB, api_key (anon).
- **TUS:** send `x-signature: <token>`, `apikey`, `Upload-Length` and `Upload-Metadata` (bucketName, objectName, contentType); PATCH chunks to the returned `Location` (`frontend/lib/videoUpload.ts:48-170`).
- **Plain PUT (likely, unverified):** the token comes from `/object/upload/sign/{bucket}/{path}` (`integrations/supabase_storage.py:499`), the same call whose signed URL the recordings flow documents as a plain `PUT` target (:369). So `PUT {SUPABASE_URL}/storage/v1/object/upload/sign/campaign-videos/{object_name}?token=...` with `Content-Type` should work. Test it live, including large files.
- **Lifetime conflict:** the :369 docstring says signed URLs last 2 h, while tickets advertise 24 h. Tell agents to upload promptly.
- **Agent reality:** a shell agent can do either. A chat-only agent usually can do neither, and 5 MB base64 tool arguments are impractical. URL import matters for those. No signed-upload path exists for images.
- **Confirm verifies** (`video_assets.py:460`): object exists, real size ≤ cap and **exactly equal to declared `byte_size`**, MP4/MOV box probe by range reads, container matches extension. Codec, duration and aspect rules appear in `fits`/plan. Refused files are deleted; 503 is retryable.

**`core/safe_fetch.py` cannot import public URLs as is.** It allows https on port 443 only, no credentials, hosts limited to our storage plus `MEDIA_FETCH_EXTRA_HOSTS`, public IPs only, no redirects, and **buffers the whole body in RAM**. It also resolves DNS separately from connecting, so an open-host version would be exposed to DNS rebinding.

**Safe import needs:**
- a separate function (do not loosen the allow-list, which also guards publish-time fetches);
- connect to the validated IP with the original Host/SNI;
- redirects refused, or each hop re-validated (few hops);
- byte cap enforced while streaming, plus total time and minimum-speed limits;
- images: ≤5 MB in memory, then the existing magic-byte check and `stage_image`;
- video: stream in 6 MiB chunks to Storage by TUS, never buffered, then the existing confirm. Handle a missing Content-Length (deferred length on Supabase unverified);
- a job row, one import at a time, per-user quota. nginx cuts requests at 120 s.

## 4. In-process ASGI obstacles

- **Background work.** Use a small ASGI caller that returns once the response body is complete and keeps the app coroutine running in a tracked `asyncio.Task`. Cancelling a plain ASGITransport call would also cancel the generation. Affected: Campaign create/regenerate/revoice/clip-copy, format change, document regenerate, client create/PATCH, ingest, questionnaire, media create, roadmap create, publish, retry, github.
- **Auth.** `core/dependencies.py:7` checks only the cookie signature and expiry: no DB lookup, no type claim, no revocation. Only `user_id` is used. `create_session_token` is fixed at 7 days, so mint a separate JWT of about 60 s. Check token revocation and the user yourself on every call.
- **Verified email.** Only login checks it (`services/auth_service.py:336`). Require it when creating a token.
- **Rate limits** (in-memory, per process):

| Key | Routes |
|---|---|
| Client IP | default 200/min per endpoint; jobs 60/min; analytics 10/min; voice-preview 10/min |
| `_session_key`: hash of **Authorization header**, else IP (campaign_videos.py:48) | video sign and confirm 20/min; staging image/delete and plan 60/min; create 10/min |
| user_id from cookie | password and delete 5/min, export 5/h (never exposed); `/voice/transcribe` 5/h |

  Pass `client=(<per-user synthetic host>, 0)` and a per-user `Authorization` value on inner calls; the cookie dependency ignores that header.
- **Middleware.** Order is CORS, then SlowAPI (a BaseHTTPMiddleware). SlowAPI skips Mounts (`/public` relies on this) but would apply 200/min per IP to a plain Route. So mount `/mcp` with its own limiter keyed by token. CORS allows only `APP_URL`: fine for server-side clients, not browser-based ones.
- **Trailing slash.** Handle `/mcp` explicitly rather than relying on the 307.
- **Lifespan.** A mounted sub-app's lifespan does not run. Start the MCP session manager inside the existing lifespan (`main.py:28`). Inner calls reuse the running scheduler; a second process would start a second scheduler.
- **nginx** (`deploy/nginx.conf`): 20 MB body, 120 s timeouts, no `proxy_buffering off`. Prefer stateless JSON responses, or send `X-Accel-Buffering: no`.
- **DB pool** is SQLAlchemy's default. Release the token-lookup session before the inner call.
- **Errors.** Set `raise_app_exceptions=False` if using ASGITransport. Errors are usually `detail.error.{code, message}`; the 429 handler returns top-level `error`; Pydantic 422s are lists.
- `mcp` is not in requirements.txt or this environment. Compatibility with fastapi 0.135.1 and the droplet's Python is unconfirmed.

## 5. Token model, account code, tests

**DeliveryToken** (`db/repositories/delivery_tokens.py`, model `models.py:498`): `ppd_`/`ppw_` + `token_urlsafe(32)`; SHA-256 stored; raw shown once; lookup by 8-character prefix where `revoked_at IS NULL`; `hmac.compare_digest`; `last_used_at` written at most every 60 s, commit failure non-fatal (`public_articles.py:160`).
Improve for user tokens: a longer stored prefix (only 4 of 8 characters are random) or a unique index on the hash; `user_id`, `scope`, `expires_at`.

**Account code**
- `services/account_service.py:176` `wipe_user`: add an explicit delete. The user row is kept and anonymized, so without it the token keeps authenticating.
- `services/account_export.py`: add a top-level section, a `*_KEYS` allow-list, and `token_hash` in `OMITTED_FIELDS`.
- `tests/db/account_seed.py`: extend `_TABLES`, `_seed`, `PLANTED`.
- Decide whether password change/reset revokes tokens. Existing sessions are not invalidated today.

**Tests**
- pytest with `asyncio_mode=auto`. `tests/conftest.py` stubs the scheduler, stripe, resend, sentry and google.
- `tests/routers/conftest.py` replaces **slowapi in `sys.modules`** with no-ops, so limiter tests need care. Most router tests call handlers directly with `AsyncMock` sessions; `test_account.py:81` uses ASGITransport with a test app.
- `tests/db` runs on SQLite, plus Postgres when `TEST_POSTGRES_URL` is set (localhost only, migrations applied, backend stopped).
- **`tests/mcp` and `tests/db` with Postgres in about 10 minutes, not 25.** Each part gets a database of its own on the local server, with the same tables, so locks and jobs of one part never meet another. `tests/db` keeps the main local database, whose rights for later tables are Supabase's own. Every test runs, on both databases. Git Bash, in `backend/`, with the values of `.env.test.local` loaded (never `.env`):

  ```bash
  DB=supabase_db_PersonnaPress; PY=.venv/Scripts/python.exe
  set -a; . <(tr -d '\r' < .env.test.local); set +a
  # Once, and again after a new migration (drop them first, see below). Its errors "already exists" and "default privileges" are normal.
  docker exec $DB bash -c 'pg_dump -U postgres --schema-only --schema=public postgres > /tmp/s.sql
    pg_dump -U postgres --data-only --table=public.alembic_version postgres > /tmp/v.sql
    for n in 1 2 3; do createdb -U postgres pp_test_$n; psql -q -U postgres -d pp_test_$n -f /tmp/s.sql -f /tmp/v.sql; done; rm /tmp/s.sql /tmp/v.sql'
  part() { TEST_POSTGRES_URL="${DATABASE_URL%/*}/$1" $PY -m pytest -q "${@:3}" > "$2.txt" 2>&1; }   # database, output file, tests
  B="test_media_import_jobs test_image_uploads test_startup test_turns"
  part pp_test_1 a tests/mcp/test_media_import.py &
  part pp_test_2 b $(printf 'tests/mcp/%s.py ' $B) &
  part pp_test_3 c tests/mcp $(printf -- '--ignore=tests/mcp/%s.py ' test_media_import $B) &
  part postgres d tests/db &
  wait; tail -n 3 a.txt b.txt c.txt d.txt
  # Afterwards
  docker exec $DB bash -c 'for n in 1 2 3; do dropdb -U postgres pp_test_$n; done'
  ```

  A new test file in `tests/mcp` lands in part c by itself. Two runs on one database at the same time are still not allowed.
- `test_alembic_autogenerate_drift.py` exists; I did not check what it requires of a new table.

## Existing security issues an agent would amplify
- **SSRF:** `scrape_website` (`services/ingestion.py:135`) fetches any `website_url`, follows redirects, has no address check or size cap. Reachable from client create, PATCH and ingest. Fix before exposing it.
- **Possible cross-tenant write:** files.py:150 builds the path from the raw upload filename, and httpx collapses `..` **[ran]**. A name like `../<other-client>/x.txt` may write outside the client's folder using the service role. Not tried against Storage. Sanitize the name.

## Not confirmed
Plain PUT and real token lifetime on Supabase; MCP SDK compatibility; production env values, including the video cap; whether an edit landing during an in-flight *feed* publish can alter what is sent (the in-flight guard I read covers video leg publishes).
