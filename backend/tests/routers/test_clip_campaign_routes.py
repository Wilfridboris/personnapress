"""Clip to Campaign routes (Story 31.10): 404s, every 409, lock shape, gates, success, preview, retry."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.services.clipping import clip_campaign as cc
from tests.routers.test_clips_router import C, R, _recording, _user, db, owner  # noqa: F401
from tests.services.test_clip_campaign import _exported_clip, linkedin_has_no_video  # noqa: F401


def _setup(owner, **kw):
    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _exported_clip(**kw)
    clip.recording_id, clip.client_id = rec.id, client.id
    clip.export["storage_path"] = f"clip-exports/{client.id}/{rec.id}/{clip.id}-export-e1.mp4"
    return user_id, client, rec, clip


def _patches(client, rec, clip, *, trial=None, limit=None, platforms=("instagram", "linkedin")):
    return [
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.check_trial_not_expired", trial or AsyncMock()),
        patch(f"{C}.check_campaign_limit", limit or AsyncMock()),
        patch(f"{C}.clip_campaign.connected_platforms", AsyncMock(return_value=list(platforms))),
    ]


async def _post(user_id, client, rec, clip, db, *, create=None, **kw):
    from app.routers.clips import create_clip_campaign

    created = MagicMock()
    created.campaign.id = uuid.uuid4()
    created.job_id = uuid.uuid4()
    create = create or AsyncMock(return_value=created)
    tasks = BackgroundTasks()
    ps = _patches(client, rec, clip, **kw) + [patch(f"{C}.clip_campaign.create_campaign_from_clip", create)]
    for p in ps:
        p.start()
    try:
        res = await create_clip_campaign(client.id, rec.id, clip.id, tasks, _user(user_id), db)
        return res, tasks, create
    finally:
        for p in ps:
            p.stop()


async def test_success_returns_payload_and_starts_the_copy_job(owner, db, linkedin_has_no_video):
    user_id, client, rec, clip = _setup(owner)
    res, tasks, create = await _post(user_id, client, rec, clip, db)
    assert res.platforms[0].platform == "instagram" and res.platforms[0].post_format == "reel"
    assert res.skipped[0].platform == "linkedin" and res.skipped[0].reason
    assert len(tasks.tasks) == 1 and tasks.tasks[0].args == (res.job_id,)
    plan = create.await_args.kwargs["plan"]
    assert [s["platform"] for s in plan.selected] == ["instagram"]


async def test_clip_row_is_locked_before_any_check(owner, db):
    from app.routers.clips import create_clip_campaign

    user_id, client, rec, clip = _setup(owner)
    get_clip = AsyncMock(return_value=clip)
    created = MagicMock()
    created.campaign.id = uuid.uuid4()
    created.job_id = uuid.uuid4()
    ps = _patches(client, rec, clip)
    ps[2] = patch(f"{C}.get_clip", get_clip)
    ps.append(patch(f"{C}.clip_campaign.create_campaign_from_clip", AsyncMock(return_value=created)))
    for p in ps:
        p.start()
    try:
        await create_clip_campaign(client.id, rec.id, clip.id, BackgroundTasks(), _user(user_id), db)
    finally:
        for p in ps:
            p.stop()
    assert get_clip.await_args.kwargs.get("for_update") is True


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"status": "discarded"}, "CLIP_DISCARDED"),
        ({"export_state": None}, "CLIP_NOT_EXPORTED"),
        ({"export_stale": True}, "EXPORT_STALE"),
    ],
)
async def test_refusals_are_409_with_plain_messages_and_create_nothing(owner, db, changes, code):
    user_id, client, rec, clip = _setup(owner, **changes)
    create = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _post(user_id, client, rec, clip, db, create=create)
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == code
    assert exc.value.detail["error"]["message"]
    db.rollback.assert_awaited()
    create.assert_not_awaited()


async def test_already_linked_returns_409_with_the_campaign_id(owner, db):
    linked = uuid.uuid4()
    user_id, client, rec, clip = _setup(owner, campaign_id=linked)
    create = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _post(user_id, client, rec, clip, db, create=create)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["code"] == "CLIP_ALREADY_IN_CAMPAIGN"
    assert exc.value.detail["error"]["detail"]["campaign_id"] == str(linked)
    create.assert_not_awaited()


async def test_a_deleted_campaign_nulls_the_link_so_a_new_one_can_be_made(owner, db):
    user_id, client, rec, clip = _setup(owner, campaign_id=None)  # SET NULL after the delete
    _, _, create = await _post(user_id, client, rec, clip, db)
    create.assert_awaited_once()


async def test_trial_and_campaign_limit_gates_apply(owner, db):
    user_id, client, rec, clip = _setup(owner)
    trial = AsyncMock(side_effect=HTTPException(status_code=403, detail={"error": {"code": "TRIAL_EXPIRED"}}))
    with pytest.raises(HTTPException) as exc:
        await _post(user_id, client, rec, clip, db, trial=trial)
    assert exc.value.status_code == 403
    limit = AsyncMock(side_effect=HTTPException(status_code=400, detail={"error": {"code": "CAMPAIGN_LIMIT_EXCEEDED"}}))

    async def create(db, clip, *, source, plan, reserve):
        await reserve()  # the service runs the locking gate after its copy

    with pytest.raises(HTTPException) as exc:
        await _post(user_id, client, rec, clip, db, limit=limit, create=AsyncMock(side_effect=create))
    assert exc.value.status_code == 400
    limit.assert_awaited_once()


async def test_storage_refusal_maps_to_its_status(owner, db):
    user_id, client, rec, clip = _setup(owner)
    create = AsyncMock(side_effect=cc.ClipCampaignRefused("STORAGE_UNAVAILABLE", cc.STORAGE_UNAVAILABLE, 503))
    with pytest.raises(HTTPException) as exc:
        await _post(user_id, client, rec, clip, db, create=create)
    assert exc.value.status_code == 503 and exc.value.detail["error"]["code"] == "STORAGE_UNAVAILABLE"


async def test_foreign_client_recording_or_clip_is_404(owner, db):
    from app.routers.clips import create_clip_campaign, get_clip_campaign

    user_id, client, rec, clip = _setup(owner)
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=rec)):
        with pytest.raises(HTTPException) as exc:
            await create_clip_campaign(client.id, rec.id, clip.id, BackgroundTasks(), stranger, db)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await get_clip_campaign(client.id, rec.id, clip.id, stranger, db)
        assert exc.value.status_code == 404
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(
        f"{R}.get_recording", AsyncMock(return_value=rec)
    ), patch(f"{C}.get_clip", AsyncMock(return_value=None)):
        with pytest.raises(HTTPException) as exc:
            await create_clip_campaign(client.id, rec.id, uuid.uuid4(), BackgroundTasks(), _user(user_id), db)
        assert exc.value.status_code == 404


async def test_preview_route(owner, db, linkedin_has_no_video):
    from app.routers.clips import get_clip_campaign

    user_id, client, rec, clip = _setup(owner)
    ps = _patches(client, rec, clip)
    for p in ps:
        p.start()
    try:
        out = await get_clip_campaign(client.id, rec.id, clip.id, _user(user_id), db)
    finally:
        for p in ps:
            p.stop()
    assert out.can_create and out.platforms[0].label and out.skipped[0].platform == "linkedin"
    assert out.campaign_id is None


# ── Retry (campaign side) ────────────────────────────────────────────────────

CR = "app.routers.campaigns"


def _campaign(client_id, origin=None, status="pending_approval"):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id
    c.status = status
    c.origin = origin if origin is not None else {"type": "clip", "clip_id": str(uuid.uuid4())}
    for col in ("x_post", "linkedin_post", "instagram_caption", "facebook_post", "threads_post"):
        setattr(c, col, None)
    return c


async def test_retry_joins_an_active_job_or_starts_one(owner, db):
    from app.routers.campaigns import retry_clip_copy

    user_id, client = owner
    campaign = _campaign(client.id)
    job = MagicMock(id=uuid.uuid4())
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ), patch(f"{CR}.check_trial_not_expired", AsyncMock()), patch(
        f"{CR}.clip_copy.ensure_copy_job", AsyncMock(side_effect=[(job, True), (job, False)])
    ):
        tasks = BackgroundTasks()
        res = await retry_clip_copy(campaign.id, tasks, _user(user_id), db)
        assert res.job_id == job.id and len(tasks.tasks) == 1
        tasks = BackgroundTasks()
        res = await retry_clip_copy(campaign.id, tasks, _user(user_id), db)
        assert res.job_id == job.id and len(tasks.tasks) == 0


async def test_retry_refuses_normal_foreign_or_published_campaigns(owner, db):
    from app.routers.campaigns import retry_clip_copy

    user_id, client = owner
    cases = [
        (_campaign(client.id, origin={}), client, 404),
        (_campaign(client.id), MagicMock(user_id=uuid.uuid4()), 404),
        (_campaign(client.id, status="published"), client, 409),
    ]
    for campaign, owner_client, code in cases:
        with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
            f"{CR}.get_client", AsyncMock(return_value=owner_client)
        ):
            with pytest.raises(HTTPException) as exc:
                await retry_clip_copy(campaign.id, BackgroundTasks(), _user(user_id), db)
            assert exc.value.status_code == code


async def test_retry_with_every_text_written_is_409(owner, db):
    from app.routers.campaigns import retry_clip_copy

    user_id, client = owner
    campaign = _campaign(client.id)
    for col in ("x_post", "linkedin_post", "instagram_caption", "facebook_post", "threads_post"):
        setattr(campaign, col, "text")
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ):
        with pytest.raises(HTTPException) as exc:
            await retry_clip_copy(campaign.id, BackgroundTasks(), _user(user_id), db)
    assert exc.value.detail["error"]["code"] == "NOTHING_TO_DRAFT"


async def test_clip_campaigns_cannot_be_regenerated_or_revoiced_and_wait_to_be_approved(owner, db):
    from app.routers.campaigns import approve_campaign, regenerate_campaign, revoice_campaign

    user_id, client = owner
    campaign = _campaign(client.id)
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ), patch(f"{CR}.clip_copy.active_copy_job", AsyncMock(return_value=MagicMock())):
        for fn in (regenerate_campaign, revoice_campaign):
            with pytest.raises(HTTPException) as exc:
                await fn(campaign.id, BackgroundTasks(), _user(user_id), db)
            assert exc.value.detail["error"]["code"] == "CLIP_CAMPAIGN_USE_RETRY"
        with pytest.raises(HTTPException) as exc:
            await approve_campaign(campaign.id, _user(user_id), db)
        assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_COPY_RUNNING"


# ── Platform choice (Story 31.12) ────────────────────────────────────────────


async def _post_body(user_id, client, rec, clip, db, body, **kw):
    from app.routers.clips import create_clip_campaign

    created = MagicMock()
    created.campaign.id = uuid.uuid4()
    created.job_id = uuid.uuid4()
    create = AsyncMock(return_value=created)
    ps = _patches(client, rec, clip, **kw) + [patch(f"{C}.clip_campaign.create_campaign_from_clip", create)]
    for p in ps:
        p.start()
    try:
        res = await create_clip_campaign(client.id, rec.id, clip.id, BackgroundTasks(), _user(user_id), db, body)
        return res, create
    finally:
        for p in ps:
            p.stop()


async def test_chosen_platforms_shape_the_plan_and_the_response(owner, db, linkedin_has_no_video):
    from app.schemas.clip import ClipCampaignCreateRequest

    user_id, client, rec, clip = _setup(owner)
    res, create = await _post_body(
        user_id, client, rec, clip, db, ClipCampaignCreateRequest(platforms=["instagram", "linkedin"]),
    )
    plan = create.await_args.kwargs["plan"]
    assert plan.platforms() == ["instagram", "linkedin"]
    assert [p.platform for p in res.platforms] == ["instagram"]
    assert [p.platform for p in res.text_only] == ["linkedin"] and res.skipped == []


async def test_a_platform_not_connected_is_refused_before_anything_is_made(owner, db, linkedin_has_no_video):
    from app.schemas.clip import ClipCampaignCreateRequest

    user_id, client, rec, clip = _setup(owner)
    with pytest.raises(HTTPException) as exc:
        await _post_body(user_id, client, rec, clip, db, ClipCampaignCreateRequest(platforms=["instagram", "x"]))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "PLATFORM_NOT_CONNECTED"
    db.rollback.assert_awaited()


async def test_a_text_only_choice_alone_is_refused(owner, db, linkedin_has_no_video):
    from app.schemas.clip import ClipCampaignCreateRequest

    user_id, client, rec, clip = _setup(owner)
    with pytest.raises(HTTPException) as exc:
        await _post_body(user_id, client, rec, clip, db, ClipCampaignCreateRequest(platforms=["linkedin"]))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "NO_VIDEO_PLATFORM"


def test_create_request_refuses_extra_fields():
    from pydantic import ValidationError

    from app.schemas.clip import ClipCampaignCreateRequest

    with pytest.raises(ValidationError):
        ClipCampaignCreateRequest(platforms=["x"], legs=[])
    with pytest.raises(ValidationError):
        ClipCampaignCreateRequest(platforms=["myspace"])
    assert ClipCampaignCreateRequest(platforms=["x", "threads"]).platforms == ["x", "threads"]


async def test_retry_counts_only_the_chosen_platforms(owner, db):
    from app.routers.campaigns import retry_clip_copy

    user_id, client = owner
    campaign = _campaign(client.id, origin={"type": "clip", "clip_id": str(uuid.uuid4()), "platforms": ["x"]})
    campaign.x_post = "text"  # the only chosen platform already has text; the others stay empty by design
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ):
        with pytest.raises(HTTPException) as exc:
            await retry_clip_copy(campaign.id, BackgroundTasks(), _user(user_id), db)
    assert exc.value.detail["error"]["code"] == "NOTHING_TO_DRAFT"


def test_create_route_reads_platforms_from_the_top_level_json_body():
    # The browser sends {"platforms": [...]}; a single, non-embedded optional body model reads it as is.
    from app.routers.clips import router

    route = next(r for r in router.routes if getattr(r, "path", "").endswith("/clips/{clip_id}/campaign") and "POST" in r.methods)
    params = route.dependant.body_params
    assert [p.name for p in params] == ["body"]
    assert not getattr(params[0].field_info, "embed", False)
    assert params[0].field_info.default is None
