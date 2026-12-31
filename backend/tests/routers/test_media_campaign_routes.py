"""Post my media routes (batch 10): owner scoping, token abuse, staging, plan, create, gates, delete."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.schemas.media_campaign import (
    MediaCampaignCreateRequest,
    MediaPlanRequest,
    StagedDeleteRequest,
    StagedVideoConfirmRequest,
    StagedVideoUploadRequest,
)
from app.services import media_campaign as mc
from app.services import media_staging as ms
from tests.services.test_media_staging import CLIENT, FACTS, USER, image_token, video_token

R = "app.routers.media_campaigns"
_JPG = b"\xff\xd8\xff" + b"\x00" * 100


def _user(user_id=USER):
    return {"user_id": str(user_id)}


def _db(owner_id=USER, found=True):
    client = MagicMock()
    client.id, client.user_id = CLIENT, owner_id
    result = MagicMock()
    result.scalar_one_or_none.return_value = client if found else None
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    db.add = MagicMock()
    return db


def _upload(filename="photo.jpg", content=_JPG):
    f = MagicMock()
    f.filename = filename
    f.read = AsyncMock(return_value=content)
    return f


# ── Scoping ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("owner, found, status", [(uuid.uuid4(), True, 403), (USER, False, 404)])
async def test_every_route_is_owner_scoped(owner, found, status):
    from app.routers import media_campaigns as routes

    calls = [
        lambda db: routes.stage_media_image(CLIENT, _upload(), _user(), db),
        lambda db: routes.start_media_video_upload(
            CLIENT, StagedVideoUploadRequest(filename="a.mp4", content_type="video/mp4", byte_size=10), _user(), db
        ),
        lambda db: routes.confirm_media_video_upload(CLIENT, "x", StagedVideoConfirmRequest(upload_token="t"), _user(), db),
        lambda db: routes.delete_staged_media(CLIENT, StagedDeleteRequest(token="t"), _user(), db),
        lambda db: routes.plan_media_campaign(CLIENT, MediaPlanRequest(items=[image_token()]), _user(), db),
        lambda db: routes.create_media_campaign(
            CLIENT, MediaCampaignCreateRequest(items=[image_token()], platforms=[{"platform": "x", "post_format": "feed"}]),
            BackgroundTasks(), _user(), db,
        ),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            await call(_db(owner_id=owner, found=found))
        assert exc.value.status_code == status


# ── Staging ──────────────────────────────────────────────────────────────────


async def test_image_upload_validates_then_stages():
    from app.routers.media_campaigns import stage_media_image

    upload = AsyncMock()
    with patch("app.services.media_staging.supabase_storage.upload_file", upload):
        res = await stage_media_image(CLIENT, _upload(), _user(), _db())
    assert res.kind == "image" and res.name == "photo.jpg" and res.token and res.url
    assert upload.await_args.args[1].startswith(f"{CLIENT}/media-staging/")
    assert ms.read_token(res.token, client_id=CLIENT, user_id=USER).url == res.url


async def test_image_upload_refuses_bad_bytes_before_storage():
    from app.routers.media_campaigns import stage_media_image

    upload = AsyncMock()
    with patch("app.services.media_staging.supabase_storage.upload_file", upload):
        with pytest.raises(HTTPException) as exc:
            await stage_media_image(CLIENT, _upload("photo.png", b"MZ" + b"\x00" * 50), _user(), _db())
    assert exc.value.status_code == 400
    upload.assert_not_awaited()


async def test_video_sign_and_confirm_round_trip():
    from app.routers.media_campaigns import confirm_media_video_upload, start_media_video_upload

    with patch("app.services.media_staging.supabase_storage.ensure_public_bucket", AsyncMock()), patch(
        "app.services.media_staging.supabase_storage.create_signed_upload", AsyncMock(return_value="tus")
    ), patch("app.services.media_staging.supabase_storage.resumable_upload_endpoint", MagicMock(return_value="https://tus")):
        signed = await start_media_video_upload(
            CLIENT, StagedVideoUploadRequest(filename="a.mp4", content_type="video/mp4", byte_size=5000), _user(), _db()
        )
    assert signed.upload.object_name == f"media-staging/{CLIENT}/{signed.staged_id}.mp4"
    with patch("app.services.media_staging.video_assets.verify_stored_video", AsyncMock(return_value=dict(FACTS))):
        ready = await confirm_media_video_upload(
            CLIENT, signed.staged_id, StagedVideoConfirmRequest(upload_token=signed.upload_token), _user(), _db()
        )
    assert ready.kind == "video" and ready.status == "ready" and ready.duration_seconds == 20.0
    assert ready.width == 1080 and ready.height == 1920
    assert ms.read_token(ready.token, client_id=CLIENT, user_id=USER).state == "ready"


async def test_video_sign_refusal_maps_to_its_status():
    from app.routers.media_campaigns import start_media_video_upload

    with pytest.raises(HTTPException) as exc:
        await start_media_video_upload(
            CLIENT, StagedVideoUploadRequest(filename="a.avi", content_type="video/x-msvideo", byte_size=5), _user(), _db()
        )
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "VIDEO_TYPE_NOT_ALLOWED"


async def test_confirm_with_another_clients_upload_token_is_403():
    from app.routers.media_campaigns import confirm_media_video_upload

    foreign = video_token(client_id=uuid.uuid4(), state="pending")
    with pytest.raises(HTTPException) as exc:
        await confirm_media_video_upload(CLIENT, "x", StagedVideoConfirmRequest(upload_token=foreign), _user(), _db())
    assert exc.value.status_code == 403


async def test_delete_removes_the_staged_object_even_when_expired_but_never_another_clients():
    from datetime import timedelta

    from app.routers.media_campaigns import delete_staged_media

    delete = AsyncMock()
    token = image_token(expires_in=-timedelta(minutes=5))
    with patch("app.services.media_staging.supabase_storage.delete_file", delete):
        res = await delete_staged_media(CLIENT, StagedDeleteRequest(token=token), _user(), _db())
        assert res.status_code == 204
        delete.assert_awaited_once_with("article-images", ms.read_token(token, client_id=CLIENT, user_id=USER, allow_expired=True).path)
        delete.reset_mock()
        with pytest.raises(HTTPException) as exc:
            await delete_staged_media(CLIENT, StagedDeleteRequest(token=image_token(client_id=uuid.uuid4())), _user(), _db())
    assert exc.value.status_code == 403
    delete.assert_not_awaited()


# ── Plan ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("keys", ["", "set"])
async def test_plan_returns_rows_and_unconnected(monkeypatch, keys):
    """YouTube is only offered where it can be connected (Story 32-6)."""
    from app.core.config import settings
    from app.routers.media_campaigns import plan_media_campaign

    for name in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"):
        monkeypatch.setattr(settings, name, keys)

    with patch(f"{R}.connected_platforms", AsyncMock(return_value=["instagram", "linkedin"])):
        res = await plan_media_campaign(CLIENT, MediaPlanRequest(items=[video_token()]), _user(), _db())
    by = {r.platform: r for r in res.platforms}
    assert by["instagram"].chosen_format == "reel" and by["linkedin"].chosen_format == "video"
    assert by["instagram"].formats[0].label == "Reel"
    assert {u.platform for u in res.unconnected} == {"x", "facebook_page", "threads"} | ({"youtube"} if keys else set())


@pytest.mark.parametrize("route", ["plan", "create"])
async def test_a_token_from_another_client_is_refused_and_nothing_is_created(route):
    from app.routers.media_campaigns import create_media_campaign, plan_media_campaign

    foreign = image_token(client_id=uuid.uuid4())
    create = AsyncMock()
    with patch(f"{R}.connected_platforms", AsyncMock(return_value=["x"])), patch(
        f"{R}.media_campaign.create_media_campaign", create
    ):
        with pytest.raises(HTTPException) as exc:
            if route == "plan":
                await plan_media_campaign(CLIENT, MediaPlanRequest(items=[image_token(), foreign]), _user(), _db())
            else:
                await create_media_campaign(
                    CLIENT,
                    MediaCampaignCreateRequest(items=[foreign], platforms=[{"platform": "x", "post_format": "feed"}]),
                    BackgroundTasks(), _user(), _db(),
                )
    assert exc.value.status_code == 403 and exc.value.detail["error"]["code"] == "STAGED_FILE_FORBIDDEN"
    create.assert_not_awaited()


async def test_plan_refuses_an_expired_token_with_410():
    from datetime import timedelta

    from app.routers.media_campaigns import plan_media_campaign

    with pytest.raises(HTTPException) as exc:
        await plan_media_campaign(
            CLIENT, MediaPlanRequest(items=[image_token(expires_in=-timedelta(seconds=1))]), _user(), _db()
        )
    assert exc.value.status_code == 410
    assert exc.value.detail["error"]["message"] == "This file expired. Add it again."


# ── Create ───────────────────────────────────────────────────────────────────


async def _create(
    body, *, trial=None, limit=None, create=None, connected=("instagram", "linkedin", "threads"), existing=None,
    response=None, lock=None,
):
    from app.routers.media_campaigns import create_media_campaign

    created = MagicMock()
    created.campaign.id = uuid.uuid4()
    created.job_id = uuid.uuid4()
    create = create or AsyncMock(return_value=created)
    tasks = BackgroundTasks()
    with patch(f"{R}.connected_platforms", AsyncMock(return_value=list(connected))), patch(
        f"{R}.check_trial_not_expired", trial or AsyncMock()
    ), patch(f"{R}.check_campaign_limit", limit or AsyncMock()), patch(
        f"{R}.media_campaign.create_media_campaign", create
    ), patch(f"{R}.media_campaign.lock_media_create", lock or AsyncMock()), patch(
        f"{R}.media_campaign.find_existing_media_campaign", AsyncMock(return_value=existing)
    ):
        res = await create_media_campaign(CLIENT, body, tasks, _user(), _db(), response=response)
    return res, tasks, create


async def test_create_revalidates_the_choice_and_starts_the_copy_job():
    body = MediaCampaignCreateRequest(
        items=[video_token(facts={**FACTS, "duration_seconds": 370.0})],
        platforms=[{"platform": "instagram", "post_format": "reel"}],
        text_only=["threads"],
        note="  Behind the scenes  ",
    )
    res, tasks, create = await _create(body)
    kwargs = create.await_args.kwargs
    assert kwargs["choice"].selected == [{"platform": "instagram", "post_format": "reel"}]
    assert kwargs["choice"].text_only == ["threads"] and kwargs["note"] == "Behind the scenes"
    assert kwargs["client_id"] == CLIENT and len(kwargs["files"]) == 1
    assert len(tasks.tasks) == 1 and tasks.tasks[0].args == (res.job_id,)


@pytest.mark.parametrize(
    "platforms, text_only, code",
    [
        ([{"platform": "threads", "post_format": "video"}], [], "FORMAT_DOES_NOT_FIT"),
        ([], ["threads"], "NO_MEDIA_PLATFORM"),
        ([{"platform": "x", "post_format": "video"}], [], "PLATFORM_NOT_CONNECTED"),
    ],
)
async def test_create_refuses_choices_the_plan_does_not_allow(platforms, text_only, code):
    body = MediaCampaignCreateRequest(
        items=[video_token(facts={**FACTS, "duration_seconds": 370.0})], platforms=platforms, text_only=text_only
    )
    create = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _create(body, create=create)
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == code
    create.assert_not_awaited()


async def test_create_applies_the_trial_gate_and_the_campaign_limit_inside_the_service():
    body = MediaCampaignCreateRequest(items=[video_token()], platforms=[{"platform": "instagram", "post_format": "reel"}])
    trial = AsyncMock(side_effect=HTTPException(status_code=403, detail={"error": {"code": "TRIAL_EXPIRED"}}))
    create = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await _create(body, trial=trial, create=create)
    assert exc.value.status_code == 403
    create.assert_not_awaited()

    limit = AsyncMock(side_effect=HTTPException(status_code=400, detail={"error": {"code": "CAMPAIGN_LIMIT_EXCEEDED"}}))

    async def run(db, *, reserve, **kw):
        await reserve()

    with pytest.raises(HTTPException) as exc:
        await _create(body, limit=limit, create=AsyncMock(side_effect=run))
    assert exc.value.status_code == 400
    limit.assert_awaited_once()


async def test_create_storage_refusal_maps_to_its_status():
    body = MediaCampaignCreateRequest(items=[video_token()], platforms=[{"platform": "instagram", "post_format": "reel"}])
    refused = AsyncMock(side_effect=mc.MediaCampaignRefused("STAGED_FILE_EXPIRED", ms.EXPIRED_MESSAGE, 410))
    with pytest.raises(HTTPException) as exc:
        await _create(body, create=refused)
    assert exc.value.status_code == 410 and exc.value.detail["error"]["code"] == "STAGED_FILE_EXPIRED"


async def test_a_repeat_create_returns_the_existing_campaign_with_200_and_copies_nothing():
    from fastapi import Response

    existing = mc.ExistingMediaCampaign(campaign_id=uuid.uuid4(), job_id=uuid.uuid4())
    body = MediaCampaignCreateRequest(items=[video_token()], platforms=[{"platform": "instagram", "post_format": "reel"}])
    response = Response()
    order = []
    lock = AsyncMock(side_effect=lambda *a: order.append("lock"))
    res, tasks, create = await _create(body, existing=existing, response=response, lock=lock)
    assert (res.campaign_id, res.job_id) == (existing.campaign_id, existing.job_id)
    assert response.status_code == 200 and order == ["lock"]
    create.assert_not_awaited()
    assert tasks.tasks == []


async def test_a_new_create_keeps_201_and_takes_the_lock_first():
    from fastapi import Response

    body = MediaCampaignCreateRequest(items=[video_token()], platforms=[{"platform": "instagram", "post_format": "reel"}])
    response = Response()
    response.status_code = None  # as FastAPI injects it: unset until a route sets it
    lock = AsyncMock()
    _, _, create = await _create(body, response=response, lock=lock)
    lock.assert_awaited_once()
    create.assert_awaited_once()
    assert response.status_code is None  # the route's default 201 applies


async def test_expired_tokens_are_all_named_in_the_410():
    from datetime import timedelta

    from app.routers.media_campaigns import plan_media_campaign

    old = [image_token(expires_in=-timedelta(seconds=1)), image_token(expires_in=-timedelta(minutes=3))]
    with pytest.raises(HTTPException) as exc:
        await plan_media_campaign(CLIENT, MediaPlanRequest(items=[image_token(), *old]), _user(), _db())
    error = exc.value.detail["error"]
    assert exc.value.status_code == 410 and error["code"] == "STAGED_FILE_EXPIRED"
    assert error["detail"] == {"tokens": old} and "tokens" not in {k for k in error if k != "detail"}


async def test_a_staged_file_gone_at_copy_names_its_token():
    token = video_token()
    gone = mc.MediaCampaignRefused("STAGED_FILE_EXPIRED", ms.EXPIRED_MESSAGE, 410, tokens=[token])
    body = MediaCampaignCreateRequest(items=[token], platforms=[{"platform": "instagram", "post_format": "reel"}])
    with pytest.raises(HTTPException) as exc:
        await _create(body, create=AsyncMock(side_effect=gone))
    assert exc.value.status_code == 410 and exc.value.detail["error"]["detail"] == {"tokens": [token]}


async def test_a_staging_token_used_as_a_session_is_refused_with_401():
    from starlette.requests import Request as StarletteRequest

    from app.core.dependencies import get_current_user
    from app.core.security import decode_session_token
    from app.routers.media_campaigns import plan_media_campaign

    token = image_token()
    scope = {"type": "http", "headers": [(b"cookie", f"session={token}".encode())], "method": "POST", "path": "/"}
    with pytest.raises(HTTPException) as exc:
        await get_current_user(StarletteRequest(scope))
    assert exc.value.status_code == 401
    # The route itself refuses such claims too.
    claims = decode_session_token(token)
    with pytest.raises(HTTPException) as exc:
        await plan_media_campaign(CLIENT, MediaPlanRequest(items=[token]), claims, _db())
    assert exc.value.status_code == 401


def test_every_route_is_rate_limited_per_session():
    import ast
    import inspect

    from app.routers import media_campaigns as routes

    tree = ast.parse(inspect.getsource(routes))
    limited = {}
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef):
            for deco in node.decorator_list:
                if isinstance(deco, ast.Call) and ast.unparse(deco.func) == "limiter.limit":
                    keys = {k.arg: ast.unparse(k.value) for k in deco.keywords}
                    limited[node.name] = (ast.unparse(deco.args[0]), keys.get("key_func"))
    assert limited == {
        "stage_media_image": ("IMAGE_UPLOAD_RATE_LIMIT", "_session_key"),
        "start_media_video_upload": ("SIGN_RATE_LIMIT", "_session_key"),
        "confirm_media_video_upload": ("CONFIRM_RATE_LIMIT", "_session_key"),
        "delete_staged_media": ("DELETE_RATE_LIMIT", "_session_key"),
        "plan_media_campaign": ("PLAN_RATE_LIMIT", "_session_key"),
        "create_media_campaign": ("CREATE_RATE_LIMIT", "_session_key"),
    }
    # slowapi needs the request argument on every limited route.
    for name in limited:
        assert "request" in inspect.signature(getattr(routes, name)).parameters


def test_the_note_is_capped_at_2000_characters():
    from pydantic import ValidationError

    from app.schemas.media_campaign import NOTE_MAX_CHARS, TOKEN_MAX_CHARS

    MediaCampaignCreateRequest(items=["t"], note="a" * NOTE_MAX_CHARS)
    with pytest.raises(ValidationError):
        MediaCampaignCreateRequest(items=["t"], note="a" * (NOTE_MAX_CHARS + 1))
    MediaPlanRequest(items=["t" * TOKEN_MAX_CHARS])
    with pytest.raises(ValidationError):
        MediaPlanRequest(items=["t" * (TOKEN_MAX_CHARS + 1)])
    assert ms.TOKEN_MAX_CHARS == TOKEN_MAX_CHARS


def test_the_router_is_registered():
    from app.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/v1/clients/{client_id}/media-staging/images" in paths
    assert "/api/v1/clients/{client_id}/media-staging/videos/{staged_id}/confirm" in paths
    assert "/api/v1/clients/{client_id}/media-campaigns/plan" in paths
    assert "/api/v1/clients/{client_id}/media-campaigns" in paths
    assert "/api/v1/clients/{client_id}/media-staging" in paths
