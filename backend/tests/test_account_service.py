"""Unit tests for account deletion (app/services/account_service.py)."""
import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import bcrypt
import pytest
from fastapi import HTTPException

from app.services import account_service
from app.services.account_service import (
    BILLING_CANCEL_FAILED_MESSAGE,
    CONFIRMATION_FAILED_MESSAGE,
    WipeTargets,
    cleanup_after_wipe,
    delete_account,
)

EMAIL = "Owner@Example.com"
PASSWORD = "correct horse battery"


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=4)).decode()


def _user(hashed_password: str | None = None, email: str = EMAIL):
    return SimpleNamespace(id=uuid.uuid4(), email=email, hashed_password=hashed_password)


def _sub(stripe_sub_id: str | None = "sub_123", status: str = "active"):
    return SimpleNamespace(id=uuid.uuid4(), stripe_sub_id=stripe_sub_id, status=status)


def _result(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


def _db(user, sub=None, subs=None):
    """Mock session: the users lookup returns ``user``, the subscription lookup ``subs`` (or ``[sub]``)."""
    db = AsyncMock()
    rows = subs if subs is not None else ([sub] if sub is not None else [])
    db.statements = []

    async def _execute(stmt, *args, **kwargs):
        db.statements.append(stmt)
        if "subscriptions" in str(stmt).lower():
            r = MagicMock()
            r.scalars.return_value.all.return_value = rows
            return r
        return _result(user)

    db.execute.side_effect = _execute
    return db


def _canceled_updates(db) -> list:
    """The UPDATE subscriptions ... status=canceled statements the service sent."""
    return [s for s in db.statements if str(s).lower().startswith("update subscriptions")]


@pytest.fixture
def stripe_cancel():
    with patch.object(account_service.stripe_sdk.Subscription, "cancel", MagicMock()) as cancel:
        yield cancel


@pytest.fixture
def wipe():
    """Patch the wipe and the after-commit work; record the order they run in."""
    targets = WipeTargets(client_ids=[uuid.uuid4()])
    users: list = []

    async def _wipe(db, user_id):
        # Like the real wipe: the users row is anonymized before the email goes.
        for user in users:
            user.email = "deleted_x@anonymized.invalid"
        return targets

    with patch.object(account_service, "wipe_user", AsyncMock(side_effect=_wipe)) as wipe_user, \
         patch.object(account_service, "cleanup_after_wipe", AsyncMock()) as cleanup, \
         patch.object(account_service, "_schedule_account_deleted_email") as email, \
         patch.object(account_service, "sentry_sdk") as sentry:
        yield SimpleNamespace(
            wipe_user=wipe_user, cleanup=cleanup, email=email, sentry=sentry, targets=targets, users=users,
        )


def _error(exc: HTTPException) -> dict:
    return exc.detail["error"]


# ── Matrix: delete, password account ─────────────────────────────────────────

async def test_password_account_is_deleted_with_matching_email_and_password(stripe_cancel, wipe):
    user = _user(_hash(PASSWORD))
    wipe.users.append(user)
    db = _db(user, _sub())
    db.commit.side_effect = lambda: wipe.cleanup.assert_not_awaited()

    # Email compared trimmed and lower case.
    await delete_account(user.id, "  owner@example.COM ", PASSWORD, db)

    stripe_cancel.assert_called_once_with("sub_123")
    wipe.wipe_user.assert_awaited_once_with(db, user.id)
    db.commit.assert_awaited_once()
    wipe.cleanup.assert_awaited_once_with(wipe.targets)
    # Sent to the address captured before anonymizing.
    assert user.email == "deleted_x@anonymized.invalid"
    wipe.email.assert_called_once_with(user.id, EMAIL)


async def test_audit_names_ids_only(stripe_cancel, wipe):
    user = _user(_hash(PASSWORD))
    await delete_account(user.id, EMAIL, PASSWORD, _db(user, None))
    message = wipe.sentry.capture_message.call_args.args[0]
    assert str(user.id) in message
    assert "@" not in message


# ── Matrix: delete, Google-only ──────────────────────────────────────────────

async def test_google_only_account_needs_no_password(stripe_cancel, wipe):
    user = _user(None)
    await delete_account(user.id, EMAIL, None, _db(user, _sub(stripe_sub_id=None, status="trialing")))
    stripe_cancel.assert_not_called()  # trialing without a Stripe subscription
    wipe.wipe_user.assert_awaited_once()


# ── Matrix: wrong confirmation ───────────────────────────────────────────────

@pytest.mark.parametrize("email, password", [
    ("someone@else.com", PASSWORD),  # email mismatch
    (EMAIL, "wrong password"),  # wrong password
    (EMAIL, None),  # missing password
    (EMAIL, ""),  # empty password
    (EMAIL, "x" * 100),  # over bcrypt's 72 bytes
])
async def test_wrong_confirmation_deletes_nothing(stripe_cancel, wipe, email, password):
    user = _user(_hash(PASSWORD))
    db = _db(user, _sub())
    with pytest.raises(HTTPException) as exc_info:
        await delete_account(user.id, email, password, db)
    assert exc_info.value.status_code == 400
    assert _error(exc_info.value) == {
        "code": "CONFIRMATION_FAILED", "message": CONFIRMATION_FAILED_MESSAGE, "detail": {},
    }
    stripe_cancel.assert_not_called()
    wipe.wipe_user.assert_not_awaited()
    db.commit.assert_not_awaited()
    wipe.email.assert_not_called()


async def test_google_only_email_mismatch_fails(stripe_cancel, wipe):
    user = _user(None)
    with pytest.raises(HTTPException) as exc_info:
        await delete_account(user.id, "other@example.com", None, _db(user))
    assert _error(exc_info.value)["code"] == "CONFIRMATION_FAILED"
    wipe.wipe_user.assert_not_awaited()


async def test_missing_user_row_fails_confirmation(stripe_cancel, wipe):
    with pytest.raises(HTTPException) as exc_info:
        await delete_account(uuid.uuid4(), EMAIL, PASSWORD, _db(None))
    assert exc_info.value.status_code == 400
    wipe.wipe_user.assert_not_awaited()


# ── Matrix: Stripe failure ───────────────────────────────────────────────────

async def test_stripe_failure_is_502_and_deletes_nothing(stripe_cancel, wipe):
    stripe_cancel.side_effect = RuntimeError("stripe down")
    user = _user(_hash(PASSWORD))
    db = _db(user, _sub())
    with pytest.raises(HTTPException) as exc_info:
        await delete_account(user.id, EMAIL, PASSWORD, db)
    assert exc_info.value.status_code == 502
    assert _error(exc_info.value) == {
        "code": "BILLING_CANCEL_FAILED", "message": BILLING_CANCEL_FAILED_MESSAGE, "detail": {},
    }
    wipe.wipe_user.assert_not_awaited()
    db.commit.assert_not_awaited()
    wipe.cleanup.assert_not_awaited()
    wipe.email.assert_not_called()


async def test_stripe_subscription_already_gone_still_deletes(stripe_cancel, wipe):
    exc = Exception("No such subscription")
    exc.code = "resource_missing"
    stripe_cancel.side_effect = exc
    user = _user(_hash(PASSWORD))
    await delete_account(user.id, EMAIL, PASSWORD, _db(user, _sub()))
    wipe.wipe_user.assert_awaited_once()


@pytest.mark.parametrize("status", ["canceled", "incomplete_expired", "trial_expired"])
async def test_no_cancel_for_a_subscription_that_no_longer_bills(stripe_cancel, wipe, status):
    user = _user(_hash(PASSWORD))
    await delete_account(user.id, EMAIL, PASSWORD, _db(user, _sub(status=status)))
    stripe_cancel.assert_not_called()
    wipe.wipe_user.assert_awaited_once()


@pytest.mark.parametrize("status", ["active", "past_due", "trialing", "unpaid"])
async def test_cancel_for_a_billing_subscription(stripe_cancel, wipe, status):
    user = _user(_hash(PASSWORD))
    await delete_account(user.id, EMAIL, PASSWORD, _db(user, _sub(status=status)))
    stripe_cancel.assert_called_once_with("sub_123")


async def test_stripe_is_cancelled_before_any_row_is_touched(stripe_cancel, wipe):
    order = []
    stripe_cancel.side_effect = lambda *a: order.append("stripe")
    wipe.wipe_user.side_effect = lambda *a: order.append("wipe") or wipe.targets
    user = _user(_hash(PASSWORD))
    db = _db(user, _sub())
    await delete_account(user.id, EMAIL, PASSWORD, db)
    assert order == ["stripe", "wipe"]
    # The users row is locked only after Stripe answered, for the wipe.
    locks = [i for i, st in enumerate(db.statements) if getattr(st, "_for_update_arg", None) is not None]
    subs_read = next(i for i, st in enumerate(db.statements) if "subscriptions" in str(st).lower())
    assert locks and all(i > subs_read for i in locks)


async def test_every_billing_subscription_row_is_cancelled(stripe_cancel, wipe):
    user = _user(_hash(PASSWORD))
    subs = [_sub("sub_a", "active"), _sub("sub_b", "past_due"), _sub("sub_c", "canceled")]
    await delete_account(user.id, EMAIL, PASSWORD, _db(user, subs=subs))
    assert stripe_cancel.call_args_list == [call("sub_a"), call("sub_b")]
    wipe.wipe_user.assert_awaited_once()


async def test_wipe_failure_after_cancel_marks_subscriptions_canceled_and_reraises(stripe_cancel, wipe):
    wipe.wipe_user.side_effect = RuntimeError("db down")
    user = _user(_hash(PASSWORD))
    db = _db(user, _sub())
    with pytest.raises(RuntimeError):
        await delete_account(user.id, EMAIL, PASSWORD, db)
    stripe_cancel.assert_called_once()
    db.rollback.assert_awaited()
    updates = _canceled_updates(db)
    assert len(updates) == 1
    assert updates[0].compile().params["status"] == "canceled"
    # The compensation is its own commit.
    db.commit.assert_awaited_once()
    wipe.cleanup.assert_not_awaited()
    wipe.email.assert_not_called()


async def test_commit_failure_after_cancel_is_compensated_too(stripe_cancel, wipe):
    user = _user(_hash(PASSWORD))
    db = _db(user, _sub())
    db.commit.side_effect = [RuntimeError("commit failed"), None]
    with pytest.raises(RuntimeError):
        await delete_account(user.id, EMAIL, PASSWORD, db)
    assert len(_canceled_updates(db)) == 1
    assert db.commit.await_count == 2


async def test_wipe_failure_without_cancel_marks_nothing(stripe_cancel, wipe):
    wipe.wipe_user.side_effect = RuntimeError("db down")
    user = _user(None)
    db = _db(user, None)
    with pytest.raises(RuntimeError):
        await delete_account(user.id, EMAIL, None, db)
    assert _canceled_updates(db) == []
    db.commit.assert_not_awaited()


# ── After-commit clean-up ────────────────────────────────────────────────────

async def test_cleanup_removes_all_eight_storage_locations_and_scheduler_jobs():
    from apscheduler.jobstores.base import JobLookupError

    client_id, campaign_id, recording_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    targets = WipeTargets(
        client_ids=[client_id],
        campaign_ids=[campaign_id],
        recording_keys=[(client_id, recording_id)],
        scheduler_job_ids=["job-1", "job-2"],
    )
    scheduler = MagicMock()
    scheduler.remove_job.side_effect = [JobLookupError("job-1"), None]
    with patch("app.scheduler.scheduler.scheduler", scheduler), \
         patch.object(account_service.supabase_storage, "delete_prefix", AsyncMock()) as prefix, \
         patch.object(account_service, "delete_campaign_documents", AsyncMock()) as docs, \
         patch.object(account_service, "delete_campaign_videos", AsyncMock()) as videos, \
         patch.object(account_service, "delete_audio_objects", AsyncMock()) as audio, \
         patch.object(account_service, "delete_recording_exports", AsyncMock()) as exports:
        await cleanup_after_wipe(targets)

    assert scheduler.remove_job.call_args_list == [call("job-1"), call("job-2")]
    docs.assert_awaited_once_with([campaign_id])
    videos.assert_awaited_once_with([campaign_id])
    audio.assert_awaited_once_with(client_id, recording_id)
    exports.assert_awaited_once_with(client_id, recording_id)
    assert {c.args for c in prefix.await_args_list} == {
        ("generated-images", str(campaign_id)),
        ("brand-content", str(client_id)),
        ("article-images", str(client_id)),
        ("article-images", f"{client_id}/media-staging"),
    }


async def test_cleanup_deletes_the_images_a_client_staged(monkeypatch):
    """With the real ``delete_prefix``, which leaves the folders below a prefix alone."""
    storage, client_id, other = account_service.supabase_storage, uuid.uuid4(), uuid.uuid4()
    files = {f"{client_id}/a.png", f"{client_id}/media-staging/b.png", f"{other}/media-staging/c.png"}

    async def list_files(bucket, prefix):
        below = {f.removeprefix(f"{prefix}/").partition("/") for f in files if f.startswith(f"{prefix}/")}
        return [{"name": name, "id": None if rest else "1"} for name, _, rest in below] if bucket == "article-images" else []

    async def delete_file(_bucket, path):
        files.remove(path)

    monkeypatch.setattr(storage, "list_files", list_files)
    monkeypatch.setattr(storage, "delete_file", delete_file)
    monkeypatch.setattr(storage.settings, "SUPABASE_URL", "https://store.example")
    monkeypatch.setattr(storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "key")
    await cleanup_after_wipe(WipeTargets(client_ids=[client_id]))
    assert files == {f"{other}/media-staging/c.png"}


async def test_cleanup_never_raises_on_storage_or_scheduler_errors():
    targets = WipeTargets(
        client_ids=[uuid.uuid4()], campaign_ids=[uuid.uuid4()],
        recording_keys=[(uuid.uuid4(), uuid.uuid4())], scheduler_job_ids=["job"],
    )
    scheduler = MagicMock()
    scheduler.remove_job.side_effect = RuntimeError("jobstore down")
    with patch("app.scheduler.scheduler.scheduler", scheduler), \
         patch.object(account_service.supabase_storage, "delete_prefix", AsyncMock(side_effect=RuntimeError("x"))) as prefix, \
         patch.object(account_service, "delete_campaign_documents", AsyncMock(side_effect=RuntimeError("x"))), \
         patch.object(account_service, "delete_campaign_videos", AsyncMock(side_effect=RuntimeError("x"))) as videos, \
         patch.object(account_service, "delete_audio_objects", AsyncMock(side_effect=RuntimeError("x"))), \
         patch.object(account_service, "delete_recording_exports", AsyncMock()) as exports:
        await cleanup_after_wipe(targets)
    # Each step still ran after the one before it failed.
    videos.assert_awaited_once()
    exports.assert_awaited_once()
    assert prefix.await_count == 4


def test_scheduler_ids_cover_publish_continuation_and_headless_jobs():
    campaign_id = uuid.uuid4()
    from app.workers.publish_continuation import continuation_job_id

    # A job matched by Campaign and by Client is listed once.
    ids = account_service._scheduler_ids(["j1", "j1"], [campaign_id])
    assert ids == ["j1", continuation_job_id("j1"), f"headless_{campaign_id}"]


# ── Email ────────────────────────────────────────────────────────────────────

def test_account_deleted_email_payload():
    from app.integrations import email as email_mod

    with patch.object(email_mod.resend.Emails, "send") as send:
        email_mod.send_account_deleted_email("a@b.com")
    payload = send.call_args.args[0]
    assert payload["to"] == ["a@b.com"]
    assert payload["subject"] == "Your PersonPress account is deleted"
    html = payload["html"]
    assert "Your PersonPress account and its data are deleted." in html
    assert "Any paid subscription was cancelled." in html
    assert "If you did not do this, reply to this email." in html
    # No call-to-action button.
    assert "box-shadow: 4px 4px" not in html
    for banned in ("—", "--", "please", "successfully"):
        assert banned not in payload["subject"].lower()


async def test_email_failure_is_swallowed_and_logged(caplog):
    user_id = uuid.uuid4()
    with caplog.at_level("WARNING", logger="app.services.account_service"), \
         patch.object(account_service, "send_account_deleted_email", side_effect=RuntimeError("resend down")):
        account_service._schedule_account_deleted_email(user_id, "a@b.com")
        await asyncio.gather(*list(account_service._background_tasks))
    assert f"Failed to send account deleted email for user {user_id}: RuntimeError" in caplog.text
    assert "a@b.com" not in caplog.text


def test_anonymized_email_is_random():
    first, second = account_service.anonymized_email(), account_service.anonymized_email()
    assert first != second
    assert first.startswith("deleted_") and first.endswith("@anonymized.invalid")


# ── Schema ───────────────────────────────────────────────────────────────────

def test_delete_request_schema_bounds():
    from pydantic import ValidationError

    from app.schemas.account import DeleteAccountRequest

    assert DeleteAccountRequest(email="a@b.com").password is None
    assert DeleteAccountRequest(email="a@b.com", password="x" * 128).password == "x" * 128
    with pytest.raises(ValidationError):
        DeleteAccountRequest(email="a@b.com", password="x" * 129)
    with pytest.raises(ValidationError):
        DeleteAccountRequest(email="not-an-email", password="x")
