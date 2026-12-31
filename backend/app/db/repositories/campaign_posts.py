import uuid
from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat, PublishedPost, utcnow


#: The attempt the customer chose to post again over ("Post again anyway"), kept until the post goes out.
PUBLISH_SENT_BEFORE_KEY = "publish_sent_before"
#: On a post, and per platform in ``result`` of its publish job: a person saw the post on the platform.
CONFIRMED_LIVE_KEY = "confirmed_live"


def _storable(value):
    """A copy of ``value`` whose strings Postgres accepts inside jsonb.

    jsonb refuses U+0000 and unpaired surrogates. Text from a platform or an
    exception can contain either, and losing the publish record because of it
    is worse than losing the character: NUL is dropped and an unpaired
    surrogate becomes U+FFFD. Dict keys are cleaned too.
    """
    if isinstance(value, str):
        cleaned = value.replace("\x00", "")
        return cleaned.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    if isinstance(value, dict):
        return {_storable(key): _storable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_storable(item) for item in value]
    return value


def _as_jsonb(value: dict | list):
    """``value`` as a JSONB expression, for comparisons and ``jsonb_set``.

    Takes the Python dict or list itself, never ``json.dumps(value)``: the JSONB
    type serializes its bound value, so a pre-serialized string is encoded twice
    and Postgres stores a JSON string instead of an object or array.
    """
    if not isinstance(value, (dict, list)):
        raise TypeError(f"expected a dict or list, got {type(value).__name__}")
    return sa.cast(_storable(value), JSONB)


async def upsert_campaign_post(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    platform: str,
    post_format: str,
    content: dict,
    status: str,
    platform_post_id: Optional[str] = None,
    permalink: Optional[str] = None,
    published_at: Optional[datetime] = None,
    commit: bool = True,
) -> None:
    """Insert or update a campaign_posts row for (campaign_id, platform, post_format).

    Mirrors ``upsert_published_post`` semantics: the conflict target is the
    ``(campaign_id, platform, post_format)`` unique key and on conflict we
    update the result fields (content/status/platform_post_id/permalink/
    published_at) while keeping the existing ``id``/``created_at``.

    When ``commit`` is True (the default, preserving every existing caller) the
    statement is executed and committed, rolling back on error. When ``commit``
    is False the statement is executed but NOT committed and NOT rolled back:
    the caller owns the transaction boundary so the PublishedPost insert and
    this upsert can commit together in one atomic transaction (Story 27.2).
    """
    stmt = (
        pg_insert(CampaignPost)
        .values(
            id=uuid.uuid4(),
            campaign_id=campaign_id,
            client_id=client_id,
            platform=platform,
            post_format=post_format,
            content=content,
            status=status,
            platform_post_id=platform_post_id,
            permalink=permalink,
            published_at=published_at,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        .on_conflict_do_update(
            index_elements=["campaign_id", "platform", "post_format"],
            set_={
                "content": content,
                "status": status,
                "platform_post_id": platform_post_id,
                "permalink": permalink,
                "published_at": published_at,
                "updated_at": utcnow(),
            },
        )
    )
    if not commit:
        await session.execute(stmt)
        return
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def update_campaign_post_content_if_empty(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    content: dict,
    status: str,
    commit: bool = True,
) -> int:
    """Write drafted ``content`` to a campaign_posts leg only if it still exists
    and is still empty (Story 27.7 format-switch race guard).

    Returns the number of rows updated: 0 when the leg was superseded before the
    write (its ``post_format`` changed, the row was deleted, or another draft
    already filled its ``content``). Unlike ``upsert_campaign_post`` this NEVER
    inserts, so a draft that raced a format switch can never create a second row
    for ``(campaign_id, platform)`` and break the one-active-row invariant that
    ``set_post_format`` maintains.

    Emptiness is evaluated in SQL over the JSONB column, so the guard reflects the
    latest committed state rather than a possibly-stale ORM instance held by the
    worker's session. ``commit`` follows the same convention as the upsert.
    """
    stmt = (
        sa.update(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
            sa.or_(
                CampaignPost.content.is_(None),
                CampaignPost.content == _as_jsonb({}),
            ),
        )
        .values(content=content, status=status, updated_at=utcnow())
    )
    if not commit:
        result = await session.execute(stmt)
        return result.rowcount
    try:
        result = await session.execute(stmt)
        await session.commit()
        return result.rowcount
    except Exception:
        await session.rollback()
        raise


async def leg_awaits_draft(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
) -> bool:
    """True when the leg exists with this format and its content is still empty.

    Reads the column, not the session's object, so the answer is the stored state.
    """
    result = await session.execute(
        sa.select(CampaignPost.content).where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
        )
    )
    row = result.first()
    return row is not None and not row[0]


async def get_campaign_post(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    for_update: bool = False,
) -> Optional[CampaignPost]:
    """Return the campaign_posts row for (campaign_id, platform, post_format), or None.

    When ``for_update`` is True the row is locked with ``SELECT ... FOR UPDATE``
    so a concurrent publish run for the same leg blocks until this transaction
    ends, instead of both reading the same ``publish_progress`` and double
    posting (the resumable engine's concurrency guard). A brand-new leg has no
    row to lock; the ``(campaign_id, platform, post_format)`` unique key is what
    serializes two concurrent first-time inserts there (one wins, one conflicts).
    """
    stmt = sa.select(CampaignPost).where(
        CampaignPost.campaign_id == campaign_id,
        CampaignPost.platform == platform,
        CampaignPost.post_format == post_format,
    )
    if for_update:
        # populate_existing: a row already in this session's identity map (the
        # dispatcher's snapshot) is otherwise returned with its OLD attributes,
        # so the re-check after taking the lock would read stale status,
        # media_refs, and meta. Overwrite them from the locked read.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


# Meta keys of one format's publish plan, dropped when the format really
# changes (Epic 29 retro FN-2). ``publish_failure`` stays: it is the leg's
# last plain result, not plan state.
FORMAT_PLAN_META_KEYS = (
    "publish_continuation", "publish_checkpoint", "publish_claim", "publish_attempt", "publish_timeout",
    "publish_sent_before",
)
#: The media the last attempt really sent (Story 36-9): their ids, or ``SENT_MEDIA_UNKNOWN``. The selection
#: can change afterwards; which video was posted cannot. Not plan state: it outlives the run.
SENT_MEDIA_KEY = "sent_media"
SENT_MEDIA_UNKNOWN = {"unknown": True}
# Step-name fragments of a recorded post (legacy records carry no "posted"
# flag): such a record may describe a live post, so it is kept.
_POSTED_STEP_FRAGMENTS = ("publish", "post")


def _record_is_post(record) -> bool:
    if not isinstance(record, dict):
        return False
    if record.get("posted"):
        return True
    step = str(record.get("step", ""))
    return any(fragment in step for fragment in _POSTED_STEP_FRAGMENTS)


def drop_format_publish_state(meta) -> dict:
    """A copy of ``meta`` without the old format's plan state (Epic 29 retro FN-2).

    Drops the continuation, checkpoint, claim, attempt marker and timeout, and
    every recorded step that did not create a post (containers, uploads,
    status waits). Recorded posts are kept so the engine and publishers can
    still see that something went live. A new dict is assigned (``meta`` has
    no mutation tracking).
    """
    meta = dict(meta) if isinstance(meta, dict) else {}
    for key in FORMAT_PLAN_META_KEYS:
        meta.pop(key, None)
    progress = meta.get("publish_progress")
    if isinstance(progress, list):
        kept = [record for record in progress if _record_is_post(record)]
        if kept:
            meta["publish_progress"] = kept
        else:
            meta.pop("publish_progress", None)
    if "publish_progress" not in meta:
        meta.pop(SENT_MEDIA_KEY, None)  # nothing was posted with it
    return meta


async def set_post_format(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    client_id: uuid.UUID,
    platform: str,
    post_format: str,
    commit: bool = True,
) -> CampaignPost:
    """Set the active Post Format for ``(campaign_id, platform)`` in place (Story 27.6).

    Enforces exactly one ``campaign_posts`` row per ``(campaign_id, platform)``:

    - No row exists -> insert a single pending row with ``content={}``.
    - One row exists -> update its ``post_format``; when the format actually
      changes, reset ``content={}`` (generation is 27.7, validation is 27.8).
      ``media_refs`` is always preserved.
    - Several rows exist (a historical stray) -> keep one, delete the extras,
      then apply the update to the survivor.

    A ``published`` row is never downgraded: if the current active row is
    published, it is returned unchanged (the PATCH route rejects with 409 before
    reaching here; this is a structural backstop so the published format and its
    already-published content can never be orphaned).

    When ``commit`` is True (the default) the change is committed, rolling back
    on error. When ``commit`` is False the caller owns the transaction boundary.
    Returns the surviving/updated ``CampaignPost``.
    """
    result = await session.execute(
        sa.select(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
        )
        .order_by(CampaignPost.created_at.asc())
    )
    rows = list(result.scalars().all())

    try:
        if not rows:
            row = CampaignPost(
                campaign_id=campaign_id,
                client_id=client_id,
                platform=platform,
                post_format=post_format,
                content={},
            )
            session.add(row)
        else:
            # Never downgrade a published leg: its format shaped already-published
            # content, so it stays frozen. If any row for this (campaign, platform)
            # is published, keep it as the survivor and delete only the
            # non-published strays -- a published row is never deleted, regardless
            # of row order.
            published = [r for r in rows if r.status == CampaignPostStatus.published]
            if published:
                row = published[0]
                for extra in rows:
                    if extra is not row and extra.status != CampaignPostStatus.published:
                        await session.delete(extra)
                if commit:
                    await session.commit()
                    await session.refresh(row)
                return row

            # No published leg: collapse any historical strays onto the first row.
            row = rows[0]
            for extra in rows[1:]:
                await session.delete(extra)

            current_format = (
                row.post_format.value
                if hasattr(row.post_format, "value")
                else row.post_format
            )
            if current_format != post_format:
                row.post_format = post_format
                row.content = {}
                # Epic 29 retro FN-2: the durable publish state belongs to the
                # old format's plan; a continuation left here would publish the
                # NEW format with no click. The route refuses while a publish
                # is in flight, so this only clears leftovers.
                row.meta = drop_format_publish_state(row.meta)
            row.updated_at = utcnow()
            session.add(row)

        if commit:
            await session.commit()
            await session.refresh(row)
        return row
    except Exception:
        if commit:
            await session.rollback()
        raise


async def set_publish_progress(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    progress: list,
    commit: bool = True,
) -> None:
    """Atomically write ``meta.publish_progress`` for one campaign_posts leg.

    The only writer of ``publish_progress``. Sets exactly the
    ``{publish_progress}`` path inside ``meta`` via ``jsonb_set`` over
    ``coalesce(meta, '{}'::jsonb)`` so every other ``meta`` key survives
    (``CampaignPost.meta`` has no MutableDict tracking, so the whole column is
    never re-assigned). ``updated_at`` is bumped to ``utcnow()``.

    ``progress`` is the full ordered list of ``{step, ref, done_at}`` records;
    it is bound as JSONB directly (see ``_as_jsonb``), so it is encoded once and
    stored as a JSON array, not a JSON string.

    When ``commit`` is True (the default) the statement is executed and
    committed, rolling back on error. When ``commit`` is False the statement is
    executed but NOT committed and NOT rolled back: the caller owns the
    transaction boundary. Mirrors ``upsert_campaign_post``.
    """
    stmt = (
        sa.update(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
        )
        .values(
            meta=sa.func.jsonb_set(
                sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")),
                text("'{publish_progress}'"),
                _as_jsonb(progress),
            ),
            updated_at=utcnow(),
        )
    )
    if not commit:
        await session.execute(stmt)
        return
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def set_publish_failure(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    reason: str,
    commit: bool = True,
) -> None:
    """Mark one campaign_posts leg ``failed`` and record the failure reason (Story 27.9).

    Sets ``status='failed'`` and writes exactly the ``{publish_failure}`` path
    inside ``meta`` via ``jsonb_set`` over ``coalesce(meta, '{}'::jsonb)`` so every
    other ``meta`` key survives (notably ``publish_progress``). The value is
    ``{"reason": <plain string>, "failed_at": <ISO-8601 UTC>}``; ``reason`` must
    carry no token or credential. ``updated_at`` is bumped in the same statement.

    Mirrors ``set_publish_progress``: ``commit=True`` executes and commits
    (rolling back on error); ``commit=False`` leaves the transaction boundary to
    the caller.
    """
    failure = {"reason": reason, "failed_at": utcnow().isoformat()}
    stmt = (
        sa.update(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
        )
        .values(
            status=CampaignPostStatus.failed.value,
            meta=sa.func.jsonb_set(
                sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")),
                text("'{publish_failure}'"),
                _as_jsonb(failure),
            ),
            updated_at=utcnow(),
        )
    )
    if not commit:
        await session.execute(stmt)
        return
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def reopen_failed_post(
    session: AsyncSession, *, campaign_id: uuid.UUID, platform: str, post_format: str
) -> None:
    """A new run of a failed post begins: it is pending again. The caller commits (Story 32-5)."""
    await session.execute(
        sa.update(CampaignPost)
        .where(
            *_leg_filter(campaign_id, platform, post_format), CampaignPost.status == CampaignPostStatus.failed.value
        )
        .values(status=CampaignPostStatus.pending.value, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )


async def clear_publish_failure(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    commit: bool = True,
) -> None:
    """Remove a stale ``meta.publish_failure`` from one campaign_posts leg.

    Called after a leg that previously failed is re-published successfully, so a
    ``published`` leg never carries a misleading failure record. Deletes exactly
    ``publish_failure`` and ``publish_sent_before`` via the jsonb ``-`` operator over
    ``coalesce(meta, '{}'::jsonb)``; every other ``meta`` key (notably
    ``publish_progress``) survives. ``commit`` follows the same convention as
    ``set_publish_progress``.
    """
    stmt = (
        sa.update(CampaignPost)
        .where(
            CampaignPost.campaign_id == campaign_id,
            CampaignPost.platform == platform,
            CampaignPost.post_format == post_format,
        )
        .values(
            meta=sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")).op("-")(
                "publish_failure"
            ).op("-")(PUBLISH_SENT_BEFORE_KEY),
            updated_at=utcnow(),
        )
    )
    if not commit:
        await session.execute(stmt)
        return
    try:
        await session.execute(stmt)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


def _leg_filter(campaign_id: uuid.UUID, platform: str, post_format: Optional[str]):
    clauses = [CampaignPost.campaign_id == campaign_id, CampaignPost.platform == platform]
    if post_format is not None:
        clauses.append(CampaignPost.post_format == post_format)
    return clauses


async def _execute_and_commit(session: AsyncSession, stmt):
    try:
        result = await session.execute(stmt)
        await session.commit()
        return result
    except Exception:
        await session.rollback()
        raise


async def acquire_publish_claim(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    token: str,
    ttl_seconds: int,
) -> bool:
    """Take (or renew) the run-level publish claim on one leg; True when held.

    The claim is a lease in ``meta.publish_claim`` = ``{token, expires_at,
    claimed_at}`` (``expires_at`` in Unix seconds). One conditional UPDATE sets
    it only when no claim exists, the existing claim has expired, or it is
    already ours (renewal), so two runs can never both hold it: Postgres
    serializes the two UPDATEs on the row and the loser re-evaluates the
    predicate against the winner's committed claim and matches zero rows.
    A crashed holder blocks nobody past ``expires_at``. Committed at once so
    the claim survives every later transaction of the run.

    A lease column in ``meta`` (rather than a session advisory lock) because
    the engine commits after every step and the async session hands its
    connection back to the pool between transactions; with the Supabase
    pooler a session-level lock would be released, or leak to another
    request, as soon as that happens.
    """
    now = utcnow()
    # utcnow() is naive UTC; pin the zone so the epoch never depends on the host's.
    now_epoch = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).timestamp()
    claim = {
        "token": token,
        "expires_at": now_epoch + ttl_seconds,
        "claimed_at": now.isoformat(),
    }
    free_or_ours = text(
        "(coalesce(campaign_posts.meta, '{}'::jsonb) -> 'publish_claim' IS NULL"
        " OR (campaign_posts.meta #>> '{publish_claim,expires_at}')::float8 < :claim_now"
        " OR campaign_posts.meta #>> '{publish_claim,token}' = :claim_token)"
    ).bindparams(claim_now=now_epoch, claim_token=token)
    stmt = (
        sa.update(CampaignPost)
        .where(*_leg_filter(campaign_id, platform, post_format), free_or_ours)
        .values(
            meta=sa.func.jsonb_set(
                sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")),
                text("'{publish_claim}'"),
                _as_jsonb(claim),
            ),
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    result = await _execute_and_commit(session, stmt)
    return bool(result.rowcount)


def not_being_published(now_epoch: float) -> list:
    """Conditions for an UPDATE that must not touch a post that is live, on its way, or maybe live.

    The SQL form of ``video_publish.leg_publish_in_flight(include_attempt=True)``
    plus "not published", decided by the database on the row as it is then.
    Only ``->`` and ``->>``, which Postgres and SQLite read the same way: a
    missing key (or no meta at all) is NULL, a stored null is not.
    """
    return [
        CampaignPost.status != CampaignPostStatus.published.value,
        # A continuation counts only on a pending post, as in the Python rule.
        sa.or_(
            CampaignPost.status != CampaignPostStatus.pending.value,
            text("(campaign_posts.meta -> 'publish_continuation') IS NULL"),
        ),
        text("(campaign_posts.meta -> 'publish_attempt') IS NULL"),
        text(
            "coalesce(CAST(campaign_posts.meta -> 'publish_claim' ->> 'expires_at' AS FLOAT), 0) <= :in_flight_now"
        ).bindparams(sa.bindparam("in_flight_now", now_epoch, type_=sa.Float)),
    ]


async def release_publish_claim(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    token: str,
) -> None:
    """Drop the run-level claim, only when this run still holds it."""
    stmt = (
        sa.update(CampaignPost)
        .where(
            *_leg_filter(campaign_id, platform, post_format),
            text("campaign_posts.meta #>> '{publish_claim,token}' = :release_token").bindparams(
                release_token=token
            ),
        )
        .values(
            meta=sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")).op("-")("publish_claim"),
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    await _execute_and_commit(session, stmt)


async def set_publish_attempt(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    step: str,
    media_refs: Optional[list] = None,
) -> None:
    """Durably record that a non-idempotent step is about to call the platform.

    ``meta.publish_attempt = {step, started_at}``, committed BEFORE the call,
    so a lost answer or a crash leaves evidence that the post may be live.
    ``media_refs`` are the media it sends, kept as ``SENT_MEDIA_KEY`` (Story
    36-9); without them an earlier note goes, as this post sends something else.
    """
    attempt = {"step": step, "started_at": utcnow().isoformat()}
    before = sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")).op("-")(SENT_MEDIA_KEY)
    if media_refs:
        before = sa.func.jsonb_set(
            before, text(f"'{{{SENT_MEDIA_KEY}}}'"), _as_jsonb([str(ref) for ref in media_refs])
        )
    stmt = (
        sa.update(CampaignPost)
        .where(*_leg_filter(campaign_id, platform, post_format))
        .values(
            meta=sa.func.jsonb_set(before, text("'{publish_attempt}'"), _as_jsonb(attempt)),
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    await _execute_and_commit(session, stmt)


async def note_sent_media(
    session: AsyncSession, *, campaign_id: uuid.UUID, platform: str, post_format: str, media_refs: Optional[list]
) -> None:
    """The media of a post that an earlier run sent, or unknown (Story 36-9).

    Replaces the note of the last attempt: that one can be about another post, which was refused.
    """
    meta = sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb"))
    sent = [str(ref) for ref in media_refs] if media_refs else SENT_MEDIA_UNKNOWN
    stmt = (
        sa.update(CampaignPost)
        .where(*_leg_filter(campaign_id, platform, post_format))
        .values(meta=sa.func.jsonb_set(meta, text(f"'{{{SENT_MEDIA_KEY}}}'"), _as_jsonb(sent)))
        .execution_options(synchronize_session=False)
    )
    await _execute_and_commit(session, stmt)


async def clear_publish_attempt(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: Optional[str] = None,
    nothing_sent: bool = False,
) -> int:
    """Remove ``meta.publish_attempt`` from one leg, or every leg of the platform.

    Called by the engine once a step's outcome is known, and by the retry
    route when the user confirms "post again anyway". The confirmation (no
    ``post_format``) keeps the attempt as ``meta.publish_sent_before`` until the
    post goes out: a post that may be live already must not go out a third time,
    and a refusal as a duplicate then means that it is. ``nothing_sent``: the
    platform refused, and no earlier post is recorded, so the note of what was
    sent goes too (Story 36-9). Returns rows updated.
    """
    without = sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")).op("-")("publish_attempt")
    if nothing_sent:
        without = without.op("-")(SENT_MEDIA_KEY)
    if post_format is None:
        without = sa.func.jsonb_set(
            without, text(f"'{{{PUBLISH_SENT_BEFORE_KEY}}}'"), text("campaign_posts.meta -> 'publish_attempt'")
        )
    stmt = (
        sa.update(CampaignPost)
        .where(
            *_leg_filter(campaign_id, platform, post_format),
            text("coalesce(campaign_posts.meta, '{}'::jsonb) -> 'publish_attempt' IS NOT NULL"),
        )
        .values(meta=without, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    result = await _execute_and_commit(session, stmt)
    return result.rowcount if isinstance(result.rowcount, int) else 0


# A plain Post (feed) needs no row: without one the platform simply has a Post.
# While it is sent it gets one, to hold the claim and the attempt like every
# other format; ``close_feed_publish`` takes that row away again.


async def open_feed_publish(
    session: AsyncSession, *, campaign_id: uuid.UUID, client_id: uuid.UUID, platform: str
) -> None:
    """Make sure the platform has a feed row to record the publish on. An existing row stays as it is."""
    now = utcnow()
    await _execute_and_commit(
        session,
        pg_insert(CampaignPost)
        .values(
            id=uuid.uuid4(),
            campaign_id=campaign_id,
            client_id=client_id,
            platform=platform,
            post_format=PostFormat.feed.value,
            content={},
            meta={},
            media_refs=[],
            status=CampaignPostStatus.pending.value,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["campaign_id", "platform", "post_format"]),
    )


def _drop_empty_feed_row(campaign_id: uuid.UUID, platform: str, meta):
    """Delete the feed row when it holds nothing. ``meta`` is what counts as its record."""
    return (
        sa.delete(CampaignPost)
        .where(
            *_leg_filter(campaign_id, platform, PostFormat.feed.value),
            CampaignPost.status != CampaignPostStatus.published.value,
            CampaignPost.platform_post_id.is_(None),
            CampaignPost.content == _as_jsonb({}),
            CampaignPost.media_refs == _as_jsonb([]),
            meta == _as_jsonb({}),
        )
        .execution_options(synchronize_session=False)
    )


async def abandon_feed_publish(session: AsyncSession, *, campaign_id: uuid.UUID, platform: str) -> None:
    """The publish stopped before it had the claim: only a row that records nothing goes away."""
    await _execute_and_commit(
        session, _drop_empty_feed_row(campaign_id, platform, sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")))
    )


async def close_feed_publish(session: AsyncSession, *, campaign_id: uuid.UUID, platform: str) -> None:
    """The result of a plain Post is known: drop what was recorded while it was sent.

    A row that holds nothing else goes away, so the Post looks as it did before.
    A published row, or one with content or files, only loses the record.
    """
    feed = _leg_filter(campaign_id, platform, PostFormat.feed.value)
    cleared = sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb"))
    for key in ("publish_attempt", "publish_claim", "publish_failure", PUBLISH_SENT_BEFORE_KEY):
        cleared = cleared.op("-")(key)
    failed = CampaignPost.status == CampaignPostStatus.failed.value
    try:
        await session.execute(_drop_empty_feed_row(campaign_id, platform, cleared))
        await session.execute(
            sa.update(CampaignPost)
            .where(*feed, failed)
            .values(status=CampaignPostStatus.pending.value)
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            sa.update(CampaignPost)
            .where(*feed)
            .values(meta=cleared, updated_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise


# Engine-owned meta keys of the durable video publish (Story 29.3). Only the
# engine (and the continuation worker's recovery) writes them.
PUBLISH_CONTINUATION_KEY = "publish_continuation"
PUBLISH_CHECKPOINT_KEY = "publish_checkpoint"
PUBLISH_TIMEOUT_KEY = "publish_timeout"
#: Videos a platform took and then refused (Story 32-5), by media id. They outlive the run: sending one again
#: would put it there twice.
PUBLISH_REFUSED_VIDEOS_KEY = "publish_refused_videos"
#: The post is out while the platform was still processing its video (Story 32-5).
PUBLISH_STILL_PROCESSING_KEY = "publish_still_processing"
#: What YouTube was told about children with a Short that is out (Story 32-6). The sessions that say it go.
PUBLISH_SENT_FOR_KIDS_KEY = "publish_sent_for_kids"
_ENGINE_META_KEYS = frozenset({
    PUBLISH_CONTINUATION_KEY, PUBLISH_CHECKPOINT_KEY, PUBLISH_TIMEOUT_KEY, PUBLISH_REFUSED_VIDEOS_KEY,
    PUBLISH_STILL_PROCESSING_KEY, PUBLISH_SENT_FOR_KIDS_KEY,
})


async def set_publish_meta(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    key: str,
    value: dict,
    commit: bool = True,
) -> None:
    """Set one engine-owned ``meta`` key on a leg (jsonb_set, committed at once unless ``commit`` is False).

    Restricted to ``_ENGINE_META_KEYS``; every other meta key survives. Values must carry no
    token, credential, signed URL or upload URL.
    """
    if key not in _ENGINE_META_KEYS:
        raise ValueError(f"not an engine meta key: {key}")
    stmt = (
        sa.update(CampaignPost)
        .where(*_leg_filter(campaign_id, platform, post_format))
        .values(
            meta=sa.func.jsonb_set(
                sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb")),
                # The path is a bound text[] parameter, never interpolated SQL.
                sa.func.string_to_array(sa.bindparam("meta_key", key, type_=sa.Text), ","),
                _as_jsonb(value),
            ),
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    if not commit:
        await session.execute(stmt)
        return
    await _execute_and_commit(session, stmt)


async def clear_publish_meta(
    session: AsyncSession,
    *,
    campaign_id: uuid.UUID,
    platform: str,
    post_format: str,
    keys: tuple[str, ...],
) -> None:
    """Remove engine-owned ``meta`` keys from a leg (no-op for absent keys)."""
    if not keys or any(key not in _ENGINE_META_KEYS for key in keys):
        raise ValueError("clear_publish_meta takes engine meta keys only")
    expr = sa.func.coalesce(CampaignPost.meta, text("'{}'::jsonb"))
    for key in keys:
        expr = expr.op("-")(key)
    stmt = (
        sa.update(CampaignPost)
        .where(*_leg_filter(campaign_id, platform, post_format))
        .values(meta=expr, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    await _execute_and_commit(session, stmt)


async def list_legs_with_continuation(
    session: AsyncSession, *, overdue_before: float, limit: int = 50
) -> list[CampaignPost]:
    """Pending legs whose ``meta.publish_continuation.next_run_at`` is before ``overdue_before``.

    The recovery sweep's input, most overdue first, so a busy table can never
    starve the oldest continuations behind ``limit`` rows that are not due.
    """
    next_run = text("(campaign_posts.meta #>> '{publish_continuation,next_run_at}')::float8")
    stmt = (
        sa.select(CampaignPost)
        .where(
            CampaignPost.status == CampaignPostStatus.pending.value,
            text("coalesce(campaign_posts.meta, '{}'::jsonb) -> 'publish_continuation' IS NOT NULL"),
            text(
                "coalesce((campaign_posts.meta #>> '{publish_continuation,next_run_at}')::float8, 0)"
                " < :overdue_before"
            ).bindparams(overdue_before=overdue_before),
        )
        .order_by(next_run)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_stranded_publish_legs(
    session: AsyncSession, *, idle_before, now_epoch: float, limit: int = 50
) -> list[CampaignPost]:
    """Pending legs a durable publish started and nobody will finish (Epic 29 retro FN-1).

    No ``publish_continuation``, but a recorded step or an upload checkpoint,
    no unexpired claim, and untouched since ``idle_before`` (naive UTC). The
    recovery sweep then checks the campaign's publish job before failing one.
    """
    stmt = (
        sa.select(CampaignPost)
        .where(
            CampaignPost.status == CampaignPostStatus.pending.value,
            CampaignPost.updated_at < idle_before,
            text("coalesce(campaign_posts.meta, '{}'::jsonb) -> 'publish_continuation' IS NULL"),
            text(
                "(jsonb_array_length(coalesce(campaign_posts.meta -> 'publish_progress', '[]'::jsonb)) > 0"
                " OR coalesce(campaign_posts.meta, '{}'::jsonb) -> 'publish_checkpoint' IS NOT NULL)"
            ),
            text(
                "coalesce((campaign_posts.meta #>> '{publish_claim,expires_at}')::float8, 0) < :stranded_now"
            ).bindparams(stranded_now=now_epoch),
        )
        .order_by(CampaignPost.updated_at)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_campaign_posts_for_campaign(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    for_update: bool = False,
) -> list[CampaignPost]:
    """Return all campaign_posts rows for a campaign.

    ``for_update`` locks the rows (``SELECT ... FOR UPDATE``) for a caller that
    rewrites ``media_refs`` in the same transaction, and overwrites what this
    session read before the lock (status, ``media_refs``, publish state).
    """
    stmt = sa.select(CampaignPost).where(CampaignPost.campaign_id == campaign_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# Ordered media selection (Story 28.2)
#
# ``media_refs`` is a list of media_item id strings (AD-2) and is the
# authoritative order of a post's images. Per-slide captions live in
# ``content.slides``, index-aligned with ``media_refs``. Only the selection
# write (``set_media_selection``) and the pool delete
# (``strip_media_ref_from_posts``) ever write ``media_refs``; approve,
# schedule, publish capture, and format switch never do (the upsert's
# on-conflict set deliberately excludes it).
# ---------------------------------------------------------------------------


class MediaInPublishedPostError(Exception):
    """A pool item cannot be removed because a published post references it."""


def _status_value(status) -> str:
    return status.value if hasattr(status, "value") else status


def pick_active_campaign_post(rows: list[CampaignPost]) -> Optional[CampaignPost]:
    """Return the one active leg among a platform's rows.

    ``set_post_format`` keeps exactly one row per (campaign, platform); if a
    historical stray survives, a published row wins (it is never downgraded),
    otherwise the oldest row, mirroring ``set_post_format``'s survivor rule.
    """
    if not rows:
        return None
    published = [r for r in rows if _status_value(r.status) == CampaignPostStatus.published.value]
    if published:
        return published[0]
    return sorted(rows, key=lambda r: r.created_at or utcnow())[0]


def set_media_selection(
    post: CampaignPost,
    *,
    media_refs: list[str],
    content: dict,
) -> CampaignPost:
    """Write the ordered ``media_refs`` and its aligned ``content`` onto a leg.

    ``content`` must already be registry-validated and its ``slides`` aligned
    with ``media_refs``. New list/dict objects are assigned so the JSONB columns
    are always flagged dirty. Does not commit; the caller owns the transaction
    (and should hold ``lock_campaign_media``).
    """
    post.media_refs = list(media_refs)
    post.content = dict(content)
    post.updated_at = utcnow()
    return post


def strip_media_ref(
    media_refs: list | None,
    content: dict | None,
    media_item_id: str,
) -> Optional[tuple[list, dict]]:
    """Remove ``media_item_id`` from a leg's refs and its aligned slide.

    Pure function. Returns ``(new_refs, new_content)`` when the id was present,
    or None when the leg does not reference it. The order of the remaining refs
    is kept; ``content.slides`` loses the entry at each removed index when it
    is a list (only media formats carry slides).

    A video's cover image (Story 36-8a) counts too: removing that image clears
    the cover, and so does removing the video it belongs to.
    """
    from app.services.video_cover import cover_ref, without_cover

    refs = list(media_refs or [])
    indexes = [i for i, ref in enumerate(refs) if str(ref) == media_item_id]
    if not indexes and cover_ref(content) != media_item_id:
        return None
    new_refs = [ref for i, ref in enumerate(refs) if i not in indexes]
    new_content = without_cover(content)
    slides = new_content.get("slides")
    if isinstance(slides, list):
        new_content["slides"] = [s for i, s in enumerate(slides) if i not in indexes]
    return new_refs, new_content


def format_uses_media(post_format) -> bool:
    """True when a leg of this format publishes its ``media_refs`` (FN-11).

    Media selection formats (carousel, multi_image, story) and the Document
    (its rendered PDF is a pool item).
    """
    from app.services.post_formats import is_media_selection_format

    value = post_format.value if hasattr(post_format, "value") else post_format
    return value == PostFormat.document.value or is_media_selection_format(value)


async def strip_media_ref_from_posts(
    session: AsyncSession,
    campaign_id: uuid.UUID,
    media_item_id: uuid.UUID,
) -> list[CampaignPost]:
    """Remove a pool item's id (and its slide) from every unpublished leg.

    Raises ``MediaInPublishedPostError`` before changing anything when a
    published leg references the item. Locks the campaign's legs FOR UPDATE.
    Returns the legs that changed. Does not commit.
    """
    item_id = str(media_item_id)
    posts = await list_campaign_posts_for_campaign(session, campaign_id, for_update=True)
    planned: list[tuple[CampaignPost, list, dict]] = []
    for post in posts:
        stripped = strip_media_ref(post.media_refs, post.content, item_id)
        if stripped is None:
            continue
        if _status_value(post.status) == CampaignPostStatus.published.value:
            if format_uses_media(post.post_format):
                raise MediaInPublishedPostError(item_id)
            # FN-11: a published leg whose format holds no media (a Poll that
            # kept stale refs from an earlier format) never used this image;
            # leave the published leg untouched and let the image go.
            continue
        planned.append((post, stripped[0], stripped[1]))
    for post, new_refs, new_content in planned:
        post.media_refs = new_refs
        post.content = new_content
        post.updated_at = utcnow()
        session.add(post)
    return [post for post, _, _ in planned]


# ---------------------------------------------------------------------------
# Dual-write drift metric (Story 27.2)
#
# Drift is evaluated over ``(campaign_id, platform)`` between the PUBLISHED
# campaign_posts legs and the PublishedPost table (which records successes
# only). A pair is in drift when:
#   - a published campaign_posts row exists with no matching PublishedPost row,
#   - a PublishedPost row exists with no matching published campaign_posts row,
#   - or both exist but their ``platform_post_id`` differs.
# Non-``published`` campaign_posts legs (pending/failed, which by the
# transitional semantics never get a PublishedPost row) are agreement, never
# drift -- the ``status='published'`` filter is what makes a legitimately
# non-published leg count as agreement. Computed server-side with a FULL OUTER
# JOIN on the two key columns, never a per-row Python loop.
#
# The comparison is scoped to ``post_format='feed'``: feed is the ONLY format
# the dual-write mirrors into PublishedPost (which is per-platform and has no
# post_format). Non-feed published legs -- X poll/thread from Stories 27.9/27.10
# -- are written to campaign_posts only and have no PublishedPost counterpart by
# design, so including them would report false ``missing_published_post`` drift
# and break the Epic 30 gate. Scoping to feed keeps the metric measuring exactly
# the dual-written set.
# ---------------------------------------------------------------------------


def _drift_join():
    """Build the FULL OUTER JOIN selectable of published campaign_posts vs PublishedPost.

    Returns ``(cp, pp, join)`` where ``cp`` is the filtered (published feed-only)
    campaign_posts alias and ``pp`` the PublishedPost alias, joined on
    ``(campaign_id, platform)``. Drift is: either side's ``campaign_id`` is NULL
    (an unmatched row) or the two ``platform_post_id`` values differ.
    """
    cp = (
        sa.select(
            CampaignPost.campaign_id.label("campaign_id"),
            CampaignPost.platform.label("platform"),
            CampaignPost.platform_post_id.label("platform_post_id"),
        )
        .where(
            CampaignPost.status == "published",
            CampaignPost.post_format == "feed",
            # Nobody knows the id of a post that a person confirmed, so there was nothing to write twice.
            sa.or_(
                CampaignPost.platform_post_id.is_not(None),
                text(f"(campaign_posts.meta -> '{CONFIRMED_LIVE_KEY}') IS NULL"),
            ),
        )
        .subquery()
    )
    pp = (
        sa.select(
            PublishedPost.campaign_id.label("campaign_id"),
            PublishedPost.platform.label("platform"),
            PublishedPost.platform_post_id.label("platform_post_id"),
        )
        .subquery()
    )
    join = sa.outerjoin(
        cp,
        pp,
        sa.and_(
            cp.c.campaign_id == pp.c.campaign_id,
            cp.c.platform == pp.c.platform,
        ),
        full=True,
    )
    return cp, pp, join


def _drift_predicate(cp, pp):
    """A row of the FULL OUTER JOIN is in drift when either side is unmatched
    (NULL key) or both sides exist but their platform_post_id differs."""
    return sa.or_(
        cp.c.campaign_id.is_(None),
        pp.c.campaign_id.is_(None),
        cp.c.platform_post_id.is_distinct_from(pp.c.platform_post_id),
    )


async def count_publish_drift(session: AsyncSession) -> int:
    """Return the integer count of ``(campaign_id, platform)`` pairs in drift.

    Reads zero in steady state (dual-write ran with no injected fault).
    """
    cp, pp, join = _drift_join()
    stmt = (
        sa.select(sa.func.count())
        .select_from(join)
        .where(_drift_predicate(cp, pp))
    )
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


async def list_publish_drift(session: AsyncSession) -> list[dict]:
    """Return the diverging ``(campaign_id, platform, reason)`` rows.

    ``reason`` is one of:
      - ``missing_published_post``  -> published campaign_posts row, no PublishedPost
      - ``missing_campaign_post``   -> PublishedPost row, no published campaign_posts
      - ``platform_post_id_mismatch`` -> both exist but ids differ
    """
    cp, pp, join = _drift_join()
    reason = sa.case(
        (pp.c.campaign_id.is_(None), sa.literal("missing_published_post")),
        (cp.c.campaign_id.is_(None), sa.literal("missing_campaign_post")),
        else_=sa.literal("platform_post_id_mismatch"),
    )
    stmt = (
        sa.select(
            sa.func.coalesce(cp.c.campaign_id, pp.c.campaign_id).label("campaign_id"),
            sa.func.coalesce(cp.c.platform, pp.c.platform).label("platform"),
            reason.label("reason"),
        )
        .select_from(join)
        .where(_drift_predicate(cp, pp))
    )
    result = await session.execute(stmt)
    return [
        {"campaign_id": row.campaign_id, "platform": row.platform, "reason": row.reason}
        for row in result.all()
    ]
