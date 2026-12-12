"""Story 31.5 routes: accept, discard, restore, trim, title and hook, manual clips.

Direct route calls with a mocked session (the 31.4 and 31.6 pattern): status
transitions, word snapping and bounds, pause cleanup recompute on trim,
export staleness, the clip cap, tenant isolation and the row-lock shape.
"""
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.db.repositories.models import Clip, SourceRecording
from app.schemas.clip import ClipRangeRequest, ClipTextRequest, ManualClipRequest
from app.services.clipping import clip_review
from app.services.clipping.clip_review import ClipReviewError
from app.services.transcription.store import StoredTranscript

R = "app.routers.recordings"
C = "app.routers.clips"


def _client(user_id):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id
    return c


def _user(user_id):
    return {"user_id": str(user_id)}


def _recording(client_id, user_id):
    now = datetime(2026, 11, 30, 12, 0, 0)
    return SourceRecording(
        id=uuid.uuid4(), client_id=client_id, user_id=user_id, file_name="talk.mp4", byte_size=1000,
        duration_seconds=600.0, width=1920, height=1080, container="mp4", has_audio=True,
        fingerprint="v1:1000:" + "ab" * 32, status="transcribed", created_at=now, updated_at=now,
    )


def _clip(rec, status="suggested", origin="suggested", start=1.0, end=31.0, **kw):
    now = datetime(2026, 11, 30, 12, 0, 0)
    clip = Clip(
        id=uuid.uuid4(), recording_id=rec.id, client_id=rec.client_id, user_id=rec.user_id, status=status,
        origin=origin, start_seconds=start, end_seconds=end, title="A moment", hook="Listen",
        score=None if origin == "manual" else 80, reason="It stands alone.", export_stale=False,
        created_at=now, updated_at=now,
    )
    for k, v in kw.items():
        setattr(clip, k, v)
    return clip


def _transcript():
    """Words every 0.5 s (0.4 s long) from 0 to 120 s, text w0, w1, ..."""
    n = 240
    starts = [round(0.5 * k, 6) for k in range(n)]
    ends = [round(0.5 * k + 0.4, 6) for k in range(n)]
    return StoredTranscript(
        starts=starts, ends=ends, raw=[f"w{k}" for k in range(n)], text=[f"w{k}" for k in range(n)], segments=[]
    )


@pytest.fixture
def owner():
    user_id = uuid.uuid4()
    return user_id, _client(user_id)


@pytest.fixture
def db():
    session = AsyncMock()
    session.add = MagicMock()
    return session


def _patches(client, rec, clip=None, transcript="default", count=0):
    return (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)),
        patch(f"{C}.get_clip", AsyncMock(return_value=clip)),
        patch(f"{C}.load_transcript", AsyncMock(return_value=_transcript() if transcript == "default" else transcript)),
        patch(f"{C}.count_clips", AsyncMock(return_value=count)),
    )


async def _call(patches, coro_factory):
    with patches[0], patches[1], patches[2] as get_clip, patches[3], patches[4]:
        result = await coro_factory()
    return result, get_clip


# ── Status transitions ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "route,start,origin,expected,changed,stamped",
    [
        ("accept", "suggested", "suggested", "accepted", True, True),
        ("accept", "accepted", "suggested", "accepted", False, False),
        # Discarding an untouched suggestion keeps updated_at == created_at (the Undo marker).
        ("discard", "suggested", "suggested", "discarded", True, False),
        ("discard", "accepted", "manual", "discarded", True, True),
        ("discard", "accepted", "suggested", "discarded", True, True),
        ("discard", "discarded", "suggested", "discarded", False, False),
        ("restore", "discarded", "suggested", "accepted", True, True),
        ("restore", "discarded", "manual", "accepted", True, True),
        ("restore", "accepted", "suggested", "accepted", False, False),
    ],
)
async def test_status_transitions(owner, db, route, start, origin, expected, changed, stamped):
    from app.routers import clips as routes

    fn = {"accept": routes.accept_recording_clip, "discard": routes.discard_recording_clip,
          "restore": routes.restore_recording_clip}[route]
    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status=start, origin=origin)
    before = clip.updated_at
    res, get_clip = await _call(_patches(client, rec, clip), lambda: fn(client.id, rec.id, clip.id, _user(user_id), db))
    assert res.status == expected
    assert get_clip.await_args.args[1] == client.id and get_clip.await_args.kwargs["for_update"] is True
    if changed:
        db.commit.assert_awaited()
    else:
        db.commit.assert_not_awaited()
        db.rollback.assert_awaited()  # releases the row lock
    assert (clip.updated_at != before) is stamped


@pytest.mark.parametrize(
    "to,start,origin,expected,changed",
    [
        ("suggested", "discarded", "suggested", "suggested", True),  # Undo from To review, untouched
        ("accepted", "discarded", "suggested", "accepted", True),  # Undo from Kept, or Restore
        ("suggested", "discarded", "manual", "accepted", True),  # a manual clip is never suggested
        ("suggested", "accepted", "suggested", "accepted", False),  # never demotes a kept clip
        ("suggested", "suggested", "suggested", "suggested", False),
        ("accepted", "suggested", "suggested", "suggested", False),
    ],
)
async def test_restore_to(owner, db, to, start, origin, expected, changed):
    from app.routers.clips import restore_recording_clip
    from app.schemas.clip import ClipRestoreRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status=start, origin=origin)
    res, get_clip = await _call(
        _patches(client, rec, clip),
        lambda: restore_recording_clip(client.id, rec.id, clip.id, _user(user_id), db, ClipRestoreRequest(to=to)),
    )
    assert res.status == expected and clip.status == expected
    assert get_clip.await_args.args[1] == client.id and get_clip.await_args.kwargs["for_update"] is True
    if changed:
        db.commit.assert_awaited()
    else:
        db.commit.assert_not_awaited()
        db.rollback.assert_awaited()


def _edit_trim(clip):
    assert clip_review.set_range(clip, 2.0, 30.0)


def _edit_title(clip):
    assert clip_review.set_text(clip, title="My own title")


def _edit_hook(clip):
    assert clip_review.set_text(clip, hook="My hook", hook_set=True)


def _edit_hook_cleared(clip):
    assert clip_review.set_text(clip, hook=None, hook_set=True)


def _edit_cleanup(clip):
    from app.services.clipping import pause_cleanup

    assert pause_cleanup._store(clip, [[1.0, 10.0], [12.0, 31.0]], 0.5)


def _edit_cleanup_then_off(clip):
    from app.services.clipping import pause_cleanup

    assert pause_cleanup._store(clip, [[1.0, 10.0], [12.0, 31.0]], 0.5)
    assert pause_cleanup._store(clip, None, None)


def _edit_crop(clip):
    from app.services.clipping.reframe import store_crop

    assert store_crop(clip, {"aspect": "9:16", "mode": "manual", "manual_x": 0.4})


def _edit_crop_then_cleared(clip):
    from app.services.clipping.reframe import store_crop

    assert store_crop(clip, {"aspect": "9:16", "mode": "manual", "manual_x": 0.4})
    assert store_crop(clip, None)


def _edit_captions(clip):
    from app.services.clipping.captions import store_captions

    assert store_captions(clip, {"enabled": True, "style": "bold", "corrections": {}})


def _edit_export(clip):
    clip.export_state = "exported"


def _edit_failed_export(clip):
    clip.export_state = "failed"
    clip.export = {"error_code": "X"}


def _edit_video(clip):
    clip.video_media_item_id = uuid.uuid4()


def _edit_campaign(clip):
    clip.campaign_id = uuid.uuid4()


def _edit_any_stamped_change(clip):
    # The timestamp is the trim, title and hook signal: any stamp after creation counts as an edit.
    clip.updated_at = datetime(2026, 11, 30, 12, 5, 0)


@pytest.mark.parametrize(
    "edit",
    [
        _edit_trim, _edit_title, _edit_hook, _edit_hook_cleared, _edit_cleanup, _edit_cleanup_then_off,
        _edit_crop, _edit_crop_then_cleared, _edit_captions, _edit_export, _edit_failed_export, _edit_video,
        _edit_campaign, _edit_any_stamped_change,
    ],
)
async def test_undo_to_suggested_keeps_an_edited_clip(owner, db, edit):
    """Any user edit made before the discard: Undo with to=suggested restores it as accepted."""
    from app.routers.clips import discard_recording_clip, restore_recording_clip
    from app.schemas.clip import ClipRestoreRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    edit(clip)
    p = _patches(client, rec, clip)
    await _call(p, lambda: discard_recording_clip(client.id, rec.id, clip.id, _user(user_id), db))
    assert clip.status == "discarded"
    p = _patches(client, rec, clip)
    res, _ = await _call(
        p,
        lambda: restore_recording_clip(
            client.id, rec.id, clip.id, _user(user_id), db, ClipRestoreRequest(to="suggested")
        ),
    )
    assert res.status == "accepted" and clip.status == "accepted"
    assert clip_review.is_untouched_suggestion(clip) is False


async def test_undo_round_trip_of_an_untouched_suggestion(owner, db):
    """Discard then Undo, twice: an untouched suggestion goes back to review each time."""
    from app.routers.clips import discard_recording_clip, restore_recording_clip
    from app.schemas.clip import ClipRestoreRequest

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    for _ in range(2):
        await _call(_patches(client, rec, clip), lambda: discard_recording_clip(client.id, rec.id, clip.id, _user(user_id), db))
        assert clip.status == "discarded" and clip.updated_at == clip.created_at
        await _call(
            _patches(client, rec, clip),
            lambda: restore_recording_clip(
                client.id, rec.id, clip.id, _user(user_id), db, ClipRestoreRequest(to="suggested")
            ),
        )
        assert clip.status == "suggested" and clip_review.is_untouched_suggestion(clip)


def test_kept_then_discarded_clip_is_not_untouched():
    rec = _recording(uuid.uuid4(), uuid.uuid4())
    clip = _clip(rec)
    assert clip_review.accept_clip(clip) and clip_review.discard_clip(clip)
    assert clip_review.restore_clip(clip, "suggested") and clip.status == "accepted"


@pytest.mark.parametrize("bad", ["discarded", "kept", "", None, "Suggested"])
def test_restore_clip_rejects_an_unknown_target(bad):
    rec = _recording(uuid.uuid4(), uuid.uuid4())
    clip = _clip(rec, status="discarded")
    with pytest.raises(ValueError):
        clip_review.restore_clip(clip, bad)
    assert clip.status == "discarded"


def test_restore_request_body():
    from app.schemas.clip import ClipRestoreRequest

    assert ClipRestoreRequest().to == "accepted"
    assert ClipRestoreRequest(to="suggested").to == "suggested"
    for bad in ({"to": "discarded"}, {"to": "kept"}, {"to": None}, {"to": "accepted", "extra": 1}):
        with pytest.raises(ValidationError):
            ClipRestoreRequest(**bad)


@pytest.mark.parametrize(
    "kwargs,expected,code",
    [
        ({}, "accepted", 200),  # no body: shipped behaviour
        ({"json": {}}, "accepted", 200),
        ({"json": {"to": "accepted"}}, "accepted", 200),
        ({"json": {"to": "suggested"}}, "suggested", 200),
        ({"json": {"to": "discarded"}}, None, 422),
    ],
)
async def test_restore_over_http(owner, db, kwargs, expected, code):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.core.dependencies import get_current_user
    from app.db.connection import get_session
    from app.routers.clips import router

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="discarded")

    async def _db():
        yield db

    # A bare app with the clips router (the full app's slowapi handler is stubbed in tests).
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: _user(user_id)
    app.dependency_overrides[get_session] = _db
    url = f"/api/v1/clients/{client.id}/recordings/{rec.id}/clips/{clip.id}/restore"
    p = _patches(client, rec, clip)
    with p[0], p[1], p[2], p[3], p[4]:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            res = await http.post(url, **kwargs)
    assert res.status_code == code, res.text
    if expected is not None:
        assert res.json()["status"] == expected
    else:
        assert clip.status == "discarded"
        db.commit.assert_not_awaited()


async def test_accepting_a_discarded_clip_is_409(owner, db):
    from app.routers.clips import accept_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="discarded")
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, clip), lambda: accept_recording_clip(client.id, rec.id, clip.id, _user(user_id), db))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"
    assert clip.status == "discarded"
    db.commit.assert_not_awaited()


async def test_every_review_route_is_404_for_a_stranger_or_unknown_clip(owner, db):
    from app.routers import clips as routes

    user_id, client = owner
    stranger = _user(uuid.uuid4())
    rec = _recording(client.id, user_id)

    def calls(who):
        cid = uuid.uuid4()
        return [
            routes.accept_recording_clip(client.id, rec.id, cid, who, db),
            routes.discard_recording_clip(client.id, rec.id, cid, who, db),
            routes.restore_recording_clip(client.id, rec.id, cid, who, db),
            routes.trim_recording_clip(client.id, rec.id, cid, ClipRangeRequest(start_seconds=0, end_seconds=20), who, db),
            routes.edit_recording_clip(client.id, rec.id, cid, ClipTextRequest(title="New"), who, db),
            routes.create_recording_clip(client.id, rec.id, ManualClipRequest(first_word=0, last_word=40), who, db),
        ]

    with patch(f"{R}.get_client", AsyncMock(return_value=client)):
        for call in calls(stranger):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CLIENT_NOT_FOUND"
    # A recording of another Client is not found for its owner either.
    with patch(f"{R}.get_client", AsyncMock(return_value=client)), patch(f"{R}.get_recording", AsyncMock(return_value=None)):
        for call in calls(_user(user_id)):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "RECORDING_NOT_FOUND"
    # Unknown clip (or a clip of another recording): 404 CLIP_NOT_FOUND.
    pending = calls(_user(user_id))
    pending.pop().close()  # create has no clip to miss
    for call in pending:
        with pytest.raises(HTTPException) as exc:
            await _call(_patches(client, rec, None), lambda c=call: c)
        assert exc.value.status_code == 404 and exc.value.detail["error"]["code"] == "CLIP_NOT_FOUND"
    db.commit.assert_not_awaited()


# ── Trim ────────────────────────────────────────────────────────────────────


async def test_trim_snaps_to_word_boundaries_and_accepts_a_suggestion(owner, db):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    body = ClipRangeRequest(start_seconds=10.2, end_seconds=30.3)  # mid-word on both sides
    res, _ = await _call(_patches(client, rec, clip), lambda: trim_recording_clip(client.id, rec.id, clip.id, body, _user(user_id), db))
    # 10.2 falls in word [10.0, 10.4]; 30.3 is inside [30.0, 30.4]: widened to whole words.
    assert (res.start_seconds, res.end_seconds) == (10.0, 30.4)
    assert res.status == "accepted" and res.keep_segments is None
    db.commit.assert_awaited()


async def test_unchanged_trim_touches_nothing(owner, db):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, start=10.0, end=30.4, export_state="exported")
    before = clip.updated_at
    body = ClipRangeRequest(start_seconds=10.1, end_seconds=30.2)
    res, _ = await _call(_patches(client, rec, clip), lambda: trim_recording_clip(client.id, rec.id, clip.id, body, _user(user_id), db))
    assert res.status == "suggested" and res.export_stale is False and clip.updated_at == before
    db.commit.assert_not_awaited()


@pytest.mark.parametrize(
    "start,end,code",
    [(10.0, 20.0, "CLIP_TOO_SHORT"), (0.0, 100.0, "CLIP_TOO_LONG"), (130.0, 160.0, "RANGE_NO_WORDS")],
)
async def test_trim_bounds_are_enforced_after_snapping(owner, db, start, end, code):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, clip), lambda: trim_recording_clip(
            client.id, rec.id, clip.id, ClipRangeRequest(start_seconds=start, end_seconds=end), _user(user_id), db))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == code
    assert "—" not in exc.value.detail["error"]["message"] and "--" not in exc.value.detail["error"]["message"]
    assert (clip.start_seconds, clip.end_seconds, clip.status) == (1.0, 31.0, "suggested")
    db.rollback.assert_awaited()
    db.commit.assert_not_awaited()


async def test_trim_of_a_discarded_clip_is_409_and_without_transcript_409(owner, db):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    body = ClipRangeRequest(start_seconds=0, end_seconds=20)
    clip = _clip(rec, status="discarded")
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, clip), lambda: trim_recording_clip(client.id, rec.id, clip.id, body, _user(user_id), db))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, _clip(rec), transcript=None),
                    lambda: trim_recording_clip(client.id, rec.id, clip.id, body, _user(user_id), db))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "TRANSCRIPT_NOT_READY"


async def test_trim_recomputes_pause_cleanup_and_marks_an_export_stale(owner, db):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", start=0.0, end=20.4, keep_segments=[[0.0, 20.4]], pause_threshold=0.6,
                 export_state="exported")
    body = ClipRangeRequest(start_seconds=5.0, end_seconds=40.4)
    with patch(f"{C}.recompute_pause_cleanup_for_trim", AsyncMock(return_value=True)) as recompute:
        res, _ = await _call(_patches(client, rec, clip), lambda: trim_recording_clip(
            client.id, rec.id, clip.id, body, _user(user_id), db))
    # Called on the locked clip with the new range already set and the loaded transcript.
    called_clip = recompute.call_args.args[1]
    assert called_clip is clip and (called_clip.start_seconds, called_clip.end_seconds) == (5.0, 40.4)
    assert isinstance(recompute.call_args.kwargs["transcript"], StoredTranscript)
    assert res.export_stale is True


async def test_trim_with_cleanup_on_stores_new_segments(owner, db):
    from app.routers.clips import trim_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", start=0.0, end=20.4, keep_segments=[[0.0, 20.4]], pause_threshold=0.6)
    body = ClipRangeRequest(start_seconds=5.0, end_seconds=40.4)
    res, _ = await _call(_patches(client, rec, clip), lambda: trim_recording_clip(
        client.id, rec.id, clip.id, body, _user(user_id), db))
    assert res.keep_segments == [[5.0, 40.4]] and res.pause_threshold == 0.6
    assert res.effective_duration_seconds == 35.4


async def test_trim_refused_by_pause_cleanup_rolls_back_with_422(owner, db):
    from app.routers.clips import trim_recording_clip
    from app.services.clipping.pause_cleanup import PauseCleanupError

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, status="accepted", pause_threshold=0.6, keep_segments=[[1.0, 31.0]])
    with patch(f"{C}.recompute_pause_cleanup_for_trim", AsyncMock(side_effect=PauseCleanupError("too_short"))):
        with pytest.raises(HTTPException) as exc:
            await _call(_patches(client, rec, clip), lambda: trim_recording_clip(
                client.id, rec.id, clip.id, ClipRangeRequest(start_seconds=5.0, end_seconds=40.4), _user(user_id), db))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "CLEANUP_TOO_SHORT"
    db.rollback.assert_awaited()
    db.commit.assert_not_awaited()


# ── Title and hook ──────────────────────────────────────────────────────────


async def test_edit_text_sanitises_and_clears_the_hook(owner, db):
    from app.routers.clips import edit_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec, export_state="exported")
    body = ClipTextRequest(title="Big idea \U0001F680 — really -- now", hook="")
    res, _ = await _call(_patches(client, rec, clip), lambda: edit_recording_clip(client.id, rec.id, clip.id, body, _user(user_id), db))
    assert res.title == "Big idea, really, now" and res.hook is None
    assert res.status == "accepted" and res.export_stale is False  # text is not in the video
    db.commit.assert_awaited()


async def test_edit_text_caps_length_and_refuses_an_empty_title(owner, db):
    from app.routers.clips import edit_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    res, _ = await _call(_patches(client, rec, clip), lambda: edit_recording_clip(
        client.id, rec.id, clip.id, ClipTextRequest(hook="word " * 100), _user(user_id), db))
    assert len(res.hook) <= 160 and res.title == "A moment"
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, clip), lambda: edit_recording_clip(
            client.id, rec.id, clip.id, ClipTextRequest(title=" \U0001F680 "), _user(user_id), db))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "TITLE_REQUIRED"
    with pytest.raises(ValidationError):
        ClipTextRequest(title="x", status="accepted")


# ── Manual clips ────────────────────────────────────────────────────────────


async def test_manual_clip_from_words(owner, db):
    from app.routers.clips import create_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    res, _ = await _call(_patches(client, rec), lambda: create_recording_clip(
        client.id, rec.id, ManualClipRequest(first_word=20, last_word=60), _user(user_id), db))
    assert (res.start_seconds, res.end_seconds) == (10.0, 30.4)
    assert res.origin == "manual" and res.status == "accepted" and res.score is None and res.reason is None
    assert res.title == "w20 w21 w22 w23 w24 w25 w26 w27"
    added = db.add.call_args.args[0]
    assert added.client_id == client.id and added.user_id == user_id
    db.commit.assert_awaited()


async def test_manual_clip_from_times_with_title_and_recording_lock(owner, db):
    from app.routers.clips import create_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with (
        patch(f"{R}.get_client", AsyncMock(return_value=client)),
        patch(f"{R}.get_recording", AsyncMock(return_value=rec)) as get_rec,
        patch(f"{C}.load_transcript", AsyncMock(return_value=_transcript())),
        patch(f"{C}.count_clips", AsyncMock(return_value=3)),
    ):
        res = await create_recording_clip(
            client.id, rec.id, ManualClipRequest(start_seconds=40.1, end_seconds=70.1, title="Mine", hook="Hear this"),
            _user(user_id), db)
    assert (res.start_seconds, res.end_seconds, res.title, res.hook) == (40.0, 70.4, "Mine", "Hear this")
    assert get_rec.await_args.kwargs.get("for_update") is True  # cap check runs under the recording lock


@pytest.mark.parametrize(
    "body,code",
    [
        (dict(first_word=10, last_word=20), "CLIP_TOO_SHORT"),
        (dict(first_word=0, last_word=239), "CLIP_TOO_LONG"),
        (dict(first_word=200, last_word=400), "INVALID_RANGE"),
        (dict(start_seconds=200.0, end_seconds=230.0), "RANGE_NO_WORDS"),
        (dict(first_word=20, last_word=60, title=" \U0001F680 "), None),
    ],
)
async def test_manual_clip_refusals(owner, db, body, code):
    from app.routers.clips import create_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    if code is None:  # a title cleaned to nothing falls back to the first words
        res, _ = await _call(_patches(client, rec), lambda: create_recording_clip(
            client.id, rec.id, ManualClipRequest(**body), _user(user_id), db))
        assert res.title.startswith("w20 w21")
        return
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec), lambda: create_recording_clip(
            client.id, rec.id, ManualClipRequest(**body), _user(user_id), db))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == code
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


async def test_manual_clip_cap(owner, db):
    from app.routers.clips import create_recording_clip
    from app.services.clipping_limits import MAX_CLIPS_PER_RECORDING

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, count=MAX_CLIPS_PER_RECORDING), lambda: create_recording_clip(
            client.id, rec.id, ManualClipRequest(first_word=20, last_word=60), _user(user_id), db))
    assert exc.value.status_code == 422 and exc.value.detail["error"]["code"] == "CLIP_LIMIT"
    db.add.assert_not_called()


async def test_manual_clip_without_transcript_is_409(owner, db):
    from app.routers.clips import create_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, transcript=None), lambda: create_recording_clip(
            client.id, rec.id, ManualClipRequest(first_word=20, last_word=60), _user(user_id), db))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "TRANSCRIPT_NOT_READY"


@pytest.mark.parametrize(
    "body",
    [dict(), dict(first_word=1), dict(start_seconds=1.0), dict(first_word=1, last_word=2, start_seconds=0, end_seconds=5),
     dict(first_word=-1, last_word=2), dict(start_seconds=float("nan"), end_seconds=5),
     dict(start_seconds=0, end_seconds=1e305)],
)
def test_manual_clip_request_needs_exactly_one_complete_range(body):
    with pytest.raises(ValidationError):
        ManualClipRequest(**body)


# ── Pure rules ──────────────────────────────────────────────────────────────


def test_range_request_rejects_huge_times_and_unknown_fields():
    for body in (dict(start_seconds=0, end_seconds=1e305), dict(start_seconds=0, end_seconds=20, status="accepted")):
        with pytest.raises(ValidationError):
            ClipRangeRequest(**body)


async def test_edit_with_an_omitted_hook_keeps_it_and_discarded_is_409(owner, db):
    from app.routers.clips import edit_recording_clip

    user_id, client = owner
    rec = _recording(client.id, user_id)
    clip = _clip(rec)
    res, _ = await _call(_patches(client, rec, clip), lambda: edit_recording_clip(
        client.id, rec.id, clip.id, ClipTextRequest(title="New"), _user(user_id), db))
    assert res.title == "New" and res.hook == "Listen"
    gone = _clip(rec, status="discarded")
    with pytest.raises(HTTPException) as exc:
        await _call(_patches(client, rec, gone), lambda: edit_recording_clip(
            client.id, rec.id, gone.id, ClipTextRequest(title="New"), _user(user_id), db))
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_DISCARDED"


def test_snap_and_bound_rejects_reversed_and_negative_ranges():
    t = _transcript()
    for start, end in ((20.0, 10.0), (-1.0, 20.0), (5.0, 5.0)):
        with pytest.raises(ClipReviewError) as exc:
            clip_review.snap_and_bound(t, start, end)
        assert exc.value.code == "INVALID_RANGE"
    assert clip_review.snap_and_bound(t, 0.0, 15.1) == (0.0, 15.4)  # widened to the end of the word at 15.1
    with pytest.raises(ClipReviewError):  # half-open: the word starting at 15.0 is outside, 14.9 s is too short
        clip_review.snap_and_bound(t, 0.0, 15.0)


def test_set_range_marks_stale_only_with_an_export():
    rec = _recording(uuid.uuid4(), uuid.uuid4())
    fresh = _clip(rec)
    assert clip_review.set_range(fresh, 2.0, 30.0) and fresh.export_stale is False
    exported = _clip(rec, video_media_item_id=uuid.uuid4())
    assert clip_review.set_range(exported, 2.0, 30.0) and exported.export_stale is True


async def test_review_routes_are_registered():
    from app.main import app

    base = "/api/v1/clients/{client_id}/recordings/{recording_id}/clips"
    methods = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set())}
    for path, method in [
        (base, "POST"), (f"{base}/{{clip_id}}", "PATCH"), (f"{base}/{{clip_id}}/range", "PUT"),
        (f"{base}/{{clip_id}}/accept", "POST"), (f"{base}/{{clip_id}}/discard", "POST"),
        (f"{base}/{{clip_id}}/restore", "POST"),
    ]:
        assert (path, method) in methods
