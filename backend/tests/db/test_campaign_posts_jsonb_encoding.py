"""Every JSONB value campaign_posts.py sends is encoded exactly once.

A value serialized before it reaches a JSONB-typed bind is serialized again by
SQLAlchemy, and Postgres then stores a JSON string instead of an object or
array. These tests run the bind processors of the asyncpg dialect on each
statement, so they catch that without a database. The behaviour on a real
database is covered by ``test_campaign_posts_postgres.py``.
"""
import ast
import copy
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB, asyncpg

from app.db.repositories import campaign_posts as repo

LEG = {"campaign_id": uuid.UUID(int=1), "platform": "x", "post_format": "thread"}
DIALECT = asyncpg.dialect()
STEPS = [{"step": "tweet_1", "ref": "111", "done_at": "2026-12-01T00:00:00"}]
CONTENT = {"posts": [{"text": "one"}]}
APP_DIR = Path(repo.__file__).resolve().parents[2]


async def _statement(fn, **kwargs):
    """The statement ``fn`` executes."""
    session = AsyncMock()
    result = MagicMock(rowcount=1)
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    await fn(session, **kwargs)
    return session.execute.await_args.args[0]


async def _jsonb_binds(fn, **kwargs) -> list:
    """The JSONB parameters ``fn`` sends for one leg, as Postgres parses them."""
    compiled = (await _statement(fn, **LEG, **kwargs)).compile(dialect=DIALECT)
    sent = []
    for name, value in compiled.params.items():
        bind_type = compiled.binds[name].type
        if isinstance(bind_type, JSONB):
            encode = bind_type.dialect_impl(DIALECT).bind_processor(DIALECT)
            sent.append(json.loads(encode(value)))
    return sent


async def _sql(fn, **kwargs):
    """``(sql on one line, params)`` of the statement ``fn`` executes."""
    compiled = (await _statement(fn, **kwargs)).compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split()), compiled.params


# ---------------------------------------------------------------------------
# Encoded once
# ---------------------------------------------------------------------------


async def test_draft_guard_compares_with_an_empty_object():
    sent = await _jsonb_binds(repo.update_campaign_post_content_if_empty, content=CONTENT, status="pending")
    assert len(sent) == 2
    assert {} in sent and CONTENT in sent


@pytest.mark.parametrize("progress", [STEPS, []], ids=["steps", "empty"])
async def test_progress_is_sent_as_an_array(progress):
    assert await _jsonb_binds(repo.set_publish_progress, progress=progress) == [progress]


async def test_failure_is_sent_as_an_object():
    (failure,) = await _jsonb_binds(repo.set_publish_failure, reason="Rejected.")
    assert isinstance(failure, dict)
    assert failure["reason"] == "Rejected." and failure["failed_at"]


async def test_claim_is_sent_as_an_object():
    (claim,) = await _jsonb_binds(repo.acquire_publish_claim, token="t1", ttl_seconds=60)
    assert isinstance(claim, dict)
    assert claim["token"] == "t1" and isinstance(claim["expires_at"], float)


async def test_attempt_is_sent_as_an_object():
    (attempt,) = await _jsonb_binds(repo.set_publish_attempt, step="tweet_1")
    assert isinstance(attempt, dict)
    assert attempt["step"] == "tweet_1"


@pytest.mark.parametrize("key", sorted(repo._ENGINE_META_KEYS))
async def test_engine_meta_is_sent_as_an_object(key):
    value = {"next_run_at": 123.5, "step": "wait"}
    assert await _jsonb_binds(repo.set_publish_meta, key=key, value=value) == [value]


# ---------------------------------------------------------------------------
# The shared helper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [json.dumps({}), "", b"{}", None, 1, True, ({},)])
def test_helper_takes_only_a_dict_or_list(value):
    with pytest.raises(TypeError):
        repo._as_jsonb(value)


@pytest.mark.parametrize("raw, stored", [
    ("plain é \U0001f600", "plain é \U0001f600"),
    ("a\x00b", "ab"),
    ("\x00", ""),
    ("\ud800", "�"),
    ("a\ud800b\udfffc", "a�b�c"),
    ("\udfff\ud800", "��"),
    ("😀", "\U0001f600"),  # a pair in two halves is one valid character
])
def test_helper_cleans_text_postgres_refuses(raw, stored):
    value = {f"k{raw}": [raw, {"deep": (raw, [raw])}], "n": 1, "f": 1.5, "t": True, "none": None}
    before = copy.deepcopy(value)
    assert repo._as_jsonb(value).clause.value == {
        f"k{stored}": [stored, {"deep": [stored, [stored]]}], "n": 1, "f": 1.5, "t": True, "none": None,
    }
    assert repo._as_jsonb([raw]).clause.value == [stored]
    assert value == before


async def test_writers_clean_the_text_they_record():
    (failure,) = await _jsonb_binds(repo.set_publish_failure, reason="no\x00pe\ud800")
    assert failure["reason"] == "nope�"
    (progress,) = await _jsonb_binds(repo.set_publish_progress, progress=[{"ref": "1\x00"}])
    assert progress == [{"ref": "1"}]


# ---------------------------------------------------------------------------
# What each statement matches and where it writes
# ---------------------------------------------------------------------------


async def test_draft_is_written_only_to_an_empty_leg_of_the_same_format():
    sql, params = await _sql(
        repo.update_campaign_post_content_if_empty, **LEG, content=CONTENT, status="pending"
    )
    match = re.fullmatch(
        r".* WHERE campaign_posts\.campaign_id = %\((\w+)\)s(?:::UUID)?"
        r" AND campaign_posts\.platform = %\((\w+)\)s"
        r" AND campaign_posts\.post_format = %\((\w+)\)s"
        r" AND \(campaign_posts\.content IS NULL"
        r" OR campaign_posts\.content = CAST\(%\((\w+)\)s(?:::JSONB)? AS JSONB\)\)",
        sql,
    )
    assert match, sql
    assert [params[name] for name in match.groups()] == [LEG["campaign_id"], "x", "thread", {}]


def _path(sql: str) -> str:
    """The literal ``jsonb_set`` path of a writer."""
    (path,) = re.findall(r"jsonb_set\(coalesce\(campaign_posts\.meta, '\{\}'::jsonb\), '\{(\w+)\}', CAST\(", sql)
    return path


async def test_progress_is_written_where_the_sweep_reads_it():
    sql, _ = await _sql(repo.set_publish_progress, **LEG, progress=STEPS)
    assert _path(sql) == "publish_progress"
    sweep, _ = await _sql(repo.list_stranded_publish_legs, idle_before=datetime(2026, 1, 1), now_epoch=1.0)
    assert "jsonb_array_length(coalesce(campaign_posts.meta -> 'publish_progress'," in sweep


async def test_failure_is_written_where_it_is_cleared():
    sql, _ = await _sql(repo.set_publish_failure, **LEG, reason="Rejected.")
    assert _path(sql) == "publish_failure"
    _, params = await _sql(repo.clear_publish_failure, **LEG)
    assert "publish_failure" in params.values()


async def test_claim_is_written_where_every_predicate_reads_it():
    sql, _ = await _sql(repo.acquire_publish_claim, **LEG, token="t1", ttl_seconds=60)
    assert _path(sql) == "publish_claim"
    assert "-> 'publish_claim' IS NULL" in sql
    assert "#>> '{publish_claim,expires_at}'" in sql and "#>> '{publish_claim,token}'" in sql
    release, params = await _sql(repo.release_publish_claim, **LEG, token="t1")
    assert "#>> '{publish_claim,token}'" in release and "publish_claim" in params.values()
    sweep, _ = await _sql(repo.list_stranded_publish_legs, idle_before=datetime(2026, 1, 1), now_epoch=1.0)
    assert "#>> '{publish_claim,expires_at}'" in sweep


async def test_attempt_is_written_where_it_is_cleared():
    # An attempt without media takes the note of an earlier one off first (Story 36-9).
    sql, params = await _sql(repo.set_publish_attempt, **LEG, step="tweet_1")
    base = r"coalesce\(campaign_posts\.meta, '\{\}'::jsonb\) - %\((\w+)\)s(?:::\w+)?"
    match = re.search(rf"jsonb_set\(\(?{base}\)?, '\{{publish_attempt\}}', CAST\(", sql)
    assert match and params[match[1]] == repo.SENT_MEDIA_KEY, sql
    # With media it writes what it sends in the same statement.
    sql, _ = await _sql(repo.set_publish_attempt, **LEG, step="tweet_1", media_refs=["m1"])
    assert re.search(rf"jsonb_set\(\(?{base}\)?, '\{{sent_media\}}', CAST\(.*'\{{publish_attempt\}}', CAST\(", sql), sql
    clear, params = await _sql(repo.clear_publish_attempt, **LEG)
    assert "-> 'publish_attempt' IS NOT NULL" in clear and "publish_attempt" in params.values()


@pytest.mark.parametrize("key", ["publish_continuation", "publish_checkpoint", "publish_timeout"])
async def test_engine_meta_is_written_where_it_is_cleared(key):
    sql, params = await _sql(repo.set_publish_meta, **LEG, key=key, value={"a": 1})
    assert re.search(r"'\{\}'::jsonb\), string_to_array\(%\(meta_key\)s, %\(\w+\)s\), CAST\(", sql), sql
    assert params["meta_key"] == key
    _, params = await _sql(repo.clear_publish_meta, **LEG, keys=(key,))
    assert key in params.values()


async def test_sweeps_read_the_engine_keys():
    due, _ = await _sql(repo.list_legs_with_continuation, overdue_before=1.0)
    assert "-> 'publish_continuation' IS NOT NULL" in due
    assert "#>> '{publish_continuation,next_run_at}'" in due
    stranded, _ = await _sql(repo.list_stranded_publish_legs, idle_before=datetime(2026, 1, 1), now_epoch=1.0)
    assert "-> 'publish_continuation' IS NULL" in stranded
    assert "-> 'publish_checkpoint' IS NOT NULL" in stranded


# ---------------------------------------------------------------------------
# Source check
# ---------------------------------------------------------------------------


def _called_name(node: ast.Call) -> str:
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def _double_encoding_lines(source: str) -> list[int]:
    """Lines of every cast to JSONB that contains a ``json.dumps`` call."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or _called_name(node) not in ("cast", "type_coerce"):
            continue
        inside = list(ast.walk(node))
        names = {getattr(n, "attr", getattr(n, "id", "")) for n in inside}
        dumps = any(isinstance(n, ast.Call) and _called_name(n) == "dumps" for n in inside)
        if "JSONB" in names and dumps:
            lines.append(node.lineno)
    return lines


@pytest.mark.parametrize("source, found", [
    ("sa.cast(json.dumps(x), JSONB)", [1]),
    ("cast(\n    json.dumps(x),\n    postgresql.JSONB(),\n)", [1]),
    ("literal(dumps(x)).cast(JSONB)", [1]),
    ("sa.cast(x, JSONB)", []),
    ("sa.cast(json.dumps(x), Text)", []),
])
def test_source_check_recognises_the_pattern(source, found):
    assert _double_encoding_lines(source) == found


def test_no_jsonb_cast_in_the_app_wraps_json_dumps():
    files = sorted(APP_DIR.rglob("*.py"))
    assert APP_DIR.name == "app" and Path(repo.__file__).resolve() in files
    found = [
        f"{path.relative_to(APP_DIR)}:{line}"
        for path in files
        for line in _double_encoding_lines(path.read_text(encoding="utf-8-sig"))
    ]
    assert found == []
