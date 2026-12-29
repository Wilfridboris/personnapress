"""Connecting GitHub over HTTP, on the real app: the rate limits, the shape of a refusal, and
that the token of the account choice is no session. The rules are in tests/db/test_github_sign_in.py."""
import uuid

import pytest

from app.core.config import settings
from app.services import github_sign_in

CALLBACK = {"code": "x", "code_verifier": "v" * 43}


@pytest.fixture(autouse=True)
def sign_in_on(monkeypatch):
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_ID", "Iv1.app")
    monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "app-secret")


def _url(client_id, end=""):
    return f"/api/v1/clients/{client_id}/connections/github{end}"


@pytest.mark.parametrize("end, body, refusal", [
    ("", {"installation_id": "123"}, 403), ("/callback", CALLBACK, 400),
])
async def test_guessing_is_rate_limited_per_person(world, monkeypatch, end, body, refusal):
    if end:
        monkeypatch.setattr(settings, "GITHUB_APP_CLIENT_SECRET", "")  # refused before GitHub is asked
    user_id = await world.user()
    client_id = await world.client(user_id)
    headers = await world.session(user_id)
    codes = [(await world.http.post(_url(client_id, end), json=body, headers=headers)).status_code for _ in range(11)]
    assert codes == [refusal] * 10 + [429]
    other = await world.user()
    reply = await world.http.post(_url(await world.client(other), end), json=body, headers=await world.session(other))
    assert reply.status_code == refusal


async def test_a_refusal_is_one_error_under_detail(world):
    """The web app reads exactly this shape."""
    user_id = await world.user()
    reply = await world.http.post(
        _url(await world.client(user_id)), json={"installation_id": "123"}, headers=await world.session(user_id)
    )
    assert reply.json() == {"detail": {"error": {
        "code": "GITHUB_PROOF_REQUIRED", "detail": {},
        "message": "Sign in to GitHub first, so we can see which repositories you can write to.",
    }}}


async def test_the_token_of_the_choice_is_no_session(world):
    user_id = await world.user()
    account = github_sign_in.GitHubAccount("123", "acme", "User", "ok", [{"id": 1, "name": "acme/blog"}])
    token = github_sign_in.create_choice_token(user_id, [account])
    for value in (token, token.replace("=", "")):
        reply = await world.http.get("/api/v1/account/me", headers={"Cookie": f"session={value}"})
        assert reply.status_code == 401
    assert github_sign_in.read_choice_token(token, uuid.uuid4()) is None
