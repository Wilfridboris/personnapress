"""Sign-up refuses addresses of temporary email services, and nobody else."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.throwaway_email import is_throwaway, throwaway_domains
from app.services import auth_service

REAL = [
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "yahoo.ca",
    "yahoo.fr", "icloud.com", "me.com", "aol.com", "gmx.de", "gmx.net", "web.de", "orange.fr", "free.fr", "laposte.net",
    "proton.me", "protonmail.com", "pm.me", "tuta.com", "fastmail.com", "hey.com", "zoho.com", "mail.com", "yandex.com",
    "qq.com", "163.com", "naver.com", "rogers.com", "bell.net", "shaw.ca", "comcast.net", "att.net", "btinternet.com",
    # They forward to a real inbox, and real customers use them.
    "mozmail.com", "duck.com", "privaterelay.appleid.com", "passmail.net", "simplelogin.com",
    "co.uk", "com.au", "example.com", "personpress.com", "legrowtech.com", "my-mailinator-shop.com",
]


@pytest.mark.parametrize("domain", REAL)
def test_a_lasting_address_is_welcome(domain):
    assert not is_throwaway(f"somebody@{domain}")


@pytest.mark.parametrize("email", [
    "a@guerrillamailblock.com", "a@mailinator.com", "A@MailInator.COM", "a@sharklasers.com", "a@yopmail.com",
    "a@inbox.mailinator.com", "a@mailinator.com.", '"x@gmail.com"@mailinator.com',
])
def test_a_temporary_address_is_known(email):
    assert is_throwaway(email)


def test_the_list_holds_only_whole_domains():
    assert len(throwaway_domains()) > 10_000
    assert all("." in domain and " " not in domain and "#" not in domain for domain in throwaway_domains())


async def test_sign_up_refuses_it_before_anything_is_written_or_sent(monkeypatch):
    db, send = AsyncMock(), AsyncMock()
    monkeypatch.setattr(auth_service, "_send_verification", send)
    with pytest.raises(HTTPException) as refused:
        await auth_service.register_user("a@guerrillamailblock.com", "long enough password", db)
    assert refused.value.status_code == 400
    assert refused.value.detail["error"]["code"] == "THROWAWAY_EMAIL"
    assert refused.value.detail["error"]["message"] == "Please use a permanent email address."
    assert db.mock_calls == [] and send.mock_calls == []


async def test_signing_in_is_not_refused_for_it():
    """Accounts that exist already keep working."""
    db = AsyncMock()
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    answer = await auth_service.login_user("a@mailinator.com", "wrong password", db)
    assert answer.status_code == 401 and b"THROWAWAY_EMAIL" not in answer.body
