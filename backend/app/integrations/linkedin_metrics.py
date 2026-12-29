"""LinkedIn post analytics integration (company-page org path + personal-profile member path).

Two branches, selected by the connection's stored `target`:
  - target == "organization" -> org path: organizationalEntityShareStatistics (Story 25.1)
  - target != "organization" -> member path: memberCreatorPostAnalytics (Story 25.2)

Org metric mapping (AD-A3):
  impressions  <- totalShareStatistics.impressionCount
  engagements  <- likeCount + commentCount + shareCount + clickCount
  likes        <- likeCount
  comments     <- commentCount
  shares       <- shareCount
  reach        <- uniqueImpressionsCount

Member metric mapping (AD-A3, Story 25.2):
  impressions  <- IMPRESSION
  engagements  <- REACTION + COMMENT + RESHARE + POST_SAVE + LINK_CLICKS (NULL-safe)
  likes        <- REACTION
  comments     <- COMMENT
  shares       <- RESHARE
  reach        <- MEMBERS_REACHED
  avg_watch_ms <- VIDEO_WATCH_TIME / VIDEO_PLAY, videos only (Story 36-5b)
  All member metric counts (incl. POST_SEND, FOLLOWER_GAINED_FROM_CONTENT,
  PROFILE_VIEW_FROM_CONTENT) are preserved in raw.memberCreatorPostAnalytics.

The names are in metric_table.py (LINKEDIN_PAGE, LINKEDIN_MEMBER, LINKEDIN_MEMBER_VIDEO).

Member endpoint: GET /rest/memberCreatorPostAnalytics
  q=entity
  entity=(share:urn%3Ali%3Ashare%3A{id})   for share URNs
  entity=(ugc:urn%3Ali%3AugcPost%3A{id})   for ugcPost URNs
  queryType={METRIC}   one metric per call — the finder returns a single metric type,
                       so a full snapshot fans out to one GET per metric (aggregation=TOTAL).
  aggregation=TOTAL    single lifetime data point per metric.
  Scope: r_member_postAnalytics. Gated by LINKEDIN_MEMBER_METRICS_ENABLED (default False).
  Response (li-lms-2026-08): elements[].count + flat elements[].metricType string.
  Videos: GET /rest/memberCreatorVideoAnalytics, same finder, scope and answer. Asked for
  `post_format='video'` only: LinkedIn answers 500 for a post without a video. It counts a
  play from 2 seconds on, and the watch time in milliseconds includes loops. Company pages
  would need `videoAnalytics` and a permission we do not have.

Stats endpoint: GET /rest/organizationalEntityShareStatistics
  q=organizationalEntity
  organizationalEntity=urn:li:organization:{org_id}
  shares=List(urn:li:share:{id})  or  ugcPosts=List(urn:li:ugcPost:{id})

One post, never the page (Story 36-5a):
  - Without `shares` or `ugcPosts` the answer is the total of the whole company
    page, so a post whose id is neither kind of URN is not asked for at all.
  - Each element about one post names it in its `share` or `ugcPost` field; an
    element without that name is the page's total. Only the element that names our
    post is read. Any other answer is stored with a reason and no numbers.
  - `ugcPosts` is documented, but reported to answer 403 ACCESS_DENIED for some
    pages. With the reporting permission granted that is `post_stats_unsupported`,
    so nobody is told to reconnect for it. A lost role on the page answers 403 too:
    when a share of the same batch is refused as well, it is `scope_missing`
    (`_settle_refusals`). A 400 is never about permission.
  - A post without any activity is left out of the answer, so an empty list is
    `no_data_yet`. Only other posts, or no JSON, is `unknown`, and logged.

X-Restli-Protocol-Version: 2.0.0
12-month rolling window; no pagination; no new packages.

Version header: the shared LINKEDIN_API_VERSION (linkedin_version.py), on both branches.
"""

import asyncio
import logging
import urllib.parse
from datetime import datetime, timezone
from typing import Collection, Optional

import httpx

from app.core.config import settings
from app.core.sentry import error_place
from app.integrations.linkedin_version import LINKEDIN_API_VERSION
from app.integrations.meta_metrics import MetricSnapshot  # reuse dataclass
from app.integrations.metric_table import (
    LINKEDIN_MEMBER, LINKEDIN_MEMBER_VIDEO, LINKEDIN_PAGE, NO_ANSWER, RATE_LIMITED, SERVER_ERROR, TEMPORARY,
    format_of, log_unreadable, refused, report_refused,
)

logger = logging.getLogger(__name__)

SUPPORTS_METRICS = True
platform = "linkedin"

_LI_BASE = "https://api.linkedin.com/rest"
_LI_HEADERS = {
    "LinkedIn-Version": LINKEDIN_API_VERSION,
    "X-Restli-Protocol-Version": "2.0.0",
}

# Machine-readable unavailability reason codes. Each has its text in REASONS in
# frontend/lib/postMetrics.ts (AC #9a).
_REASON_SCOPE_MISSING = "scope_missing"
_REASON_NO_DATA_YET = "no_data_yet"
_REASON_TOKEN_EXPIRED = "token_expired"
_REASON_UNKNOWN = "unknown"
_REASON_ORG_TOTAL_ONLY = "org_total_only"                # LinkedIn answered with the whole page's totals
_REASON_POST_STATS_UNSUPPORTED = "post_stats_unsupported"  # refused for this post, with the permission granted
# Member-path reason codes (Story 25.2). Same parity contract with the frontend.
_REASON_MEMBER_DISABLED = "member_metrics_disabled"      # feature flag off
_REASON_MEMBER_SCOPE_MISSING = "member_scope_missing"    # connection predates the scope grant
_REASON_CONSENT_REVOKED = "consent_revoked"              # scope present, LinkedIn denies analytics

# Reporting scope of organizationalEntityShareStatistics.
_ORG_SCOPE = "rw_organization_admin"

# The query parameter for each kind of post, and the field that names the post in the answer.
_ORG_POST_KINDS = {"urn:li:share:": ("shares", "share"), "urn:li:ugcPost:": ("ugcPosts", "ugcPost")}

# Member analytics scope (memberCreatorPostAnalytics). See frontend authorize URL.
_MEMBER_SCOPE = "r_member_postAnalytics"


async def fetch(
    posts: list,  # list[workers.analytics.DuePost]
    creds: dict,
    platform_arg: str,
) -> list[MetricSnapshot]:
    """Fetch analytics for a batch of LinkedIn posts (org or member path per connection target).

    Fault-isolated per item (AD-A10): one post failing is caught, logged to Sentry,
    and skipped. The sweep continues for all other posts. A rate limit ends the batch:
    the posts after it have no reading, so the next sweep asks for them again.
    Neither the credentials nor an exception, which can hold them, go into the log.
    5-second stagger between items to respect LinkedIn's rate-limit discipline.
    """
    results: list[MetricSnapshot] = []
    now = datetime.now(timezone.utc)

    async with httpx.AsyncClient(timeout=15.0) as client:
        for i, post in enumerate(posts):
            if i > 0:
                # LinkedIn rate-limit discipline: ~5s between outbound reads.
                await asyncio.sleep(5.0)
            try:
                snapshot = await _fetch_one(client, post, creds, now)
            except httpx.HTTPError as exc:
                logger.error("linkedin_metrics: no answer format=%s: %s", format_of(post), error_place(exc))
                snapshot = _unavailable(post, now, _REASON_UNKNOWN, {TEMPORARY: NO_ANSWER})
            except Exception as exc:
                logger.error("linkedin_metrics fetch error format=%s: %s", format_of(post), error_place(exc))
                continue
            results.append(snapshot)
            if snapshot.raw.get(TEMPORARY) == RATE_LIMITED:
                logger.warning(
                    "linkedin_metrics: LinkedIn limits our calls, %d post(s) wait for the next sweep",
                    len(posts) - i - 1)
                break
    _settle_refusals(posts, results, creds)
    return results


def _settle_refusals(posts: list, results: list[MetricSnapshot], creds: dict) -> None:
    """Tell a ugcPost that LinkedIn gives no numbers for from a page we may not read any more.

    Both are a 403 (``scope_missing`` until here). A share that was refused in the
    same batch shows that the page itself is closed to this connection.
    """
    if _ORG_SCOPE not in (creds.get("scopes") or ""):
        return
    urns = {post.id: getattr(post, "platform_post_id", "") or "" for post in posts}
    refused = [snap for snap in results if snap.unavailable_reason == _REASON_SCOPE_MISSING]
    if any(urns[snap.campaign_post_id].startswith("urn:li:share:") for snap in refused):
        return
    for snap in refused:
        snap.unavailable_reason = _REASON_POST_STATS_UNSUPPORTED


async def _fetch_one(
    client: httpx.AsyncClient,
    post,
    creds: dict,
    now: datetime,
) -> MetricSnapshot:
    """Fetch stats for a single LinkedIn published post.

    Credential shape (from linkedin_oauth_callback / _extract_linkedin_target):
      access_token, name, scopes, target, org_id, org_name

    Routing:
      - target != "organization" -> member path (Story 25.2), flag + scope gated
      - share or ugcPost URN      -> org stats of that one post
      - any other id              -> no call, reason ``unknown``
    """
    access_token: str = creds.get("access_token", "")
    org_id: Optional[str] = creds.get("org_id")
    target: str = creds.get("target", "personal")

    if target != "organization":
        # Personal-profile posts route to the member path (Story 25.2).
        return await _fetch_member_one(client, post, creds, now)

    post_urn: str = getattr(post, "platform_post_id", "") or ""
    kind = next((kind for prefix, kind in _ORG_POST_KINDS.items() if post_urn.startswith(prefix)), None)
    if kind is None:
        logger.info("linkedin_metrics: unroutable URN post=%s", post_urn)
        return _unavailable(post, now, _REASON_UNKNOWN, {})
    param, name_field = kind

    try:
        raw = await _fetch_org_stats(client, access_token, org_id, param, post_urn)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        body: dict = {}
        try:
            body = exc.response.json()
        except Exception:
            pass
        reason = _li_unavailable_reason(status, body if isinstance(body, dict) else {})
        if param == "ugcPosts" and status == 400:
            reason = _REASON_POST_STATS_UNSUPPORTED
        logger.info(
            "linkedin_metrics unavailable post=%s status=%s reason=%s",
            post_urn, status, reason,
        )
        return _unavailable(post, now, reason, _marked(body, _passing_trouble(status)))

    if raw.get("elements") == []:
        return _unavailable(post, now, _REASON_NO_DATA_YET, raw)
    elements = raw.get("elements")
    elements = [element for element in elements if isinstance(element, dict)] if isinstance(elements, list) else []
    ours = next((element for element in elements if element.get(name_field) == post_urn), None)
    if ours is not None:
        snapshot = _map_snapshot(post, raw, ours, now)
        if snapshot.unavailable_reason == _REASON_NO_DATA_YET and ours.get("totalShareStatistics"):
            # LinkedIn gives something about the post, but no number that can be read.
            log_unreadable("linkedin", format_of(post))
            snapshot.unavailable_reason = _REASON_UNKNOWN
        return snapshot
    if any(not element.get("share") and not element.get("ugcPost") for element in elements):
        return _unavailable(post, now, _REASON_ORG_TOTAL_ONLY, raw)
    logger.warning(
        "linkedin_metrics: the answer is not about post=%s but about %s",
        post_urn, [element.get("share") or element.get("ugcPost") for element in elements] or "nothing readable",
    )
    return _unavailable(post, now, _REASON_UNKNOWN, raw)


# ── Member path (personal-profile posts, Story 25.2) ──────────────────────────

async def _fetch_member_one(
    client: httpx.AsyncClient,
    post,
    creds: dict,
    now: datetime,
) -> MetricSnapshot:
    """Fetch memberCreatorPostAnalytics for a single personal-profile post.

    Gating (AC #1, #2):
      - LINKEDIN_MEMBER_METRICS_ENABLED False -> member_metrics_disabled (no API call)
      - connection lacks r_member_postAnalytics -> member_scope_missing (no API call)
    Both keep the 25-1 "not available" state; the frontend surfaces a reconnect hint.

    Fault isolation (AD-A10): an auth/consent failure (401/403) or a rate limit ends the
    questions about this post, and so does a call without an answer. The numbers that came
    before it are kept. A number that LinkedIn refuses (another 4xx) is left out for a day.
    A number that failed is not counted as 0: sums with it stay empty, with ``unknown``.
    """
    if not settings.LINKEDIN_MEMBER_METRICS_ENABLED:
        return _unavailable(post, now, _REASON_MEMBER_DISABLED, {})

    scopes = creds.get("scopes") or ""
    if _MEMBER_SCOPE not in scopes:
        return _unavailable(post, now, _REASON_MEMBER_SCOPE_MISSING, {})

    access_token: str = creds.get("access_token", "")
    post_urn: str = getattr(post, "platform_post_id", "") or ""
    entity_param = _member_entity_param(post_urn)
    if entity_param is None:
        # Neither a share nor a ugcPost URN — nothing the member finder can key on.
        logger.info("member metrics: unroutable URN post=%s", post_urn)
        return _unavailable(post, now, _REASON_UNKNOWN, {})

    post_format = format_of(post)
    counts: dict[str, int] = {}
    gone: dict[str, int] = {}  # refused, with the status
    missing: set[str] = set()  # they did not come this time
    temporary = reason = None
    body: dict = {}
    names = [n for n in LINKEDIN_MEMBER.names if ("linkedin", post_format, n) not in refused] or LINKEDIN_MEMBER.names
    for i, metric in enumerate(names):
        try:
            count = await _fetch_member_metric(client, access_token, entity_param, metric)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            logger.info("member metric %s failed status=%s post=%s", metric, status, post_urn)
            if status in (401, 403):
                # Auth/consent failure affects every metric for this post: stop and record it.
                body = _safe_json(exc.response)
                reason = _member_unavailable_reason(status, body)
            elif _is_refusal(status):
                gone[metric] = status
                continue
            temporary = _passing_trouble(status) or temporary
            if status in (401, 403, 429):
                missing.update(names[i:])
                break
            missing.add(metric)
            continue
        except httpx.HTTPError as exc:
            logger.error("linkedin_metrics: no answer format=%s number=%s: %s", post_format, metric, error_place(exc))
            temporary = NO_ANSWER
            missing.update(names[i:])
            break
        except _Unreadable:
            log_unreadable("linkedin", post_format)
            missing.add(metric)
            continue
        if count is not None:
            counts[metric] = count

    if counts:
        # The post does have numbers, so what LinkedIn refused is refused for the format.
        for metric, status in gone.items():
            refused.add(("linkedin", post_format, metric))
            report_refused("linkedin", post_format, metric, status)

    video: dict[str, int] = {}
    if post_format == "video" and reason is None and temporary not in (RATE_LIMITED, NO_ANSWER):
        video, trouble = await _fetch_member_video(client, access_token, entity_param)
        temporary = trouble or temporary

    if reason is None and (missing or (gone and not counts)):
        reason = _REASON_UNKNOWN
    if not counts and not video:
        logger.info("member metrics unavailable post=%s reason=%s", post_urn, reason or _REASON_NO_DATA_YET)
        return _unavailable(post, now, reason or _REASON_NO_DATA_YET, _marked(body, temporary))
    snapshot = _map_member_snapshot(post, counts, now, video, missing)
    snapshot.raw = _marked(snapshot.raw, temporary)
    snapshot.unavailable_reason = reason or snapshot.unavailable_reason
    return snapshot


async def _fetch_member_video(
    client: httpx.AsyncClient, access_token: str, entity_param: str,
) -> tuple[dict[str, int], Optional[str]]:
    """The plays and the watch time of a member's video, and what passing trouble there was.

    A failure costs only the average watch time, so it gives no reason. LinkedIn documents
    a 500 for posts it does not see as a video: that is no passing trouble.
    """
    video: dict[str, int] = {}
    for metric in LINKEDIN_MEMBER_VIDEO.names:
        if ("linkedin", "video", metric) in refused:
            break  # The average needs both.
        try:
            count = await _fetch_member_metric(
                client, access_token, entity_param, metric, LINKEDIN_MEMBER_VIDEO.endpoint)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            logger.info("member metric %s failed status=%s", metric, status)
            if _is_refusal(status) or status == 403:
                refused.add(("linkedin", "video", metric))
                report_refused("linkedin", "video", metric, status)
            return video, RATE_LIMITED if status == 429 else None
        except httpx.HTTPError as exc:
            logger.error("linkedin_metrics: no answer format=video number=%s: %s", metric, error_place(exc))
            return video, NO_ANSWER
        except _Unreadable:
            log_unreadable("linkedin", "video")
            break
        if count is not None:
            video[metric] = count
    return video, None


class _Unreadable(ValueError):
    """LinkedIn answered, but not with a count."""


def _is_refusal(status: int) -> bool:
    """True when LinkedIn does not give this number. A 404 is about the post, a 429 about our calls."""
    return 400 <= status < 500 and status not in (401, 403, 404, 408, 429)


def _passing_trouble(status: int) -> Optional[str]:
    return RATE_LIMITED if status == 429 else SERVER_ERROR if status >= 500 or status == 408 else None


def _marked(raw: object, temporary: Optional[str]) -> dict:
    """``raw`` with the mark that makes the sweep ask again soon (``workers/analytics.py``)."""
    raw = raw if isinstance(raw, dict) else {"_raw": raw}
    return {**raw, TEMPORARY: temporary} if temporary else raw


async def _fetch_member_metric(
    client: httpx.AsyncClient,
    access_token: str,
    entity_param: str,
    metric: str,
    endpoint: str = LINKEDIN_MEMBER.endpoint,
) -> Optional[int]:
    """GET a single member metric total for one post. Returns the count, or None when LinkedIn has none.

    URL is built manually: LinkedIn's Restli entity finder needs the literal parentheses
    of entity=(share:...) / entity=(ugc:...) — httpx's params= dict would percent-encode
    them and the parser would reject the request.
    """
    url = (
        f"{_LI_BASE}/{endpoint}"
        f"?q=entity&entity={entity_param}"
        f"&queryType={metric}&aggregation=TOTAL"
    )
    resp = await client.get(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            **_LI_HEADERS,
        },
    )
    resp.raise_for_status()
    elements = _safe_json(resp).get("elements")
    if elements == []:
        return None
    elements = [element for element in elements if isinstance(element, dict)] if isinstance(elements, list) else []
    # aggregation=TOTAL yields one element; sum defensively if the API returns more.
    total = 0
    found = False
    for el in elements:
        c = _int_or_none(el.get("count"))
        if c is not None:
            total += c
            found = True
    if not found:
        raise _Unreadable(metric)
    return total


def _member_entity_param(post_urn: str) -> Optional[str]:
    """Build the memberCreatorPostAnalytics `entity` value for a post URN.

    share URN   -> (share:{urn-encoded})
    ugcPost URN -> (ugc:{urn-encoded})   (the finder keys ugcPost URNs under `ugc`)
    """
    if not post_urn:
        return None
    enc = urllib.parse.quote(post_urn, safe="")
    if post_urn.startswith("urn:li:share:"):
        return f"(share:{enc})"
    if post_urn.startswith("urn:li:ugcPost:"):
        return f"(ugc:{enc})"
    return None


def _map_member_snapshot(
    post, counts: dict, now: datetime, video: Optional[dict] = None, missing: Collection[str] = (),
) -> MetricSnapshot:
    """Map collected member counts to normalized columns (AC #4), as ``LINKEDIN_MEMBER`` says.

    All raw counts (incl. POST_SEND, FOLLOWER_GAINED_FROM_CONTENT, PROFILE_VIEW_FROM_CONTENT)
    are preserved under raw.memberCreatorPostAnalytics. Absent metrics stay None (AD-A5), and so
    does a sum with one that is ``missing`` this time only.
    """
    raw = {LINKEDIN_MEMBER.endpoint: counts}
    avg_watch_ms = None
    if video:
        raw[LINKEDIN_MEMBER_VIDEO.endpoint] = video
        plays, watched = (video.get(name) for name in LINKEDIN_MEMBER_VIDEO.names)
        if plays and watched is not None:
            avg_watch_ms = round(watched / plays)
    return MetricSnapshot(
        campaign_post_id=post.id,
        client_id=post.client_id,
        platform="linkedin",
        captured_at=now,
        raw=raw,
        avg_watch_ms=avg_watch_ms,
        **LINKEDIN_MEMBER.read(counts, missing),
    )


def _unavailable(post, now: datetime, reason: str, raw: dict) -> MetricSnapshot:
    """A reading without numbers, and why."""
    return MetricSnapshot(
        campaign_post_id=post.id,
        client_id=post.client_id,
        platform="linkedin",
        captured_at=now,
        raw=raw,
        unavailable_reason=reason,
    )


def _member_unavailable_reason(status_code: int, body: dict) -> str:
    """Map a member-path HTTP status / body to a machine-readable reason (AC #8).

    401 -> token_expired. 403 -> consent_revoked, unless the body names a scope/permission
    gap (then member_scope_missing). Everything else -> unknown.
    The connection-level scope is checked before any call, so a 403 here means the member
    revoked app consent or the Community Management product is not fully approved.
    """
    if status_code == 401:
        return _REASON_TOKEN_EXPIRED
    if status_code == 403:
        msg = str(body).lower()
        if "scope" in msg or "permission" in msg:
            return _REASON_MEMBER_SCOPE_MISSING
        return _REASON_CONSENT_REVOKED
    return _REASON_UNKNOWN


def _safe_json(resp: httpx.Response) -> dict:
    """Parse a response body as JSON, returning {} on failure."""
    try:
        parsed = resp.json()
        return parsed if isinstance(parsed, dict) else {"_raw": parsed}
    except Exception:
        return {}


async def _fetch_org_stats(
    client: httpx.AsyncClient,
    access_token: str,
    org_id: Optional[str],
    param: str,
    post_urn: str,
) -> dict:
    """GET /rest/organizationalEntityShareStatistics for one post.

    ``param`` is ``shares`` or ``ugcPosts``, after the kind of URN. Both use
    LinkedIn's List encoding: shares=List(urn%3Ali%3Ashare%3A{id}).

    URL is built manually: httpx's params= dict would percent-encode the List()
    parentheses (( → %28, ) → %29), which LinkedIn's Restli parser rejects.
    """
    if not org_id:
        raise ValueError(f"org_id required for LinkedIn org stats, got {org_id!r}")

    # Percent-encode the org URN (colons → %3A); keep List() parens literal in the URL.
    org_urn_enc = urllib.parse.quote(f"urn:li:organization:{org_id}", safe="")
    url = (
        f"{_LI_BASE}/{LINKEDIN_PAGE.endpoint}"
        f"?q=organizationalEntity&organizationalEntity={org_urn_enc}"
        f"&{param}=List({urllib.parse.quote(post_urn, safe='')})"
    )

    resp = await client.get(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            **_LI_HEADERS,
        },
    )
    resp.raise_for_status()
    try:
        body = resp.json()
    except Exception:
        return {"_raw_text": resp.text[:500]}
    return body if isinstance(body, dict) else {"_raw": body}


def _map_snapshot(post, raw: dict, element: dict, now: datetime) -> MetricSnapshot:
    """Map the element about this post (``totalShareStatistics``) to columns, as ``LINKEDIN_PAGE`` says.

    LinkedIn's own `engagement` rate field (float) is preserved in raw.
    Never fabricate a zero — absent field yields None -> NULL (AD-A5).
    """
    stats: dict = element.get("totalShareStatistics") or {}
    return MetricSnapshot(
        campaign_post_id=post.id,
        client_id=post.client_id,
        platform="linkedin",
        captured_at=now,
        raw=raw,
        **LINKEDIN_PAGE.read({name: _int_or_none(stats.get(name)) for name in LINKEDIN_PAGE.names}),
    )


def _li_unavailable_reason(status_code: int, body: dict) -> str:
    """Map an HTTP status / body to a machine-readable unavailability reason.

    Each code has its text in REASONS in frontend/lib/postMetrics.ts (AC #9a).
    """
    if status_code == 401:
        return _REASON_TOKEN_EXPIRED
    if status_code == 403:
        return _REASON_SCOPE_MISSING
    # Empty elements in a 200 response = no data collected yet
    elements = body.get("elements", None)
    if elements is not None and len(elements) == 0:
        return _REASON_NO_DATA_YET
    return _REASON_UNKNOWN


def _int_or_none(val) -> Optional[int]:
    """Convert a value to int or return None — never fabricates a zero for absent fields."""
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None
