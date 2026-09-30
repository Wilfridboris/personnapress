"""Per-format content-schema registry (Story 27.3).

The single versioned source of truth for what a Campaign post's ``content``
JSONB looks like per Post Format. One Pydantic v2 model per Phase 1 format
(``feed``, ``thread``, ``poll``), keyed by the canonical ``PostFormat`` enum.

Producers call ``validate_content`` on write (parse through the model, return a
JSONB-safe dict). Readers call ``parse_content`` to recover the typed model.
Adding a field is a ``CONTENT_SCHEMA_VERSION`` bump plus a model edit, never an
ad-hoc key on ``content``.

Scope (per spec): these models enforce SHAPE and types only, plus basic
non-empty structural integrity. User-facing business rules (poll 2-to-4 option
count, duration bounds, per-post character limits) are Story 27.8's pre-publish
validation framework and are intentionally NOT enforced here.
"""
from typing import Optional

from pydantic import BaseModel, ConfigDict, field_validator

from app.db.repositories.models import PostFormat

# Bump this when a field is added to any content schema below. A field addition
# is a version bump plus a model edit, never an ad-hoc key on ``content``.
CONTENT_SCHEMA_VERSION: int = 1


class UnsupportedFormatError(Exception):
    """Raised when a PostFormat has no registered content schema."""

    def __init__(self, post_format: PostFormat):
        self.post_format = post_format
        super().__init__(f"No content schema registered for post format {post_format.value}")


class FeedContent(BaseModel):
    """Feed post: a single body of text with an optional caption."""

    model_config = ConfigDict(extra="forbid")

    text: str
    caption: Optional[str] = None

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("text must not be empty")
        return v


class ThreadPost(BaseModel):
    """A single post within a thread."""

    model_config = ConfigDict(extra="forbid")

    text: str

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("text must not be empty")
        return v


class ThreadContent(BaseModel):
    """Thread: an ordered list of posts."""

    model_config = ConfigDict(extra="forbid")

    posts: list[ThreadPost]

    @field_validator("posts")
    @classmethod
    def posts_not_empty(cls, v: list[ThreadPost]) -> list[ThreadPost]:
        if not v:
            raise ValueError("posts must not be empty")
        return v


class PollContent(BaseModel):
    """Poll: a question, a list of option strings, and a duration in minutes."""

    model_config = ConfigDict(extra="forbid")

    question: str
    options: list[str]
    duration_minutes: int

    @field_validator("question")
    @classmethod
    def question_not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("question must not be empty")
        return v

    @field_validator("options")
    @classmethod
    def options_not_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("options must not be empty")
        for option in v:
            if not option or not option.strip():
                raise ValueError("options must not contain empty values")
        return v


# The registry: canonical PostFormat -> its content model.
CONTENT_SCHEMAS: dict[PostFormat, type[BaseModel]] = {
    PostFormat.feed: FeedContent,
    PostFormat.thread: ThreadContent,
    PostFormat.poll: PollContent,
}


def _model_for(post_format: PostFormat) -> type[BaseModel]:
    model = CONTENT_SCHEMAS.get(post_format)
    if model is None:
        raise UnsupportedFormatError(post_format)
    return model


def validate_content(post_format: PostFormat, data: dict) -> dict:
    """Validate ``data`` against the format's model and return a JSONB-safe dict.

    Raises ``UnsupportedFormatError`` for a format with no registered schema and
    lets Pydantic ``ValidationError`` propagate for shape/type violations.
    """
    model = _model_for(post_format)
    return model.model_validate(data).model_dump(mode="json")


def parse_content(post_format: PostFormat, data: dict) -> BaseModel:
    """Parse stored ``data`` back into the typed content model instance.

    Raises ``UnsupportedFormatError`` for a format with no registered schema and
    lets Pydantic ``ValidationError`` propagate for shape/type violations.
    """
    model = _model_for(post_format)
    return model.model_validate(data)
