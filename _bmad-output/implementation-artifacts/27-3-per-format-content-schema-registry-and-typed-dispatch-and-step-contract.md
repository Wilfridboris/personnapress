---
title: 'Per-format content-schema registry and typed dispatch and step contract'
type: 'feature'
created: '2026-09-30'
status: 'done'
review_loop_iteration: 0
baseline_commit: '7035c9532ec36e63ce22a44bb80fa7e921a1f4d0'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-27-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-1-expand-migration-for-campaign_posts-and-media_items-with-backfill-and-dual-write.md'
  - '{project-root}/_bmad-output/implementation-artifacts/27-2-dual-write-integrity-and-drift-metric.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `CampaignPost.content` is an untyped JSONB `dict` (today an ad-hoc `{"text": ...}`), and `dispatch_publish` is a hardcoded per-platform if/elif chain where integration calls return bare strings and `post_format` is pinned to `"feed"`. There is no shared contract for what a format's content looks like, and no way to add a new format (poll, thread) without editing dispatcher internals. This blocks format-appropriate generation (27.7), validation (27.8), and the X poll/thread publish steps (27.9, 27.10).

**Approach:** Add two foundational, self-contained modules. (1) A single versioned content-schema registry: one Pydantic v2 model per Phase 1 format (`feed`, `thread`, `poll`) with validate-on-write and read-back helpers keyed by the canonical `PostFormat` enum. (2) A typed publish-dispatch contract: a `PublishStepResult` type, a `(platform, post_format)` step registry with register/resolve, and one reference integration step `(x, feed)` proving the contract. This is the foundation only: it does NOT rewire the live `dispatch_publish` if/elif (that migration is 27.5) and adds no new X publish behavior (poll/thread steps are 27.9/27.10).

## Boundaries & Constraints

**Always:**
- Content registry: new `backend/app/schemas/content_schemas.py`, Pydantic v2 (`BaseModel`, `field_validator`, `ConfigDict`) per `app/schemas/*.py`. Define exactly these Phase 1 shapes: `feed` = `text: str, caption: Optional[str]`; `thread` = `posts: list[{text: str}]`; `poll` = `question: str, options: list[str], duration_minutes: int`. Expose `CONTENT_SCHEMA_VERSION: int` and `CONTENT_SCHEMAS: dict[PostFormat, type[BaseModel]]` (import `PostFormat` from `app.db.repositories.models`). A field addition is a version bump plus a model edit, never an ad-hoc key on `content`.
- Content helpers: `validate_content(post_format, data) -> dict` (validate-on-write: parse through the model, return a JSONB-safe dict via `model_dump(mode="json")`) and `parse_content(post_format, data) -> BaseModel` (read-back through the same model). Both raise `UnsupportedFormatError` for a `PostFormat` with no registered schema; let Pydantic `ValidationError` propagate for shape violations.
- Typed dispatch: new `backend/app/services/publish_dispatch.py` defining `PublishStepResult` (frozen dataclass or Pydantic model) `{ref: str, extra: dict = {}}`; a `PublishStep` alias `Callable[..., Awaitable[PublishStepResult]]`; `STEP_REGISTRY: dict[tuple[str, PostFormat], PublishStep]`; `register_step(platform, post_format)`; and `resolve_step(platform, post_format) -> PublishStep` raising `StepNotRegisteredError` when absent. Keys are canonical values only (a `Platform` value string + a `PostFormat` member), never arbitrary raw strings.
- Register exactly one reference step `(x, feed)`: a thin async function calling `twitter_integration.create_tweet(access_token, text)` and returning `PublishStepResult(ref=<tweet_id>)`. Integration steps hit one external API, hold no orchestration/retry/state, never write `campaign_posts`.
- All new user-visible and log strings follow Paper Style: no em-dashes, no double-dashes, no emoji, no exclamation markers. No tokens or credentials in any log line.

**Ask First:**
- If satisfying an AC appears to require editing the live `dispatch_publish` / retry if/elif chain, or changing any existing integration function's return type, HALT and confirm scope before proceeding.

**Never:**
- Do NOT rewire `dispatch_publish` or `dispatch_publish_for_platform` to consume the registry, and do NOT change the bare-string return type of any existing function in `integrations/`. The orchestrator migration to the registry is Story 27.5.
- Do NOT implement pre-publish business validation with plain-language user messages (poll 2-to-4 options, duration bounds, per-post character limits) — that is Story 27.8. Phase 1 schema models enforce SHAPE and types only (plus basic non-empty structural integrity), not those user-facing rules.
- Do NOT add real X poll/thread API calls or their capture (27.9/27.10), `derive_campaign_status` (27.4), resume progress in `meta` (27.5), any migration or enum change, or any frontend change. Do NOT register formats beyond `feed`/`thread`/`poll` (reel/story/carousel/video/document arrive in Epics 28-29).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Validate feed on write | `PostFormat.feed`, `{"text": "hi", "caption": null}` | Returns JSONB-safe dict matching the feed model | N/A |
| Validate thread on write | `PostFormat.thread`, `{"posts": [{"text": "a"}, {"text": "b"}]}` | Returns normalized dict with ordered `posts` | N/A |
| Validate poll on write | `PostFormat.poll`, `{"question": "?", "options": ["a","b"], "duration_minutes": 60}` | Returns normalized poll dict | N/A |
| Read-back through model | Stored feed dict | `parse_content` returns the typed feed model instance | N/A |
| Shape violation | poll data missing `question` / wrong types | `validate_content` raises Pydantic `ValidationError` | Propagates to caller |
| Unregistered format schema | `PostFormat.reel`, any data | Raises `UnsupportedFormatError` | Clear message naming the format |
| Resolve reference step | `("x", PostFormat.feed)` | Returns the registered `(x, feed)` step callable | N/A |
| Reference step executes | step called with a mocked `create_tweet` returning `"123"` | Returns `PublishStepResult(ref="123", extra={})` | N/A |
| Resolve unregistered step | `("x", PostFormat.poll)` (no step yet) | Raises `StepNotRegisteredError` | Clear message naming (platform, format) |

</frozen-after-approval>

## Code Map

- `backend/app/db/repositories/models.py` -- `PostFormat` (51-59, registry keys import from here), `Platform` (25-35, canonical platform strings), `CampaignPostStatus` (pending/published/failed), `CampaignPost.content` (367-370, untyped JSONB) + `post_format` (354-366). DO NOT modify.
- `backend/app/schemas/article.py` -- Pydantic v2 reference: imports line 6, `model_config = ConfigDict(...)` line 68. `backend/app/schemas/publishing.py` -- `field_validator` usage (line 14); sibling location for the new module.
- `backend/app/integrations/twitter.py` -- `create_tweet(access_token, text) -> str` (57, bare tweet_id); `create_tweet_with_media -> str` (125). Reference step wraps `create_tweet`. DO NOT change signatures/returns.
- `backend/app/services/publishing.py` -- `dispatch_publish` (889) live if/elif, `post_format="feed"` hardcoded at the atomic dual-write (~229); `dispatch_publish_for_platform` retry sibling (~760-886). The 27.5 migration target; must NOT be rewired here.
- `backend/app/core/exceptions.py` -- `PlatformError` precedent; add `UnsupportedFormatError` / `StepNotRegisteredError` here or local to the new modules.
- NEW: `backend/app/schemas/content_schemas.py`, `backend/app/services/publish_dispatch.py`. Tests: add `backend/tests/test_content_schemas.py` and `backend/tests/services/test_publish_dispatch.py` (existing home, e.g. `test_campaign_post_dual_write.py`).

## Tasks & Acceptance

**Execution:**
- [x] `backend/app/schemas/content_schemas.py` -- add `CONTENT_SCHEMA_VERSION`, the `feed`/`thread`/`poll` Pydantic v2 models, the `CONTENT_SCHEMAS` registry keyed by `PostFormat`, `validate_content`, `parse_content`, and `UnsupportedFormatError` -- the single versioned content contract.
- [x] `backend/app/services/publish_dispatch.py` -- add `PublishStepResult`, `PublishStep` alias, `STEP_REGISTRY`, `register_step`, `resolve_step`, `StepNotRegisteredError`, and the reference `(x, feed)` thin step wrapping `twitter_integration.create_tweet` -- the typed dispatch + step contract.
- [x] `backend/tests/test_content_schemas.py` -- cover the content-registry I/O rows (feed/thread/poll validate + read-back, shape violation raises, unregistered format raises, version constant present, `validate_content` returns a plain JSONB-safe dict).
- [x] `backend/tests/services/test_publish_dispatch.py` -- cover the dispatch I/O rows (resolve reference step, reference step returns a typed `PublishStepResult` with a mocked `create_tweet`, resolve-unregistered raises, keys are canonical enum values).

**Acceptance Criteria:**
- Given the content-schema registry, when a producer calls `validate_content` for a `post_format`, then the content is validated against that format's Pydantic model and returned as a JSONB-safe dict, and a reader recovers the same typed model via `parse_content` through the same schema.
- Given the Phase 1 canonical shapes, when the registry is inspected, then `feed`/`thread`/`poll` are defined exactly as specified and a `CONTENT_SCHEMA_VERSION` constant exists so a field addition is a version bump rather than an ad-hoc key.
- Given the typed dispatch registry, when a publish step is resolved by `(platform, post_format)`, then it resolves only by canonical enum values, returns a callable that yields a typed `PublishStepResult {ref, extra}` (never a bare string/list/dict), and an unregistered pair raises a clear error.
- Given the reference `(x, feed)` step, when it runs, then it hits exactly one external API (`create_tweet`), writes nothing to `campaign_posts`, and holds no orchestration/retry/state.

## Design Notes

- Layering: raw API clients in `integrations/` keep returning bare strings (unchanged); the typed contract lives one layer up in the registered step adapter, which wraps the bare id into `PublishStepResult`. This satisfies "every integration step returns `PublishStepResult`" without touching existing integration signatures or the live dispatcher.
- Scope boundary vs 27.8: these models enforce SHAPE and types (plus basic non-empty integrity), not user-facing rules (poll 2-to-4 options, duration bounds, per-post character limits) which are 27.8's pre-publish framework. Shape-only here avoids two conflicting validation authorities.
- The reference `(x, feed)` step is the contract's proof and the template 27.9/27.10 mirror for `(x, poll)`/`(x, thread)`. It is intentionally not yet consumed by `dispatch_publish` (wiring `resolve_step` into the orchestrator is 27.5), which is why the battle-tested if/elif stays untouched to bound blast radius.

## Verification

**Commands:**
- `cd backend && python -m pytest tests/test_content_schemas.py tests/services/test_publish_dispatch.py` -- expected: all new tests pass.
- `cd backend && python -m pytest tests/` -- expected: no regression (no existing publishing/dual-write test changes behavior, since the live dispatcher is untouched).
- `cd backend && python -c "from app.schemas.content_schemas import CONTENT_SCHEMAS, validate_content; from app.services.publish_dispatch import resolve_step, PublishStepResult"` -- expected: imports succeed with no circular-import error.

## Suggested Review Order

**Content-schema registry (start here)**

- Entry point: the single versioned registry mapping each canonical `PostFormat` to its content model.
  [`content_schemas.py:110`](../../backend/app/schemas/content_schemas.py#L110)

- Validate-on-write: parse through the model, return a JSONB-safe dict; unregistered format raises.
  [`content_schemas.py:124`](../../backend/app/schemas/content_schemas.py#L124)

- The Phase 1 canonical shapes and their shape-only validators (business rules deferred to 27.8).
  [`content_schemas.py:82`](../../backend/app/schemas/content_schemas.py#L82)

- Version constant so a field addition is a bump, not an ad-hoc key.
  [`content_schemas.py:25`](../../backend/app/schemas/content_schemas.py#L25)

**Typed dispatch and step contract**

- The typed result every integration step returns, never a bare string/list/dict.
  [`publish_dispatch.py:21`](../../backend/app/services/publish_dispatch.py#L21)

- Register/resolve keyed by canonical enum values, with duplicate-registration guard and enum-or-value normalization.
  [`publish_dispatch.py:61`](../../backend/app/services/publish_dispatch.py#L61)

- Reference `(x, feed)` thin step: one external API, no orchestration/state, no `campaign_posts` write.
  [`publish_dispatch.py:93`](../../backend/app/services/publish_dispatch.py#L93)

**Tests (supporting)**

- Registry I/O: validate/parse round-trips, shape violations, unregistered-format boundary lock.
  [`test_content_schemas.py:1`](../../backend/tests/test_content_schemas.py#L1)

- Dispatch contract: resolve, typed result via mocked `create_tweet`, duplicate/enum-key hardening.
  [`test_publish_dispatch.py:1`](../../backend/tests/services/test_publish_dispatch.py#L1)
