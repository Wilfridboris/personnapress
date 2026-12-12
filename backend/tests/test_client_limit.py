"""Unit tests for check_client_limit() in subscription_service.py."""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.services.subscription_service import check_client_limit


def _make_sub(plan_tier: str = "starter"):
    m = MagicMock()
    m.plan_tier = plan_tier
    return m


def _db_scalar(value):
    """Result of the locked subscription lookup (read via scalars().first())."""
    r = MagicMock()
    r.scalars.return_value.first.return_value = value
    return r


def _db_scalars(rows: list):
    """Result of the client COUNT(*) query (read via scalar())."""
    r = MagicMock()
    r.scalar.return_value = len(rows)
    return r


async def test_within_limit_does_not_raise():
    db = AsyncMock()
    db.execute.side_effect = [
        _db_scalar(_make_sub("starter")),
        _db_scalars([MagicMock()]),  # 1 client, starter limit is 2
    ]
    await check_client_limit(uuid.uuid4(), db)  # must not raise


async def test_at_limit_raises_400():
    db = AsyncMock()
    sub = _make_sub("starter")
    db.execute.side_effect = [
        _db_scalar(sub),
        _db_scalars([MagicMock(), MagicMock()]),  # 2 clients, starter limit is 2
    ]
    with pytest.raises(HTTPException) as exc_info:
        await check_client_limit(uuid.uuid4(), db)

    assert exc_info.value.status_code == 400
    err = exc_info.value.detail["error"]
    assert err["code"] == "CLIENT_LIMIT_REACHED"
    assert err["detail"]["limit"] == 2  # PLAN_LIMITS (pricing revision 104bc34)
    assert err["detail"]["plan"] == "starter"
    assert err["detail"]["next_tier"] == "growth"


async def test_growth_limit_reached_suggests_agency():
    db = AsyncMock()
    sub = _make_sub("growth")
    clients = [MagicMock() for _ in range(5)]  # 5 clients, limit is 5
    db.execute.side_effect = [_db_scalar(sub), _db_scalars(clients)]

    with pytest.raises(HTTPException) as exc_info:
        await check_client_limit(uuid.uuid4(), db)

    err = exc_info.value.detail["error"]
    assert err["code"] == "CLIENT_LIMIT_REACHED"
    assert err["detail"]["next_tier"] == "agency"
    assert err["detail"]["next_limit"] == 20  # agency client limit since 104bc34


async def test_no_subscription_defaults_to_starter():
    db = AsyncMock()
    db.execute.side_effect = [
        _db_scalar(None),  # no subscription
        MagicMock(),  # no subscription row: the user row is locked instead
        _db_scalars([MagicMock() for _ in range(2)]),  # 2 clients: hits starter limit
    ]
    with pytest.raises(HTTPException) as exc_info:
        await check_client_limit(uuid.uuid4(), db)

    assert exc_info.value.detail["error"]["detail"]["limit"] == 2


async def test_client_create_schema_rejects_empty_name():
    from app.schemas.client import ClientCreate
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        ClientCreate(name="   ")


async def test_client_create_schema_rejects_bad_url():
    from app.schemas.client import ClientCreate
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        ClientCreate(name="Acme", website_url="not-a-url")


async def test_client_create_schema_accepts_valid_url():
    from app.schemas.client import ClientCreate

    obj = ClientCreate(name="Acme", website_url="https://example.com")
    assert obj.website_url == "https://example.com"


async def test_client_create_schema_treats_empty_url_as_none():
    from app.schemas.client import ClientCreate

    obj = ClientCreate(name="Acme", website_url="  ")
    assert obj.website_url is None


async def test_create_client_is_refused_for_a_blocked_plan_before_the_limit():
    """Batch 12 s37: adding a Client goes through the one blocked-status gate."""
    from unittest.mock import AsyncMock, MagicMock, patch

    import pytest
    from fastapi import HTTPException

    from app.routers import clients as clients_router
    from app.schemas.client import ClientCreate

    blocked = HTTPException(
        status_code=403,
        detail={"error": {"code": "PAYMENT_DUE", "message": "m", "detail": {"status": "past_due"}}},
    )
    user_id = uuid.uuid4()
    with patch.object(clients_router, "check_trial_not_expired", AsyncMock(side_effect=blocked)) as gate, \
         patch.object(clients_router, "check_client_limit", AsyncMock()) as limit, \
         patch.object(clients_router, "create_client", AsyncMock()) as create:
        with pytest.raises(HTTPException) as exc:
            await clients_router.create_new_client(
                ClientCreate(name="Acme"), MagicMock(), {"user_id": str(user_id)}, AsyncMock()
            )
    assert exc.value.status_code == 403
    gate.assert_awaited_once()
    assert gate.await_args.args[0] == user_id
    limit.assert_not_awaited()
    create.assert_not_awaited()
