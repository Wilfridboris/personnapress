"""Caption routes (Epic 31, Story 31.8): validation, cleaning, word range, stale exports, 409 and tenant isolation."""
import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.clip import (
    CAPTION_MAX_CORRECTION_CHARS,
    CAPTION_MAX_CORRECTIONS,
    CAPTION_STYLE_IDS,
    ClipCaptionsRequest,
    clean_caption_text,
)
from tests.routers.test_clip_review_routes import (  # noqa: F401
    C,
    R,
    _clip,
    _recording,
    _transcript,
    _user,
    db,
    owner,
)

FIXTURE = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "clipping" / "caption_layout_cases.json"


def _body(**kw):
    base = {
        "enabled": True,
        "style": "bold_outline",
        "position": "bottom",
        "size": "medium",
        "uppercase": False,
        "corrections": {},
    }
    base.update(kw)
    return ClipCaptionsRequest.model_validate(base)


def _patches(client, rec, clip, transcript="default"):
    return (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_transcript() if transcript == "default" else transcript)),
    )


def test_stored_shape_is_versioned_and_keys_are_sorted_strings():
    body = _body(corrections={"12": "Hello,", 4: "", "7": "  two\twords "})
    assert body.stored() == {
        "v": 1,
        "enabled": True,
        "style": "bold_outline",
        "position": "bottom",
        "size": "medium",
        "uppercase": False,
        "corrections": {"4": "", "7": "two words", "12": "Hello,"},
    }


def test_fixture_captions_are_accepted_and_styles_match():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert tuple(data["style_ids"]) == CAPTION_STYLE_IDS
    for case in data["cases"]:
        captions = case["captions"]
        assert ClipCaptionsRequest.model_validate(captions).stored() == captions, case["name"]


@pytest.mark.parametrize(
    "change",
    [
        {"style": "comic"},
        {"position": "left"},
        {"size": "huge"},
        {"v": 2},
        {"extra": True},
        {"enabled": "maybe"},
        {"corrections": {"-1": "x"}},
        {"corrections": {"abc": "x"}},
        {"corrections": {"1": 5}},
        {"corrections": {"1": "x" * (CAPTION_MAX_CORRECTION_CHARS + 1)}},
        {"corrections": {"99999999": "x"}},
        {"corrections": {"01": "x"}},
        {"corrections": {"٣": "x"}},
        {"corrections": {str(i): "x" for i in range(CAPTION_MAX_CORRECTIONS + 1)}},
    ],
)
def test_captions_shape_is_validated(change):
    with pytest.raises(ValidationError):
        _body(**change)


def test_correction_cap_is_inclusive():
    body = _body(corrections={str(i): "x" for i in range(CAPTION_MAX_CORRECTIONS)})
    assert len(body.corrections) == CAPTION_MAX_CORRECTIONS


def test_cleaning_drops_controls_and_bidi_overrides_but_keeps_text():
    assert clean_caption_text("a\x00b\x1fc\x7f\x85d") == "abcd"
    assert clean_caption_text("‮evil‬ ⁦x⁩") == "evil x"
    assert clean_caption_text(" Café\n  ok﻿ ") == "Café ok"
    assert clean_caption_text("こんにちは") == "こんにちは"
    assert clean_caption_text("\U0001F44D‍") == "\U0001F44D‍"
    assert _body(corrections={"3": "\x00\x01"}).corrections == {3: ""}


async def test_save_stores_captions_and_marks_an_export_stale(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted")  # 1 s to 31 s: words 2 to 62
    clip.export_state = "exported"
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        res = await set_clip_captions(
            client.id, rec.id, clip.id, _body(corrections={"2": "Hi", "61": ""}), _user(user_id), db
        )
    assert res.captions["corrections"] == {"2": "Hi", "61": ""} and res.captions["v"] == 1
    assert res.export_stale is True
    db.commit.assert_awaited()


async def test_corrections_outside_the_clip_are_refused(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted")
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        for index in ("1", "62"):
            with pytest.raises(HTTPException) as exc:
                await set_clip_captions(client.id, rec.id, clip.id, _body(corrections={index: "x"}), _user(user_id), db)
            assert exc.value.status_code == 422
            assert exc.value.detail["error"]["code"] == "CAPTION_WORD_OUT_OF_RANGE"
    assert clip.captions is None
    db.commit.assert_not_awaited()


async def test_corrections_without_a_transcript_are_409(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted")
    p1, p2, p3, p4 = _patches(client, rec, clip, transcript=None)
    with p1, p2, p3, p4:
        with pytest.raises(HTTPException) as exc:
            await set_clip_captions(client.id, rec.id, clip.id, _body(corrections={"5": "x"}), _user(user_id), db)
        assert exc.value.status_code == 409
        # Settings alone do not need the transcript.
        res = await set_clip_captions(client.id, rec.id, clip.id, _body(), _user(user_id), db)
    assert res.captions["enabled"] is True


async def test_unchanged_save_does_not_commit_or_stale(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", export_state="exported", captions=_body().stored())
    before = clip.updated_at
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        res = await set_clip_captions(client.id, rec.id, clip.id, _body(), _user(user_id), db)
    assert res.export_stale is False and clip.updated_at == before
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited()


async def test_clear_removes_captions(owner, db):
    from app.routers.clips import delete_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", captions=_body().stored(), video_media_item_id=uuid.uuid4())
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        res = await delete_clip_captions(client.id, rec.id, clip.id, _user(user_id), db)
    assert res.captions is None and res.export_stale is True
    db.commit.assert_awaited()


async def test_discarded_clip_is_409(owner, db):
    from app.routers.clips import delete_clip_captions, set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="discarded")
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        for call in (
            set_clip_captions(client.id, rec.id, clip.id, _body(), _user(user_id), db),
            delete_clip_captions(client.id, rec.id, clip.id, _user(user_id), db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"
    assert clip.captions is None
    db.commit.assert_not_awaited()


async def test_foreign_tenants_get_404(owner, db):
    from app.routers.clips import delete_clip_captions, set_clip_captions

    user_id, client = owner
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            set_clip_captions(client.id, uuid.uuid4(), uuid.uuid4(), _body(), stranger, db),
            delete_clip_captions(client.id, uuid.uuid4(), uuid.uuid4(), stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_transcript())),
        patch(f"{C}.get_clip", AsyncMock(return_value=None)) as get_clip,
    ):
        with pytest.raises(HTTPException) as exc:
            await set_clip_captions(client.id, rec.id, uuid.uuid4(), _body(), _user(user_id), db)
        assert exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"
    assert get_clip.await_args.args[1] == client.id and get_clip.await_args.kwargs["for_update"] is True
    db.commit.assert_not_awaited()


async def test_caption_routes_are_registered():
    from app.main import app

    methods = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set())}
    path = "/api/v1/clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/captions"
    assert {(path, "PUT"), (path, "DELETE")} <= methods


async def test_settings_changed_while_off_keep_the_export_fresh(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", export_state="exported", captions=_body(enabled=False).stored())
    p1, p2, p3, p4 = _patches(client, rec, clip)
    with p1, p2, p3, p4:
        res = await set_clip_captions(client.id, rec.id, clip.id, _body(enabled=False, style="boxed"), _user(user_id), db)
        assert res.captions["style"] == "boxed" and res.export_stale is False
        res = await set_clip_captions(client.id, rec.id, clip.id, _body(enabled=True, style="boxed"), _user(user_id), db)
    assert res.export_stale is True


async def test_unknown_clip_is_404_before_the_transcript_check(owner, db):
    from app.routers.clips import set_clip_captions

    user_id, client = owner
    rec = _recording(client.id, user_id)
    p1, p2, p3, p4 = _patches(client, rec, None, transcript=None)
    with p1, p2, p3, p4:
        with pytest.raises(HTTPException) as exc:
            await set_clip_captions(client.id, rec.id, uuid.uuid4(), _body(corrections={"5": "x"}), _user(user_id), db)
    assert exc.value.status_code == 404
