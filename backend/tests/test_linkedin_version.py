"""One LinkedIn API version for every call, and a warning before it ends (Story 36-2)."""

import re
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from app.integrations import linkedin, linkedin_metrics, linkedin_version

APP = Path(linkedin_version.__file__).resolve().parents[1]


def test_the_version_and_its_end_date():
    assert linkedin_version.LINKEDIN_API_VERSION == "202611"
    assert linkedin_version.LINKEDIN_API_VERSION_ENDS == date(2027, 11, 16)


def test_posting_and_analytics_send_the_shared_version():
    version = linkedin_version.LINKEDIN_API_VERSION
    assert linkedin._rest_post_headers("t")["LinkedIn-Version"] == version
    assert linkedin_metrics._LI_HEADERS["LinkedIn-Version"] == version


def test_no_call_names_a_version_of_its_own():
    own = re.compile(r"""LinkedIn-Version["']\s*:\s*f?["']""")
    found = [str(p.relative_to(APP)) for p in APP.rglob("*.py") if own.search(p.read_text(encoding="utf-8"))]
    assert found == []


@pytest.mark.parametrize(
    ("today", "words"),
    [
        (date(2027, 9, 16), None),
        (date(2027, 9, 17), "ends on 2027-11-16"),
        (date(2027, 11, 15), "ends on 2027-11-16"),
        (date(2027, 11, 16), "ended on 2027-11-16"),
    ],
)
def test_the_warning_starts_sixty_days_ahead(today, words):
    message = linkedin_version.version_warning(today)
    assert message is None if words is None else words in message


@pytest.mark.asyncio
@pytest.mark.parametrize(("now", "reports"), [(datetime(2027, 1, 5), 0), (datetime(2027, 10, 1), 1)])
async def test_the_daily_check_reports_to_sentry_only_when_due(now, reports):
    with (
        patch.object(linkedin_version, "utcnow", return_value=now),
        patch.object(linkedin_version.sentry_sdk, "capture_message") as sent,
    ):
        await linkedin_version.linkedin_version_check()
    assert sent.call_count == reports
