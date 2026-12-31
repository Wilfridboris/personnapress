"""Post a YouTube Short through the durable engine (story 32-5).

The rule behind every choice here: before YouTube has the whole video a retry is safe, afterwards a retry
makes a second one. So the last piece is the step that posts, and right before it is sent the upload session is
asked, and with it every earlier session of this post that got its last piece (``_LAST_PIECE_SENT``). Only "Post
again anyway" gives such a session up.

Steps, with a fingerprint of the channel, the file, the texts and the choices in each name:

- ``yt_short_start_``: opens the upload session. Its ref is the session (``Session``), encrypted.
- ``yt_short_upload_``: sends all but the last piece. Left out when the file is one piece.
- ``yt_short_finish_``: sends the rest. Its ref is the video id.
- ``yt_short_ready_``: waits until YouTube has processed the video.
"""
import asyncio
import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_credential, encrypt_credential
from app.core.sentry import error_place
from app.db.repositories.campaign_posts import (
    CONFIRMED_LIVE_KEY,
    PUBLISH_CHECKPOINT_KEY,
    PUBLISH_CONTINUATION_KEY,
    PUBLISH_REFUSED_VIDEOS_KEY,
    PUBLISH_SENT_BEFORE_KEY,
    PUBLISH_SENT_FOR_KIDS_KEY,
    PUBLISH_STILL_PROCESSING_KEY,
    PUBLISH_TIMEOUT_KEY,
    clear_publish_failure,
    clear_publish_meta,
    get_campaign_post,
    note_sent_media,
    reopen_failed_post,
    set_publish_failure,
    set_publish_meta,
    set_publish_progress,
    upsert_campaign_post,
)
from app.db.repositories.clients import get_client
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat, utcnow
from app.integrations import supabase_storage, youtube_video
from app.integrations.public_request import nothing_public_yet
from app.integrations.youtube_auth import GoogleError
from app.integrations.youtube_video import SessionGone, Upload
from app.schemas import content_schemas
from app.services import video_publish as vp
from app.services import youtube_allowance, youtube_connection, youtube_short
from app.services.connection_health import RECONNECT_REFRESH_FAILED, RECONNECT_SIGNED_OUT
from app.services.publish_dispatch import (
    PUBLISH_IN_PROGRESS_RESULT,
    PublishHalted,
    PublishOutcomeUnknownError,
    PublishStepResult,
    ReconcileResult,
    register_reconcile,
    register_step,
)

logger = logging.getLogger(__name__)

PLATFORM = youtube_short.PLATFORM
FORMAT = PostFormat.short

_ANY = "yt_short_"
_START = "yt_short_start_"
_UPLOAD = "yt_short_upload_"
_FINISH = "yt_short_finish_"
_READY = "yt_short_ready_"
#: On the record of a session: its last piece was sent, and YouTube did not confirm the video.
_LAST_PIECE_SENT = "last_piece_sent"

#: A multiple of ``youtube_video.PIECE_UNIT``.
PIECE_BYTES = 8 * 1024 * 1024
#: The step that posts cannot continue in a later run, so it never sends more than this.
_FINISH_MAX_BYTES = 2 * PIECE_BYTES
#: Pauses before the next try when Google does not answer.
_PAUSES = (2, 5)
#: Google may still be busy with the last piece when it is asked.
_ASK_AGAIN = (0, 5, 15)
#: For all the earlier sessions together, well inside the claim of a run.
_ASK_EARLIER_SECONDS = 120
#: A session lives a week. After this nothing can be learned from it.
_SESSION_KEPT = timedelta(days=8)
_MEDIA_TYPES = {"mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm"}

STOPPED = "The upload to YouTube stopped before it finished, so nothing was posted. Try publishing again."
NOT_REACHED = "PersonPress could not reach YouTube. Try publishing again."
_DAILY_LIMIT = "PersonPress has reached YouTube's upload limit for today, so this Short was not sent."
_CHANNEL_LIMIT = (
    "YouTube says this channel has uploaded too many videos for now, so this Short was not sent. Retry tomorrow."
)
TITLE_REFUSED = "YouTube refused the title. Change it, then publish again."
DESCRIPTION_REFUSED = "YouTube refused the description. Change it, then publish again."
RECONNECT = "Reconnect YouTube in Connections, then publish again."
NOT_ALLOWED = (
    "PersonPress is not allowed to upload to this channel. "
    "Reconnect YouTube in Connections and tick both boxes, then publish again."
)
NO_CHANNEL = "This Google account has no YouTube channel now. Reconnect YouTube in Connections, then publish again."
#: The failures a new sign-in can end. After a refused title or video it changes nothing.
RECONNECT_HELPS = frozenset({RECONNECT, NOT_ALLOWED, NO_CHANNEL})
NOT_PROCESSED = (
    "YouTube received the video but could not process it. Delete it in YouTube Studio, then choose another video here."
)
_VIDEO_MISSING = "The video in this Short is no longer available. Choose a video again."
_VIDEO_NOT_READY = "The video for this Short is not ready yet. Wait until the upload is checked, then publish."

_DAILY_LIMIT_NAMES = frozenset({"quotaExceeded", "dailyLimitExceeded"})
#: Too many calls in a minute. Google did not do what was asked.
_SHORT_LIMIT_NAMES = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
_LIMIT_NAMES = _DAILY_LIMIT_NAMES | _SHORT_LIMIT_NAMES
_NOT_ALLOWED_NAMES = frozenset({"insufficientPermissions", "forbidden"})
#: Google's names for a refusal, in plain words. Never its own text.
_PLAIN_REFUSALS = {
    "invalidVideoMetadata": "it does not accept the title, the description or a choice",
    "mediaBodyRequired": "it found no video in the upload",
    "invalidFilename": "it does not accept the file",
}
_NO_REASON = "YouTube gave no reason"
_REMOVED_BECAUSE = {
    "duplicate": "it is a copy of another video",
    "copyright": "a copyright claim",
    "claim": "a copyright claim",
    "inappropriate": "it breaks YouTube's rules",
    "termsOfUse": "it breaks YouTube's rules",
    "length": "it is too long",
}


class WaitFirst(str):
    """The sentence of a limit. It says "wait", not "this went wrong", so it uses up none of the three attempts."""


class VideoRefused(vp.ProcessingFailedError):
    """YouTube has the video and will not show it. Sending it again would put a second one on the channel."""


class UploadStopped(Exception):
    """YouTube kept less than was sent, more than once. Nothing was posted."""


class LastPieceUnclear(Exception):
    """A last piece was sent and nobody knows what became of it. The engine then asks ``find_video``."""


class EarlierVideoFound(Exception):
    """An earlier session of this post holds the whole video, so this run sent nothing more."""

    def __init__(self, sealed: str, video_id: str):
        super().__init__("an earlier upload of this post is complete")
        self.sealed, self.video_id = sealed, video_id


# ── The steps ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Session:
    """An upload session, and what a later run must know about it when the post was changed since."""

    address: str
    total_bytes: int
    channel_id: str
    media: list[str]
    #: What YouTube was told. The post may say "as the channel", and that answer can change.
    made_for_kids: Optional[bool] = None

    def seal(self) -> str:
        return encrypt_credential(json.dumps(asdict(self)))

    @classmethod
    def open(cls, sealed: str) -> "Session":
        return cls(**json.loads(decrypt_credential(sealed)))


async def _ask_once(sealed: str, access_token: str) -> Upload:
    session = Session.open(sealed)
    return await youtube_video.ask_session(session.address, access_token, session.total_bytes)


async def _ask(session: str, access_token: str) -> Upload:
    """Again after a pause when Google does not answer: asking changes nothing."""
    for pause in _PAUSES:
        try:
            return await _ask_once(session, access_token)
        except GoogleError as e:
            if not e.unreachable:
                raise
        await vp.sleep(pause)
    return await _ask_once(session, access_token)


@register_step(PLATFORM, FORMAT)
async def short_step(action: str, access_token: Optional[str], **details: Any) -> PublishStepResult:
    """One step of a Short. No orchestration: the engine keeps the state."""
    return await {"start": _start, "upload": _upload, "finish": _finish, "ready": _ready}[action](access_token, **details)


async def _ask_earlier(session: str, earlier: list[str], access_token: str) -> bool:
    """Does every earlier session say that it has no whole video? False: one of them does not tell.

    Raises ``EarlierVideoFound``, or the error of a Google that does not answer.
    """
    channel_id, all_say_no = Session.open(session).channel_id, True
    try:
        async with asyncio.timeout(_ASK_EARLIER_SECONDS):
            for other in earlier:
                opened = Session.open(other)
                if opened.channel_id != channel_id:  # this access is not for it
                    all_say_no = False
                    continue
                try:
                    now = await _ask(other, access_token)
                except GoogleError as e:
                    if e.unreachable:
                        raise
                    all_say_no = False
                    continue
                if now.video_id:
                    raise EarlierVideoFound(other, now.video_id)
                all_say_no = all_say_no and now.received < opened.total_bytes
    except TimeoutError:
        return False
    return all_say_no


async def _start(
    access_token: str, *, allowance: youtube_allowance.Allowance, channel_id: str, media: list[str], total_bytes: int,
    **metadata: Any,
) -> PublishStepResult:
    await allowance.take()
    try:
        # Not again after a lost answer: every call counts for the daily limit.
        address = await youtube_video.start_session(access_token, total_bytes=total_bytes, **metadata)
    except GoogleError as e:
        if not e.unreachable or e.name in _LIMIT_NAMES:
            await allowance.give_back()
        raise
    session = Session(address, total_bytes, channel_id, media, metadata["made_for_kids"])
    return PublishStepResult(ref=session.seal())


async def _upload(access_token: str, *, session: str, bucket: str, path: str, total_bytes: int) -> PublishStepResult:
    """Everything but the last piece, so nothing is public yet."""
    head = _bytes_before_last_piece(total_bytes)

    async def _server_offset() -> int:
        return min((await _ask(session, access_token)).received, head)

    async def _send(*, index: int, offset: int, data: bytes, is_last: bool, state: dict) -> None:
        end, at, stuck = offset + len(data), offset, 0
        while at < end:
            try:
                now = await youtube_video.send_piece(
                    Session.open(session).address, access_token, data[at - offset:], at, total_bytes
                )
            except GoogleError as e:
                if not e.unreachable or stuck >= len(_PAUSES):
                    raise
                await vp.sleep(_PAUSES[stuck])
                now = await _ask(session, access_token)
            if now.received < offset:
                raise UploadStopped()
            stuck = 0 if now.received > at else stuck + 1
            if stuck > len(_PAUSES):
                raise UploadStopped()
            at = now.received

    await vp.push_upload(
        platform=PLATFORM, bucket=bucket, path=path, total_bytes=head, chunk_size=PIECE_BYTES, send_chunk=_send,
        protocol=vp.ChunkProtocol.OFFSET, server_offset=_server_offset,
        upload_ref=hashlib.sha256(session.encode()).hexdigest()[:16],
    )
    return PublishStepResult(ref=str(head))


async def _finish(
    access_token: str, *, session: str, last_piece_sent: bool, earlier: list[str], bucket: str, path: str,
    total_bytes: int,
) -> PublishStepResult:
    """Send what is left. The answer to the last piece holds the video id.

    ``last_piece_sent``: an earlier run got this far in this session. ``earlier``: the sessions of other
    versions of this post that got their last piece. Where one of them does not say what became of it,
    nothing is sent.
    """
    with nothing_public_yet():
        lost = not await _ask_earlier(session, earlier, access_token)
        try:
            now = await _ask(session, access_token)
        except SessionGone:
            if not last_piece_sent:
                raise
            lost = True
        else:
            if now.video_id:
                return PublishStepResult(ref=now.video_id)
            lost = lost or now.received >= total_bytes
        if not lost:
            first, left = now.received, total_bytes - now.received
            if left > _FINISH_MAX_BYTES:
                raise UploadStopped()
            data = (await supabase_storage.read_range(bucket, path, first, left)).data
            if len(data) != left:
                raise UploadStopped()
    if lost:
        raise LastPieceUnclear()
    try:
        done = await youtube_video.send_piece(Session.open(session).address, access_token, data, first, total_bytes)
    except GoogleError as e:
        if (e.unreachable and e.name not in _LIMIT_NAMES) or e.status_code == 408 or isinstance(e, SessionGone):
            raise LastPieceUnclear() from None
        raise
    if not done.video_id:
        raise LastPieceUnclear()  # it kept only a part, or is not done with it
    return PublishStepResult(ref=done.video_id)


async def _ready(access_token: Optional[str], *, video_id: str) -> PublishStepResult:
    """Only YouTube's own word that the video failed ends the wait. A read that goes wrong says nothing."""
    status = None
    if access_token:
        try:
            status = await youtube_video.read_status(access_token, video_id)
        except GoogleError as e:
            logger.warning("YouTube status of a video could not be read: %s", e.message)
    if status is None or status.upload_status not in ("processed", "failed", "rejected", "deleted"):
        return vp.processing_pending(video_id)
    if status.upload_status == "processed":
        return vp.processing_ready(video_id)
    if status.upload_status == "failed":
        raise VideoRefused(PLATFORM, NOT_PROCESSED)
    reason = _REMOVED_BECAUSE.get(status.rejection, _NO_REASON)
    raise VideoRefused(
        PLATFORM, f"YouTube received the Short and then removed it: {reason}. Check it in YouTube Studio."
    )


@register_reconcile(PLATFORM, FORMAT)
async def find_video(
    action: str, access_token: str, *, session: str, earlier: list[str], **_: Any
) -> Optional[ReconcileResult]:
    """What became of the last piece. None: a session does not say, or an earlier one has the video after all."""
    unfinished = False
    for pause in _ASK_AGAIN:
        await vp.sleep(pause)
        try:
            now = await _ask_once(session, access_token)
        except GoogleError:
            unfinished = False
            continue
        if now.video_id:
            return ReconcileResult.found(now.video_id)
        unfinished = now.received < Session.open(session).total_bytes
    # The engine reads an error of this function as None.
    if unfinished and await _ask_earlier(session, earlier, access_token):
        return ReconcileResult.not_created()
    return None


# ── The plan ─────────────────────────────────────────────────────────────────


def _bytes_before_last_piece(total_bytes: int) -> int:
    return (total_bytes - 1) // PIECE_BYTES * PIECE_BYTES


def _fingerprint(**parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def build_step_calls(
    *, access_token: str, allowance: youtube_allowance.Allowance, channel_id: str, media_item_id: str, bucket: str,
    path: str, total_bytes: int, metadata: dict[str, Any], records: list[dict],
) -> list[dict]:
    """``metadata``: the texts, the choices and the file type, as ``youtube_video.start_session`` takes them.
    ``records``: the steps done so far. They tell the last step which sessions may hold a video."""
    fp = _fingerprint(
        channel=channel_id, media=media_item_id, path=path, total_bytes=total_bytes, metadata=metadata,
    )
    file = {"access_token": access_token, "bucket": bucket, "path": path, "total_bytes": total_bytes}
    session = {"session": _START + fp}
    calls: list[dict] = [{
        "name": _START + fp,
        "kwargs": {
            "action": "start", "access_token": access_token, "allowance": allowance, "channel_id": channel_id,
            "media": [media_item_id], "total_bytes": total_bytes, **metadata,
        },
    }]
    if _bytes_before_last_piece(total_bytes):
        calls.append({
            "name": _UPLOAD + fp, "kwargs": {"action": "upload", **file}, "refs_from": session, "chunked_upload": True,
        })
    sent = {r["step"]: r["ref"] for r in records if r.get(_LAST_PIECE_SENT) and r.get("ref")}
    mine = sent.pop(_START + fp, None) is not None
    calls.append({
        "name": _FINISH + fp,
        "kwargs": {"action": "finish", "last_piece_sent": mine, "earlier": list(sent.values()), **file},
        "refs_from": session, "non_idempotent": True,
    })
    calls.append(_ready_call(fp, access_token))
    return calls


def _ready_call(fp: str, access_token: Optional[str]) -> dict:
    return {
        "name": _READY + fp, "kwargs": {"action": "ready", "access_token": access_token},
        "refs_from": {"video_id": _FINISH + fp}, "processing_wait": True,
    }


def _plan_of_posted(progress: list[dict], posted: dict, access_token: Optional[str]) -> list[dict]:
    """The plan a video on YouTube came from: every step is done but the wait. Nothing in it can send."""
    fp = str(posted["step"]).removeprefix(_FINISH)
    done = [r["step"] for r in progress if str(r.get("step", "")).endswith(fp) and r["step"] != _READY + fp]
    return [{"name": name, "kwargs": {"action": "ready", "access_token": None}} for name in done] + [
        _ready_call(fp, access_token)
    ]


# ── What the leg remembers ───────────────────────────────────────────────────


def _meta(leg: Optional[CampaignPost]) -> dict:
    return leg.meta if leg is not None and isinstance(leg.meta, dict) else {}


def _progress(meta: dict) -> list[dict]:
    return [r for r in meta.get("publish_progress") or [] if isinstance(r, dict)]


def _posted(progress: list[dict]) -> Optional[dict]:
    """The record of a video that YouTube has."""
    found = [r for r in progress if str(r.get("step", "")).startswith(_FINISH) and r.get("ref")]
    return found[-1] if found else None


def _status(leg: CampaignPost) -> str:
    return getattr(leg.status, "value", leg.status)


def _refused_videos(meta: dict) -> dict[str, dict]:
    found = meta.get(PUBLISH_REFUSED_VIDEOS_KEY)
    return found if isinstance(found, dict) else {}


def refused_before(leg: Optional[CampaignPost]) -> Optional[str]:
    """Why the video on this post cannot be sent again, else None. Another video on the post can."""
    refused = _refused_videos(_meta(leg))
    for ref in (leg.media_refs or []) if leg is not None else []:
        if isinstance(entry := refused.get(str(ref)), dict):
            return str(entry.get("reason") or NOT_PROCESSED)
    return None


def refused_video(leg: Optional[CampaignPost]) -> Optional[dict]:
    """The refusal that the page explains: of the video on the post now, or the one the last failure is about."""
    if leg is None or _status(leg) == CampaignPostStatus.published.value:
        return None
    if reason := refused_before(leg):
        return {"reason": reason, "on_post": True}
    meta = _meta(leg)
    failure = meta.get("publish_failure")
    if _status(leg) != CampaignPostStatus.failed.value or not isinstance(failure, dict):
        return None
    refusals = [e.get("reason") for e in _refused_videos(meta).values() if isinstance(e, dict)]
    failed_with = failure.get("reason")
    return {"reason": failed_with, "on_post": False} if failed_with and failed_with in refusals else None


def sent_made_for_kids(leg: Optional[CampaignPost]) -> Optional[bool]:
    """What YouTube was told about children, once the Short is out or may be. None: nothing was sent, or nobody knows."""
    meta = _meta(leg)
    may_be_out = isinstance(meta.get("publish_attempt"), dict) and not _is_claimed(meta)
    if leg is None or not (may_be_out or _status(leg) == CampaignPostStatus.published.value):
        return None
    return _answer_sent(meta)


def _sessions_behind(meta: dict) -> list[dict]:
    """The sessions the video came from, or may have come from."""
    progress, attempt = _progress(meta), meta.get("publish_attempt")
    if (posted := _posted(progress)) is not None:
        steps = {_START + str(posted["step"]).removeprefix(_FINISH)}
    elif meta.get(CONFIRMED_LIVE_KEY):
        return []  # what was known when the person confirmed it is noted, and nobody learns more
    else:
        steps = {r.get("step") for r in progress if r.get(_LAST_PIECE_SENT)}
        if isinstance(attempt, dict):
            steps.add(_START + str(attempt.get("step")).removeprefix(_FINISH))
    return [r for r in progress if r.get("step") in steps]


def _answer_sent(meta: dict) -> Optional[bool]:
    """What the sessions say, or the note once they are gone. None when they differ or one cannot be read."""
    if sessions := _sessions_behind(meta):
        answers = {_answer_of(r) for r in sessions}
        return answers.pop() if len(answers) == 1 else None
    noted = meta.get(PUBLISH_SENT_FOR_KIDS_KEY)
    return noted.get("answer") if isinstance(noted, dict) else None


def _answer_of(start: dict) -> Optional[bool]:
    try:
        return Session.open(start["ref"]).made_for_kids
    except Exception:  # sealed with a key that is gone: a page must still open
        logger.warning("an upload session of YouTube could not be read")
        return None


def answer_note(meta: dict) -> dict:
    """The answer as a ``meta`` key, for when the sessions or the attempt go. An unknown one is kept as unknown."""
    return {PUBLISH_SENT_FOR_KIDS_KEY: {"answer": _answer_sent(meta)}} if _sessions_behind(meta) else {}


def is_still_processing(leg: CampaignPost) -> bool:
    """For the note on a published Short. Not for long: after a day it says nothing any more."""
    mark = _meta(leg).get(PUBLISH_STILL_PROCESSING_KEY)
    since = _time_of(mark.get("at")) if isinstance(mark, dict) else None
    return since is not None and utcnow() - since < timedelta(days=1)


def _time_of(value: Any) -> Optional[datetime]:
    """Naive UTC, like the records."""
    try:
        stamp = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp


def _with_last_piece_sent(progress: list[dict], fp: str) -> list[dict]:
    return [{**r, _LAST_PIECE_SENT: True} if r.get("step") == _START + fp else r for r in progress]


def _usable_records(meta: dict, progress: list[dict]) -> list[dict]:
    """Without the sessions that are past their life, and those that "Post again anyway" gave up."""
    attempt = meta.get("publish_attempt")
    if isinstance(attempt, dict):  # its records are the only proof of what happened to that video
        return _with_last_piece_sent(progress, str(attempt.get("step")).removeprefix(_FINISH))
    sent_before = meta.get(PUBLISH_SENT_BEFORE_KEY)
    given_up = _time_of(sent_before.get("started_at")) if isinstance(sent_before, dict) else None
    known = set()
    for record in progress:
        at = _time_of(record.get("done_at")) or datetime.min
        if not str(record.get("step", "")).startswith(_START) or (given_up is not None and at <= given_up):
            continue
        if not _is_past_its_life(record):
            known.add(str(record["step"]).removeprefix(_START))
    return [
        r for r in progress
        if not str(r.get("step", "")).startswith(_ANY) or str(r["step"]).rpartition("_")[2] in known
    ]


def _is_past_its_life(start: dict) -> bool:
    """Never one that got its last piece: only a person can say what became of that."""
    return not start.get(_LAST_PIECE_SENT) and (_time_of(start.get("done_at")) or datetime.min) <= utcnow() - _SESSION_KEPT


def _without_plan(progress: list[dict], fp: str) -> list[dict]:
    return [r for r in progress if not str(r.get("step", "")).endswith(f"_{fp}")]


def _without_sessions(progress: list[dict]) -> list[dict]:
    """For a Short that is out: nobody needs the addresses any more."""
    return [r for r in progress if not str(r.get("step", "")).startswith((_START, _UPLOAD))]


async def forget_old_sessions(db: AsyncSession) -> None:
    """Once a day: the address of an upload session does not stay with a Short that nobody publishes again."""
    found = await db.execute(sa.select(CampaignPost.campaign_id).where(
        CampaignPost.platform == PLATFORM, sa.cast(CampaignPost.meta, sa.Text).contains(_START, autoescape=True),
    ))
    campaign_ids = list(found.scalars())
    await db.commit()
    for campaign_id in campaign_ids:
        keys = {"campaign_id": campaign_id, "platform": PLATFORM, "post_format": FORMAT.value}
        leg, progress = await _locked_progress(db, keys)
        meta, kept = _meta(leg), progress
        if leg is not None and not _is_claimed(meta):
            if _status(leg) == CampaignPostStatus.published.value:
                kept = _without_sessions(progress)
                await _note_answer(db, keys, meta)
            elif not isinstance(meta.get("publish_attempt"), dict):
                for start in [r for r in progress if str(r.get("step", "")).startswith(_START)]:
                    if _is_past_its_life(start):
                        kept = _without_plan(kept, str(start["step"]).removeprefix(_START))
        if kept != progress:
            await set_publish_progress(db, **keys, progress=kept, commit=False)
        await db.commit()


# ── What a person reads ──────────────────────────────────────────────────────

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _tomorrow(client: Any) -> str:
    """When Google's day ends, on the clock of the Client."""
    from app.services.roadmap import client_zone

    midnight = (youtube_allowance.google_now() + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0, fold=0
    )
    at = midnight.astimezone(client_zone(client))
    return (
        f"{_WEEKDAYS[at.weekday()]} {at.day} {_MONTHS[at.month - 1]} {at.year}, "
        f"{at.hour % 12 or 12}:{at.minute:02} {'AM' if at.hour < 12 else 'PM'}"
    )


def _account_limit_message(sent: int, client: Any) -> WaitFirst:
    return WaitFirst(
        f"This account has sent {sent} Shorts to YouTube today, the most PersonPress allows in one day, "
        f"so this one was not sent. Retry after {_tomorrow(client)}."
    )


def _refusal_message(e: GoogleError, client: Any) -> str:
    if e.name in _DAILY_LIMIT_NAMES:
        return WaitFirst(f"{_DAILY_LIMIT} Retry after {_tomorrow(client)}.")
    if e.name == "uploadLimitExceeded":
        return WaitFirst(_CHANNEL_LIMIT)
    if e.name in _SHORT_LIMIT_NAMES:
        return WaitFirst(NOT_REACHED)
    if e.unreachable:
        return NOT_REACHED
    if e.name == "youtubeSignupRequired":
        return NO_CHANNEL
    if e.name in _NOT_ALLOWED_NAMES:
        return NOT_ALLOWED
    if e.status_code == 401:
        return RECONNECT
    if e.name == "invalidTitle":
        return TITLE_REFUSED
    if e.name == "invalidDescription":
        return DESCRIPTION_REFUSED
    return f"YouTube refused this Short: {_PLAIN_REFUSALS.get(e.name, _NO_REASON)}. Check it, then publish again."


# ── Publishing ───────────────────────────────────────────────────────────────


async def permalink(video_id: str) -> str:
    return f"https://www.youtube.com/shorts/{video_id}"


async def _stamp_published(db: AsyncSession, leg: CampaignPost, posted: dict) -> None:
    """While YouTube may still be processing. Published counts from the moment YouTube had the video."""
    keys = {"campaign_id": leg.campaign_id, "platform": PLATFORM, "post_format": FORMAT.value}
    client_id, content, video_id = leg.client_id, leg.content or {}, posted["ref"]
    since = _time_of(posted.get("done_at")) or utcnow()
    await set_publish_meta(db, **keys, key=PUBLISH_STILL_PROCESSING_KEY, value={"at": since.isoformat()})
    await upsert_campaign_post(
        db, **keys, client_id=client_id, content=content, status=CampaignPostStatus.published.value,
        platform_post_id=video_id, permalink=await permalink(video_id), published_at=since,
    )
    await clear_publish_failure(db, **keys)
    await clear_publish_meta(db, **keys, keys=(PUBLISH_CONTINUATION_KEY, PUBLISH_CHECKPOINT_KEY, PUBLISH_TIMEOUT_KEY))
    await _forget_sessions(db, keys)


async def _forget_sessions(db: AsyncSession, keys: dict) -> None:
    leg, progress = await _locked_progress(db, keys)
    await _note_answer(db, keys, _meta(leg))
    await set_publish_progress(db, **keys, progress=_without_sessions(progress))


async def _note_answer(db: AsyncSession, keys: dict, meta: dict) -> None:
    """In the transaction that forgets the sessions."""
    for key, value in answer_note(meta).items():
        await set_publish_meta(db, **keys, key=key, value=value, commit=False)


async def settle(db: AsyncSession, campaign_id: UUID, *, unless_waiting: bool = False) -> bool:
    """Mark the Short published when YouTube has its video and nobody is left to wait for it: the channel was
    disconnected, or the run that waited is gone. True when it is published. Sends and asks nothing.

    ``unless_waiting``: not while a continuation is noted on the post, because that one still asks YouTube.
    Commits when it locked the post: the caller may lock the Campaign next, which comes first everywhere."""
    leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value)
    if leg is None or (_status(leg) != CampaignPostStatus.published.value and _posted(_progress(_meta(leg))) is None):
        return False
    leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value, for_update=True)
    if leg is None:
        return False
    if _status(leg) == CampaignPostStatus.published.value:
        await db.commit()
        return True
    meta = _meta(leg)
    posted = _posted(_progress(meta))
    waiting = unless_waiting and isinstance(meta.get(PUBLISH_CONTINUATION_KEY), dict)
    if posted is None or waiting or _is_claimed(meta) or _is_refused(meta, posted):
        await db.commit()
        return False
    await _stamp_published(db, leg, posted)
    return True


def _is_claimed(meta: dict) -> bool:
    claim = meta.get("publish_claim")
    try:
        return isinstance(claim, dict) and float(claim.get("expires_at") or 0) > vp.wall_now()
    except (TypeError, ValueError):
        return False


def _is_refused(meta: dict, posted: dict) -> bool:
    return any(e.get("video_id") == posted["ref"] for e in _refused_videos(meta).values() if isinstance(e, dict))


async def _access(db: AsyncSession, client_id: UUID, connection: Any) -> tuple[Optional[str], Optional[str]]:
    """An access token that lasts for this run, or the sentence that says why there is none."""
    from app.services import publishing

    try:
        access_token, renewed = await youtube_connection.usable_access_token(db, client_id, connection)
        if renewed is not None:
            publishing._remember_refreshed_connection(PLATFORM, renewed)
        return access_token, None
    except GoogleError as e:
        logger.warning("YouTube access of client=%s could not be renewed: %s", client_id, e.message)
        if e.name == "invalid_grant":
            await publishing._mark_reconnect_quietly(client_id, PLATFORM, RECONNECT_REFRESH_FAILED)
            return None, RECONNECT
        return None, NOT_REACHED


async def publish_short(db: AsyncSession, campaign: Any, connection: Any) -> str:
    """Post this Campaign's Short. Returns a result token, or the sentence of a failed leg."""
    from app.services import publishing

    campaign_id, client_id = campaign.id, campaign.client_id  # a rollback empties the Campaign
    keys = {"campaign_id": campaign_id, "platform": PLATFORM, "post_format": FORMAT.value}
    leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value)
    if leg is None:
        return "skipped"  # YouTube has no Post: without a Short there is nothing to send
    if _status(leg) == CampaignPostStatus.published.value:
        return "already_published"
    # Before the lock: no row waits while Google answers.
    access_token, no_access = await _access(db, client_id, connection)

    async def _fail(reason: str) -> str:
        await set_publish_failure(db, **keys, reason=reason)
        return reason

    for restarted in (False, True):
        leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value, for_update=True)
        if leg is None:
            return "skipped"
        meta = _meta(leg)
        is_out = _status(leg) == CampaignPostStatus.published.value
        if is_out or _is_claimed(meta):
            await db.commit()  # ends the lock, as in ``settle``
            return "already_published" if is_out else PUBLISH_IN_PROGRESS_RESULT
        media_refs, content = list(leg.media_refs or []), leg.content or {}
        progress = _progress(meta)
        posted = _posted(progress)
        if posted is not None and _is_refused(meta, posted):  # a run stopped between the two writes below
            progress = _without_plan(progress, str(posted["step"]).removeprefix(_FINISH))
            posted = _posted(progress)
        if posted is not None:
            calls = _plan_of_posted(progress, posted, access_token)
        else:
            if reason := refused_before(leg):
                return await _fail(reason)
            progress = _usable_records(meta, progress)
            calls, problem = await _plan(db, campaign, connection, access_token, media_refs, content, progress)
            if calls is None:
                if isinstance(meta.get("publish_attempt"), dict):
                    # Whatever is wrong now, the video of the last run may be on the channel.
                    halt = PublishOutcomeUnknownError(PLATFORM, str(meta["publish_attempt"].get("step")))
                    return await publishing._publish_halted(
                        db, campaign, platform=PLATFORM, fmt=FORMAT.value, halt=halt
                    )
                return await _fail(problem or no_access or RECONNECT)
        if progress != _progress(meta):
            await set_publish_progress(db, **keys, progress=progress, commit=False)
        # The engine commits both with its claim. A failed post could be edited while this run waits, and
        # the recovery after a restart looks at pending posts only.
        await reopen_failed_post(db, **keys)
        try:
            await publishing.run_resumable_publish(
                db, campaign_id=campaign_id, client_id=client_id, platform=PLATFORM, post_format=FORMAT,
                content=content, step_calls=calls, media_refs=media_refs, permalink_resolver=permalink,
            )
            await _forget_sessions(db, keys)
            return "success"
        except PublishHalted as halt:
            return await publishing._publish_halted(db, campaign, platform=PLATFORM, fmt=FORMAT.value, halt=halt)
        except EarlierVideoFound as found:
            # That version of the post is out. The next round only waits for it.
            logger.warning("YouTube has the video of an earlier version campaign=%s", campaign_id)
            await _record_earlier(db, keys, found)
            if restarted:
                return await _posted_or(db, campaign_id, _fail, STOPPED)
        except LastPieceUnclear:
            # YouTube says it does not have all of it. That can change, so the next run asks this session first.
            logger.warning("YouTube did not take the last piece campaign=%s", campaign_id)
            _, progress = await _locked_progress(db, keys)
            fp = str(calls[0]["name"]).removeprefix(_START)
            await set_publish_progress(db, **keys, progress=_with_last_piece_sent(progress, fp))
            return await _posted_or(db, campaign_id, _fail, STOPPED)
        except (SessionGone, UploadStopped) as e:
            # A new session, or what is missing once more. Nothing was posted, and the next round checks that again.
            logger.warning("YouTube upload starts again campaign=%s: %s", campaign_id, type(e).__name__)
            await _forget_upload(db, keys, calls, whole=isinstance(e, SessionGone))
            if restarted:
                return await _posted_or(db, campaign_id, _fail, STOPPED)
        except vp.ProcessingTimeoutError:
            leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value, for_update=True)
            await _stamp_published(db, leg, _posted(_progress(_meta(leg))))
            return "success"
        except VideoRefused as e:
            await _remember_refused(db, keys, e.message)
            return await _fail(e.message)
        except youtube_allowance.AllSent as e:
            return await _fail(_account_limit_message(e.sent, await get_client(db, client_id)))
        except GoogleError as e:
            logger.error("YouTube Short failed campaign=%s: %s", campaign_id, e.message)
            failed = await _fail(_refusal_message(e, await get_client(db, client_id)))
            if e.status_code == 401:
                await publishing._mark_reconnect_quietly(client_id, PLATFORM, RECONNECT_SIGNED_OUT)
            return failed
        except Exception as e:
            # Its place only: the text of an error can quote what was sent.
            logger.error("YouTube Short failed campaign=%s: %s", campaign_id, error_place(e))
            await db.rollback()
            return await _posted_or(db, campaign_id, _fail, STOPPED)
    raise AssertionError("every second round returns")


async def _posted_or(db: AsyncSession, campaign_id: UUID, fail, reason: str) -> str:
    """Never "nothing was posted" about a video that YouTube has, or may have."""
    if await settle(db, campaign_id):
        return "success"
    leg = await get_campaign_post(db, campaign_id, PLATFORM, FORMAT.value)
    attempt = _meta(leg).get("publish_attempt")
    if isinstance(attempt, dict):
        unknown = PublishOutcomeUnknownError(PLATFORM, str(attempt.get("step")))
        await fail(unknown.message)
        return unknown.result
    return await fail(reason)


async def _plan(
    db: AsyncSession, campaign: Any, connection: Any, access_token: Optional[str],
    media_refs: list, content: dict, progress: list[dict],
) -> tuple[Optional[list[dict]], Optional[str]]:
    """The steps for the post as it is now, or the sentence that says why it cannot be sent."""
    from app.services import publishing
    from app.services.pre_publish_validation import validate_post

    problems = list(validate_post(PLATFORM, FORMAT.value, content, media_refs))
    facts = youtube_connection.facts_of(connection)
    parsed = content_schemas.parse_content(FORMAT, content) if not problems else None
    if parsed is not None:
        problems = youtube_short.channel_clauses(parsed, facts, fire_time=True)
    if problems:
        return None, " ".join(youtube_short.in_order(problems))
    item, missing = await publishing._resolve_selected_video(
        db, campaign, media_refs, missing_reason=_VIDEO_MISSING, not_video_reason=_VIDEO_MISSING,
        not_ready_reason=_VIDEO_NOT_READY, count_reason=youtube_short.CHOOSE_VIDEO,
    )
    if item is None:
        return None, missing
    stored = item.meta if isinstance(item.meta, dict) else {}
    bucket, path, size = (stored.get(key) for key in ("storage_bucket", "storage_path", "byte_size"))
    media_type = _MEDIA_TYPES.get(str(stored.get("container") or "").lower())
    if not bucket or not path or not isinstance(size, int) or size <= 0 or media_type is None:
        logger.error("YouTube Short blocked campaign=%s: stored file details missing", campaign.id)
        return None, _VIDEO_MISSING
    if access_token is None:
        return None, None
    client = await get_client(db, campaign.client_id)
    return build_step_calls(
        access_token=access_token, allowance=youtube_allowance.Allowance(db, client.user_id),
        channel_id=youtube_connection.channel_id_of(connection) or "",
        media_item_id=str(item.id), bucket=bucket, path=path, total_bytes=size, records=progress,
        metadata={
            "title": parsed.title, "description": parsed.caption, "visibility": parsed.visibility,
            "made_for_kids": youtube_short.made_for_kids(parsed, facts), "altered_content": parsed.altered_content,
            "media_type": media_type,
        },
    ), None


async def _locked_progress(db: AsyncSession, keys: dict) -> tuple[CampaignPost, list[dict]]:
    leg = await get_campaign_post(db, keys["campaign_id"], PLATFORM, FORMAT.value, for_update=True)
    return leg, _progress(_meta(leg))


async def _record_earlier(db: AsyncSession, keys: dict, found: EarlierVideoFound) -> None:
    _, progress = await _locked_progress(db, keys)
    start = next((r for r in progress if r.get("ref") == found.sealed), None)
    if start is None:
        return
    fp = str(start["step"]).removeprefix(_START)
    media = Session.open(found.sealed).media  # the post may have another video by now
    record = {
        "step": _FINISH + fp, "ref": found.video_id, "done_at": utcnow().isoformat(), "posted": True, "media": media,
    }
    await set_publish_progress(db, **keys, progress=[*progress, record])
    await note_sent_media(db, **keys, media_refs=media)


async def _forget_upload(db: AsyncSession, keys: dict, calls: list[dict], *, whole: bool) -> None:
    """``whole``: the session too, so that the next round opens a new one."""
    _, progress = await _locked_progress(db, keys)
    names = {c["name"] for c in calls if c["name"].startswith((_UPLOAD, _START) if whole else _UPLOAD)}
    await set_publish_progress(db, **keys, progress=[r for r in progress if r.get("step") not in names])
    if whole:
        await clear_publish_meta(db, **keys, keys=(PUBLISH_CHECKPOINT_KEY,))


async def _remember_refused(db: AsyncSession, keys: dict, reason: str) -> None:
    """The video first, its records after: a stop in between leaves the video remembered."""
    leg, progress = await _locked_progress(db, keys)
    posted = _posted(progress)
    refused = {
        str(ref): {"video_id": posted["ref"], "reason": reason, "at": utcnow().isoformat()}
        for ref in posted.get("media") or leg.media_refs or []
    }
    await set_publish_meta(
        db, **keys, key=PUBLISH_REFUSED_VIDEOS_KEY, value={**_refused_videos(_meta(leg)), **refused}
    )
    _, progress = await _locked_progress(db, keys)
    fp = str(posted["step"]).removeprefix(_FINISH)
    await set_publish_progress(db, **keys, progress=_without_plan(progress, fp))
