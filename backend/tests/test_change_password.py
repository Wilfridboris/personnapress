"""Change password (batch 12, s36): app/services/account_service.change_password."""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import bcrypt
import pytest
from fastapi import HTTPException

from app.core.security import (
    create_password_reset_token,
    decode_password_reset_token,
    decode_session_token,
    password_fingerprint_matches,
)
from app.services import account_service
from app.services.account_service import (
    CURRENT_PASSWORD_INCORRECT_MESSAGE,
    PASSWORD_NOT_SET_MESSAGE,
    PASSWORD_UNCHANGED_MESSAGE,
    change_password,
)
from app.services.auth_service import _verify_password

CURRENT = "correct horse battery"
NEW = "staple battery horse"


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=4)).decode()


def _user(hashed_password: str | None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        email="owner@example.com",
        hashed_password=hashed_password,
        verified=True,
        onboarding_completed=True,
        onboarding_step=None,
    )


def _db(user, plan_tier: str = "growth"):
    db = AsyncMock()
    db.statements = []

    async def _execute(stmt, *args, **kwargs):
        db.statements.append(stmt)
        r = MagicMock()
        if "subscriptions" in str(stmt).lower():
            r.scalar_one_or_none.return_value = SimpleNamespace(plan_tier=plan_tier)
        else:
            r.scalar_one_or_none.return_value = user
        return r

    db.execute.side_effect = _execute
    return db


def _error(exc: HTTPException) -> dict:
    return exc.detail["error"]


async def test_success_saves_a_new_hash_and_returns_a_session_for_this_user():
    user = _user(_hash(CURRENT))
    db = _db(user)

    token = await change_password(user.id, CURRENT, NEW, db)

    assert _verify_password(NEW, user.hashed_password)
    assert not _verify_password(CURRENT, user.hashed_password)
    db.commit.assert_awaited_once()
    payload = decode_session_token(token)
    assert payload["user_id"] == str(user.id)
    assert payload["email"] == "owner@example.com"
    assert payload["plan_tier"] == "growth"
    assert payload["onboarding_completed"] is True


async def test_the_users_row_is_locked_for_the_change():
    user = _user(_hash(CURRENT))
    db = _db(user)
    await change_password(user.id, CURRENT, NEW, db)
    assert "for update" in str(db.statements[0]).lower()


async def test_outstanding_reset_links_stop_working():
    user = _user(_hash(CURRENT))
    reset_token = create_password_reset_token(user.id, user.hashed_password)
    _, pwf = decode_password_reset_token(reset_token)
    assert password_fingerprint_matches(user.hashed_password, pwf)

    await change_password(user.id, CURRENT, NEW, _db(user))

    assert not password_fingerprint_matches(user.hashed_password, pwf)


async def test_wrong_current_password_is_400_and_changes_nothing():
    original = _hash(CURRENT)
    user = _user(original)
    db = _db(user)

    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, "not the password", NEW, db)

    assert exc.value.status_code == 400
    assert _error(exc.value) == {
        "code": "CURRENT_PASSWORD_INCORRECT",
        "message": CURRENT_PASSWORD_INCORRECT_MESSAGE,
        "detail": {},
    }
    assert CURRENT_PASSWORD_INCORRECT_MESSAGE == "The current password is not right."
    assert user.hashed_password == original
    db.commit.assert_not_awaited()


async def test_current_password_bcrypt_refuses_is_treated_as_wrong():
    user = _user(_hash(CURRENT))
    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, "x" * 100, NEW, _db(user))
    assert _error(exc.value)["code"] == "CURRENT_PASSWORD_INCORRECT"


async def test_the_current_password_is_checked_with_bcrypt():
    """The check goes through bcrypt (constant time), never a plain comparison."""
    user = _user(_hash(CURRENT))
    with patch.object(account_service, "_verify_password", wraps=_verify_password) as verify:
        await change_password(user.id, CURRENT, NEW, _db(user))
    assert verify.call_count == 1
    assert verify.call_args.args[0] == CURRENT


async def test_google_only_account_is_400_password_not_set():
    user = _user(None)
    db = _db(user)
    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, CURRENT, NEW, db)
    assert exc.value.status_code == 400
    assert _error(exc.value)["code"] == "PASSWORD_NOT_SET"
    assert _error(exc.value)["message"] == PASSWORD_NOT_SET_MESSAGE
    assert user.hashed_password is None
    db.commit.assert_not_awaited()


async def test_new_password_equal_to_current_is_400_unchanged():
    original = _hash(CURRENT)
    user = _user(original)
    db = _db(user)
    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, CURRENT, CURRENT, db)
    assert exc.value.status_code == 400
    assert _error(exc.value)["code"] == "PASSWORD_UNCHANGED"
    assert _error(exc.value)["message"] == PASSWORD_UNCHANGED_MESSAGE
    assert PASSWORD_UNCHANGED_MESSAGE == "Choose a password that is different from your current one."
    assert user.hashed_password == original
    db.commit.assert_not_awaited()


async def test_wrong_current_wins_over_unchanged():
    """A wrong current password never reveals whether the new one matches it."""
    user = _user(_hash(CURRENT))
    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, "guess", "guess", _db(user))
    assert _error(exc.value)["code"] == "CURRENT_PASSWORD_INCORRECT"


async def test_missing_user_row_is_404():
    db = _db(None)
    with pytest.raises(HTTPException) as exc:
        await change_password(uuid.uuid4(), CURRENT, NEW, db)
    assert exc.value.status_code == 404
    db.commit.assert_not_awaited()


# ── 72-byte bcrypt limit (unmocked: real schema, real bcrypt) ────────────────


def test_schema_refuses_a_new_password_over_72_bytes():
    from pydantic import ValidationError

    from app.schemas.account import ChangePasswordRequest

    with pytest.raises(ValidationError):
        ChangePasswordRequest(current_password="x", new_password="b" * 73)
    with pytest.raises(ValidationError):
        ChangePasswordRequest(current_password="x", new_password="é" * 37)  # 74 bytes, 37 characters
    assert ChangePasswordRequest(current_password="x", new_password="é" * 36).new_password == "é" * 36


async def test_service_refuses_73_bytes_with_422_and_changes_nothing():
    original = _hash(CURRENT)
    user = _user(original)
    db = _db(user)
    with pytest.raises(HTTPException) as exc:
        await change_password(user.id, CURRENT, "b" * 73, db)
    assert exc.value.status_code == 422
    assert _error(exc.value)["code"] == "PASSWORD_TOO_LONG"
    assert user.hashed_password == original
    db.commit.assert_not_awaited()


async def test_a_multibyte_password_within_72_bytes_works_end_to_end():
    multibyte = "é" * 36  # 72 bytes
    user = _user(_hash(CURRENT))
    await change_password(user.id, CURRENT, multibyte, _db(user))
    assert _verify_password(multibyte, user.hashed_password)


async def test_the_session_token_is_built_before_the_commit():
    """Once the new hash is committed nothing may fail the request (review item 2)."""
    user = _user(_hash(CURRENT))
    db = _db(user)
    order: list[str] = []

    async def _token(u, session):
        order.append("token")
        return "tok"

    async def _commit():
        order.append("commit")

    db.commit.side_effect = _commit
    with patch.object(account_service, "session_token_for", _token):
        assert await change_password(user.id, CURRENT, NEW, db) == "tok"
    assert order == ["token", "commit"]
