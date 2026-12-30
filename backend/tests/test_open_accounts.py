"""A sign-in ends with its account, in every browser."""
import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.core import dependencies, open_accounts
from app.core.security import create_session_token
from app.services import account_service
from app.workers import cleanup


class Accounts:
    """The users table: id to email."""

    def __init__(self, monkeypatch):
        self.rows, self.asked, self.meanwhile = {}, 0, None
        monkeypatch.setattr(open_accounts.connection, "AsyncSessionLocal", lambda: self)
        monkeypatch.setattr(open_accounts, "_open_until", {})
        monkeypatch.setattr(open_accounts, "_ended", set())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, query):
        self.asked += 1
        found = self.rows.get(next(iter(query.compile().params.values())))
        if self.meanwhile:
            self.meanwhile()
        return SimpleNamespace(scalar_one_or_none=lambda: found)

    def add(self, email="a@example.com"):
        user_id = uuid.uuid4()
        self.rows[user_id] = email
        return user_id


@pytest.fixture
def accounts(monkeypatch):
    return Accounts(monkeypatch)


def request_of(user_id):
    token = create_session_token(user_id, "a@example.com", "growth", True, True, credential=None)
    return SimpleNamespace(cookies={"session": token})


async def refused(user_id):
    with pytest.raises(HTTPException) as answer:
        await dependencies.get_current_user(request_of(user_id))
    assert answer.value.status_code == 401 and answer.value.detail["error"]["code"] == "INVALID_TOKEN"
    return answer.value


async def test_an_open_account_is_signed_in_and_looked_up_once(accounts):
    user_id = accounts.add()
    for _ in range(3):
        assert (await dependencies.get_current_user(request_of(user_id)))["user_id"] == str(user_id)
    assert accounts.asked == 1


async def test_a_deleted_account_is_signed_out_at_once_and_the_cookie_goes(accounts):
    user_id = accounts.add()
    await dependencies.get_current_user(request_of(user_id))
    open_accounts.end_sessions(user_id)
    cookie = (await refused(user_id)).headers["set-cookie"]
    assert cookie.startswith('session=""') and "Max-Age=0" in cookie and "Path=/" in cookie


@pytest.mark.parametrize("left", [None, account_service.anonymized_email()])
async def test_an_account_deleted_before_a_restart_stays_signed_out(accounts, left):
    user_id = uuid.uuid4()
    if left:
        accounts.rows[user_id] = left
    await refused(user_id)


async def test_an_account_deleted_while_the_database_answers_is_not_kept(accounts):
    user_id = accounts.add()
    accounts.meanwhile = lambda: open_accounts.end_sessions(user_id)
    await refused(user_id)
    await refused(user_id)


async def test_the_answer_is_asked_again_after_some_minutes(accounts, monkeypatch):
    user_id, now = accounts.add(), 1000.0
    monkeypatch.setattr(open_accounts.time, "monotonic", lambda: now)
    await dependencies.get_current_user(request_of(user_id))
    del accounts.rows[user_id]
    now += open_accounts._KEEP_SECONDS + 1
    await refused(user_id)


async def test_one_deletion_leaves_everybody_else_signed_in(accounts):
    gone, other = accounts.add(), accounts.add("b@example.com")
    open_accounts.end_sessions(gone)
    await refused(gone)
    assert await dependencies.get_current_user(request_of(other))


async def test_a_session_that_names_no_account_is_refused(accounts):
    await refused("not-an-id")
    assert accounts.asked == 0


@pytest.mark.parametrize("fails", [False, True])
async def test_the_trial_clean_up_signs_out_only_what_it_deleted(accounts, monkeypatch, fails):
    user_id = accounts.add()
    db = AsyncMock()
    subs = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [SimpleNamespace(id=1, user_id=user_id)]))
    db.execute.return_value = subs
    monkeypatch.setattr(cleanup, "cleanup_after_wipe", AsyncMock())
    monkeypatch.setattr(cleanup, "wipe_user", AsyncMock(side_effect=RuntimeError("no") if fails else None))
    await cleanup._phase2_delete(db)
    assert (user_id in open_accounts._ended) is not fails


@pytest.mark.parametrize("fails", [False, True])
async def test_deleting_the_own_account_signs_out_only_when_it_worked(accounts, monkeypatch, fails):
    user_id = accounts.add()
    user = SimpleNamespace(id=user_id, email="a@example.com", hashed_password=None)
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: user)
    db.commit.side_effect = RuntimeError("no") if fails else None
    monkeypatch.setattr(account_service, "_cancel_stripe_subscriptions", AsyncMock(return_value=[]))
    monkeypatch.setattr(account_service, "wipe_user", AsyncMock())
    monkeypatch.setattr(account_service, "cleanup_after_wipe", AsyncMock())
    monkeypatch.setattr(account_service, "_schedule_account_deleted_email", lambda *_: None)
    if fails:
        with pytest.raises(RuntimeError):
            await account_service.delete_account(user_id, "a@example.com", None, db)
    else:
        await account_service.delete_account(user_id, "a@example.com", None, db)
    await asyncio.sleep(0)
    assert (user_id in open_accounts._ended) is not fails
