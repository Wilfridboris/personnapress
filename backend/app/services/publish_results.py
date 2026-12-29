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

from app.core.exceptions import PlatformError
from app.db.repositories.jobs import is_reached_result
from app.services.post_formats import available_formats, platform_display_name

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


def is_lasting_result(result: Optional[str]) -> bool:
    """The post is out, or may be. This stays known when its platform is removed from the Campaign."""
    return is_reached_result(result) or result == OUTCOME_UNKNOWN_RESULT


# Raw error strings the publisher records ("x returned 403: ...",
# "Unexpected error: ..."): never shown as they are.
_RAW_STATUS = re.compile(r"^[\w .-]{1,40} returned (\d{1,3})(?::|$)")
_UNEXPECTED = "Unexpected error:"


def _is_raw(result: str) -> bool:
    return bool(_RAW_STATUS.match(result)) or result.lower().startswith(_UNEXPECTED.lower())


def says_duplicate(text: str) -> bool:
    """True when a platform's own words refuse a post because it already has the same one."""
    return "duplicate" in text.lower()


def failure_result(exc: Exception) -> str:
    """What a publish run records for a failed platform: a plain sentence, or a raw error to translate.

    An error nobody expected is recorded by its type only. Its text can hold a query or an address.
    """
    if isinstance(exc, PlatformError):
        return f"{exc.platform} returned {exc.status_code}: {exc.message}"
    plain = getattr(exc, "message", None)
    if isinstance(plain, str) and _is_plain_sentence(plain):
        return plain
    return f"{_UNEXPECTED} {type(exc).__name__}"


def is_failed_result(result: Optional[str]) -> bool:
    """True when a platform's job result is a failure."""
    return isinstance(result, str) and bool(result.strip()) and result not in _NOT_FAILED_RESULTS


def request_began(meta) -> bool:
    """What a post's record says about its request: it is written down right before a post is sent.

    With an unknown result and no such record, the run was cut off, and nobody knows how far it got.
    """
    return isinstance(meta, dict) and any(isinstance(meta.get(key), dict) for key in ("publish_attempt", "publish_sent_before"))


def _unknown_result_message(platform: str, began: Optional[bool]) -> str:
    name = platform_display_name(platform)
    if not available_formats(platform):  # a blog, whose article has no post row that could say more
        return (
            f"PersonPress does not know if this article went out to {name}, so it may already be live. "
            f"Check your {name} site. If the article is there, choose It is live. If it is not, choose Post again anyway."
        )
    if began:
        what = f"PersonPress sent this post to {name} but did not get an answer, so it may already be live."
    elif began is None:
        what = f"PersonPress does not know if this post went out to {name}, so it may already be live."
    else:
        what = f"PersonPress was interrupted while it published to {name}, and does not know if this post went out."
    return (
        f"{what} Check your {name} account. If the post is there, choose It is live. "
        "If it is not, choose Post again anyway."
    )


def publish_result_message(
    platform: str, result: Optional[str], *, over_limit_message: Optional[str] = None, began: Optional[bool] = None,
) -> Optional[str]:
    """The plain reason a platform's last publish failed, or None when it did not fail.

    ``over_limit_message`` is the current Post text check
    (``feed_over_limit_message``), used for the ``over_limit`` result when
    the text is still over the limit. ``began`` is ``request_began`` of the
    post, for an unknown result; None when the caller has only the result.
    """
    if not is_failed_result(result):
        return None
    name = platform_display_name(platform)
    if result == OUTCOME_UNKNOWN_RESULT:
        return _unknown_result_message(platform, began)
    if result == LOW_CONFIDENCE_RESULT:
        # GitHub Pages: the content folder of the repository was not found.
        return (
            f"{name} was not updated because PersonPress could not find the content folder. "
            f"Set the publish path in Connections, then retry {name}."
        )
    if result == INTERRUPTED_RESULT:
        return f"Publishing to {name} stopped part way. Retry {name} to send the rest."
    if result == OVER_LIMIT_RESULT:
        if over_limit_message:
            return f"{over_limit_message} Shorten it, then retry {name}."
        return f"The post text was over the {name} limit. Shorten it, then retry {name}."
    if _is_raw(result):
        status = _RAW_STATUS.match(result)
        code = int(status.group(1)) if status else None
        if code is not None and 400 <= code < 500 and says_duplicate(result):
            return f"{name} already has a post with this text. Change the text, then retry {name}."
        if code == 401:
            return f"{name} refused the post. Reconnect {name}, then retry."
        if code == 403:
            return (
                f"{name} did not allow this post. Check that your {name} account can post, "
                f"or reconnect {name}, then retry."
            )
        if code is None:
            return f"Publishing to {name} stopped because of an unexpected error. Retry {name} to try again."
        if code == 429:
            return f"{name} is limiting posts right now. Wait a few minutes, then retry {name}."
        return f"{name} did not accept the post. Retry {name} to try again."
    # Every other recorded reason is already a plain sentence (the pre-publish
    # gate at fire time, the engine's reasons).
    return result.strip()


#: The result of a scheduled post that could not go out for a day.
TOO_LATE = (
    "This post could not go out at its time and is now more than 24 hours late, so it was not sent. "
    "Retry to post it now."
)
#: The result of a post whose time passed while its Campaign waited for review.
PASSED_IN_REVIEW = (
    "The time of this post had passed when the Campaign was approved, so it was not sent. Retry to post it now."
)
#: A run that never began. Nothing was tried, so the post itself keeps no note of it.
NEVER_BEGAN = frozenset({TOO_LATE, PASSED_IN_REVIEW})

# Keys a publish job uses for a failure that belongs to no one platform.
JOB_LEVEL_KEYS = ("general", "error")
_UNEXPECTED_JOB_FAILURE = "Publishing stopped because of an unexpected error. Try publishing again."


def job_failure_message(results) -> Optional[str]:
    """The plain reason a whole publish job failed (its ``general`` or ``error`` result), or None.

    A reason the workers wrote as a plain sentence is kept; an exception text
    or any other raw string becomes one generic sentence.
    """
    if not isinstance(results, dict):
        return None
    for key in JOB_LEVEL_KEYS:
        value = results.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip()
        if _is_raw(text) or not _is_plain_sentence(text):
            return _UNEXPECTED_JOB_FAILURE
        return text
    return None


def not_connected_message(platform: str) -> str:
    """The result of a post whose platform is not connected (any more) when it is to go out."""
    name = platform_display_name(platform)
    return f"{name} was not connected any more, so this post was not sent. Connect {name}, then retry."


def result_for_each(results: dict[str, str], platforms, reason: str) -> dict[str, str]:
    """A result for the whole job becomes one for each of these platforms that has none yet.

    With the job's own words when they are a sentence for people, else with ``reason``. So each post
    shows what happened, and has its own Retry. Without any platform the results stay as they are.
    """
    of_job = next((results[key] for key in JOB_LEVEL_KEYS if key in results), None)
    if of_job is None or not platforms:
        return results
    said = of_job.strip() if isinstance(of_job, str) and _is_plain_sentence(of_job.strip()) else reason
    known = {key: value for key, value in results.items() if key not in JOB_LEVEL_KEYS}
    return {**dict.fromkeys(platforms, said), **known}


def _is_plain_sentence(text: str) -> bool:
    """A sentence a person wrote for people: capitalised, ends with a full stop, no code-ish marks."""
    return (
        text[:1].isupper()
        and text.endswith(".")
        and not any(mark in text for mark in (":", "{", "}", "_", "Traceback", "Error("))
    )
