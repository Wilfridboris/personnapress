"""Tells which request of a publish makes the post public.

A plain Post takes several requests on some platforms: who is posting, a
container, its status, and at last the one that puts the post live. An answer
that is lost only leaves the result unknown for that last one.
"""
from contextlib import contextmanager
from typing import Iterator

_MARK = "nothing_public"


@contextmanager
def nothing_public_yet() -> Iterator[None]:
    """An error raised in here came before the request that makes the post public."""
    try:
        yield
    except Exception as exc:
        setattr(exc, _MARK, True)
        raise


def was_nothing_public(exc: BaseException) -> bool:
    return getattr(exc, _MARK, False) is True


def live_url(answer, key: str) -> str:
    """The address of an article that a site says is live, "" when its answer does not hold one.

    Never raises: an answer that cannot be read does not undo what the site did.
    """
    try:
        url = answer.json().get(key)
    except (AttributeError, ValueError):
        return ""
    return url if isinstance(url, str) else ""
