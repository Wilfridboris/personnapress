"""Unit tests for Story 26.5 -- onboarding step persistence and voice preview.

Covers:
- PATCH /auth/onboarding-step: validates input, persists step, returns ok
- complete_onboarding clears onboarding_step (sets to None)
- voice-preview: happy path, sample extraction, empty sample and timeout (502), no BVP (404), ownership (404)
"""
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch, AsyncMock as _AsyncMock

import pytest

from app.services.auth_service import complete_onboarding, patch_onboarding_step


# ── Helpers ───────────────────────────────────────────────────────────────────

class _User:
    def __init__(self):
        self.id = uuid.uuid4()
        self.email = "user@example.com"
        self.verified = True
        self.onboarding_completed = False
        self.onboarding_step = None
        self.google_sub = None
        self.hashed_password = None


class _Sub:
    def __init__(self, plan_tier: str = "growth"):
        self.plan_tier = plan_tier


def _req():
    """Real Starlette request for the rate-limited voice-preview route (direct calls)."""
    from starlette.requests import Request

    return Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": b"", "client": ("127.0.0.1", 1234),
    })


@pytest.fixture(autouse=True)
def _limiter_off():
    """Direct route calls bypass the app; turn the shared limiter off for this module."""
    from app.core.rate_limit import limiter

    previous = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = previous


def _db_result(value):
    r = MagicMock()
    r.scalar_one_or_none.return_value = value
    return r


# ── patch_onboarding_step ─────────────────────────────────────────────────────

async def test_patch_onboarding_step_persists_step():
    user = _User()
    sub = _Sub()
    db = AsyncMock()
    db.execute.side_effect = [_db_result(user), _db_result(sub)]

    resp = await patch_onboarding_step(user.id, 2, db)

    assert resp.status_code == 200
    body = json.loads(resp.body)
    assert body["status"] == "ok"
    assert body["onboarding_step"] == 2
    assert user.onboarding_step == 2
    db.commit.assert_called_once()


async def test_patch_onboarding_step_user_not_found_raises_404():
    from fastapi import HTTPException

    db = AsyncMock()
    db.execute.return_value = _db_result(None)

    with pytest.raises(HTTPException) as exc_info:
        await patch_onboarding_step(uuid.uuid4(), 1, db)

    assert exc_info.value.status_code == 404


async def test_patch_onboarding_step_all_valid_steps():
    """Each step value 1-4 should be accepted without error."""
    for step_val in [1, 2, 3, 4]:
        user = _User()
        sub = _Sub()
        db = AsyncMock()
        db.execute.side_effect = [_db_result(user), _db_result(sub)]

        resp = await patch_onboarding_step(user.id, step_val, db)
        assert resp.status_code == 200
        assert user.onboarding_step == step_val


# ── complete_onboarding clears onboarding_step ────────────────────────────────

async def test_complete_onboarding_clears_onboarding_step():
    user = _User()
    user.onboarding_step = 3  # simulating a user who was mid-flow

    sub = _Sub()
    db = AsyncMock()
    db.execute.side_effect = [_db_result(user), _db_result(sub)]

    resp = await complete_onboarding(user.id, db)

    assert resp.status_code == 200
    assert user.onboarding_completed is True
    assert user.onboarding_step is None  # must be cleared
    db.commit.assert_called_once()


# ── Voice preview endpoint ────────────────────────────────────────────────────

class _Client:
    def __init__(self, user_id, brand_voice_profile=None):
        self.id = uuid.uuid4()
        self.user_id = user_id
        self.brand_voice_profile = brand_voice_profile


async def test_voice_preview_happy_path():
    """Voice preview returns the LLM-generated paragraph."""
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    bvp = {"voice_brief": "casual, punchy, first-person", "tone": ["casual"]}
    client = _Client(user_id, brand_voice_profile=bvp)

    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=AsyncMock(return_value="This is a test preview paragraph.")):
        resp = await get_voice_preview(request=_req(), client_id=client.id, current_user=current_user, db=db)

    assert resp.preview == "This is a test preview paragraph."


_SAMPLE = "Plan the week first. Then write."


@pytest.mark.parametrize("raw, expected", [
    (_SAMPLE, _SAMPLE),
    (f"<preview>{_SAMPLE}</preview>", _SAMPLE),
    (f"Sure!\n<Preview>\n{_SAMPLE}\n</Preview>\nHope that helps.", _SAMPLE),
    (f"I use <preview> tags: <preview>{_SAMPLE}</preview>", _SAMPLE),
    (f"<preview></preview><preview>{_SAMPLE}</preview>", _SAMPLE),
    (f"< preview type='x'>{_SAMPLE}< /preview >", _SAMPLE),
    (f"<preview>{_SAMPLE}", _SAMPLE),
    (f"<preview>{_SAMPLE}</previ", _SAMPLE),
    (f"{_SAMPLE}</preview>\nHope that helps.", _SAMPLE),
    (f"Here's the rewritten version in that voice:\n\n{_SAMPLE}", _SAMPLE),
    (f"Here\u2019s the rewritten version:\r\n\r\n{_SAMPLE}", _SAMPLE),
    (f"Sure!\n\nHere it is:\n\n{_SAMPLE}", _SAMPLE),
    (f"Sure! Here's the rewrite.\n\n{_SAMPLE}", _SAMPLE),
    (f"**Rewritten:**\n{_SAMPLE}", _SAMPLE),
    (f'"{_SAMPLE}"', _SAMPLE),
    (f"\u201c{_SAMPLE}\u201d", _SAMPLE),
    ('"Plan," they say. "Write."', '"Plan," they say. "Write."'),
    ("Here's the deal:\nPlan first.", "Here's the deal:\nPlan first."),
    ("<preview>Here's the deal:\nPlan first.</preview>", "Here's the deal:\nPlan first."),
    ("Here's the truth: planning wins.", "Here's the truth: planning wins."),
    ("Sure, planning takes time.", "Sure, planning takes time."),
    ("Here's the rewritten version:", ""),
    ("<preview> </preview>", ""),
    ("", ""),
])
def test_voice_preview_keeps_only_the_sample(raw, expected):
    from app.routers.clients import _extract_preview

    assert _extract_preview(raw) == expected


async def test_voice_preview_response_drops_the_introduction():
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    client = _Client(user_id, brand_voice_profile={"voice_brief": "direct"})
    reply = f"Here's the rewritten version in that voice:\n\n{_SAMPLE}"
    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=AsyncMock(return_value=reply)):
        resp = await get_voice_preview(
            request=_req(), client_id=client.id, current_user={"user_id": str(user_id)}, db=AsyncMock()
        )
    assert resp.preview == _SAMPLE


async def test_voice_preview_empty_tags_return_502():
    from fastapi import HTTPException
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    client = _Client(user_id, brand_voice_profile={"voice_brief": "direct"})
    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=AsyncMock(return_value="<preview></preview>")):
        with pytest.raises(HTTPException) as exc_info:
            await get_voice_preview(
                request=_req(), client_id=client.id, current_user={"user_id": str(user_id)}, db=AsyncMock()
            )
    assert exc_info.value.status_code == 502
    assert exc_info.value.detail["error"]["code"] == "PROVIDER_ERROR"


async def test_voice_preview_tagged_reply_is_cleaned_end_to_end():
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    client = _Client(user_id, brand_voice_profile={"voice_brief": "direct"})
    reply = "<preview>Plan ahead \u2014 then write -- fast.</preview>"
    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=AsyncMock(return_value=reply)):
        resp = await get_voice_preview(
            request=_req(), client_id=client.id, current_user={"user_id": str(user_id)}, db=AsyncMock()
        )
    assert resp.preview == "Plan ahead, then write, fast."


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_voice_preview_prompt_asks_for_tags(provider):
    from app.routers import clients

    anthropic_call = AsyncMock(return_value="<preview>x</preview>")
    gemini = MagicMock()
    gemini.aio.models.generate_content = AsyncMock(return_value=MagicMock(text="<preview>x</preview>"))
    with patch.object(clients.settings, "LLM_PROVIDER", provider), \
         patch("app.integrations.anthropic_client._call", new=anthropic_call), \
         patch("app.routers.clients._get_gemini_client", return_value=gemini):
        await clients._call_llm_preview("my voice")
    if provider == "anthropic":
        prompt = anthropic_call.await_args.args[0]
    else:
        prompt = gemini.aio.models.generate_content.await_args.kwargs["contents"]
    assert "my voice" in prompt
    assert prompt.rstrip().endswith("no introduction, label or comment.")
    assert "<preview>" in prompt and "</preview>" in prompt


async def test_voice_preview_no_bvp_returns_404():
    """Client without BVP returns 404."""
    from fastapi import HTTPException
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    client = _Client(user_id, brand_voice_profile=None)

    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    with patch("app.routers.clients.get_client", return_value=client):
        with pytest.raises(HTTPException) as exc_info:
            await get_voice_preview(request=_req(), client_id=client.id, current_user=current_user, db=db)

    assert exc_info.value.status_code == 404
    detail = exc_info.value.detail
    assert detail["error"]["code"] == "NO_BVP"


async def test_voice_preview_wrong_owner_returns_404():
    """Client owned by different user returns 404."""
    from fastapi import HTTPException
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    client = _Client(other_user_id, brand_voice_profile={"voice_brief": "test"})

    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    with patch("app.routers.clients.get_client", return_value=client):
        with pytest.raises(HTTPException) as exc_info:
            await get_voice_preview(request=_req(), client_id=client.id, current_user=current_user, db=db)

    assert exc_info.value.status_code == 404


async def test_voice_preview_provider_timeout_returns_502():
    """Provider timeout results in 502."""
    import asyncio
    from fastapi import HTTPException
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    bvp = {"voice_brief": "test", "tone": ["direct"]}
    client = _Client(user_id, brand_voice_profile=bvp)

    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    async def _timeout(*args, **kwargs):
        raise asyncio.TimeoutError()

    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=AsyncMock(side_effect=asyncio.TimeoutError())):
        with pytest.raises(HTTPException) as exc_info:
            await get_voice_preview(request=_req(), client_id=client.id, current_user=current_user, db=db)

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail["error"]["code"] == "PROVIDER_ERROR"


async def test_voice_preview_client_not_found_returns_404():
    """Non-existent client returns 404."""
    from fastapi import HTTPException
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    with patch("app.routers.clients.get_client", return_value=None):
        with pytest.raises(HTTPException) as exc_info:
            await get_voice_preview(request=_req(), client_id=uuid.uuid4(), current_user=current_user, db=db)

    assert exc_info.value.status_code == 404


async def test_voice_preview_legacy_bvp_uses_default_voice():
    """Legacy BVP without voice_brief falls back to _DEFAULT_VOICE passed to LLM."""
    from app.routers.clients import get_voice_preview
    from app.integrations.generation_prompts import _DEFAULT_VOICE

    user_id = uuid.uuid4()
    # Legacy BVP: no voice_brief field
    legacy_bvp = {"tone": ["professional"], "cadence": {}, "banned_jargon": []}
    client = _Client(user_id, brand_voice_profile=legacy_bvp)

    current_user = {"user_id": str(user_id)}
    db = AsyncMock()

    captured_args: list = []

    async def capture_call(voice_section: str) -> str:
        captured_args.append(voice_section)
        return "A professional preview sentence for legacy voice."

    with patch("app.routers.clients.get_client", return_value=client), \
         patch("app.routers.clients._call_llm_preview", new=capture_call):
        resp = await get_voice_preview(request=_req(), client_id=client.id, current_user=current_user, db=db)

    assert resp.preview == "A professional preview sentence for legacy voice."
    assert len(captured_args) == 1
    assert captured_args[0] == _DEFAULT_VOICE


# ── Closeout review additions ─────────────────────────────────────────────────

@pytest.mark.parametrize("bad", [0, 5, -1])
def test_onboarding_step_request_rejects_out_of_range(bad):
    from pydantic import ValidationError
    from app.routers.auth import OnboardingStepRequest

    with pytest.raises(ValidationError):
        OnboardingStepRequest(step=bad)


async def test_patch_onboarding_step_after_completion_does_not_resurrect_step():
    """A late fire-and-forget PATCH must not write a step for a completed user."""
    user = _User()
    user.onboarding_completed = True
    sub = _Sub()
    db = AsyncMock()
    db.execute.side_effect = [_db_result(user), _db_result(sub)]

    resp = await patch_onboarding_step(user.id, 3, db)

    assert resp.status_code == 200
    assert json.loads(resp.body)["onboarding_step"] is None
    assert user.onboarding_step is None
    db.commit.assert_not_called()


async def test_voice_preview_strips_em_dashes_from_model_output():
    from app.routers.clients import get_voice_preview

    user_id = uuid.uuid4()
    client = _Client(user_id, brand_voice_profile={"voice_brief": "casual", "tone": ["casual"]})

    with patch("app.routers.clients.get_client", return_value=client),          patch("app.routers.clients._call_llm_preview", new=AsyncMock(return_value="Plan ahead — then write -- fast.")):
        resp = await get_voice_preview(
            request=_req(), client_id=client.id, current_user={"user_id": str(user_id)}, db=AsyncMock()
        )

    assert "—" not in resp.preview
    assert "--" not in resp.preview
    assert resp.preview == "Plan ahead, then write, fast."


def test_voice_preview_route_is_rate_limited():
    import inspect
    import app.routers.clients as mod

    src = inspect.getsource(mod)
    route_idx = src.index('@router.post("/{client_id}/voice-preview"')
    assert '@limiter.limit("10/minute")' in src[route_idx:route_idx + 200]
