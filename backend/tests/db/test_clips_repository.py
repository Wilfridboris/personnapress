"""Story 31.4: clip repository queries keep the tenant in every statement,
order by score (nulls last), and a suggestion run replaces only untouched
suggestions.
"""
import uuid
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql

from app.db.repositories import clips as repo
from app.db.repositories.models import Clip


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _session():
    s = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.first.return_value = None
    result.all.return_value = []
    result.scalar.return_value = 0
    s.execute = AsyncMock(return_value=result)
    s.add = MagicMock()
    return s


async def test_list_is_tenant_scoped_and_ordered_by_score():
    s = _session()
    cid, rid = uuid.uuid4(), uuid.uuid4()
    await repo.list_clips(s, cid, rid, statuses=["suggested"])
    sql = _sql(s.execute.await_args.args[0])
    assert str(cid) in sql and str(rid) in sql
    assert "ORDER BY clips.score DESC NULLS LAST, clips.start_seconds ASC" in sql
    assert "clips.status IN ('suggested')" in sql


async def test_get_clip_requires_recording_and_client():
    s = _session()
    cid, rid, clip_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await repo.get_clip(s, cid, rid, clip_id)
    sql = _sql(s.execute.await_args.args[0])
    assert all(str(x) in sql for x in (cid, rid, clip_id))


async def test_replace_deletes_only_untouched_suggestions_and_adds_new():
    s = _session()
    cid, rid, uid, jid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    clips = await repo.replace_suggested_clips(
        s, client_id=cid, recording_id=rid, user_id=uid, job_id=jid,
        candidates=[{"start": 1.0, "end": 31.0, "title": "T", "hook": None, "score": 70, "reason": "R."}],
    )
    sql = _sql(s.execute.await_args.args[0])
    assert sql.startswith("DELETE FROM clips")
    assert "clips.status = 'suggested'" in sql and "clips.origin = 'suggested'" in sql and str(cid) in sql
    assert "clips.export_state IS NULL OR clips.export_state = 'failed'" in sql and "pending_delete_path" in sql
    assert len(clips) == 1 and isinstance(clips[0], Clip)
    c = clips[0]
    assert (c.status, c.origin, c.score, c.suggestion_job_id, c.client_id) == ("suggested", "suggested", 70, jid, cid)
    s.add.assert_called_once_with(c)


async def test_kept_ranges_exclude_replaceable_suggestions():
    s = _session()
    await repo.kept_clip_ranges(s, uuid.uuid4(), uuid.uuid4())
    sql = _sql(s.execute.await_args.args[0])
    assert "NOT (clips.status = 'suggested' AND clips.origin = 'suggested'" in sql
    # 31.9: a suggestion with an export file or a pending object delete is kept.
    assert "clips.export_state IS NULL OR clips.export_state = 'failed'" in sql
    assert "clips.export ? 'pending_delete_path'" in sql and "clips.video_media_item_id IS NULL" in sql
