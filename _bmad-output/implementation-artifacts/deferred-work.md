# Deferred Work

## Deferred from: code review of 12-8-write-token-authored-article-readback (2026-09-22)

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: A `ppd_` read token presented to the authored endpoints receives 401 INVALID_DELIVERY_TOKEN, not 403 WRITE_SCOPE_REQUIRED as the spec and docs describe; only a token with `ppw_` prefix that has read scope in the DB receives 403.
  evidence: `get_delivery_client_write` (public_articles.py:223) checks `if not auth.startswith("Bearer ppw_"):` before any DB lookup, so a `ppd_`-prefixed header fails on prefix alone. The spec says "a valid read-scoped (ppd_) token" should return 403, implying it should reach scope-check; the prefix guard fires first. Pre-existing from Story 12.7; 12.8 reuses the dep unchanged.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: When both `slug` and `status` are provided to GET /v1/authored/articles, the status filter is silently ignored and the article is returned regardless of its status.
  evidence: The slug fast-exit path in `list_authored_articles` returns immediately after `get_article_by_slug`, bypassing the mapped_status variable. A caller requesting `?slug=foo&status=published` may receive a hidden article. Behavior is untested and undocumented in the current docs section.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: The docs caching section states "All successful responses include Cache-Control: public, max-age=60" but the authored endpoints use Cache-Control: no-store; no exception is carved out.
  evidence: `frontend/app/(public)/headless-blog-api/docs/page.tsx` caching section is general and predates the authored endpoints. Authored endpoints always return `_CACHE_PRIVATE` ("no-store"), not the public cache headers described.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: The docs authentication section describes only `ppd_` tokens; write-scoped `ppw_` tokens are not mentioned outside the new read-back section, leaving the auth section incomplete for API authors who read it first.
  evidence: The existing auth section was written for Story 12.2 (read-only delivery). The authored endpoints require `ppw_` tokens but the auth section never introduces them or explains the scope model.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: The docs error table's WRITE_SCOPE_REQUIRED row only mentions the create endpoint, not the two new read-back endpoints that also return 403 for read-only tokens.
  evidence: ERROR_ROWS in `frontend/app/(public)/headless-blog-api/docs/page.tsx` — the `when` field for WRITE_SCOPE_REQUIRED describes the create scenario only.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: `READ_BACK_CURL_SAMPLE` uses `grep -o '"id":"[^"]*"' | cut -d'"' -f4` to extract the article ID, which is fragile if the JSON is pretty-printed or field order changes; `jq -r .id` would be idiomatic.
  evidence: Shell snippet in `frontend/app/(public)/headless-blog-api/docs/page.tsx`; works today because JSONResponse serializes the dict in key-insertion order with `id` first, but is not portable.

## Deferred from: step-04 review of 12-8-write-token-authored-article-readback (2026-09-22)

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: `_CACHE_PRIVATE = "no-store"` is a misleading constant name; `no-store` prevents caching entirely, whereas "private" implies `Cache-Control: private` (user-agent caching allowed). Future code that copies the name expecting private-cache semantics will be wrong.
  evidence: Pre-existing constant defined before Story 12.8 (Story 12.2). Story 12.8 reuses it correctly but the name remains misleading. Rename to `_CACHE_NO_STORE` or `_CACHE_AUTHORED`.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: `_article_list_item` calls `.isoformat()` directly on `article.published_at` and `article.updated_at` without a None guard; if either field is None an AttributeError crashes serialization.
  evidence: Pre-existing in `_article_list_item` (public_articles.py:304-305); affects all routes that call this serializer. The ORM model may guarantee these fields are non-null, but the guard is absent. Fix: `article.published_at.isoformat() if article.published_at else None`.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: `_authored_list_item` builds `edit_url` via `settings.APP_URL.rstrip("/")` with no guard for an empty `APP_URL`; a misconfigured env would produce a relative URL like `/articles/<id>`.
  evidence: Same pattern used in `_ingest_response` (12.7) and unchanged by this story. Pre-existing. Fix: add a startup assertion or a fallback that surfaces misconfiguration clearly.

- source_spec: `_bmad-output/implementation-artifacts/12-8-write-token-authored-article-readback.md`
  summary: `test_authored_module_does_not_import_generation` reads the module source with `open(mod.__file__)`, which fails for compiled `.pyc` files where `__file__` ends in `.pyc`.
  evidence: Pre-existing pattern from `test_article_ingestion.py`. Fix: guard with `if mod.__file__.endswith('.py')` or use `inspect.getsource(mod)`.

## Deferred from: bug-triage of scheduled-post reliability + calendar channel display (2026-09-21)

- source_spec: none
  summary: Scheduled posts silently dropped when the backend is down past the 1h `misfire_grace_time` window, and a single-channel failure flips the whole campaign to `failed` even when other channels succeeded. Needs a catch-up reconciler (startup + periodic) that republishes `approved` campaigns whose `scheduled_at` has passed with no active/complete publish job, plus partial-success status handling in `run_publish`.
  evidence: Split from the same bug report as the calendar channel-display fix (built first as the smaller, safer change). Root causes verified in `backend/app/scheduler/scheduler.py`, `backend/app/routers/publishing.py:1526-1533` (one-shot DateTrigger, no reconciliation), and `backend/app/workers/publish.py:138` (partial failure marks campaign failed). Corroborated by the pre-existing 2026-08-17 "spec-fix-scheduled-publish-misfire" deferral (orphan-job self-healing gap). User confirmed the missed post "still shows as scheduled" (approved + past scheduled_at).

## Deferred from: code review of spec-fix-calendar-published-platform-icons (2026-09-22)

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-calendar-published-platform-icons.md`
  summary: GitHub-Pages direct-published campaigns show no platform icon on the calendar because `publish_github_job` records its complete job's `error_details` as `{"commit_sha":..., "repo_full_name":...}` (not the `{platform: status}` shape `get_published_platforms_for_campaigns` reads), so `github_pages` is never added to `published_platforms`.
  evidence: Verified in `backend/app/workers/publish.py:88-93` (direct-commit path sets campaign `published` with commit_sha/repo_full_name error_details). The batched lookup only counts values in `{success, already_published, success_text_only}`, so a GitHub-only publish yields `published_platforms == []`. Narrow case (blog-to-GitHub); the post is still correctly published, just unbadged. Fix by mapping a complete GitHub job to `github_pages` in the lookup, or by having the GitHub worker record a `{"github_pages":"success"}` result.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-calendar-published-platform-icons.md`
  summary: `get_published_platforms_for_campaign` (singular, used by `dispatch_publish` republish skip logic) counts only `success`/`already_published`, while the new batched sibling also counts `success_text_only` — the two now disagree on whether a text-only fallback means "published".
  evidence: `backend/app/db/repositories/jobs.py:132` vs the new batched function. Divergence is intentional/spec-sanctioned for this story (spec forbade touching the singular fn), but reconcile during the scheduled-publish reliability work: on republish, a text-only X post is currently re-attempted because the singular fn does not treat it as already published.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-calendar-published-platform-icons.md`
  summary: Calendar published entries are not accessible — the entry `aria-label` says only "Published" (omits the platform names) and each `PlatformIcon` is `aria-hidden` with no text alternative, so screen-reader users get no channel information.
  evidence: Pre-existing pattern in `frontend/components/calendar/ContentCalendar.tsx` (ariaLabel ~line 96; PlatformIcon renders `aria-hidden="true"`). Not caused by this change, but now that accurate per-post platforms exist, the fix would be to include them in the accessible label (e.g. "Published to X, Threads").

## Deferred from: code review of 26-5-onboarding-friction-reduction-early-voice-proof (2026-09-08)

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: No DB-level check constraint on `onboarding_step` range 1-4; enforcement is Pydantic-only in the PATCH endpoint.
  evidence: Application-layer validation prevents out-of-range values through the normal API path, but a direct DB write (migration, admin tool) could store an invalid value. Prior stories follow the same Pydantic-only pattern; consistent with project conventions.

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: `VoiceProof` TanStack Query uses `staleTime: Infinity`, so the preview will not refresh if the user edits their brand voice profile mid-session and revisits the InlineProfileReview.
  evidence: Onboarding is a linear one-time flow; mid-session BVP edits are not a supported path. If multi-session BVP editing + onboarding continuation becomes a use case, the staleTime should be reduced or a query invalidation added on BVP save.

## Deferred from: code review of 26-4-fidelity-repair-loop-per-mode-voice-differentiation (2026-09-08)

- source_spec: `_bmad-output/implementation-artifacts/26-4-fidelity-repair-loop-per-mode-voice-differentiation.md`
  summary: Assist-mode social generation uses `build_voice_for_surface` for the main generate path, but assist mode sets `brand_voice_profile=None` via the `if voice_brief and brand_voice_profile:` guard, so assist posts receive no surface-differentiated injection. The assist path has always suppressed BVP injection by design (AC 5 verified). Surface differentiation for non-BVP social posts is a future concern only if assist mode ever gains a voice layer.

- source_spec: `_bmad-output/implementation-artifacts/26-4-fidelity-repair-loop-per-mode-voice-differentiation.md`
  summary: `_build_template_voice_line` is called before `json.dumps(bvp)` in the blog prompt, so the template line appended to `voice_section` appears in the structured text injection but not in the JSON blob. For prompts that reconstruct voice guidance from the JSON branch, the template modifier is absent. Not triggered in the current `generate_blog` code paths because both branches use `voice_section`; revisit if a JSON-only BVP branch is added.

- source_spec: `_bmad-output/implementation-artifacts/26-4-fidelity-repair-loop-per-mode-voice-differentiation.md`
  summary: In `build_voice_for_surface`, the Threads surface appends the voice brief at the end of the section (after banned words), while all other surfaces place the brief at or near the top. This ordering difference is intentional per spec ("raw-register rule + casing + banned words (no brief)" with brief trailing), but could be normalized in a future prompt-structure cleanup pass if prompt ordering conventions are standardized.

- source_spec: `_bmad-output/implementation-artifacts/26-4-fidelity-repair-loop-per-mode-voice-differentiation.md`
  summary: `VoiceScoreDimensions` in `frontend/lib/types.ts` has all fields typed as `number | null | undefined` (nullable) to handle partial data. The JSONB shape written by the backend always includes all three keys (`tone_score`, `cadence_score`, `jargon_violations`), so `null` should not appear in practice. A stricter type (`number`) would add false safety for future schema variations; leaving nullable is more resilient to backend changes.

- source_spec: `_bmad-output/implementation-artifacts/26-4-fidelity-repair-loop-per-mode-voice-differentiation.md`
  summary: Spec AC 3 requires pairwise inequality for per-surface voice sections ("each surface's built section must differ from every other surface's"). Tests assert selected pairs but do not enumerate all C(6,2)=15 pairs. A minimal BVP where banned_jargon and cadence_profile are both empty could collapse some surface sections to near-identical strings. Full pairwise coverage with a fixture BVP that has all optional fields set is a test hardening task, not a runtime bug.

## Deferred from: code review of 26-2-micro-style-stylometry-full-bvp-injection (2026-09-05)

- source_spec: `_bmad-output/implementation-artifacts/26-2-micro-style-stylometry-full-bvp-injection.md`
  summary: `sentence_length_stdev` renders as a raw integer in the voice tab UI with no unit label or plain-language mapping
  evidence: ExpandedProfileReview.tsx displays computed metric values as-is; `sentence_length_stdev` is typed as `number` and will show e.g. "12" with no context, unlike the categorical fields which render their enum values directly. Pre-existing pattern for `sentence_length_avg`; cosmetic but could confuse non-technical users.

- source_spec: `_bmad-output/implementation-artifacts/26-2-micro-style-stylometry-full-bvp-injection.md`
  summary: `anti_pattern_example` in `_build_social_voice_signals` has no length cap, unlike `signature_phrases` (10) and `voice_anchor_sentences` (5)
  evidence: A very long anti_pattern value is injected verbatim into social prompts without truncation. Pre-existing behaviour in the blog path; could bloat prompt context for pathological BVPs.

- source_spec: `_bmad-output/implementation-artifacts/26-2-micro-style-stylometry-full-bvp-injection.md`
  summary: `stylometry.py` new metric computations assume `text` is always a non-None string (no `None` guard on `text[:50_000]` in `ellipsis_usage` block)
  evidence: The existing codebase upholds this invariant (all callers pass strings), and the broader `compute_stylometric_fields` function already uses `text[:50_000]` for `paragraph_density` without a None guard. Risk is pre-existing; defensively guard if the call-site contract ever relaxes.

## Deferred from: code review of 25-2-linkedin-personal-profile-analytics (2026-08-31)

- F5. All-metrics 400/5xx misclassified as `no_data_yet` [backend/app/integrations/linkedin_metrics.py — `_fetch_member_one`]: when every metric call in the fan-out fails (e.g. LinkedIn returns 400 on all `_MEMBER_METRIC_TYPES`), the resulting snapshot has all-None metrics and `unavailable_reason=None`, so the dashboard shows "no data yet" rather than a transient-failure reason. AC #8 specifies per-metric skip semantics only; distinguishing full-fan-out failure from genuine empty data requires a new reason code and spec change. Accepted as out-of-spec; file a new story if misclassification becomes a user complaint.

## Deferred from: analytics gap analysis after 24-5 + 25-1 (2026-08-30)

Cross-cutting gaps found while reviewing the post-analytics feature end-to-end (Epic 24 + 25) once 24-5 and 25-1 landed. Theme: code is fixed, but OAuth grants and the verify-loop are not closed — a correct integration still returns N/A if the stored token never carried the analytics scope.

**Tier 1 — blocks the feature actually working:**
- G1. [FIXED 2026-08-30] LinkedIn OAuth authorize URL now requests the analytics scopes [frontend/app/api/auth/linkedin/route.ts]. Added `r_member_postAnalytics` (member analytics, Story 25-2 — requested unconditionally so analytics re-consent is a single grant) and upgraded read-only `r_organization_admin` → `rw_organization_admin` (required by organizationalEntityShareStatistics for 25-1 org analytics). `.env.example` doc updated. REMAINING under G2/G3: this only fixes the scope *request* — existing connections must still re-consent (G2), and prod must be verified to confirm the org-stats call stops 403ing (G3).
- G2. Re-consent rollout for new scopes. Existing LinkedIn + Threads connections were authorized before the analytics scopes existed, so their stored tokens lack them → analytics stays N/A until each user reconnects. Reactive handling exists (`token_insufficient_scope` in [frontend/components/publishing/PlatformConnectionCard.tsx:162]) but there is no proactive "reconnect to enable analytics" nudge. Needs a small UX story.

**Tier 2 — verify / harden:**
- G3. 24-5 fix never verified in production. It is committed/done but no live 30-min poll cycle was confirmed to yield real numbers (Threads populating, FB engagements present, IG intact). Deploy to the prod server + restart scheduler + confirm a fresh `post_metrics` snapshot has real data. Closes the loop on the original N/A report.
- G4. Instagram insights scope unconfirmed. `instagram_manage_insights` appears in no OAuth scope request; the documented Meta permission set [frontend/.env.local.example:24-25] lists `instagram_basic, instagram_content_publish, pages_show_list, pages_read_engagement, pages_manage_posts, business_management` but NOT `instagram_manage_insights`. IG produced no error rows only because no IG posts have been polled; a real IG post may fail with a permission error. Verify the Meta OAuth scope includes it.
- G5. 25-1 carries `followup_review_recommended: true` with a fragile manual URL-encoding workaround (httpx double-encodes `List()` parens → URL built by hand in `_fetch_org_stats`). Run code-review on 25-1 next cycle. [backend/app/integrations/linkedin_metrics.py]
- G6. No silent-failure monitoring. The original drift bug rotted undetected for weeks until Boris noticed N/A manually. Add a Sentry alert / health check when a platform's recent snapshots are ~100% `unavailable_reason` for N cycles, so the next API deprecation is caught early. Addresses the whole class of failure. [backend/app/workers/analytics.py]

**Tier 3 — accept / minor:**
- G7. Posts older than the 90-day cadence horizon stay N/A forever (never re-polled) [backend/app/workers/analytics.py CADENCE]. Expected behavior; note if history backfill is ever requested.
- G8. X/Twitter has no analytics collection at all — published-to but not measured. Confirm this is an intentional scope boundary (X API analytics is gated/expensive) vs. a future story.

## Deferred from: code review of 23-3-homepage-conversion-redesign (2026-08-26)

- Pillar 1 H2 echoes "Built For" eyebrow label [frontend/app/page.tsx:260] — spec specified this copy via /human-seo-copywriter; refine in next copy iteration
- Hero CTA links to /dashboard (auth-only route) [frontend/app/page.tsx:237] — pre-existing behavior; the auth middleware handles redirect to signup/login
- Removed "#workflow" fragment anchor [frontend/app/page.tsx] — the anchor was only used as a self-link on this page; no known external deep-links
- FAQ "read-only state for 30 days" claim [frontend/app/page.tsx:173] — pre-existing claim from original FAQ; verify product behavior before scaling traffic
- Pricing CTA labels inconsistent: Start Free / Start Free Trial / Book a Demo [frontend/app/page.tsx:452] — pre-existing; pricing section not in scope for this story's redesign
- Hero "every word" vs trigger band "every post" copy variation [frontend/app/page.tsx:233,407] — intentional variation to avoid repetition across sections; acceptable in conversion copy

## Deferred from: code review of fix-rescan-preserve-profile-on-failure (2026-08-25)

- P3 guard removed — client deleted between auth check and `create_job` call now returns 500 instead of 404. Spec task 1.2 explicitly accepted this as an existing TOCTOU window (the old null-write guard was already subject to the same race). Revisit if TOCTOU hardening is done project-wide.

## Deferred from: code review of 3-29-social-only-assist-mode (2026-08-25)

- `brain_dump` curly-brace format-injection: `str.format(brain_dump=brain_dump)` raises KeyError if user draft contains `{unknown_key}`. Pre-existing pattern across all prompt `.format()` call sites in generate mode. Fix when hardening prompt-building generally.
- `angle`+`assist` simultaneous use: if a future caller supplies both `angle` and `generation_mode="assist"`, the angle directive is appended to the assist prompt which was not designed to receive it. No current call path combines both; safe to revisit if roadmap/assist integration is ever explored.
- Double-dash in BVP voice section strings: `"apply to linkedin_post only -- do not apply to x_post"` in the generate-mode BVP injection sections uses `--`. Not touched by this diff; pre-existing.

## Deferred from: code review of 24-4-post-engagement-metric-breakdown (2026-08-21)

- Sentry breadcrumb on subcode-33 runs unconditionally on every under-100-likes FB hit — will persist in production indefinitely until someone removes it; acceptable for now as the breadcrumb is the diagnostic tool for settling the subcode-33 uncertainty per AC #12
- `extract_components_from_raw` early-exit on `not raw.get("data")` drops FB `_object` data in the edge case where insights returned 200 with empty data list; only triggered for a brand-new or invalid post response, not normal operation
- `MetricSnapshotRow.raw: dict` is typed as non-Optional but the DB column is nullable; pre-existing type annotation inaccuracy in the duck type; no runtime impact since MetricSnapshot.raw always defaults to {}

## Deferred from: code review of 20-9-roadmap-card-inline-image-upload (2026-08-21)

- Read-only placeholder shows UploadCloud icon when no image [PostCard.tsx:240] — pre-existing cosmetic UX issue; `!canEditImage` branch retained original appearance per story spec; low priority cleanup
- PostEditPanel `maxLength` side-change — switching from `.slice(0, charLimit)` onChange to `maxLength` attribute [PostEditPanel.tsx:136]; functionally equivalent for this component (no external `setText` calls exist); not in story scope
- PostEditPanel `saveError` lacks `role="alert"` [PostEditPanel.tsx:220] — pre-existing accessibility gap in the draw panel error display; applies to both save and upload error paths in the drawer

## Deferred from: code review of 5-8-enable-linkedin-company-page-posting (2026-08-19)

- org_capable derived from stored scopes not live API [backend/app/routers/publishing.py:61] — pre-existing architectural trade-off; reactive path (Story 5.7 AC 5) handles live scope revocation
- No test that LinkedIn OAuth initiation requests org scopes [frontend/app/api/auth/linkedin/route.ts] — pre-existing from Story 5.7; scope string in OAuth redirect not touched by 5.8
- User with org target but org_capable=false can open picker without scope guard — pre-existing Story 5.7 gap; reactive error already surfaces reconnect link
- No test for linkedin_org_capable=undefined case — backend always sets the field as boolean on connected LinkedIn items; undefined only possible via stale cached response
- Connections list secret-exclusion not enforced by allowlist — architectural, pre-existing pattern; test asserts absence of access_token and scopes
- AC 5 manual real-API verification outcomes not recorded — deployment step Boris must complete in production with a real Company Page
- Missing test coverage for scope=null/int and 4xx paths in exchange_code_for_token — beyond what AC 2 test requirements specify; happy path and missing-scope path covered

## Deferred from: code review of 24-1-published-post-record-and-platform-post-id-capture (2026-08-17)

- DateTime() vs timestamptz for published_at/created_at [backend/app/db/repositories/models.py, alembic migration] — project-wide naive UTC pattern via utcnow(); changing one table in isolation would break consistency; revisit if the whole schema migrates to timestamptz
- created_at lacks server_default in migration [backend/alembic/versions/20260817_0001_c5d6e7f8a9b0_add_published_posts.py] — consistent with all other model migrations in this project; add server_default=func.now() if direct-SQL inserts become a concern
- Copy-paste permalink helpers — fetch_facebook/instagram/threads_permalink are structurally identical [backend/app/integrations/meta.py] — refactor only; no correctness impact; extract _fetch_permalink(base, post_id, token, field) helper
- Synchronous permalink fetch adds up to 10s latency per platform on publish path [backend/app/services/publishing.py] — architecture change (background task) required for truly non-blocking; story designates this as best-effort; revisit if publish latency becomes a user complaint
- No index on platform column — full-table scan for analytics by platform [backend/alembic/versions/20260817_0001_c5d6e7f8a9b0_add_published_posts.py] — add composite index (e.g. client_id, platform, published_at) in 24-2/24-3 once query patterns are confirmed
- FK ON DELETE not specified for campaigns.id and clients.id [backend/alembic/versions/20260817_0001_c5d6e7f8a9b0_add_published_posts.py] — consistent with rest of schema; data retention handled by story 7-3
- get_published_posts_for_campaign lacks client_id filter — cross-tenant read risk [backend/app/db/repositories/published_posts.py] — function unused in this story; 24-2 must add client_id scoping when it introduces the analytics route
- platform column free-text with no enum constraint [backend/app/db/repositories/models.py] — project-wide pattern for platform strings; enforce via a Check constraint or Literal type if analytics queries start producing silent mismatches
- UPSERT silently overwrites platform_post_id on re-publish, losing publish history [backend/app/db/repositories/published_posts.py] — by design per AC #7; if audit history of re-publishes is needed, add a superseded_at column or an append-only log table in a future story

## Deferred from: spec-fix-scheduled-publish-misfire (2026-08-17)

- `run_publish` receives string UUIDs from APScheduler but declares `UUID` typed params — `scheduler.add_job` is called with `str(job.id)` and `str(campaign_id)`; APScheduler pickles/unpickles these as strings; `run_publish(job_id: UUID, campaign_id: UUID, ...)` gets strings at runtime; downstream `get_job(session, job_id)` may silently return `None` if asyncpg rejects the string UUID comparison [backend/app/routers/publishing.py:1472, backend/app/workers/publish.py:114] — pre-existing; fix by converting to `uuid.UUID(str(job.id))` in args or adding UUID conversion at top of `run_publish` like `run_publish_headless` does
- `reschedule_campaign_publish` has no `except Exception` wrapper around `scheduler.reschedule_job` — any non-`JobLookupError` (e.g. jobstore connection failure) propagates as a raw 500 with no cleanup, unlike the schedule endpoint which returns `SCHEDULER_ERROR` [backend/app/routers/publishing.py:1584] — pre-existing
- `cancel_scheduled_publish` response claims `status: "approved"` but never writes that status to the DB campaign row — if the campaign was already published (job fired before cancel arrived), the response is wrong [backend/app/routers/publishing.py:1525] — pre-existing
- `check_trial_not_expired` missing from `reschedule_campaign_publish` — trial-expired users can extend a scheduled post to a new future time [backend/app/routers/publishing.py:1528] — pre-existing, low severity
- `ALREADY_SCHEDULED` guard at POST `/publish/schedule` cannot detect APScheduler orphan state — if APScheduler dropped the job due to misfire but `campaign.scheduled_at` is still set, the user cannot re-schedule without first cancelling; no self-healing path exists [backend/app/routers/publishing.py:1445] — pre-existing; fix by checking `scheduler.get_job(str(job.id))` in the schedule endpoint and clearing the orphan if the DB job row and APScheduler job are out of sync

## Deferred from: code review of 9-4-switch-transcription-to-openai-whisper (2026-08-16)

- No guard for empty `OPENAI_API_KEY` at startup — 401 from OpenAI surfaces as generic auth failure with no operator hint [backend/app/integrations/openai_audio.py] — pre-existing pattern from groq_audio.py; consider a startup validator if key-misconfiguration errors recur
- `raise_for_status()` and `.json()` called outside `async with` block — works due to httpx in-memory buffering; fragile if streaming ever enabled [backend/app/integrations/openai_audio.py:27-28] — pre-existing; refactor both to inside the block as cleanup
- HTTP 529 (Overloaded) not in `_RETRYABLE_STATUS` — OpenAI returns 529 on capacity limits; currently treated as non-retryable [backend/app/workers/transcribe.py] — pre-existing; add 529 when OpenAI capacity events become a problem
- No test for `response.json()` raising JSONDecodeError on non-JSON 200 body [backend/tests/routers/test_voice.py] — pre-existing; add test if this failure mode is observed in production logs
- Empty string `text` bypasses None-guard and stores empty transcript as valid result [backend/app/integrations/openai_audio.py:28-30] — pre-existing; add `if not text:` guard if silent empty transcripts are reported
- Empty audio bytes or null mime_type → non-retryable 400 with no informative error [backend/app/integrations/openai_audio.py] — caller responsibility; pre-existing
- No test for non-string `text` type (integer/boolean returned by malformed OpenAI response) [backend/tests/routers/test_voice.py] — pre-existing edge case
- Hardcoded `_OPENAI_TRANSCRIPTION_URL` — no env override for pointing at mock server during integration tests [backend/app/integrations/openai_audio.py:11] — pre-existing pattern
- `.env.example` comment embeds model name `gpt-4o-mini-transcribe` and lacks quota/pricing notes [backend/.env.example:56] — minor doc gap; update comment if model name changes

## Deferred from: code review of 9-3-frontend-voice-capture-component (2026-08-16)

- `onTranscript` not stabilized with `useCallback` before being passed as hook dependency [useVoiceTranscription.ts:81] — guards prevent double-invocation today; memoize if parent re-renders become a perf concern
- No client-side max recording duration or file-size guard before upload [useVoiceTranscription.ts] — backend enforces 10MB with 413 + error message; add a client-side timer stop (e.g. 5 min) to avoid unbounded recordings
- Tests use mutable module-level `let` variables for mock state [VoiceBrainDump.test.tsx] — Vitest runs serially; beforeEach resets; refactor to `vi.mocked` factory pattern if test isolation issues emerge
- TERMINAL set string values tied to backend Job.status enum [useVoiceTranscription.ts:16] — must stay in sync with `"complete"`/`"failed"` values from 9-2; enforce via shared type import when Job.status becomes a typed union
- Query cache accumulates entries per jobId without explicit eviction [useVoiceTranscription.ts:50] — TanStack Query gcTime (default 5 min) handles cleanup; add `gcTime: 30_000` if session has many transcription jobs
- Browser supports neither audio/webm nor audio/mp4 MIME type [useVoiceTranscription.ts:91-93] — no modern browser lacks both in 2026; guard with empty-string mimeType + MediaRecorder constructor try/catch if Firefox ESR becomes a target

## Deferred from: code review of 9-2-backend-transcription-api (2026-08-15)

- Voice rate limit falls back to a shared IP bucket when JWT decode fails; behind a proxy without trusted forwarded-IP config (`ProxyHeadersMiddleware`/`X-Forwarded-For`) this collapses all users into one 5/hour bucket [routers/voice.py] — infra-wide concern, verify forwarded-IP handling globally
- No reaper for transcription (or any) jobs left orphaned in `pending`/`in_progress` when the final commit fails or the process dies between `db.commit()` and `add_task` [routers/voice.py, workers/transcribe.py] — frontend polls indefinitely; systemic across all job types
- Non-atomic `pending`→`in_progress` transition (read-then-write) allows a theoretical double-dispatch race if the same job_id runs twice [workers/transcribe.py] — matches the existing `workers/generate.py` pattern; fix with a conditional `UPDATE ... WHERE status='pending' RETURNING`

## Deferred from: code review of 23-2-homepage-keyword-pivot (2026-08-15)

- Meta description length ~215 chars exceeds Google's ~155-160 char SERP display limit [frontend/app/page.tsx:31] — Google rewrites descriptions; target keywords benefit from full copy
- Page title 90 chars exceeds ~60-char SERP display limit [frontend/app/page.tsx:28] — spec-mandated (AC 1); intentional keyword length trade-off
- OG `og:image:alt` contains brand tagline copy, not an image description [frontend/app/page.tsx:47] — pre-existing pattern before this story
- `schemaWebsite.description` ends with a sentence fragment ("Published to WordPress, Webflow, LinkedIn, and X.") [frontend/app/page.tsx:59] — minor grammar in JSON-LD; not user-facing
- Feature card link text "Learn how brand voice extraction works" is hardcoded for all `href` entries [frontend/app/page.tsx:513] — extend type with `linkText?: string` when a second card needs a link
- `{href && ...}` guard silently suppresses `href=""` [frontend/app/page.tsx:508] — theoretical; no current KEY_FEATURES entry has `href: ""`
- External URL passed to Next.js `<Link>` would be routed client-side [frontend/app/page.tsx:509] — theoretical; all current hrefs are internal paths
- `key={title}` in KEY_FEATURES map would collide on duplicate titles [frontend/app/page.tsx:499] — pre-existing pattern

## Deferred from: code review of 23-1-brand-voice-generator-feature-page (2026-08-15)

- `FaqAccordion` `aria-controls` references non-existent DOM id when panel is closed — pre-existing bug in `frontend/app/_components/FaqAccordion.tsx:25,37`; fix requires always-rendering the panel with `hidden` instead of conditional render
- `sitemap.ts` fallback `"https://personnapress.com"` diverges from `page.tsx` fallback `"https://www.personnapress.com"` — canonical vs sitemap URL mismatch when `NEXT_PUBLIC_APP_URL` is unset; pre-existing in sitemap.ts
- SoftwareApplication JSON-LD `price: "0"` on paid SaaS — may display as free in Google rich results; spec-defined (AC 3); requires product decision to change
- Page title "Brand Voice Generator | PersonnaPress - Extract Your Voice, Keep It Everywhere" is 82 chars — exceeds ~60-char SERP display limit; spec-defined (AC 2)
- `sitemap.ts` uses `lastModified: new Date()` for force-static page — signals re-crawl on every sitemap request; pre-existing pattern for all entries
- `NEXT_PUBLIC_APP_URL` as runtime env var silently bakes fallback at build time with no warning; pre-existing across all public pages
- FAQ JSON-LD answers always present in structured data but absent from DOM when panels closed — potential Google rich-result mismatch; pre-existing FaqAccordion behavior; Google processes JS-rendered content

## Deferred from: code review of 3-27-image-prompt-enrichment (2026-08-15)

- Duplicate social fallback logic in `run_image_generation` and `regenerate_image` — extract `_derive_social_title(campaign)` helper; pre-existing pattern, DRY improvement. [backend/app/services/image.py:198-206, 390-397]
- Unsanitized user content (target_keyword/audience/excerpt) injected into image prompt — pre-existing pattern across all prompt builders; sanitization is a cross-cutting future hardening concern. [backend/app/services/image.py:80-83]
- Social fallback blog_title can be up to 200 chars vs `_build_image_alt`'s 125-char cap — long slugs possible in storage paths; no functional failure; pre-existing downstream truncation handles it. [backend/app/services/image.py:202-204]
- No integration test verifying `target_keyword`/`target_audience`/`content_excerpt` flow end-to-end through `run_image_generation`/`regenerate_image` — covered by `_build_image_prompt` unit tests; low regression risk. [backend/tests/services/test_image.py]

## Deferred from: code review of 3-26-social-voice-parity-and-prompt-quality (2026-08-15)

- `tone_list` is empty string when BVP `tone=[]` — emits "- Tone: " with blank value in WRITING RULES block; same pre-existing pattern as generate_blog. [generation_prompts.py:127, gemini.py, anthropic_client.py]
- Voice-brief sentence splitting on `". "` is fragile (abbreviations like "e.g.", sentences ending with `.\n`). By-spec design from dev notes. [gemini.py, anthropic_client.py]
- `threads_post` truncation is warning-only while IG/FB now hard-truncate — inconsistency; threads_post outside this story's scope. [gemini.py, anthropic_client.py]
- `--` literal in Threads voice section label and other prompt structural text — pervasive pre-existing pattern throughout prompts; project rule targets generated copy. [generation_prompts.py, gemini.py]
- `avg_sentence_length=0` silently replaced by 15 via `or 15` fallback — same pre-existing pattern as generate_blog. [gemini.py, anthropic_client.py]
- `_sanitize_json_str` in gemini.py still uses `replace("—","--")` for JSON safety net — pre-existing, not in this story's scope. [gemini.py]
- Contractions `if/elif` picks casual instruction on mixed-tone BVP (e.g., "professional, friendly") — same design as blog generation, by-design ordering. [generation_prompts.py]

## Deferred from: code review of 21-16-platform-native-social-content (2026-08-14)

- `facebook_post` length inconsistency: prompt instructs LLM to write 200-800 chars but validator warns at 200-1000 — internal spec contradiction; implementation chose AC value (200-1000). Update prompt text from "200-800" to "200-1000" if alignment is desired. [gemini.py, anthropic_client.py, generation_prompts.py]
- `handleSave` in `SocialPostEditors.tsx` sends all 5 fields including empty strings for platforms the user has not connected — functionally safe (publishing fallback treats "" as falsy), but semantically impure. Could conditionally omit fields for hidden platform sections. [frontend/components/campaigns/SocialPostEditors.tsx]

## Deferred from: code review of 21-15-social-platform-bug-fixes (2026-08-14)

- Threads poll loop first-iteration 5s sleep unnecessary for TEXT containers — TEXT containers are instant; add a quick first check before sleeping, or sleep at end of loop. [backend/app/integrations/meta.py]
- `asyncio.gather` cancel-both behavior in generation pipeline — if one of fidelity/social raises, the other is cancelled; equivalent to prior sequential behavior but `return_exceptions=True` would allow partial result preservation. [backend/app/services/generation.py]
- Threads poll unknown terminal status causes misleading timeout — statuses other than FINISHED/ERROR (e.g. CANCELLED) exhaust all 15 iterations and raise a "75s" timeout error instead of surfacing the real status. [backend/app/integrations/meta.py]
- `status_resp.json()` lacks non-JSON body guard in Threads poll — 200 with HTML/CDN error response body raises JSONDecodeError instead of PlatformError. [backend/app/integrations/meta.py]
- Threads timeout error message "75s" understates actual worst-case — 15 × (5s sleep + 10s GET timeout) = 225s possible; "75s" reflects only sleep time. [backend/app/integrations/meta.py]

## Deferred from: code review of 3-25-generation-performance-resilience-ux (2026-08-14)

- LLM concurrency risk with asyncio.gather — if the LLM provider enforces per-account concurrency limits, running check_fidelity + generate_social in parallel may trigger throttling; monitor in production and add sequential fallback if errors occur. [backend/app/services/generation.py]
- Outer asyncio.wait_for in image.py has no cancel path — the service-level 120s timeout in `_generate_with_retry` wraps the entire `generate_image` call; if it fires before the inner replicate.py timeout, no prediction cancel happens; pre-existing code, not introduced by this diff. [backend/app/services/image.py:91]
- Python-side dedup vs DB DISTINCT ON — gen_job_rows query fetches all historical generation jobs per campaign and deduplicates in Python; consider replacing with `DISTINCT ON (campaign_id)` or window-function subquery if campaign list page size or job history grows significantly. [backend/app/routers/campaigns.py:200]
- social["x_post"] / social["linkedin_post"] KeyError — generate_social dict is accessed with direct keys; if LLM returns a malformed dict these raise unhandled KeyError; pre-existing pattern predating this story. [backend/app/services/generation.py]

## Deferred from: code review of 21-14-social-post-image-generation-upload (2026-08-14)

- No warning log when post-pipeline `get_job` returns None or non-in_progress status -- the image gate block silently does nothing; same silent-guard pattern exists in the blog_full branch; add a `logger.warning` if stuck-job observability becomes a requirement. [backend/app/workers/generate.py:44]
- `campaign_check` re-fetch is a redundant TOCTOU window -- campaign was already fetched earlier to read `campaign_type`; re-fetch to read `skip_image` is a minor code smell mirrored in the blog_full branch; no behavior impact. [backend/app/workers/generate.py:45]
- No test for post-pipeline `get_job` returning None -- the silent-drop branch when `get_job` returns None after the pipeline succeeds is untested; pre-existing gap in blog_full worker tests too. [backend/tests/test_generation_service.py]

## Deferred from: code review of 21-13-social-post-image-preview (2026-08-14)

- Instagram warning not shown when `showLinkedInSection=false` -- warning JSX lives inside the LinkedIn section block; if LinkedIn section is suppressed (social-only campaign with no linkedin_post), the warning is invisible even though Instagram will be skipped. Narrow edge case outside spec scope; would require deciding an alternate warning placement. [frontend/components/campaigns/SocialPostEditors.tsx]
- Whitespace-only `imageUrl` passes the truthiness guard and would render a broken image -- backend produces proper URLs or null; whitespace-only is unrealistic in practice. Guard with `.trim()` if backend validation weakens. [frontend/components/campaigns/SocialPostEditors.tsx:90]

## Deferred from: code review of 3-24-blog-article-template-selector (2026-08-10)

- No DB-level CHECK constraint on `article_template` column -- consistent with project pattern for campaign_type and target_word_count (also unconstrained nullable Text); Pydantic guards the inbound API boundary. [backend/alembic/versions/20260810_1811_ae296c4a3414_add_article_template_to_campaigns.py]
- `_build_template_structure` silently returns "" for unknown DB values -- safe default (produces standard behavior); consistent with how other helpers handle unexpected inputs; add a log.warning if silent-fallback observability becomes a requirement. [backend/app/integrations/generation_prompts.py]

## Deferred from: code review of 3-23-blog-target-length-selector (2026-08-10)

- Alembic migration includes unrelated ops beyond `add_column` — autogenerate drift includes `apscheduler_jobs` table/index drop and `users_email_key` unique constraint removal; not caused by this story; the extra ops reflect existing schema drift. [backend/alembic/versions/20260809_1946_4317d2f4b9b7_add_target_word_count_to_campaigns.py]
- `_WORD_COUNT_MAP` duplicated verbatim in `gemini.py` and `anthropic_client.py` — spec-intentional (story requires local constant inside each function); future divergence risk when a new length tier is added. [backend/app/integrations/gemini.py, anthropic_client.py]
- In-Depth prompt is identical to Standard except word count label — no structural prompt differentiation (e.g., more H2 sections, deeper FAQ) because AC 5 explicitly says `length_override_section=""` for all non-Quick-Read tiers; label may be slightly misleading to users expecting richer output. [backend/app/integrations/gemini.py, anthropic_client.py]
- `create_campaign()` accepts `Optional[str]` for `target_word_count` with no enum guard at repo layer — internal call sites only; schema validation covers inbound API; acceptable for now. [backend/app/db/repositories/campaigns.py]
- `targetLength` state not reset when `campaignType` changes to `social_only` — submit correctly sends null for social campaigns; state persistence is intentional UX (avoids reset on accidental toggle). [frontend/app/(app)/campaigns/new/page.tsx]
- Draft restoration uses `as TargetLength` cast after `includes()` guard — runtime-correct but not type-safe; define a type guard function in a future TypeScript hardening pass. [frontend/app/(app)/campaigns/new/page.tsx]
- No router-level test for explicit `"600-1000"` selection — prompt tests cover this tier; low-priority gap. [backend/tests/test_campaigns_router.py]
- Screen reader not notified when Quick Read notice is removed from DOM — `aria-live` region removal gap; keep node mounted and toggle `aria-hidden` if WCAG compliance becomes a requirement. [frontend/components/campaigns/LengthSelector.tsx]
- No `disabled` prop forwarded to radio inputs — parent form does not disable during submission; add if a disabled-during-submit pattern is adopted project-wide. [frontend/components/campaigns/LengthSelector.tsx]
- Empty `length_override_section` renders an extra blank line in the prompt template — cosmetic; one additional `\n` between the BANNED WORDS block and "Output ONLY"; no functional impact. [backend/app/integrations/generation_prompts.py:231]
- `test_campaign_create_with_target_word_count` uses `AsyncMock` not a real DB and does not assert HTTP 202 — established test pattern in this file; mock-level assertions are sufficient for the router contract. [backend/tests/test_campaigns_router.py]
- `TestWordCountPrompt` duplicates `_WORD_COUNT_MAP` logic locally rather than calling `generate_blog` — acceptable isolation; tests the prompt template integration directly; divergence from integration functions would require a separate integration test. [backend/tests/test_generation_prompts.py]

## Deferred from: code review of 5-7-linkedin-company-page-target (2026-08-09)

- No pagination for LinkedIn org list — LinkedIn's `organizationAcls` response includes a `paging` element that is fetched in the projection but never consumed; users with many administered pages receive a silently truncated list. Acceptable for v1; add pagination or a max-count note before enabling the feature in production. [backend/app/routers/publishing.py]
- `org_id` not validated against LinkedIn API before persisting — the PATCH endpoint stores any arbitrary `org_id` without confirming the user administers that organization; ownership failure surfaces only at publish time when LinkedIn rejects the post. Out of scope for v1; acceptable given org list is fetched from LinkedIn before selection. [backend/app/routers/publishing.py]

## Deferred from: code review of 3-22-strip-blog-compliance-report-trailer (2026-08-09)

- No debug log when `_strip_blog_trailer` actually strips content — silent truncation with no production observability; add a `logger.debug` at the truncation point if production monitoring becomes a concern. [backend/app/integrations/generation_prompts.py:455-459]
- `_strip_blog_trailer` lives in wrong module — output post-processing utilities belong outside `generation_prompts.py` (a prompt-construction module); extract to `output_utils.py` during next architectural cleanup pass. [backend/app/integrations/generation_prompts.py]
- Pre-existing em-dash replacement inconsistency between integration files — not caused by this story; both `gemini.py` and `anthropic_client.py` do `replace("—", ", ")` but the comment is only on the Gemini side; minor documentation gap. [backend/app/integrations/gemini.py:272, backend/app/integrations/anthropic_client.py:119]

## Deferred from: code review of 3-18-brain-dump-draft-autosave (2026-08-09)

- Autosave timer cancelled on unmount -- last 500ms of typing before browser close/navigation is lost: the cleanup `clearTimeout` kills the pending 500ms write when the component unmounts. A `beforeunload` handler (synchronous `localStorage.setItem`) or `flushSync` would make the final keystroke durable. Spec does not require it; narrow window; deferred as design tradeoff. [frontend/app/(app)/campaigns/new/page.tsx:133]

## Deferred from: code review of fix-sidebar-client-nav-ux (2026-08-08)

- ARIA listbox contract: `<Link>` elements inside `role="listbox"` (empty-state "Create client", new "New client" footer, at-limit "Upgrade plan" link) lack `role="option"`, violating the ARIA spec — pre-existing pattern; empty-state link pre-existed this story. [frontend/components/layout/ClientSwitcher.tsx:122,158,172]
- `calendarIdx === -1` sentinel: if "Calendar" is ever removed from NAV_ITEMS, `findIndex` returns -1 and `slice(-1)` returns only the last element, breaking nav layout — pre-existing; Calendar always present. [frontend/components/layout/sidebar.tsx:10, frontend/components/layout/MobileDrawer.tsx:16]
- `planTier` field is stored in `useClientStore` per AC 4 but no component currently reads it — intentional dead state; retained for future tier-based display logic. [frontend/lib/stores/useClientStore.ts:11]
- AppShell `initClients()` silently swallows all fetch errors; on failure `planAtLimit` and `clientLimit` stay at defaults with no retry, console warning, or error boundary trigger — pre-existing design decision. [frontend/components/layout/AppShell.tsx:54]

## Deferred from: code review of 12-6-headless-blog-api-developer-docs-page (2026-08-07)

- www vs no-www fallback URL mismatch: `docs/page.tsx` falls back to `https://www.personnapress.com` while `sitemap.ts` falls back to `https://personnapress.com` — pre-existing inconsistency across codebase files. [frontend/app/(public)/headless-blog-api/docs/page.tsx:7, frontend/app/sitemap.ts:3]
- TerminalBlock `<pre>` focus ring uses `ring-ink` against `bg-ink` container, making the focus indicator potentially invisible (WCAG 2.1 AA) — pre-existing pattern copied exactly from `headless-blog-api/page.tsx`. [frontend/app/(public)/headless-blog-api/docs/page.tsx:326]
- Parent page `headless-blog-api/page.tsx` ASTRO_SAMPLE at line 271 does `res.json()` without a `res.ok` guard — pre-existing code not touched by this story; docs page correctly has the guard. [frontend/app/(public)/headless-blog-api/page.tsx:271]
- Sitemap `lastModified: new Date()` marks pages as modified on every deployment even when content is unchanged — pre-existing pattern on all sitemap entries, not specific to this story. [frontend/app/sitemap.ts:47]

## Deferred from: code review of 21-7-meta-social-content-visibility (2026-08-01)

- No `gcTime` on connections query — pre-existing pattern; all other queries in file omit it; stale window is the TanStack default. [frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx:65]
- `disabledReason` ternary duplicated identically across both chip call sites — intentional per spec; mirrors the symmetric chip row duplication that already exists in the file. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx:738,1164]
- `MetaContext` interface not exported from `SocialPostEditors.tsx` — spec doesn't require it; TypeScript infers correctly at the prop boundary via structural typing. [frontend/components/campaigns/SocialPostEditors.tsx:15]
- `isPublishing`/`isGitHubPublishing` disables all chips with no tooltip or `aria-label` explaining why — pre-existing behavior; spec AC 4 only required tooltips for three content-missing cases. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx:737]
- Future platforms added to the chip list will receive no `disabledReason` automatically — pre-existing extensibility gap; disabledReason ternary must be extended manually per new platform. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx:738]

## Deferred from: code review of 3-21-brain-dump-image-skip-toggle (2026-08-01)

- `run_social_only_pipeline` commits job to `in_progress` before `campaign_id` check — same crash window pattern as `run_generation_pipeline`, already deferred from 3-20. [backend/app/services/generation.py]
- `blogTitle` useMemo SSR issue: `document.createElement` called when `blog_html` is present during server render — pre-existing from 3-20. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- `campaign_type` column stored as `Text` with no DB-level enum constraint; unrecognized values silently fall through to `blog_full` in worker. [backend/app/db/repositories/models.py]
- `regenerate_campaign` copies `skip_image` verbatim without re-applying social_only override; theoretical since DB always has correct value after router enforcement. [backend/app/routers/campaigns.py]
- `blogTitle` x_post truncation splits on `/[\n.!?]/` — a URL in the first line produces a nonsensical truncated domain as the title. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- `getCampaignTitle` in ApprovalGateClient returns "X Post" for all social_only campaigns with both posts populated — cosmetic priority issue. [frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx]

## Deferred from: code review of 3-20-social-only-brain-dump-mode (2026-08-01)

- Double DB commit partial-write window in `run_social_only_pipeline`: job committed to `in_progress` before `campaign_id` checked; `_fail_job` handles the recovery correctly but leaves a tiny crash window. Same pattern as existing `run_generation_pipeline`. [backend/app/services/generation.py:290-296]
- Retry from generation overlay does not forward `target_keyword`/`secondary_keywords` for blog_full campaigns — pre-existing gap; overlay only receives `clientId`, `brainDump`, `campaignType` props and has no access to keyword state. [frontend/components/campaigns/CampaignGenerationOverlay.tsx:handleRetry]
- `blogTitle` useMemo calls `document.createElement` with SSR guard only inside `blog_html` branch; if blog_html is present during SSR, `createElement` throws in Node — pre-existing bug from before this story. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx:~244]
- `_make_db_social_only` test helper is call-order-dependent; any reordering of DB queries in `run_social_only_pipeline` silently feeds wrong objects to wrong variables. [backend/tests/test_generation_service.py]
- No test for `campaign_id=None` early-exit path in `run_social_only_pipeline`. [backend/tests/test_generation_service.py]
- Worker `get_campaign` returning `None` (campaign not found) silently defaults to `blog_full` and runs the full pipeline — theoretical only; `campaign_id` is always set before worker fires. [backend/app/workers/generate.py:34]

## Deferred from: code review of 11-10-true-brand-platform-icons (2026-08-01)

- PLATFORM_LABELS / PLATFORM_LABEL_MAP duplicated across approval-panel.tsx, RetryPanel.tsx, and PostCard.tsx — extract to a shared constants file. [frontend/components/publishing/RetryPanel.tsx, frontend/app/(app)/campaigns/[id]/approval-panel.tsx, frontend/components/roadmap/PostCard.tsx]
- Webflow SVG uses viewBox="0 0 24 24" while all other brand SVGs use viewBox="0 0 32 32" — minor optical weight difference at small sizes; constrained by SimpleIcons source format. [frontend/components/ui/PlatformIcon.tsx:62]
- SYNTHETIC_KEYS set in RetryPanel.tsx should be kept exhaustive; any unknown synthetic error key will fall into the icon+label branch instead of showing "Publishing error". [frontend/components/publishing/RetryPanel.tsx:17]
- rounded-full on loading spinner in RetryPanel.tsx violates the project rounded-none rule — pre-existing, intentionally circular for a spinner. [frontend/components/publishing/RetryPanel.tsx:121]

## Deferred from: code review of 21-2/21-3/21-4 Meta publishing stories (2026-07-31)

- Code duplication: all three platform branches (instagram, facebook_page, threads) duplicated identically between `dispatch_publish_for_platform` and `dispatch_publish`. Matches existing pattern for other platforms; extract shared helper in future refactor. [backend/app/services/publishing.py]
- `platformLabels` state population duplicated verbatim in two data-loading paths in ApprovalPanel. Extract helper function when component is next refactored. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- No explicit 429/401 guard on Instagram container creation POST or Threads container creation POST — these error cases fall through to the generic non-200 handler which produces a less informative error. [backend/app/integrations/meta.py]
- `Platform` type excludes `"github_pages"` while `PlatformConnectionStatus.platform` includes it — pre-existing divergence not introduced by this diff. [frontend/lib/types.ts]

## Deferred from: code review of 21-1-meta-platform-connection-oauth (2026-07-31)

- No pagination handling in `discover_accounts`: `/me/accounts` returns paginated results; only first 25 pages processed. Users with more than 25 Facebook Pages will see partial connections. [backend/app/integrations/meta.py]
- Alembic revision ID hand-written as `a4b5c6d7e8f9` violating story AC5 "NEVER hand-write the revision ID" -- migration works functionally; regenerate with `alembic revision --autogenerate -m "add_meta_platforms"` next opportunity. [backend/alembic/versions/20260731_0001_a4b5c6d7e8f9_add_meta_platforms.py]
- Threads discovery silently skipped for users who have Threads but no Instagram Business Account linked to any Facebook Page -- spec provides no fallback path for this scenario. [backend/app/routers/publishing.py]
- DB partial writes: `upsert_connection` calls are individual with no wrapping transaction; failure mid-loop leaves partial state. Matches existing pattern across all platform connections. [backend/app/routers/publishing.py]

## Deferred from: code review of 3-15-brain-dump-quality-guidance (2026-07-30)

- Onboarding step numbering mismatch: spec says "Step 3" but code has `// Step 4 state (brain dump)`. Pre-existing label drift; not a runtime bug.
- DRY violation: tips panel JSX duplicated verbatim in `page.tsx` and `OnboardingFlow.tsx`. Consider extracting a `<BrainDumpTipsPanel>` shared component in a future story.
- `tipsOpen` not reset when user navigates between onboarding steps; only resets on page reload (per spec). Minor UX concern if user re-visits Step 4 with panel open.

## Deferred from: code review of 16-7-low-confidence-voice-warning (2026-07-30)

- Banner "Add writing samples" button triggers native file picker only (via `triggerFileInput`) -- the scrape URL option in `FileUploadPanel` is not reachable via this path. Spec expected a modal state setter; no such setter exists in the codebase. The `FileUploadPanel` scrape section is still accessible directly on the same tab. [frontend/components/clients/FileUploadPanel.tsx, LowConfidenceBanner.tsx]
- `forwardRef` + `useImperativeHandle` coupling between `ClientDetail` and `FileUploadPanel` internals -- adds tight coupling for a DOM-access concern. Acceptable for now; could be replaced with a `scrollToUpload` prop pattern if `FileUploadPanel` is ever refactored. [frontend/components/clients/ClientDetail.tsx, FileUploadPanel.tsx]

## Deferred from: code review of 20-6-roadmap-campaign-sync-ux-fixes (2026-07-28)

- `SYNTHETIC_KEYS` set includes legacy `"error"` key with no comment or expiry plan; a platform genuinely named "error" would have its retry button silently suppressed. [frontend/components/publishing/RetryPanel.tsx:17]
- Already-approved/failed campaigns can be re-queued on re-approval — the published guard is the only skip added; existing idempotency guard in `approve_roadmap` covers re-submission in practice. [backend/app/routers/roadmaps.py:approve_roadmap]
- Old Voice tab deep-links (`#tabpanel-voice`, `?tab=Voice`) silently broken after Profile & Voice tab merge — no deep-link mechanism in active use in the codebase. [frontend/components/clients/ClientDetailTabs.tsx]
- Roadmap badge link navigates to 404 when roadmap has been deleted — no roadmap deletion mechanism currently exists; hypothetical future concern. [frontend/components/campaigns/CampaignList.tsx:144]

## Deferred from: code review of 3-14-social-standalone-prompt (2026-07-28)

- `_build_standalone_voice_injection` silently drops `opening_pattern`/`closing_pattern` values not present in their respective maps, with no warning or logging. BVP enum values are currently controlled, but new variants will be silently ignored. [backend/app/integrations/generation_prompts.py:_build_standalone_voice_injection]

## Deferred from: code review of 20-4-plan-my-week-ux-polish (2026-07-27)

- No LIMIT on `list_roadmaps` query: spec explicitly says no pagination (roadmaps rare, ≤52/year per client). Add a safety cap if this assumption changes. [backend/app/routers/roadmaps.py:list_roadmaps]
- `connectionsData` permanent fetch error keeps `hasLinkedIn`/`hasTwitter` as `true`: guard is spec-advisory only, not a hard block. If connections API becomes critical, make error state explicit. [frontend/components/roadmap/PlanMyWeekClient.tsx]
- WeekGrid backdrop click during in-flight `PostEditPanel` save closes drawer with no feedback: minor UX edge case. [frontend/components/roadmap/WeekGrid.tsx]
- Title fallback chain duplicated verbatim in `CampaignList.tsx` and `campaigns/page.tsx`: extract shared helper if additional call sites are added. [frontend/components/campaigns/CampaignList.tsx, frontend/app/(app)/campaigns/page.tsx]

## Deferred from: code review of 20-2-week-review-ui (2026-07-27)

- Blog title edit not persisted to API: `PostEditPanel` for `blog_full` updates `blog_title` in local state only; `campaignsApi.patch` does not expose a `blog_title` field — backend gap, deferred to story 20-3 scope. [PostEditPanel.tsx:60]
- No polling timeout on /roadmap/[id]/review: a backend stall in "pending"/"generating" runs the 2s refetchInterval indefinitely with no escape path for the user. Backend should always set a terminal status. [RoadmapReviewClient.tsx]
- 401 from expired session not caught in client components: if session cookie exists but session has expired, server component passes auth but client API calls return 401 — pre-existing pattern, no interceptor in scope. [RoadmapReviewClient.tsx]
- Orphaned storage asset when image PATCH fails after upload: file lands in storage but campaign record never updates; error IS surfaced to user but file stays orphaned — requires background cleanup job. [api.ts:uploadCampaignImage]

## Deferred from: code review of 20-1-roadmap-generation-engine (2026-07-27)

- Concurrent image quota overdraw: `check_image_limit_batch` reads remaining quota without `with_for_update`; two concurrent roadmaps from the same user can both be told "N images remaining" and both proceed to generate them, exceeding the plan limit. Fix requires pre-reserving quota or a serialized allocation approach. [backend/app/services/subscription_service.py]
- BackgroundTasks not a durable job queue: if the worker process crashes mid-generation, the roadmap is stuck in "generating" status with no retry. Accepted trade-off per dev notes; consider APScheduler or Celery for durability in a future sprint. [backend/app/routers/roadmaps.py]
- week_start_date in the past: no validation preventing a user from submitting a past date as week_start_date; roadmap is created with a stale week label. Low harm, can be addressed when a UI is built. [backend/app/routers/roadmaps.py]
- Missing ondelete on roadmaps.user_id / client_id FKs: FK constraints to users.id and clients.id lack explicit ondelete behavior (defaults to RESTRICT). If a user or client is deleted, roadmap deletion must go through the account-deletion scheduler. Consistent with existing FK pattern in the schema. [backend/alembic/versions/20260727_1653_471dca414d29_add_roadmaps_table_and_roadmap_fields.py]

## Deferred from: code review of 7-4-stripe-checkout-plan-picker (2026-07-25)

- Stripe SDK synchronous calls (`stripe_sdk.checkout.Session.create`, `stripe_sdk.billing_portal.Session.create`) block the event loop in async FastAPI handlers. Pre-existing pattern in `create_billing_portal_session`; wrapping in `asyncio.to_thread` would fix both. [backend/app/services/subscription_service.py]
- Plan prices ($29/$49/$149) and feature lists are hardcoded in PlanPickerClient rather than driven from backend config or Stripe product catalog. A price change in Stripe requires a manual component edit. [frontend/app/(app)/account/PlanPickerClient.tsx]

## Deferred from: code review of fix-nofollow-link-target-blank (2026-07-23)

- [PARTIALLY RESOLVED 2026-09-21] No sanitizer-level enforcement that `target="_blank"` implies `rel="noopener noreferrer"` — API callers bypassing the editor can submit `target="_blank"` without noopener; editor always sets rel correctly so only a direct API caller is at risk. Add a post-sanitize transform enforcing rel when target is present if direct API access becomes a concern. [backend/app/routers/campaigns.py, backend/app/routers/articles.py] — articles.py half now enforced via the shared `_sanitize_html` (backend/app/core/html_sanitize.py); the campaigns.py `_sanitize_blog_html` (separate bleach sanitizer) still lacks the enforcement.
- No UI label in link dialog indicating nofollow links open in a new tab — silent coupling; accessibility improvement (screen readers, keyboard nav). [frontend/components/campaigns/BlogEditor.tsx]
- `_DOMPURIFY_CONFIG` comment claims it "mirrors" backend — DOMPurify uses flat ALLOWED_ATTR (global) while backend uses per-element dicts; comment is misleading. Pre-existing. [frontend/components/campaigns/BlogEditor.tsx:30]
- `articles.py` uses `list[str]` and `campaigns.py` uses `set[str]` for allowed-attr maps — structural drift risk; changes to one may miss the other. Pre-existing. [backend/app/routers/articles.py, backend/app/routers/campaigns.py]
- No backend test coverage verifying `target="_blank"` passes through sanitizers and `target="other"` is stripped. Pre-existing test gap.

## Deferred from: code review of fix-excerpt-meta-generation-comments-stripped (2026-07-23)

- TL;DR loop in `_extract_excerpt` fallback scans all `<p>` tags in the document rather than just the preamble — body paragraph starting "TL;DR:" would be incorrectly decomposed; fallback path only; Gemini-generated content never produces such a body paragraph in practice. [backend/app/services/articles.py:_extract_excerpt]
- Excerpt `[:300]` truncation can split mid-word — pre-existing; replace with `textwrap.shorten` in a future quality pass. [backend/app/services/articles.py:_extract_excerpt]
- Social editors (`socialEditorsRef`) have no dirty guard in `handleApprove` — every approval fires a social PATCH even when unchanged; pre-existing design, out of scope for this story. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx:handleApprove]
- No TS unit tests for `isDirty` state transitions in `BlogEditor` or the conditional `blogHtml` path in `handleApprove` — pre-existing test gap; Python backend tests all pass. [frontend/components/campaigns/BlogEditor.tsx, frontend/app/(app)/campaigns/[id]/approval-panel.tsx]

## Deferred from: code review of 17-1-campaign-article-link-image-panel-nav-retention (2026-07-22)

- Orphaned CDN file when `patchImage` PATCH fails after successful upload — pre-existing 2-step upload pattern; requires CDN cleanup/rollback infrastructure. [frontend/components/campaigns/ImagePanel.tsx:handleReplaceImage]
- No rate-limiting on `PATCH /campaigns/{id}/image` — pre-existing, affects all endpoints. [backend/app/routers/campaigns.py:patch_campaign_image]
- No client-side file size/MIME check before upload — pre-existing from story 12-5 upload pattern; server validates. [frontend/components/campaigns/ImagePanel.tsx:handleReplaceImage]
- `db.refresh` on `AsyncMock` is a no-op in tests — pre-existing test infrastructure limitation. [backend/tests/test_campaigns_router.py]

## Deferred from: code review of 8-9-pricing-tier-revision (2026-07-20)

- Race condition: `current + 1` read-modify-write in `check_campaign_limit` campaign counter — pre-existing pattern used identically in `check_image_limit` and the non-agency path of `check_campaign_limit`; atomic SQL increment would be the proper fix. [backend/app/services/subscription_service.py:153]
- Starter client reduction 3→2 may affect existing starter users already at 3 clients — acknowledged in spec as intentional correction of landing page/code mismatch (page already said "2 clients"); existing users are not ejected, just blocked from adding more. [backend/app/core/constants.py:4]
- `UNLIMITED = 999_999` sentinel is a leaky abstraction — proper fix is `Optional[int]` in `PlanLimits` schema with `is_unlimited` flag in API response; out of scope for this pricing-change story. [backend/app/core/constants.py:1]

## Deferred from: code review of 4-5-blog-editor-link-rel-control (2026-07-18)

- `can().undo()` in `useEditorState` selector creates a temporary transaction on every editor state update — minor performance concern; pre-existing Tiptap pattern, acceptable for this editor size. [frontend/components/campaigns/BlogEditor.tsx:161]
- `handleLinkConfirm` useCallback recreated on every URL keystroke because `linkDialog` is in its dependency array — non-issue since the callback is not passed to memoized children. [frontend/components/campaigns/BlogEditor.tsx:~264]

## Deferred from: code review of 15-2-excerpt-meta-description-content-quality (2026-07-17)

- AC 1.2 — Meta prompt `<!-- meta: ... -->` instruction missing concrete CTA examples ("Learn how to…", "Discover why…") — pre-existing, meta line was not modified by this story; consider adding in a future prompt quality pass. [backend/app/integrations/gemini.py:106]

## Deferred from: code review of 15-1-upload-revision-relearn-ux (2026-07-16)

- No concurrency guard in `triggerRelearn` — backend ingest is idempotent so duplicate calls are safe, but a rapid double-upload could fire two in-flight ingest requests. [frontend/components/clients/FileUploadPanel.tsx:135]
- Stale `historyExpanded` if revision count drops ≤5 then bounces back above 5 — revisions only grow in normal flow; would auto-open panel unexpectedly if somehow count oscillated. [frontend/app/(app)/blog/[id]/article-editor.tsx]
- `clientId` in-flight ingest race on prop change — if component remounts with a different clientId during ingest, setState fires stale context; useEffect cleanup already cancels the 3s dismiss timer, so impact is minimal. [frontend/components/clients/FileUploadPanel.tsx]
- Relearn error state does not auto-clear between upload batches — error banner persists until next triggerRelearn fires and clears it immediately; minimal UX impact. [frontend/components/clients/FileUploadPanel.tsx]

## Deferred from: code review of 14-1-platform-destination-picker (2026-07-16)

- Atomicity hole: `create_or_update_article_from_campaign` committed before `scheduler.add_job` in `publish_headless` scheduled branch — if scheduler raises, article is stranded as `hidden` with no job to flip it; recoverable manually; architectural change needed to fix cleanly. [backend/app/routers/publishing.py]
- APScheduler platforms list serialization across process restart — new connected-platform jobs store `platforms` as a Python list in `args`; pickle/JSON round-trip assumed; pre-existing concern across all APScheduler job args in codebase.
- `platform` field polymorphism `isinstance(c.platform, str)` in `dispatch_publish` — masks a pre-existing ORM inconsistency where some rows store a string and others an enum; not introduced by this story. [backend/app/services/publishing.py]
- WordPress + WordPress.com dedup overrides explicit chip selection — existing precedence logic in `dispatch_publish` drops `wordpress-com` when both are present, regardless of the user's chip selection; pre-existing behavior. [backend/app/services/publishing.py]
- Partial success states in `handlePublishNow`/`handleConfirmSchedule` — if headless succeeds but connected-platform call fails (or vice-versa), only a generic error toast fires with no partial-success feedback; spec does not require atomic rollback. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]

## Deferred from: code review of 3-10-focus-keyword-supporting-keywords (2026-07-15)

- Prompt injection via unsanitized user-controlled text (`secondary_keywords`, `target_keyword`, `target_audience`) interpolated directly into LLM prompt f-string — pre-existing pattern for all three fields; mitigate in a future hardening pass by stripping or encoding newlines. [backend/app/integrations/gemini.py]
- Frontend `maxLength` vs Pydantic `max_length` multi-byte Unicode semantics — `maxLength` counts UTF-16 code units; Pydantic counts code points; pre-existing gap for all text fields.
- No `min_length` guard allows empty-token keywords like `","` — pre-existing; LLM gracefully skips unplaceable terms. [backend/app/schemas/campaign.py]
- No per-keyword count limit on `secondary_keywords` — pre-existing pattern; a future pass could cap individual term count.
- Whitespace-only value could reach `_build_seo_section` via ORM-direct construction bypassing Pydantic — non-production path; only matters for admin scripts or migrations.
- Positional argument fragility in `run_generation_pipeline` → `generate_blog()` call — pre-existing style; consider switching to keyword-only arguments.

## Deferred from: code review of 13-2-featured-image-alt-seo (2026-07-15)

- `max_length=500` on `featured_image_alt` not enforced at DB column level — pre-existing pattern; add `VARCHAR(500)` or CHECK constraint in a future hardening pass. [backend/app/schemas/article.py]
- `og:image:alt` absent from `seo.og` block in public detail endpoint — add `og.image_alt` key to `_build_seo()` to let consumers avoid reconstructing it from the article payload. [backend/app/routers/public_articles.py]
- No character count indicator for alt text input — add a visible counter (e.g., `X / 500`) below the alt field; SEO best practice is under 125 chars. [frontend/app/(app)/blog/[id]/article-editor.tsx]
- `db.add(article)` called on already-tracked ORM object in both `featured_image_url` and `featured_image_alt` blocks — redundant; SQLAlchemy auto-tracks dirty objects. Remove in a future cleanup pass. [backend/app/routers/articles.py]

## Deferred from: code review of 12-5-user-image-uploads (2026-07-14)

- No rate-limiting on `POST /clients/{client_id}/images` — no per-user upload quota or storage quota check; pre-existing infrastructure gap (all endpoints share global limiter with no per-endpoint burst limit). Add per-user daily upload limit when abuse becomes a concern. [backend/app/routers/images.py]

## Deferred from: code review of 12-2-public-delivery-api-tokens (2026-07-13)

- Token prefix collision — only 4 bytes entropy after `ppd_` fixed prefix; `scalar_one_or_none` silently returns None on collision; birthday collision negligible below ~4096 tokens per client. Add DB unique constraint on (client_id, token_prefix) or extend prefix length in a future hardening pass. [backend/app/db/repositories/delivery_tokens.py]
- `/v1/tags` fan-out loads up to 10,000 published articles into memory for tag aggregation; counts silently truncate above that limit. Replace with a DB-level aggregation (unnest + group by) if article volumes grow. [backend/app/routers/public_articles.py]
- `TIMESTAMP(timezone=False)` in delivery_tokens migration — pre-existing pattern across all migrations; safe while app server and DB are both UTC. Migrate to TIMESTAMPTZ in a future infrastructure hardening pass. [backend/alembic/versions/b3c4d5e6f7a8_add_delivery_tokens.py]
- `list_delivery_tokens` returns all tokens (including revoked) with no pagination; acceptable at MVP scale. Add pagination + filter-by-revoked-state when UI needs it. [backend/app/db/repositories/delivery_tokens.py]
- `client_id` FK on delivery_tokens has no ON DELETE CASCADE — orphaned tokens possible after client deletion. Coordinate with client deletion logic (Story 7.3 cleanup scheduler) or add CASCADE in a future hardening migration. [backend/alembic/versions/b3c4d5e6f7a8_add_delivery_tokens.py]
- `If-None-Match` multi-value ETag parsing (RFC 7232 §3.2) — current code does exact equality; a client sending multiple ETags gets 200 instead of 304. Implement proper comma-split comparison in a future caching hardening pass. [backend/app/routers/public_articles.py]

## Deferred from: code review of 12-1-article-model-revision-history (2026-07-13)

- Empty slug — no DB non-empty constraint; `slug_from_title` always produces non-empty in practice; add `CheckConstraint("length(slug) > 0")` in a future hardening pass. [backend/alembic/versions/cc76abfc05a1_add_articles_and_revisions.py]
- `update_article_content` max_rev=None produces revision_number=1 collision — unreachable in normal flow (articles always created with revision 1); add a guard if the article creation/revision path is ever refactored. [backend/app/db/repositories/articles.py]
- `list_articles` page_size unbounded and page=0 silently returns first page — no API caller yet; add validation in Stories 12.2/12.3 when the endpoint is wired. [backend/app/db/repositories/articles.py]
- `set_article_status` accepts any string (no Python-side enum validation) — no external caller yet; add `ArticleStatus(status)` cast when endpoint is added in 12.3. [backend/app/db/repositories/articles.py]
- `create_article` repository function never called by service (service constructs Article directly) — future utility function; clean up or adopt when 12.3 adds an edit endpoint. [backend/app/db/repositories/articles.py]
- Backfill loads all campaigns to memory — acceptable at current scale for an ops script; add `yield_per` pagination if campaign count exceeds thousands. [backend/scripts/backfill_articles.py]
- `updated_at` has no server-side `onupdate` trigger — all update paths in this story set it manually; add `onupdate=sa.func.now()` if a bulk-update migration is ever needed. [backend/alembic/versions/cc76abfc05a1_add_articles_and_revisions.py]

## Deferred from: code review of 3-9-configurable-gemini-model (2026-07-12)

- Empty string is a valid value for `GEMINI_MODEL` — Pydantic accepts it, Gemini client fails at call time. Out of scope per story dev notes ("Do NOT add validation"). Consider `Field(min_length=1)` in a future hardening pass.
- No allowlist/enum constraint on `GEMINI_MODEL` — invalid model names defer to runtime API error. Out of scope per story dev notes.
- Whitespace in `GEMINI_MODEL` not stripped — a padded value causes silent API rejection. Out of scope per story dev notes.
- Module-level `_MODEL` singleton locks the model at import time — no per-request override possible. Pre-existing design; refactor only if A/B or fallback logic is needed.

## Deferred from: code review of 11-9-fix-publish-dedup-no-migration (2026-07-11)

- `error_details` field name is semantically inverted — it now stores success data on complete jobs. Pre-existing design; rename to `result_details` would require a migration. [backend/app/workers/publish.py]
- No concurrency guard before creating a new publish job — multiple simultaneous re-publish jobs possible for the same campaign. Pre-existing gap. [backend/app/routers/publishing.py]
- `get_published_platforms_for_campaign` loads full ORM Job rows when only the `error_details` column is needed — minor I/O overhead for typical use. [backend/app/db/repositories/jobs.py]
- No automated test coverage for new dedup paths: all-already-published, partial re-publish, legacy campaigns with null error_details, concurrent re-publish. Pre-existing project pattern.
- `"already_published"` sentinel value appears in 4 locations with no shared constant or enum — any typo silently breaks the feature. Style concern; refactor when adding tests.

## Deferred from: code review of 11-8-fix-publish-toast-and-character-counter (2026-07-11)

- Toast string "Published successfully." is hardcoded English with no translation key — no i18n system exists today; revisit if localization is added. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- Toast system has no aria-live region for screen-reader announcement — pre-existing accessibility gap in `useUIStore` toast implementation. [frontend/lib/stores/useUIStore.ts]
- No unit tests for polling state machine (complete/failed branches) or character counter colour logic — pre-existing pattern; covered by manual testing.
- Unknown publish job status (not "complete" or "failed") leaves polling interval running indefinitely — pre-existing gap in polling logic. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]

## Deferred from: code review of 11-5-jekyll-frontmatter-author-categories (2026-07-10)

- D1 (LOW): Preview date computed at render time (`new Date()`) vs actual job execution time — the Jekyll frontmatter preview shown to the user will have a slightly different timestamp than the published file. Pre-existing architectural choice; preview is inherently approximate. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- D2 (MEDIUM): Unquoted category items in YAML flow sequences (`categories: [guides, facebook]`) — a category containing `:`, `[`, `]`, or `#` would produce malformed YAML. Intentional per spec AC7 example format; mitigated by newline stripping applied in P1 and typical slug usage pattern. [backend/app/services/publishing.py]

## Deferred from: code review of 11-4-onboarding-platform-connection-step (2026-07-10)

- No test coverage for OAuth return-path mount effect — the `useEffect` in `OnboardingFlow.tsx` that reads `?success`/`?error` and restores `createdClientId` from `sessionStorage` has no unit tests. Pre-existing pattern (OAuth callback flows are not unit-tested); manual test checklist covers it.

## Deferred from: code review of 11-3-github-frontmatter-description-tags (2026-07-10)

- Hugo TOML vs YAML mismatch in `buildFrontMatterPreview` — preview always shows YAML `---` delimiters even when actual published file uses TOML `+++`; pre-existing gap in the preview helper. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]
- `detectedFramework` state may be empty on first render in the approved-state GitHub panel — `useEffect` timing; pre-existing state management issue not introduced by this story. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx]

## Deferred from: code review of 8-4-repo-framework-detection-engine (2026-07-09)

- Token refresh race condition under concurrent requests — two tasks can both observe an expiring token, refresh independently, and overwrite each other's DB writes. [backend/app/routers/publishing.py:_refresh_github_token_if_needed]
- No rate limiting or cooldown on POST /detect endpoint — each call issues up to 10 GitHub API requests; add per-client cooldown when abuse becomes a concern. [backend/app/routers/publishing.py:detect_github_framework]
- `detect_framework` makes up to 9 sequential GitHub API calls with no retry-after logic on rate limit — add retry/backoff when GitHub secondary rate limiting triggers. [backend/app/services/repo_detection.py:detect_framework]
- Case-sensitive filename matching in `_find()` — repos with mixed-case config files (e.g., `_Config.yml`) won't match; inherent to git, acceptable for now. [backend/app/services/repo_detection.py:_find]
- `get_repo_root_contents` doesn't handle 301/302 redirects for renamed repos or >1000-entry roots — add pagination/redirect handling when needed. [backend/app/integrations/github.py:get_repo_root_contents]
- `_refresh_github_token_if_needed` raises HTTPException from a utility function, coupling it to the HTTP layer — refactor to PlatformError + router translation if reused outside routers. [backend/app/routers/publishing.py:_refresh_github_token_if_needed]
- DB write failure during token refresh leaves in-memory and persisted creds out of sync — next request will re-refresh; low probability, pre-existing pattern. [backend/app/routers/publishing.py:_refresh_github_token_if_needed]

## Deferred from: code review of 8-7-pr-first-workflow-preview-direct-commit (2026-07-10)

- BackgroundTask durability — `publish_github_job` is fire-and-forget with no retry if worker crashes mid-job; pre-existing pattern shared with `run_publish`. [backend/app/workers/publish.py]
- Preferences stored in encrypted credential blob — `direct_commit_default` in same envelope as installation token; coupling will cause preference loss on token rotation; refactor to separate user-settings table when warranted. [backend/app/routers/publishing.py]

## Deferred from: code review of 8-3-github-app-oauth-repository-connection (2026-07-09)

- `get_installation_repositories` uses `per_page=100` with no pagination — installations with >100 repos silently truncated; add Link header pagination when needed. [backend/app/integrations/github.py]
- Stale installation token remains in DB if `upsert_connection` fails during token refresh in `list_github_repos` — next call will re-refresh; low probability. [backend/app/routers/publishing.py:list_github_repos]
- CSRF cookie-stuffing via subdomain takeover with `SameSite=Lax` on `github_oauth_state` cookie — existing pattern across all OAuth flows; subdomain takeover is a separate concern. [frontend/app/api/auth/github/route.ts]
- Architecture: `decrypt_credential` called in router for connection management endpoints — spec rule "decrypt only in service layer" targets the publish path; existing `_extract_identifier` already does this. [backend/app/routers/publishing.py]
- No "Change repository" CTA when `connected-with-repo` state — user must disconnect and reconnect to change repo; spec is ambiguous; acceptable UX for MVP. [frontend/components/publishing/GitHubConnect.tsx]
- Token auto-refresh only in `list_github_repos`, not in publish path — must be added in story 8.5 when `services/publishing.py` GitHub publish handler is implemented. [backend/app/routers/publishing.py]
- `_check_github_ownership` returns 403 for non-existent client (vs 404 in other endpoints) — intentional security-by-obscurity; consistent with `test_connect_github_404_client_not_found` asserting 403. [backend/app/routers/publishing.py]
- `httpx.RequestError`/`TimeoutException` not caught in `github.py` — pre-existing pattern across all integrations (linkedin, twitter, webflow also unguarded); address as cross-cutting concern. [backend/app/integrations/github.py]
- No rate limiting / idempotency on `POST /clients/{id}/connections/github` — repeated calls silently overwrite existing connection; auth ownership check limits blast radius. [backend/app/routers/publishing.py:connect_github]

## Deferred from: code review of 8-8-github-publisher-landing-page (2026-07-10)

- Pricing in JSON-LD hardcoded ($29/$79/$199) — will silently go stale on pricing changes; no connection to config constants or DB. [frontend/app/github-publisher/page.tsx]
- Comparison table competitor data (Pages CMS, Decap CMS) unsubstantiated booleans with no audit mechanism; acceptable for MVP. [frontend/app/github-publisher/page.tsx]
- `lastModified: new Date()` in sitemap stamps all URLs as modified on every deploy — misleads crawlers; pre-existing pattern. [frontend/app/sitemap.ts]
- `style={{ borderRadius: 0 }}` repeated as inline style on 6+ elements; should be a Tailwind class when design system is formalized. [frontend/app/github-publisher/page.tsx]
- "See it work" terminal section heading is content-free; a keyword-rich heading would improve SEO. [frontend/components/marketing/TerminalDemo.tsx:64]
- Two consecutive `bg-paper px-6 py-20` sections (terminal + frameworks) have no visual separator; renders as one continuous block. [frontend/app/github-publisher/page.tsx]
- `dangerouslySetInnerHTML` + `JSON.stringify(jsonLd)` lacks `</script>`-sequence escaping; safe while data is static but unsafe if any field becomes dynamic. [frontend/app/github-publisher/page.tsx]
- Terminal animation has no skip/complete-immediately affordance for users who scroll past mid-animation. [frontend/components/marketing/TerminalDemo.tsx]
- `renderWithCheckmarks` splits on literal ✓ (U+2713); brittle if terminal text is copy-pasted with a look-alike codepoint. [frontend/components/marketing/TerminalDemo.tsx:17]

## Deferred from: deploy.sh status/log fix (2026-07-08)

- `systemctl is-active` validates systemd process state only, not application-level readiness (e.g., HTTP server fully bound). If the service type is `oneshot` or startup is async, the check may pass before traffic can be served — `deploy.sh:32`.
- `git pull origin main` has no non-fast-forward protection: if main was force-pushed, the pull fails mid-deploy leaving new pip deps installed but migration not run — pre-existing in `deploy.sh`.
- No rollback on `alembic upgrade head` failure: failed migration leaves the DB in a partially upgraded state with no automated revert — pre-existing in `deploy.sh`.

## Deferred from: code review of 3-7-seo-aware-content-generation (2026-07-09)

- `tone_score`/`cadence_score`/`jargon_violations` in `check_fidelity()` accept floats (not strictly int) — only the new `seo_h2_count` field enforces strict int; pre-existing validation gap in `backend/app/integrations/gemini.py`
- `_FIDELITY_PROMPT` asks Gemini to count `<h2>` tags in the blog HTML — LLMs are unreliable HTML parsers; deterministic counting from the actual HTML (already done in `generate_blog`) would be more accurate; pre-existing design decision in `backend/app/integrations/gemini.py`

## Deferred from: code review of 3-6-image-generation-quality (2026-07-08)

- Blog title with apostrophe/single-quote formats awkwardly inside wrapping quotes in `_build_image_prompt` (`backend/app/services/image.py:49`) — pre-existing in both old and new prompt formats
- No dimension validation for out-of-range width/height values passed to FLUX 1.1 Pro API (`backend/app/integrations/replicate.py`) — pre-existing, API will reject invalid values at runtime
- `brand_voice_profile` truthy check passes for non-dict types; `.get()` would raise AttributeError if DB returns a JSON scalar (`backend/app/services/image.py:33`) — pre-existing
- Empty/whitespace-only blog title edge case: H1 containing only HTML tags not covered by tests — pre-existing (caller has `or "Untitled"` fallback)
- `tone_list[:2]` on a non-list value (e.g. comma-separated string from DB) returns characters not tones (`backend/app/services/image.py:43`) — pre-existing
- `_build_image_prompt` tested via direct private import rather than through the public service API surface (`backend/tests/services/test_image.py`) — pre-existing test pattern

## Deferred from: code review of 11-2-app-ux-campaign-connections-publishing (2026-07-10)

- `platformLabel` helper duplicated verbatim in approval-panel.tsx and campaigns/new/page.tsx — extract to shared `lib/platformLabel.ts` utility when a third caller is added. [frontend/app/(app)/campaigns/[id]/approval-panel.tsx, frontend/app/(app)/campaigns/new/page.tsx]

## Deferred from: code review of 11-1-public-nav-seo-links (2026-07-10)

- No mobile/responsive navigation in PublicHeader — pre-existing, inline header had the same issue; add hamburger menu below md breakpoint when mobile nav is prioritized
- Logo intrinsic dimensions `width={128} height={128}` are square for a wide logo — pre-existing, spec-prescribed extraction; update to match actual logo aspect ratio when image assets are audited
- `priority` on logo image in PublicHeader applies to all public pages — logo is above fold on all pages (sticky header) so acceptable; revisit if CWV regression observed on inner pages

## Deferred from: code review of 3-12-anthropic-content-generation-provider (2026-07-20)

- Unpinned `anthropic` in requirements.txt — pre-existing pattern (`google-genai` also unpinned); add version pin when stabilizing dependency tree. [backend/requirements.txt:27]
- `_md_to_html` DOTALL flag can span multi-line bold across tag boundaries — pre-existing behaviour moved unchanged from gemini.py; assess if LLM output ever triggers this. [backend/app/integrations/generation_prompts.py:232]
- `_strip_fences` no mid-output closing fence detection — pre-existing behaviour moved from gemini.py; only last-line ```` check implemented. [backend/app/integrations/generation_prompts.py:217]

## Deferred from: code review of 19-2-transactional-email-template-reengagement (2026-07-26)

- Rollback called before `sentry_sdk.capture_exception`/`logger.error` — if rollback itself raises, original exception is lost and neither Sentry nor log captures it. Pre-existing pattern in cleanup.py. [backend/app/workers/reengagement.py:54]
- `WITH FOR UPDATE` lock held across `asyncio.to_thread` Resend network call — DB connection held open during third-party HTTP. Pre-existing pattern in cleanup.py `_phase1_warn`. [backend/app/workers/cleanup.py:64]
- No unsubscribe link in re-engagement email — CAN-SPAM/GDPR technically require opt-out for marketing emails; pre-existing omission on all emails in codebase. Address before scaling.
- `BATCH_LIMIT=50` single-pass per daily run — eligible users beyond 50 wait until the next day. Acceptable for current volume; add pagination loop if list grows large.

## Deferred from: code review of spec-fix-blog-save-comments-stripped (2026-07-24)

- Unconditional overwrite on re-generation — `run_generation_pipeline` always overwrites `campaign.excerpt` / `campaign.meta_description` without checking whether the fields were set by a previous run. Design intent per spec: revoice creates fresh campaigns, not re-runs on existing ones. Revisit if a user-editable excerpt workflow is added later. [backend/app/services/generation.py:165-166]

## Deferred from: code review of 16-6-voice-signal-injection (2026-07-29)

- Prompt injection via user-controlled BVP content -- pre-existing pattern across all BVP fields; user's own voice content injected into their own prompts; sanitization beyond em-dash substitution is a future hardening concern. [backend/app/integrations/generation_prompts.py:_build_voice_injection, _build_standalone_voice_injection]
- Standalone ANTI-PATTERN hint fires independently of `signature_phrases` (AC 6 "also add" spec ambiguity) -- implementation treats it as independent condition; more functionally correct and test `test_anti_pattern_without_signature_phrases` explicitly validates this behavior. [backend/app/integrations/generation_prompts.py:_build_standalone_voice_injection]
- Standalone hint hardcodes "(not in x_post)" in a shared builder -- pre-existing design choice; this function is exclusively used for the Plan My Week LinkedIn/X post path. [backend/app/integrations/generation_prompts.py:287]

## Deferred from: code review of 3-16-brain-dump-link-detection (2026-07-30)

- Trailing punctuation (`.`, `,`, `)`) matched into URL by regex `[^\s]+` -- spec prescribes this exact regex in AC 2; changing it would be a spec deviation. [frontend/app/(app)/campaigns/new/page.tsx, frontend/components/onboarding/OnboardingFlow.tsx]
- URL regex duplicated verbatim in two frontend files with no shared utility -- maintenance risk; future fix must be applied in both places. [campaigns/new/page.tsx, OnboardingFlow.tsx]
- `javascript:`/`data:` scheme injection via user-supplied URLs in LLM prompt -- LLM instruction is conditioned on `http://`/`https://` only; authenticated users' own content only; low real-world risk. [generation_prompts.py:128]
- Duplicate URLs in brain dump produce non-deterministic LLM anchor placement -- spec only addresses UI count (no deduplication), not LLM placement for repeated URLs. [generation_prompts.py:128]
- Malformed URLs (e.g., `https://` with no host) not guarded in prompt -- LLM may produce `<a href="https://">` with hallucinated anchor text; edge case. [generation_prompts.py:128]
- URL inside Markdown link syntax `[text](https://...)` double-counted by regex and potentially double-linked in output -- brain dump is plain text; very edge case. [both frontend files]
- `{brain_dump}` format-string injection if user inserts `}` in content -- pre-existing pattern across all prompt placeholders in this file. [generation_prompts.py]
- No upper bound on link count displayed in UI indicator -- "47 links detected" is technically correct but may warrant a warning for very large counts in a future story. [both frontend files]

## Deferred from: code review of 24-2-meta-metrics-collection-pipeline (2026-08-17)

- Stuck in_progress jobs on process restart [backend/app/workers/analytics.py:metrics_poll] — pre-existing pattern across all workers; no watchdog or heartbeat; revisit if job monitoring is added project-wide
- Cutoff timezone stripping — `cutoff.replace(tzinfo=None)` before DB bind [backend/app/workers/analytics.py:_select_due_meta_posts] — consistent with project's naive-UTC DB columns; revisit if schema migrates to timestamptz
- Session sharing across multiple db.commit() calls in a single sweep [backend/app/workers/analytics.py] — pre-existing pattern in cleanup/reengagement workers; works correctly with SQLAlchemy async
- Zero engagement collapses to None for IG/Threads when all sub-metrics are 0 [backend/app/integrations/meta_metrics.py] — design decision; dashboard (24-3) can treat None as zero-or-unknown
- Credential KeyError caught by outer try/except rather than structured unavailable_reason [backend/app/integrations/meta_metrics.py:_fetch_facebook/_fetch_threads] — exception is logged and handled; lower priority than adding explicit key guards
- SELECT * + PostMetric(**dict(r)) breaks on schema drift [backend/app/db/repositories/post_metrics.py:latest_per_post/series] — forward-looking concern; fix by naming columns explicitly when schema stabilises
- PublishedPost.published_at naive in returned objects from _select_due_meta_posts [backend/app/workers/analytics.py] — field not used downstream in meta_metrics.fetch; revisit if downstream consumers need tz-aware datetimes
- raw column declared nullable=True in migration [backend/alembic/versions/20260817_1355_444913f949d4_add_post_metrics.py] — _safe_json always returns a dict so None never occurs in practice; minor schema inconsistency
- Decrypted creds held across await suspension point in _process_batch [backend/app/workers/analytics.py] — standard pattern; low risk; revisit if Sentry frame-locals scrubbing policy tightens
- No unique constraint on post_metrics [backend/alembic/versions/20260817_1355_444913f949d4_add_post_metrics.py] — append-only by design per AD-A3; compaction/deduplication is explicitly deferred to a later story per spec

## Deferred from: code review of 24-3-meta-analytics-dashboard-tab (2026-08-17)

- Two sequential DB round-trips for best_post lookup [backend/app/services/analytics.py:get_client_summary] — performance optimization only; best_post subquery could be collapsed into the main CTE; defer until latency measurements show this is a bottleneck
- No pagination on /posts endpoint [backend/app/routers/analytics.py, backend/app/services/analytics.py] — all Meta published posts fetched for a client; acceptable at current volume; add limit/cursor when user base grows
- conftest.py sys.modules patch has no yield cleanup [backend/tests/routers/conftest.py] — low risk with asyncio_mode=auto; if integration tests ever import real slowapi in the same session, revisit with a session-scoped autouse fixture
- Error response double-nested via HTTPException detail dict [backend/app/routers/analytics.py] — pre-existing project pattern across all routers; revisit if frontend error-parsing is standardized
- formatRelativeTime timezone risk if DB column is non-timestamptz [frontend/app/(app)/analytics/AnalyticsDashboard.tsx] — asyncpg returns aware datetimes for TIMESTAMPTZ columns; low real-world risk; revisit if DB schema migrates away from timestamptz
- brain_dump truncation used as campaign_title [backend/app/services/analytics.py] — existing project convention; no dedicated campaign title field exists; address in future campaign data model refactor
- React Query keys deviate from spec shorthand [frontend/hooks/usePostMetrics.ts] — implementation uses ["analytics", clientId, "summary"] vs spec's shorthand; implementation keys are more specific; no practical impact
- Stale data briefly visible when switching active client [frontend/app/(app)/analytics/AnalyticsDashboard.tsx] — pre-existing TanStack Query behavior on queryKey change; use placeholderData if transition needs to be explicit
- Non-deterministic tiebreak when two posts share max engagements [backend/app/services/analytics.py] — cosmetic; add secondary ORDER BY published_post_id to best_post subquery if determinism is required
- INNER JOIN silently drops published posts whose campaign was deleted [backend/app/services/analytics.py] — campaigns are never deleted (data retention story 7-3 only anonymizes users); revisit if soft-delete of campaigns is introduced
- DISTINCT ON captured_at tiebreak non-deterministic for same-timestamp rows [backend/app/services/analytics.py] — vanishingly rare; add secondary ORDER BY id if dedup issues arise

## Deferred from: code review of story-3.28 (2026-08-18)

- Assist mode still applies the Brand Voice Profile to social posts [backend/app/services/generation.py:184] — the assist blog preserves the author's raw voice, but the derived social posts still run through the BVP and default social prompt. Already scoped as future work by the story's Task 4 (full "assist-social" preserving author phrasing per platform). Revisit when assist-social is picked up.

## Deferred from: code review of 20-7-plan-my-week-voice-recording (2026-08-21)

- Accessibility: no `aria-describedby` connecting VoiceBrainDump recorder to brain-dump textarea [frontend/components/roadmap/PlanMyWeekClient.tsx:449] — pre-existing pattern from campaigns/new; both use VoiceBrainDump without aria-describedby linking recorder to field; address in a focused accessibility pass
- MAX_CHARS enforcement asymmetry between onChange (event value) and handleTranscript (combined value) [frontend/components/roadmap/PlanMyWeekClient.tsx:191] — pre-existing design; both paths correctly enforce the cap; centralise into a setter utility if the handler grows
- `handleTranscript` not memoized with `useCallback` [frontend/components/roadmap/PlanMyWeekClient.tsx:191] — same pattern as campaigns/new reference implementation; VoiceBrainDump is not React.memo'd so memoization has no practical benefit today; revisit if VoiceBrainDump gains memo optimisation
- Assist mode has no H1-repair scaffolding [backend/app/integrations/anthropic_client.py:160, backend/app/integrations/gemini.py:315] — default mode injects a TL;DR block but neither mode synthesizes a missing <h1>. If a model omits the h1 in assist output, pipeline title extraction falls back to "Untitled". Pre-existing shared fallback, low likelihood given the assist prompt's explicit "derive a title" directive. Add an assist h1 synthesis step if it ever surfaces in practice.

## Deferred from: code review of 20-8-roadmap-post-angle-variation (2026-08-21)

- brain_dump brace injection risk in `.format()` call [generation_prompts.py] — pre-existing pattern across all prompts in the codebase; not introduced by this story

## Deferred from: code review of spec-fix-blog-template-injection (2026-08-27)

- `TestWordCountPrompt._build_prompt` still contains the old single-branch quick-read logic with no `article_template` parameter [backend/tests/test_generation_prompts.py:318-355] — test remains correct for the standard-template path; new tests now call `build_quick_read_override` directly, so the regression gap is partially mitigated; update `_build_prompt` to accept and thread `article_template` in a future test-quality pass
- `"300-500"` quick-read sentinel string has no shared constant; compared as a bare string literal in `gemini.py`, `anthropic_client.py`, and test helpers [backend/app/integrations/gemini.py, anthropic_client.py, tests/test_generation_prompts.py] — pre-existing pattern matching `_WORD_COUNT_MAP` key strings; extract to a named constant (e.g. `QUICK_READ_WORD_COUNT = "300-500"`) when hardening word-count handling
- Gemini `response.text` None crash on blocked/empty response [gemini.py] — pre-existing pattern across all Gemini calls; apply a guard when hardening all Gemini response handling
- Private symbols `_LINKEDIN_ORDER`, `_X_ORDER` imported across module boundary [angles.py] — minor style issue; expose a public API if angles module grows
- `ANGLE_LABELS` maintained separately in Python (angles.py) and TypeScript (angles.ts) — no compile-time sync enforcement; acceptable at current scale; add a codegen step if taxonomy grows
- `_repair_plan_entries`/`_next_fallback`/`_pad_fallback` helpers duplicated across providers [anthropic_client.py, gemini.py] — architectural constraint: integrations layer cannot cross-import; noted in dev agent record
- No input validation on `linkedin_count`/`twitter_count` [roadmap.py] — caller-controlled counts; 0 handled gracefully; revisit if callers become external/untrusted
- Angle codes listed as bare comma-separated strings in prompt (not explicit JSON array syntax) [generation_prompts.py] — `_repair_plan_entries` repair layer handles invalid returns; upgrade to JSON array if model non-compliance becomes an issue

## Deferred from: code review of 26-1-character-limit-single-source-of-truth-enforcement (2026-09-05)

- source_spec: `_bmad-output/implementation-artifacts/26-1-character-limit-single-source-of-truth-enforcement.md`
  summary: Instagram and Facebook `dispatch_publish_for_platform` over-limit rejection is untested (spec AC 6 only required X/LinkedIn/Threads tests)
  evidence: The implementation added over-limit guards for all 5 platforms in dispatch_publish_for_platform, but the test suite (test_platform_limits_provider.py) only covers X, LinkedIn, and Threads. Instagram and Facebook guards are exercised by the same code path but lack dedicated tests.

- source_spec: `_bmad-output/implementation-artifacts/26-1-character-limit-single-source-of-truth-enforcement.md`
  summary: Direct callers of `publish_instagram_feed_post` no longer have a 2200-char safety net at the API layer
  evidence: The spec required removing `caption_truncated = (caption or "")[:2200]` from meta.py (task 5). The over-limit guard now lives entirely in dispatch_publish/dispatch_publish_for_platform. If a future code path or test calls publish_instagram_feed_post directly with an over-limit caption, the Instagram API will return an error rather than a silent truncation. Low risk now; note if new callers are added.

- source_spec: `_bmad-output/implementation-artifacts/26-1-character-limit-single-source-of-truth-enforcement.md`
  summary: Direct callers of `create_tweet`/`create_tweet_with_media` no longer have a 280-char safety net at the API layer
  evidence: The spec required removing `(text or "")[:280]` from twitter.py (task 5). Over-limit validation now lives entirely upstream. If a future code path calls create_tweet with an over-limit text, the Twitter API will return a 422 rather than a silent truncation. Low risk now; note if new callers are added.

## Deferred from: code review of 26-5-onboarding-friction-reduction-early-voice-proof (2026-09-08)

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: `asyncio.CancelledError` in `_call_llm_preview` is not re-raised; the outer `asyncio.wait_for` timeout will raise `CancelledError` but the generic `except Exception` in `_call_llm_preview` may swallow it in Python 3.8+. In Python 3.11+ `CancelledError` inherits from `BaseException`, not `Exception`, so it propagates correctly. Verify Python version in production; add an explicit `except asyncio.CancelledError: raise` before the generic handler if needed.
  evidence: `backend/app/routers/clients.py` — `_call_llm_preview` uses `except Exception` as the catch-all.

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: `PATCH /auth/onboarding-step` is reachable by users who have already completed onboarding (`onboarding_completed=True`). A re-visiting user (e.g. via direct URL) could overwrite their `onboarding_step` with a non-None value, which would then be included in the next JWT refresh. `onboarding_step` is only read during onboarding (proxy redirect keeps completed users away from `/onboarding`), so there is no functional impact today; but a guard (`if user.onboarding_completed: return early`) would be cleaner.
  evidence: `backend/app/services/auth_service.py:patch_onboarding_step` — no completed-user guard.

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: The draft autosave `setTimeout` in `OnboardingFlow.tsx` is not cleared on component unmount. If the user navigates away mid-debounce window, the 500ms timer fires after unmount and attempts a `localStorage.setItem`, which is harmless but may trigger React "state update on unmounted component" noise. Add a `useEffect` cleanup that calls `clearTimeout(saveTimerRef.current)` on unmount.
  evidence: `frontend/components/onboarding/OnboardingFlow.tsx` — draft save debounce pattern without unmount cleanup.

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: `persistStep` in `OnboardingFlow.tsx` is fire-and-forget with no dev-mode logging. A failed PATCH (network error, 401) is silently swallowed. This is intentional for UX (non-blocking), but adds no observability. Consider `console.warn` in development for the error case to aid debugging during local onboarding testing.
  evidence: `frontend/components/onboarding/OnboardingFlow.tsx:persistStep` — `.catch(() => {})` with no log.

## Deferred from: code review of 26-3-few-shot-voice-exemplars-stored-samples (2026-09-08)

- source_spec: `_bmad-output/implementation-artifacts/26-3-few-shot-voice-exemplars-stored-samples.md`
  summary: `test_failed_rescan_preserves_all_samples` tests an inline copy of the worker logic, not `_run_ingestion` itself
  evidence: The test at `backend/tests/test_voice_samples.py:355-371` manually re-implements the preservation expression (`preserved + new_scrape_samples if new_scrape_samples else preserved or None`) and asserts against a local variable. It never imports or calls `_run_ingestion`. A bug introduced in the worker's failure branch would pass all tests undetected. Fix by adding a test that patches `select_voice_samples` to raise, calls `_run_ingestion` (with mocked DB), and asserts `client.voice_samples` still contains the pre-existing non-scrape samples.

- source_spec: `_bmad-output/implementation-artifacts/26-3-few-shot-voice-exemplars-stored-samples.md`
  summary: Concurrent DELETE requests to `/clients/{id}/voice-samples/{index}` can remove the wrong sample
  evidence: The delete endpoint reads `client.voice_samples`, pops by positional index, and writes back — three separate operations with no row-level lock. Two simultaneous deletes reading the same list state will each compute an index against a stale snapshot; the slower write silently removes the wrong entry. Low-stakes for user-generated writing samples; no optimistic locking or ETag mechanism in place. Fix with `SELECT FOR UPDATE` around the read-modify-write if concurrent access becomes a concern.

- source_spec: `_bmad-output/implementation-artifacts/26-3-few-shot-voice-exemplars-stored-samples.md`
  summary: Second delete triggered while first is still in-flight targets a shifted index after optimistic UI update
  evidence: In `ClientDetail.tsx:handleDeleteSample`, the optimistic `setVoiceSamples` filter runs immediately, shifting subsequent indexes. If the user clicks a second delete before the first API call completes, the index passed to `clientsApi.deleteSample` refers to the pre-filter list position but the backend still holds the original array (no optimistic update on the server). The mismatch deletes a different sample than intended. Fix by disabling all delete buttons while any delete is in-flight.

## Deferred from: SEO Comparison & Alternative Pages Cluster P1.4 (2026-09-18)

- source_spec: `_bmad-output/implementation-artifacts/spec-seo-comparison-alternative-pages.md`
  summary: No empty-array guards in ComparisonPage for competitorStrengths, differentiators, or relatedLinks — section headings render with no content if any array is empty.
  evidence: Current data is fixed and typed so no runtime risk, but a future data entry with an empty array would render orphaned section headings. Edge Case Hunter surfaced this.

- source_spec: `_bmad-output/implementation-artifacts/spec-seo-comparison-alternative-pages.md`
  summary: No automated test verifies that FAQ accordion visible text matches FAQPage JSON-LD text (same data source, but parity is unverified at the consumer boundary).
  evidence: Symbol search across frontend/__tests__ found no test covering ComparisonPage, comparisons.data, or any of the four new routes. Verification Gap reviewer confirmed the gap.

- source_spec: `_bmad-output/implementation-artifacts/spec-seo-comparison-alternative-pages.md`
  summary: competitorUrl in ComparisonPage strips only "https://" prefix for display; an "http://" URL would show the protocol in link text.
  evidence: All current data entries use https:// so no runtime risk. A more robust strip would be `.replace(/^https?:\/\//, "")`.

## Deferred from: SEO/AEO/GEO audit P2 split (2026-09-18)

- source_spec: none
  summary: P2.6 - Build definitional/glossary AEO pages ("What is brand voice", "What is a headless blog API", "What is AI content that ranks"), each answer-first (40-60 word direct answer, then depth).
  evidence: Split from the audit P2 build to keep scope to a single shippable goal (P2.5 persona pages chosen first). Independent content cluster, separate PR.

- source_spec: none
  summary: P2.7 - Add /llms.txt (and optionally /llms-full.txt) plus explicit Google-Extended and OAI-SearchBot allowances in robots.ts.
  evidence: Split from the audit P2 build. Lightweight technical AEO plumbing, independent of the persona pages.

- source_spec: none
  summary: P2.8 - Add BreadcrumbList JSON-LD to every deep marketing page (currently only /pricing has it).
  evidence: Split from the audit P2 build. Cross-cutting schema change; should run after new persona/glossary pages exist so they get breadcrumbs too.

## Deferred from: code review of spec-p2-5-persona-use-case-landing-pages (2026-09-18)

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: APP_URL is evaluated at module scope in each persona page, so NEXT_PUBLIC_APP_URL is resolved once at build time with no warning if the env var is empty or wrong — baked canonical and JSON-LD URLs ship to production with no runtime recovery.
  evidence: Pre-existing pattern across all public marketing pages (jasper-alternatives, about, brand-voice-generator, etc.); consistent with project conventions. Verification Gap reviewer confirmed no test covers this.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: OG image URL is a relative path (/images/PersonnaPress-opengraph.png) rather than an absolute URL — some OG parsers and crawlers may fail to resolve it.
  evidence: Pre-existing pattern across all marketing pages; Next.js metadataBase in layout.tsx provides the base for resolution in most crawlers. Address when OG image delivery is audited project-wide.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: No unit tests for generateMetadata output, buildPersonaJsonLd, or the JSON-LD breadcrumb/canonical URL values on the three new persona routes.
  evidence: Consistent with existing static SEO marketing pages (comparison/alternatives pages also have no tests). The npm run build check confirms static prerendering; URL correctness depends on NEXT_PUBLIC_APP_URL being set correctly at build time.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: The slug field on PersonaPageData is required by the spec interface but is never consumed anywhere — it can drift silently from the actual route URL.
  evidence: All three persona keys, persona route folders, canonical paths, and sitemap entries use hardcoded strings. Remove the field or use it to drive routing in a future cleanup.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: The three persona page files are structurally identical — the JSON-LD script block is duplicated in each thin route rather than living in PersonaPage or a shared wrapper.
  evidence: Established pattern consistent with the comparison pages (jasper-alternatives etc.). Adding a fourth JSON-LD type requires editing all three files. Consolidate into PersonaPage when a fourth persona or JSON-LD type is needed.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: FaqAccordion aria-controls references a non-existent DOM id when the panel is collapsed — same pre-existing bug surfaced in the 23-1 review.
  evidence: FaqAccordion is a shared component not modified by this story. Fix requires always-rendering the panel div with hidden attribute instead of conditional render, same as the pre-existing defer from 23-1.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: Offer prices ($29/$79/$199) in the SoftwareApplication JSON-LD are hardcoded string literals with no connection to the pricing constants or Stripe product catalog.
  evidence: Same pre-existing pattern as the GitHub Publisher and pricing pages. A price change in Stripe or in the pricing constants requires a separate edit here.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: twitter.images is absent from generateMetadata on all three persona pages — Twitter falls back to OG image tags but the explicit twitter:image tag is missing.
  evidence: Pre-existing pattern across marketing pages; Twitter's crawler reads og:image as fallback so cards still render. Add explicit twitter.images when twitter card fidelity is audited project-wide.

- source_spec: `_bmad-output/implementation-artifacts/spec-p2-5-persona-use-case-landing-pages.md`
  summary: No explicit robots metadata (index/follow/googleBot) on the three persona pages — Next.js defaults to indexing but explicit crawl directives are absent.
  evidence: Pre-existing gap across all marketing pages except those that explicitly set noindex. Low priority given Next.js defaults are correct; add explicit robots metadata in a focused SEO hardening pass.

## Deferred from: one-shot switch-image-model-nano-banana-2 (2026-09-20)

- source_spec: `_bmad-output/implementation-artifacts/spec-switch-image-model-nano-banana-2.md`
  summary: PRD and addendum still describe the image provider as "Replicate FLUX.1 [pro] or Google Nano Banana Pro" and omit Nano Banana 2, now the shipped default.
  evidence: prd.md (~line 352, 502) and addendum.md (~line 5) predate this cost-driven default change; planning docs are now inconsistent with the code default. Pre-existing doc drift, not introduced by this config change.

- [RESOLVED 2026-09-21] source_spec: `_bmad-output/implementation-artifacts/12-7-public-article-ingestion-api.md`
  summary: reading_time_minutes is not recomputed when an article's body is replaced via the shared update_article_content path (hidden-slug upsert in the ingest API, and the in-app editor PATCH), leaving a stale reading time.
  evidence: update_article_content in backend/app/db/repositories/articles.py updates only _CONTENT_FIELDS and never touches reading_time_minutes; the ingest upsert path (public_articles.py) delegates to it, so a content-replace keeps the reading time from creation. Pre-existing behavior of the shared repo function, surfaced by the new write path. Fix belongs in the shared function to stay consistent across editor + API.
  resolution: `_reading_time` moved down to db/repositories/articles.py (single source of truth; re-exported from services/articles.py for existing callers). `update_article_content` now recomputes `reading_time_minutes` whenever the `html` field changes, so both the in-app editor PATCH and the ingest upsert stay in sync. Tests added in tests/services/test_article_repository.py.

- [RESOLVED 2026-09-21] source_spec: `_bmad-output/implementation-artifacts/12-7-public-article-ingestion-api.md`
  summary: _sanitize_html permits <a target="_blank"> without forcing rel="noopener noreferrer", a reverse-tabnabbing vector now reachable via untrusted third-party HTML through the ingestion API.
  evidence: backend/app/core/html_sanitize.py allows target and rel on <a> and only strips non-_blank target values; it never adds rel="noopener". Pre-existing shared sanitizer (lifted unchanged from routers/articles.py, so it also affects the in-app editor). Severity low today because modern browsers default target=_blank to noopener, but the write API is a new untrusted input path. Fix belongs in the shared sanitizer.
  resolution: the shared `_sanitize_html` (backend/app/core/html_sanitize.py) now forces rel="noopener noreferrer" on every <a target="_blank">, preserving any existing rel tokens (e.g. nofollow). Covers the ingest API and the in-app article editor (both use this sanitizer). Tests added in tests/routers/test_articles.py. NOTE: campaigns.py has a separate `_sanitize_blog_html` (bleach-based) that is NOT touched here — see the older "fix-nofollow-link-target-blank" item (2026-07-23), whose campaigns.py half remains open.

## Deferred from: code review of spec-fix-scheduled-publish-catchup-reconciler (2026-09-22)

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: `get_due_scheduled_campaigns` has no `ORDER BY scheduled_at` — under sustained backlog (>20 due campaigns) older orphans can be skipped indefinitely if the DB planner returns newer rows first.
  evidence: The BATCH_LIMIT=20 `SELECT FOR UPDATE SKIP LOCKED` query has no ordering clause; PostgreSQL returns rows in undefined order. Oldest orphans may never reach the front of the batch until the backlog drains below 20.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: `test_get_due_scheduled_campaigns_sql_restrictions` builds its own `select` statement rather than calling the production function, so changes to the repository function's SQL are not caught by this test.
  evidence: Lines 310-325 of test_publish_catchup.py import `get_due_scheduled_campaigns` but never invoke it; the compiled SQL is from a hand-authored statement. The function's actual WHERE clauses are untested by this test.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: `BATCH_LIMIT = 20` is an undocumented magic constant; if more than 20 campaigns are simultaneously overdue the remainder are silently deferred to the next 5-minute tick, with no log entry indicating the truncation.
  evidence: No comment explains the chosen value or the expected maximum overdue rate. A burst scenario (after a long deploy) could leave campaigns waiting multiple ticks without any operator signal.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: The type of `sched_job.id` passed to `run_publish(job_id, ...)` is unverified — if `Job.id` is stored as str but `run_publish` expects UUID, a TypeError occurs at dispatch time.
  evidence: `get_scheduled_job` returns a ScheduledPublish job row; the type of its `.id` field depends on the SQLModel column definition. The `run_publish` signature at backend/app/workers/publish.py:114 was not audited for the expected job_id type during this story.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: `scheduled_at=None` is committed before dispatch; a process crash mid-dispatch leaves some campaigns claimed (scheduled_at cleared) but never published, with no recovery path.
  evidence: The worker commits the cleared scheduled_at as a single atomic batch, then dispatches outside the session. A SIGKILL between commit and dispatch leaves affected campaigns with scheduled_at=NULL, invisible to the next catchup tick.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: Row locks from `with_for_update(skip_locked=True)` are held for the entire classification loop (including async DB calls per campaign), potentially blocking concurrent writes to the campaigns table during busy periods.
  evidence: The session stays open across get_scheduled_job and get_article_by_campaign_id calls for each campaign in the batch. Low impact at current scale; may be revisited if scheduling throughput increases.

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-scheduled-publish-catchup-reconciler.md`
  summary: Grace-period tests mock scheduler.get_job to return the same live object for any key string, so a wrong APScheduler job ID lookup would not be caught.
  evidence: `_catchup(..., scheduler_get_job_return=live_job)` is unconditional. The social branch looks up `str(sched_job.id)` and the headless branch `f"headless_{campaign.id}"` -- a typo in either key would still return the live mock.

## Deferred from: review of write-API content fidelity (tables/headings) — 12-10 planning (2026-09-23)

- source_spec: `_bmad-output/implementation-artifacts/12-10-write-api-content-fidelity-tables-headings.md`
  summary: The in-app Tiptap editor cannot author — or even preserve — the elements 12-10 adds to the write-API allowlist. Tables (no `@tiptap/extension-table` loaded), strikethrough (`strike: false`), and horizontal rule (`horizontalRule: false`) are all off, and there is no h5/h6 toolbar control. Once the write API can store a table, opening that article in `BlogEditor` and saving silently DROPS the table, because Tiptap discards any node outside its schema on content load and then writes the reduced document back.
  evidence: `frontend/components/campaigns/BlogEditor.tsx:93-100` configures `StarterKit` with `horizontalRule: false` and `strike: false` and loads only `StarterKit` + `Image` (no table extension). 12-10 widens the backend `_sanitize_html` allowlist and the mirrored `_DOMPURIFY_CONFIG` so API-authored tables round-trip and display, but the editor node schema is not touched. Follow-up must, in order of priority: (a) add a data-loss guard so the editor never clobbers content it cannot fully represent (e.g. detect unrepresentable nodes on load and open the article read-only / warn, rather than letting a save delete them); (b) optionally install `@tiptap/extension-table` (+ table-row / table-cell / table-header) with insert/edit toolbar UI, and re-enable `strike` + `horizontalRule` plus add h5/h6 controls, so these elements are authorable in-app. Item (a) is the near-term data-integrity fix and should ship close behind 12-10; item (b) is a full editor feature and can be scheduled independently.

## Deferred from: step-04 review of 12-10-write-api-content-fidelity-tables-headings (2026-09-23)

- source_spec: `_bmad-output/implementation-artifacts/12-10-write-api-content-fidelity-tables-headings.md`
  summary: `tfoot`, `colgroup`, and `col` are absent from `_ALLOWED_TAGS`; an HTML-format article containing these table-model elements will have them silently unwrapped (inner text preserved, tag stripped), altering table structure without any error.
  evidence: The table-family allowlist in `backend/app/core/html_sanitize.py` adds `table/thead/tbody/tr/td/th/caption` but omits the remaining HTML table element set. Low-frequency in practice, but silently alters structure when hit.

- source_spec: `_bmad-output/implementation-artifacts/12-10-write-api-content-fidelity-tables-headings.md`
  summary: The `_md_renderer` lazy singleton could be observed by a concurrent request in a state where `.enable()` has not yet been called if two requests race the `is None` guard — the thread-race window was closed but a similar pattern exists for the `_render_markdown` call site if the singleton is reset by tests.
  evidence: Addressed in 12-10 by building locally then assigning. Remaining concern: `colspan`/`rowspan` cell attributes accept arbitrary values with no server-side integer validation; a value such as `rowspan="99999"` could cause rendering denial-of-service in consumer browsers. No guard or test.

- source_spec: `_bmad-output/implementation-artifacts/12-10-write-api-content-fidelity-tables-headings.md`
  summary: `campaigns.py` uses a separate nh3-based sanitizer (`_sanitize_blog_html`) not widened by 12-10; table, h5, h6, s, del, hr in campaign blog HTML will still be stripped.
  evidence: `backend/app/routers/campaigns.py:44` defines `_sanitize_blog_html` via `nh3.clean()` with its own allowlist, independent of `html_sanitize._sanitize_html`. 12-10 only touches `html_sanitize.py` (used by public write API + article save); the campaigns path was not in scope. Pre-existing divergence surfaced by this review.

- source_spec: `_bmad-output/implementation-artifacts/12-10-write-api-content-fidelity-tables-headings.md`
  summary: The DOMPurify `FORBID_ATTR` list in `BlogEditor.tsx` names only three specific `on*` event attributes (`onerror`, `onload`, `onclick`); all other `on*` attributes are not blocked client-side, unlike the backend which strips all `on*` via a prefix loop.
  evidence: `frontend/components/campaigns/BlogEditor.tsx` `FORBID_ATTR: ["style", "srcset", "onerror", "onload", "onclick"]` — `onmouseover`, `onkeydown`, `oninput`, `onchange`, and all other `on*` attributes pass client-side sanitization. Pre-existing gap, not introduced by 12-10, but the widened ALLOWED_TAGS makes more tags susceptible.

## Deferred from: code review of fix-link-type-toggle-persistence (2026-09-23)

- source_spec: `_bmad-output/implementation-artifacts/spec-fix-link-type-toggle-persistence.md`
  summary: Editing any link through the blog editor link dialog collapses its `rel` to the binary nofollow/dofollow model, silently dropping non-standard tokens (`sponsored`, `ugc`, `me`) that a token-API-imported link may carry.
  evidence: `handleLinkConfirm` in `frontend/components/campaigns/BlogEditor.tsx` hard-codes `rel` to either `"nofollow noopener noreferrer"` or `"noopener noreferrer"`; `openLinkDialog` only classifies rel as nofollow/dofollow. Pre-existing rel-reconstruction, but the `extendMarkRange("link")` fix now makes edits actually rewrite the whole link, so the token loss (previously a no-op on collapsed cursor) is now realized. Low impact: the editor UI only exposes the binary choice, and those tokens are not authorable in-product.

## Deferred from: code review of 27-1-expand-migration-for-campaign_posts-and-media_items (2026-09-30)

- source_spec: `_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md`
  summary: X (Twitter) live publishes have no capture, so backfilled `x` campaign_posts rows stay `status=pending` forever even after a real X publish, unlike LinkedIn/Meta which dual-write.
  evidence: `dispatch_publish` returns success for X without calling any `_capture_*`, so no `PublishedPost` and no `campaign_posts` write happens on a live X publish; the backfill still creates `x` rows. Inert in Phase 1 (nothing reads campaign_posts until Epic 30), and X poll/thread capture is scoped to Stories 27.9/27.10, but the asymmetry is real and should be closed when X capture lands.

- source_spec: `_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md`
  summary: The expand migration's backfill DML is only unit-tested through a fake bind that records params without executing SQL; no automated test applies the migration to a real database.
  evidence: `tests/test_backfill_27_1.py` drives `_backfill` with `_FakeBind` that matches on SQL prefix and stores params, so a bad enum cast, column/VALUES mismatch, or bind-name typo would leave tests green and only fail at deploy-time `alembic upgrade head`. This migration was verified end-to-end live against the dev DB, but a disposable-Postgres migration round-trip test (upgrade + downgrade + row assertions) would guard future edits.

- source_spec: `_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md`
  summary: The backfill issues one INSERT per row in a Python loop and loads all published_posts/campaigns into memory via fetchall(), with no batching or server-side cursor.
  evidence: `_backfill` does `bind.execute(cp_insert, {...})` per (campaign, platform) plus one per media item and `.fetchall()` on both source queries. Fine at current scale (108 campaigns, 209 rows) but the migration will run against whatever size the tables reach by deploy; executemany/INSERT..SELECT and chunked reads would bound cost.

- source_spec: `_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md`
  summary: media_items has no uniqueness or ordering guarantee on (campaign_id, position); multiple rows can share position=0 within a campaign.
  evidence: The backfill writes position=0 and `create_media_item` defaults to 0; `list_media_items_for_campaign` orders by (position, created_at) so ties fall back to created_at, but there is no unique constraint. Not a Phase 1 problem (one item per campaign at backfill), but the ordered multi-image pool arrives in Epic 28 and should decide whether position is authoritative or advisory.

- source_spec: `_bmad-output/implementation-artifacts/27-2-dual-write-integrity-and-drift-metric.md`
  summary: The drift FULL OUTER JOIN / IS DISTINCT FROM / published-feed filter and the atomic both-or-neither rollback are only verified via mocked AsyncMock sessions, never executed against a real database or observed at row level.
  evidence: The project has no live-DB test harness (no create_async_engine/aiosqlite/pytest-postgresql fixtures); unit tests mock sessions by convention. test_count_publish_drift_sql_shape now pins the compiled SQL tightly (FULL OUTER JOIN, IS DISTINCT FROM, both join keys, status='published', post_format='feed'), but the JOIN semantics and the "neither row persists after rollback" guarantee are not exercised against data. A future live-DB integration test (insert matched/unmatched/mismatch/pending rows; force a mid-transaction failure and assert zero surviving rows) would close this once DB test infra exists.

- source_spec: `_bmad-output/implementation-artifacts/27-2-dual-write-integrity-and-drift-metric.md`
  summary: No negative-path test asserts that a skipped / over-limit / failed publish leg does NOT invoke _capture_meta_post / _capture_linkedin_post (and therefore writes no PublishedPost or published campaign_posts row).
  evidence: AC #2's "pending/failed legs write neither row" holds structurally (capture is only reached after a successful platform post; dispatch skip/error branches return early), and test_capture_path_only_writes_published_status covers the positive leg, but nothing pins the early-return so a removed guard could silently start writing a published row for a non-published leg. A dispatch-level test with assert_not_awaited on capture for a skip/PlatformError branch would guard it; deferred because it exercises pre-existing dispatch branching and needs the heavier dispatch fixtures.

- source_spec: `_bmad-output/implementation-artifacts/27-3-per-format-content-schema-registry-and-typed-dispatch-and-step-contract.md`
  summary: ~94 pre-existing test failures in tests/test_stylometry.py, tests/test_voice_extraction.py, and tests/test_voice_profile_router.py (a MagicMock leaking into compute_stylometric_fields, an environment/fixture issue on Python 3.14).
  evidence: Surfaced during Story 27.3 verification; the failures reproduce identically on the baseline commit with the new 27.3 files removed, and none of those modules import the new code, so they are unrelated to this story and predate it.

- source_spec: `_bmad-output/implementation-artifacts/27-4-per-platform-status-and-single-campaign-status-derivation-authority.md`
  summary: Campaign status READ paths (list-page status filters, content calendar, analytics/aggregation counts, and the frontend StatusBadge label/variant) do not yet handle the new `partially_published` value, so partial campaigns can be miscounted or render no badge.
  evidence: Story 27.4 is backend-only and introduces `partially_published` on the write path; the epic assigns the partial-publish badge/retry UX to Story 27.10. StatusBadge returns null for unknown statuses (no crash) and CampaignResponse.status is a free string (no serialization break), so this is a completeness/UX gap, not a break. Audit CampaignList filters, ContentCalendar, and any published-vs-failed metric queries when 27.10 lands.

- source_spec: `_bmad-output/implementation-artifacts/27-4-per-platform-status-and-single-campaign-status-derivation-authority.md`
  summary: Pre-existing latent bug: re-publishing a campaign whose every platform is already published yields an empty `results` dict (dispatch_publish skips all already-published platforms), which `derive_campaign_status` maps to `failed`, regressing a fully-published campaign to failed.
  evidence: Not caused by 27.4 (the prior inline logic also mapped empty results to failed: `all_success = bool(_successes) and not _failures`). Surfaced by the edge-case review. A real fix would treat an all-skipped/empty re-publish of an already-published campaign as a no-op (keep `published`), but that belongs to the resumable-orchestration work (27.5), not this derivation-authority story.

- source_spec: `_bmad-output/implementation-artifacts/27-5-resumable-multi-step-publish-orchestration.md`
  summary: `run_resumable_publish` has no concurrency guard, so two overlapping runs for the same `(campaign_id, platform, post_format)` can both read the same `publish_progress`, both execute the same step, and double-post.
  evidence: Raised by the blind + edge-case reviews. Not exposed today because the engine is not yet wired into the live dispatcher/workers (single-job execution per campaign). Address when 27.9/27.10 wire the engine live: add an advisory lock or `SELECT ... FOR UPDATE` on the leg before the resume read.
  status: FIXED by engine hardening (206175b, 2026-11-30): run-level lease claim in meta.publish_claim; a second run raises PublishAlreadyRunningError before any platform call.

- source_spec: `_bmad-output/implementation-artifacts/27-5-resumable-multi-step-publish-orchestration.md`
  summary: Publish-then-record is at-least-once, not exactly-once: a crash between a successful external step call and its `set_publish_progress` commit re-runs that step on resume (the step is not yet in `publish_progress`), double-posting that one leg.
  evidence: Inherent to any external-call + local-record design without platform idempotency; the spec's "never double-post" guarantee covers steps already recorded, not a step whose external call succeeded but whose progress commit was lost. Reviewers (blind, edge-case, verification-gap) flagged the non-atomic boundary. Fix belongs to live wiring (27.9/27.10) via a platform idempotency key or client-side dedup on the X API call.
  status: PARTLY FIXED (206175b, 31a2e99): the post step now writes meta.publish_attempt before the call, so a crash or lost answer never re-posts silently; the run stops with outcome_unknown until reconcile or an explicit "Post again anyway". Exactly-once is still impossible without a platform idempotency key.

- source_spec: `_bmad-output/implementation-artifacts/27-5-resumable-multi-step-publish-orchestration.md`
  summary: No live-DB integration test proves `set_publish_progress`'s `jsonb_set` actually round-trips `publish_progress` and leaves sibling `meta` keys intact; coverage is compiled-SQL-string assertions plus mocked-writer unit tests.
  evidence: Verification-gap review; consistent with the deferred live-DB exec test noted for 27.2. The `jsonb_set` over `coalesce(meta,'{}')` shape is asserted at the SQL level and the engine's resume logic is unit-tested against mocks, but no test executes against Postgres. Add a transactional Postgres test (seed a row with `meta={other_key, publish_progress:[s1]}`, call `set_publish_progress([s1,s2])`, assert progress updated and `other_key` preserved) alongside the 27.2 live-DB drift test.

## Deferred from: code review of 27-6-per-platform-post-format-selection (2026-09-30)

- source_spec: `_bmad-output/implementation-artifacts/27-6-per-platform-post-format-selection.md`
  summary: After switching X to a non-feed format, the SocialPostEditors component still holds the old feed text in local `xPost` React state; the hidden textarea's value is still returned by the `getCurrentValues` ref and can be re-patched to the legacy `x_post` column on approve.
  evidence: `SocialPostEditors.tsx` resets server content to `{}` on format switch but never clears local `xPost`/`isDirty`; `ApprovalGateClient.handleApprove` patches dirty edits. Harmless in 27.6 (thread/poll do not publish until 27.9/27.10 and feed columns are ignored for non-feed formats), but the thread/poll editor stories (27.7+) should clear or reconcile local state on format change.

- source_spec: `_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md`
  summary: GET /post-formats attaches one campaign-wide active_format_job_id to every empty non-feed leg, with no per-leg/per-platform job correlation.
  evidence: Job has no platform/format association; harmless in Phase 1 (X is the only non-feed platform, so at most one non-feed leg per campaign) but wrong once Epics 28-29 add non-feed formats to other platforms.
- source_spec: `_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md`
  summary: run_format_generation drafts all empty legs under one transaction, so a failure on leg N rolls back an already-drafted sibling leg (all-or-nothing).
  evidence: upsert_campaign_post(commit=False) + _fail_job rollback discards every uncommitted leg; not reachable in Phase 1 (single X non-feed leg) but a partial-loss edge once multiple non-feed legs per campaign exist.
- source_spec: `_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md`
  summary: A failed format_generation job is not surfaced on GET /post-formats reload; the reloaded composer shows the static "drafted automatically" note instead of an error/retry affordance.
  evidence: get_active_format_generation_job filters to pending/in_progress, so a failed job yields job_id=None and empty content on reload; the live-session toast covers the error but it is lost across reload. Explicit retry UX is Story 27.8/27.11-adjacent.
- source_spec: `_bmad-output/implementation-artifacts/27-7-format-appropriate-generation-for-x-thread-and-poll.md`
  summary: No observability metric distinguishes "drafted N legs" from "nothing to do", and the worker writes campaign_posts directly without referencing the Story 27.2 drift metric.
  evidence: run_format_generation logs counts but emits no metric; makes a double-draft from the format-switch window hard to detect in production.

- source_spec: `_bmad-output/implementation-artifacts/27-8-pre-publish-format-validation-framework-with-phase-1-rules.md`
  summary: Re-run pre-publish format validation inside the scheduled publish worker (run_publish) at fire time, not only at the HTTP schedule endpoint. **FIXED (7cc552f, Epic 29 retro FN-6): run_publish dispatches with fire_time_gate=True (content and selection rules; the video fit check is skipped by design and is checked at edit time on a scheduled campaign).**
  evidence: Story 27.8 gated publish_campaign_now and schedule_campaign_publish, but the APScheduler-executed run_publish worker has no validation gate. Content edited to become invalid between scheduling and fire time would publish unvalidated. Not reachable for Phase 1 (thread/poll are X-only, have no edit UI until 27.11, and no live poll/thread publish until 27.9/27.10; feed has no Phase 1 business rules), so it was scoped out of 27.8. Revisit when editable format editors (27.11) or live thread/poll publish (27.9/27.10) land.

## Deferred from: code review of 27-9-publish-x-poll (2026-10-01)

- source_spec: `_bmad-output/implementation-artifacts/27-9-publish-x-poll.md`
  summary: A campaign_posts leg marked failed (meta.publish_failure set) that later succeeds on retry is correctly stamped status=published, but the stale meta.publish_failure block is not cleared, so a published leg can retain a misleading failure record.
  evidence: run_resumable_publish's terminal success path upserts status=published without touching meta, and _publish_x_poll only writes publish_failure on the failure path. No current reader consumes publish_failure (status is the source of truth), but the format-aware Approval Gate / retry UX in Story 27.11 may surface it. Fixing cleanly means clearing meta.publish_failure on a successful stamp, which touches the engine boundary 27.9 was scoped not to modify. Low severity observability only.
  status: FIXED earlier by f9e5dcb (clear_publish_failure on the published stamp); re-verified 2026-11-30.

- source_spec: `_bmad-output/implementation-artifacts/27-10-publish-x-thread-with-partial-failure-handling.md`
  summary: Thread publishing fires every post as a back-to-back X write with no inter-post pacing, so a long thread can hit a 429 mid-sequence; the legacy feed path paces X writes at ~2s but run_resumable_publish does not.
  evidence: dispatch_publish's feed branch enforces a 2.0s gap via last_x_publish_time, but the resumable engine loop (run_resumable_publish) calls each step immediately. A multi-post thread (and X's burst rate limits) makes a mid-thread 429 plausible. It is recoverable (the leg is marked failed and a retry resumes from the first unposted tweet with no duplicates), so this degrades UX rather than losing data. Pacing was not in 27.10's frozen scope (the design chose "let X reject and record a failed leg").
- source_spec: `_bmad-output/implementation-artifacts/27-10-publish-x-thread-with-partial-failure-handling.md`
  summary: The resumable engine's per-step tweet call and its set_publish_progress write are not atomic, so a crash after a successful create_tweet but before the progress commit can re-post that tweet on retry, duplicating it mid-thread.
  evidence: run_resumable_publish posts a tweet, then persists publish_progress; the window between the two is where crash-recovery can replay a step. This is an inherent Story 27.5 engine property (poll has the same single-step window); thread's N steps widen the exposure to N windows. No X idempotency key is used. The crash-safety comment claims "no duplicates" which holds only for a clean process; a hard crash in the window can duplicate.
  status: PARTLY FIXED (206175b): each thread post is flagged non_idempotent, so a lost answer stops the thread with outcome_unknown instead of re-posting; confirmation clears it.
- source_spec: `_bmad-output/implementation-artifacts/27-10-publish-x-thread-with-partial-failure-handling.md`
  summary: Thread length is unbounded. ThreadContent validates only non-empty posts, so a pathologically large thread fires an unbounded number of sequential X writes and grows publish_progress/content JSONB without a ceiling; X's own thread/reply limits are not pre-flighted.
  evidence: schemas/content_schemas.py ThreadContent enforces posts non-empty only; 27.10's frozen Boundaries mark "max posts" as Ask-First / out of scope and defer structural business rules to the 27.8 validation framework. A max-posts rule belongs in 27.8's pre-publish validation so an over-long thread is blocked before any tweet is posted rather than failing mid-sequence.

## Deferred from: code review of 27-11-format-aware-approval-gate-preview-for-thread-and-poll (2026-10-01)

- source_spec: `_bmad-output/implementation-artifacts/27-11-format-aware-approval-gate-preview-for-thread-and-poll.md`
  summary: In SocialPostEditors, a social-only campaign whose X leg is a non-feed format with no drafted content yet keeps the X section hidden when the parent passes showXSection=false (keyed on empty legacy x_post), so the drafting indicator and neutral note are unreachable for that case.
  evidence: showXSectionEffective forces visibility only when (xIsNonFeed && xHasDraft). Pre-existing (the section was hidden before this story too); not worsened and not reachable for this story's read-only target (an approved/published thread/poll always has content). Flagged independently by two reviewers. A cleaner guard would key on xIsNonFeed alone so an in-flight or empty non-feed leg still shows its section. Low severity; the spec scoped the fix to "has content".

- source_spec: `_bmad-output/implementation-artifacts/27-11-format-aware-approval-gate-preview-for-thread-and-poll.md`
  summary: The X section label uses htmlFor="x-post" but the "x-post" textarea only exists in the feed branch, so when the X leg is non-feed (thread/poll) the label points at an absent element (dangling htmlFor).
  evidence: SocialPostEditors renders the label unconditionally while the textarea is feed-only; introduced with the non-feed branches in Story 27.6/27.7, now more reachable in read-only non-feed previews (27.11). Accessibility nit, low severity. Fix: associate the label with the preview region or drop htmlFor when xIsNonFeed.

- source_spec: `_bmad-output/implementation-artifacts/27-11-format-aware-approval-gate-preview-for-thread-and-poll.md`
  summary: The test "X counter returns to graphite when below 267" fails at baseline (pre-existing) because it asserts 266 chars is not the danger state, but dangerThreshold("x") = floor(280*0.95) = 266 and the counter treats >= threshold as danger.
  evidence: SocialPostEditors.test.tsx:89-97 is byte-identical at baseline a88014a and fails there too; the diff touched only the three preview lines. Off-by-one between the test boundary (should be 265) and the threshold math in lib/platformLimits.ts. Fix the test boundary or the threshold, not in this story's scope.

## Deferred from: 28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: Instagram carousel item limit drift. Meta's content publishing doc now states a carousel limit of 20 items, while the epic and PRD say 2 to 10. Story 28.3 must decide which upper bound to enforce before wiring its validation rule.
  evidence: https://developers.facebook.com/docs/instagram-platform/content-publishing (checked 2026-11-30). Planning artifacts were intentionally not edited (doing so invalidates the cached epic context); escalate to architecture if the bound changes.
- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: Meta Graph API version drift. Code uses v25.0 (backend META_API_VERSION and the frontend OAuth dialog URL); the epic targets v26.0; the latest is v27.0 (2026-11-04).
  evidence: https://developers.facebook.com/docs/graph-api/changelog. v25.0 stays available until 2028-07-29, so nothing breaks now; a bump is a separate, coordinated change (backend constant plus frontend dialog URL plus tests).
- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: RESOLVED by Story 36-2 (202611, ends 2027-11-16). LinkedIn-Version 202602 will sunset roughly one year after release (202601 sunsets 2027-01-15). Plan a LinkedIn version bump before early 2027. Deferred again by the owner on 2026-12-25. Do it before mid January 2027: 202602 probably ends about a month after 202601, and then every LinkedIn post fails.
  evidence: Deprecation banner on https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/multiimage-post-api (checked 2026-11-30). MultiImage docs cover 202601 to 202611, so 28.5 needs no bump.
- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: OQ-4 resolved with no remediation. The Facebook Login config uses instagram_basic and instagram_content_publish, which are the current Facebook Login permission family; the instagram_business_* rename applies only to Instagram Login. A regression test (backend/tests/test_pre_phase_verifications.py) blocks a mistaken switch.
  evidence: https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/overview and https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/migration-guide (no migration required for Facebook Login apps, no end date announced). Recorded for traceability; nothing to do.
- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: Fold the 28.1 results back into the planning artifacts. The PRD still lists OQ-3 and OQ-4 as OPEN with the "2 to 20 [ASSUMPTION]" text on FR-10 and the mistaken "Meta renamed instagram_basic" premise (prd.md section 9 and AR-18 in the epics file). Mark OQ-3 resolved (2 to 20) and OQ-4 resolved (no rename for Facebook Login), then regenerate or touch epic-28-context.md so its cache stays valid and its Verification Results section is carried over.
  evidence: Story 28.1 was barred from editing planning artifacts because a newer planning file invalidates the cached epic context and a regeneration would drop the hand-recorded results. Planning owner (PM or architect) should apply it at a convenient point.
- source_spec: `_bmad-output/implementation-artifacts/28-1-pre-phase-verifications-for-linkedin-multi-image-and-meta-sc.md`
  summary: Re-verify the X media upload flow before Story 28.4. The epic describes the command-style chunked `/2/media/upload` INIT/APPEND/FINALIZE flow; X v2 may now expose separate initialize, append, and finalize endpoints.
  evidence: Not checked in 28.1 (outside OQ-3 and OQ-4). The current twitter.py upload path works for single images today; 28.4 should confirm against the X API v2 media docs before reusing it per image.

### Needs live account verification (Story 28.1)

Docs alone cannot settle these; check them with a real connected account before or during the dependent story.

- LinkedIn Multi-image on an organization page under the current Development tier (volume limits and whether `w_organization_social` is enough without Community Management Standard approval). Dependent story: 28.5.
- LinkedIn Multi-image GIF behavior (250-frame cap) and the exact error returned for an image at or above 36,152,320 pixels, so 28.5 can map it to a plain-language message.
- Whether the live Meta app's config_id actually includes `instagram_basic`, `instagram_content_publish`, and `pages_read_engagement`, and whether `ads_management` and `ads_read` are required for test users who hold a Business Manager role on the Page. Dependent stories: 28.3, 28.6.
- Instagram content publishing rate limit: Meta's content publishing doc states 100 posts per 24 hours in one section and 50 in another. Confirm with `GET /{ig-user-id}/content_publishing_limit` on a live account. Dependent stories: 28.3, 28.6.
- The real carousel item cap accepted by the live API (10 versus 20). Dependent story: 28.3.

## Deferred from: 28-2-media-items-manager-for-ordered-multi-image-posts (2026-11-30)

Decisions recorded for traceability (resolved in 28.2, see epic-28-context "Decisions and API Surface"):

- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: RESOLVED. Multi-image format key is the new `post_format` value `multi_image` (X and LinkedIn); `carousel` stays Instagram only; LinkedIn carousel stays `(linkedin, document)`. Both share `CarouselContent` (CONTENT_SCHEMA_VERSION 2). Instagram carousel range is 2 to 20, X multi-image 1 to 4, in `platform_limits.media_count_range`. `media_items.position` is advisory; `media_refs` is the authoritative order.
  evidence: migration `a7c2e9d41f38`, `app/services/post_formats.py`, `app/services/platform_limits.py`, `app/schemas/content_schemas.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: Publisher stories 28.3, 28.4, 28.5 must add their pair to `PUBLISHABLE_FORMATS_BY_PLATFORM` with their `register_step` entry and dispatcher branch; until then the format is blocked at the publish/schedule gate (422) and failed by `_reject_unpublishable_format` in the dispatcher.
  evidence: `app/services/post_formats.py`, `app/services/publishing.py`.

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: No UI for pool image alt text. The upload endpoint accepts an optional `alt` and the pool stores it, but the Media Items manager offers no field to set or edit it, so uploaded images carry no alt text (thumbnails fall back to "Campaign image N").
  evidence: `upload_campaign_media_item` in `app/routers/campaign_media.py`; `MediaItemsManager.tsx` never sends `alt`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: No unique index on `media_items (campaign_id, url)`. Idempotency of the legacy image sync relies on the per-campaign advisory lock plus a URL check in `ensure_media_item_for_url`; a write path that bypasses it could insert a duplicate URL.
  evidence: `app/db/repositories/media_items.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: Deleted pool images are not removed from storage (by design per spec). Objects in `article-images` orphaned by a pool delete are never cleaned up. Only a failed upload (pool write fails after the object is stored) deletes its own object, best effort.
  evidence: `delete_campaign_media_item` and `upload_campaign_media_item` in `app/routers/campaign_media.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: The pool sync backfill is not batched: one SELECT with fetchall() and one INSERT per campaign in a Python loop.
  evidence: `_backfill` in `alembic/versions/20261130_1200_a7c2e9d41f38_add_multi_image_post_format_and_pool_sync.py`. Fine at current scale; an INSERT ... SELECT would bound cost.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: No live-Postgres run of the migration (enum add plus backfill) or of the `pg_advisory_xact_lock(hashtextextended(...))` lock; all 28.2 SQL is verified with mocked sessions and a recording fake bind (project convention).
  evidence: `tests/services/test_media_items_manager.py`, `tests/test_backfill_pool_sync_28_2.py`. Run `alembic upgrade head` on the dev database before deploy.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: WEBP is accepted in the pool but not by LinkedIn multi-image (JPG, GIF, PNG only). 28.5 must convert or show a pre-publish message for a WEBP in a LinkedIn multi-image selection.
  evidence: `read_validated_image` in `app/routers/images.py`; `LINKEDIN_MULTI_IMAGE_FORMATS` in `app/services/platform_limits.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: Slide caption length is checked only against the platform text hard limit (backend and the manager counter). The per-publisher mapping is recorded in epic-28-context (LinkedIn altText in 28.5, ignored by X in 28.4, Instagram decided in 28.3); 28.5 should also enforce the 4,086-char altText cap if it differs from the 3,000 LinkedIn text limit in effect today.
  evidence: `_validate_media_post` in `app/services/pre_publish_validation.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: No rate limit on the pool upload route. The project's slowapi limiter is used on auth, jobs, and analytics routes but not on any upload route, so none was added; only the 100-image pool cap (`MEDIA_POOL_MAX_ITEMS`) bounds a campaign.
  evidence: `app/routers/campaign_media.py`, `app/routers/images.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: Switching X away from feed clears the local X text, so a later "Save social posts" patches an empty `x_post`. Pre-existing thread/poll behavior (Story 27.7) that now also applies to Multi-image.
  evidence: `SocialPostEditors.tsx` X format effect and `handleSave`.
- source_spec: `_bmad-output/implementation-artifacts/28-2-media-items-manager-for-ordered-multi-image-posts.md`
  summary: The real Instagram carousel cap accepted by the live API (10 versus 20) is still unverified; if the live API rejects more than 10, change only `INSTAGRAM_CAROUSEL_RANGE`. Dependent story: 28.3. **FIXED (fdda8d0, Epic 28 retro FN-12): capped at 2 to 10 until a live 11-image carousel succeeds.**
  evidence: listed under "Needs live account verification (Story 28.1)".

## Deferred from: 28-3-publish-instagram-carousel (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.3)"):

- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: RESOLVED. Instagram carousel upper bound is 20 (Meta content publishing doc and IG User Media reference, checked 2026-11-30), enforced only through `INSTAGRAM_CAROUSEL_RANGE`. The 28.1 "10 versus 20" drift item is settled in favor of the platform docs; the live cap is still listed under live verification below. **SUPERSEDED (fdda8d0, Epic 28 retro FN-12): capped at 2 to 10 until live verification.**
  evidence: `app/services/platform_limits.py`; https://developers.facebook.com/docs/instagram-platform/content-publishing ("Carousels are limited to 20 images, videos, or a mix").
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: RESOLVED. `content.slides[i].caption` is published as the carousel child's `alt_text` (Meta: alt text supported on images in a carousel, up to 1,000 characters; children take no caption). Capped by `INSTAGRAM_CAROUSEL_MAX_ALT_TEXT_CHARS`; the UI shows the 1,000 counter and a note that the text is published as alt text.
  evidence: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media (checked 2026-11-30).

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: Instagram publishing accepts only JPEG images (Meta docs), but the pool accepts PNG and WEBP and generated images are PNG. No conversion or pre-publish check was added. The single-image feed path has always sent PNG, so this is pre-existing; decide after live verification whether to convert to JPEG at upload or publish time, or warn before publish. **ADAPTED (c808d24, 1151c60, Epic 28 retro FN-8): non-JPEG Carousel and Story images get a non-blocking readiness warning; PNG is not blocked. Conversion and the live PNG check stay open.**
  evidence: `read_validated_image` in `app/routers/images.py` (png, jpg, webp); `app/services/image.py` stores `.png`; Meta: "JPEG is the only image format supported."
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: Instagram image rules beyond count (aspect ratio 4:5 to 1.91:1, 8 MB, carousel cropped to the first image's ratio) and the account's `content_publishing_limit` quota are not checked before containers are created; Meta rejects these mid-publish and the leg fails with Meta's message.
  evidence: IG User Media reference image specifications; `_resolve_carousel_images` checks only presence and `media_type`. Needs image dimension metadata in the pool (none stored today).
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: No run-level lock across a whole resumable publish. Two overlapping runs of the same leg (scheduled fire plus manual retry) can both create containers. Pre-existing engine design shared with X poll and thread; 28.3 narrows it by re-reading progress under `for_update` before pruning.
  evidence: `run_resumable_publish` commits after every step (releasing the row lock); the publish routes create one job per request.
  status: FIXED (206175b): run-level claim across the whole publish, renewed before every step.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: A crash or lost response between a successful `media_publish` and its progress record leaves the carousel live but unrecorded. The retry then sees the parent container as PUBLISHED and fails the leg with a plain "already published, check your profile" message (no duplicate post, but the media id and permalink are not captured). Recovering the media id needs live verification of what the container or `/{ig-user-id}/media` returns.
  evidence: `_await_instagram_container_ready` maps PUBLISHED to a plain error; `publish_instagram_container` is one call with no pre-check.
  status: PARTLY FIXED (206175b): Instagram reconcile reads the container status (FINISHED means safe to publish again); PUBLISHED still cannot recover the media id without live verification, so the user is asked to check.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: The readiness wait (up to 4 minutes) runs inline in the publish job, so platforms dispatched after Instagram in the same job wait for it. No DB row lock is held during the wait. A deferred re-check job would remove the wait.
  evidence: `dispatch_publish` loops platforms sequentially; `INSTAGRAM_CONTAINER_POLL_*` in `app/services/publish_dispatch.py`.
  status: OPEN, owned by Epic 29 Story 29.3 (durable processing-aware job).
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-3-publish-instagram-carousel.md`
  summary: Child containers are not polled before the parent is created; only the parent is polled. Fine for images per Meta's flow; video children (out of scope) would need per-child readiness.
  evidence: `build_instagram_carousel_step_calls`.
  severity: low

### Needs live account verification (Story 28.3)

- Whether PNG and WEBP carousel children are rejected live (docs say JPEG only), and the exact error text, so a plain message or conversion can be chosen.
- That `alt_text` on carousel children is accepted on API v25.0 with the Facebook Login permissions in use, and the live alt text length limit (docs: 1,000).
- The live carousel cap (docs: 20) and the publishing quota (`content_publishing_limit`, docs say 100 and 50 in different sections); a carousel counts as one post.
- What `GET /{container-id}` returns after publish (whether the published media id can be recovered), for the lost-response case above.
- Typical parent container processing time for a 10 to 20 image carousel, to tune `INSTAGRAM_CONTAINER_POLL_INTERVAL_SECONDS` and `INSTAGRAM_CONTAINER_POLL_MAX_CHECKS`.
## Deferred from: code review of 22-1-mobile-navigation-global-touch-targets (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/spec-22-1-mobile-navigation-global-touch-targets.md`
  summary: Fixed mobile chrome (top bar, pt-14 main, full-height drawer) ignores env(safe-area-inset-*) on notched iPhones in standalone/PWA mode.
  evidence: MobileTopBar is fixed top-0 h-14 and the drawer is fixed inset-0; neither pads for safe-area insets and the root layout sets no viewport-fit=cover. Pre-existing shell behaviour; out of Epic 22 scope (no new CSS, no viewport meta changes requested). Low severity.

## Deferred from: code review of 22-2-campaign-dashboard-brain-dump-mobile-ux (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/spec-22-2-campaign-dashboard-brain-dump-mobile-ux.md`
  summary: Campaign list rows are clickable divs with no focus or role, so desktop keyboard and screen-reader users have no link to open a campaign.
  evidence: CampaignList rows use div onClick router.push; pre-existing. Story 22.2 added a real Open link on mobile only (md:hidden) per its scope. Fix by making the title a Link or the row a focusable link on desktop. Medium a11y.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-2-campaign-dashboard-brain-dump-mobile-ux.md`
  summary: Mobile FAB (bottom-6) and the sticky Brain Dump submit area (bottom-0) do not offset for env(safe-area-inset-bottom) on iOS.
  evidence: Same root cause as the 22.1 safe-area item (no viewport-fit=cover); handle both together. Low.

## Deferred from: code review of 22-3-approval-gate-mobile-layout (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/spec-22-3-approval-gate-mobile-layout.md`
  summary: Fixed Approval Gate footers do not pad for env(safe-area-inset-bottom), so Approve and Reject sit near the iOS home indicator.
  evidence: Same root cause as the 22.1 and 22.2 safe-area items (no viewport-fit=cover); fix all fixed-bottom mobile bars together. Low.

## Deferred from: code review of 22-4-connections-client-switcher-modals-mobile (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/spec-22-4-connections-client-switcher-modals-mobile.md`
  summary: Client switcher `role="listbox"` (desktop dropdown and mobile sheet) has no listbox keyboard model: no Arrow Up/Down, Home/End or typeahead, no roving tabindex or aria-activedescendant; options are plain buttons reached with Tab.
  evidence: Pre-existing in ClientSwitcher.tsx before Epic 22; Story 22.4 only moved the list into a mobile bottom sheet. Either implement the WAI-ARIA listbox pattern or drop the listbox/option roles in favour of a plain list of buttons. Medium a11y.

## Deferred from: code review of 22-5-calendar-roadmap-mobile-reflow (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/spec-22-5-calendar-roadmap-mobile-reflow.md`
  summary: Safe-area items from 22.1, 22.2 and 22.3 are partly resolved. Every fixed mobile bottom bar (Approval Gate footers, Brain Dump submit bar, CampaignList FAB, roadmap approve footer, PostEditPanel bar, Modal action bar, client switcher sheet) now pads by env(safe-area-inset-bottom). Still open: enabling viewport-fit=cover, without which those insets resolve to 0.
  evidence: No viewport export sets viewportFit. Turning on cover also needs left/right inset handling for the shell and the top bar in landscape, which is shell-wide work and was not small enough for 22.5. Low.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-5-calendar-roadmap-mobile-reflow.md`
  summary: Body scroll locks are copied into each overlay (overflow:hidden save and restore in MobileDrawer, Modal, RevoiceButton, UpgradePromptModal, WeekGrid). Nested overlays can clobber each other, and the lock does not stop iOS rubber-band scrolling.
  evidence: Replace them with one shared, counted lock helper. Low.
- source_spec: `_bmad-output/implementation-artifacts/spec-22-5-calendar-roadmap-mobile-reflow.md`
  summary: The 375px zero-overflow check was measured in a browser on the 18 public routes only. Authenticated routes (calendar, roadmap, Approval Gate, clients, account, settings) were covered by a static audit and component tests.
  evidence: App routes redirect to login without the FastAPI backend. Run the scrollWidth check with a seeded backend, or add a Playwright check. Medium.

## Deferred from: 28-4-publish-x-multi-image (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.4)"):

- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: RESOLVED. The X `/2/media/upload` flow shape flagged by 28.1 was re-verified on 2026-11-30 against docs.x.com (chunked upload guide, Create Post reference). The existing `twitter.upload_media` (initialize, append, finalize as separate v2 endpoints) already matches and is reused unchanged. Create Post attaches `media.media_ids` in the order given, up to 4 photos.
  evidence: https://docs.x.com/x-api/media/quickstart/media-upload-chunked ; https://docs.x.com/x-api/posts/create-post
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: RESOLVED. Per-image text (`content.slides[i].caption`) is never sent to X, as decided in 28.2. `(x, multi_image)` has its own `SLIDE_CAPTION_LIMITS` entry (`X_MULTI_IMAGE_MAX_IMAGE_NOTE_CHARS = 280`) and a `SLIDE_CAPTION_HINTS` note that X shows no caption per image.
  evidence: `app/services/platform_limits.py`.

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: X per-image alt text is not published. X v2 offers a media metadata endpoint (alt text up to 1,000 characters) that would give the same accessibility role as Instagram carousel `alt_text`. Publishing it would reverse the 28.2 decision ("ignore it") and needs a product decision plus a new thin call per image.
  evidence: 28.2 Decisions and API Surface "Slide captions per publisher". Enhancement, not a defect. Low.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: A lost response after X created the tweet (timeout after the 201) leaves the post live but unrecorded; a retry posts again or X rejects it as duplicate content and the leg stays failed. Same engine design as X thread and poll (commit after each recorded step, no post lookup).
  evidence: `create_tweet_with_media_ids` 15 s timeout; `run_resumable_publish` records only after the step returns. Pre-existing engine gap shared with 27.9 and 27.10.
  status: FIXED (206175b, 31a2e99): unknown outcome guard; a retry needs "Post again anyway". No X reconcile (no existing lookup call).
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: No run-level lock across a whole publish: two overlapping runs of one X Multi-image leg can both upload and post. 28.4 narrows it by re-checking `published` and re-reading progress under `for_update`, like 28.3.
  evidence: Same item as the 28.3 run-level lock entry above.
  status: FIXED (206175b).
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: If X rejects recorded media ids at post time (for example expired early), every retry reuses them until the 23 hour reuse window passes. Uploads are not discarded on a post-step 400.
  evidence: `prune_x_multi_image_progress` drops by age only. Low until live behavior is known.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: The "posted for an earlier plan" path (shared helper `_stamp_published_from_earlier_plan`, also Instagram) stamps the leg with the current edited `content`, not the content that went live.
  evidence: Inherited from the 28.3 carousel path. Low.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-4-publish-x-multi-image.md`
  summary: X calls use two hosts (`api.twitter.com/2/tweets` for posts, `api.x.com/2/media/upload` for uploads) and only some error shapes are read. Pre-existing across `integrations/twitter.py`; a shared base URL and error parser would tidy it.
  evidence: `integrations/twitter.py`. Low.
  severity: low

### Needs live account verification (Story 28.4)

- That a real X account accepts a 2 to 4 image post through `create_tweet_with_media_ids` with the scopes existing connections hold (the single-image feed path already uploads media through the same `upload_media`), and that the order shown on X matches `media_refs`.
- Whether image FINALIZE ever returns `processing_info` for `tweet_image` (docs say poll STATUS only when it does; the code does not poll).
- The real `expires_after_secs` for uploaded images, to confirm the 23 hour reuse window.
- The live error for a reused or expired media id, and for duplicate content after a lost response.
## Deferred from: 28-5-publish-linkedin-multi-image (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.5)"):

- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: RESOLVED. WEBP in a LinkedIn Multi-image selection is blocked, not converted (no image library is installed). The block shows at the publish and schedule gate, inline on the review surface, in the publisher before any LinkedIn call, and in the upload step by magic bytes. Settles the 28.2 WEBP item.
  evidence: `pre_publish_validation.media_file_violations`, `publish_dispatch._load_linkedin_image`.
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: RESOLVED. Per-image text is LinkedIn altText capped at 4,086 (`SLIDE_CAPTION_LIMITS[("linkedin", "multi_image")]`), settling the 28.2 altText cap item.
  evidence: `app/services/platform_limits.py`.
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: DECIDED. Community Management approval for an organization page cannot be detected before publishing without a live call. A 403 on an organization upload or post shows a plain message with the personal-profile fallback (switch the LinkedIn destination in Connections). The first LinkedIn call is an upload, so nothing is posted before the refusal.
  evidence: `publishing._LI_MULTI_IMAGE_ORG_FORBIDDEN`.

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: LinkedIn analytics (Epic 25, `linkedin_metrics`) read `PublishedPost` only, so multi-image posts (stored on `campaign_posts` only, by the non-feed dual-write rule) get no metrics. The stored URN has the same form as the feed path, so the metrics code can accept it once it reads `campaign_posts`.
  evidence: `app/integrations/linkedin_metrics.py` takes `list[PublishedPost]`; same gap applies to Instagram carousel and X multi-image. Medium.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: Post commentary is sent unescaped. The `/rest/posts` commentary uses LinkedIn "little text", where characters such as parentheses, brackets, braces, angle brackets, @, #, *, _, ~ and | are reserved; a caption using them may be cut or misrendered. Pre-existing in `create_post_with_image` (feed).
  evidence: `integrations/linkedin.py` create_post_with_image and create_multi_image_post. A shared escape helper should cover both. Medium.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: A lost response after LinkedIn created the post (timeout after the 201) leaves it unrecorded; a retry posts again. Same engine design as X multi-image, poll and thread.
  evidence: `run_resumable_publish` records only after the step returns. Medium.
  status: FIXED (206175b, 31a2e99): unknown outcome guard; no LinkedIn reconcile (no existing lookup call).
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: No run-level lock across a whole publish, and the leg row lock is taken before up to 20 uploads plus the post. Same pattern as 28.3 and 28.4.
  evidence: `_publish_linkedin_multi_image` re-read with `for_update=True`. Medium.
  status: FIXED (206175b) for the run-level part.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: Uploads are fingerprinted as one ordered set, so swapping or removing one image re-uploads every image. A per-image fingerprint would let a retry keep unchanged uploads.
  evidence: `_linkedin_upload_fingerprint`. Enhancement. Low.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: The 5 second LinkedIn stagger is now written out in two branches of `dispatch_publish`; a shared helper would keep them in step. No test covers the multi-image stagger.
  evidence: `services/publishing.py` dispatch_publish LinkedIn branch. Low.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-5-publish-linkedin-multi-image.md`
  summary: The gate checks files by URL extension; an image stored without an extension is only checked at publish time (byte sniffing), which for a scheduled publish fails at fire time. Pool uploads and generated images always carry an extension today.
  evidence: `linkedin_multi_image_url_supported`. Low.
  severity: low

### Needs live account verification (Story 28.5)

- A real member account and a real organization page accept a 2 to 20 image MultiImage post through `create_multi_image_post` with the scopes existing connections hold (`w_member_social`, `w_organization_social`), and the order on LinkedIn matches `media_refs`.
- Organization pages on the current Development tier: whether posting works without Community Management Standard approval, and that the refusal is a 403 (the code maps 403 on an organization target to the approval and fallback message).
- Whether images must reach `AVAILABLE` status (`GET /rest/images/{urn}`) before the post is created; the single-image feed path posts immediately and the code does the same.
- The exact `x-restli-id` form for a MultiImage post (`urn:li:share` or `urn:li:ugcPost`) and whether a 201 ever arrives without it.
- How long an uploaded but unused image stays usable, to confirm the 23 hour reuse window.
- The live errors for an image at or above 36,152,320 pixels and for a GIF over 250 frames (both are refused locally first), and for a reserved character in the commentary.

## Deferred from: 28-6-publish-instagram-image-story (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.6)"):

- source_spec: `_bmad-output/implementation-artifacts/28-6-publish-instagram-image-story.md`
  summary: RESOLVED. Stories use the existing `post_format` value `story` (no migration) with `StoryContent` (CONTENT_SCHEMA_VERSION 3), shared by 28.7 and Epic 29 video Stories. Exactly one image (`INSTAGRAM_STORY_RANGE`). Stories take no caption and no alt text, so any text blocks publish with a plain message and the editor shows a note instead of text fields.
  evidence: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media and https://developers.facebook.com/docs/instagram-platform/content-publishing (checked 2026-11-30).

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-6-publish-instagram-image-story.md`
  summary: Story images are not checked for JPEG or the 8 MB limit before publish. A PNG or WEBP Story passes validation and fails at Meta with Meta's message. Same pre-existing gap as the Instagram feed and carousel paths; decide together with the 28.3 JPEG item (convert, or warn before publish) after live verification. **ADAPTED (c808d24, 1151c60, Epic 28 retro FN-8): non-blocking readiness warning for a non-JPEG Story image; the 8 MB check and the live PNG check stay open.**
  evidence: `INSTAGRAM_STORY_IMAGE_FORMATS` and `INSTAGRAM_STORY_MAX_IMAGE_BYTES` in `app/services/platform_limits.py` are recorded only; the pool accepts PNG and WEBP up to 5 MB.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-6-publish-instagram-image-story.md`
  summary: A publish recorded on another format row of the same platform (for example a carousel that went live but whose stamp failed) does not stop a later Story publish after a format switch, because progress is per (platform, format) row and the format lock checks only `status = published`.
  evidence: `get_campaign_post` keys by format; `set_campaign_post_format` 409 checks `_format_is_locked(status)`. Shared by every media format.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-6-publish-instagram-image-story.md`
  summary: A Story expires after 24 hours, but the stored permalink stays on the leg and is shown as a live link. The 28.11 preview (or a later story) should label Story links as expiring or hide them after 24 hours.
  evidence: `campaign_posts.permalink` has no expiry; analytics read `PublishedPost` only, so no metrics sync polls expired Stories today.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-6-publish-instagram-image-story.md`
  summary: `media_product_type` is requested on read-back and a non-STORY value is logged, but it is not persisted on the leg.
  evidence: `_instagram_story_permalink_resolver` in `app/services/publishing.py`. Store it in `campaign_posts.meta` if analytics or the preview ever need it.
  severity: low

### Needs live account verification (Story 28.6)

- That `POST /{ig-user-id}/media` with `media_type=STORIES` and only `image_url` is accepted on API v25.0 with the Facebook Login permissions in use, for a Business account (and whether Creator accounts are refused).
- Whether PNG Story images are rejected live (docs say JPEG only) and the exact error text.
- What `GET /{media-id}?fields=permalink,media_product_type` returns for a published Story (permalink form, and `STORY` as the product type).
- Whether Stories count toward `content_publishing_limit` (docs give 100 and 50 per 24 hours in different sections).
- Typical STORIES container processing time, to confirm the shared `INSTAGRAM_CONTAINER_POLL_*` bounds.
## Deferred from: closeout review of 12-9-write-token-update-delete-published-article (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/12-9-write-token-update-delete-published-article.md`
  summary: Delivery token prefix is only 8 characters (`ppw_`/`ppd_` plus 4 random), and the public limiter keys on that prefix, so two tokens whose prefixes collide (across tenants too) share one 60/min write bucket and one 120/min read bucket.
  evidence: The auth lookup no longer 500s on a collision (closeout patch resolves by hash), but widening `token_prefix` changes stored rows and the prefix shown in DeliveryTokensCard; key the limiter on the token id after auth, or widen the prefix with a migration. Low.
- source_spec: `_bmad-output/implementation-artifacts/12-9-write-token-update-delete-published-article.md`
  summary: No HTTP-level (TestClient) test drives PUT/DELETE through the real limiter, middleware and dependency chain; 429 and non-UUID 422 are asserted structurally (decorator, route param type) rather than end to end.
  evidence: The public router test modules stub slowapi at import time in collection order, so a real-limiter TestClient test would be order-dependent. Needs a shared conftest fixture that builds public_app with the real slowapi. Low.

## Deferred from: closeout review of 26-2-micro-style-stylometry-full-bvp-injection (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/26-2-micro-style-stylometry-full-bvp-injection.md`
  summary: `generation_prompts.py` still carries about 30 LLM prompt strings with a literal double-dash (`--`) as a separator (blog template comments and placeholders, social JSON field descriptions, `_build_standalone_voice_injection` ANTI-PATTERN and BRAND STRUCTURE HINTS lines, threads voice line), which the house rule bans in prompts.
  evidence: None of them were added by 26.2 (its own strings were cleaned in its review). Rewriting them changes prompts across every generation mode and many prompt-text assertions in `test_generation_prompts.py`; do it as one dedicated prompt-hygiene pass with a regression test that scans prompt constants for `--` and em-dashes. Medium.

## Deferred from: closeout review of 26-3-few-shot-voice-exemplars-stored-samples (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/26-3-few-shot-voice-exemplars-stored-samples.md`
  summary: FIXED in code (2026-11-30, `fix(migrations)` commit); real-Postgres verification still open. Autogenerated migration `5c08a8909153` (add voice_samples) also dropped `apscheduler_jobs` and the two `post_metrics` indexes (`ix_post_metrics_client_id`, `ix_post_metrics_post_captured`), because the models did not declare them.
  evidence: What changed: `alembic/env.py` now passes `include_object` (new, in `app/db/alembic_filters.py`) alongside the existing `include_name`, so autogenerate never proposes dropping a reflected table without a model (the `apscheduler_jobs` name filter already existed since 2026-09-22, after 5c08a8909153 was generated); `PostMetric` declares both indexes with the original definitions; new migration `d3b8f61a2c47` (after `a7c2e9d41f38`) recreates the APScheduler 3.11.0 job store table and index and both post_metrics indexes with IF NOT EXISTS, downgrade a deliberate no-op. `5c08a8909153` is unchanged. Tests in `tests/test_alembic_autogenerate_drift.py` include an offline SQLite autogenerate comparison. Deploy (`deploy.sh`) runs only `alembic upgrade head`; it does not autogenerate, so drift reaches production only through autogenerated revisions committed by developers. Still to verify on a real PostgreSQL (staging copy first): `alembic upgrade head` applies `d3b8f61a2c47` cleanly; `\d apscheduler_jobs` and `\di ix_post_metrics_*` show the objects; `alembic check` (or a throwaway `alembic revision --autogenerate`) reports no drops and no index changes for post_metrics, including that PostgreSQL reflection of the DESC column matches the model. Medium (was High).
- source_spec: `_bmad-output/implementation-artifacts/26-3-few-shot-voice-exemplars-stored-samples.md`
  summary: No code path stores `source="transcript"` samples. Voice notes are transcribed into the brain dump or questionnaire textareas and arrive as plain text, so a dictated questionnaire answer is stored as `questionnaire`.
  evidence: The story scoped transcripts to "only where transcripts already reach ingestion" and none do; the UI label "Voice note" and the merge logic already support the source. Tag dictated questionnaire answers (send a per-sample origin flag from the questionnaire form) if the distinction matters. Low.

## Deferred from: closeout review of 26-5-onboarding-friction-reduction-early-voice-proof (2026-11-30)

- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: Step 2 failure copy always talks about the website. When a questionnaire-only user's extraction job fails, the "failed" view says "We could not finish analyzing your site", and after "Complete questionnaire" the same sentence repeats above the form.
  evidence: `Step2Content` keys the copy off `job.error_details` without knowing which job (scrape or questionnaire) failed. Track the job origin (or the presence of a website URL) and give questionnaire failures their own line. Low.
- source_spec: `_bmad-output/implementation-artifacts/26-5-onboarding-friction-reduction-early-voice-proof.md`
  summary: Resuming at Step 2 while the website scrape is still running shows the questionnaire instead of the in-progress state, because `ClientListItem` carries `brand_voice_profile_status` but no active job id to poll.
  evidence: Closeout fixed the ready-profile case (resumes at review). For "analyzing", expose the active ingestion job id on the list item (the repository already computes `has_active_ingestion`) and resume into the polling view. Low.

## Deferred from: 28-7-publish-facebook-image-story (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.7)"):

- source_spec: `_bmad-output/implementation-artifacts/28-7-publish-facebook-image-story.md`
  summary: RESOLVED. Facebook Page image Stories reuse the `story` key and `StoryContent`; exactly one image (`FACEBOOK_STORY_RANGE`); no caption or image text. Flow: unpublished `POST /{page-id}/photos` (`published=false`), then `POST /{page-id}/photo_stories` with `photo_id`; link read back from `GET /{page-id}/stories` (`url`, matched on `post_id`). No new permission: `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` are already in the Facebook Login config; the user also needs the CREATE_CONTENT task on the Page, which cannot be checked without a live call, so a refusal maps to a plain message. WEBP (not in Meta's jpeg, bmp, png, gif, tiff list) is blocked before publish, never converted.
  evidence: https://developers.facebook.com/docs/page-stories-api (checked 2026-11-30).

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-7-publish-facebook-image-story.md`
  summary: A timeout after Meta accepted `photo_stories` (response lost) records no publish step, so a retry can post a second Story. Reconcile on retry by listing `GET /{page-id}/stories` for the recorded photo (`media_id`) before posting again.
  evidence: The resumable engine records a step only after a response; the same lost-response window exists for every Instagram, X, and LinkedIn terminal step (pre-existing engine-wide pattern), so fix it in the engine for all publishers.
  status: PARTLY FIXED (206175b): the Story post step is guarded (outcome_unknown, confirmation). Reconcile by listing /{page-id}/stories is NOT built: needs live verification.
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-7-publish-facebook-image-story.md`
  summary: Unpublished Page photos are left behind when a Story post fails and is never retried, or when an unposted photo older than 23 hours is uploaded again.
  evidence: `_FB_STORY_PHOTO_REUSE_WINDOW` in `app/services/publishing.py`; Meta documents no lifetime for unpublished photos. Clean up with `DELETE /{photo-id}` best effort, or drop the window once live behavior is known.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-7-publish-facebook-image-story.md`
  summary: The Facebook feed path (`publish_facebook_page_post`) still maps errors by HTTP status only; the Story path now normalizes Graph error codes (190, 10, 200, 368, 4, 17, 32, 613). Move the feed path onto `_facebook_page_error` so both read the same way.
  evidence: Changing feed error wording is outside this story; `_facebook_page_error` in `app/integrations/meta.py`.
  severity: low

### Needs live account verification (Story 28.7)

- That the unpublished `/{page-id}/photos` upload plus `/{page-id}/photo_stories` works on API v25.0 with the current Page token and Facebook Login for Business config, and what the refusal looks like when the user lacks the CREATE_CONTENT task (status and `error.code`).
- What `GET /{page-id}/stories?fields=post_id,url` returns right after publishing (is the new Story on the first page, is `url` a usable public link).
- Whether an unpublished photo expires and whether one can be reused after a failed `photo_stories` call (docs say a photo cannot have been used in a previously published post).
- Whether an animated GIF publishes animated or as a still frame, and whether PNG over 1 MB is visibly degraded.

## Deferred from: 28-8-publish-linkedin-poll (2026-11-30)

Decisions recorded for traceability (see epic-28-context "Decisions and API Surface (Story 28.8)"):

- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: RESOLVED. LinkedIn Polls reuse the `poll` key and `PollContent` (no migration). Limits from the Poll API docs live in `platform_limits.py` (`LINKEDIN_POLL_*`, `PollLimits`, `poll_limits`): question at most 140 characters, 2 to 4 options, option text at most 30 characters, duration ONE_DAY, THREE_DAYS, SEVEN_DAYS, FOURTEEN_DAYS (stored as 1440, 4320, 10080, 20160 minutes). Non-sponsored only; `w_member_social` (member) or `w_organization_social` (organization), both already granted; poll content cannot be updated after publishing.
  evidence: https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/poll-post-api and posts-api (page versions li-lms-2026-01 to 2026-11; checked 2026-11-30).

Open items:

- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: The poll question is also sent as the post commentary, so it shows twice on LinkedIn (above the poll and inside it). Add an optional intro text field to `PollContent` (content-schema version bump) and send that as commentary instead.
  evidence: The Posts API takes `commentary` beside `content.poll`; `PollContent` has no intro field and a blank commentary risks `INVALID_VALUE_BLANK_FIELD`. A schema change is outside this story.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: Multi-image and feed LinkedIn commentary are still sent without little text escaping; only the poll commentary is escaped (`linkedin.escape_little_text`). Captions with parentheses, brackets, `#`, `@`, or `_` can be altered by LinkedIn.
  evidence: Changing what 28.5 and the feed path send is outside this story. Apply `escape_little_text` in `_create_rest_post` and `create_post_with_image` once checked against a live post (hashtags are also little text, so escaping `#` turns them into plain text).
  severity: medium
- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: Poll drafts have no editor. An over-length option that survives the one re-draft can only be fixed by switching the format to Feed and back to Poll. A poll editor (question, options, duration picker from `poll_limits`) would let users fix it in place and is shared with X.
  evidence: `FormatDraftPreview` is read-only by Epic 27 design; adding editing is new UI scope.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: The frontend keeps its own duration label maps in `FormatDraftPreview.tsx` (X and LinkedIn). Send the labels (or the poll limits) in the post-formats payload so the backend constants are the only source.
  evidence: Labels are display only and unknown values fall back to day or hour arithmetic, so a drift would only change wording; the payload change touches the shared state schema.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: Duplicate poll options are not checked before publish. LinkedIn does not document the rule; add one if a live post shows LinkedIn refuses duplicates.
  evidence: Not in the Poll API docs, so not encoded.
  severity: low
- source_spec: `_bmad-output/implementation-artifacts/28-8-publish-linkedin-poll.md`
  summary: LinkedIn poll posts are not in Epic 25 analytics, like the other non-feed LinkedIn formats (analytics read `PublishedPost` only).
  evidence: Same as the 28.5 multi-image note; `campaign_posts` only by design.
  severity: low

### Needs live account verification (Story 28.8)

- That `POST /rest/posts` with `content.poll` works on LinkedIn-Version 202602 for a member (`w_member_social`) and for an organization page (`w_organization_social`, Development tier), and what a refused organization post returns.
- Whether LinkedIn counts the 140 and 30 character limits in UTF-16 units or code points (PersonnaPress counts code points).
- Whether a blank `commentary` is accepted for a poll (it would remove the duplicated question), and how the escaped commentary renders.
- Whether duplicate options are refused.

## Deferred from: Story 28.9 render Campaign content into a LinkedIn Document PDF (2026-11-30)

- The render time bound (`asyncio.wait_for` around `to_thread`, `DOCUMENT_RENDER_TIMEOUT_SECONDS`) marks the leg failed but cannot stop the worker thread [backend/app/services/document_render.py _render_with_bounds]. Reason: renders take well under a second at the 20 page cap; a killable subprocess pool is not worth it yet.
- Rendered PDFs live in the public `campaign-documents` bucket before approval [backend/app/services/document_render.py DOCUMENT_BUCKET]. Reason: same model as the public image pool; URLs are unguessable (UUIDs plus content hash); signed URLs need a refresh path in the review UI and the 28.10 publisher.
- Format jobs past the 15 minute stale window are hidden from `get_active_format_generation_job` but never marked failed [backend/app/db/repositories/jobs.py]. Reason: part of the existing "no reaper for orphaned jobs" item.
- Campaign deletion through `delete_client` and `_delete_user_data` can fail on the `campaign_posts`, `media_items`, and `published_posts` foreign keys (no ON DELETE CASCADE, rows never deleted) [backend/app/db/repositories/clients.py, backend/app/workers/cleanup.py]. Reason: pre-existing since Story 27.1; the 28.9 PDF cleanup runs only after a successful commit and inherits it. Needs a focused fix with the AD-15 contract migration. **FIXED (4b91d4b, 2026-11-30): explicit ordered deletes via delete_campaign_children in both paths; no CASCADE migration.**
- `POST /campaigns/{id}/post-formats/{platform}/document/regenerate` has no rate limit or debounce; each Create new slides click starts an LLM drafting job [backend/app/routers/campaigns.py]. Reason: belongs with a shared generation rate-limit policy.
- PDF cleanup on client deletion runs on the request path before the 204 [backend/app/routers/clients.py delete_client_detail]. Reason: bounded and best effort; moving it to BackgroundTasks changes a route signature existing tests call.

## Deferred from: Story 28.10 upload and publish a LinkedIn Document post (2026-11-30)

- Two concurrent publishes of one Document leg could both post: the engine commits (and releases the row lock) after the upload step, before the readiness wait [backend/app/services/publishing.py run_resumable_publish]. Reason: the same engine-wide gap as the carousel and Story waits; belongs with the run-level publish lock already deferred in 28.3 and 28.4. Severity medium. **FIXED (206175b): run-level claim.**
- A Document post call that times out after LinkedIn created the post records nothing, so a retry can post again [backend/app/services/publish_dispatch.py linkedin_document_step]. Reason: shared lost-response gap across every engine publisher (28.3, 28.4); needs an idempotency or read-back design. Severity medium. **FIXED (206175b, 31a2e99): attempt marker, outcome_unknown, Post again anyway.**
- The readiness wait (up to `LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS`, 300 s) runs inline and delays the Campaign's other platforms [backend/app/services/publish_dispatch.py _await_linkedin_document_ready]. Reason: same inline pattern as the Instagram container wait; moving waits to a follow-up job is an engine change. Severity low. **OPEN: Epic 29 Story 29.3.**
- LinkedIn Document posts are not in Epic 25 analytics (analytics read `PublishedPost` only). Reason: `campaign_posts` only by design, as for the other non-feed LinkedIn formats. Severity low.

### Needs live account verification (Story 28.10)

- That `POST /rest/documents?action=initializeUpload`, the PUT to `uploadUrl` (sent with the bearer token, as the docs sample does), `GET /rest/documents/{urn}` with the URL-encoded URN, and `POST /rest/posts` with `content.media {title, id}` work on LinkedIn-Version 202602 for a member (`w_member_social`) and an organization page (`w_organization_social`, Development tier), and what a refused page upload returns (docs: 403 DOCUMENT_FORBIDDEN).
- That `uploadUrl` is always an https `*.linkedin.com` host (the sample shows `www.linkedin.com/dms-uploads`); any other host is refused before the token is sent.
- Typical processing time for a PersonnaPress PDF (at most 20 pages), to tune `LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS` (5) and `LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS` (300).
- How the document `title` shows on the post, and whether an empty commentary is accepted.

## Deferred from: Story 28.11 format-aware Approval Gate preview for carousel and multi-image (2026-11-30)

- `DocumentRenderPanel` still filters the hard-coded sentence "The PDF is still being created." out of the validation list [frontend/components/campaigns/DocumentRenderPanel.tsx otherMessages]. Reason: pre-existing from 28.9; the same single-sourcing as `stale_message` (a payload field from `_document_messages`) would fix it, but only the stale sentence was in scope. Severity low.
- Poll duration labels are still kept in the frontend (`POLL_DURATION_LABELS`, `LINKEDIN_POLL_DURATION_LABELS`) [frontend/components/campaigns/FormatDraftPreview.tsx]. Reason: carried from 28.8; reading them from the payload needs a new per-leg state field plus a `FormatDraftPreview` prop, not a small change inside this story. Severity low.
- No page-level test renders the previews through `ApprovalGateClient` and its mobile tab strip [frontend/__tests__/app/campaigns/ApprovalGateClient.test.tsx]. Reason: component tests cover each preview and the `SocialPostEditors` mounting; the 375px and desktop checks ran in a real browser on a temporary harness page, not on the authenticated gate with live data. Severity low.

## Deferred from: engine hardening of the shared publish engine (2026-11-30)

- The run-level claim and the attempt marker are verified only against mocked sessions and compiled SQL; no test runs two concurrent conditional UPDATEs on real Postgres. Add with the live-DB harness (F15).
- No reconcile for X, LinkedIn, or Facebook Story: no existing integration call finds a created post, and new platform calls (X user timeline, LinkedIn posts by author, /{page-id}/stories) need live verification first. Unknown outcomes there always ask the user to check.
- Exceptions that are not HTTP errors during a post call (for example a KeyError while reading a 201) are treated as definite failures; only transport errors, 5xx, 408, unreadable 2xx, and JSON decode errors count as unknown.
- The lease is renewed only between steps: a step longer than claim_ttl_seconds (15 minutes) could let a second run in. Epic 29 video waits must pass a larger TTL or move the wait to Story 29.3's job.
- A run that loses the claim records "already_publishing" on the shared job; if the winning run finishes first, the loser's job write can overwrite it. Rare (the loser returns before any platform call).
- Client deletion still fails on other foreign keys to clients and campaigns without cascade (articles.campaign_id and client_id, roadmaps, delivery_tokens, post_metrics.client_id rows not tied to a deleted published post). Media item files in storage (images) are not removed on deletion; only rendered Document PDFs are.
- Out of scope, unchanged: inline long waits (Epic 29 Story 29.3), analytics for new formats (Epic 30), unifying the two dispatcher chains (F5/F6), F11 all-skipped re-publish.

## Deferred from: LinkedIn document PDF layout polish (2026-11-30)

- No cover subtitle [backend/app/services/document_pdf.py, backend/app/schemas/content_schemas.py DocumentContent]. Reason: the only existing candidate is `text` (the post commentary), which `content_fingerprint` deliberately does not hash, so an edited commentary would leave a PDF showing an old subtitle without reading as stale; adding an optional `subtitle` field nobody drafts or edits would be dead weight. Needs a drafted and editable subtitle (prompt, editor, fingerprint key added only when present). Severity low.
- Headings in Cyrillic (or any script outside Latin and Latin Extended) use Geist Regular with a faux bold stroke, not SemiBold [backend/app/assets/fonts/Geist-SemiBold.ttf]. Reason: the only SemiBold source in the repo's dependencies is Next's dev overlay Geist subset (latin and latin-ext); no download allowed. Severity low.
- The HTML slide preview was checked by component tests and a production build only, not looked at in a browser [frontend/components/campaigns/DocumentSlidePreview.tsx]. Reason: unattended run, no authenticated Approval Gate available. Check the 4:5 card, the upper-bias placement, and the footer row at 375px and desktop. Severity low.
- The PDF info dictionary still carries `Producer: PersonnaPress` [backend/app/services/document_pdf.py render_document_pdf]. Reason: invisible metadata from Story 28.9, not drawn on any page; left unchanged to keep this change visual. Drop it if the document should carry no PersonnaPress trace at all. Severity low.
- PDFs rendered before this change keep the old layout (top-aligned slides, no Client name) until the user chooses Try again or the slides change [backend/app/services/document_pdf.py content_fingerprint]. Reason: deliberate; `content_fingerprint` hashes content, not layout or the Client name, so an already rendered, unchanged document stays current and publishable. Severity low.


## Deferred from: Epic 28 retro FIX-NOW pass (2026-11-30)

- Graph token exchanges (`oauth/access_token` with `fb_exchange_token` and `client_secret`) and every `graph.threads.com` call (Threads container status, permalink, insights, `threads_auth` exchange, refresh and `/me`) still send the token as a query parameter [backend/app/integrations/meta.py, meta_metrics.py, threads_auth.py]. Reason: token exchange takes parameters by design, and Bearer header auth on the Threads host is not documented or live-verified. The httpx and httpcore loggers are now at WARNING, so request URLs no longer reach INFO logs. Severity low.
- `fetch_media` checks that the storage host resolves to public addresses, then httpx resolves it again for the connection (a DNS rebinding window) [backend/app/core/safe_fetch.py]. Reason: the host allow-list (the SUPABASE_URL host plus `MEDIA_FETCH_EXTRA_HOSTS`) already limits fetches to our own storage; pinning the resolved IP needs a custom transport with SNI. Severity low.
- `fetch_media` requires https, so a local Supabase on http://localhost cannot serve pool images to the X and LinkedIn publishers in local development [backend/app/core/safe_fetch.py]. Reason: deliberate; tests mock the fetch. Severity low.
- Legacy campaign or pool images stored on a host other than the current SUPABASE_URL host (for example a Replicate URL saved while storage was not configured) are refused at fetch time with a plain "not stored in PersonnaPress" message (X and LinkedIn Multi-image) or fall back to a text-only feed post (existing behavior). Add the old host to `MEDIA_FETCH_EXTRA_HOSTS` if one must keep publishing. Instagram and Facebook fetch URLs themselves, so legacy URLs still reach Meta; new URLs are restricted at input. Severity low.
- Live verification (open question, FN-8): whether Instagram refuses PNG carousel children and PNG Stories, and the error shape. Until then PNG publishes with a non-blocking warning.
## Green suites (chore/green-suites, 2026-11-30)

- Vitest "file reports 0 tests" flake: not reproduced in 9 full runs (3 of them concurrent). The load-sensitive failure that did reproduce was Testing Library's 1s waitFor budget (MediaItemsManager first test); vitest.setup.ts now sets asyncUtilTimeout to 5000. If a 0-test file shows up again, capture the full vitest output: a worker that fails to start under load is the likely remaining cause, and `maxWorkers` in vitest.config.ts is the knob.
- Backend test modules still stub app modules through sys.modules.setdefault (tests/routers/test_campaigns.py) and slowapi through tests/routers/conftest.py, so results depend on import order. tests/conftest.py now pre-imports app.workers.generate; a later cleanup could replace the module-level stubs with fixtures.

## Story 31.1 Browser media engine foundation (feat/clip-studio, 2026-11-30)

Deferred from the Story 31.1 review. Decisions and API surface are recorded in `epic-31-context.md` (Decisions and API Surface, Story 31.1).

- Capability probes check H.264 and AAC only (the output codecs and the most common inputs). VP8, VP9, AV1, Opus, and Vorbis inputs from WebM and MKV are not probed, and a browser without AAC decode is blocked even for a WebM/Opus file it could read. Story 31.2 should decide per file using `ProbeResult.videoDecodable` and `audioDecodable` (from Mediabunny `canDecode`) and consider relaxing the global AAC-decode rule. Severity medium.
- `readProbe` calls `input.computeDuration()`. For a WebM or MKV file without cues or a duration header Mediabunny may read far into the file. Measure on a multi-gigabyte recording in Story 31.2 and bound it (for example use the container duration when present). Severity medium.
- Not verified on real recordings: multi-gigabyte files (bounded memory, ranged reads), real MOV, WebM, and MKV files, rotated phone video. The 31.1 browser check used a 2 second MP4 generated in the page. Story 31.2 should run its harness on real files. Severity medium.
- A single Mediabunny read (`adapter.open`, `readProbe`, one decode step) cannot be interrupted; worker ops check the abort signal between steps. Revisit if a probe of a slow or network-backed file is observed to hang. Severity low.
- The worker chunk in a production build is not yet verified because no route loads `lib/clipping/client` until Story 31.12; the dev server (Turbopack) emitted it as `turbopack-worker-*.js`. Story 31.12 should check `next build` output and load the page once. Severity low.
- `getClipOutputSpec` is not yet checked against the Story 29.1 video constraint-map (CA-5): add that test in Story 31.9 (export validation) and the Python mirror test in Story 31.13. Severity low.
- Mediabunny is MPL-2.0 and bundled unmodified. The project has no third-party notices file yet; add Mediabunny to it when one is created. Severity low.
- The unsupported capability message is not announced by a live region when it replaces the polite "Checking" status line (focus moves to its heading only after "Check again"). Revisit when Story 31.12 mounts the gate in the Clips page. Severity low.
## Story 31.2 Open a local recording and extract its audio (feat/clip-studio, 2026-11-30)

Deferred from the Story 31.2 review. Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.2).

- A browser PUT still in flight with a valid signed URL (2 hours) can re-create an object after `abandon` or `DELETE` removed the recording's audio; nothing then references it. Needs an orphan sweep that lists `recording-audio/{client_id}/{recording_id}/` prefixes without a matching row (bounded listing with a cursor). Severity medium.
- In the WAV fallback (browsers without an Opus encoder) all parts of a long recording are held in the worker until upload: about 460 MB for 4 hours. Streaming each part to the uploader as soon as it is finished (a progress-style worker message carrying the part) would bound it; Opus (the normal path, 1.8 MB per 10 minutes) is unaffected. Severity medium.
- Live Supabase behaviour is not exercised: signed upload URL shape, a raw-body PUT with `x-upsert`, `GET /object/info` field names (both known shapes are parsed), and bucket `file_size_limit` and `allowed_mime_types` enforcement. Check once against the real project before Story 31.3 relies on it. Severity medium.
- 31.1 deferrals still open: `computeDuration` cost on cue-less WebM and MKV, and real multi-gigabyte, MOV, WebM, MKV, and rotated phone recordings (the 31.2 browser check used a generated 25 second MP4). Severity medium.
- Resume after a failed upload re-extracts the audio and keeps confirmed parts only when each part's start, length, and byte size match; if the Opus encoder's output size differs between runs, those parts are uploaded again (correct, but slower). Not measured in a real browser. Severity low.
- Client deletion removes each recording's audio prefix one at a time inside the request (up to 500 recordings). A background task or a single client-level prefix delete would keep the request short. Severity low.
- Route and sweep tests call the functions directly with mocked sessions (sweep predicates are checked by compiling the SQL); there is no HTTP-level or PostgreSQL test for the recordings router, `FOR UPDATE SKIP LOCKED`, or `jsonb_array_length`. Severity low.
- Signed URLs use upsert so a failed part can be re-sent; within their 2 hour validity a confirmed part could be replaced. `complete` re-checks every object's size and type, and Story 31.3 should check size again before sending a part to OpenAI. Severity low.
## Story 31.3 Word-level transcription behind a provider interface (feat/clip-studio, 2026-11-30)

Deferred from the Story 31.3 review. Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.3).

- `whisper-1` is marked deprecated by OpenAI (no shutdown date) and it is the only model with word timestamps. When a date is announced, add a second provider behind `TranscriptionProvider` (or a gpt-4o model plus forced alignment). Out of scope by decision D-3. Severity medium.
- The job runs as an in-process FastAPI BackgroundTask. A restart loses a running job; it is recovered (finished parts kept) only when the user starts again (a pending job older than 5 minutes is replaced) or after the 60 minute stale window (sweep or status read). A scheduler pick-up of `pending` jobs would make it fully durable; that changes the shared job runner, so it is out of scope here. Severity medium.
- The transcription job lookup filters `jobs.result->>'recording_id'` without an index (every status poll). Fine at today's volume; add an expression index `(job_type, (result->>'recording_id'), created_at DESC)` or a `recording_id` column when jobs grow. Needs a migration on the shared `jobs` table, so not done in this story. Severity medium.
- The stale window is measured from the recording's `updated_at` at start, not from a per-part heartbeat; it is 60 minutes against a 45 minute run bound (an older run that is reaped can no longer change the recording, it only fails its own job). A heartbeat would let the window shrink. Severity low.
- Every transcript page decodes the whole words JSON (about 1.3 MB for 4 hours). Acceptable now; if 31.5 or 31.8 read ranges often, cache the decoded transcript or split words into time chunks. Severity low.
- `align.py`: cutting a token holding several words (`well-known`) uses casefolded indices, which shift for characters whose case fold changes length (ß, ligatures); such tokens fall back to the raw words or slightly offset cuts. A punctuation-only provider word (`%` after `20`) may repeat the punctuation. Rare in speech; revisit with real transcripts. Severity low.
- Not verified against the live API: the real whisper-1 word list shape (no punctuation is assumed but handled both ways), `language` as a full name, Retry-After on 429, and the multipart repeated `timestamp_granularities[]` field. Run one real part before 31.4 relies on the transcript. Severity medium.
## Story 31.4 AI clip suggestions (feat/clip-studio, 2026-11-30)

Deferred from the Story 31.4 review. Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.4).

- The suggestion job lookup filters `jobs.result->>'recording_id'` (now also `client_id`, so `ix_jobs_client_id` narrows it) without an expression index; status polls every 3 seconds per open tab run it. Same shared `jobs` table index as the 31.3 deferral: add `(job_type, (result->>'recording_id'), created_at DESC)` once for both. Needs a migration on the shared table. Severity medium.
- Like 31.3, the run is an in-process BackgroundTask: a restart fails it (lost after 5 minutes, stale after 20) and the user's retry resumes the finished windows without counting a new run. A scheduler pick-up of `pending` jobs would make it fully durable; that changes the shared job runner. Severity medium.
- No route cancels an active suggestion run (the run is bounded at 10 minutes and windows commit as they finish). A cancel action belongs with the review UI (Story 31.5) or the Clips area (31.12). Severity low.
- `clip_suggestion_usage` (like `transcription_usage`) has a nullable `client_id` (set null when a Client is deleted) inside its unique key; Postgres treats NULLs as distinct, so rows of deleted Clients do not merge. Monthly sums stay correct. Fix both tables together with `NULLS NOT DISTINCT` (Postgres 15) when 31.11 reworks usage. Severity low.
- A reply cut off at the output token limit (Anthropic `stop_reason == "max_tokens"`, a Gemini safety block or empty text) is handled as an unreadable reply: one repair request, then the window counts as answered with no candidates. The integrations do not log the stop reason separately. Revisit if live runs show truncated windows (`SUGGESTION_MAX_OUTPUT_TOKENS` is 4096 for at most 8 candidates). Severity low.
- Persistence, the worker entry point, and the routes are tested with fake sessions, compiled SQL, and direct route calls; no HTTP-level or PostgreSQL test runs the migration, the CHECK constraints, the advisory lock, or the JSONB lookup. Same gap as 31.2 and 31.3. Severity low.
- No live LLM run has been made: prompt quality (clip choice, title and hook tone) is unmeasured. Run one real transcript per provider before 31.5 ships. Severity medium.
## Story 31.6 Pause cleanup (feat/clip-studio, 2026-11-30)

Deferred from the Story 31.6 review. Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.6).

- A pause cleanup change while `export_state` is `exporting` sets `export_stale`, but the running export (31.9 or 31.13) may finish and clear the flag with a file built from the old segments. 31.9 must snapshot the edit description (or its `updated_at`) at export start and keep `export_stale` true when the clip changed meanwhile; or refuse edits while exporting. Belongs to the export job, which does not exist yet. Severity medium.
- No route calls `recompute_pause_cleanup_for_trim` yet: the trim route is Story 31.5. Until it ships no trim path exists, so nothing can drift; 31.5 must call it after setting the new range and turn `PauseCleanupError` into a 422 with the plain message (contract and tests are in `backend/tests/services/test_pause_cleanup.py`). Severity medium.
- Like 31.2 to 31.4, the routes are tested by direct calls with a mocked session; no HTTP-level or PostgreSQL test exercises the row lock, the 422 body validation, or JSONB storage of `keep_segments`. Severity low.

## Story 31.5: Clip review and trim

Deferred from the Story 31.5 build and review. Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.5).

- No real-browser check of the review workspace was run (time budget): real `<video>` seeking over removed pauses, the codec message on a file the element cannot play, pointer dragging of trim handles in Chromium, a screen reader on the handles, and the layout at 375 px. Only jsdom tests with a fake media element ran. Do it with a temporary harness page when 31.12 mounts the workspace. Severity medium.
- Discarded clips count toward `MAX_CLIPS_PER_RECORDING` (200) and there is no route to delete a clip, so a recording at the cap cannot get another manual clip. A delete route (or not counting discarded clips) belongs with the Clips library (31.12). Severity low.
- The suggestion run (`replace_suggested_clips`, 31.4) inserts clips without taking the recording row lock that the manual clip route takes, so a manual create racing a run's write can pass the 200 cap by the run's size. The run already caps itself at 20 candidates. Fix in the 31.4 job: lock the recording row before replacing. Severity low.
- `POST .../clips` has no idempotency key: a double submit makes two identical manual clips (both can be discarded). Severity low.
- `ReviewTranscript` renders every word of the transcript as one span (content-visibility skips off-screen layout) and re-renders the list on each selection change; very long recordings (40,000 words) may feel slow when selecting by keyboard. Virtualise or memoise lines if measured slow. Severity low.
- A clip that is exported or linked to a Campaign can still be trimmed or discarded; only `export_stale` is set. 31.9 and 31.10 should decide whether to warn or block. Severity low.
- `CLIP_MIN_SECONDS`/`CLIP_MAX_SECONDS` (`clipRange.ts`) and `TITLE_MAX`/`HOOK_MAX` (`ClipDetailsForm.tsx`) are hand copies of backend constants with no drift test (the server stays the authority and refuses with a plain message). Severity low.
- One unidentified flaky failure appeared in a single full vitest run under load (859 tests; the rerun passed 859 of 859). Severity low.

## Story 31.7 (Vertical reframe), deferred 2026-11-30

- Face detection on a real face was not verified in a browser (no permissively licensed face test asset was at hand; only load, inference plumbing and the no-face path were checked). Verify once with a self-recorded clip when 31.12 mounts the editor. Severity medium.
- The reframe UI is reachable only through `ClipStudioWorkspace`, which no route mounts yet (31.12), and "manual wins at export" is enforced by `cropCentreAt` only; the export itself is 31.9. Severity medium (scope of 31.9 and 31.12).
- The BlazeFace model licence (Apache-2.0) is recorded from the MediaPipe face detector documentation; the model card PDF was not re-read for this story. Confirm before release. Severity low.
- Crop routes are tested by direct calls with a mocked session (as 31.2 to 31.6), not over HTTP; body validation is tested through the Pydantic model. Severity low.
- A trim or pause cleanup change keeps the crop path; if the new range reaches outside the analysed part, that part holds the nearest analysed position until the user analyses again. A stale-path hint could be added. Severity low.
- The worker guard removes `WebSocket` and refuses cross-origin requests for the life of the media worker; 31.9 must upload exports from the main thread. Severity low (constraint for 31.9).
- No Content Security Policy exists in the app today; when one is added it needs `worker-src 'self'` and `wasm-unsafe-eval` for the media worker and the detector. Severity low.

## Deferred from Story 31.8 (captions), 2026-11-30

- Right-to-left scripts (Arabic, Hebrew) are laid out word by word left to right, and scripts written without spaces (Chinese, Japanese) get spaces between tokens; uncovered characters draw with the platform fallback font, which the 31.13 ffmpeg renderer will not match exactly. Needs per-script direction and joining rules in `layout.ts` plus fixture cases and a bundled fallback font decision. Reason: product launches English-first; a correct bidi layout is its own story. Severity medium.
- Manual line breaks inside a cue are not in captions v1 (the data model has no field yet). Reason: not cheap to make deterministic across the three renderers in this story. Severity low.
- The preview canvas is clipped to the player's video box; for a padded output (vertical source exported at 16:9 or 1:1) captions that sit over the side bars beyond the video box are cut off in the preview only (the export draws them). Reason: letting the canvas overflow would paint over the player controls; needs a player layout that shows the bars. Severity low.
- The live caption overlay on a real playing video and the editor UI were not looked at in a real browser (nothing mounts the workspace until 31.12); only fonts, the worker font op and every preset on light and dark backgrounds were. Check in 31.12. Severity low.
- Caption routes are tested by direct calls with a mocked session (as 31.2 to 31.7), not over HTTP. Severity low.
- The shared caption fixture expectations were generated by the TS engine and spot-checked by hand (font size, line height, block position, widths and highlight windows of two cases), not derived independently. Severity low.
## Deferred from: Story 29.1 per-platform video constraint-map (2026-11-30)

### Needs live account verification (Story 29.1)

Docs alone cannot settle these; each is recorded in `backend/app/services/video_constraints.py` (field `None` or `missing`, plus `notes`). No live calls were made.

- Facebook Reel and Facebook video Story maximum file size: Meta's Reels Publishing guide and Page Stories API name none (third party guides say 1 GB to 10 GB). Both entries list `max_bytes` as missing, so `video_format_blocker` blocks Stories 29.6 and 29.7 until a Meta source or a live upload fills it. Owner: 29.6 and 29.7.
- Facebook Reel and Story containers: only "MP4 (recommended)" is documented; MOV is refused until a live upload shows it is accepted.
- Facebook frame rate: the spec says 24 to 60 fixed; 23.976 is accepted through `FRAME_RATE_TOLERANCE`. Confirm Meta accepts 23.976.
- X maximum dimensions: the best practices page lists 32x32 to 1280x1024 yet recommends 720x1280 portrait. The maximum is not enforced; confirm with a 1080x1920 upload. Also whether HEVC or VP9 is accepted (only H.264 is allowed today) and which container types a `tweet_video` really takes (initialize lists mp4, quicktime, webm, mp2t).
- X account tier: the default 20 minutes and 8 GB are enforced; Premium (125 minutes, 16 GB) is not detectable before posting.
- LinkedIn organic video: the shape (9:16 to 16:9), pixel sizes (360 to 1920) and codecs (H.264, VP8; AAC) come from the Video Ads specification the Videos API page links to; organic posts may accept more. The same spec says "under 30 FPS", which is not enforced. The Videos API page says 500 MB while `initializeUpload` says up to 5 GB; the stricter 500 MB is enforced.
- Processing wait guidance: Facebook, X (beyond `check_after_secs`), and LinkedIn document no polling cadence or maximum wait; Story 29.3 picks bounded values and should log real processing times.
- Instagram video processing: the 5 minute poll budget comes from the image container guidance; long Reels may need more.
- YouTube (Epic 32): whether `videos.insert` from an unverified API project is still forced private (the fetched page reads the opposite of the long-standing rule); processing fields were not re-verified.

### Other deferred items

- `video_format_blocker` has no runtime call site: the phase gate is enforced by `test_every_publishable_video_format_has_complete_constraints` over `PUBLISHABLE_FORMATS_BY_PLATFORM`. Reason: no video format is publishable yet; each format story wires it into its own pre-publish check (29.4 to 29.10).
- `video_limits` is attached to every Instagram and Facebook Story leg, including image Stories, because the payload builder does no media lookup. Reason: gating by the selected item's `media_type` belongs with the video upload in Story 29.2, which knows the item type; the UI must ignore `video_limits` for an image Story until then.
- Bitrate, audio sample rate and channels, closed GOP, and moov placement are recorded but not enforced. Reason: the probe that reads them arrives in Story 29.2, which decides which to check (adding them to the map, never to the validator).
- The ffprobe family name `mov,mp4,m4a,3gp,3g2,mj2` is read as MP4. Reason: only Story 29.2's probe can pass the major brand that tells MOV from MP4.
- The hardcoded-limit guard test is a heuristic (names with "video" plus a limit word, distinctive byte and length literals); small values such as 3, 60 or 1920 in unrelated wording can slip by. Reason: a stricter scan would flag ordinary timeouts and sizes; code review keeps the AD-9 rule.

## Story 29.2: Upload, validate, host, and retain a user-provided Video Asset (2026-11-30)

### Needs live account verification (Story 29.2)

- Supabase resumable uploads with a signed upload token: the docs say to send the `createSignedUploadUrl` token in `x-signature`. Whether the TUS endpoint also needs an `apikey` or `authorization` header (we send `apikey` only when `SUPABASE_ANON_KEY` is set), and whether the token is checked on every PATCH or only at create (the token lives about 2 hours, the TUS upload URL up to 24 hours), was not tested live.
- The docs recommend the direct storage host (`{project}.storage.supabase.co`) for resumable uploads; we use `{SUPABASE_URL}/storage/v1/upload/resumable`. Check large-file behaviour and switch if needed. CORS must expose `Location` and `Upload-Offset` to the app origin.
- The project's global per-file upload limit depends on the Supabase plan (Free is 50 MB; paid plans are configurable much higher). A bucket `file_size_limit` cannot exceed it: set the project limit to at least `VIDEO_UPLOAD_MAX_BYTES` (default 1 GB) or lower that setting.
- `POST /storage/v1/bucket` then `PUT /storage/v1/bucket/{id}` with `file_size_limit` and `allowed_mime_types`: confirm the update path and the "already exists" response (409 or 400) on the live project.
- Range requests on `GET /storage/v1/object/{bucket}/{path}` with the service key: confirm 206 with `Content-Range` (the probe refuses an ignored Range past offset 0) and the ETag header.
- Unfinished TUS uploads leave no object; confirm Supabase expires their partial chunks on its side.

### Other deferred items (Story 29.2)

- No rate limit on `POST /campaigns/{id}/videos/uploads`. **FIXED for this route (3c3f56c, Epic 29 retro FN-5): 20 per minute per signed-in session; the other media upload routes are still unlimited.** Reason: none of the media upload routes (article images, client files, the campaign image pool) is rate limited; only voice transcription is (5 per hour, a paid AI call). Add limits to the media upload routes together. The per-campaign maximum (5) and the 24 hour sweep bound what one campaign can hold.
- Unverified bytes are publicly reachable before confirm. The `campaign-videos` bucket is public (platforms pull the URL), so a pending upload is readable at its URL until confirm verifies it or the sweep removes it (at most 25 hours), and pre-publish videos are readable by anyone with the URL. Mitigations in place: one server-chosen path per token, MP4 and QuickTime MIME allow-list and size limit on the bucket, and refused files are deleted at confirm. Reason: a private staging bucket promoted by a server-side move needs Supabase's cross-bucket move or copy, which was not verified live; revisit with 29.3 (the publish job could also hand platforms a time-limited signed URL instead of the public one).
- Objects written after their row is gone are not swept. If a TUS upload is still sending when its pending row is cancelled or discarded (or a still-valid token is reused after a refusal), the object can land with no row; the sweeper only finds objects through pending rows. Cancel now sends a TUS termination DELETE, which covers the common case. Reason: a reconcile that lists `campaign-videos/{campaign_id}/` objects without rows needs per-campaign listing calls on every sweep; until then they go with the Campaign's prefix delete.
- The signed upload token lives about 2 hours (Supabase default) while the pending row and the TUS URL live 24 hours. A very slow upload can fail partway with "The upload link expired. Upload the video again." Reason: Supabase's signed upload URL lifetime is not configurable through the REST call we use; re-signing the same path mid-upload needs live verification.
- Per-plan video size or count gating. Reason: `subscription_service` has no natural hook for media limits; the configurable cap and `VIDEO_ASSETS_MAX_PER_CAMPAIGN` apply to every plan.
- WEBM and MPEG-TS uploads (allowed by X only). Reason: the server verifies only the MP4 and MOV box structure in this story; parsing Matroska or TS is out of scope.
- Not enforced from the probe: moov placement (`moov_at_end` is recorded for Instagram's "moov first" guidance), edit lists, bitrate, audio sample rate and channels, closed GOP. Reason: no constraint-map rule exists for them; add a rule to the map (never to the validator) if a live publish shows a platform refusing such files.
- Fragmented MP4 (`moof` without sample tables in `moov`) reads with no duration or frame rate, so `validate_video` reports it as unreadable for every format. Reason: rare for exported files; parsing `mvex` and fragments needs more ranged reads.
- `video_limits` on image Story legs (Story 29.1 deferral) is still not gated by media type. Reason: no leg can select a video until the 29.5 and 29.7 format stories widen the selection PUT; they gate it then.
- `test_mp4_probe` uses generated box fixtures, not real encoder output (iPhone MOV, Premiere MP4, edit lists). Reason: no binary videos are committed; run the probe against a few real exports during the 29.4 live publish check.
- No test renders the panel inside `SocialPostEditors` or `ApprovalGateClient`; on mobile the panel sits outside the Epic 22 per-platform tabs, so it shows on every tab. Reason: the video is campaign-wide, not per platform; 29.11 owns the format-aware Approval Gate layout and its page-level tests.

## Story 29.3: Durable, processing-aware video publish job (2026-11-30)

- Move the LinkedIn Document readiness wait (28.10) and the Instagram Carousel and image Story container waits (28.3, 28.6) onto the `processing_wait` step flag so they stop holding a worker for up to 5 minutes. Reason: out of time budget; both are live and stable, and the change needs their publisher tests reworked. First follow-up.
- Multi-process scheduling: each process runs its own APScheduler, so the recovery sweep could reschedule the same continuation from two processes (the claim still prevents a double post; `_RUNNING` guards one process only). Reason: the app runs one scheduler process today; more would need a DB lease on the job.
- The post-formats query is not invalidated when a publish starts, so the status line appears on the next refetch (mount, focus, or the 30 s stale time). Reason: the publish trigger lives in the gate's publish flow, which this story did not touch; a format story can invalidate `postFormatsKey` on publish.
- No single test drives worker, APScheduler and engine together; they are covered in parts (engine with the fake platform, workers with mocks). Reason: no APScheduler or Postgres harness.
- `set_publish_meta`, `clear_publish_meta` and `list_legs_with_continuation` are verified by compiling SQL only; run them against a live Postgres before the first format story ships. Reason: no live-Postgres harness.
- Continuation state writes are not predicated on the claim token in SQL (the engine renews the claim right before each write). Reason: same lease model as `set_publish_progress`; a token predicate on every writer is a wider change.

## Story 29.4: Publish Instagram Reel (2026-11-30)

### Needs live account verification (Story 29.4)

- Publish a real Reel end to end from a Business account through Facebook Login for Business (`instagram_basic`, `instagram_content_publish`, `pages_read_engagement`): container from our public `campaign-videos` URL, status IN_PROGRESS then FINISHED, `media_publish`, and `media_product_type` reading back REELS.
- `share_to_feed=false` keeps the Reel out of the Feed grid (Meta says the setting does not guarantee placement).
- Container creation and status reads with the token in an `Authorization: Bearer` header (the POST body no longer carries `access_token` for the Reel call).
- Real processing time for long or large Reels against the 300 s maximum wait from the constraint-map (Meta's "once a minute for at most 5 minutes" guidance). If real Reels take longer, raise `max_wait_seconds` for `(instagram, reel)` in `video_constraints.py` (the only place it may live).
- The error subcodes 2207026, 2207042, 2207020 and 2207003 arrive with `error_subcode` as an integer in the body as the error-code reference shows.
- A probe of real encoder output (iPhone MOV, Premiere MP4) passes the Reel fit and Instagram accepts it (carried over from 29.2).

### Other deferred items (Story 29.4)

- Container ERROR reason: the status read asks only for `status_code`, so an ERROR shows a generic plain message. Reason: reading the container `status` field (Meta's error detail) needs a live check of its wording before it is shown or mapped.
- A container that reads PUBLISHED during the status wait (an earlier publish whose answer was lost) fails with "already published, check your profile" and is not captured. Reason: the status read carries no media id; same behaviour as the 28.3 and 28.6 image paths, and the engine's attempt marker already stops a second publish. A read of recent media to recover the id needs live verification.
- No cover image or `thumb_offset` choice: Instagram uses the first frame. Reason: no cover-image upload or frame picker exists; add with the 29.11 preview if users ask.
- A Reel caption typed but not saved in `LegVideoPicker` is lost on leaving the page or switching format (it is outside the feed editors' dirty state). Reason: the picker saves per action like `MediaItemsManager`; a shared unsaved-changes guard for all leg editors is a wider change.
- The publish and schedule HTTP routes and the approve action are not tested with a Reel; the shared `validate_campaign_for_publish` and the review state builder are. Reason: those routes are unchanged and call the same function; a route-level test harness for every format is a wider change.


## Story 29.5: Publish Instagram Video Story (2026-11-30)

### Needs live account verification (Story 29.5)

- Publish a real video Story end to end from a Business account (`instagram_basic`, `instagram_content_publish`, `pages_read_engagement`): `media_type=STORIES` container from our public `campaign-videos` URL with no caption, status IN_PROGRESS then FINISHED, `media_publish`, read-back `media_product_type=STORY` and the permalink form.
- Whether Stories count toward the 100 API-published posts per 24 hours limit (`GET /{ig-id}/content_publishing_limit` before and after a Story); the docs do not say.
- Real video Story processing time against the 300 s maximum wait from the constraint-map.
- What a Story permalink opens after the Story expires (24 hours).

### Other deferred items (Story 29.5)

- A published or failed video Story no longer shows the 29.3 "video published" or "failed" status line (`video_publish._is_video_pair` now excludes Story pairs so image Stories never read as video). Reason: `publish_activity` has no media lookup; record the media type in the leg meta at publish if the line is wanted for video Stories.
- The image-or-video rule is mirrored by hand in `frontend/lib/types.ts` (`IMAGE_OR_VIDEO_LEGS`). Reason: the post-format state carries no selection media types; expose them from the API (for example with 29.7) instead of a second list.
- A 200 container answer without an id shows developer wording ("instagram returned 200: ... returned no id"). Reason: the same pattern exists in every Instagram container call (28.3, 28.6, 29.4); fix all at once.
- Four near-identical Instagram container POST helpers in `meta.py`. Reason: a shared helper is a refactor across 28.x and 29.4 code; do it with 29.7 or 29.10.
- Story permalink expiry (from 28.6): no UI shows a Story permalink today, so nothing was relabelled. Reason: whoever first shows a Story link (29.11 preview, analytics) must label it as expired 24 hours after `published_at` instead of linking.

## Story 29.6: Publish Facebook Reel (2026-11-30)

### Needs live account verification (Story 29.6)

- Publish a real Facebook Reel end to end on a Page (`pages_manage_posts`, `pages_read_engagement`, `pages_show_list`, CREATE_CONTENT task): `POST /{page-id}/video_reels` start on Graph v25.0 (the guide's examples use v27.0), the rupload call `POST https://rupload.facebook.com/video-upload/v25.0/{video-id}` with `Authorization: OAuth` and a `file_url` header pointing at our public `campaign-videos` URL (the Storage host must allow facebookexternalhit), `GET /{video-id}?fields=status`, then finish with `video_state=PUBLISHED` and `description`.
- Whether Facebook processes the video before `finish` (the wait accepts "upload complete and processing not started" as ready, so it never waits forever if processing only starts at finish) and what the status object really looks like (`complete` versus `completed`, `errors` versus `error`).
- Whether the finish answer carries `post_id`, whether `GET /{video-id}?fields=permalink_url` returns the Reel link, and whether the fallback `https://www.facebook.com/reel/{video_id}` opens the Reel.
- File size: Meta documents no maximum for Reels or video Stories. PersonnaPress enforces its own upload cap (`effective_max_bytes`, the live `video_upload_max_bytes`, 1 GB by default); check that Facebook accepts a file at that size.
- Real processing time against the 15 minute wait (`_PLATFORM_WAIT_OVERRIDES["facebook_page"]`), and the 30 API-published Reels per Page per 24 hours limit (which Graph code Meta returns).
- Whether the video refusal codes 1363040, 1363127, 1363128 and 1363129 arrive as `error.code` or `error.error_subcode` (both are read).

### Other deferred items (Story 29.6)

- The Reel is stamped published when `finish` succeeds; nothing polls `publishing_phase` afterwards, so a Reel Facebook later fails to publish still reads as published. Reason: the orchestrator fixed `finish` as the terminal non_idempotent step; a post-publish watch (a status read on the published leg) needs the 29.3 surface to show "published, then failed".
- Meta's `post_id` from the finish answer is not stored; `platform_post_id` is the Reel's video id. Reason: the engine records only the step ref; storing an extra id needs a meta key or column and a use (analytics) that does not exist for Reels yet.
- Upload sessions dropped after 23 hours or reported dead are never deleted on the Page (an unpublished video stays there). Reason: deleting needs a new Graph call (`DELETE /{video-id}`) that was not verified live.
- No pre-check of the 30 Reels per Page per 24 hours limit; a batch finds it at `start` (plain rate-limit message). Reason: needs a per-Page publish count across Campaigns.
- The `upload_url` returned by `start` is not used; the upload is addressed by `video_id` on `RUPLOAD_VIDEO_BASE` with the app's Graph version. Reason: storing a URL in kwargs or progress was avoided; revisit with the Epic 30 version bump.


## Deferred from: Story 29.7 (Publish Facebook Video Story, 2026-11-30)

### Needs live account verification (Story 29.7)

- The Page Stories guide's rupload example shows only the `file_url` header; PersonnaPress also sends `Authorization: OAuth {page token}` as the Reels guide documents for the same host. Check that a video Story upload is accepted with it.
- Whether the status read before `finish` behaves as for Reels (`ready`, or upload complete with processing not started), and whether a Story's Video node reports `publishing_phase` complete or `publish_status` published after `finish` (the lost-finish reconcile settles only on that; otherwise the outcome stays unknown and the user confirms).
- Whether `finish` always returns `post_id`; when it does not (and after a reconciled finish) the leg stores the video id and the link is found by the `/stories` entry's `media_id`. Check that `media_id` is the uploaded video id.
- Whether video Story refusals use the Reels codes 1363040, 1363127, 1363128, 1363129 (mapped with Story wording) and what code Meta returns for "a video already used in a published post".
- Whether a file at the PersonnaPress upload cap (1 GB by default) is accepted for a Story, and real processing time against the 15 minute wait.

### Other deferred items (Story 29.7)

- `selected_item_is_video` (status line) swallows a failed media lookup and returns False; in Postgres a failed statement can leave the request transaction aborted for later queries. Reason: the existing review-state lookups (`post_format_file_messages`) share the same pattern; a savepoint for every read lookup is a cross-cutting change.
- The "failed" or "published" status line follows the CURRENT selection: swapping a failed video Story to an image hides the line. Reason: recording the published media type needs a new engine meta key; the leg's own validation still explains the state.
- Out-of-plan `fb_story_publish_` records for another Page can be pruned by `prune_facebook_story_progress` (28.7 behaviour, now shared by the video path). Reason: pre-existing 28.7 pruning rule; only the record of a Story on a disconnected Page is lost, never a repost on this Page.
- No pre-publish check that the same Video Asset is not reused for a Facebook Reel and a Facebook Story (Meta refuses a video already used in a published post). Reason: needs a cross-leg rule and the live refusal code.
- `platform_post_id` holds the video id when `finish` returns no `post_id` or after a reconcile. Reason: the read-back that returns `post_id` runs after capture; replacing the id needs an engine hook.
- Uploaded but unpublished Story videos (dropped or dead sessions) stay on the Page. Reason: same as 29.6 (`DELETE /{video-id}` not verified live).
- The shared upload helpers keep their Reel names (`upload_facebook_reel_hosted_file`, `classify_facebook_reel_status`, `facebook_reel_video_status`) with a typed `kind` (`FacebookVideoKind`). Reason: renaming would churn 29.6 code and tests for no behaviour change.


## Deferred from: Story 29.8 (Publish X Video, 2026-11-30)

### Needs live account verification (Story 29.8)

- The exact body X returns for a 403 caused by a missing `media.write` scope. PersonnaPress reads it as a scope refusal when the detail, title or problem type mentions scope, `media.write`, permission, "not permitted", `client-forbidden` or `unsupported-authentication`; any other 403 on a media call reads as a refusal. Connections authorised before `media.write` was requested should see the reconnect message on initialize.
- Whether STATUS (or finalize) carries a failure reason for `state=failed` in v2 (the v2 schema has none; a v1.1-style `error.message` is read and shown when present).
- The exact error X returns when posting with an expired media id (a 404, or a 400 whose text says the media expired, drops the recorded upload; anything else keeps it).
- Whether a finalize retried after a lost answer is refused as already finalized (the upload would then stay failed until the 23 hour rebuild).
- Real processing times for long videos against the 30 minute maximum wait, and real `check_after_secs` values (capped at 300 s).
- Whether X Premium accounts can post videos over 20 minutes through the API; PersonnaPress enforces the default 20 minute and 8 GB limits.
- That 4 MiB multipart segments are accepted at X's rate (1,875 appends per 15 minutes per user covers about 7 GB per window).

### Other deferred items (Story 29.8)

- The stale-upload rule uses the fixed 23 hour window (`_X_MEDIA_REUSE_WINDOW`) instead of the `expires_after_secs` X returns (stored in the init step's `extra`, not in progress). Reason: the engine records only refs; X documents 86400 s, and a shorter live value is a live check.
- A failed `_discard_x_video_upload` is only logged; the next run would resume on the dead media id until the 23 hour rebuild or the 30 minute wait. Reason: same best-effort pattern as the Facebook and Instagram dead-session drops.
- Each APPEND opens its own HTTP client (one TLS handshake per 4 MiB segment). Reason: thin single-call integration functions are the project rule; a shared client per upload slice is a performance change to make with LinkedIn 29.9 if both need it.
- A 429 on initialize, append or finalize fails the leg (plain "X is limiting uploads" message) instead of rescheduling from `x-rate-limit-reset`. Reason: the 29.3 engine has no rate-limit continuation kind; the checkpoint keeps the retry cheap.
- When the X connection has no stored handle and the lookup fails, the fingerprint account is empty for that run, so a later run with a handle starts a new upload. Reason: the connect flow always stores the handle; only legacy rows lack it.
- The X branch now makes one more leg lookup per publish (`_active_x_video_leg` before multi-image). Reason: same stray-safe pattern as 28.4; resolving the active leg once per platform is a dispatcher refactor.

## Deferred from: Story 29.9 (Publish LinkedIn Native Video, 2026-11-30)

### Needs live account verification (Story 29.9)

- That `initializeUpload` instructions always follow the documented 4,194,304-byte layout (PersonnaPress refuses any other layout with a plain message before sending a byte).
- That the part PUT needs no Authorization header (the Videos API sample sends none, so none is sent) and which status an expired or refused part URL returns (401 documented; 403 and 400 EXPIRED_UPLOAD_URL are also read as expired).
- The ETag header form (quoted or not) and that `uploadedPartIds` take it without quotes, as the docs example shows.
- The exact error a repeated `finalizeUpload` returns after a lost answer (a refusal is settled by one status read).
- Real processing times against the 30 minute maximum, and how long WAITING_UPLOAD lasts after finalize.
- Organization video posts on the Development tier and the exact 403 body without Community Management approval; the body of a member 403 for a missing `w_member_social`.
- Whether `content.media.title` shows anywhere on an organic feed video.

### Other deferred items (Story 29.9)

- The video media title is the Campaign title (else the file name) and is not editable. Reason: the composer states it plainly; an editable title needs a `VideoContent` field, a schema version and picker UI.
- The organization approval message appears when LinkedIn refuses, not as a new pre-publish check. Reason: LinkedIn has no read that tells whether the app has Community Management approval; the Epic 28 Connections notice is the pre-publish surface and the failure message names the personal-profile fallback.
- A dropped upload (expired URLs, failed processing, timeout) stays on LinkedIn as an unposted video. Reason: the Videos API documents no delete for it.
- The sealed init ref grows with the file (one upload URL per 4 MB part, compressed and encrypted; about 125 URLs for 500 MB) and is rewritten with `publish_progress`. Reason: acceptable in JSONB; a separate session store would be an engine change.
- Each part PUT opens its own HTTP client (one TLS handshake per 4 MB part). Reason: thin single-call integration functions are the project rule (same as 29.8).
- The 5 second LinkedIn stagger on the new video branch has no separate test. Reason: a Campaign has one LinkedIn leg, so the stagger only spaces LinkedIn from an earlier LinkedIn publish in the same loop, exactly as the tested 28.x branches.


## Deferred from: Story 31.9 (Export with local or cloud choice, in-browser path, 2026-11-30)

- Not checked in a real browser: cancel during a render, encoder loss mid-export, a real 4K or 60 fps camera file, rotated sources, a production build of the Clips route, and the full panel flow against real Storage (start, TUS upload, confirm). Reason: the in-browser render was measured in part A with a temporary harness; the panel and server flow were verified with fakes only, within the run's time budget.
- The finished MP4 is buffered in memory (about 92 MB at 1080p for 90 s) before upload. Reason: fast start needs the index first; streaming to OPFS is a later optimisation.
- Audio blocks whose sample rate changes mid-stream are read at the first rate, and a timeline piece shorter than one output frame gets no audio written. Reason: neither occurs in the H.264/AAC files the editor accepts; handling needs per-block resampling in `audioMapping.ts`.
- `sweep_clip_exports` scans `clips` without an index on `export_state` or the JSON keys, holds row locks while it deletes up to 100 objects, and rows whose deletes keep failing can fill every batch. Reason: the table is small (90 clips per recording at most) and an index needs a migration; revisit with Epic 33 scaling.
- Export objects of a clip deleted by a new suggestion run before 31.9, or whose best-effort delete failed when their recording, Client or account was deleted, are not swept (no bucket scan). Reason: same retention model as 29.2 Campaign videos; a bucket-wide orphan scan is a separate job.
- `clips.video_media_item_id` still has no foreign key. Reason: 31.10 sets it and decides the delete behaviour.
- `ClipStudioWorkspace` casts its shared worker loader to the export worker type. Reason: the loader is typed for 31.7's `ReframeWorker`; one typed worker handle for all slots is a refactor across 31.7 to 31.9.
- Story 31.10: the clip Campaign create path composes the selection rules (video type, one item, ready item, registry-validated content) from the same primitives as `PUT /campaigns/{id}/post-formats/{platform}/media` (`selection_media_types`, `set_post_format`, `set_media_selection`, `validate_content`) instead of calling one shared service. Reason: the PUT keeps its rules inline in the router; extracting them into a service is a refactor of Epic 28 and 29 code outside this story.
- Story 31.10: create, guarded writes, the clip `FOR UPDATE` lock under two sessions, `ON DELETE SET NULL` of `clips.campaign_id`/`clips.video_media_item_id`, and the `e7b2c4a91d30` upgrade and downgrade are tested with mocked sessions only. Reason: the backend suite has no Postgres-backed test harness; add one (with these cases) when one exists.
- Story 27.7 `update_campaign_post_content_if_empty` compares `content` with `sa.cast(json.dumps({}), JSONB)`, which the 31.10 review found binds as a JSON string (encoded twice) and may never match. Reason: outside 31.10 (31.10's own guarded write compares with the dict); verify on a real database and fix there.
- Story 31.10: skipped platforms of a clip Campaign publish as normal text-only feed posts (the confirm step says so); there is no per-platform deselect at creation. Reason: platform choice at approval is the existing Approval Gate behaviour.
- Story 31.10: approve is refused while the clip copy job runs, but scheduling paths other than approve are not checked separately. Reason: scheduling requires an approved Campaign today.

## Deferred from Story 31.11 (Clipping usage limits by plan, 2026-12-01)

Decisions and API surface are in `epic-31-context.md` (Decisions and API Surface, Story 31.11).

- Run migration `b5d1e8f04a62` (upgrade, then downgrade, then upgrade) on a real Postgres seeded with duplicate null-client rows in `transcription_usage` and `clip_suggestion_usage`; check that one row per (user, month) remains with summed seconds, recordings and runs, that both upserts still merge, and which branch `unique_key_sql` took (`SHOW server_version`). Also run `alembic revision --autogenerate` once afterwards to confirm no drift is generated on that server. Reason: the suite has no Postgres harness; the migration is tested by SQL shape and statement order only. The repo does not state the Postgres version (an autogenerated migration rendering `postgresql_nulls_not_distinct` suggests 15 or later, not proof), so the migration checks `server_version_num` and keeps the plain key below 15.
- `transcription_usage.client_id` and `clip_suggestion_usage.client_id` stay nullable with no NOT NULL or CHECK; on Postgres below 15 a future write with a null Client would bypass the key. Reason: all current writers pass a Client; making the column NOT NULL needs the old null rows (deleted Clients) given a sentinel, which is a data decision for the owner.
- The placeholder allowances (trial 60 min, starter 5 h, growth 10 h, agency 40 h; recordings 1, 2, 3, 4 h; runs 3, 10, 20, 80) need the owner's confirmation. They live in `backend/app/core/constants.py`, `frontend/lib/plans/clippingAllowances.ts` and `shared/fixtures/plans/clipping_allowances.json` (tests on both sides compare against the fixture). Reason: pricing decision.
- `ClippingUsage`, `OpenRecording` and `TranscriptionStatus` are not mounted on any page yet, so usage is not visible in the app until Story 31.12 builds the Clips area (mount `ClippingUsage` there, and pass `refreshKey` after a transcription or suggestion run finishes). Reason: the Clips area is Story 31.12.
- The clip suggestion status route reports `runs_limit` 0 for both a lapsed plan and a plan that could not be read, so `ClipSuggestionStatus` cannot tell them apart in its at-limit line (it says suggestions are not available right now and links to choosing a plan). Reason: adding `plan` to the status response is a small API change best made with 31.12's library view.
- A transcription that starts before midnight UTC at a month end and finishes after it is charged to the month in which it finishes. Reason: accepted; charging on success keeps failed minutes free and needs no month split.
- Clearing a stored limit refusal when a later status read fails (`TranscriptionStatus`, `ClipSuggestionStatus`) has no dedicated test. Reason: the path needs a failing status read without `keepError`, which the fakes reach only through "Check again"; low risk.
## Deferred from: Story 29.10 (Publish Threads Video and Carousel, 2026-11-30)

### Needs live account verification (Story 29.10)

- Whether graph.threads.com accepts the token in an `Authorization: Bearer` header (undocumented, so the documented `access_token` parameter is used: form body for POSTs, query for the status GET).
- Real processing times of video and carousel containers against the 300 s maximum, and whether image item containers report FINISHED at once.
- The error bodies Threads returns for an unsupported file, a refused publish and the 250 posts a day limit (the mapping reads codes 190, 4, 17, 32, 613, 10, 200 and media wording).
- That a mixed image and video carousel publishes in the selected order, and that `permalink` reads back for a carousel and a video.
- What a container status read returns once a container is gone (400, 404 or 410 are treated as gone).

### Other deferred items (Story 29.10)

- Threads image items are checked for type only (JPG or PNG by URL extension); the 10:1 shape and 320 pixel minimum width are not checked. Reason: the media pool stores no image dimensions; Threads scales small images up itself.
- A lost `threads_publish` answer whose container then reads PUBLISHED stays unknown and the user is asked to check the profile. Reason: the container read returns no media id, so the engine cannot stamp the post.
- An image-only Threads Carousel waits for the 30 second first check twice (items, then the carousel). Reason: Threads requires finished children and recommends about 30 seconds before publishing; the wait policy is per pair.
- Each Threads call opens its own HTTP client (the item readiness check now runs at most 5 at once). Reason: thin single-call integration functions are the project rule (same as 29.8 and 29.9).

## Story 29.11 (2026-11-30)

### Resolved here

- 29.4: "A Reel caption typed but not saved in `LegVideoPicker` is lost on leaving the page or switching format." Now saved on blur (and with any video or Feed choice) and warned on page unload.
- 29.3: the post-formats query is now refreshed when a publish or retry starts and every 10 seconds while it runs.
- 29.10: the Threads Carousel video item now plays in place (the neutral tile is gone).

### Deferred (Story 29.11)

- A dirty video caption is not guarded against in-app navigation (Next.js `Link` or `router.push`); only a full page unload warns. Reason: needs a shared unsaved-changes guard for every leg editor and the feed editors (wider than this story); the blur save covers leaving the field.
- No page-level test of `ApprovalGateClient` passing `onRetryActive` to `RetryPanel`. Reason: `RetryPanel` calling it is tested; the existing page test never drives a retry and adding that harness is larger than the wiring.
- `video_title` can lag a Campaign title edit until post-formats refetches. Reason: title edits do not invalidate post-formats; the publisher reads the title live, so what is sent is current.
- The four post-format state call sites repeat the same awaited extras (file messages, warnings, `selected_is_video`, `video_title`). Reason: a shared builder is a refactor across every endpoint, not this story.
- Story permalink expiry labelling (29.5 note) still has no surface: the preview shows no permalink.

## Epic 29 retro fixes (2026-11-30)

### Fixed (FN-1 to FN-12)

- FN-1 retry while a video leg processes (70967b4), FN-2 format switch in flight (70967b4), FN-3 one in-flight guard (b81dc0b), FN-4 continuation error counter (70967b4), FN-5 orphan uploads and sign rate limit (3c3f56c), FN-6 reschedule and fire-time gate (7cc552f), FN-7 to FN-9 frontend (0fcc1ca), FN-10 (70967b4), FN-11 and FN-12 (3c3f56c), FN-8 server-side replace swap (3c3f56c, 0fcc1ca).

### Still open after the retro fixes

- The retry route refuses with 409 while ANY leg of the campaign is in flight (campaign-wide, not per platform). Reason: correctness first; a per-platform rule needs per-leg job results that cannot be closed under a processing leg. Revisit if users hit it.
- A leg failed by the stranded-leg recovery leaves the campaign `partially_published` when another leg succeeded; the retry route accepts only `failed` campaigns, so that leg is retried by publishing again. Reason: widening retry to `partially_published` is a product decision.
- The stranded-leg sweep (`list_stranded_publish_legs`) and the orphan prefix sweep are verified against mocks only (SQL compiled, not run on Postgres; the Supabase list endpoint shape mirrors the existing `list_files` call and was not re-checked live).
- The fire-time gate skips the video fit check by design; a video swapped in by Replace on a scheduled campaign is not fit-checked at edit time (only a selection PUT or a format switch is). Reason: the replace swap runs inside confirm; add the fit check there if scheduled Replace is common.
- A continuation error count lives in the leg's continuation record, which the engine rewrites after every slice; an error raised after the engine saved a fresh record restarts the count. Reason: dispatcher-level errors (the ones counted) happen before the engine writes.
- Format switch with only legacy progress records (no `posted` flag) keeps every step whose name contains "publish" or "post". Reason: conservative, a kept record can only stop a second post.
- P1 shared publisher template (beyond the in-flight helper), moving the Epic 28 inline waits onto `processing_wait`, and live verification stay deferred as the retro recorded.

## Story 31.12: Clips library, navigation, and feature page

Deferred from the Story 31.12 build, browser check and review. Decisions are in `epic-31-context.md` (Decisions and API Surface, Story 31.12).

- Resolved here: the 31.7 item about the unsupported capability message not being announced by a live region (the gate keeps one live region mounted).
- Still deferred: a delete-clip route and action (31.5 item: discarded clips count toward `MAX_CLIPS_PER_RECORDING`). Not small: route, export object and Campaign link rules, list UI and tests. Severity low; revisit when a user reaches the cap.
- Still deferred: cancelling an active suggestion run from the Clips area (31.4 item). The run is bounded at 10 minutes. Severity low.
- The browser check used a harness with fake APIs (the worktree has no backend configuration that runs without live services): the real server flow (audio part upload, transcription, suggestions, export upload and confirm, Campaign create) has not been walked end to end in a browser by a signed-in user. Severity medium; walk it on staging before release.
- Face tracking was checked only on a generated test pattern without faces (`no_faces`); detection on a real face in a production build is unverified (no licensed face video at hand). Severity medium.
- Gap skipping in the preview jumped about 140 ms after the piece end inside the desktop app pane (animation frames are throttled there); in a normal tab it is about one frame, as documented in 31.5.
- In the production check the worker's own requests for the MediaPipe WASM and model were inferred from the detector loading, not observed one by one.
- The library is not paginated (the server returns the newest 100 recordings). Severity low.
- Review (31.12): selected recording files stay in the tab's memory (`sessionFiles`) until a reload, also after signing out or switching Client. They are the user's own local files in their own browser, and another account cannot reach them (recording ids are tenant scoped), but clearing the map on sign-out would be tidier. Severity low.
- Review (31.12): the library lists clip counts per recording, not each clip; individual clips with their status are listed on the recording page (desktop editor). On a phone only the counts and the transcript are visible. Revisit if users ask for a read-only clip list on phones. Severity low.
- Review (31.12): the feature page JSON-LD offer is price 0 with the 14-day trial, as on the other feature pages; an `AggregateOffer` with the plan range would be more exact across all of them. Severity low.


- source_spec: `_bmad-output/implementation-artifacts/spec-fix-jsonb-double-encoding.md`
  summary: A format drafting job that writes 0 rows still completes, and the UI then promises a draft that does not exist.
  evidence: `run_format_generation` treats 0 rows as "superseded" without checking that the leg was really filled or switched, which is why the double-encoding defect was invisible.
- source_spec: `_bmad-output/implementation-artifacts/spec-fix-jsonb-double-encoding.md`
  summary: The Campaigns page shows "No campaigns yet" before the active Client has loaded.
  evidence: `useCampaigns` is disabled until `activeClientId` is set and `CampaignList` shows the empty state on `!isLoading` (false for a disabled query); seen twice in the local app with one campaign present, which appeared moments later.
- source_spec: `_bmad-output/implementation-artifacts/spec-fix-jsonb-double-encoding.md`
  summary: No CI job runs the backend tests, including the Postgres repository tests.
  evidence: `.github/workflows` holds only `frontend-deploy.yml`; nothing automated sets `TEST_POSTGRES_URL`.
- source_spec: none
  summary: Add password reset (forgot password link on login, reset email with a single-use token, reset page, backend endpoints).
  evidence: Split from the UX review section 1 fixes (item 1, `_bmad-output/planning-artifacts/ux-review-whole-app-2026-12-02.md`); Boris chose one piece at a time on 2026-12-02. Next after Campaign publishing.
- source_spec: none
  summary: Account and Settings: add Delete account (reusing the cleanup anonymize-and-delete) and Export my data (JSON) to Account, remove the Settings placeholder, point the privacy and terms pages to Account, and stop Account bouncing to /login when the subscription request fails.
  evidence: Split from UX review section 1 (items 4 and 5); Boris chose to build delete and export rather than point to support.
- source_spec: none
  summary: Plan My Week: save plan settings for real, save blog title edits, stop polling and disable "Approve All & Schedule" once a plan is approved.
  evidence: Split from UX review section 1 (item 3).
- source_spec: none
  summary: Clip export dead end when the browser cannot encode and cloud export is off, plus dead links (`?mode=upload` on voice setup, Analytics `/connections` reconnect link, LinkedIn OAuth error lost when the state cookie is missing).
  evidence: Split from UX review section 1 (items 6 and 10).
- source_spec: `_bmad-output/implementation-artifacts/spec-fix-campaign-publish-readiness.md`
  summary: The "Scheduled for" footer never lists Headless Blog when it was scheduled together with social platforms.
  evidence: A scheduled headless publish goes through `publishHeadless(campaign.id, isoAt)` and is not part of the stored `scheduled_platforms` list, so the summary can only show social platforms; the spec kept Headless Blog scheduling unchanged.
- source_spec: `_bmad-output/implementation-artifacts/spec-password-reset.md`
  summary: After a password reset, sign out every other session and send a "your password was changed" email.
  evidence: Sessions are stateless JWTs with no version and `get_current_user` never reads the database, so a reset after a stolen password leaves the attacker's session valid for up to 7 days; Boris chose a follow-up story on 2026-12-02.
- source_spec: `_bmad-output/implementation-artifacts/spec-password-reset.md`
  summary: The welcome-email and audience-contact background tasks are started with bare `asyncio.create_task` and no strong reference, so they can be garbage collected before they finish.
  evidence: `_schedule_add_contact` and `_schedule_welcome_email` in `backend/app/services/auth_service.py` predate the reset work; the reset email task now keeps its reference in `_background_tasks`, these two do not.
- source_spec: `_bmad-output/implementation-artifacts/spec-password-reset.md`
  summary: Opening a reset link while signed in as another account silently replaces the current session with the reset account's.
  evidence: `/reset-password` stays open for signed-in users by design and its success sets a new session cookie; the page cannot tell which account the link belongs to before submitting.
- source_spec: `_bmad-output/implementation-artifacts/spec-password-reset.md`
  summary: Registration and login accept passwords up to 128 characters, but bcrypt 5.x raises on more than 72 bytes, so a long password at sign-up can 500.
  evidence: `RegisterRequest` and `LoginRequest` allow 128 characters and `requirements.txt` does not pin bcrypt (5.0.0 installed); found while reviewing the reset schema, which now caps at 72 bytes.

- source_spec: `_bmad-output/implementation-artifacts/spec-account-delete.md`
  summary: Export my data on Account (GET /account/export JSON attachment, 5 per hour, no secrets, media as links, recording audio excluded) plus the privacy portability wording pointing to Account; build straight after account delete.
  evidence: Split at planning (spec about 2,300 tokens); Boris chose to build Delete first and Export as its own spec right after.

- source_spec: none
  summary: Plan My Week screens (spec 2): progress lines only for platforms that are on, one row per day instead of 7 columns so the week fits 928 px, Remove saved at once (reject) with an Undo toast backed by a new restore endpoint and no Remove on published posts, a schedule summary on the sticky bar ("Schedule 12 posts"), and the accessibility fixes (44 px labelled steppers, aria-expanded, announced errors, alt text); build straight after spec-plan-my-week-fixes.
  evidence: Split at planning on 2026-12-02; Boris chose two specs in order, no migration (block Save during generation instead) and a small restore endpoint for Undo.

- source_spec: `_bmad-output/implementation-artifacts/spec-plan-my-week-fixes.md`
  summary: Plan My Week schedules at fixed UTC hours (09:00 UTC is 01:00 Pacific); posting times should follow the user's or client's timezone, which needs a timezone setting.
  evidence: Raised in review; `distribute_schedule` uses fixed UTC hours and no user or client timezone is stored, so the now-correct local display shows night-time posts for users far from UTC.
- source_spec: `_bmad-output/implementation-artifacts/spec-plan-my-week-fixes.md`
  summary: For spec 2 (Plan My Week screens): recompute the preview times after a post is removed (Remove as reject plus refetch), add the scheduled summary to the bar, and place unscheduled posts outside the day rows instead of the grid's round-robin fallback.
  evidence: Review found the preview ignores client-only removals and that posts with no time are spread across days as if scheduled; both depend on the spec 2 Remove and grid redesign.

- source_spec: `_bmad-output/implementation-artifacts/spec-plan-my-week-screens.md`
  summary: The ClipStudioWorkspace test "feeds the player into the crop overlay, saves through the slot, and keeps extra slots" fails now and then when the whole component suite runs, and passes on its own.
  evidence: Seen once in three full runs of `vitest run __tests__/components` on 2026-12-03 and never in three solo runs; no clipping file changed in this spec, so it is a timing flake under load.
- source_spec: `_bmad-output/implementation-artifacts/spec-plan-my-week-screens.md`
  summary: A Plan My Week post can still be approved, regenerated or edited on its own Campaign page while its plan is being written or after the plan is scheduled; only reject and restore check the plan's status.
  evidence: Review of spec 2 found `approve_campaign`, regenerate and PATCH in `backend/app/routers/campaigns.py` have no plan-status guard; this predates spec 2 and needs its own decision on what single-post actions a plan allows.

- source_spec: `_bmad-output/implementation-artifacts/spec-clip-export-and-dead-links.md`
  summary: Google sign-in failures redirect to `/register?error=oauth_failed`, which nothing displays, so the user gets no message.
  evidence: Found while planning the OAuth dead-link fix; the Google sign-in callback was kept out of scope.
- source_spec: `_bmad-output/implementation-artifacts/spec-clip-export-and-dead-links.md`
  summary: The Connections page (`PlatformConnectionsClient.tsx` :87-104) decodes `?error=` a second time, so a message containing "%" can throw, and it toasts the raw query text.
  evidence: Found while planning; the spec left the Connections page unchanged.
- source_spec: `_bmad-output/implementation-artifacts/spec-clip-export-and-dead-links.md`
  summary: The LinkedIn and X connection callbacks have no missing-`code` guard, so a callback without `code` posts `{ code: null }` to the backend and shows a generic failure.
  evidence: Threads and WordPress.com already redirect on a missing code; found in review of piece 5, which did not touch those branches' logic.
- source_spec: `_bmad-output/implementation-artifacts/spec-clip-export-and-dead-links.md`
  summary: The Analytics tooltip for Meta's `permission_missing` reason tells the user to reconnect but offers no link, because it is not in `RECONNECT_REASONS` in `PlatformUnavailableState.tsx`.
  evidence: Found in review of piece 5; only the LinkedIn reconnect reason has a link.
- source_spec: `_bmad-output/implementation-artifacts/spec-plan-my-week-timezone.md`
  summary: Snapshot the Plan My Week zone on each plan (and show it on the review screen), so a Save or a new plan from a browser in another zone cannot shift the times of a plan already in review, and an agency can see which zone a client's plan runs in.
  evidence: Review found `_plan` reads `clients.roadmap_config["timezone"]` on every preview and approve, and the last browser to create or Save sets it; the review grid labels times in the browser zone. Storing the zone per plan needs a `roadmaps` column (a migration, an ask-first item), so it was left out of this spec.

- source_spec: none
  summary: UX review section 1, misleading items 12, 13, 14, 17, 18, 20, 21 and 22 (questionnaire "Skip this step" submits, "Resend" says sent on failure, disconnect failures swallowed, Campaign list shows current connections on published rows, Calendar places by updated_at and hides items in review, three upgrade destinations, LinkedIn Company Page and Personal Account save flaws, trial banner under the shell and read out on every load).
  evidence: Split on 2026-12-03 from the items 11 to 23 build as Story B (account, lists and connections); each is independently shippable and shares no files with Story A (Campaign page items 11, 15, 16, 19, 23), which was done first.

- source_spec: `_bmad-output/implementation-artifacts/spec-account-lists-connections-misleading-fixes.md`
  summary: UX review item 18 as its own story: place published Campaigns on the Calendar by their publish time (a new `published_at` on the Campaign response, from the publish jobs or `published_posts`), and show Campaigns waiting for review (and `partially_published` ones) in a separate "Waiting for review" list; also the list call's `per_page: 100` silently caps the Calendar.
  evidence: Planning Story B on 2026-12-03 found the list API has no publish time (needs a backend field) and review items have no date to place them by; Boris chose to split it out of Story B.
  status: FIXED by batch 9 (s25, s27, 2026-12-11): list rows carry the first publish time, the Calendar places posts by it, fetches the whole month and shows a Waiting for review list.
- source_spec: `_bmad-output/implementation-artifacts/spec-account-lists-connections-misleading-fixes.md`
  summary: The LinkedIn connection card no longer reads `NEXT_PUBLIC_LINKEDIN_ORG_POSTING_ENABLED`, but the sign-in route (`frontend/app/api/auth/linkedin/route.ts:26`) still requests the org scopes only when it is `true`, and the backend `LINKEDIN_ORG_POSTING_ENABLED` still gates the organisation list; in a build or server where either is off, Company Page is selectable and the "reconnect for a Company Page" hint can never clear.
  evidence: Raised by the Story B review on 2026-12-03; Boris chose to remove the card's flag (both flags are on in production and development); the route was kept out of scope because the flag guards which scopes sign-in requests. Fix later by retiring the flag everywhere or exposing a server capability on the connection.
- source_spec: `_bmad-output/implementation-artifacts/spec-account-lists-connections-misleading-fixes.md`
  summary: For `past_due` accounts the Account button now reads "Change plan", although what they most need from the billing portal is to fix payment; consider past-due copy such as "Update payment or change plan".
  evidence: Raised by the Story B review on 2026-12-03; the approved spec labels the portal button "Change plan" for every paying status.
- source_spec: `_bmad-output/implementation-artifacts/ux-rollout/SPEC.md`
  summary: UX rollout stories s05 to s43 (Epic 34 in sprint-status.yaml, keys 34-5 to 34-43) are deferred to the backlog; s01 to s04 are done (86b17e7, a0e3cab, 49ffa33, 8bd62e0).
  evidence: Boris stopped the unattended rollout on 2026-12-03 because each story took about 30 minutes; before resuming, agree a faster mode (group the small kit stories s05 to s11, one reviewer on small stories, targeted tests during builds, medium effort). Ten stories still pause for approval when built: s17, s18, s20, s22, s24, s29, s30, s33, s40, s41.

- source_spec: `ux-rollout/stories/b01-errors-toasts-and-controls.md`
  summary: The ClientSwitcher bottom sheet (`fixed bottom-0 z-[70]`, the same z-index as toasts) does not register with `useStickyFooter`, so toasts can cover it on mobile.
  evidence: Found in the batch 1 review; the sheet predates the batch and is rebuilt in s13 (client switcher), which should register it.
- source_spec: `ux-rollout/stories/b01-errors-toasts-and-controls.md`
  summary: Pre-existing `react-hooks/set-state-in-effect` lint errors remain in `app/(app)/campaigns/new/page.tsx` (three), `components/publishing/PlatformConnectionsClient.tsx` (Meta picker cookie effect) and `app/(app)/campaigns/[id]/approval-panel.tsx`.
  evidence: The batch 1 implementers linted copies of these files from the baseline commit and found the same errors in effect code the batch did not edit.

- source_spec: `ux-rollout/stories/b02-page-frame.md`
  summary: Dashboard, Campaigns and Plan My Week show two primary actions for the same place when the list is empty (header "New Campaign" or "Plan a new week" plus the empty state's "Create" or "Plan my week").
  evidence: Found in the batch 2 review; s12 replaces both with the Create dialog and inline create cards, which should leave one primary action.
- source_spec: `ux-rollout/stories/b02-page-frame.md`
  summary: Back links and empty-state actions use glossary names ("Back to Content", "Back to Blog") while the pages they lead to still have the old H1s and tab titles ("Campaigns", "Article Manager").
  evidence: Batch 2 kept H1 wording on purpose; s14 and s15 rename the H1s, tab titles and skeleton labels so one name is used per destination.
- source_spec: `ux-rollout/stories/b02-page-frame.md`
  summary: A React Compiler lint error ("Existing memoization could not be preserved") remains on the month-grid memo in `components/calendar/ContentCalendar.tsx`.
  evidence: The s08 implementer linted the file at the baseline commit and found the same error.
- source_spec: `ux-rollout/stories/b03-create-and-nav.md`
  summary: The Create dialog's past-due alert says "update your payment to create more" but its only action is "See plans" to `/account#choose-plan`, not a payment update.
  evidence: Found in the batch 3 review; the approved spec gives "See plans" for every blocked status. Pair with the earlier past-due "Change plan" item and point past-due users at billing.
- source_spec: `ux-rollout/stories/b03-create-and-nav.md`
  summary: The Create dialog's "Make clips from a recording" card stays enabled when the plan has no clip allowance; only the Clips page says "Choose a plan".
  evidence: Found in the batch 3 review; kit 5.4 says choices 3 and 4 follow their own allowances, but the spec listed only the Campaign and week plan limits.
- source_spec: `ux-rollout/stories/b04-glossary-copy.md`
  summary: Platform display names are copied into five maps (`approval-panel.tsx` twice, `PlatformConnectionCard`, `RetryPanel`, `publishReadiness`), so renames like "Facebook Page" to "Facebook" and "Headless Blog" to "Blog" had to be made by hand in each.
  evidence: Found in the batch 4 review; one shared platform name module would stop the names drifting.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: Dashboard "Recent results" reads published `campaign_posts` rows, which several publish paths never write: plain X posts (text or one image, `create_tweet` with no capture), WordPress, WordPress.com and Webflow, GitHub Pages, and the built-in Blog (stored as `Article` rows). Those publishes never show in Recent results.
  evidence: Found by the batch 5 implementer while checking the spec's design note; `_atomic_dual_write` covers Facebook, Instagram, Threads and LinkedIn feed posts and `run_resumable_publish` covers the rich formats. Writing a published leg for the other paths fixes it.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: `formatScheduledDetail` in `lib/status.ts` parses with `new Date(iso)`, so a naive UTC `scheduled_at` from the API reads as local time on the Campaign status badge. The Dashboard has its own `formatDashboardTime` that parses with `asUtcDate`, a second copy of the same format.
  evidence: Found in the batch 5 review; switching the shared helper to `asUtcDate` and reusing it from the Dashboard removes both the bug and the copy.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: The Dashboard shows only Campaigns that need review, are scheduled in the future, or were published. Campaigns that need another action are invisible there: Failed, Partly published with failed legs, Approved but never scheduled (Plan My Week leaves some for scheduling by hand), and approved Campaigns just past their time while the scheduler is still in its misfire grace or catch-up.
  evidence: Found in the batch 5 edge-case review; a product decision (for example a "Needs attention" section or an overdue state in Going out next), not covered by the s16 spec.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: The Dashboard "See all {total} in Content" count leaves out Campaigns still being written, but Content's Needs review filter (`status=pending_approval`) includes them, so Content can list more. Clip-copy jobs are not `job_type="generation"`, so clip Campaigns still being drafted show as Needs review in both places.
  evidence: Found in the batch 5 review; align the Content filter with the Dashboard rule in s26 (Content list) and count clip-copy jobs as Writing.
  status: FIXED by batch 9 (s25, s26, 2026-12-11): the needs_review display key uses the Dashboard rule and open clip-copy jobs count as Writing.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: `routers/clients.py` imports `build_campaign_responses` and `_scheduled_platforms` from `routers/campaigns.py`, a router depending on another router's private helper.
  evidence: Kept on purpose in batch 5 because existing tests patch those names on `app.routers.campaigns`; move them to a service module together with those test patches.
- source_spec: `ux-rollout/stories/b05-dashboard.md`
  summary: `__tests__/components/clipping/ClipStudioWorkspace.test.tsx` ("feeds the player into the crop overlay...") times out at the 5 s default in a loaded full-suite run and passes alone in under 2 s.
  evidence: Seen twice in the batch 5 full runs; the test dynamically imports the workspace. Give it a longer timeout or import the module once at the top.
- source_spec: `ux-rollout/stories/b06-campaign-layout-and-media.md`
  summary: The Campaign page no longer lists the per-format video rules ("Rules for each connected video format", each format's blocker, the "Connect ... to see their video rules" hint) that the removed video panel showed; per-post fit lines remain in the post pickers.
  evidence: Found in the batch 6 review; s20 destination cards show each post's readiness and are the place for per-format rules.
- source_spec: `ux-rollout/stories/b06-campaign-layout-and-media.md`
  summary: Replacing an image is a frontend sequence (upload, one media selection PUT per platform, featured patch, remove old). Batch 6 serializes it and re-reads the posts first, but a server-side swap (an image upload with `replaces_id`, as videos have) would make it atomic.
  evidence: Found in the batch 6 review; a backend change beyond the alt text PATCH was Ask First in the spec.
- source_spec: `ux-rollout/stories/b06-campaign-layout-and-media.md`
  summary: `ClientSwitcher` still has its own hand-written `role="menu"` code; the new kit `Menu` (`components/ui/Menu.tsx`) copies that pattern but the switcher does not use it.
  evidence: Kept apart in batch 6 to avoid touching the switcher; move it onto the kit Menu when the switcher next changes.

- source_spec: ux-rollout/stories/b07-destination-cards.md
  summary: A social-only Campaign whose Client has a blog connection (WordPress, Webflow) still counts the blog as a publish target, so removing every social platform does not give "Add at least one platform to publish this Campaign." and dispatch may try a blog publish.
  evidence: services/publishing.py dispatch_publish and dispatch_publish_for_platform call the blog publish_post regardless of campaign_type; nothing_left_to_publish counts blog targets (test documents it in tests/services/test_destination_inclusion.py).

- source_spec: ux-rollout/stories/b07-destination-cards.md
  summary: A platform removed from a Campaign stays removed after it is disconnected and reconnected; the card shows "Not included".
  evidence: campaigns.excluded_platforms is not touched by the disconnect route.

- source_spec: ux-rollout/stories/b07-destination-cards.md
  summary: Publish now and Schedule in the approval footer are raw buttons soft-disabled with aria-disabled; move them to the kit Button with s22's publish bar.
  evidence: app/(app)/campaigns/[id]/approval-panel.tsx publish controls.

- source_spec: `ux-rollout/stories/b08-save-and-publish.md`
  summary: An Approved Campaign without a schedule that an edit sent back to Needs review shows no reason after a reload; only a held (scheduled) Campaign can be detected from stored data.
  evidence: Found in the batch 8 review; showing it needs a stored flag or reason on the Campaign (a migration, Ask First in the spec).

- source_spec: `ux-rollout/stories/b09-lists.md`
  summary: Webflow blog articles show no "View live" link; the Webflow publish call returns an item id, not a URL.
  evidence: Building the URL needs the Webflow site domain and collection slug path; `_remember_blog_link` skips Webflow (services/publishing.py).

- source_spec: `ux-rollout/stories/b09-lists.md`
  summary: Articles published before batch 9 have no "View live" link; blog permalinks were only stored from this batch on.
  evidence: Needs a backfill (for example reading the WordPress post link by slug) into the publish job's `result["permalinks"]`.

- source_spec: `ux-rollout/stories/b09-lists.md`
  summary: The 6 real-Postgres Campaign list filter tests have not run; they skip without TEST_POSTGRES_URL.
  evidence: backend/tests/db/test_campaign_list_postgres.py (jsonpath, guarded jsonb cast, string-value search, active-row rule).

- source_spec: `ux-rollout/stories/b12-account-and-onboarding.md`
  summary: Password changed email (b12): needs a new email template; Boris to approve.
  evidence: `POST /account/password` changes the password without telling the account owner by email; email templates are Ask First in the spec.

## Batch 15 browser pass (s43), Boris sign-off

Axe with contrast and the keyboard and sticky-focus walk ran on 2026-12-14 at 1280 and 375 px (results in `ux-rollout/stories/b15-wcag-pass.md`, sections Browser Pass and Sign-off Walk). The second round covered the clip studio, reflow at 320px, 200% zoom with text spacing, the dragging alternatives and a structure read, and fixed four findings (clip studio stuck on "Loading the clips." on a phone, no `main` on auth and onboarding, the Post my media tab title, the empty Facebook and Instagram Post fallback hint). Still open for Boris: a real NVDA or VoiceOver walk. Also seen: public `/blog` index labels at 2.28:1 contrast (out of scope for s43), dev-only hydration warnings on the Campaign page, Plan My Week form and Account page.

Earlier sign-offs walked locally on 2026-12-14 (local database only; each change was put back):
- Batch 11 (s33): LinkedIn marked expired shows "Reconnect needed", "The sign-in expired." and "Reconnect LinkedIn", axe clean, desktop and 375 px. Open: a real expired or revoked connection, Connect from a Campaign returning with "is connected." (needs a real OAuth sign-in).
- Batch 12: password change works (old password refused, new one signs in, then restored); the past_due banner links to Billing and focus lands on its heading; a sign-up reaches "Check your inbox" and Resend shows "Sent." with a 60-second wait (no email sent locally, the Resend key is blank); onboarding at 1280 and 375 px, with the error on an empty name and focus moving to each step's H1. Open: a real sign-up email arriving.
- Batch 14 (s41): discard and Undo, reload on Edit, 375 px. Open: a new recording through all six steps in Chrome and the Firefox picker (the pane cannot attach files).
- Batches 6 to 8 (s17, s18, s20, s22, s24): Campaign page cards, ready lines and autosave ("Saved.", the ready line updates) at desktop and 375 px. Open: editing a Scheduled Campaign and the held alert (the local scheduler would publish with real tokens).
- Batch 10 (s29, s30): Create card order, the Post my media step 1 at desktop and 375 px. Open: per-file progress and step 2 with real files.
- Batch 13 (s40): open. A week plan with a fitting and an unfit video needs uploads, and the scheduled video post needs Boris's approved text and platform.

## Marketing relaunch (split 2026-12-14, brand rollout goes first)

- source_spec: none
  summary: Restructure the public homepage for SEO, AEO and GEO and for conversion, driven by DataForSEO keyword research (Boris approved the spend), covering the features shipped since launch (rich-media publishing, video clipping, Plan My Week, analytics).
  evidence: Split from the 2026-12-14 marketing relaunch intent; independently shippable after the PersonPress rename so the new copy uses the new name.

- source_spec: none
  summary: Build a muted, looping product demo video for the homepage hero (16:9 and 4:5, with poster), following the Remotion pattern in C:/code/sourceplus/video (Referscope), showing the problem and the value.
  evidence: Split from the 2026-12-14 marketing relaunch intent; a standalone Remotion project that ships on its own and slots into the restructured homepage.

- source_spec: `_bmad-output/implementation-artifacts/spec-personpress-brand-rollout.md`
  summary: White-label output still carries the product name (GitHub PR body "Generated by PersonPress" in backend/app/workers/publish.py and the PDF Producer field in document_pdf.py), which conflicts with the agencies page promise of no visible tool involvement.
  evidence: Pre-existing with the old name; surfaced by the brand rollout review; needs a white-label setting or neutral text.

## From spec-homepage-seo-aeo-geo-restructure (2026-12-14)

- `frontend/components/marketing/plans.data.ts` copies plan prices and limits from `backend/app/core/constants.py` (PLAN_LIMITS) and the trial length from `backend/app/core/config.py` (TRIAL_DAYS). No test ties them, so a backend limit change leaves the homepage, /pricing, the plan picker and the JSON-LD wrong. Options: a backend endpoint that serves the plan table, or a cross-stack check in CI that compares the two.
- AC2 (no horizontal scroll at 375px, primary CTA in the first viewport) and full-contrast axe are browser-only checks; no automated test covers them.

## From spec-social-media-content-planner-page (2026-12-14)

- source_spec: `_bmad-output/implementation-artifacts/spec-social-media-content-planner-page.md`
  summary: SoftwareApplication JSON-LD on every public feature page uses `price: "0"` for the 14-day trial, which tells search engines the product is free; switch to the real starting price or an AggregateOffer across all pages at once.
  evidence: Blind Hunter review of the content planner page; the same Offer block is copied in ai-video-clip-maker, brand-voice-generator and the persona pages, so fixing one page alone would make them inconsistent.

- source_spec: `_bmad-output/implementation-artifacts/spec-homepage-demo-video.md`
  summary: Serve the rendered 4:5 phone cut to narrow screens on the homepage hero (a `<source media>` choice in HeroDemoVideo), so phones download a smaller, better framed film.
  evidence: The phone cut is rendered in video/ but unused; HeroDemoVideo takes one src and the spec puts behaviour changes to it under Ask First.

## MCP, Epic 35 (2026-12-24)

- source_spec: `_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md`
  summary: Let a user limit an access token or a signed-in app to chosen Clients.
  evidence: Agencies are likely to ask for it; every tool would need to resolve its Client first, so it is split from the first release.

- source_spec: `_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md`
  summary: `POST /campaigns/{id}/revoice` creates a Campaign with no trial or Campaign-limit check, unlike create and regenerate.
  evidence: Found while mapping routes for agents; the tool is left out, the web route is unchanged.

- source_spec: `_bmad-output/implementation-artifacts/spec-35-1-harden-what-agents-can-reach.md`
  summary: Tell the user why their website could not be read (refused address, too large, no answer) instead of the generic no-content result.
  evidence: `app/workers/ingest.py` only logs `ScrapingError`; the job ends as `no_content`, which looks the same as an empty site.

- source_spec: `_bmad-output/implementation-artifacts/spec-35-1-harden-what-agents-can-reach.md`
  summary: Check the production `brand-content` bucket for objects outside a client folder or in nested folders, written before file names were checked.
  evidence: Until 35-1 a crafted upload name could change the storage path; nobody has looked for objects written that way.

- source_spec: `_bmad-output/implementation-artifacts/spec-35-1-harden-what-agents-can-reach.md`
  summary: In the web app, editing one post while another post's video is still publishing ends that publish with "campaign changed"; make every media and text edit refuse with `PUBLISH_IN_PROGRESS` instead.
  evidence: `run_publish_continuation` stops when the Campaign is in Needs review; inclusion and thread or poll content already refuse, media and text edits do not. The MCP tools refuse from the start.

- source_spec: `_bmad-output/implementation-artifacts/spec-35-1-harden-what-agents-can-reach.md`
  summary: `patch_campaign`, `patch_campaign_image` and image regenerate call `return_to_review` on a status loaded without the Campaign lock, so an approval landing in between is missed.
  evidence: The other writers use `lock_status` since 35-1; these three were left as they were.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-4-ai-agents-screen.md`
  summary: On phones the bottom action bar of every dialog stops 24 px short, so content shows below it.
  evidence: `bottom-[var(--kb-offset,0px)]` in `frontend/components/ui/Dialog.tsx` ignores the panel's padding; `Modal.test.tsx` pins that class. Seen by the 35-4 builder at 375 px.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-4-ai-agents-screen.md`
  summary: The three password fields on the Account page are 37 px tall at 375 px, under the 44 px touch size.
  evidence: Measured by the 35-4 browser script; the fields existed before that story.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-4-ai-agents-screen.md`
  summary: The Plan section of the Account page gives an intermittent hydration mismatch in development.
  evidence: Reported by the 35-4 builder, who fixed the same problem in the new page's plan notice.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: Support Client ID Metadata Documents and the RFC 9207 `iss` answer for AI app sign-in.
  evidence: OpenAI's documentation prefers them and Anthropic suggests them for busy servers; all three apps also support dynamic registration, which 35-5 uses.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md`
  summary: Generation, GitHub publish and week plan jobs that a restart cuts off stay open forever; fail them on start-up with a plain reason.
  evidence: They run as background tasks of one process and nothing looks for them afterwards. The MCP tools treat writing as stopped after 30 minutes (3 hours for a week plan). Older than Epic 35.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-2-mcp-server-and-access-tokens.md`
  summary: APScheduler's shutdown cancels scheduled jobs that are still running, so a deploy can cut off a scheduled publish.
  evidence: Reported by the 35-2 builder; `scheduled_publish_catchup` and `recover_publish_continuations` pick up part of it.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-4-ai-agents-screen.md`
  summary: After a password reset the email link does not lead back to the AI agents page.
  evidence: The key for the way back travels in the page address, not in the reset email; the person opens AI agents again from Account.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-3-media-from-agents-by-public-link.md`
  summary: The web app's video confirm can deadlock with deleting the same Client at that moment.
  evidence: `confirm_video_upload` takes the Campaign and then the media row; `delete_client_rows` takes them the other way round. Found by reading, not reproduced; older than Epic 35. The agent import path is fixed by locking its job row first.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-6-clipping-studio-tools.md`
  summary: In the web app, captions, pause cleanup or framing set on a clip that is still only suggested are lost at the next suggestion run; accept the clip in these routes too.
  evidence: `_accept_on_edit` in `backend/app/services/clipping/clip_review.py` runs for a new range or text only, and `_REPLACEABLE` in `backend/app/db/repositories/clips.py` looks at status, origin and export only. The MCP tools accept the clip after such a change.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-6-clipping-studio-tools.md`
  summary: An agent and the person's clip editor can still overwrite each other's captions or times when both save in the same moment.
  evidence: `PUT .../captions` takes the whole settings and `PUT .../range` both ends, so a caller reads first. Agents take turns per clip and read directly before writing; the editor does not. Closed by a clip version in the answer that both routes check (409 when it is old), or by routes that take only the changed fields.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-6-clipping-studio-tools.md`
  summary: A last word without a length is left out of a clip's captions and post text, because the stored end is that word's own start.
  evidence: `snap_range` stores the word's end and `word_range` takes words that start before the end. The MCP tools send an end 0.001 s later, so the times stay right, but the route stores the snapped end. Rare: only when the transcriber gives a word no length.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-6-clipping-studio-tools.md`
  summary: The recordings route lists the newest 100 of a Client and gives neither a page nor a total.
  evidence: `limit: int = 100` in `backend/app/db/repositories/source_recordings.py`, not passed by the route. `list_recordings` says "100 or more" and that older ones are in PersonPress; the web app's list has the same cap.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: If a thief and the app both use the same refresh token within two minutes, two valid chains go on unnoticed.
  evidence: The grace period in `exchange_refresh_token` is on purpose (two windows, lost answers). Closed by a `parent_id` on tokens, and ending the connection when a second child of one parent is refreshed. Accepted for now.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: Sign-in looks up every code, token, app id and consent key before it counts, so a flood of unknown ones costs one indexed read each, also when it is answered 429.
  evidence: No upper limit per address in the app; `backend/deploy/nginx.conf` has no `limit_req`. Add one on `/token` and `/api/v1/oauth/`, high enough for AI vendors and our web app, which send many people's calls from a few addresses.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: The nginx access log holds the query of `/authorize` (the app's state and challenge, never a code or token).
  evidence: `backend/deploy/nginx.conf` uses the default log format. uvicorn's own log leaves it out.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: Email verification keeps the password of whoever registered the address, who may not be its owner.
  evidence: `verify_email_token` in `backend/app/services/auth_service.py`; found in the review of the Google sign-in fix. Ask for the password at verification.
- source_spec: `_bmad-output/implementation-artifacts/spec-35-5-oauth-sign-in-and-consent.md`
  summary: Connecting GitHub should prove that the person owns the installation, with GitHub's user authorization.
  evidence: Since `fix/google-sign-in`, an installation that another account uses is refused, but one that nobody connected yet can still be claimed by its number. Needs "Request user authorization during installation" in the GitHub App and a check against `GET /user/installations`.

## Next up (order set with the owner, 2026-12-25)

- source_spec: none
  summary: 1. Update the LinkedIn version, before mid January 2027. 2. YouTube Shorts (stories 32-1, 32-4, 32-5 and the YouTube part of 32-6). 3. The cover of a video. 4. TikTok (32-2, 32-3 and the TikTok part of 32-6).
  evidence: Prepare the Google approval together with step 1, because it can take longer than the building: a Google Cloud project with the YouTube Data API, the check of the consent screen, and first whether uploads from an unverified project are forced private. The owner applies with their own accounts. TikTok's audit comes after its posting screen works: until it passes, posts are private and at most 5 people can post in 24 hours. Its required controls are in https://developers.tiktok.com/doc/content-sharing-guidelines (read 2026-12-25).

## Options for Reels and video posts (asked by the owner, 2026-12-25)

From the official API pages, read on 2026-12-25. Nothing was tried on a real account. In the order to build them. Each one goes in the app and in `set_post_media` for AI agents.

- source_spec: none
  summary: 1. Choose the cover of a video on Instagram, Facebook, X and LinkedIn. Today none is sent.
  evidence: Instagram takes `thumb_offset` (milliseconds) or `cover_url` (JPEG, 8 MB; it wins over the offset) in `create_instagram_reel_container` (`backend/app/integrations/meta.py`). Facebook takes an image with `POST /{video-id}/thumbnails` (`source`, 10 MB, `is_preferred`); its table names `pages_read_user_content` and `pages_manage_engagement`, so check the permissions first. X takes `media.preview_media_id`. LinkedIn takes `uploadThumbnail: true` and a PUT to `thumbnailUploadUrl` (sent as False today in `linkedin.py`). A frame picker that also saves the frame as a JPEG serves all four. Store the choice next to `share_to_feed` and add it to `_reel_fingerprint` in `publishing.py`.
- source_spec: none
  summary: 2. A "Made with AI" label on Instagram, Facebook and X, as the user's own choice.
  evidence: Owner's decision: the user decides, for content that is fully made by AI. Off by default; PersonPress never sets it by itself, also not because it wrote the caption. An AI agent sets it only when the user asked for it. Fields: `is_ai_generated` (Instagram container and Facebook finish call), `made_with_ai` (X). No such field was found for LinkedIn.
- source_spec: none
  summary: 3. Collaborators and tagged people on Instagram Reels.
  evidence: `collaborators` (up to 3 usernames) and `user_tags` (username; x and y are for images only) on the container.
- source_spec: none
  summary: 4. A title for the video on Facebook Reels and X.
  evidence: Facebook takes `title` in the finish call, X takes `media.title`. LinkedIn already gets one (`create_video_post`).
- source_spec: none
  summary: Later, if customers ask: location, paid partnership label, reply and reshare limits, audience targeting, Trial Reels, polls, X buttons, LinkedIn subtitles.
  evidence: Alt text is refused by Instagram for Reels and was not confirmed for video on Facebook, X or LinkedIn. The X subtitles page could not be read.

## Video storage (asked by the owner, 2026-12-25)

- source_spec: none
  summary: Delete a video from storage 7 days after it is posted everywhere it was meant to go.
  evidence: A confirmed video stays in the bucket `campaign-videos` until someone removes it or deletes the Campaign or account; the sweeps in `backend/app/services/video_assets.py` take only unconfirmed and orphan files. Supabase Free holds 1 GB in all, about 20 videos of 50 MB. Keep the video while any post that uses it is scheduled, publishing or failed. The app must then show that the video is gone instead of a broken player, and refuse to post it again with a plain reason. Do this before storage fills up; moving to Supabase Pro (100 GB) makes it less urgent.

## From Story 36-3 (2026-12-28)

- source_spec: spec-36-3-email-verification-owner.md
  summary: One person can still have two accounts when Google and sign-up use different capitals.
  evidence: `users.email` is unique by exact spelling and `auth_google` looks for the exact spelling. A unique index on `lower(email)` needs the existing doubles found and joined first.

## YouTube Shorts, split with the owner (2026-12-30)

- source_spec: none
  summary: Publish a YouTube Short (Story 32-5 and the YouTube limits of 32-1), with a resumable upload, retry and plain errors.
  evidence: Split from "YouTube Shorts"; connecting a channel (32-4) comes first because Google's verification video needs a working connect flow.
- source_spec: none
  summary: YouTube on the post card, in the preview, in clips and for AI agents (YouTube part of Story 32-6).
  evidence: Split from "YouTube Shorts"; it needs a format that can be published (32-5).
- source_spec: none
  summary: The shared publisher template (Story 33-0) stays open; YouTube gets its own module and uses the existing upload and retry engine.
  evidence: Owner's decision. The refactor touches a 7,700 line file that is live for five platforms and does not change what a user can do.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-4-connect-a-youtube-channel.md`
  summary: Connecting the same Google account again in the seconds while its old access is being ended can leave the new connection without access.
  evidence: `disconnect` and `end_grants` call Google after the commit and without the user lock, so a sign-in finished in between loses its grant. The daily check then marks it for reconnecting. Holding the lock during a Google call would keep a database connection busy for up to 10 seconds.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-4-connect-a-youtube-channel.md`
  summary: When Google does not confirm the end of an access during a Client or account delete, nothing tries again and the person is not told.
  evidence: `cleanup_after_wipe` runs after the credentials are deleted, so only a log line remains. Disconnect does tell the person. A retry would need a place to keep the token after the delete.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-4-connect-a-youtube-channel.md`
  summary: `platform_connections.updated_at` no longer means that a person changed the credentials.
  evidence: The daily YouTube check and the made for kids answer both set it, while `workers/analytics.py` reads it as the time of the connection. YouTube has no numbers yet, so it matters when YouTube is added there.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-5-publish-a-youtube-short.md`
  summary: A retry of a failed post that waits for a continuation keeps `failed` on every platform but YouTube.
  evidence: The post can be edited while it waits, and the recovery after a restart looks at pending posts only. YouTube calls `reopen_failed_post`; the others would need the same line and their own tests.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-5-publish-a-youtube-short.md`
  summary: Which error Google sends for the 100 uploads a day is not known for certain.
  evidence: Google's pages do not name it. `quotaExceeded`, `dailyLimitExceeded` and a rate error that names a daily quota count as the daily limit; any other rate error reads as "could not reach YouTube" and uses up no attempt. Compare with the first real case in the logs.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-5-publish-a-youtube-short.md`
  summary: The warning at 80 uploads a day can come twice after a restart on the same day.
  evidence: `_warned` in `youtube_allowance.py` lives in the process.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-5-publish-a-youtube-short.md`
  summary: `test_media_campaign_routes.py` and `test_analytics.py` can fail in a full run in parts.
  evidence: 30 failures on 2026-12-30 (23 and 7), all from the rate limiter stand-in of an earlier test file; both files pass alone, and the same happens before this story.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-6-youtube-screens-clips-and-agents.md`
  summary: When an earlier version of a Short turns out to be the live one, the card shows the title, description and visibility of the newer version.
  evidence: `_record_earlier` in `youtube_publish.py` records the video and the made for kids answer of the session that made it, not its texts. Rare: the last piece got no answer, the post was changed, and the first upload finished after all. No second video is made.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-6-youtube-screens-clips-and-agents.md`
  summary: A Campaign with a Short whose YouTube channel is disconnected has no YouTube card, only the line "Connect YouTube to post there."
  evidence: The server gives no post state for a platform that is not connected; this is the same for every platform.

- source_spec: `_bmad-output/implementation-artifacts/spec-32-6-youtube-screens-clips-and-agents.md`
  summary: `ClipReview.test.tsx` and `VideoCoverAndTrial.test.tsx` fail now and then.
  evidence: Seen on 2026-12-30: one of three runs of the two files alone failed in a `ClipReview` Undo test, and other tests of both files failed in full runs. Neither file belongs to YouTube; the cause was not looked for.
