"""Reframe crop routes (Epic 31, Story 31.7): validation, storage, stale exports, 409 and tenant isolation."""
import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.clip import CROP_PATH_MAX_KEYFRAMES, ClipCropRequest
from tests.routers.test_clips_router import C, R, _clip, _recording, _user, db, owner  # noqa: F401

FIXTURE = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "clipping" / "crop_path_cases.json"


def _body(**kw):
    base = {
        "aspect": "9:16",
        "fit": "crop",
        "mode": "auto",
        "source": {"width": 1920, "height": 1080},
        "path": [[10.0, 0.3], [12.0, 0.7]],
        "manual_x": None,
        "analysis": {"status": "faces", "detector": "mediapipe-blazeface-short-range@1.2.3"},
    }
    base.update(kw)
    return ClipCropRequest.model_validate(base)


def _patches(client, rec, clip):
    return (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
    )


def test_every_fixture_crop_is_accepted_and_stored_unchanged():
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        crop = case["crop"]
        assert ClipCropRequest.model_validate(crop).stored() == crop, case["name"]


@pytest.mark.parametrize(
    "change",
    [
        {"aspect": "4:5"},
        {"mode": "follow"},
        {"fit": "stretch"},
        {"path": [[1.0, 0.5], [1.0, 0.6]]},
        {"path": [[2.0, 0.5], [1.0, 0.6]]},
        {"path": [[1.0, 1.2]]},
        {"path": [[-1.0, 0.5]]},
        {"path": [[float("nan"), 0.5]]},
        {"path": [[1.0, float("inf")]]},
        {"path": [[90000.0, 0.5]]},
        {"mode": "manual", "manual_x": None},
        {"manual_x": 1.5},
        {"source": {"width": 0, "height": 1080}},
        {"source": {"width": 1920, "height": 99999}},
        {"fit": "pad"},
        {"fit": "none", "path": [], "mode": "manual", "manual_x": 0.5},
        {"fit": "none", "path": [], "manual_x": None},
        {"source": {"width": 1080, "height": 1920}},
        {"path": [[1.0000001, 0.5], [1.0000004, 0.6]]},
        {"analysis": {"status": "great", "detector": None}},
        {"v": 2},
        {"extra": True},
    ],
)
def test_crop_shape_is_validated(change):
    with pytest.raises(ValidationError):
        _body(**change)


def test_manual_x_is_refused_on_a_padded_fit():
    with pytest.raises(ValidationError):
        _body(aspect="16:9", fit="pad", source={"width": 1080, "height": 1920}, path=[], manual_x=0.4)


def test_fit_must_match_source_and_aspect():
    from app.schemas.clip import crop_fit

    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["fit_cases"]
    for case in cases:
        assert crop_fit(case["source"]["width"], case["source"]["height"], case["aspect"]) == case["fit"]


def test_stored_values_round_half_up():
    from app.schemas.clip import round_half_up_6

    assert round_half_up_6(0.0000005) == 0.000001  # Python round() would give 0.0
    assert _body(path=[[2.0000005, 0.3]]).stored()["path"] == [[2.000001, 0.3]]


async def test_clearing_an_empty_crop_changes_nothing(owner, db):
    from app.routers.clips import delete_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="accepted")
    clip.export_state = "exported"
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        res = await delete_clip_crop(client.id, rec.id, clip.id, _user(user_id), db)
    assert res.crop is None and res.export_stale is False
    db.commit.assert_not_awaited()


def test_path_length_is_capped():
    path = [[i * 0.1, 0.5] for i in range(CROP_PATH_MAX_KEYFRAMES)]
    assert len(_body(path=path).path) == CROP_PATH_MAX_KEYFRAMES
    with pytest.raises(ValidationError):
        _body(path=path + [[CROP_PATH_MAX_KEYFRAMES * 0.1, 0.5]])


async def test_save_stores_the_crop_and_marks_an_export_stale(owner, db):
    from app.routers.clips import set_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="accepted")
    clip.export_state = "exported"
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        res = await set_clip_crop(client.id, rec.id, clip.id, _body(mode="manual", manual_x=0.25), _user(user_id), db)
    assert res.crop["mode"] == "manual" and res.crop["manual_x"] == 0.25
    assert res.crop["path"] == [[10.0, 0.3], [12.0, 0.7]] and res.export_stale is True
    db.commit.assert_awaited()


async def test_unchanged_save_does_not_commit_or_stale(owner, db):
    from app.routers.clips import set_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="accepted")
    clip.export_state = "exported"
    clip.crop = _body().stored()
    before = clip.updated_at
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        res = await set_clip_crop(client.id, rec.id, clip.id, _body(), _user(user_id), db)
    assert res.export_stale is False and clip.updated_at == before
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited()


async def test_save_without_export_leaves_stale_false(owner, db):
    from app.routers.clips import set_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="suggested")
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        res = await set_clip_crop(client.id, rec.id, clip.id, _body(), _user(user_id), db)
    assert res.crop["aspect"] == "9:16" and res.export_stale is False


async def test_clear_removes_the_crop(owner, db):
    from app.routers.clips import delete_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="accepted")
    clip.crop = _body().stored()
    clip.video_media_item_id = uuid.uuid4()
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        res = await delete_clip_crop(client.id, rec.id, clip.id, _user(user_id), db)
    assert res.crop is None and res.export_stale is True
    db.commit.assert_awaited()


async def test_discarded_clip_is_409(owner, db):
    from app.routers.clips import delete_clip_crop, set_clip_crop

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, 80, status="discarded")
    p1, p2, p3 = _patches(client, rec, clip)
    with p1, p2, p3:
        for call in (
            set_clip_crop(client.id, rec.id, clip.id, _body(), _user(user_id), db),
            delete_clip_crop(client.id, rec.id, clip.id, _user(user_id), db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"
    assert clip.crop is None
    db.commit.assert_not_awaited()


async def test_foreign_tenants_get_404(owner, db):
    from app.routers.clips import delete_clip_crop, set_clip_crop

    user_id, client = owner
    stranger = _user(uuid.uuid4())
    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in (
            set_clip_crop(client.id, uuid.uuid4(), uuid.uuid4(), _body(), stranger, db),
            delete_clip_crop(client.id, uuid.uuid4(), uuid.uuid4(), stranger, db),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(side_effect=[None, rec])),
        patch(f"{C}.get_clip", AsyncMock(return_value=None)) as get_clip,
    ):
        with pytest.raises(HTTPException) as exc:
            await set_clip_crop(client.id, rec.id, uuid.uuid4(), _body(), _user(user_id), db)
        assert exc.value.detail["error"]["code"] == "RECORDING_NOT_FOUND"
        with pytest.raises(HTTPException) as exc:
            await delete_clip_crop(client.id, rec.id, uuid.uuid4(), _user(user_id), db)
        assert exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"
    assert get_clip.await_args.args[1] == client.id and get_clip.await_args.kwargs["for_update"] is True
    db.commit.assert_not_awaited()


async def test_crop_routes_are_registered():
    from app.main import app

    methods = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set())}
    path = "/api/v1/clients/{client_id}/recordings/{recording_id}/clips/{clip_id}/crop"
    assert {(path, "PUT"), (path, "DELETE")} <= methods
