"""Plain copy for a post's last publish result (Story 34-23).

The publish run records one result per platform on its job
(``jobs.error_details``): a success token, a neutral token, an engine token
such as ``outcome_unknown``, ``over_limit``, or an error string. The Campaign
page shows a failed post's reason on its card, so this module turns a failed
result into one plain sentence, and every other result into None.

A leg that failed inside the resumable engine records its own plain reason in
``meta.publish_failure``; that reason always wins over the job result.
"""
from __future__ import annotations

import re
from typing import Optional

from app.services.post_formats import platform_display_name

# Results that are not a failure: published, nothing to send, still running.
_NOT_FAILED_RESULTS = frozenset(
    {
        "success",
        "success_text_only",
        "already_published",
        "skipped",
        "already_publishing",
        "processing",
        "retrying",
    }
)

OUTCOME_UNKNOWN_RESULT = "outcome_unknown"
LOW_CONFIDENCE_RESULT = "low_confidence"
INTERRUPTED_RESULT = "interrupted"
OVER_LIMIT_RESULT = "over_limit"

# Raw error strings the publisher records ("x returned 403: ...",
# "Unexpected error: ..."): never shown as they are.
_RAW_ERROR = re.compile(r"^(\S+ returned \d{3}:|Unexpected error:)", re.IGNORECASE)
_RAW_STATUS = re.compile(r"^\S+ returned (\d{3}):")


def is_failed_result(result: Optional[str]) -> bool:
    """True when a platform's job result is a failure."""
    return isinstance(result, str) and bool(result.strip()) and result not in _NOT_FAILED_RESULTS


def publish_result_message(
    platform: str, result: Optional[str], *, over_limit_message: Optional[str] = None
) -> Optional[str]:
    """The plain reason a platform's last publish failed, or None when it did not fail.

    ``over_limit_message`` is the current Post text check
    (``feed_over_limit_message``), used for the ``over_limit`` result when
    the text is still over the limit.
    """
    if not is_failed_result(result):
        return None
    name = platform_display_name(platform)
    if result == OUTCOME_UNKNOWN_RESULT:
        return (
            f"PersonnaPress sent this post to {name} but did not get an answer, so it may already be live. "
            f"Check your {name} account first. If the post is not there, choose Post again anyway."
        )
    if result == LOW_CONFIDENCE_RESULT:
        # GitHub Pages: the content folder of the repository was not found.
        return (
            f"{name} was not updated because PersonnaPress could not find the content folder. "
            f"Set the publish path in Connections, then retry {name}."
        )
    if result == INTERRUPTED_RESULT:
        return f"Publishing to {name} stopped part way. Retry {name} to send the rest."
    if result == OVER_LIMIT_RESULT:
        if over_limit_message:
            return f"{over_limit_message} Shorten it, then retry {name}."
        return f"The post text was over the {name} limit. Shorten it, then retry {name}."
    if _RAW_ERROR.match(result):
        status = _RAW_STATUS.match(result)
        code = int(status.group(1)) if status else None
        if code in (401, 403):
            return f"{name} refused the post. Reconnect {name}, then retry."
        if code == 429:
            return f"{name} is limiting posts right now. Wait a few minutes, then retry {name}."
        return f"{name} did not accept the post. Retry {name} to try again."
    # Every other recorded reason is already a plain sentence (the pre-publish
    # gate at fire time, the engine's reasons).
    return result.strip()


# Keys a publish job uses for a failure that belongs to no one platform.
_JOB_LEVEL_KEYS = ("general", "error")
_UNEXPECTED_JOB_FAILURE = "Publishing stopped because of an unexpected error. Try publishing again."


def job_failure_message(results) -> Optional[str]:
    """The plain reason a whole publish job failed (its ``general`` or ``error`` result), or None.

    A reason the workers wrote as a plain sentence is kept; an exception text
    or any other raw string becomes one generic sentence.
    """
    if not isinstance(results, dict):
        return None
    for key in _JOB_LEVEL_KEYS:
        value = results.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip()
        if _RAW_ERROR.match(text) or not _is_plain_sentence(text):
            return _UNEXPECTED_JOB_FAILURE
        return text
    return None


def _is_plain_sentence(text: str) -> bool:
    """A sentence a person wrote for people: capitalised, ends with a full stop, no code-ish marks."""
    return (
        text[:1].isupper()
        and text.endswith(".")
        and not any(mark in text for mark in (":", "{", "}", "_", "Traceback", "Error("))
    )
