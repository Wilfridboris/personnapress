"""Unit tests for routers/campaigns.py."""
import uuid
from types import SimpleNamespace
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest
from fastapi import HTTPException

from app.schemas.campaign import CampaignCreate, CampaignPatch
from tests.waiting_runs import waiting



@pytest.fixture(autouse=True)
def _no_list_details():
    """GET /campaigns row details have their own tests (test_campaign_list.py)."""
    from unittest.mock import AsyncMock as _AsyncMock, patch as _patch

    with _patch("app.routers.campaigns.campaign_list.load_list_details", _AsyncMock(return_value={})):
        yield


@pytest.fixture(autouse=True)
def _no_scheduled_blog():
    """No Campaign here has a Blog that waits or is hidden (Story 36-1a, tests/services/test_save_and_publish_b08.py)."""
    with (
        patch("app.services.campaign_review.lock_waiting_article", AsyncMock(return_value=None)),
        patch("app.services.campaign_review.lock_hidden_article", AsyncMock(return_value=None)),
    ):
        yield


@pytest.fixture(autouse=True)
def _trial_gate_open():
    """The routes now call check_trial_not_expired before the code under test.

    It locks the Subscription row through the DB session, which these mocks do
    not model; the trial gate has its own tests, so it is opened here.
    """
    with patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)):
        yield

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_client(user_id=None, client_id=None):
    c = MagicMock()
    c.id = client_id or uuid.uuid4()
    c.user_id = user_id or uuid.uuid4()
    return c


def _make_campaign(campaign_id=None, client_id=None, campaign_type="blog_full", skip_image=False):
    c = MagicMock()
    c.id = campaign_id or uuid.uuid4()
    c.client_id = client_id or uuid.uuid4()
    c.brain_dump = "This is a sample brain dump with enough content for the test."
    c.blog_html = None
    c.x_post = None
    c.linkedin_post = None
    c.image_url = None
    c.image_alt = None
    c.status = "pending_approval"
    c.voice_score = None
    c.rejection_reason = None
    c.scheduled_at = None
    c.image_regen_count = 0
    c.campaign_type = campaign_type
    c.skip_image = skip_image
    c.github_pr_url = None
    c.roadmap_id = None
    c.target_word_count = None
    c.article_template = None
    c.generation_mode = None
    # Fields added to CampaignResponse after these tests were written (client
    # name join, generation job status, Meta and Threads social copy).
    c.client_name = None
    c.generation_job_status = None
    c.instagram_caption = None
    c.facebook_post = None
    c.threads_post = None
    c.created_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=timezone.utc)
    c.updated_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=timezone.utc)
    return c


def _make_job(job_id=None, campaign_id=None):
    j = MagicMock()
    j.id = job_id or uuid.uuid4()
    j.campaign_id = campaign_id
    j.job_type = "generation"
    j.status = "pending"
    return j


def _db_sequence(*values):
    db = AsyncMock()
    results = []
    for v in values:
        r = MagicMock()
        r.scalar_one_or_none.return_value = v
        results.append(r)
    db.execute = AsyncMock(side_effect=results)
    return db


# ── POST /campaigns: happy path ───────────────────────────────────────────────

async def test_create_campaign_returns_202_with_campaign_and_job_ids():
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25)
    background_tasks = MagicMock()

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    assert result.job_id == job.id
    db.commit.assert_awaited_once()
    background_tasks.add_task.assert_called_once()


# ── POST /campaigns: client not found / not owned → 404 ──────────────────────

async def test_create_campaign_raises_404_when_client_not_found():
    from app.routers.campaigns import create_new_campaign

    db = AsyncMock()
    body = CampaignCreate(client_id=uuid.uuid4(), brain_dump="A" * 25)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await create_new_campaign(
                body=body,
                background_tasks=MagicMock(),
                current_user={"user_id": str(uuid.uuid4())},
                db=db,
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "CLIENT_NOT_FOUND"


async def test_create_campaign_raises_404_when_client_belongs_to_other_user():
    from app.routers.campaigns import create_new_campaign

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await create_new_campaign(
                body=body,
                background_tasks=MagicMock(),
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


# ── POST /campaigns: campaign limit exceeded → 400 ────────────────────────────

async def test_create_campaign_raises_400_when_limit_exceeded():
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25)

    limit_error = HTTPException(
        status_code=400,
        detail={"error": {"code": "CAMPAIGN_LIMIT_EXCEEDED", "message": "limit reached", "detail": {}}},
    )

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(side_effect=limit_error)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await create_new_campaign(
                body=body,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "CAMPAIGN_LIMIT_EXCEEDED"


# ── POST /campaigns: Pydantic rejects brain_dump < 20 chars → 422 ─────────────

async def test_create_campaign_schema_rejects_brain_dump_too_short():
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        CampaignCreate(client_id=uuid.uuid4(), brain_dump="short")


async def test_create_campaign_schema_rejects_brain_dump_over_10000_chars():
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        CampaignCreate(client_id=uuid.uuid4(), brain_dump="A" * 10001)


# ── POST /campaigns: secondary_keywords field (Story 3-10) ───────────────────

def test_campaign_create_schema_validates_secondary_keywords():
    body = CampaignCreate(
        client_id=uuid.uuid4(),
        brain_dump="A" * 25,
        secondary_keywords="term1, term2",
    )
    assert body.secondary_keywords == "term1, term2"


def test_campaign_create_nullifies_blank_secondary_keywords():
    body = CampaignCreate(
        client_id=uuid.uuid4(),
        brain_dump="A" * 25,
        secondary_keywords="   ",
    )
    assert body.secondary_keywords is None


def test_campaign_create_secondary_keywords_defaults_to_none():
    body = CampaignCreate(client_id=uuid.uuid4(), brain_dump="A" * 25)
    assert body.secondary_keywords is None


# ── GET /campaigns/{id}: happy path ──────────────────────────────────────────

async def test_get_campaign_returns_200_for_owner():
    from app.routers.campaigns import get_campaign_by_id

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()
    # The detail route also looks up the linked Article (id, slug) row.
    article_result = MagicMock()
    article_result.first.return_value = None
    db.execute = AsyncMock(return_value=article_result)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.get_publish_job_for_campaign", AsyncMock(return_value=None)),
        patch(
            "app.routers.campaigns.get_published_platforms_for_campaigns",
            AsyncMock(return_value={campaign.id: {"x"}}),
        ),
    ):
        result = await get_campaign_by_id(
            campaign_id=campaign.id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.id == campaign.id
    assert result.status == "pending_approval"
    assert result.published_platforms == ["x"]
    assert result.article_id is None


# ── GET /campaigns/{id}: wrong user → 404 ────────────────────────────────────

async def test_get_campaign_raises_404_for_non_owner():
    from app.routers.campaigns import get_campaign_by_id

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_campaign_by_id(
                campaign_id=campaign.id,
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "CAMPAIGN_NOT_FOUND"


# ── GET /campaigns/{id}: not found → 404 ─────────────────────────────────────

async def test_get_campaign_raises_404_when_not_found():
    from app.routers.campaigns import get_campaign_by_id

    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_campaign_by_id(
                campaign_id=uuid.uuid4(),
                current_user={"user_id": str(uuid.uuid4())},
                db=db,
            )

    assert exc_info.value.status_code == 404


# ── POST /campaigns/{id}/image/regenerate ─────────────────────────────────────

async def test_regenerate_image_returns_200_on_success():
    from app.routers.campaigns import regenerate_campaign_image

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch(
            "app.routers.campaigns.image_service.regenerate_image",
            # regenerate_image now returns (url, alt text, regen count)
            AsyncMock(return_value=("https://supabase.co/new.png", "A new image", 1)),
        ),
    ):
        result = await regenerate_campaign_image(
            campaign_id=campaign.id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.image_url == "https://supabase.co/new.png"
    assert result.image_alt == "A new image"
    assert result.image_regen_count == 1


async def test_regenerate_image_raises_400_at_limit():
    from app.routers.campaigns import regenerate_campaign_image

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()

    limit_error = HTTPException(
        status_code=400,
        detail={"error": {"code": "IMAGE_REGEN_LIMIT_REACHED", "message": "0 regenerations remaining.", "detail": {}}},
    )

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch(
            "app.routers.campaigns.image_service.regenerate_image",
            AsyncMock(side_effect=limit_error),
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await regenerate_campaign_image(
                campaign_id=campaign.id,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "IMAGE_REGEN_LIMIT_REACHED"


async def test_regenerate_image_raises_404_for_wrong_user():
    from app.routers.campaigns import regenerate_campaign_image

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await regenerate_campaign_image(
                campaign_id=campaign.id,
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


# ── PATCH /campaigns/{id}: happy path ────────────────────────────────────────

async def test_patch_campaign_returns_200_for_owner():
    from app.routers.campaigns import patch_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"

    db = AsyncMock()
    # No publish jobs: the blog is not published anywhere yet.
    db.execute = AsyncMock(return_value=MagicMock(**{"scalars.return_value.all.return_value": []}))
    body = CampaignPatch(blog_html="<p>Updated</p>")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.nh3.clean", return_value="<p>Updated</p>"),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=[])),
    ):
        result = await patch_campaign(
            campaign_id=campaign.id,
            body=body,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.id == campaign.id
    db.commit.assert_awaited_once()


# ── PATCH /campaigns/{id}: wrong status → 400 ────────────────────────────────

async def test_patch_campaign_raises_400_when_not_pending_approval():
    from app.routers.campaigns import patch_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "published"

    db = AsyncMock()
    body = CampaignPatch(blog_html="<p>Updated</p>")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await patch_campaign(
                campaign_id=campaign.id,
                body=body,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_FOR_EDIT"


# ── PATCH /campaigns/{id}: wrong user → 404 ──────────────────────────────────

async def test_patch_campaign_raises_404_for_non_owner():
    from app.routers.campaigns import patch_campaign

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"

    db = AsyncMock()
    body = CampaignPatch(blog_html="<p>Updated</p>")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await patch_campaign(
                campaign_id=campaign.id,
                body=body,
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "CAMPAIGN_NOT_FOUND"


# ── POST /campaigns: 401 on invalid session ───────────────────────────────────

async def test_create_campaign_raises_401_on_bad_session():
    from app.routers.campaigns import create_new_campaign

    with pytest.raises(HTTPException) as exc_info:
        await create_new_campaign(
            body=CampaignCreate(client_id=uuid.uuid4(), brain_dump="A" * 25),
            background_tasks=MagicMock(),
            current_user={},
            db=AsyncMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail["error"]["code"] == "INVALID_SESSION"


# ── POST /campaigns/{id}/approve ─────────────────────────────────────────────

async def test_approve_campaign_transitions_status_to_approved():
    from app.routers.campaigns import approve_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        waiting(),
    ):
        result = await approve_campaign(
            campaign_id=campaign.id,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert campaign.status == "approved"
    db.add.assert_called_once_with(campaign)
    db.commit.assert_awaited_once()
    assert result.status == "approved"
    assert result.client_id == campaign.client_id


async def test_approve_campaign_is_refused_for_a_blocked_plan():
    """Batch 12 s37: approving leads to publishing, so it goes through the blocked-plan gate."""
    from app.routers.campaigns import approve_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()
    blocked = HTTPException(
        status_code=403,
        detail={"error": {"code": "PLAN_CANCELED", "message": "m", "detail": {"status": "canceled"}}},
    )

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(side_effect=blocked)) as gate,
    ):
        with pytest.raises(HTTPException) as exc_info:
            await approve_campaign(campaign_id=campaign.id, current_user={"user_id": str(user_id)}, db=db)

    assert exc_info.value.status_code == 403
    assert gate.await_args.args[:2] == (user_id, db)
    assert campaign.status == "pending_approval"
    db.commit.assert_not_awaited()


async def test_approve_campaign_returns_400_for_wrong_status():
    from app.routers.campaigns import approve_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "rejected"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await approve_campaign(
                campaign_id=campaign.id,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


async def test_approve_campaign_returns_404_when_not_owned():
    from app.routers.campaigns import approve_campaign

    user_id = uuid.uuid4()
    other_client = _make_client(user_id=uuid.uuid4())
    campaign = _make_campaign(client_id=other_client.id)
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=other_client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await approve_campaign(
                campaign_id=campaign.id,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


# ── POST /campaigns/{id}/reject ──────────────────────────────────────────────

async def test_reject_campaign_with_reason_saves_reason():
    from app.routers.campaigns import reject_campaign, RejectRequest

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        waiting(),
    ):
        result = await reject_campaign(
            campaign_id=campaign.id,
            body=RejectRequest(reason="Too generic"),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert campaign.status == "rejected"
    assert campaign.rejection_reason == "Too generic"
    assert result.status == "rejected"


async def test_reject_campaign_without_reason():
    from app.routers.campaigns import reject_campaign, RejectRequest

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        waiting(),
    ):
        result = await reject_campaign(
            campaign_id=campaign.id,
            body=RejectRequest(reason=None),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert campaign.status == "rejected"
    assert result.status == "rejected"


async def test_reject_campaign_wrong_status_returns_400():
    from app.routers.campaigns import reject_campaign, RejectRequest

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "approved"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await reject_campaign(
                campaign_id=campaign.id,
                body=RejectRequest(reason=None),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


# ── POST /campaigns/{id}/regenerate ──────────────────────────────────────────

async def test_regenerate_campaign_creates_new_campaign_and_job():
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "rejected"
    new_campaign = _make_campaign(client_id=client.id)
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    background_tasks = MagicMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", AsyncMock(return_value=new_campaign)),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await regenerate_campaign(
            campaign_id=source.id,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    # Source campaign status unchanged
    assert source.status == "rejected"
    assert result.campaign_id == new_campaign.id
    assert result.job_id == new_job.id
    db.commit.assert_awaited_once()
    background_tasks.add_task.assert_called_once()


async def test_regenerate_campaign_only_from_rejected_status():
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await regenerate_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


# ── POST /campaigns/{id}/revoice ─────────────────────────────────────────────


async def test_revoice_campaign_approved_returns_202_with_ids():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "approved"
    source.brain_dump = "Original brain dump content for revoice."
    new_campaign = _make_campaign(client_id=client.id)
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    background_tasks = MagicMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.create_campaign", AsyncMock(return_value=new_campaign)),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await revoice_campaign(
            campaign_id=source.id,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.new_campaign_id == new_campaign.id
    assert result.job_id == new_job.id
    db.commit.assert_awaited_once()
    background_tasks.add_task.assert_called_once()
    # It used no Campaign of the plan: a restart that cuts it off gives none back (Story 36-4).
    assert "counted" not in (new_job.result or {})


async def test_revoice_campaign_published_returns_202():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "published"
    source.brain_dump = "Original brain dump content."
    new_campaign = _make_campaign(client_id=client.id)
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.create_campaign", AsyncMock(return_value=new_campaign)),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await revoice_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.new_campaign_id == new_campaign.id
    assert result.job_id == new_job.id


async def test_revoice_campaign_original_unchanged():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "approved"
    source.brain_dump = "Do not touch this."
    original_status = source.status
    original_brain_dump = source.brain_dump
    new_campaign = _make_campaign(client_id=client.id)
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create_campaign = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.create_campaign", mock_create_campaign),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        await revoice_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert source.status == original_status
    assert source.brain_dump == original_brain_dump
    mock_create_campaign.assert_awaited_once_with(
        db, source.client_id, original_brain_dump, generation_mode=source.generation_mode
    )


async def test_revoice_campaign_invalid_status_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "pending_approval"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_INVALID_STATUS"


async def test_revoice_campaign_rejected_status_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "rejected"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_INVALID_STATUS"


async def test_revoice_campaign_null_brain_dump_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "approved"
    campaign.brain_dump = None
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_NO_BRAIN_DUMP"


async def test_revoice_campaign_empty_brain_dump_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "approved"
    campaign.brain_dump = ""
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_NO_BRAIN_DUMP"


async def test_revoice_campaign_whitespace_brain_dump_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "approved"
    campaign.brain_dump = "   \n\t  "
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_NO_BRAIN_DUMP"


async def test_revoice_campaign_failed_status_returns_422():
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "failed"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error"]["code"] == "REVOICE_INVALID_STATUS"


async def test_revoice_campaign_unauthenticated_returns_401():
    from app.routers.campaigns import revoice_campaign

    with pytest.raises(HTTPException) as exc_info:
        await revoice_campaign(
            campaign_id=uuid.uuid4(),
            background_tasks=MagicMock(),
            current_user={},
            db=AsyncMock(),
        )

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail["error"]["code"] == "INVALID_SESSION"


async def test_revoice_campaign_wrong_user_returns_403():
    from app.routers.campaigns import revoice_campaign

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "approved"
    campaign.brain_dump = "some content"
    db = AsyncMock()

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await revoice_campaign(
                campaign_id=campaign.id,
                background_tasks=MagicMock(),
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["error"]["code"] == "FORBIDDEN"


async def test_revoice_campaign_preserves_generation_mode():
    """revoice_campaign passes the source campaign's generation_mode to create_campaign,
    so an assist campaign is not silently reverted to full-rewrite mode on re-voice."""
    from app.routers.campaigns import revoice_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "approved"
    source.brain_dump = "Original brain dump content for revoice."
    source.generation_mode = "assist"
    new_campaign = _make_campaign(client_id=client.id)
    new_campaign.generation_mode = "assist"
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await revoice_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.new_campaign_id == new_campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("generation_mode") == "assist"


# ── Campaign blog_html sanitizer — image handling ─────────────────────────────


def test_sanitize_blog_html_keeps_own_bucket_img():
    """_sanitize_blog_html preserves <img> with an own-bucket src."""
    from app.routers.campaigns import _sanitize_blog_html
    from app.core.config import settings

    original_url = settings.SUPABASE_URL
    settings.SUPABASE_URL = "https://test.supabase.co"
    try:
        src = "https://test.supabase.co/storage/v1/object/public/article-images/chart.png"
        result = _sanitize_blog_html(f'<p>text</p><img src="{src}" alt="Chart">')
        assert "img" in result
        assert src in result
    finally:
        settings.SUPABASE_URL = original_url


def test_sanitize_blog_html_strips_foreign_img():
    """_sanitize_blog_html removes <img> with a foreign src URL."""
    from app.routers.campaigns import _sanitize_blog_html
    from app.core.config import settings

    original_url = settings.SUPABASE_URL
    settings.SUPABASE_URL = "https://test.supabase.co"
    try:
        result = _sanitize_blog_html('<p>text</p><img src="https://evil.com/tracker.png" alt="x">')
        assert "evil.com" not in result
        assert "<img" not in result
    finally:
        settings.SUPABASE_URL = original_url


def test_sanitize_blog_html_strips_img_onerror():
    """_sanitize_blog_html strips onerror attribute from img tags."""
    from app.routers.campaigns import _sanitize_blog_html
    from app.core.config import settings

    original_url = settings.SUPABASE_URL
    settings.SUPABASE_URL = "https://test.supabase.co"
    try:
        src = "https://test.supabase.co/storage/v1/object/public/article-images/ok.png"
        result = _sanitize_blog_html(f'<img src="{src}" alt="x" onerror="alert(1)">')
        assert "onerror" not in result
        assert src in result
    finally:
        settings.SUPABASE_URL = original_url


def test_sanitize_blog_html_strips_srcset():
    """_sanitize_blog_html strips srcset from img tags (nh3 does not allow it)."""
    from app.routers.campaigns import _sanitize_blog_html
    from app.core.config import settings

    original_url = settings.SUPABASE_URL
    settings.SUPABASE_URL = "https://test.supabase.co"
    try:
        src = "https://test.supabase.co/storage/v1/object/public/article-images/ok.png"
        result = _sanitize_blog_html(f'<img src="{src}" alt="x" srcset="{src} 2x, {src} 1x">')
        assert "srcset" not in result
        assert src in result  # img itself is preserved; only srcset stripped
    finally:
        settings.SUPABASE_URL = original_url


# ── PATCH /campaigns/{id}/image: happy path ───────────────────────────────────

async def test_patch_campaign_image_updates_image_url_and_alt(storage_url):
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.image_url = "https://example.com/old.png"
    campaign.image_alt = "old alt"

    db = AsyncMock()
    body = CampaignImagePatch(image_url="https://proj.supabase.co/storage/v1/object/public/article-images/c/new.png", image_alt="new alt")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.ensure_media_item_for_url", AsyncMock()) as ensure,
    ):
        result = await patch_campaign_image(
            campaign_id=campaign.id,
            body=body,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.image_url == "https://proj.supabase.co/storage/v1/object/public/article-images/c/new.png"
    assert result.image_alt == "new alt"
    db.commit.assert_awaited_once()
    # Story 28.2: the new legacy image joins the Campaign media pool.
    ensure.assert_awaited_once()
    assert ensure.await_args.kwargs["url"] == "https://proj.supabase.co/storage/v1/object/public/article-images/c/new.png"
    assert ensure.await_args.kwargs["campaign_id"] == campaign.id


async def test_patch_campaign_image_updates_only_alt_when_url_absent():
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.image_url = "https://example.com/existing.png"
    campaign.image_alt = "old"

    db = AsyncMock()
    body = CampaignImagePatch(image_alt="updated alt")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        result = await patch_campaign_image(
            campaign_id=campaign.id,
            body=body,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.image_alt == "updated alt"
    db.commit.assert_awaited_once()


async def test_patch_campaign_image_works_regardless_of_status(storage_url):
    """Image patch is unrestricted by campaign status (unlike content patch)."""
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.status = "published"  # would block the normal PATCH endpoint
    campaign.image_url = None
    campaign.image_alt = None

    db = AsyncMock()
    body = CampaignImagePatch(image_url="https://proj.supabase.co/storage/v1/object/public/article-images/c/img.png")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.ensure_media_item_for_url", AsyncMock()),
    ):
        result = await patch_campaign_image(
            campaign_id=campaign.id,
            body=body,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.image_url == "https://proj.supabase.co/storage/v1/object/public/article-images/c/img.png"
    db.commit.assert_awaited_once()


# ── PATCH /campaigns/{id}/image: wrong user → 404 ────────────────────────────

async def test_patch_campaign_image_raises_404_for_non_owner():
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    campaign = _make_campaign(client_id=client.id)

    db = AsyncMock()
    body = CampaignImagePatch(image_alt="hacked")

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await patch_campaign_image(
                campaign_id=campaign.id,
                body=body,
                current_user={"user_id": str(requester_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail["error"]["code"] == "CAMPAIGN_NOT_FOUND"


# ── PATCH /campaigns/{id}/image: campaign not found → 404 ────────────────────

async def test_patch_campaign_image_raises_404_when_campaign_not_found():
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    user_id = uuid.uuid4()
    db = AsyncMock()
    body = CampaignImagePatch(image_alt="x")

    with patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc_info:
            await patch_campaign_image(
                campaign_id=uuid.uuid4(),
                body=body,
                current_user={"user_id": str(user_id)},
                db=db,
            )

    assert exc_info.value.status_code == 404


# ── PATCH /campaigns/{id}/image: unauthenticated → 401 ───────────────────────

async def test_patch_campaign_image_raises_401_on_bad_session():
    from app.routers.campaigns import patch_campaign_image, CampaignImagePatch

    db = AsyncMock()
    body = CampaignImagePatch(image_alt="x")

    with pytest.raises(HTTPException) as exc_info:
        await patch_campaign_image(
            campaign_id=uuid.uuid4(),
            body=body,
            current_user={},
            db=db,
        )

    assert exc_info.value.status_code == 401


# ── campaign_type field: create + regenerate (Story 3-20) ────────────────────

async def test_create_campaign_social_only_passes_type_to_repo():
    """CampaignCreate with campaign_type='social_only' passes that type to create_campaign."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id, campaign_type="social_only")
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25, campaign_type="social_only")
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("campaign_type") == "social_only"


async def test_create_campaign_default_blog_full():
    """CampaignCreate without campaign_type defaults to 'blog_full'."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id, campaign_type="blog_full")
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25)
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("campaign_type") == "blog_full"


async def test_regenerate_preserves_campaign_type():
    """regenerate_campaign passes the source campaign's campaign_type to create_campaign."""
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id, campaign_type="social_only")
    source.status = "rejected"
    source.target_keyword = None
    source.target_audience = None
    source.secondary_keywords = None
    new_campaign = _make_campaign(client_id=client.id, campaign_type="social_only")
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await regenerate_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == new_campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("campaign_type") == "social_only"


# ── skip_image field: create + regenerate (Story 3-21) ───────────────────────

async def test_create_campaign_skip_image_true():
    """POST with skip_image=True passes skip_image=True to create_campaign."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id, skip_image=True)
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25, skip_image=True)
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("skip_image") is True


async def test_create_campaign_skip_image_default_false():
    """POST without skip_image defaults to skip_image=False."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id, skip_image=False)
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25)
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("skip_image") is False


async def test_social_only_respects_skip_image_from_request():
    """POST with campaign_type=social_only passes skip_image from the request body (not forced True)."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id, campaign_type="social_only", skip_image=False)
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(client_id=client.id, brain_dump="A" * 25, campaign_type="social_only", skip_image=False)
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("skip_image") is False


async def test_regenerate_preserves_skip_image():
    """regenerate_campaign passes the source campaign's skip_image to create_campaign."""
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id, skip_image=True)
    source.status = "rejected"
    source.target_keyword = None
    source.target_audience = None
    source.secondary_keywords = None
    new_campaign = _make_campaign(client_id=client.id, skip_image=True)
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await regenerate_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == new_campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("skip_image") is True


# ── target_word_count: Story 3.23 ─────────────────────────────────────────────

async def test_campaign_create_with_target_word_count():
    """POST /campaigns with target_word_count='300-500' passes value to create_campaign."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.target_word_count = "300-500"
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(
        client_id=client.id,
        brain_dump="A" * 25,
        target_word_count="300-500",
    )
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("target_word_count") == "300-500"


def test_campaign_create_invalid_target_word_count():
    """CampaignCreate schema rejects unknown target_word_count values with ValidationError."""
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        CampaignCreate(
            client_id=uuid.uuid4(),
            brain_dump="A" * 25,
            target_word_count="999-9999",
        )


async def test_regenerate_preserves_target_word_count():
    """regenerate_campaign passes the source campaign's target_word_count to create_campaign."""
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "rejected"
    source.target_keyword = None
    source.target_audience = None
    source.secondary_keywords = None
    source.target_word_count = "1500-2500"
    new_campaign = _make_campaign(client_id=client.id)
    new_campaign.target_word_count = "1500-2500"
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await regenerate_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == new_campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("target_word_count") == "1500-2500"


# ── article_template: Story 3.24 ──────────────────────────────────────────────

async def test_campaign_create_with_article_template():
    """POST /campaigns with article_template='how-to' passes value to create_campaign."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.article_template = "how-to"
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(
        client_id=client.id,
        brain_dump="A" * 25,
        article_template="how-to",
    )
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("article_template") == "how-to"


def test_campaign_create_invalid_article_template():
    """CampaignCreate schema rejects unknown article_template values with ValidationError."""
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        CampaignCreate(
            client_id=uuid.uuid4(),
            brain_dump="A" * 25,
            article_template="newsletter",
        )


# ── generation_mode: Story 3.28 ────────────────────────────────────────────────

async def test_campaign_create_with_generation_mode_assist():
    """POST /campaigns with generation_mode='assist' passes value to create_campaign."""
    from app.routers.campaigns import create_new_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.generation_mode = "assist"
    job = _make_job(campaign_id=campaign.id)

    db = AsyncMock()
    body = CampaignCreate(
        client_id=client.id,
        brain_dump="A" * 25,
        generation_mode="assist",
    )
    background_tasks = MagicMock()
    mock_create = AsyncMock(return_value=campaign)

    with (
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)),
    ):
        result = await create_new_campaign(
            body=body,
            background_tasks=background_tasks,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("generation_mode") == "assist"


def test_campaign_create_invalid_generation_mode():
    """CampaignCreate schema rejects unknown generation_mode values with ValidationError."""
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        CampaignCreate(
            client_id=uuid.uuid4(),
            brain_dump="A" * 25,
            generation_mode="auto",
        )


async def test_regenerate_preserves_generation_mode():
    """regenerate_campaign passes the source campaign's generation_mode to create_campaign."""
    from app.routers.campaigns import regenerate_campaign

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    source = _make_campaign(client_id=client.id)
    source.status = "rejected"
    source.target_keyword = None
    source.target_audience = None
    source.secondary_keywords = None
    source.generation_mode = "assist"
    new_campaign = _make_campaign(client_id=client.id)
    new_campaign.generation_mode = "assist"
    new_job = _make_job(campaign_id=new_campaign.id)
    db = AsyncMock()
    mock_create = AsyncMock(return_value=new_campaign)

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=source)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.check_trial_not_expired", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.check_campaign_limit", AsyncMock(return_value=None)),
        patch("app.routers.campaigns.create_campaign", mock_create),
        patch("app.routers.campaigns.create_job", AsyncMock(return_value=new_job)),
    ):
        result = await regenerate_campaign(
            campaign_id=source.id,
            background_tasks=MagicMock(),
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.campaign_id == new_campaign.id
    call_kwargs = mock_create.call_args[1]
    assert call_kwargs.get("generation_mode") == "assist"


# ── GET /campaigns: published_platforms on list response ─────────────────────


class _ListCampaign:
    """Plain object so CampaignResponse.model_validate({**c.__dict__, ...}) works.

    (A MagicMock's __dict__ holds mock internals, not the campaign attributes.)
    """

    def __init__(self, campaign_id, client_id, status="published"):
        self.id = campaign_id
        self.client_id = client_id
        self.brain_dump = "This is a sample brain dump with enough content."
        self.blog_html = None
        self.x_post = None
        self.linkedin_post = None
        self.instagram_caption = None
        self.facebook_post = None
        self.threads_post = None
        self.image_url = None
        self.image_alt = None
        self.status = status
        self.voice_score = None
        self.rejection_reason = None
        self.scheduled_at = None
        self.image_regen_count = 0
        self.campaign_type = "blog_full"
        self.skip_image = False
        self.github_pr_url = None
        self.roadmap_id = None
        self.target_word_count = None
        self.article_template = None
        self.generation_mode = None
        self.created_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=timezone.utc)
        self.updated_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=timezone.utc)


def _make_list_campaign(campaign_id, client_id, status="published"):
    return _ListCampaign(campaign_id, client_id, status=status)


def _client_row(client_id, name):
    """A client-name row with a real .name (MagicMock reserves the name kwarg)."""
    row = MagicMock()
    row.id = client_id
    row.name = name
    return row


def _list_campaigns_db(campaigns, client_rows, gen_rows, total=None):
    """Build a db mock replaying list_campaigns' execute() call sequence.

    Order: count → campaigns list → client-name rows → generation-job rows.
    (get_published_platforms_for_campaigns and the list details are patched
    separately, not via execute.)
    """
    count_res = MagicMock()
    count_res.scalar_one.return_value = total if total is not None else len(campaigns)

    list_res = MagicMock()
    list_res.scalars.return_value.all.return_value = campaigns

    names_res = MagicMock()
    names_res.all.return_value = client_rows

    gen_res = MagicMock()
    gen_res.all.return_value = gen_rows

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[count_res, list_res, names_res, gen_res])
    return db


async def test_list_campaigns_published_platforms_subset():
    """Published campaign returns only the platforms it actually reached, sorted."""
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_list_campaign(uuid.uuid4(), client.id, status="published")

    db = _list_campaigns_db(
        campaigns=[campaign],
        client_rows=[_client_row(client.id, "Acme")],
        gen_rows=[],
    )

    with patch(
        "app.routers.campaigns.get_published_platforms_for_campaigns",
        AsyncMock(return_value={campaign.id: {"x", "threads"}}),
    ):
        result = await list_campaigns(
            client_id=None,
            status=None,
            page=1,
            per_page=20,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.items[0].published_platforms == ["threads", "x"]


async def test_list_campaigns_published_platforms_text_only_counts():
    """success_text_only is treated as published (repo returns it in the set)."""
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_list_campaign(uuid.uuid4(), client.id, status="published")

    db = _list_campaigns_db(
        campaigns=[campaign],
        client_rows=[_client_row(client.id, "Acme")],
        gen_rows=[],
    )

    with patch(
        "app.routers.campaigns.get_published_platforms_for_campaigns",
        AsyncMock(return_value={campaign.id: {"x"}}),
    ):
        result = await list_campaigns(
            client_id=None,
            status=None,
            page=1,
            per_page=20,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.items[0].published_platforms == ["x"]


async def test_list_campaigns_published_platforms_empty_when_no_job():
    """A campaign with no complete publish job gets published_platforms == []."""
    from app.routers.campaigns import list_campaigns

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_list_campaign(uuid.uuid4(), client.id, status="approved")

    db = _list_campaigns_db(
        campaigns=[campaign],
        client_rows=[_client_row(client.id, "Acme")],
        gen_rows=[],
    )

    with patch(
        "app.routers.campaigns.get_published_platforms_for_campaigns",
        AsyncMock(return_value={}),
    ):
        result = await list_campaigns(
            client_id=None,
            status=None,
            page=1,
            per_page=20,
            current_user={"user_id": str(user_id)},
            db=db,
        )

    assert result.items[0].published_platforms == []


async def test_get_published_platforms_for_campaigns_batched_and_malformed():
    """Repo returns per-campaign unions, counts the three success statuses, and
    swallows malformed error_details without dropping other campaigns."""
    from app.db.repositories.jobs import get_published_platforms_for_campaigns

    cid_a = uuid.uuid4()
    cid_b = uuid.uuid4()

    job_a1 = MagicMock(campaign_id=cid_a, error_details='{"x":"success","linkedin":"skipped"}')
    job_a2 = MagicMock(campaign_id=cid_a, error_details='{"threads":"success_text_only"}')
    job_b_bad = MagicMock(campaign_id=cid_b, error_details="not-json{")
    job_b_ok = MagicMock(campaign_id=cid_b, error_details='{"facebook_page":"already_published"}')

    exec_res = MagicMock()
    exec_res.scalars.return_value.all.return_value = [job_a1, job_a2, job_b_bad, job_b_ok]
    exec_res.all.return_value = [(cid_a, "instagram")]  # what published_posts has
    session = AsyncMock()
    session.execute = AsyncMock(return_value=exec_res)

    result = await get_published_platforms_for_campaigns(session, [cid_a, cid_b])

    assert result[cid_a] == {"x", "threads", "instagram"}
    assert result[cid_b] == {"facebook_page"}


async def test_get_published_platforms_for_campaigns_empty_input():
    """Empty campaign_ids returns {} without hitting the DB."""
    from app.db.repositories.jobs import get_published_platforms_for_campaigns

    session = AsyncMock()
    result = await get_published_platforms_for_campaigns(session, [])

    assert result == {}
    session.execute.assert_not_called()


async def test_get_published_platforms_for_campaigns_filters_status_type_and_ids():
    """Guards the load-bearing WHERE clause: the query must restrict to complete
    publish/scheduled_publish jobs for the requested campaign ids. Without this,
    a dropped/inverted filter (leaking in-progress, non-publish, or other
    campaigns' jobs as 'published') would ship green."""
    from app.db.repositories.jobs import get_published_platforms_for_campaigns

    cid = uuid.uuid4()
    exec_res = MagicMock()
    exec_res.scalars.return_value.all.return_value = []
    session = AsyncMock()
    session.execute = AsyncMock(return_value=exec_res)

    await get_published_platforms_for_campaigns(session, [cid])

    jobs, posts = (call.args[0] for call in session.execute.call_args_list)
    assert "published_posts.campaign_id in" in str(posts.compile(compile_kwargs={"literal_binds": True})).lower()
    sql = str(jobs.compile(compile_kwargs={"literal_binds": True})).lower()
    assert "jobs.status" in sql and "complete" in sql
    assert "jobs.job_type" in sql and "publish" in sql
    assert "jobs.campaign_id" in sql


@pytest.fixture
def storage_url(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setattr(settings, "MEDIA_FETCH_EXTRA_HOSTS", "")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/new.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://proj.supabase.co/storage/v1/object/public/article-images/c/a.png",
        "https://proj.supabase.co/storage/v1/object/public/campaign-documents/c/a.pdf",
    ],
)
def test_campaign_image_patch_refuses_urls_outside_storage(storage_url, url):
    """FN-1: only our own stored media can become the campaign (and pool) image."""
    from pydantic import ValidationError

    from app.routers.campaigns import CampaignImagePatch

    with pytest.raises(ValidationError):
        CampaignImagePatch(image_url=url)


def test_campaign_image_patch_allows_clearing_the_image(storage_url):
    from app.routers.campaigns import CampaignImagePatch

    assert CampaignImagePatch(image_url=None).image_url is None


# ── PATCH /campaigns/{id}: Plan My Week fixes (blog title, Meta text) ────────

async def _patch(campaign, body, legs=()):
    from app.routers.campaigns import patch_campaign

    client = _make_client(client_id=campaign.client_id)
    db = AsyncMock()
    db.add = MagicMock()
    # No publish jobs: the blog is not published anywhere yet.
    db.execute = AsyncMock(return_value=MagicMock(**{"scalars.return_value.all.return_value": []}))
    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=list(legs))),
    ):
        result = await patch_campaign(
            campaign_id=campaign.id,
            body=body,
            current_user={"user_id": str(client.user_id)},
            db=db,
        )
    return result, db


async def test_patch_blog_title_replaces_the_first_h1_escaped_and_sanitised():
    campaign = _make_campaign()
    campaign.blog_html = '<h1 class="x">Old <em>title</em></h1><p>Body</p><h1>Second</h1><script>bad()</script>'
    _, db = await _patch(campaign, CampaignPatch(blog_title="  New <b>title</b> & more  "))
    html = campaign.blog_html
    assert html.startswith("<h1>New &lt;b&gt;title&lt;/b&gt; &amp; more</h1>")
    assert "<h1>Second</h1>" in html
    assert "<script" not in html
    db.commit.assert_awaited_once()


async def test_patch_blog_title_inserts_an_h1_when_there_is_none():
    campaign = _make_campaign()
    campaign.blog_html = "<p>Body</p>"
    await _patch(campaign, CampaignPatch(blog_title="Fresh"))
    assert campaign.blog_html == "<h1>Fresh</h1><p>Body</p>"


@pytest.mark.parametrize("blog_html", [None, ""])
async def test_patch_blog_title_without_a_blog_is_422_no_blog_post(blog_html):
    campaign = _make_campaign()
    campaign.blog_html = blog_html
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, CampaignPatch(blog_title="Title"))
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "NO_BLOG_POST"


def test_blog_title_longer_than_300_characters_is_refused():
    from pydantic import ValidationError

    CampaignPatch(blog_title="t" * 300)
    with pytest.raises(ValidationError):
        CampaignPatch(blog_title="t" * 301)


async def test_patch_blog_html_and_title_together_applies_the_html_first():
    campaign = _make_campaign()
    campaign.blog_html = "<h1>Old</h1><p>Old body</p>"
    await _patch(campaign, CampaignPatch(blog_html="<h1>Draft</h1><p>New body</p>", blog_title="Final"))
    assert campaign.blog_html == "<h1>Final</h1><p>New body</p>"


def _in_flight_leg(platform):
    from app.services import video_publish as vp

    return SimpleNamespace(
        platform=platform, status="pending", post_format="video", media_refs=[],
        meta={"publish_continuation": {"job_id": "j", "kind": "uploading", "next_run_at": vp.wall_now() + 5}},
    )


@pytest.mark.parametrize(
    ("field", "leg_platform"),
    [("facebook_post", "facebook_page"), ("instagram_caption", "instagram"), ("threads_post", "threads")],
)
async def test_patch_meta_text_is_refused_while_its_leg_publishes(field, leg_platform):
    campaign = _make_campaign()
    setattr(campaign, field, "old")
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, CampaignPatch(**{field: "new"}), legs=[_in_flight_leg(leg_platform)])
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "MEDIA_PUBLISH_IN_PROGRESS"
    assert getattr(campaign, field) == "old"


@pytest.mark.parametrize("leg_platform", ["wordpress", "wordpress-com", "webflow"])
async def test_patch_blog_title_is_refused_while_a_blog_leg_publishes(leg_platform):
    campaign = _make_campaign()
    campaign.blog_html = "<h1>Old</h1>"
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, CampaignPatch(blog_title="New"), legs=[_in_flight_leg(leg_platform)])
    assert exc.value.status_code == 409
    assert campaign.blog_html == "<h1>Old</h1>"


async def test_patch_empty_blog_title_is_422():
    campaign = _make_campaign()
    campaign.blog_html = "<h1>Old</h1>"
    with pytest.raises(HTTPException) as exc:
        await _patch(campaign, CampaignPatch(blog_title="   "))
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["message"] == "Enter a title."
    assert campaign.blog_html == "<h1>Old</h1>"


@pytest.mark.parametrize("field", ["facebook_post", "instagram_caption", "threads_post"])
async def test_patch_meta_and_threads_text_is_persisted(field):
    campaign = _make_campaign()
    setattr(campaign, field, "old")
    _, db = await _patch(campaign, CampaignPatch(**{field: "new text"}))
    assert getattr(campaign, field) == "new text"
    db.commit.assert_awaited_once()


# ── Plan My Week: reject guard and POST /campaigns/{id}/restore ─────────────

def _plan_db(roadmap_status, *, missing=False):
    """A session whose locked plan-row query returns the post's roadmap."""
    from app.db.repositories.models import RoadmapStatus

    db = AsyncMock()
    roadmap = None
    if not missing:
        roadmap = MagicMock()
        roadmap.status = RoadmapStatus(roadmap_status)
    result = MagicMock()
    result.scalars.return_value.first.return_value = roadmap
    db.execute = AsyncMock(return_value=result)
    return db


def _plan_post(client, status):
    campaign = _make_campaign(client_id=client.id)
    campaign.roadmap_id = uuid.uuid4()
    campaign.status = status
    return campaign


async def _call(action, campaign, client, user_id, db):
    from app.routers.campaigns import RejectRequest, reject_campaign, restore_campaign

    with (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=client)),
    ):
        if action == "reject":
            return await reject_campaign(
                campaign_id=campaign.id,
                body=RejectRequest(reason=None),
                current_user={"user_id": str(user_id)},
                db=db,
            )
        return await restore_campaign(
            campaign_id=campaign.id,
            current_user={"user_id": str(user_id)},
            db=db,
        )


@pytest.mark.parametrize(
    "action,start,plan_status,message",
    [
        # Batch 13: one PLAN_NOT_EDITABLE body for every week plan refusal.
        ("reject", "pending_approval", "approved", "This post is already scheduled with its week plan."),
        ("restore", "rejected", "approved", "This post was removed from its week plan."),
        ("reject", "pending_approval", "pending", "This week plan is not ready yet."),
        ("reject", "pending_approval", "generating", "This week plan is not ready yet."),
        ("reject", "pending_approval", "failed", "This week plan did not finish."),
        ("restore", "rejected", "pending", "This week plan is not ready yet."),
        ("restore", "rejected", "failed", "This week plan did not finish."),
    ],
)
async def test_plan_post_refused_with_409_when_plan_not_ready(action, start, plan_status, message):
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, start)
    db = _plan_db(plan_status)

    with pytest.raises(HTTPException) as exc_info:
        await _call(action, campaign, client, user_id, db)

    assert exc_info.value.status_code == 409
    error = exc_info.value.detail["error"]
    assert error["code"] == "PLAN_NOT_EDITABLE"
    assert error["message"] == message
    assert error["detail"]["plan_status"] == plan_status
    assert campaign.status == start
    db.commit.assert_not_awaited()


@pytest.mark.parametrize("action,start", [("reject", "pending_approval"), ("restore", "rejected")])
async def test_plan_post_locks_the_plan_row(action, start):
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, start)
    db = _plan_db("ready")

    await _call(action, campaign, client, user_id, db)

    sql = str(db.execute.await_args_list[0].args[0])
    assert "FROM roadmaps" in sql
    assert "FOR UPDATE" in sql
    db.commit.assert_awaited_once()


async def test_reject_plan_post_on_ready_plan_rejects():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, "pending_approval")

    result = await _call("reject", campaign, client, user_id, _plan_db("ready"))

    assert result.status == "rejected"
    assert campaign.status == "rejected"


async def test_reject_plan_post_with_missing_roadmap_row_rejects():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, "pending_approval")

    result = await _call("reject", campaign, client, user_id, _plan_db("ready", missing=True))

    assert result.status == "rejected"


async def test_restore_moves_rejected_plan_post_back_to_pending():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, "rejected")
    campaign.rejection_reason = "Removed from plan"
    campaign.updated_at = None
    db = _plan_db("ready")

    result = await _call("restore", campaign, client, user_id, db)

    assert campaign.status == "pending_approval"
    assert campaign.rejection_reason is None
    assert campaign.updated_at is not None
    assert result.status == "pending_approval"
    db.commit.assert_awaited_once()


async def test_restore_with_missing_roadmap_row_restores():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, "rejected")

    result = await _call("restore", campaign, client, user_id, _plan_db("ready", missing=True))

    assert result.status == "pending_approval"


async def test_restore_returns_400_when_post_not_rejected():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _plan_post(client, "pending_approval")

    with pytest.raises(HTTPException) as exc_info:
        await _call("restore", campaign, client, user_id, _plan_db("ready"))

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["error"]["code"] == "INVALID_STATUS_TRANSITION"


async def test_restore_returns_400_for_a_post_outside_a_plan():
    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    campaign = _make_campaign(client_id=client.id)
    campaign.roadmap_id = None
    campaign.status = "rejected"
    db = _plan_db("ready")

    with pytest.raises(HTTPException) as exc_info:
        await _call("restore", campaign, client, user_id, db)

    assert exc_info.value.status_code == 400
    assert campaign.status == "rejected"
    db.commit.assert_not_awaited()


async def test_restore_returns_404_when_campaign_missing():
    from app.routers.campaigns import restore_campaign

    with patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc_info:
            await restore_campaign(
                campaign_id=uuid.uuid4(),
                current_user={"user_id": str(uuid.uuid4())},
                db=AsyncMock(),
            )

    assert exc_info.value.status_code == 404


async def test_restore_returns_404_when_not_owned():
    user_id = uuid.uuid4()
    other_client = _make_client(user_id=uuid.uuid4())
    campaign = _plan_post(other_client, "rejected")
    db = _plan_db("ready")

    with pytest.raises(HTTPException) as exc_info:
        await _call("restore", campaign, other_client, user_id, db)

    assert exc_info.value.status_code == 404
    assert campaign.status == "rejected"
    db.execute.assert_not_awaited()
