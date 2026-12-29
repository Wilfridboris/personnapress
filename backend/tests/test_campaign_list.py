"""GET /campaigns list fields and filters, Blog list and Clips library links (Story 34-25).

Filters are checked as compiled Postgres SQL; the row details are checked by
feeding ``load_list_details`` the rows its queries would return, in the order
it reads them.
"""
import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql
from sqlmodel import select

from app.db.repositories.models import Campaign, CampaignPost, Job
from app.services import campaign_list
from app.services.campaign_title import UNTITLED_CAMPAIGN, campaign_list_title

NOW = datetime(2026, 6, 20, 12, 0, 0)
TUESDAY = datetime(2026, 6, 16, 9, 2, 0)
FRIDAY = datetime(2026, 6, 19, 15, 0, 0)


def _sql(stmt) -> str:
    # Literal binds print a backslash inside a string doubled ('\\_' is the bound '\_').
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _where_sql(**filters) -> str:
    conditions = campaign_list.list_filter_conditions(now=NOW, **filters)
    return _sql(select(Campaign.id).where(*conditions))


def _campaign(**overrides) -> Campaign:
    values = dict(
        id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        brain_dump="notes about the spring launch",
        status="pending_approval",
        created_at=datetime(2026, 6, 1),
        updated_at=datetime(2026, 6, 1),
    )
    values.update(overrides)
    return Campaign(**values)


def _post(campaign: Campaign, platform: str, status: str = "pending", **overrides) -> CampaignPost:
    values = dict(
        id=uuid.uuid4(),
        campaign_id=campaign.id,
        client_id=campaign.client_id,
        platform=platform,
        post_format="feed",
        status=status,
        created_at=datetime(2026, 6, 1),
    )
    values.update(overrides)
    return CampaignPost(**values)


def _rows_result(rows):
    result = MagicMock()
    result.all.return_value = rows
    result.scalars.return_value.all.return_value = rows
    return result


def _details_db(posts, rows=(), articles=()):
    """Answers each detail query with its own rows. ``rows``: media, publish results, waiting runs or copy jobs."""
    def kind(row):
        if hasattr(row, "media_type"):
            return "media"
        if getattr(row, "status", None) == "scheduled":
            return "runs"
        if not hasattr(row, "error_details"):
            return "copy jobs"
        row.__dict__.setdefault("created_at", row.completed_at)
        row.__dict__.setdefault("result", None)
        return "results"

    async def execute(statement):
        name = _query_name(statement)
        db.queries.append(name)
        found = {"posts": posts, "articles": articles}.get(name)
        return _rows_result(list(found) if found is not None else [row for row in rows if kind(row) == name])

    db = AsyncMock(queries=[])
    db.execute = AsyncMock(side_effect=execute)
    return db


def _query_name(statement) -> str:
    sql = _sql(statement)
    for part, name in (
        ("FROM campaign_posts", "posts"), ("FROM articles", "articles"), ("FROM media_items", "media"),
        ("'clip_copy_generation'", "copy jobs"), ("jobs.status = 'scheduled'", "runs"), ("FROM jobs", "results"),
    ):
        if part in sql:
            return name
    raise AssertionError(sql)


def _query(db, name) -> str:
    return next(_sql(c.args[0]) for c in db.execute.await_args_list if _query_name(c.args[0]) == name)


# ── Title (mirrors frontend/lib/campaignTitle.ts) ────────────────────────────


def test_title_prefers_the_article_h1_with_entities_decoded():
    campaign = _campaign(blog_html="<p>x</p><h1 class='t'>Spring &amp; <em>summer</em>&#39;s launch</h1>", x_post="post")
    assert campaign_list_title(campaign) == "Spring & summer's launch"


def test_title_uses_the_clip_title_then_capped_post_text():
    clip = _campaign(origin={"type": "clip", "title": "  Best   moment "}, x_post="post")
    assert campaign_list_title(clip) == "Best moment"
    long_text = "word " * 30
    post = _campaign(linkedin_post=long_text)
    title = campaign_list_title(post)
    assert title.endswith("…") and len(title) <= 61
    assert campaign_list_title(_campaign(brain_dump="only notes")) == UNTITLED_CAMPAIGN


def test_title_ignores_a_non_clip_origin_title():
    campaign = _campaign(origin={"type": "media", "title": "Upload"}, x_post="From X")
    assert campaign_list_title(campaign) == "From X"


# ── Source ───────────────────────────────────────────────────────────────────


def test_source_first_match_wins():
    assert campaign_list.campaign_source(_campaign(origin={"type": "clip"}, roadmap_id=uuid.uuid4())) == "clip"
    assert campaign_list.campaign_source(_campaign(roadmap_id=uuid.uuid4())) == "plan"
    assert campaign_list.campaign_source(_campaign(origin={"type": "media"})) == "media"
    assert campaign_list.campaign_source(_campaign()) == "notes"


def test_source_filter_uses_the_same_order_in_sql():
    sql = _where_sql(source="clip,notes")
    assert "WHEN ((campaigns.origin ->> 'type') = 'clip') THEN 'clip'" in sql
    assert "WHEN (campaigns.roadmap_id IS NOT NULL) THEN 'plan'" in sql
    assert "IN ('clip', 'notes')" in sql


# ── Status filter ────────────────────────────────────────────────────────────


def test_needs_review_excludes_campaigns_being_written_including_clip_copy():
    sql = _where_sql(status="needs_review")
    assert "campaigns.status = 'pending_approval'" in sql
    assert "jobs.job_type = 'generation'" in sql and "IN ('pending', 'in_progress')" in sql
    assert "jobs.job_type = 'clip_copy_generation'" in sql
    # A stale copy job (older than 10 minutes) does not count as writing.
    assert "coalesce(jobs.started_at, jobs.created_at) > '2026-06-20 11:50:00'" in sql
    # No generation job at all (a clip, a Plan My Week post) reads as not writing, never NULL.
    assert "coalesce((SELECT jobs.status" in sql and "LIMIT 1), '') IN ('pending', 'in_progress')" in sql


def test_every_status_key_but_writing_leaves_out_campaigns_being_written():
    for key in ("approved", "scheduled", "published", "partially_published", "failed", "rejected", "pending_approval"):
        sql = _where_sql(status=key)
        assert "AND NOT (coalesce((SELECT jobs.status" in sql, key
    writing = _where_sql(status="writing")
    assert "NOT (coalesce" not in writing and "coalesce((SELECT jobs.status" in writing


def test_approved_and_scheduled_split_on_a_future_time():
    approved = _where_sql(status="approved")
    assert "campaigns.status = 'approved'" in approved
    # Any run with its time ahead; a Campaign without a run goes by its own time.
    run_ahead = "coalesce(jobs.scheduled_at, campaigns.scheduled_at) > '2026-06-20 12:00:00'"
    own_ahead = "campaigns.status != 'approved' OR campaigns.scheduled_at > '2026-06-20 12:00:00'"
    assert "campaigns.status = 'approved' AND NOT ((EXISTS (SELECT * " in approved
    assert run_ahead in approved and own_ahead in approved
    assert "NOT (campaigns.status != 'rejected' AND (EXISTS (SELECT * " in approved
    scheduled = _where_sql(status="scheduled")
    assert "campaigns.status = 'approved' AND ((EXISTS (SELECT * " in scheduled
    assert run_ahead in scheduled and own_ahead in scheduled
    assert "articles.campaign_id = campaigns.id AND articles.scheduled_at IS NOT NULL)" in scheduled


def test_status_list_ors_display_keys_and_accepts_stored_statuses():
    sql = _where_sql(status="published,partially_published,pending_approval")
    assert "campaigns.status = 'published' AND NOT" in sql
    assert "OR campaigns.status = 'partially_published' AND NOT" in sql
    assert "campaigns.status = 'pending_approval'" in sql


def test_unknown_filter_values_are_refused():
    for filters in ({"status": "draft"}, {"platform": "myspace"}, {"post_format": "gif"}, {"source": "rss"}):
        with pytest.raises(campaign_list.ListFilterError):
            campaign_list.list_filter_conditions(**filters)
    with pytest.raises(campaign_list.ListFilterError):
        campaign_list.list_filter_conditions(start=NOW, end=NOW)


# ── Platform, format, search and range ───────────────────────────────────────


def test_platform_filter_reads_shown_posts_results_and_the_scheduled_run():
    sql = _where_sql(platform="facebook_page")
    assert "campaign_posts.platform = 'facebook_page'" in sql
    # Only the platform's active row (published wins, else the oldest) counts.
    assert "FROM campaign_posts AS campaign_posts_1" in sql
    # A post on a Campaign with a publish result counts only when that publish tried it,
    # read from the results as jsonb (plain text skipped), never with LIKE.
    assert "campaigns.excluded_platforms ? campaign_posts.platform" in sql
    assert "THEN CAST(jobs.error_details AS JSONB) END ? campaign_posts.platform" in sql
    assert "THEN CAST(jobs.error_details AS JSONB) END ? 'facebook_page'" in sql
    assert "LIKE" not in sql
    # Or the scheduled run: its stored platforms, or every connection when the list is empty.
    assert "(jobs.result -> 'scheduled_platforms') ? 'facebook_page'" in sql
    assert "(jobs.result -> 'scheduled_platforms') = '[]'::jsonb" in sql
    assert "CAST(platform_connections.platform AS TEXT) = 'facebook_page'" in sql
    assert "campaigns.status != 'approved' OR coalesce(jobs.scheduled_at, campaigns.scheduled_at) > '2026-06-20 12:00:00'" in sql


def test_post_format_filter_checks_the_active_shown_post_and_legacy_feed():
    sql = _where_sql(post_format="reel,carousel")
    assert "campaign_posts.post_format IN ('reel', 'carousel')" in sql
    assert "campaign_posts.status IN ('published', 'failed')" in sql
    assert "FROM campaign_posts AS campaign_posts_1" in sql
    assert "->> 'x'" not in sql
    feed = _where_sql(post_format="feed")
    # A platform without a post row counts as feed by its publish results.
    for platform in campaign_list.SOCIAL_PLATFORMS:
        assert f"campaign_posts.platform = '{platform}'" in feed and f"->> '{platform}'" in feed
    assert "IS DISTINCT FROM 'skipped'" in feed


def test_search_matches_blog_text_notes_clip_title_and_post_string_values_literally():
    sql = _where_sql(q=" 50%_off ")
    # Literal binds print each backslash doubled.
    pattern = "'%%50\\\\%%\\\\_off%%' ESCAPE '\\\\'"
    assert f"regexp_replace(campaigns.blog_html, '<[^>]*>', ' ', 'g') ILIKE {pattern}" in sql
    for column in (
        "campaigns.brain_dump",
        "campaigns.x_post",
        "campaigns.linkedin_post",
        "campaigns.instagram_caption",
        "campaigns.facebook_post",
        "campaigns.threads_post",
    ):
        assert f"{column} ILIKE {pattern}" in sql
    assert f"(campaigns.origin ->> 'type') = 'clip' AND (campaigns.origin ->> 'title') ILIKE {pattern}" in sql
    assert "jsonb_path_query_array(campaign_posts.content, 'strict $.** ? (@.type() == \"string\")'::jsonpath)" in sql
    assert f"WHERE post_text ILIKE {pattern}" in sql
    assert "CAST(campaign_posts.content AS TEXT)" not in sql


def test_blank_search_adds_nothing():
    assert campaign_list.list_filter_conditions(q="   ") == []


def test_range_keeps_published_posts_scheduled_campaigns_and_blog_only_publishes():
    from datetime import timezone

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    sql = _where_sql(start=start, end=datetime(2026, 7, 1))
    assert "campaign_posts.status = 'published' AND campaign_posts.published_at IS NOT NULL" in sql
    assert "campaign_posts.published_at >= '2026-06-01 00:00:00'" in sql
    assert "campaign_posts.published_at < '2026-07-01 00:00:00'" in sql
    assert "campaigns.scheduled_at >= '2026-06-01 00:00:00'" in sql
    assert "campaigns.status NOT IN ('published', 'failed', 'rejected')" in sql
    # A past time on an Approved Campaign is not a time it will go out.
    assert "campaigns.status != 'approved' OR campaigns.scheduled_at > '2026-06-20 12:00:00'" in sql
    # Each run of a schedule counts by its own time.
    assert "coalesce(jobs.scheduled_at, campaigns.scheduled_at) >= '2026-06-01 00:00:00'" in sql
    # Or the time of its Blog.
    assert "articles.scheduled_at >= '2026-06-01 00:00:00' AND articles.scheduled_at < '2026-07-01 00:00:00'" in sql
    assert "jobs.completed_at >= '2026-06-01 00:00:00'" in sql
    assert '@ == "success"' in sql and "LIKE" not in sql


# ── Route ────────────────────────────────────────────────────────────────────


def _route_db(campaigns, total):
    count = MagicMock()
    count.scalar_one.return_value = total
    page = MagicMock()
    page.scalars.return_value.all.return_value = campaigns
    rest = [_rows_result([]) for _ in range(8)]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[count, page, *rest])
    return db


async def test_route_applies_filters_scoped_to_the_owned_client_in_stable_order():
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    client = SimpleNamespace(id=uuid.uuid4(), user_id=user_id)
    db = _route_db([], total=0)
    with patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)):
        await list_campaigns(
            client_id=client.id,
            status="partially_published",
            platform="instagram",
            current_user={"user_id": str(user_id)},
            db=db,
        )
    page_sql = _sql(db.execute.await_args_list[1].args[0])
    assert "clients.user_id" in page_sql and "campaigns.client_id" in page_sql
    assert "campaigns.status = 'partially_published'" in page_sql
    assert "campaign_posts.platform = 'instagram'" in page_sql
    assert "ORDER BY campaigns.created_at DESC, campaigns.id DESC" in page_sql


async def test_route_refuses_another_owners_client_and_unknown_filters():
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    other = SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4())
    with patch("app.routers.campaigns.get_client", AsyncMock(return_value=other)):
        with pytest.raises(HTTPException) as denied:
            await list_campaigns(client_id=other.id, platform="instagram", current_user={"user_id": str(user_id)}, db=AsyncMock())
    assert denied.value.status_code == 403

    with pytest.raises(HTTPException) as invalid:
        await list_campaigns(status="draft", current_user={"user_id": str(user_id)}, db=AsyncMock())
    assert invalid.value.status_code == 422
    assert invalid.value.detail["error"]["code"] == "INVALID_FILTER"


async def test_route_rows_carry_title_source_details_and_copy_job_as_writing():
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    clip = _campaign(origin={"type": "clip", "title": "Spring launch"}, image_url="https://cdn/x.png", image_alt="A tree")
    db = _route_db([clip], total=1)
    details = {
        clip.id: campaign_list.CampaignListDetails(
            published_at=TUESDAY,
            posts=[{"platform": "x", "post_format": "feed", "status": "published", "permalink": "https://x.com/1",
                    "published_at": TUESDAY, "scheduled_at": None}],
            thumbnail={"kind": "image", "url": "https://cdn/x.png", "alt": "A tree", "duration_seconds": None},
            copy_job_status="in_progress",
        )
    }
    with patch("app.routers.campaigns.campaign_list.load_list_details", AsyncMock(return_value=details)), patch(
        "app.routers.campaigns.get_published_platforms_for_campaigns", AsyncMock(return_value={})
    ):
        result = await list_campaigns(current_user={"user_id": str(user_id)}, db=db)
    row = result.items[0]
    assert row.title == "Spring launch" and row.source == "clip"
    assert row.published_at == TUESDAY
    assert [p.platform for p in row.posts] == ["x"] and row.posts[0].permalink == "https://x.com/1"
    assert row.thumbnail.kind == "image" and row.thumbnail.alt == "A tree"
    assert row.generation_job_status == "in_progress"


# ── Row details ──────────────────────────────────────────────────────────────


async def test_published_at_is_the_first_post_publish_time_not_updated_at():
    campaign = _campaign(status="published", updated_at=FRIDAY, image_url="https://cdn/a.png")
    x = _post(campaign, "x", "published", published_at=TUESDAY, permalink="https://x.com/1")
    li = _post(campaign, "linkedin", "published", published_at=TUESDAY + timedelta(minutes=3))
    db = _details_db([x, li], [])
    details = await campaign_list.load_list_details(db, [campaign], now=NOW)
    assert details[campaign.id].published_at == TUESDAY
    assert db.queries == ["posts", "articles", "results"]  # no media: it has a featured image


async def test_blog_only_campaign_falls_back_to_the_publish_job_time():
    campaign = _campaign(status="published", image_url="https://cdn/a.png")
    job_row = SimpleNamespace(
        campaign_id=campaign.id, status="complete", completed_at=TUESDAY, error_details=json.dumps({"wordpress": "success"})
    )
    later = SimpleNamespace(
        campaign_id=campaign.id, status="complete", completed_at=FRIDAY, error_details=json.dumps({"wordpress": "already_published"})
    )
    db = _details_db([], [later, job_row])
    details = await campaign_list.load_list_details(db, [campaign], now=NOW)
    assert details[campaign.id].published_at == TUESDAY
    assert details[campaign.id].posts == []


async def test_never_published_has_no_publish_time():
    campaign = _campaign(status="approved", image_url="https://cdn/a.png")
    db = _details_db([_post(campaign, "x")])
    details = await campaign_list.load_list_details(db, [campaign], now=NOW)
    assert details[campaign.id].published_at is None


async def test_published_row_shows_only_platforms_it_went_to():
    """Went only to X; LinkedIn connected (and a pending row made) later."""
    campaign = _campaign(status="published", image_url="https://cdn/a.png")
    x = _post(campaign, "x", "published", published_at=TUESDAY, permalink="https://x.com/1")
    li = _post(campaign, "linkedin", "pending")
    job_row = SimpleNamespace(
        campaign_id=campaign.id, status="complete", completed_at=TUESDAY, error_details=json.dumps({"x": "success"})
    )
    db = _details_db([x, li], [job_row])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert posts == [
        {"platform": "x", "post_format": "feed", "status": "published", "permalink": "https://x.com/1",
         "published_at": TUESDAY, "scheduled_at": None}
    ]


async def test_partly_published_keeps_the_tried_pending_post():
    campaign = _campaign(status="partially_published", image_url="https://cdn/a.png")
    x = _post(campaign, "x", "published", published_at=TUESDAY)
    ig = _post(campaign, "instagram", "pending", post_format="reel")
    job_row = SimpleNamespace(
        campaign_id=campaign.id, status="failed", completed_at=TUESDAY,
        error_details=json.dumps({"x": "success", "instagram": "Instagram refused the video."}),
    )
    db = _details_db([x, ig], [job_row])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert [(p["platform"], p["post_format"], p["status"]) for p in posts] == [
        ("instagram", "reel", "pending"),
        ("x", "feed", "published"),
    ]


async def test_unpublished_row_lists_included_posts_with_the_scheduled_time_of_the_run():
    at = datetime(2026, 6, 25, 9, 0)
    campaign = _campaign(status="approved", scheduled_at=at, excluded_platforms=["threads"], image_url="https://cdn/a.png")
    rows = [_post(campaign, "x"), _post(campaign, "linkedin"), _post(campaign, "threads")]
    job = Job(id=uuid.uuid4(), campaign_id=campaign.id, job_type="scheduled_publish", status="scheduled",
              result={"scheduled_platforms": ["x"]}, created_at=datetime(2026, 6, 10))
    db = _details_db(rows, [job])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert [(p["platform"], p["scheduled_at"]) for p in posts] == [("linkedin", None), ("x", at)]


async def test_scheduled_run_for_every_platform_times_every_included_post():
    at = datetime(2026, 6, 25, 9, 0)
    campaign = _campaign(status="pending_approval", scheduled_at=at, image_url="https://cdn/a.png")
    rows = [_post(campaign, "x"), _post(campaign, "linkedin")]
    job = Job(id=uuid.uuid4(), campaign_id=campaign.id, job_type="scheduled_publish", status="scheduled",
              result={"scheduled_platforms": []}, created_at=datetime(2026, 6, 10))
    db = _details_db(rows, [job])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert all(p["scheduled_at"] == at for p in posts)


async def test_one_entry_per_platform_published_row_wins():
    campaign = _campaign(status="published", image_url="https://cdn/a.png")
    stray = _post(campaign, "x", "pending", created_at=datetime(2026, 5, 1))
    live = _post(campaign, "x", "published", post_format="thread", published_at=TUESDAY)
    db = _details_db([stray, live], [])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert [(p["platform"], p["post_format"]) for p in posts] == [("x", "thread")]


async def test_thumbnail_prefers_featured_image_then_first_image_then_video():
    featured = _campaign(image_url="https://cdn/f.png", image_alt="Featured")
    with_image = _campaign()
    with_video = _campaign()
    bare = _campaign()
    media_rows = [
        SimpleNamespace(id=uuid.uuid4(), campaign_id=with_image.id, url="https://cdn/v.mp4", alt=None, media_type="video", meta={}),
        SimpleNamespace(id=uuid.uuid4(), campaign_id=with_image.id, url="https://cdn/i.png", alt="Second", media_type="image", meta={}),
        SimpleNamespace(id=uuid.uuid4(), campaign_id=with_video.id, url="https://cdn/v2.mp4", alt="Clip", media_type="video",
                        meta={"duration_seconds": 24.4}),
    ]
    db = _details_db([], media_rows)
    details = await campaign_list.load_list_details(db, [featured, with_image, with_video, bare], now=NOW)
    assert details[featured.id].thumbnail == {"kind": "image", "url": "https://cdn/f.png", "alt": "Featured", "duration_seconds": None}
    assert details[with_image.id].thumbnail == {"kind": "image", "url": "https://cdn/i.png", "alt": "Second", "duration_seconds": None}
    assert details[with_video.id].thumbnail == {"kind": "video", "url": None, "alt": "Clip", "duration_seconds": 24.4}
    assert details[bare.id].thumbnail is None
    media_sql = _query(db, "media")
    assert "ORDER BY media_items.campaign_id, media_items.position ASC" in media_sql


async def test_a_cover_of_a_video_is_not_the_thumbnail():
    # Story 36-8a: the cover in use and a replaced one (its name is all that is left of it).
    with_photo, only_video = _campaign(), _campaign()

    def row(campaign, name, media_type="image", alt=None):
        return SimpleNamespace(
            id=uuid.uuid4(), campaign_id=campaign.id, url=f"https://cdn/{name}", alt=alt, media_type=media_type, meta={},
        )

    cover = row(with_photo, "cover.jpg", alt="A loaf")
    replaced = row(only_video, "old.jpg", alt="Frame at 0:04.2 of v.mp4")
    reel = _post(with_photo, "instagram", post_format="reel")
    reel.content = {"cover_media_id": str(cover.id)}
    media_rows = [
        cover, row(with_photo, "photo.png", alt="Photo"),
        replaced, row(only_video, "v.mp4", "video", alt="Clip"),
    ]
    details = await campaign_list.load_list_details(_details_db([reel], media_rows), [with_photo, only_video], now=NOW)
    assert details[with_photo.id].thumbnail["url"] == "https://cdn/photo.png"
    assert details[only_video.id].thumbnail["kind"] == "video"


async def test_clip_campaign_reports_an_open_copy_job():
    campaign = _campaign(origin={"type": "clip"}, image_url="https://cdn/a.png")
    copy_row = SimpleNamespace(campaign_id=campaign.id, status="pending")
    db = _details_db([], [copy_row])
    details = await campaign_list.load_list_details(db, [campaign], now=NOW)
    assert details[campaign.id].copy_job_status == "pending"
    copy_sql = _query(db, "copy jobs")
    assert "jobs.job_type = 'clip_copy_generation'" in copy_sql


async def test_media_campaign_reports_an_open_copy_job_as_writing():
    # Batch 10: "Post my media" Campaigns share the copy job, so their row reads Writing too.
    campaign = _campaign(origin={"type": "media", "platforms": ["x"]}, image_url="https://cdn/a.png")
    copy_row = SimpleNamespace(campaign_id=campaign.id, status="in_progress")
    db = _details_db([], [copy_row])
    details = await campaign_list.load_list_details(db, [campaign], now=NOW)
    assert details[campaign.id].copy_job_status == "in_progress"
    assert "jobs.job_type = 'clip_copy_generation'" in _query(db, "copy jobs")


@pytest.mark.parametrize("status", ["approved", "pending_approval", "published", "failed", "rejected"])
@pytest.mark.parametrize("article_status,at", [
    ("hidden", FRIDAY),  # the time has passed, the article has not gone out yet
    ("hidden", datetime(2026, 7, 1)),
    ("hidden", None),
    ("published", None),
])
async def test_rows_carry_the_blog_and_its_time_as_long_as_it_has_one(status, article_status, at):
    campaign = _campaign(status=status, image_url="https://cdn/a.png")
    article = SimpleNamespace(campaign_id=campaign.id, id=uuid.uuid4(), status=article_status, scheduled_at=at)
    db = _details_db([], [], articles=[article])
    details = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id]
    assert (details.article_id, details.article_status, details.article_scheduled_at) == (article.id, article_status, at)


async def test_details_read_nothing_for_an_empty_page():
    db = AsyncMock()
    assert await campaign_list.load_list_details(db, []) == {}
    db.execute.assert_not_awaited()


# ── Blog list ────────────────────────────────────────────────────────────────


async def test_list_articles_searches_titles_literally_in_stable_order():
    from app.db.repositories.articles import list_articles

    session = AsyncMock()
    count = MagicMock()
    count.scalar_one.return_value = 0
    items = MagicMock()
    items.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(side_effect=[count, items])
    await list_articles(session, uuid.uuid4(), q="100%_spring")
    sql = _sql(session.execute.await_args_list[1].args[0])
    assert "articles.title ILIKE '%%100\\\\%%\\\\_spring%%' ESCAPE '\\\\'" in sql
    assert "ORDER BY articles.published_at DESC, articles.id DESC" in sql


async def test_live_urls_take_the_newest_blog_link():
    from app.db.repositories.articles import live_urls_for_campaigns

    cid = uuid.uuid4()
    other = uuid.uuid4()
    rows = [
        SimpleNamespace(campaign_id=cid, result={"permalinks": {"wordpress": "https://old.example.com/a"}}),
        SimpleNamespace(campaign_id=cid, result={"permalinks": {"webflow": "https://flow.example.com/a",
                                                                 "wordpress": "https://blog.example.com/a"}}),
        SimpleNamespace(campaign_id=other, result={"permalinks": {"wordpress": "javascript:alert(1)"}}),
    ]
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_rows_result(rows))
    links = await live_urls_for_campaigns(session, [cid, other])
    assert links == {cid: "https://blog.example.com/a"}
    sql = _sql(session.execute.await_args.args[0])
    assert "jobs.result ? 'permalinks'" in sql and "ORDER BY jobs.created_at ASC" in sql


async def test_blog_list_rows_carry_the_thumbnail_and_live_url():
    from app.routers.articles import list_articles_endpoint

    user_id = uuid.uuid4()
    client = SimpleNamespace(id=uuid.uuid4(), user_id=user_id)
    campaign_id = uuid.uuid4()
    article = SimpleNamespace(
        id=uuid.uuid4(), slug="spring", title="Spring", status="published", campaign_id=campaign_id,
        published_at=TUESDAY, updated_at=FRIDAY, featured_image_url="https://cdn/f.png", featured_image_alt="Tree",
        scheduled_at=None, first_published_at=TUESDAY, origin="campaign",
    )
    hidden = SimpleNamespace(
        id=uuid.uuid4(), slug="later", title="Later", status="hidden", campaign_id=None,
        published_at=TUESDAY, updated_at=FRIDAY, featured_image_url=None, featured_image_alt=None,
        scheduled_at=FRIDAY, first_published_at=None, origin="app",
    )
    lister = AsyncMock(return_value=([article, hidden], 2))
    with patch("app.routers.articles.get_client", AsyncMock(return_value=client)), patch(
        "app.routers.articles.list_articles", lister
    ), patch(
        "app.routers.articles.live_urls_for_campaigns", AsyncMock(return_value={campaign_id: "https://blog.example.com/spring"})
    ), patch("app.routers.articles.campaign_statuses", AsyncMock(return_value={campaign_id: "published"})) as statuses:
        result = await list_articles_endpoint(
            client_id=client.id, q="spr", current_user={"user_id": str(user_id)}, db=AsyncMock()
        )
    assert lister.await_args.kwargs["q"] == "spr"
    first, second = result["items"]
    assert first["featured_image_url"] == "https://cdn/f.png" and first["featured_image_alt"] == "Tree"
    assert first["live_url"] == "https://blog.example.com/spring"
    assert second["live_url"] is None and second["status"] == "hidden"
    assert (first["campaign_status"], second["campaign_status"]) == ("published", None)
    statuses.assert_awaited_once()  # one query for the page
    assert statuses.await_args.args[1] == [campaign_id]


# ── Blog link recording ──────────────────────────────────────────────────────


async def test_blog_link_is_kept_on_the_running_publish_job():
    from app.services import publishing
    from app.services.video_publish import publish_job_context

    job = Job(id=uuid.uuid4(), job_type="publish", status="in_progress", result={"targets": ["wordpress"]})
    db = MagicMock()
    with patch("app.db.repositories.jobs.get_job", AsyncMock(return_value=job)):
        with publish_job_context(job.id):
            await publishing._remember_blog_link(db, "wordpress", "https://blog.example.com/spring")
            await publishing._remember_blog_link(db, "webflow", "64f0c2item")
    assert job.result == {"targets": ["wordpress"], "permalinks": {"wordpress": "https://blog.example.com/spring"}}
    db.add.assert_called_once_with(job)


async def test_blog_link_outside_a_publish_run_is_not_kept():
    from app.services import publishing

    getter = AsyncMock()
    with patch("app.db.repositories.jobs.get_job", getter):
        await publishing._remember_blog_link(MagicMock(), "wordpress", "https://blog.example.com/spring")
    getter.assert_not_awaited()


# ── Clips library ────────────────────────────────────────────────────────────


async def test_campaigns_by_recording_is_client_scoped_distinct_and_newest_first():
    from app.db.repositories.clips import campaigns_by_recording

    rid = uuid.uuid4()
    spring = SimpleNamespace(recording_id=rid, id=uuid.uuid4())
    summer = SimpleNamespace(recording_id=rid, id=uuid.uuid4())
    session = AsyncMock()
    session.execute = AsyncMock(return_value=_rows_result([spring, spring, summer]))
    client_id = uuid.uuid4()
    out = await campaigns_by_recording(session, client_id, [rid])
    assert out == {rid: [spring, summer]}
    sql = _sql(session.execute.await_args.args[0])
    assert sql.startswith("SELECT DISTINCT clips.recording_id, campaigns.id")
    # Only the title columns, never whole Campaign rows.
    assert "campaigns.brain_dump" not in sql and "campaigns.blog_html" in sql and "campaigns.origin" in sql
    assert "clips.client_id" in sql and "campaigns.client_id" in sql
    assert "clips.status != 'discarded'" in sql
    assert "ORDER BY clips.recording_id, campaigns.created_at DESC, campaigns.id DESC" in sql


async def test_recordings_list_links_at_most_three_campaigns_with_the_count():
    from app.routers import recordings as module

    user_id = uuid.uuid4()
    client = SimpleNamespace(id=uuid.uuid4(), user_id=user_id)
    recording = MagicMock()
    recording.id = uuid.uuid4()
    campaigns = [_campaign(x_post=f"Post {n}") for n in range(5)]
    campaigns[0].origin = {"type": "clip", "title": "Spring launch"}
    from app.schemas.recording import RecordingResponse

    response = RecordingResponse.model_construct()
    with patch.object(module, "_get_owned_client", AsyncMock(return_value=client)), patch.object(
        module, "list_recordings", AsyncMock(return_value=[recording])
    ), patch.object(module, "clip_counts_by_recording", AsyncMock(return_value={})), patch.object(
        module, "campaigns_by_recording", AsyncMock(return_value={recording.id: campaigns})
    ), patch.object(module, "_response", return_value=response):
        result = await module.list_client_recordings(client.id, {"user_id": str(user_id)}, AsyncMock())
    item = result.items[0]
    assert [link.title for link in item.campaigns] == ["Spring launch", "Post 1", "Post 2"]
    assert item.campaigns[0].id == campaigns[0].id
    assert item.campaign_count == 5


# ── Review round: shared title cases, schedule, legacy posts, links ──────────

_TITLE_CASES = json.loads(
    (__import__("pathlib").Path(__file__).parent / "fixtures" / "campaign_title_cases.json").read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", _TITLE_CASES, ids=[c["name"] for c in _TITLE_CASES])
def test_title_matches_the_shared_cases(case):
    assert campaign_list_title(SimpleNamespace(**case["campaign"])) == case["title"]


async def test_past_time_on_an_approved_campaign_gives_posts_no_scheduled_time():
    campaign = _campaign(status="approved", scheduled_at=NOW - timedelta(hours=1), image_url="https://cdn/a.png")
    job = Job(id=uuid.uuid4(), campaign_id=campaign.id, job_type="scheduled_publish", status="scheduled",
              result={"scheduled_platforms": []}, created_at=datetime(2026, 6, 10))
    db = _details_db([_post(campaign, "x")], [job])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert posts[0]["scheduled_at"] is None


async def test_held_campaign_keeps_its_time_on_posts():
    """Needs review with a time (changed after approval) still shows when it would go out."""
    at = NOW + timedelta(days=1)
    campaign = _campaign(status="pending_approval", scheduled_at=at, image_url="https://cdn/a.png")
    db = _details_db([_post(campaign, "x")], [])
    posts = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id].posts
    assert posts[0]["scheduled_at"] == at


async def test_published_at_reads_only_published_rows():
    campaign = _campaign(status="partially_published", image_url="https://cdn/a.png")
    # A failed row keeps an old time from an earlier run; it is not a publish time.
    failed = _post(campaign, "x", "failed", published_at=datetime(2026, 1, 1))
    live = _post(campaign, "linkedin", "published", published_at=TUESDAY)
    db = _details_db([failed, live], [])
    details = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id]
    assert details.published_at == TUESDAY
    assert [p["published_at"] for p in details.posts] == [TUESDAY, None]


async def test_legacy_campaign_gets_feed_posts_from_its_publish_results():
    """Published before campaign_posts existed: X and LinkedIn read as posts, not as Blog."""
    campaign = _campaign(status="partially_published", image_url="https://cdn/a.png")
    first = SimpleNamespace(
        campaign_id=campaign.id, status="failed", completed_at=TUESDAY,
        error_details=json.dumps({"wordpress": "success", "x": "success", "linkedin": "Token expired",
                                  "threads": "skipped"}),
    )
    retry = SimpleNamespace(
        campaign_id=campaign.id, status="failed", completed_at=FRIDAY,
        error_details=json.dumps({"x": "already_published", "linkedin": "Token expired"}),
    )
    db = _details_db([], [first, retry])
    details = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id]
    assert details.posts == [
        {"platform": "linkedin", "post_format": "feed", "status": "failed", "permalink": None,
         "published_at": None, "scheduled_at": None},
        {"platform": "x", "post_format": "feed", "status": "published", "permalink": None,
         "published_at": TUESDAY, "scheduled_at": None},
    ]
    assert details.published_at == TUESDAY


async def test_a_platform_without_a_row_is_listed_next_to_those_with_one():
    """X keeps no row of a plain Post, and a failed plain Post of any platform has none either."""
    campaign = _campaign(status="partially_published", image_url="https://cdn/a.png", excluded_platforms=["facebook_page"])
    job = SimpleNamespace(
        campaign_id=campaign.id, status="failed", completed_at=TUESDAY,
        error_details=json.dumps({"linkedin": "success", "x": "success", "threads": "threads returned 400: no",
                                  "instagram": "skipped", "facebook_page": "outcome_unknown"}),
    )
    db = _details_db([_post(campaign, "linkedin", "published", published_at=FRIDAY)], [job])
    details = (await campaign_list.load_list_details(db, [campaign], now=NOW))[campaign.id]
    assert [(p["platform"], p["status"]) for p in details.posts] == [
        ("linkedin", "published"), ("threads", "failed"), ("x", "published"),
    ]
    assert details.published_at == TUESDAY


async def test_results_query_reads_jobs_in_finish_order():
    campaign = _campaign(status="published", image_url="https://cdn/a.png")
    db = _details_db([], [])
    await campaign_list.load_list_details(db, [campaign], now=NOW)
    sql = _query(db, "results")
    assert "ORDER BY jobs.completed_at ASC NULLS LAST, jobs.created_at ASC, jobs.id ASC" in sql


async def test_blog_list_hides_the_live_url_of_a_hidden_article():
    from app.routers.articles import list_articles_endpoint

    user_id = uuid.uuid4()
    client = SimpleNamespace(id=uuid.uuid4(), user_id=user_id)
    campaign_id = uuid.uuid4()
    hidden = SimpleNamespace(
        id=uuid.uuid4(), slug="later", title="Later", status="hidden", campaign_id=campaign_id,
        published_at=TUESDAY, updated_at=FRIDAY, featured_image_url=None, featured_image_alt=None,
        scheduled_at=FRIDAY, first_published_at=None, origin="app",
    )
    with patch("app.routers.articles.get_client", AsyncMock(return_value=client)), patch(
        "app.routers.articles.list_articles", AsyncMock(return_value=([hidden], 1))
    ), patch(
        "app.routers.articles.live_urls_for_campaigns", AsyncMock(return_value={campaign_id: "https://blog.example.com/x"})
    ), patch("app.routers.articles.campaign_statuses", AsyncMock(return_value={})):
        result = await list_articles_endpoint(client_id=client.id, current_user={"user_id": str(user_id)}, db=AsyncMock())
    assert result["items"][0]["live_url"] is None


async def test_live_urls_ignore_webflow():
    from app.db.repositories.articles import live_urls_for_campaigns

    cid = uuid.uuid4()
    session = AsyncMock()
    session.execute = AsyncMock(
        return_value=_rows_result([SimpleNamespace(campaign_id=cid, result={"permalinks": {"webflow": "https://f.example.com/a"}})])
    )
    assert await live_urls_for_campaigns(session, [cid]) == {}


def _wp_connection():
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "wordpress"
    conn.encrypted_credentials = encrypt_credential(
        json.dumps({"site_url": "https://wp.example.com", "username": "admin", "credential": "pass"})
    )
    return conn


def _blog_campaign():
    campaign = MagicMock()
    campaign.id = uuid.uuid4()
    campaign.client_id = uuid.uuid4()
    campaign.blog_html = "<h1>Spring</h1><p>Body</p>"
    return campaign


@pytest.mark.parametrize("path", ["dispatch_publish", "dispatch_publish_for_platform"])
async def test_dispatch_keeps_the_wordpress_link_on_the_running_job(path):
    from app.services import publishing
    from app.services.video_publish import publish_job_context

    campaign = _blog_campaign()
    job = Job(id=uuid.uuid4(), job_type="publish", status="in_progress", result={"targets": ["wordpress"]})
    db = AsyncMock()
    db.add = MagicMock()
    link = "https://wp.example.com/2026/06/spring/"
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_wp_connection()])),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_wp_connection())),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(return_value=link)),
        patch("app.db.repositories.jobs.get_job", AsyncMock(return_value=job)),
    ):
        with publish_job_context(job.id):
            if path == "dispatch_publish":
                results = await publishing.dispatch_publish(db, campaign.id, job.id)
            else:
                results = await publishing.dispatch_publish_for_platform(db, campaign.id, "wordpress")
    assert results == {"wordpress": "success"}
    assert job.result["permalinks"]["wordpress"] == link
    assert job.result["targets"] == ["wordpress"]
    # Committed at once, so a later rollback in the same run cannot lose it.
    db.commit.assert_awaited()


async def test_blog_link_commit_failure_never_breaks_the_publish():
    from app.services import publishing
    from app.services.video_publish import publish_job_context

    job = Job(id=uuid.uuid4(), job_type="publish", status="in_progress", result=None)
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock(side_effect=RuntimeError("connection lost"))
    with patch("app.db.repositories.jobs.get_job", AsyncMock(return_value=job)):
        with publish_job_context(job.id):
            await publishing._remember_blog_link(db, "wordpress", "https://wp.example.com/a")
    db.rollback.assert_awaited()


async def test_webflow_item_id_is_not_kept_as_a_link():
    from app.services import publishing
    from app.services.video_publish import publish_job_context

    getter = AsyncMock()
    with patch("app.db.repositories.jobs.get_job", getter):
        with publish_job_context(uuid.uuid4()):
            await publishing._remember_blog_link(MagicMock(), "webflow", "https://webflow.example.com/item")
    getter.assert_not_awaited()


async def test_dashboard_rows_skip_title_source_and_details():
    from app.routers import campaigns as router

    campaign = _campaign(status="approved", image_url="https://cdn/a.png")
    empty = MagicMock()
    empty.all.return_value = []
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[empty, empty])
    title, details = MagicMock(return_value="T"), AsyncMock(return_value={})
    with patch.object(router, "get_published_platforms_for_campaigns", AsyncMock(return_value={})), patch.object(
        router, "campaign_list_title", title
    ), patch.object(router.campaign_list, "load_list_details", details):
        rows = await router.build_campaign_responses(db, [campaign])
    title.assert_not_called()
    details.assert_not_awaited()
    assert rows[0].title == "" and rows[0].posts == []
