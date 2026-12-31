"""Tests for Story 27.3: the per-format content-schema registry.

Covers the content-registry I/O rows: feed/thread/poll validate + read-back,
shape violation raises, unregistered format raises, version constant present,
and that validate_content returns a plain JSONB-safe dict.
"""
import pytest
from pydantic import ValidationError

from app.db.repositories.models import PostFormat
from app.schemas.content_schemas import (
    CONTENT_SCHEMA_VERSION,
    CONTENT_SCHEMAS,
    FeedContent,
    PollContent,
    ThreadContent,
    UnsupportedFormatError,
    parse_content,
    validate_content,
)


def test_version_constant_present():
    assert isinstance(CONTENT_SCHEMA_VERSION, int)
    assert CONTENT_SCHEMA_VERSION >= 1


def test_registry_defines_exactly_phase1_formats():
    assert set(CONTENT_SCHEMAS.keys()) == {
        PostFormat.feed,
        PostFormat.thread,
        PostFormat.poll,
        PostFormat.carousel,
        PostFormat.multi_image,
        PostFormat.story,
        PostFormat.document,  # Story 28.9
        PostFormat.reel,  # Story 29.4
        PostFormat.video,  # Story 29.8
        PostFormat.short,  # Story 32-5
    }
    assert CONTENT_SCHEMAS[PostFormat.feed] is FeedContent
    assert CONTENT_SCHEMAS[PostFormat.thread] is ThreadContent
    assert CONTENT_SCHEMAS[PostFormat.poll] is PollContent


# ---------------------------------------------------------------------------
# validate_content — JSONB-safe dict on write
# ---------------------------------------------------------------------------
def test_validate_feed_on_write():
    result = validate_content(PostFormat.feed, {"text": "hi", "caption": None})
    assert result == {"text": "hi", "caption": None}
    assert isinstance(result, dict)


def test_validate_feed_without_caption():
    result = validate_content(PostFormat.feed, {"text": "hi"})
    assert result == {"text": "hi", "caption": None}


def test_validate_thread_on_write_preserves_order():
    result = validate_content(
        PostFormat.thread, {"posts": [{"text": "a"}, {"text": "b"}]}
    )
    assert result == {"posts": [{"text": "a"}, {"text": "b"}]}
    assert [p["text"] for p in result["posts"]] == ["a", "b"]


def test_validate_poll_on_write():
    result = validate_content(
        PostFormat.poll,
        {"question": "?", "options": ["a", "b"], "duration_minutes": 60},
    )
    assert result == {
        "question": "?",
        "options": ["a", "b"],
        "duration_minutes": 60,
    }


def test_validate_content_returns_plain_jsonb_safe_dict():
    result = validate_content(PostFormat.feed, {"text": "hi"})
    # A plain dict, not a Pydantic model; round-trips through JSON.
    assert type(result) is dict
    import json

    assert json.loads(json.dumps(result)) == result


# ---------------------------------------------------------------------------
# parse_content — read-back through the same model
# ---------------------------------------------------------------------------
def test_parse_feed_read_back():
    model = parse_content(PostFormat.feed, {"text": "hi", "caption": None})
    assert isinstance(model, FeedContent)
    assert model.text == "hi"
    assert model.caption is None


def test_parse_thread_read_back():
    model = parse_content(PostFormat.thread, {"posts": [{"text": "a"}, {"text": "b"}]})
    assert isinstance(model, ThreadContent)
    assert [p.text for p in model.posts] == ["a", "b"]


def test_parse_poll_read_back():
    model = parse_content(
        PostFormat.poll,
        {"question": "?", "options": ["a", "b"], "duration_minutes": 60},
    )
    assert isinstance(model, PollContent)
    assert model.question == "?"
    assert model.options == ["a", "b"]
    assert model.duration_minutes == 60


def test_validate_then_parse_round_trip():
    stored = validate_content(
        PostFormat.poll,
        {"question": "?", "options": ["a", "b"], "duration_minutes": 60},
    )
    model = parse_content(PostFormat.poll, stored)
    assert isinstance(model, PollContent)
    assert model.duration_minutes == 60


# ---------------------------------------------------------------------------
# Shape violations propagate as Pydantic ValidationError
# ---------------------------------------------------------------------------
def test_poll_missing_question_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(
            PostFormat.poll, {"options": ["a", "b"], "duration_minutes": 60}
        )


def test_poll_wrong_type_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(
            PostFormat.poll,
            {"question": "?", "options": ["a"], "duration_minutes": "not-an-int"},
        )


def test_feed_missing_text_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(PostFormat.feed, {"caption": "x"})


def test_feed_blank_text_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(PostFormat.feed, {"text": "   "})


def test_thread_empty_posts_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(PostFormat.thread, {"posts": []})


def test_thread_blank_post_text_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(PostFormat.thread, {"posts": [{"text": "   "}]})


def test_poll_blank_question_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(
            PostFormat.poll,
            {"question": "   ", "options": ["a", "b"], "duration_minutes": 60},
        )


def test_poll_blank_option_raises_validation_error():
    with pytest.raises(ValidationError):
        validate_content(
            PostFormat.poll,
            {"question": "?", "options": ["a", "  "], "duration_minutes": 60},
        )


# ---------------------------------------------------------------------------
# Unregistered format raises UnsupportedFormatError
# ---------------------------------------------------------------------------
def _without_video():
    from unittest.mock import patch

    reduced = {k: v for k, v in CONTENT_SCHEMAS.items() if k is not PostFormat.video}
    return patch.dict("app.schemas.content_schemas.CONTENT_SCHEMAS", reduced, clear=True)


def test_validate_unregistered_format_raises():
    # Every PostFormat is registered since Story 29.8; drop one to prove the error path.
    with _without_video():
        with pytest.raises(UnsupportedFormatError) as exc_info:
            validate_content(PostFormat.video, {"text": "hi"})
    assert "video" in str(exc_info.value)


def test_parse_unregistered_format_raises():
    with _without_video():
        with pytest.raises(UnsupportedFormatError) as exc_info:
            parse_content(PostFormat.video, {"text": "hi"})
    assert "video" in str(exc_info.value)


def test_every_post_format_is_registered():
    # Story 29.8 registered the last one (video).
    assert set(CONTENT_SCHEMAS) == set(PostFormat)


def test_video_uses_the_reel_shape_for_its_post_text():
    from app.schemas.content_schemas import ReelContent, VideoContent

    assert CONTENT_SCHEMAS[PostFormat.video] is VideoContent
    assert issubclass(VideoContent, ReelContent)
    out = validate_content(PostFormat.video, {"caption": "Watch this"})
    assert out == {"caption": "Watch this", "slides": None, "share_to_feed": True}
    with pytest.raises(Exception):
        validate_content(PostFormat.video, {"caption": "x", "text": "y"})


# ---------------------------------------------------------------------------
# Carousel / multi-image shape (Story 28.2, schema version 2)
# ---------------------------------------------------------------------------
def test_schema_version_is_eight():
    # 2 = carousel/multi_image (28.2); 3 = story (28.6); 4 = document (28.9);
    # 5 = reel (29.4); 6 = video (29.8); 7 = cover and trial (36-8a); 8 = short (32-5).
    assert CONTENT_SCHEMA_VERSION == 8


@pytest.mark.parametrize("fmt", [PostFormat.carousel, PostFormat.multi_image])
def test_carousel_and_multi_image_share_one_model(fmt):
    from app.schemas.content_schemas import CarouselContent

    assert CONTENT_SCHEMAS[fmt] is CarouselContent
    out = validate_content(
        fmt, {"caption": "Post text", "slides": [{"caption": "One"}, {}]}
    )
    assert out == {
        "caption": "Post text",
        "slides": [{"caption": "One"}, {"caption": None}],
    }
    parsed = parse_content(fmt, out)
    assert isinstance(parsed, CarouselContent)
    assert parsed.slides[0].caption == "One"


@pytest.mark.parametrize("fmt", [PostFormat.carousel, PostFormat.multi_image])
def test_carousel_caption_may_be_empty_and_slides_optional(fmt):
    assert validate_content(fmt, {"caption": ""}) == {"caption": "", "slides": None}
    assert validate_content(fmt, {}) == {"caption": "", "slides": None}


@pytest.mark.parametrize("fmt", [PostFormat.carousel, PostFormat.multi_image])
def test_carousel_rejects_extra_keys(fmt):
    with pytest.raises(ValidationError):
        validate_content(fmt, {"caption": "x", "media_refs": ["a"]})
    with pytest.raises(ValidationError):
        validate_content(fmt, {"caption": "x", "slides": [{"caption": "a", "alt": "b"}]})
