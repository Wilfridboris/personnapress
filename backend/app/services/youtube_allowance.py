"""How many Shorts one account may send to YouTube in a day (story 32-5).

YouTube allows PersonPress 100 uploads a day, for all accounts together. A place is taken before an upload session
is opened, and given back when Google refused to open it.
"""
import logging
import uuid
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

import sentry_sdk
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.repositories.models import YouTubeUploadDay, utcnow
from app.services import video_publish as vp

logger = logging.getLogger(__name__)

#: Of the 100 a day that Google allows the app.
WARN_AT = 80
#: A place that is given back can bring the app to ``WARN_AT`` twice.
_warned: Optional[date] = None


class AllSent(Exception):
    """The account has no place left today."""

    def __init__(self, sent: int):
        super().__init__("the account has no YouTube upload left today")
        self.sent = sent


def google_now() -> datetime:
    """Google's day ends at midnight in California."""
    return datetime.fromtimestamp(vp.wall_now(), ZoneInfo("America/Los_Angeles"))


class Allowance:
    """The place of one upload session."""

    def __init__(self, db: AsyncSession, user_id: uuid.UUID):
        self._db, self._user_id = db, user_id
        self._day: Optional[date] = None

    def _today(self) -> tuple:
        return YouTubeUploadDay.user_id == self._user_id, YouTubeUploadDay.day == self._day

    async def take(self) -> None:
        """Raises ``AllSent``. Commits."""
        global _warned
        db, day = self._db, google_now().date()
        self._day = day
        # One at a time, so that nobody passes on a place that is gone and one of them sees ``WARN_AT``.
        await db.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"youtube_uploads:{day}"}
        )
        sent = await db.scalar(sa.select(YouTubeUploadDay.sessions).where(*self._today())) or 0
        if sent >= settings.YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT:
            await db.commit()
            raise AllSent(sent)
        await db.execute(
            pg_insert(YouTubeUploadDay)
            .values(id=uuid.uuid4(), user_id=self._user_id, day=day, sessions=1, updated_at=utcnow())
            .on_conflict_do_update(
                index_elements=["user_id", "day"], set_={"sessions": sent + 1, "updated_at": utcnow()}
            )
        )
        of_all = await db.scalar(sa.select(sa.func.sum(YouTubeUploadDay.sessions)).where(YouTubeUploadDay.day == day))
        await db.commit()
        if of_all == WARN_AT and _warned != day:
            _warned = day
            logger.warning("YouTube uploads today: %s of the 100 that Google allows", of_all)
            sentry_sdk.capture_message(
                f"PersonPress opened {of_all} YouTube uploads today. Google allows 100 a day for the whole app.",
                level="warning",
            )

    async def give_back(self) -> None:
        await self._db.execute(
            sa.update(YouTubeUploadDay)
            .where(*self._today(), YouTubeUploadDay.sessions > 0)
            .values(sessions=YouTubeUploadDay.sessions - 1, updated_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        await self._db.commit()
