"""Story 28.1: guards for the pre-phase verifications (OQ-3 and OQ-4).

OQ-3: LinkedIn Multi-image accepts 2 to 20 images (verified 2026-11-30).
OQ-4: the Facebook Login flow uses the instagram_* permission family, so neither
the instagram_business_* names nor the legacy business_* scopes (both Instagram
Login only) may appear in the env example configs that document the config_id.
"""
import re
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from app.integrations.meta import (
    FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS,
    INSTAGRAM_LOGIN_PERMISSION_PREFIX,
)
from app.services.platform_limits import (
    LINKEDIN_MULTI_IMAGE_FORMATS,
    LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS,
    LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES,
    LINKEDIN_MULTI_IMAGE_MAX_PIXELS,
    LINKEDIN_MULTI_IMAGE_RANGE,
    MediaCountRange,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_ENV_EXAMPLES = [
    _REPO_ROOT / "backend" / ".env.example",
    _REPO_ROOT / "frontend" / ".env.local.example",
]
# Legacy Instagram Login scope values deprecated on January 27, 2025.
_LEGACY_INSTAGRAM_LOGIN_SCOPES = re.compile(
    r"(?<![a-z_])business_(basic|content_publish|manage_comments|manage_messages)\b",
    re.IGNORECASE,
)


def _read_env_example(env_path: Path) -> str:
    if not env_path.is_file():
        pytest.skip(f"{env_path} not present in this checkout")
    return env_path.read_text(encoding="utf-8")


# ── OQ-3: LinkedIn Multi-image range ─────────────────────────────────────────


@pytest.mark.parametrize("count", [2, 10, 20])
def test_linkedin_multi_image_range_accepts_in_range_counts(count: int) -> None:
    assert LINKEDIN_MULTI_IMAGE_RANGE.contains(count) is True


@pytest.mark.parametrize("count", [-1, 0, 1, 21])
def test_linkedin_multi_image_range_rejects_out_of_range_counts(count: int) -> None:
    assert LINKEDIN_MULTI_IMAGE_RANGE.contains(count) is False


@pytest.mark.parametrize("count", [True, False, 2.5, None, "3"])
def test_media_count_range_rejects_non_integer_counts(count) -> None:
    assert LINKEDIN_MULTI_IMAGE_RANGE.contains(count) is False


def test_linkedin_multi_image_range_bounds_match_verified_docs() -> None:
    assert LINKEDIN_MULTI_IMAGE_RANGE.min_items == 2
    assert LINKEDIN_MULTI_IMAGE_RANGE.max_items == 20


def test_linkedin_multi_image_media_constants_match_verified_docs() -> None:
    assert LINKEDIN_MULTI_IMAGE_MAX_PIXELS == 36_152_320
    assert LINKEDIN_MULTI_IMAGE_FORMATS == frozenset({"jpg", "jpeg", "gif", "png"})
    assert LINKEDIN_MULTI_IMAGE_MAX_GIF_FRAMES == 250
    assert LINKEDIN_MULTI_IMAGE_MAX_ALT_TEXT_CHARS == 4086


@pytest.mark.parametrize("min_items,max_items", [(0, 5), (-1, 3), (5, 4), (1, 0)])
def test_media_count_range_rejects_bad_bounds(min_items: int, max_items: int) -> None:
    with pytest.raises(ValueError):
        MediaCountRange(min_items=min_items, max_items=max_items)


@pytest.mark.parametrize("min_items,max_items", [(2.5, 5), ("2", 5), (2, 5.0), (True, 3)])
def test_media_count_range_rejects_non_integer_bounds(min_items, max_items) -> None:
    with pytest.raises(TypeError):
        MediaCountRange(min_items=min_items, max_items=max_items)


def test_media_count_range_allows_single_value_range() -> None:
    single = MediaCountRange(min_items=1, max_items=1)
    assert single.contains(1) is True
    assert single.contains(2) is False


def test_media_count_range_is_immutable() -> None:
    fresh = MediaCountRange(min_items=2, max_items=20)
    with pytest.raises(FrozenInstanceError):
        fresh.max_items = 10  # type: ignore[misc]


# ── OQ-4: Meta permission family ─────────────────────────────────────────────


def test_facebook_login_instagram_permissions_are_instagram_family() -> None:
    assert FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS == frozenset(
        {"instagram_basic", "instagram_content_publish"}
    )
    for name in FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS:
        assert name.startswith("instagram_")
        assert not name.startswith(INSTAGRAM_LOGIN_PERMISSION_PREFIX)
        assert not _LEGACY_INSTAGRAM_LOGIN_SCOPES.search(name)


def test_instagram_login_prefix_value() -> None:
    assert INSTAGRAM_LOGIN_PERMISSION_PREFIX == "instagram_business_"


@pytest.mark.parametrize("env_path", _ENV_EXAMPLES, ids=lambda p: p.name)
def test_env_examples_document_facebook_login_permissions(env_path: Path) -> None:
    text = _read_env_example(env_path)
    for name in (*sorted(FACEBOOK_LOGIN_INSTAGRAM_PERMISSIONS), "pages_read_engagement"):
        assert re.search(rf"\b{re.escape(name)}\b", text), (
            f"{env_path.name} must document {name}"
        )


@pytest.mark.parametrize("env_path", _ENV_EXAMPLES, ids=lambda p: p.name)
def test_env_examples_never_reference_instagram_login_permissions(env_path: Path) -> None:
    text = _read_env_example(env_path)
    assert INSTAGRAM_LOGIN_PERMISSION_PREFIX not in text.lower(), (
        f"{env_path.name} must not reference instagram_business_* permission names"
    )
    assert not _LEGACY_INSTAGRAM_LOGIN_SCOPES.search(text), (
        f"{env_path.name} must not reference legacy Instagram Login scope values"
    )
