"""The one LinkedIn API version every LinkedIn call sends (Story 36-2).

LinkedIn releases a version most months and ends each one about a year later;
after that every call answers 426 and nothing publishes. To move on, read the
notes between the two versions, then change both constants together.

Notes: https://learn.microsoft.com/en-us/linkedin/marketing/integrations/recent-changes
End dates: https://learn.microsoft.com/en-us/linkedin/marketing/integrations/migrations#api-migration-status
Both read on 2026-12-28: no change between 202602 and 202611 touches what we send or read.
"""

import logging
from datetime import date, timedelta

import sentry_sdk

from app.db.repositories.models import utcnow

logger = logging.getLogger(__name__)

LINKEDIN_API_VERSION = "202611"
LINKEDIN_API_VERSION_ENDS = date(2027, 11, 16)

WARN_BEFORE = timedelta(days=60)


def version_warning(today: date) -> str | None:
    """What to tell the owner when the version is about to end or has ended, else None."""
    if today < LINKEDIN_API_VERSION_ENDS - WARN_BEFORE:
        return None
    when = "ended" if today >= LINKEDIN_API_VERSION_ENDS else "ends"
    return (
        f"LinkedIn API version {LINKEDIN_API_VERSION} {when} on {LINKEDIN_API_VERSION_ENDS.isoformat()}. "
        "LinkedIn posts and analytics fail from that day: update app/integrations/linkedin_version.py."
    )


async def linkedin_version_check() -> None:
    """Daily job: report a LinkedIn version that is about to end. Never raises."""
    message = version_warning(utcnow().date())
    if message is None:
        return
    logger.warning(message)
    sentry_sdk.capture_message(message, level="warning")
