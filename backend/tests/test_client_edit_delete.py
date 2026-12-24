"""Unit tests for PATCH /clients/{id} and DELETE /clients/{id}."""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.schemas.client import ClientUpdate


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_client(user_id: uuid.UUID | None = None, name: str = "Acme", url: str | None = None):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id or uuid.uuid4()
    c.name = name
    c.website_url = url
    c.brand_voice_profile = None
    c.created_at = "2026-01-01T00:00:00Z"
    return c


def _db_scalar(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


def _db_scalar_one(value):
    r = MagicMock()
    r.scalar_one.return_value = value
    return r


# ── ClientUpdate schema ───────────────────────────────────────────────────────

async def test_client_update_schema_allows_all_none():
    obj = ClientUpdate()
    assert obj.name is None
    assert obj.website_url is None
    assert obj.confirm_url_change is False


async def test_client_update_schema_rejects_empty_name():
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        ClientUpdate(name="   ")


async def test_client_update_schema_rejects_bad_url():
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        ClientUpdate(website_url="not-a-url")


async def test_client_update_schema_accepts_valid_url():
    obj = ClientUpdate(name="Acme", website_url="https://example.com")
    assert obj.website_url == "https://example.com"
    assert obj.name == "Acme"


async def test_client_update_schema_empty_url_becomes_none():
    obj = ClientUpdate(website_url="  ")
    assert obj.website_url is None


# ── Repository: get_campaign_count ────────────────────────────────────────────

async def test_get_campaign_count_returns_integer():
    from app.db.repositories.clients import get_campaign_count

    db = AsyncMock()
    db.execute.return_value = _db_scalar_one(5)
    count = await get_campaign_count(db, uuid.uuid4())
    assert count == 5


async def test_get_campaign_count_returns_zero_when_none():
    from app.db.repositories.clients import get_campaign_count

    db = AsyncMock()
    db.execute.return_value = _db_scalar_one(0)
    count = await get_campaign_count(db, uuid.uuid4())
    assert count == 0


# ── Website address rules (Story 35-1), through the ASGI app ──────────────────

async def _clients_api(method, path, user_id, client=None, **json):
    import httpx
    from fastapi import FastAPI

    from app.core.dependencies import get_current_user
    from app.db.connection import get_session
    from app.routers import clients

    app = FastAPI()
    app.include_router(clients.router)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(user_id)}
    app.dependency_overrides[get_session] = lambda: AsyncMock()
    names = ("check_trial_not_expired", "check_client_limit", "create_client", "create_job", "update_client",
             "get_client", "get_active_ingestion_job_for_client", "get_campaign_count", "ingest_worker")
    mocks = {name: AsyncMock() for name in names}
    mocks["get_client"].return_value = mocks["update_client"].return_value = client
    mocks["get_active_ingestion_job_for_client"].return_value = None
    mocks["get_campaign_count"].return_value = 0
    with patch.multiple("app.routers.clients", **mocks):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
            return await http.request(method, path, json=json), mocks


@pytest.mark.parametrize("url,word", [
    ("https://user:secret@acme.com/", "password"), ("https://acme.com:8443/", "port"),
    ("http://127.0.0.1/", "not public"), ("http://2130706433/", "not public"), ("http://[fd00::1]/", "not public"),
])
async def test_an_unusable_website_is_refused_on_create_and_on_change(url, word):
    user_id = uuid.uuid4()
    client = _make_client(user_id, url="https://acme.com")
    for method, path in (("POST", "/clients"), ("PATCH", f"/clients/{client.id}")):
        resp, mocks = await _clients_api(method, path, user_id, client, name="Acme", website_url=url)
        assert resp.status_code == 422
        error = resp.json()["detail"]["error"]
        assert error["code"] == "INVALID_WEBSITE_URL" and word in error["message"] and "secret" not in error["message"]
        mocks["create_client"].assert_not_awaited()
        mocks["update_client"].assert_not_awaited()


async def test_a_client_with_an_old_unusable_website_can_still_be_renamed():
    user_id = uuid.uuid4()
    client = _make_client(user_id, url="http://192.168.1.4:8080/")
    resp, mocks = await _clients_api("PATCH", f"/clients/{client.id}", user_id, client,
                                     name="New name", website_url=client.website_url)
    assert resp.status_code == 200
    assert mocks["update_client"].await_args.kwargs == {"name": "New name"}


# ── Router: PATCH /clients/{client_id} ───────────────────────────────────────

@patch("app.routers.clients.get_client")
@patch("app.routers.clients.get_current_user")
async def test_patch_client_invalid_session_returns_401(mock_get_user, mock_get_client):
    from app.routers.clients import update_client_detail

    mock_get_user.return_value = {}  # missing user_id key
    db = AsyncMock()
    bg = MagicMock()

    with pytest.raises(HTTPException) as exc_info:
        await update_client_detail(uuid.uuid4(), ClientUpdate(name="X"), bg, {}, db)

    assert exc_info.value.status_code == 401


@patch("app.routers.clients.get_client")
async def test_patch_client_not_found_returns_404(mock_get_client):
    from app.routers.clients import update_client_detail

    mock_get_client.return_value = None
    user_id = uuid.uuid4()
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()
    bg = MagicMock()

    with pytest.raises(HTTPException) as exc_info:
        await update_client_detail(uuid.uuid4(), ClientUpdate(name="X"), bg, current_user, db)

    assert exc_info.value.status_code == 404


@patch("app.routers.clients.get_client")
async def test_patch_client_wrong_owner_returns_403(mock_get_client):
    from app.routers.clients import update_client_detail

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    mock_get_client.return_value = client
    current_user = {"user_id": str(requester_id)}
    db = AsyncMock()
    bg = MagicMock()

    with pytest.raises(HTTPException) as exc_info:
        await update_client_detail(client.id, ClientUpdate(name="X"), bg, current_user, db)

    assert exc_info.value.status_code == 403


@patch("app.routers.clients.get_campaign_count")
@patch("app.routers.clients.get_active_ingestion_job_for_client")
@patch("app.routers.clients.update_client")
@patch("app.routers.clients.get_client")
async def test_patch_client_name_only_does_not_trigger_reanalysis(
    mock_get_client, mock_update, mock_active_job, mock_campaign_count
):
    from app.routers.clients import update_client_detail

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id, name="Old Name", url="https://same.com")
    updated = _make_client(user_id=user_id, name="New Name", url="https://same.com")
    updated.id = client.id
    mock_get_client.return_value = client
    mock_update.return_value = updated
    mock_active_job.return_value = None
    mock_campaign_count.return_value = 0
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()
    bg = MagicMock()

    result = await update_client_detail(
        client.id, ClientUpdate(name="New Name"), bg, current_user, db
    )

    assert result.name == "New Name"
    db.commit.assert_called_once()
    bg.add_task.assert_not_called()


@patch("app.routers.clients.get_client")
async def test_patch_client_url_change_without_confirm_returns_requires_confirmation(
    mock_get_client,
):
    from app.routers.clients import update_client_detail

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id, url="https://old.com")
    mock_get_client.return_value = client
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()
    bg = MagicMock()

    result = await update_client_detail(
        client.id,
        ClientUpdate(website_url="https://new.com", confirm_url_change=False),
        bg,
        current_user,
        db,
    )

    assert result == {"requires_confirmation": True, "domain": "new.com"}
    db.commit.assert_not_called()
    bg.add_task.assert_not_called()


@patch("app.routers.clients.get_campaign_count")
@patch("app.routers.clients.ingest_worker")
@patch("app.routers.clients.create_job")
@patch("app.routers.clients.update_client")
@patch("app.routers.clients.get_client")
async def test_patch_client_url_change_with_confirm_dispatches_ingest(
    mock_get_client, mock_update, mock_create_job, mock_ingest, mock_campaign_count
):
    from app.routers.clients import update_client_detail

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id, url="https://old.com")
    updated = _make_client(user_id=user_id, url="https://new.com")
    updated.id = client.id
    job = MagicMock()
    job.id = uuid.uuid4()
    mock_get_client.return_value = client
    mock_update.return_value = updated
    mock_create_job.return_value = job
    mock_campaign_count.return_value = 0
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()
    bg = MagicMock()

    result = await update_client_detail(
        client.id,
        ClientUpdate(website_url="https://new.com", confirm_url_change=True),
        bg,
        current_user,
        db,
    )

    assert result.job_id == job.id
    bg.add_task.assert_called_once()
    db.commit.assert_called_once()


# ── Story 26.2: Computed-field filtering on PATCH ────────────────────────────

@patch("app.routers.clients.get_campaign_count")
@patch("app.routers.clients.get_active_ingestion_job_for_client")
@patch("app.routers.clients.update_client")
@patch("app.routers.clients.get_client")
async def test_patch_bvp_strips_all_new_computed_fields(
    mock_get_client, mock_update, mock_active_job, mock_campaign_count
):
    """PATCH with brand_voice_profile containing Story 26.2 computed fields must
    strip all six new fields before passing the BVP to update_client.
    The router uses COMPUTED_FIELD_NAMES (which now includes the 6 new fields)
    to filter the payload at app/routers/clients.py lines 215-218.
    """
    from app.routers.clients import update_client_detail

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id, name="Acme")
    updated = _make_client(user_id=user_id, name="Acme")
    updated.id = client.id
    mock_get_client.return_value = client
    mock_update.return_value = updated
    mock_active_job.return_value = None
    mock_campaign_count.return_value = 0
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()
    bg = MagicMock()

    # BVP payload containing ONLY computed fields + one legitimate field.
    bvp_payload = {
        "tone": ["direct"],                 # legitimate, must be kept
        "casing_style": "lowercase_leaning",  # computed, must be stripped
        "comma_density": "heavy",             # computed, must be stripped
        "exclamation_frequency": "rare",      # computed, must be stripped
        "ellipsis_usage": True,               # computed, must be stripped
        "parenthetical_usage": "occasional",  # computed, must be stripped
        "sentence_length_stdev": 7,           # computed, must be stripped
    }

    await update_client_detail(
        client.id,
        ClientUpdate(brand_voice_profile=bvp_payload),
        bg,
        current_user,
        db,
    )

    mock_update.assert_called_once()
    _call_kwargs = mock_update.call_args
    # update_client is called as update_client(db, client_id, **update_fields)
    # so the BVP arrives in the keyword args
    passed_bvp = _call_kwargs.kwargs.get("brand_voice_profile") or {}

    # All six new computed fields must have been removed
    for field in ("casing_style", "comma_density", "exclamation_frequency",
                  "ellipsis_usage", "parenthetical_usage", "sentence_length_stdev"):
        assert field not in passed_bvp, f"Computed field '{field}' was not stripped from BVP"

    # The legitimate field must remain
    assert "tone" in passed_bvp


# ── Router: DELETE /clients/{client_id} ──────────────────────────────────────

@patch("app.routers.clients.get_client")
async def test_delete_client_not_found_returns_404(mock_get_client):
    from app.routers.clients import delete_client_detail

    mock_get_client.return_value = None
    user_id = uuid.uuid4()
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await delete_client_detail(uuid.uuid4(), current_user, db)

    assert exc_info.value.status_code == 404


@patch("app.routers.clients.get_client")
async def test_delete_client_wrong_owner_returns_403(mock_get_client):
    from app.routers.clients import delete_client_detail

    owner_id = uuid.uuid4()
    requester_id = uuid.uuid4()
    client = _make_client(user_id=owner_id)
    mock_get_client.return_value = client
    current_user = {"user_id": str(requester_id)}
    db = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await delete_client_detail(client.id, current_user, db)

    assert exc_info.value.status_code == 403


@patch("app.routers.clients.cleanup_after_wipe", new_callable=AsyncMock)
@patch("app.routers.clients.collect_wipe_targets", new_callable=AsyncMock)
@patch("app.routers.clients.delete_client")
@patch("app.routers.clients.get_client")
async def test_delete_client_success_returns_204(mock_get_client, mock_delete, mock_collect, mock_cleanup):
    from app.routers.clients import delete_client_detail

    from app.services.account_service import WipeTargets

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    mock_get_client.return_value = client
    deleted_campaign = uuid.uuid4()
    mock_delete.return_value = [deleted_campaign]
    mock_collect.return_value = WipeTargets(client_ids=[client.id], scheduler_job_ids=["job-1"])
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    response = await delete_client_detail(client.id, current_user, db)

    assert response.status_code == 204
    mock_collect.assert_awaited_once_with(db, [client.id])
    mock_delete.assert_called_once_with(db, client.id)
    db.commit.assert_called_once()
    # Clean-up follows the Campaign ids the delete itself returned.
    cleaned = mock_cleanup.await_args.args[0]
    assert cleaned.campaign_ids == [deleted_campaign]
    assert cleaned.scheduler_job_ids == ["job-1", f"headless_{deleted_campaign}"]


@patch("app.services.account_service._delete_prefix", new_callable=AsyncMock)
@patch("app.services.account_service.delete_recording_exports", new_callable=AsyncMock)
@patch("app.services.account_service.delete_campaign_documents", new_callable=AsyncMock)
@patch("app.services.account_service.delete_audio_objects", new_callable=AsyncMock)
@patch("app.routers.clients.collect_wipe_targets", new_callable=AsyncMock)
@patch("app.routers.clients.delete_client", new_callable=AsyncMock)
@patch("app.routers.clients.get_client")
async def test_delete_client_removes_recording_audio_after_commit(
    mock_get_client, mock_delete, mock_collect, mock_del_audio, _mock_docs, _mock_exports, _mock_prefix
):
    """Story 31.2: each recording's stored audio is deleted after the rows go."""
    from app.routers.clients import delete_client_detail
    from app.services.account_service import WipeTargets

    user_id = uuid.uuid4()
    client = _make_client(user_id=user_id)
    mock_get_client.return_value = client
    mock_delete.return_value = []
    rec_a, rec_b = uuid.uuid4(), uuid.uuid4()
    mock_collect.return_value = WipeTargets(
        client_ids=[client.id], recording_keys=[(client.id, rec_a), (client.id, rec_b)]
    )
    db = AsyncMock()
    order = []
    db.commit = AsyncMock(side_effect=lambda: order.append("commit"))
    mock_del_audio.side_effect = lambda *a: order.append("audio")

    await delete_client_detail(client.id, {"user_id": str(user_id)}, db)

    assert [c.args for c in mock_del_audio.await_args_list] == [(client.id, rec_a), (client.id, rec_b)]
    assert order == ["commit", "audio", "audio"]


@patch("app.routers.clients.get_client")
async def test_delete_client_invalid_session_returns_401(mock_get_client):
    from app.routers.clients import delete_client_detail

    db = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        await delete_client_detail(uuid.uuid4(), {}, db)

    assert exc_info.value.status_code == 401
