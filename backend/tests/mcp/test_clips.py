"""The Clipping Studio through ``/mcp``: from a recording to a Campaign, and every place where the person must step in."""
import asyncio
import inspect
import json
import random
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select, update

from app.core.security import encrypt_credential
from app.db.repositories.models import (
    Campaign,
    Clip,
    ClipSuggestionUsage,
    Job,
    MediaItem,
    PlatformConnection,
    SourceRecordingStatus,
    Subscription,
    TranscriptionUsage,
    utcnow,
)
from app.integrations.supabase_storage import public_object_url
from app.mcp import caller
from app.mcp.caller import ApiCaller
from app.mcp.registry import TOOL_LEVELS, TOOLS
from app.mcp.tools import clips as clip_tools
from app.services.clipping.clip_review import snap_and_bound
from app.services.clipping.sentences import join_words
from app.services.transcription.base import TranscriptionProviderError
from app.services.transcription.store import StoredTranscript
from app.services.video_assets import VIDEO_BUCKET
from tests.mcp.conftest import writes
from tests.mcp.real_app import router
from tests.mcp.studio import SENTENCES, Studio, real_workers, stand_ins, stored
from tests.mcp.test_turns import _start, _stays_out

CLIP_TOOLS = {name for name, spec in TOOLS.items() if spec.fn.__module__ == clip_tools.__name__}
_LINE = re.compile(r"\[([\d.]+)-([\d.]+)( cut)?\] (.+)")


@pytest_asyncio.fixture
async def studio(world, setup):
    user_id, client_id, draft, _ = setup
    here = Studio(world, user_id, client_id)
    here.token = draft
    return here


async def _all(world, model, **where):
    async with world.sessions() as s:
        stmt = select(model)
        for name, value in where.items():
            stmt = stmt.where(getattr(model, name) == value)
        return list((await s.execute(stmt)).scalars())


def _lines(data) -> list[tuple[float, float, str]]:
    found = [_LINE.fullmatch(line) for line in data["lines"]]
    assert all(found)
    return [(float(m[1]), float(m[2]), m[4]) for m in found]


async def _job(world, token, answer, status="complete") -> dict:
    """The job a tool started, once it ended."""
    job = (await world.call("get_job", token, job_id=answer["job_id"], wait_seconds=20)).data
    assert job["status"] == status, job
    return job


#: What each tool needs besides the ids.
_MORE = {
    "create_clip": {"start_seconds": 0, "end_seconds": 30}, "edit_clip": {"title": "New"}, "set_clip_status": {"action": "keep"},
    "set_clip_captions": {"enabled": True}, "set_clip_pause_cleanup": {"enabled": True},
    "create_campaign_from_clip": {"platforms": ["linkedin"]},
}


async def _on(world, studio, tool, recording, clip=None, **more):
    """Call a tool about this recording and clip with whatever else it needs."""
    ids = {k: v for k, v in studio.ids(recording, clip).items() if k in TOOLS[tool].fn.__annotations__}
    return await world.call(tool, studio.token, **{**ids, **_MORE.get(tool, {}), **more})


def _refusal(code, message="Refused.", *, status=409, detail=None):
    return status, {"detail": {"error": {"code": code, "message": message, "detail": detail}}}


def _answers(monkeypatch, method, ending, answer) -> None:
    """From now on this route gives ``answer``, a status with a body, or no answer in time after a change was sent."""
    real = ApiCaller._send

    async def _send(self, sent, path, query, body):
        if sent != method or not path.endswith(ending):
            return await real(self, sent, path, query, body)
        if answer is TimeoutError:
            self._wrote = True
            raise TimeoutError
        return answer[0], json.dumps(answer[1]).encode(), None

    monkeypatch.setattr(ApiCaller, "_send", _send)


# ── From a recording to posts ────────────────────────────────────────────────


async def test_the_whole_path_from_sound_to_a_campaign(world, setup, workers, monkeypatch, caplog):
    user_id, _, draft, _ = setup
    client_id = await world.client(user_id, "linkedin", "instagram", "facebook_page")
    fakes = real_workers(world, monkeypatch)
    studio = Studio(world, user_id, client_id)
    recording = await studio.recording("audio_ready", 1500.0)
    ids = studio.ids(recording)
    caplog.set_level("INFO")

    listed = (await world.call("list_recordings", draft, client_id=client_id)).data["recordings"][0]
    assert listed["needs"] == "Call transcribe_recording. It uses 25 of the plan's minutes."
    started = (await world.call("transcribe_recording", draft, **ids)).data
    assert started["minutes_held"] == 25.0 and "get_job" in started["next"]
    job = await _job(world, draft, started)
    assert fakes.transcriber.parts == 3 and "suggest_clips" in job["next"] and "get_transcript" in job["next"]

    lines = _lines((await world.call("get_transcript", draft, **ids)).data)
    job = await _job(world, draft, (await world.call("suggest_clips", draft, **ids)).data)
    assert job["clips_to_review"] >= 2 and "list_clips" in job["next"]
    found = (await world.call("list_clips", draft, **ids)).data
    assert found["counts"]["suggested"] == job["clips_to_review"] == len(found["clips"])
    first = found["clips"][0]
    assert "set_clip_status" in found["next"] and first["reason"].startswith("It stands on its own")

    clip = {**ids, "clip_id": first["id"]}
    kept = (await world.call("set_clip_status", draft, **clip, action="keep")).data
    assert kept["status"] == "accepted" and studio.url(recording, first["id"]) in kept["next"]
    edited = (await world.call(
        "edit_clip", draft, **clip, start_seconds=lines[0][0], end_seconds=lines[2][1], title="What a clock sells",
        hook="Two days of rest",
    )).data
    row = await world.load(Clip, first["id"])
    assert (edited["start_seconds"], edited["end_seconds"]) == (row.start_seconds, row.end_seconds)
    assert _said(row, 1500.0) == [w for line in lines[:3] for w in line[2].split()]
    assert (edited["title"], edited["hook"], edited["video"]) == ("What a clock sells", "Two days of rest", "not_exported")

    exported = await studio.export(first["id"])
    needs = (await world.call("list_clips", draft, **ids, status="accepted")).data["clips"][0]
    assert needs["video"] == "ready" and "create_campaign_from_clip" in needs["needs"]
    made = (await world.call("create_campaign_from_clip", draft, **clip, platforms=["instagram", "facebook_page"])).data
    assert made["gets_the_video"] == [
        {"platform": "instagram", "post_format": "reel"}, {"platform": "facebook_page", "post_format": "reel"},
    ]
    assert made["left_out"] == [{"platform": "linkedin", "reason": "Not chosen for this Campaign."}] and made["text_only"] == []
    await _job(world, draft, made)
    campaign = (await world.call("get_campaign", draft, campaign_id=made["campaign_id"])).data
    assert (campaign["status"], campaign["instagram_caption"]) == ("pending_approval", "Two days in every loaf.")
    # A platform that was left out has no text.
    row = await world.load(Campaign, made["campaign_id"])
    assert not row.linkedin_post and "What a clock taught us" not in json.dumps(campaign)

    # One file: the exported one, copied to the Campaign.
    [(source, target)] = fakes.store.copies
    assert source == exported
    [media] = await _all(world, MediaItem, campaign_id=uuid.UUID(made["campaign_id"]))
    assert (media.url, media.media_type) == (public_object_url(VIDEO_BUCKET, target), "video")

    # What was said and written stays out of the log.
    for secret in (*SENTENCES, "What a clock sells", "Two days of rest", "Two days in every loaf."):
        assert secret not in caplog.text and secret.split(".")[0] not in caplog.text, secret


def _said(clip, seconds: float) -> list[str]:
    talk = stored(seconds)
    return [w.text for w in talk.words_between(clip.start_seconds, clip.end_seconds)]


async def test_the_clips_own_video_goes_out_on_every_platform(world, setup, workers, monkeypatch):
    if not world.is_postgres:
        pytest.skip("The claims of a publish are written for Postgres alone")
    from app.integrations import linkedin, meta, twitter
    from app.services import video_publish
    from app.services.publish_dispatch import linkedin_video_part_layout
    from app.workers.publish import run_publish
    from app.workers.publish_continuation import run_publish_continuation

    user_id, _, draft, full = setup
    client_id = await world.client(user_id)
    for platform, creds in {
        "instagram": {"instagram_user_id": "ig-1", "page_access_token": "t"},
        "facebook_page": {"page_id": "pg-1", "page_access_token": "t"},
        "threads": {"threads_user_id": "th-1", "user_access_token": "t"},
        "x": {"access_token": "t", "handle": "brand"},
        "linkedin": {"access_token": "t", "target": "organization", "org_id": "42"},
    }.items():
        await world.add(PlatformConnection(
            client_id=client_id, platform=platform, encrypted_credentials=encrypt_credential(json.dumps(creds)),
        ))
    fakes = real_workers(world, monkeypatch)

    async def _publish(job_id, campaign_id, *rest):
        """The worker, and what the scheduler runs a minute later: Threads is given time to read the video."""
        await run_publish(job_id, campaign_id, *rest)
        monkeypatch.setattr(video_publish, "wall_now", lambda: time.time() + 60)
        await run_publish_continuation(str(job_id), str(campaign_id))

    monkeypatch.setattr(router("publishing"), "run_publish", _publish)
    studio = Studio(world, user_id, client_id)
    clip = await studio.clip(recording := await studio.recording())
    old = await studio.export(clip.id)
    exported = await studio.export(clip.id)  # a second export is a file of its own, and that one counts
    platforms = ["x", "linkedin", "instagram", "facebook_page", "threads"]
    made = (await world.call(
        "create_campaign_from_clip", draft, **studio.ids(recording, clip), platforms=platforms,
    )).data
    assert sorted(p["platform"] for p in made["gets_the_video"]) == sorted(platforms) and old != exported
    await _job(world, draft, made)
    [(source, target)] = fakes.store.copies
    video, video_url = fakes.store.files[VIDEO_BUCKET, target], public_object_url(VIDEO_BUCKET, target)
    assert source == exported and exported.encode() in video

    sent: dict[str, dict[int, bytes]] = {"x": {}, "linkedin": {}}

    async def x_part(access_token, media_id, segment_index, data):
        sent["x"][segment_index] = bytes(data)

    async def linkedin_start(access_token, owner, file_size_bytes):
        parts = linkedin_video_part_layout(file_size_bytes, 4 * 1024 * 1024)
        return {
            "video": "urn:li:video:V1", "upload_token": "",
            "expires_at_ms": int((time.time() + 3600) * 1000),
            "parts": [(a, b, f"https://www.linkedin.com/dms-uploads/part{i}") for i, (a, b) in enumerate(parts)],
        }

    async def linkedin_part(upload_url, data):
        sent["linkedin"][int(upload_url.rsplit("part", 1)[1])] = bytes(data)
        return "etag"

    ready = {"video_status": "ready", **{
        f"{phase}_phase": {"status": "complete"} for phase in ("uploading", "processing", "publishing")
    }}
    on_meta = stand_ins(
        monkeypatch, meta, create_instagram_reel_container="c1", get_instagram_container_status="FINISHED",
        publish_instagram_container="m1", start_facebook_reel_upload="v1", upload_facebook_reel_hosted_file=None,
        get_facebook_video_status=ready, finish_facebook_reel={"success": True, "post_id": "p1"},
        create_threads_video_container="c2", get_threads_container_status=("FINISHED", ""), publish_threads_container="m2",
        fetch_instagram_media_details={"permalink": None, "media_product_type": None}, fetch_instagram_permalink=None,
        fetch_facebook_permalink=None, fetch_threads_permalink=None,
    )
    on_x = stand_ins(
        monkeypatch, twitter, initialize_video_upload={"media_id": "x1", "expires_after_secs": 86400},
        append_video_segment=x_part, finalize_video_upload={"media_id": "x1", "processing_info": None},
        get_video_upload_status={"state": "succeeded"}, create_tweet_with_media_ids="t1",
    )
    on_linkedin = stand_ins(
        monkeypatch, linkedin, initialize_video_upload=linkedin_start, upload_video_part=linkedin_part,
        finalize_video_upload=None, get_video_status=("AVAILABLE", ""), create_video_post="urn:li:share:1",
    )
    monkeypatch.setattr(video_publish, "sleep", AsyncMock())
    # Whatever has no stand-in must not reach a platform.
    no_network = MagicMock(side_effect=AssertionError("a call to a platform without a stand-in"))
    for module in (meta, twitter, linkedin):
        monkeypatch.setattr(module, "httpx", SimpleNamespace(**{**vars(module.httpx), "AsyncClient": no_network}))

    assert (await world.call("approve_campaign", full, campaign_id=made["campaign_id"])).data
    result = await _job(world, full, (await world.call(
        "publish_campaign", full, campaign_id=made["campaign_id"], platforms=platforms,
    )).data)
    assert {p: r["result"] for p, r in result["platforms"].items()} == dict.fromkeys(platforms, "success"), result
    # Three platforms fetch the file themselves; the other two are sent its bytes.
    for fake in (
        on_meta.create_instagram_reel_container, on_meta.upload_facebook_reel_hosted_file, on_meta.create_threads_video_container,
    ):
        assert video_url in [*fake.await_args.args, *fake.await_args.kwargs.values()]
    for platform, parts in sent.items():
        assert b"".join(parts[i] for i in sorted(parts)) == video, platform
    for post in (on_x.create_tweet_with_media_ids, on_linkedin.create_video_post):
        post.assert_awaited_once()
    no_network.assert_not_called()


async def test_a_draft_token_can_use_every_clip_tool_and_nothing_goes_out(world, setup, studio, workers, monkeypatch, caplog):
    real_workers(world, monkeypatch)
    caplog.set_level("INFO")
    recording = await studio.recording("audio_ready", 600.0)
    ids = studio.ids(recording)
    used = set()

    async def call(tool, **arguments):
        used.add(tool)
        return (await world.call(tool, studio.token, **arguments)).data

    job = await call("transcribe_recording", **ids)
    await call("get_job", job_id=job["job_id"], wait_seconds=20)
    job = await call("suggest_clips", **ids)
    await call("get_job", job_id=job["job_id"], wait_seconds=20)
    lines = _lines(await call("get_transcript", **ids))
    times = {"start_seconds": lines[0][0], "end_seconds": lines[2][1]}
    clip = {**ids, "clip_id": (await call("create_clip", **ids, **times, title="Zebra one", hook="Zebra two"))["id"]}
    await call("edit_clip", **clip, title="Zebra three", hook="Zebra four")
    await call("set_clip_status", **clip, action="keep")
    first, _ = stored(600.0).word_range(times["start_seconds"], times["end_seconds"])
    await studio.change(clip["clip_id"], captions={
        "v": 1, "enabled": True, "style": "clean", "position": "top", "size": "small", "uppercase": False,
        "corrections": {str(first): "Zebra five"},
    })
    await call("set_clip_captions", **clip, enabled=True)
    # Refused calls carry the same words.
    for refused in (
        await world.call("create_clip", studio.token, **ids, start_seconds=0, end_seconds=400, title="Zebra six", hook="Zebra"),
        await world.call("edit_clip", studio.token, **clip, end_seconds=400, title="Zebra seven", hook="Zebra"),
        await world.call("edit_clip", studio.token, **clip, title="Zebra " * 40),
        await world.call("set_clip_captions", studio.token, **clip, enabled=True, style="Zebra"),
    ):
        assert refused.error["code"] in ("CLIP_TOO_LONG", "INVALID_INPUT")
    await call("set_clip_pause_cleanup", **clip, enabled=True)
    await studio.export(clip["clip_id"])
    made = await call("create_campaign_from_clip", **clip, platforms=["linkedin"])
    await call("get_job", job_id=made["job_id"], wait_seconds=20)
    for tool in ("list_recordings", "list_clips", "get_clipping_usage"):
        await call(tool, **({"client_id": ids["client_id"]} if tool == "list_recordings" else ids if tool == "list_clips" else {}))

    assert "agent change" in caplog.text and "Zebra" not in caplog.text
    assert not any(sentence.split(".")[0] in caplog.text for sentence in SENTENCES)
    assert used - {"get_job"} == CLIP_TOOLS and {TOOL_LEVELS[name] for name in CLIP_TOOLS} == {"draft"}
    [campaign] = await _all(world, Campaign, client_id=studio.client_id)
    assert (campaign.status, campaign.scheduled_at) == ("pending_approval", None)
    assert {j.job_type for j in await _all(world, Job, client_id=studio.client_id)} == {
        "recording_transcription", "clip_suggestion", "clip_copy_generation",
    }
    workers.publish.assert_not_called()
    refused = await world.call("approve_campaign", studio.token, campaign_id=campaign.id)
    assert refused.error["code"] and (await world.load(Campaign, campaign.id)).status == "pending_approval"


# ── Recordings ───────────────────────────────────────────────────────────────


async def test_a_client_without_recordings_gets_the_address_to_open_one(world, studio):
    data = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data
    assert data["recordings"] == [] and data["total"] == 0
    assert clip_tools.studio_url(studio.client_id) in data["next"] and "?open=1" in data["next"]
    assert "Chrome or Edge" in data["next"]


_NEEDS = [
    ("created", {}, "Its sound is not prepared yet", True),
    ("audio_uploading", {}, "being sent from the person's browser", True),
    ("audio_ready", {}, "It uses 10 of the plan's minutes", False),
    ("transcribing", {}, "uses nothing more", False),
    ("transcription_failed", {"failure_reason": "timed_out"}, "took too long and stopped", False),
    ("transcription_failed", {"failure_reason": "audio_missing"}, "sound is missing", True),
    ("transcription_failed", {"failure_reason": "provider_rejected"}, "again without language", True),
    ("audio_expired", {}, "not used in time and is deleted", True),
    ("failed", {"failure_reason": "cancelled"}, "Preparing its sound was canceled", True),
    ("failed", {"failure_reason": "upload_timed_out"}, "Sending its sound took too long", True),
    ("failed", {}, "Preparing its sound failed", True),
    ("transcribed", {}, "suggest_clips, which uses one run", False),
]


@pytest.mark.parametrize("status, fields, said, opens", _NEEDS)
async def test_a_recording_says_what_it_needs(world, studio, status, fields, said, opens):
    recording = await studio.recording(status, **fields)
    [item] = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data["recordings"]
    assert (item["status"], item["duration_seconds"]) == (status, 600.0)
    assert said in item["needs"] and (studio.url(recording) in item["needs"]) == opens
    if status == "audio_uploading":  # nobody starts over while the sound is on its way
        assert item["needs"].index("again in a few minutes") < item["needs"].index(studio.url(recording))
    assert "failure_reason" not in json.dumps(item)


def test_every_status_of_a_recording_has_its_sentence():
    assert {status for status, *_ in _NEEDS} == {s.value for s in SourceRecordingStatus}
    # A recording without a length does not break the list.
    nothing = {"id": "r", "status": "audio_ready", "duration_seconds": None}
    assert "uses some of the plan's minutes" in clip_tools._recording_needs("c", nothing, False)


async def test_a_recording_shows_its_clips_and_its_campaigns_and_pages(world, studio):
    recording = await studio.recording(created_at=utcnow() - timedelta(days=1))
    campaign_id = await world.campaign(studio.client_id)
    await studio.clip(recording, status="suggested", origin="suggested")
    await studio.clip(recording, campaign_id=campaign_id, export_state="exported")
    await studio.recording("created")
    data = (await world.call("list_recordings", studio.token, client_id=studio.client_id, page_size=1)).data
    assert data["total"] == 2 and len(data["recordings"]) == 1 and "page 2" in data["next"]
    [item] = (await world.call("list_recordings", studio.token, client_id=studio.client_id, page=2, page_size=1)).data["recordings"]
    assert item["id"] == str(recording.id) and [c["id"] for c in item["campaigns"]] == [str(campaign_id)]
    assert item["clips"] == {"suggested": 1, "accepted": 1, "exported": 1, "in_campaign": 1} and "list_clips" in item["needs"]


async def test_a_recording_that_is_not_transcribed_yet(world, studio, workers):
    recording = await studio.recording("audio_ready")
    ids = studio.ids(recording)
    for tool, more in (("suggest_clips", {}), ("get_transcript", {}), ("create_clip", {"start_seconds": 0, "end_seconds": 30})):
        reply = await world.call(tool, studio.token, **ids, **more)
        assert reply.error["code"] in ("TRANSCRIPT_NOT_READY", "TRANSCRIPT_NOT_FOUND") and "transcript" in reply.error["message"]
        assert reply.payload["next"].startswith("Call transcribe_recording"), tool
    assert await _all(world, ClipSuggestionUsage, user_id=studio.user_id) == []
    assert await _all(world, Clip, client_id=studio.client_id) == []
    workers.suggestions.assert_not_called()


async def test_a_start_during_the_upload_says_to_wait(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    for status in ("audio_uploading", "created", "audio_expired"):
        recording = await studio.recording(status)
        reply = await _on(world, studio, "transcribe_recording", recording)
        listed = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data["recordings"]
        assert reply.error["code"] == "AUDIO_NOT_READY"
        assert reply.payload["next"] == next(item["needs"] for item in listed if item["id"] == str(recording.id))
        assert ("again in a few minutes. If it stays like this:" in reply.payload["next"]) == (status == "audio_uploading")


async def test_sound_that_is_gone_is_for_the_person(world, studio, workers):
    recording = await studio.recording("audio_expired")
    reply = await world.call("transcribe_recording", studio.token, **studio.ids(recording))
    assert reply.error["code"] == "AUDIO_NOT_READY" and studio.url(recording) in reply.payload["next"]
    workers.transcription.assert_not_called()


async def _dead_end(world, studio, recording, said: str) -> None:
    """Every way to a clip from this recording ends with this sentence, and nothing is used."""
    before = (await world.call("get_clipping_usage", studio.token)).data
    data = (await _on(world, studio, "get_transcript", recording)).data
    assert data["next"] == f"{said} Tell the person."
    for tool in ("suggest_clips", "create_clip"):
        reply = await _on(world, studio, tool, recording)
        assert said in reply.error["message"] and reply.payload["next"] == "Tell the person.", tool
    assert (await world.call("get_clipping_usage", studio.token)).data == before
    assert await _all(world, Job, client_id=studio.client_id, job_type="clip_suggestion") == []
    assert await _all(world, Clip, client_id=studio.client_id) == []


async def test_a_recording_without_speech_is_a_dead_end_everywhere(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch).transcriber.silent = True
    recording = await studio.recording("audio_ready")
    job = await _job(world, studio.token, (await _on(world, studio, "transcribe_recording", recording)).data)
    assert job["next"] == f"{clip_tools.NO_SPEECH} Tell the person."
    await _dead_end(world, studio, recording, clip_tools.NO_SPEECH)
    [item] = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data["recordings"]
    assert item["needs"] == f"{clip_tools.NO_SPEECH} Tell the person."
    reply = await _on(world, studio, "transcribe_recording", recording)
    assert reply.error == {"code": "ALREADY_TRANSCRIBED", "message": clip_tools.NO_SPEECH}
    assert reply.payload["next"] == "Tell the person."


async def test_a_recording_with_a_few_words_is_a_dead_end_too(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    # Speech from 100 to 114.9 seconds. The recording itself is ten minutes long.
    recording = await studio.said([(100.0, 100.5, "One"), (107.0, 107.5, "two"), (114.4, 114.9, "three.")])
    await _dead_end(world, studio, recording, clip_tools.TOO_LITTLE_SPEECH)
    # Fifteen seconds are enough, and a short range of a long talk says nothing about the whole.
    enough = await studio.said([(100.0, 100.5, "One"), (107.0, 107.5, "two"), (114.5, 115.0, "three.")])
    assert "create_clip" in (await _on(world, studio, "get_transcript", enough)).data["next"]
    assert (await _on(world, studio, "create_clip", enough, start_seconds=100, end_seconds=115)).data["length_seconds"] == 15
    assert (await _on(world, studio, "suggest_clips", enough)).data["job_id"]
    long = await studio.recording()
    data = (await _on(world, studio, "get_transcript", long, start_seconds=580)).data  # its last words
    assert data["lines"] and "create_clip" in data["next"] and "whole recording" not in data["next"]
    reply = await _on(world, studio, "create_clip", long, start_seconds=20, end_seconds=25)
    assert reply.error["code"] == "CLIP_TOO_SHORT" and "whole recording" not in reply.error["message"]


async def test_a_long_list_looks_at_a_few_recordings_at_a_time(world, studio, monkeypatch):
    """Each look takes a database connection, and the pool is for everybody."""
    for _ in range(8):
        await studio.recording()
    now, most, real = 0, 0, ApiCaller._send

    async def _send(self, method, path, query, body):
        nonlocal now, most
        now += 1
        most = max(most, now)
        try:
            return await real(self, method, path, query, body)
        finally:
            now -= 1

    monkeypatch.setattr(ApiCaller, "_send", _send)
    data = (await world.call("list_recordings", studio.token, client_id=studio.client_id, page_size=50)).data
    assert len(data["recordings"]) == 8 and 1 < most <= 4


async def test_the_look_before_suggestions_never_stands_in_the_way(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    recording = await studio.recording()

    def transcript_reads() -> int:
        return sum(path.endswith("/transcript") for _, path in world.inner)

    with monkeypatch.context() as patch:
        _answers(patch, "GET", "/transcript", (429, {}))
        first = (await _on(world, studio, "suggest_clips", recording)).data
    assert not first["already_running"]
    # A run that is open is joined without a look at the transcript.
    second = (await _on(world, studio, "suggest_clips", recording)).data
    assert second["already_running"] and transcript_reads() == 0
    await _on(world, studio, "suggest_clips", await studio.recording())
    assert transcript_reads() == 2


async def test_lists_say_why_they_are_empty(world, studio):
    recording = await studio.recording()

    async def said(tool, **more) -> str:
        data = (await _on(world, studio, tool, recording, **more)).data
        assert data["recordings" if tool == "list_recordings" else "clips"] == []
        return data["next"]

    assert "Page 9 is past the end" in await said("list_recordings", page=9)
    assert "No clips yet" in (first := await said("list_clips")) and "uses one run" in first
    clip = await studio.clip(recording, status="discarded")
    assert "Every clip is discarded" in await said("list_clips")
    assert "No clip is suggested" in await said("list_clips", status="suggested")
    await studio.change(clip.id, status="accepted")
    assert "Page 9 is past the end" in await said("list_clips", page=9)
    assert "No clip is discarded" in await said("list_clips", status="discarded")


async def test_a_recording_with_many_campaigns_says_how_many(world, studio):
    recording = await studio.recording()
    for _ in range(4):
        await studio.clip(recording, campaign_id=await world.campaign(studio.client_id))
    [item] = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data["recordings"]
    assert (len(item["campaigns"]), item["campaign_count"]) == (3, 4)


async def test_the_list_says_when_the_route_leaves_older_recordings_out(world, studio, monkeypatch):
    from app.db.repositories import source_recordings

    assert inspect.signature(source_recordings.list_recordings).parameters["limit"].default == clip_tools.NEWEST_RECORDINGS
    await studio.recording("created")
    data = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data
    assert data["total"] == 1 and "newest" not in data["next"]
    monkeypatch.setattr(clip_tools, "NEWEST_RECORDINGS", 1)
    data = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data
    assert data["total"] == "1 or more" and "Only the newest 1" in data["next"]


# ── Runs ─────────────────────────────────────────────────────────────────────


async def test_a_run_the_person_started_in_between_counts_as_joined(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    for tool, status, route in (
        ("transcribe_recording", "audio_ready", "/transcription"), ("suggest_clips", "transcribed", "/clip-suggestions"),
    ):
        recording = await studio.recording(status)
        first = (await _on(world, studio, tool, recording)).data
        await asyncio.sleep(0.05)
        with monkeypatch.context() as patch:
            # The look before the start saw nothing yet.
            _answers(patch, "GET", route, (200, {"job_id": None, "job_status": None, "word_count": None}))
            second = (await _on(world, studio, tool, recording)).data
        assert (second["job_id"], second["already_running"]) == (first["job_id"], True), tool
        assert "Nothing more was used" in second["next"], tool


async def test_two_starts_at_the_same_moment_are_one_run_and_one_says_that_it_joined(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    for tool, status, route, more in (
        ("transcribe_recording", "audio_ready", "transcription", {"language": "fr"}),
        ("suggest_clips", "transcribed", "clip-suggestions", {}),
    ):
        ids = studio.ids(await studio.recording(status))
        held = world.hold("POST", f"/clients/{studio.client_id}/recordings/{ids['recording_id']}/{route}")
        tasks = [_start(world, studio.token, tool, **ids, **more) for _ in range(2)]
        await asyncio.wait_for(held.reached.wait(), 10)
        await _stays_out(world, tasks[0])
        with monkeypatch.context() as patch:
            patch.setattr(caller, "CALL_TIMEOUT_SECONDS", 0.5)
            reply = await _start(world, studio.token, tool, **ids)
        assert reply.error["code"] == "RECORDING_BUSY" and "started nothing" in reply.error["message"], tool
        held.release()
        first, second = sorted([(await task).data for task in tasks], key=lambda data: data["already_running"])
        assert (first["job_id"], first["already_running"], second["already_running"]) == (second["job_id"], False, True), tool
        assert "Nothing more was used" in second["next"] and "Nothing more" not in first["next"], tool
        assert ("language you gave was not used" in second["next"]) == bool(more)


async def test_a_language_is_named_when_it_was_not_used_or_was_the_problem(world, studio, workers, monkeypatch):
    fakes = real_workers(world, monkeypatch)
    recording = await studio.recording("audio_ready")
    refused = TranscriptionProviderError("provider_rejected", "no", retryable=False)
    fakes.transcriber.failure = refused
    started = (await _on(world, studio, "transcribe_recording", recording, language="en")).data
    assert "language" not in started["next"]
    job = await _job(world, studio.token, started, "failed")
    assert "given the language en. First call transcribe_recording again without language" in job["next"]
    [item] = (await world.call("list_recordings", studio.token, client_id=studio.client_id)).data["recordings"]
    assert "without language" in item["needs"]
    # Without a language there is nothing to leave out.
    job = await _job(world, studio.token, (await _on(world, studio, "transcribe_recording", recording)).data, "failed")
    assert "without language" not in job["next"] and studio.url(recording) in job["next"]
    # A run that goes on already has its own language.
    monkeypatch.setattr(router("recordings"), "run_recording_transcription", workers.transcription)
    await _on(world, studio, "transcribe_recording", recording)
    joined = (await _on(world, studio, "transcribe_recording", recording, language="fr")).data
    assert joined["already_running"] and "The language you gave was not used" in joined["next"]


async def test_a_transcription_that_never_began_is_started_anew_at_no_cost(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    recording = await studio.recording("audio_ready")
    first = (await _on(world, studio, "transcribe_recording", recording)).data
    job = (await world.call("get_job", studio.token, job_id=first["job_id"])).data
    assert "Still running" in job["next"]
    async with world.sessions() as s:
        await s.execute(update(Job).where(Job.id == uuid.UUID(first["job_id"])).values(created_at=utcnow() - timedelta(minutes=6)))
        await s.commit()
    job = (await world.call("get_job", studio.token, job_id=first["job_id"])).data
    assert job["status"] == "pending" and "Call transcribe_recording again" in job["next"]
    second = (await _on(world, studio, "transcribe_recording", recording)).data
    assert second["job_id"] != first["job_id"] and not second["already_running"]
    usage = (await world.call("get_clipping_usage", studio.token)).data["transcription_minutes"]
    assert (usage["used"], usage["held_by_running_jobs"]) == (0, 10)


async def test_a_suggestion_run_the_provider_stopped_says_what_it_cost(world, studio, workers, monkeypatch):
    fakes = real_workers(world, monkeypatch)
    fakes.suggester.failure = RuntimeError("secret provider text")
    recording = await studio.recording()
    seen = []
    for _ in range(6):
        job = await _job(world, studio.token, (await _on(world, studio, "suggest_clips", recording)).data, "failed")
        used = (await world.call("get_clipping_usage", studio.token)).data["suggestion_runs"]["used"]
        seen.append(("was not counted" in job["failure"], "uses one run" in job["next"], used))
        assert "secret" not in json.dumps(job) and "suggest_clips" in job["next"] and "create_clip" in job["next"]
    # The first one counts, going on with it is free three times, and what next said comes true each time.
    assert seen == [
        (False, False, 1), (True, False, 1), (True, False, 1), (True, True, 1), (False, False, 2), (True, False, 2),
    ]


async def test_a_full_recording_gets_the_same_step_from_a_run_and_from_a_tool(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    recording = await studio.recording()
    await studio.clip(recording)
    monkeypatch.setattr("app.services.clipping.suggestion_job.MAX_CLIPS_PER_RECORDING", 1)
    monkeypatch.setattr(router("clips"), "MAX_CLIPS_PER_RECORDING", 1)
    job = await _job(world, studio.token, (await _on(world, studio, "suggest_clips", recording)).data, "failed")
    reply = await _on(world, studio, "create_clip", recording)
    assert job["next"] == reply.payload["next"] == clip_tools.CLIP_LIMIT_STEP
    assert "edit_clip" in job["next"] and "create_clip" not in job["next"] and "emove" not in json.dumps(job)


async def test_an_older_run_is_told_by_itself_and_starts_nothing(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    recording = await studio.recording()
    old = await world.add(Job(
        client_id=studio.client_id, user_id=studio.user_id, job_type="clip_suggestion", status="failed",
        created_at=utcnow() - timedelta(hours=1), error_details="timed_out",
        result={"recording_id": str(recording.id), "failure_code": "timed_out", "counted": True},
    ))
    # Its status cannot be read just now: its own reason and step still come.
    with monkeypatch.context() as patch:
        _answers(patch, "GET", "/clip-suggestions", (500, {}))
        job = (await world.call("get_job", studio.token, job_id=old.id)).data
    assert "took too long" in job["failure"] and "suggest_clips" in job["next"]
    newer = await _job(world, studio.token, (await _on(world, studio, "suggest_clips", recording)).data)
    job = (await world.call("get_job", studio.token, job_id=old.id, wait_seconds=20)).data
    assert "took too long" in job["failure"] and "clips_to_review" not in job
    assert f"call get_job with job_id {newer['id']}" in job["next"] and "suggest_clips" not in job["next"]


async def test_an_older_run_does_not_say_that_the_newer_one_worked(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch).transcriber.failure = TranscriptionProviderError("provider_rejected", "no", retryable=False)
    recording = await studio.recording("audio_ready")
    first, second = [
        await _job(world, studio.token, (await _on(world, studio, "transcribe_recording", recording)).data, "failed") for _ in range(2)
    ]
    job = (await world.call("get_job", studio.token, job_id=first["id"])).data
    assert f"call get_job with job_id {second['id']}" in job["next"] and "get_transcript" not in job["next"]


# ── Usage ────────────────────────────────────────────────────────────────────


async def test_the_usage_of_a_plan_that_gives_nothing(world, studio, monkeypatch):
    async with world.sessions() as s:
        await s.execute(update(Subscription).where(Subscription.user_id == studio.user_id).values(status="canceled"))
        await s.commit()
    data = (await world.call("get_clipping_usage", studio.token)).data
    assert "subscription is not active" in data["next"] and "/account#choose-plan" in data["next"]
    assert "resets_on" not in data and "make and edit clips" in data["next"]

    async def _unknown(*_):
        return "unverified"

    monkeypatch.setattr("app.services.subscription_service.get_clipping_tier", _unknown)
    data = (await world.call("get_clipping_usage", studio.token)).data
    assert "could not be checked" in data["next"] and "choose a plan" not in data["next"] and "resets_on" not in data


@pytest.mark.parametrize("used, says, silent", [
    ({"seconds": 2400 * 60}, "transcription minutes are used up. suggest_clips still works", "runs are used up"),
    ({"runs": 80}, "runs are used up. You can still make clips yourself", "minutes are used up"),
    ({"seconds": 2400 * 60, "runs": 80}, "minutes are used up", "list_recordings"),
])
async def test_the_usage_names_what_is_used_up(world, studio, used, says, silent):
    await studio.use_up(**used)
    data = (await world.call("get_clipping_usage", studio.token)).data
    assert says in data["next"] and silent not in data["next"] and data["resets_on"]


async def test_the_usage_of_a_plan_without_limits(world, studio, monkeypatch):
    _answers(monkeypatch, "GET", "/clipping/usage", (200, {
        "plan": "agency", "plan_label": "Agency", "max_recording_seconds": 7200, "resets_on": "2027-01-01",
        "transcription": {"limit_seconds": None, "used_seconds": 90, "reserved_seconds": 0, "remaining_seconds": None},
        "suggestions": {"limit_runs": None, "used_runs": 3, "remaining_runs": None},
    }))
    data = (await world.call("get_clipping_usage", studio.token)).data
    assert data["transcription_minutes"] == {"limit": "unlimited", "used": 1.5, "held_by_running_jobs": 0, "left": "unlimited"}
    assert data["suggestion_runs"] == {"limit": "unlimited", "used": 3, "left": "unlimited"}


def test_a_recording_that_does_not_fit_never_looks_as_if_it_does():
    pick = random.Random(35)
    for _ in range(20_000):
        left = round(pick.uniform(0, 9000), 3)
        length = max(0.0, round(left + pick.uniform(-3, 3), 3))
        fits = clip_tools._minutes_up(length) <= clip_tools._minutes_down(left)
        assert not (fits and length > left), (length, left)
        assert fits or length > left - 1.2, (length, left)
    assert all(clip_tools._minutes_up(n * 60.0) == clip_tools._minutes_down(n * 60.0) == n for n in range(3000))


# ── Refusals and their steps ─────────────────────────────────────────────────

_CHOOSE_PLAN = "/account#choose-plan"
_REFUSALS = [
    ("CLIENT_NOT_FOUND", "list_recordings", "GET", "/recordings", "list_clients"),
    ("RECORDING_NOT_FOUND", "get_transcript", "GET", "/transcript", "list_recordings"),
    ("CLIP_NOT_FOUND", "edit_clip", "PATCH", "", "list_clips"),
    ("TRANSCRIPT_NOT_FOUND", "get_transcript", "GET", "/transcript", "transcribe_recording, which uses the plan's minutes"),
    ("TRANSCRIPT_NOT_READY", "create_clip", "POST", "/clips", "transcribe_recording, which uses the plan's minutes"),
    ("ALREADY_TRANSCRIBED", "transcribe_recording", "POST", "/transcription", "suggest_clips, which uses one run"),
    ("AUDIO_NOT_READY", "transcribe_recording", "POST", "/transcription", "choose that file again"),
    ("TRANSCRIPTION_LIMIT", "transcribe_recording", "POST", "/transcription", _CHOOSE_PLAN),
    ("TRANSCRIPTION_UNAVAILABLE", "transcribe_recording", "POST", "/transcription", "nothing was used. Wait"),
    ("SUGGESTION_LIMIT", "suggest_clips", "POST", "/clip-suggestions", _CHOOSE_PLAN),
    ("SUGGESTION_LIMIT", "suggest_clips", "POST", "/clip-suggestions", "create_clip. That uses no run"),
    ("TRANSCRIPT_TOO_LONG", "suggest_clips", "POST", "/clip-suggestions", "create_clip. That uses no run"),
    ("SUGGESTIONS_UNAVAILABLE", "suggest_clips", "POST", "/clip-suggestions", "create_clip. That uses no run"),
    ("RANGE_NO_WORDS", "create_clip", "POST", "/clips", "get_transcript, 15 to 90 seconds apart"),
    ("CLIP_TOO_SHORT", "edit_clip", "PUT", "/range", "get_transcript, 15 to 90 seconds apart"),
    ("CLIP_TOO_LONG", "edit_clip", "PUT", "/range", "get_transcript, 15 to 90 seconds apart"),
    ("INVALID_RANGE", "edit_clip", "PUT", "/range", "end after the start"),
    ("TITLE_REQUIRED", "edit_clip", "PATCH", "", "title with letters"),
    ("CLIP_LIMIT", "create_clip", "POST", "/clips", "status discarded"),
    ("CLIP_DISCARDED", "set_clip_captions", "PUT", "/captions", "restore first"),
    ("CLEANUP_TOO_SHORT", "set_clip_pause_cleanup", "PUT", "/pause-cleanup", "Nothing was changed. Give the clip more time"),
    ("CLEANUP_TOO_SHORT", "edit_clip", "PUT", "/range", "longer threshold_seconds (3 is the most) or with enabled false"),
    ("CLEANUP_FAILED", "set_clip_pause_cleanup", "PUT", "/pause-cleanup", "Leave pause cleanup off"),
    ("CLEANUP_NO_WORDS", "set_clip_pause_cleanup", "PUT", "/pause-cleanup", "Leave pause cleanup off"),
    ("CLEANUP_FAILED", "edit_clip", "PUT", "/range", "set_clip_pause_cleanup with enabled false"),
    ("CAPTION_WORD_OUT_OF_RANGE", "set_clip_captions", "PUT", "/captions", "The clip changed meanwhile. Call this again."),
    ("CLIP_NOT_EXPORTED", "create_campaign_from_clip", "POST", "/campaign", "Chrome or Edge"),
    ("EXPORT_STALE", "create_campaign_from_clip", "POST", "/campaign", "Chrome or Edge"),
    ("EXPORT_MISSING", "create_campaign_from_clip", "POST", "/campaign", "Chrome or Edge"),
    ("CLIP_ALREADY_IN_CAMPAIGN", "create_campaign_from_clip", "POST", "/campaign", "No second one was made"),
    ("STORAGE_UNAVAILABLE", "create_campaign_from_clip", "POST", "/campaign", "No Campaign was made"),
]


@pytest.mark.parametrize("code, tool, method, ending, says", _REFUSALS)
async def test_each_refusal_has_its_step(world, studio, workers, monkeypatch, code, tool, method, ending, says):
    recording = await studio.recording("audio_ready" if tool == "transcribe_recording" else "transcribed")
    clip = await studio.clip(recording)
    _answers(monkeypatch, method, ending, _refusal(code, "The route's own words."))
    reply = await _on(world, studio, tool, recording, clip, **({"end_seconds": 60} if ending == "/range" else {}))
    assert reply.error["code"] == code and "The route's own words." in reply.error["message"]
    assert says in reply.payload["next"] and "None" not in reply.payload["next"] and "{" not in reply.payload["next"]
    if tool == "set_clip_pause_cleanup":  # the same call again would be refused again
        assert "try again" not in reply.payload["next"]
    if "Chrome or Edge" in reply.payload["next"]:
        assert studio.url(recording, clip if tool == "create_campaign_from_clip" else None) in reply.payload["next"]


def test_every_step_is_for_a_code_the_routes_have_and_is_tested():
    backend = Path(clip_tools.__file__).resolve().parents[2]
    source = "".join(p.read_text(encoding="utf-8") for place in ("routers", "services") for p in (backend / place).rglob("*.py"))
    assert [code for code in clip_tools._STEPS if f'"{code}"' not in source] == []
    assert {code for code, *_ in _REFUSALS} == set(clip_tools._STEPS)


async def test_a_plan_that_could_not_be_checked_is_not_a_plan_that_is_used_up(world, studio, workers, monkeypatch):
    for tool, status, route, code in (
        ("transcribe_recording", "audio_ready", "/transcription", "TRANSCRIPTION_LIMIT"),
        ("suggest_clips", "transcribed", "/clip-suggestions", "SUGGESTION_LIMIT"),
    ):
        _answers(monkeypatch, "POST", route, _refusal(code, detail={"plan": "unverified", "upgrade_url": "/x"}))
        reply = await _on(world, studio, tool, await studio.recording(status))
        assert "Wait a few minutes" in reply.payload["next"] and _CHOOSE_PLAN not in reply.payload["next"], tool


@pytest.mark.parametrize("tool, method, ending, says", [
    ("transcribe_recording", "POST", "/transcription", "you get that same job and nothing is used twice"),
    ("suggest_clips", "POST", "/clip-suggestions", "Call list_clips first. If there are new suggestions, the run is done"),
    ("create_clip", "POST", "/clips", "Call list_clips before you call this again"),
    ("edit_clip", "PATCH", "", "It may be saved. Call list_clips"),
    ("set_clip_status", "POST", "/accept", "It may be saved. Call list_clips"),
    ("set_clip_captions", "PUT", "/captions", "It may be saved. Call list_clips"),
    ("set_clip_pause_cleanup", "PUT", "/pause-cleanup", "It may be saved. Call list_clips"),
    ("create_campaign_from_clip", "POST", "/campaign", "If the clip has a campaign_id, the Campaign was made"),
])
async def test_a_change_without_an_answer_says_how_to_look(world, studio, workers, monkeypatch, tool, method, ending, says):
    recording = await studio.recording("audio_ready" if tool == "transcribe_recording" else "transcribed")
    clip = await studio.clip(recording)
    _answers(monkeypatch, method, ending, TimeoutError)
    reply = await _on(world, studio, tool, recording, clip)
    assert reply.error["code"] == "STILL_WORKING" and says in reply.payload["next"]
    # A suggestion run that is done does not stop a second one, and that one is paid.
    assert ("used twice" in reply.payload["next"]) == (tool == "transcribe_recording")
    assert ("uses one more run" in reply.payload["next"]) == (tool == "suggest_clips")


@pytest.mark.parametrize("answer, code, says, again", [
    (_refusal("TITLE_REQUIRED"), "TITLE_REQUIRED", "Give a title with letters", True),
    (_refusal("CLIP_DISCARDED"), "CLIP_DISCARDED", "restore first. Call edit_clip again with only the title", True),
    (_refusal("CLIP_NOT_FOUND", status=404), "CLIP_NOT_FOUND", "Call list_clips", False),
    (TimeoutError, "STILL_WORKING", "Call edit_clip again with only the title", True),
])
async def test_a_half_saved_edit_says_what_is_left_to_do(world, studio, monkeypatch, answer, code, says, again):
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    _answers(monkeypatch, "PATCH", "", answer)
    reply = await _on(world, studio, "edit_clip", recording, clip, end_seconds=60)
    row = await world.load(Clip, clip.id)
    assert row.end_seconds > clip.end_seconds and reply.error["code"] == code
    assert f"{clip_tools._seconds(row.end_seconds)}), but the title " in reply.error["message"]
    assert ("may not be" in reply.error["message"]) == (answer is TimeoutError)
    assert says in reply.payload["next"] and ("edit_clip again" in reply.payload["next"]) == again
    # The new times made the video old, whatever became of the title.
    assert (studio.url(recording, clip) in reply.payload["next"]) == again


async def test_a_half_saved_edit_of_a_clip_in_a_campaign_asks_for_no_export(world, studio):
    campaign_id = await world.campaign(studio.client_id)
    clip = await studio.clip(recording := await studio.recording(), campaign_id=campaign_id)
    await studio.export(clip.id)
    reply = await _on(world, studio, "edit_clip", recording, clip, end_seconds=60, title="\U0001f389")
    assert reply.error["code"] == "TITLE_REQUIRED" and "Call edit_clip again with only the title" in reply.payload["next"]
    assert "keeps the video it was made with" in reply.payload["next"] and str(campaign_id) in reply.payload["next"]
    assert "Ask the person" not in reply.payload["next"] and "create_campaign_from_clip" not in reply.payload["next"]


async def test_a_campaign_from_a_clip_counts_toward_the_plan(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)

    async def plan(**values) -> int:
        async with world.sessions() as s:
            if values:
                await s.execute(update(Subscription).where(Subscription.user_id == studio.user_id).values(**values))
                await s.commit()
            return (await s.execute(select(Subscription.campaigns_used).where(Subscription.user_id == studio.user_id))).scalar()

    recording = await studio.recording()
    first, second = await studio.clip(recording), await studio.clip(recording)
    for clip in (first, second):
        await studio.export(clip.id)
    before = await plan(plan_tier="starter", campaigns_used=0)
    assert (await _on(world, studio, "create_campaign_from_clip", recording, first)).data["campaign_id"]
    assert (before, await plan()) == (0, 1)
    await plan(campaigns_used=10_000)
    reply = await _on(world, studio, "create_campaign_from_clip", recording, second)
    assert reply.error["code"] == "CAMPAIGN_LIMIT_EXCEEDED" and "next" not in reply.payload
    assert clip_tools.app_url(_CHOOSE_PLAN) in reply.error["message"] and "upgrade_url" not in reply.error["detail"]
    assert len(await _all(world, Campaign, client_id=studio.client_id)) == 1


async def test_the_log_names_the_clip_or_the_recording(world, studio, workers, caplog):
    caplog.set_level("INFO")
    clip = await studio.clip(recording := await studio.recording())
    await _on(world, studio, "edit_clip", recording, clip)
    assert f"tool=edit_clip target=clip:{clip.id}" in caplog.text
    made = (await _on(world, studio, "create_clip", recording)).data
    assert f"tool=create_clip target=id:{made['id']}" in caplog.text
    await _on(world, studio, "create_clip", recording, end_seconds=400)
    assert f"tool=create_clip target=recording:{recording.id} outcome=CLIP_TOO_LONG" in caplog.text
    waiting = await studio.recording("audio_ready")
    await _on(world, studio, "transcribe_recording", waiting)
    assert f"tool=transcribe_recording target=recording:{waiting.id}" in caplog.text


# ── One change at a time ─────────────────────────────────────────────────────


async def test_changes_of_one_clip_take_turns(world, studio, monkeypatch):
    recording = await studio.recording()
    clip, free = await studio.clip(recording), await studio.clip(recording)
    held = world.hold("PUT", f"/clients/{studio.client_id}/recordings/{recording.id}/clips/{clip.id}/captions")
    first = _start(world, studio.token, "set_clip_captions", **studio.ids(recording, clip), enabled=True, style="boxed")
    await asyncio.wait_for(held.reached.wait(), 10)
    waiting = [
        _start(world, studio.token, tool, **studio.ids(recording, clip), **more) for tool, more in (
            ("set_clip_captions", {"enabled": True, "size": "small"}), ("edit_clip", {"title": "New"}),
            ("set_clip_pause_cleanup", {"enabled": True}), ("set_clip_status", {"action": "keep"}),
        )
    ]
    for task in waiting:
        await _stays_out(world, task)
    # Another clip does not wait.
    other = _start(world, studio.token, "edit_clip", **studio.ids(recording, free), title="Free")
    assert (await asyncio.wait_for(other, 10)).data["title"] == "Free"
    with monkeypatch.context() as patch:
        patch.setattr(caller, "CALL_TIMEOUT_SECONDS", 0.5)
        reply = await _start(world, studio.token, "edit_clip", **studio.ids(recording, clip), title="Late")
    assert reply.error["code"] == "CLIP_BUSY" and "Nothing was changed" in reply.error["message"]
    assert "list_clips" in reply.payload["next"]
    held.release()
    assert (await first).data
    assert all([(await task).data for task in waiting])
    # Nothing of the first change is lost to the one that read after it.
    row = await world.load(Clip, clip.id)
    assert (row.captions["style"], row.captions["size"], row.title) == ("boxed", "small", "New")


# ── Rejecting a Campaign that cannot be written again ────────────────────────


async def test_rejecting_a_clip_campaign_does_not_offer_to_write_it_again(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    made = (await _on(world, studio, "create_campaign_from_clip", recording, clip)).data
    await _job(world, studio.token, made)
    campaign = {"campaign_id": made["campaign_id"]}
    rejected = (await world.call("reject_campaign", studio.token, **campaign)).data
    looked = (await world.call("get_campaign", studio.token, **campaign)).data
    for data in (rejected, looked):
        assert "cannot be written again" in data["next"] and "create_clip" in data["next"]
        assert "regenerate" not in data["next"]
    # So it is: the route refuses, and the clip stays with that Campaign. A new clip with the same times works.
    assert (await world.call("regenerate_campaign", studio.token, **campaign)).error["code"]
    assert (await _on(world, studio, "create_campaign_from_clip", recording, clip)).error["code"] == "CLIP_ALREADY_IN_CAMPAIGN"
    again = (await _on(
        world, studio, "create_clip", recording, start_seconds=clip.start_seconds, end_seconds=clip.end_seconds,
    )).data
    await studio.export(again["id"])
    assert (await _on(world, studio, "create_campaign_from_clip", recording, again["id"])).data["campaign_id"]


async def test_rejecting_other_campaigns(world, studio):
    media = await world.campaign(studio.client_id, origin={"type": "media"})
    for tool in ("reject_campaign", "get_campaign"):
        data = (await world.call(tool, studio.token, campaign_id=media)).data
        assert "create_media_campaign" in data["next"] and "regenerate" not in data["next"]
    data = (await world.call("reject_campaign", studio.token, campaign_id=await world.campaign(studio.client_id))).data
    assert "regenerate_campaign" in data["next"]



def _open_runs(world, workers, monkeypatch):
    """A transcriber and a suggester are there, but no worker comes: a run stays as it was started."""
    fakes = real_workers(world, monkeypatch)
    monkeypatch.setattr(router("recordings"), "run_recording_transcription", workers.transcription)
    monkeypatch.setattr(router("clips"), "run_clip_suggestions", workers.suggestions)
    return fakes


async def test_a_second_start_joins_the_run_and_uses_nothing_more(world, studio, workers, monkeypatch):
    fakes = _open_runs(world, workers, monkeypatch)
    for tool, status, worker in (
        ("transcribe_recording", "audio_ready", workers.transcription), ("suggest_clips", "transcribed", workers.suggestions),
    ):
        ids = studio.ids(await studio.recording(status))
        first = (await world.call(tool, studio.token, **ids)).data
        second = (await world.call(tool, studio.token, **ids)).data
        assert (first["already_running"], second["already_running"]) == (False, True), tool
        assert first["job_id"] == second["job_id"] and "Nothing more was used" in second["next"]
        worker.assert_awaited_once()
    usage = (await world.call("get_clipping_usage", studio.token)).data
    assert usage["suggestion_runs"]["used"] == 1 and usage["transcription_minutes"]["held_by_running_jobs"] == 10.0
    assert fakes.suggester.prompts == 0


@pytest.mark.parametrize("tool, status, used, code, left", [
    ("transcribe_recording", "audio_ready", {"seconds": 2400 * 60 - 301}, "TRANSCRIPTION_LIMIT", "5 minutes left"),
    ("suggest_clips", "transcribed", {"runs": 80}, "SUGGESTION_LIMIT", "80 of the 80"),
])
async def test_a_used_up_plan_says_what_is_left_and_when_it_starts_again(
    world, studio, workers, monkeypatch, tool, status, used, code, left,
):
    real_workers(world, monkeypatch)
    recording = await studio.recording(status)
    await studio.use_up(**used)
    reply = await world.call(tool, studio.token, **studio.ids(recording))
    assert reply.error["code"] == code and left in reply.error["message"] and "reset" in reply.error["message"]
    assert reply.error["detail"]["resets_on"] and "upgrade_url" not in reply.error["detail"]
    assert "nothing was used" in reply.payload["next"] and clip_tools.app_url("/account#choose-plan") in reply.payload["next"]
    assert ("create_clip" in reply.payload["next"]) == (tool == "suggest_clips")
    assert await _all(world, Job, client_id=studio.client_id) == []
    totals = [r.seconds for r in await _all(world, TranscriptionUsage, user_id=studio.user_id)]
    totals += [r.runs for r in await _all(world, ClipSuggestionUsage, user_id=studio.user_id)]
    assert totals == list(used.values())
    usage = (await world.call("get_clipping_usage", studio.token)).data
    assert usage["resets_on"] == reply.error["detail"]["resets_on"]
    assert usage["transcription_minutes"]["left"] == (5.01 if "seconds" in used else 2400.0)
    assert usage["suggestion_runs"]["left"] == (0 if "runs" in used else 80)
    assert ("choose a plan" in usage["next"]) == ("runs" in used)


async def test_a_failed_run_says_why_and_what_to_do(world, studio, workers, monkeypatch):
    fakes = real_workers(world, monkeypatch)
    recording = await studio.recording("audio_ready")
    ids = studio.ids(recording)

    async def ended(tool) -> dict:
        job = await _job(world, studio.token, (await world.call(tool, studio.token, **ids)).data, "failed")
        assert job["recording_id"] == str(recording.id)
        assert "windows" not in job and "result" not in job
        return job

    fakes.transcriber.failure = TranscriptionProviderError("provider_rejected", "secret provider text", retryable=False)
    job = await ended("transcribe_recording")
    assert "could not read this audio" in job["failure"] and studio.url(recording) in job["next"]
    assert "secret" not in json.dumps(job)
    assert (await world.call("get_clipping_usage", studio.token)).data["transcription_minutes"]["used"] == 0
    fakes.transcriber.failure = None
    await _job(world, studio.token, (await world.call("transcribe_recording", studio.token, **ids)).data)

    fakes.suggester.empty = True
    job = await ended("suggest_clips")
    assert "No moment in this recording" in job["failure"] and "not counted" in job["failure"]
    assert "create_clip" in job["next"] and "suggest_clips" not in job["next"]


async def test_get_job_shows_how_far_a_run_is_and_ends_one_whose_worker_is_gone(world, studio, workers, monkeypatch):
    _open_runs(world, workers, monkeypatch)
    recording = await studio.recording("audio_ready", 1500.0)
    started = (await world.call("transcribe_recording", studio.token, **studio.ids(recording))).data
    job = (await world.call("get_job", studio.token, job_id=started["job_id"])).data
    assert (job["status"], job["progress"]) == ("pending", "0 of 3 parts done") and "Still running" in job["next"]
    async with world.sessions() as s:
        await s.execute(update(type(recording)).where(type(recording).id == recording.id).values(
            updated_at=utcnow() - timedelta(days=1),
        ))
        await s.commit()
    job = (await world.call("get_job", studio.token, job_id=started["job_id"])).data
    assert job["status"] == "failed" and "Try again" in job["failure"] and "transcribe_recording" in job["next"]
    assert job["completed_at"]


async def test_a_failed_post_text_can_be_written_again(world, studio, workers, monkeypatch):
    fakes = real_workers(world, monkeypatch)
    fakes.writer_fails = True
    monkeypatch.setattr("app.services.generation.asyncio.sleep", AsyncMock())
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    made = (await world.call(
        "create_campaign_from_clip", studio.token, **studio.ids(recording, clip), platforms=["linkedin"],
    )).data
    job = (await world.call("get_job", studio.token, job_id=made["job_id"], wait_seconds=20)).data
    assert job["status"] == "failed" and "post text" in job["failure"]
    assert "write_media_post_text" in job["next"] and made["campaign_id"] in job["next"]


# ── The transcript ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("punctuated", [True, False])
async def test_two_hours_are_a_few_pages_and_every_time_makes_a_clip(world, studio, punctuated):
    seconds = 7200.0
    recording = await studio.recording(seconds=seconds, punctuated=punctuated)
    ids = studio.ids(recording)
    pages, lines, more = 0, [], {}
    for _ in range(10):
        reply = await world.call("get_transcript", studio.token, **ids, **more)
        pages += 1
        assert len(reply.result["content"][0]["text"]) < 30_000
        lines += _lines(reply.data)
        found = re.search(r"start_seconds ([\d.]+)", reply.data["next"])
        if not found:
            break
        more = {"start_seconds": float(found[1])}
    assert pages <= 6 and "create_clip" in reply.data["next"]

    talk = stored(seconds, punctuated=punctuated)
    # Every word once, in order.
    assert " ".join(text for _, _, text in lines).split() == [w for t in talk.text for w in t.split()]
    assert all(end - start <= 20.0 for start, end, _ in lines)
    # Every start with a later end, and every end with an earlier start, with exactly the words that were read.
    def makes(first: int, last: int) -> None:
        start, end = snap_and_bound(talk, lines[first][0], lines[last][1])
        assert start == lines[first][0] and 0 <= round(lines[last][1] - end, 6) <= 0.001
        lo, hi = talk.word_range(lines[first][0], lines[last][1])
        assert " ".join(talk.text[lo:hi]) == " ".join(text for _, _, text in lines[first:last + 1])

    assert sum(end == talk.ends[-1] or round(end - 0.001, 3) in talk.ends for _, end, _ in lines) > 10  # words without a length
    starts, ends = [s for s, _, _ in lines], [e for _, e, _ in lines]
    for i, start in enumerate(starts):
        later = [n for n, e in enumerate(ends[i:i + 12], i) if 15.01 <= e - start <= 90]
        if start < seconds - 60:
            makes(i, later[0])
    for i, end in enumerate(ends):
        earlier = [n for n in range(max(0, i - 12), i + 1) if 15.01 <= end - starts[n] <= 90]
        if end > 60:
            makes(earlier[0], i)
    for i in (0, len(lines) // 2, len(lines) - 5):
        clip = (await world.call("create_clip", studio.token, **ids, start_seconds=starts[i], end_seconds=ends[i + 3])).data
        assert clip["start_seconds"] == starts[i] and 0 <= round(ends[i + 3] - clip["end_seconds"], 6) <= 0.001


async def test_a_short_range_has_a_line_for_each_sentence(world, studio):
    ids = studio.ids(await studio.recording(seconds=1200.0))

    async def read(**more) -> dict:
        return (await world.call("get_transcript", studio.token, **ids, **more)).data

    wide = _lines(await read())
    data = await read(start_seconds=wide[1][0], end_seconds=wide[4][1])
    close = _lines(data)
    assert (close[0][0], close[-1][1]) == (wide[1][0], wide[4][1]) and len(close) > 4
    assert all(text in SENTENCES for _, _, text in close) and "cut" not in json.dumps(data["lines"])
    assert "sentence it stops in" not in data["next"]
    # A range that ends inside a sentence says so on that line, and where the sentence ends.
    data = await read(start_seconds=wide[1][0], end_seconds=wide[4][1] - 1)
    assert [" cut] " in line for line in data["lines"]] == [False] * (len(data["lines"]) - 1) + [True]
    assert f"ends at {clip_tools._seconds(wide[4][1])}." in data["next"]
    # Every page of a long range stays inside it.
    last_end = wide[-3][1]
    assert _lines(await read(start_seconds=0, end_seconds=last_end))[-1][1] == last_end


def _page(words, *, first=7, of=None, segments=()):
    """A page of a transcript as the route answers it: (start, end, text) for each word."""
    listed = [{"i": first + n, "start": s, "end": e, "raw": text, "text": text} for n, (s, e, text) in enumerate(words)]
    return {
        "words": listed, "segments": [{"start": 0.0, "end": 0.0, "text": "", "first_word": n} for n in segments],
        "word_count": first + len(words) if of is None else of,
    }


@pytest.mark.parametrize("by_sentence", [True, False])
def test_a_slow_long_sentence_and_a_silence_are_split(by_sentence):
    """A minute without a sentence end still gives times close enough to choose from."""
    lines, _ = clip_tools._split(_page([(n * 1.5, n * 1.5 + 0.8, f"w{n}") for n in range(40)], segments=[7]), by_sentence)
    assert len(lines) >= 3 and all(line.end - line.start <= 20 for line in lines)
    assert " ".join(line.text for line in lines) == " ".join(f"w{n}" for n in range(40))
    assert [line.whole for line in lines] == [False] * (len(lines) - 1) + [True]
    lines, _ = clip_tools._split(_page([(s, s + 0.8, "w") for s in (0.0, 1.0, 9.0, 10.0)]), by_sentence)
    assert [(line.text, line.whole) for line in lines] == [("w w", False), ("w w", True)]


def test_a_sentence_that_ends_with_the_page_is_not_cut():
    """The page stops in a long silence: the recording goes on, and the sentence does not."""
    for last, whole in (("done.", True), ("done", False)):
        lines, goes_on = clip_tools._split(_page([(20.0, 20.4, "All"), (20.5, 20.9, last)], of=400), True, until=30.0)
        assert [line.whole for line in lines] == [whole] and goes_on is None


async def test_a_range_that_ends_in_a_long_silence_has_no_cut_line(world, studio):
    recording = await studio.said([(0.0, 0.4, "Well"), (20.0, 20.4, "All"), (20.5, 20.9, "done."), (90.0, 90.5, "Next.")])
    data = (await _on(world, studio, "get_transcript", recording, start_seconds=10, end_seconds=30)).data
    assert data["lines"] == ["[20-20.9] All done."]


def test_a_line_that_gets_too_long_ends_with_the_sentence_before():
    """Seven seconds, then a sentence of eighteen: the second one fits on a line of its own."""
    words = [(float(n), n + 0.9, "One" if n == 0 else "end." if n in (6, 24) else "Next" if n == 7 else "word") for n in range(25)]
    lines, _ = clip_tools._split(_page(words), by_sentence=False)
    assert [(line.start, line.end, line.whole) for line in lines] == [(0.0, 6.9, True), (7.0, 24.9, True)]


def test_only_the_segments_of_a_page_say_where_it_can_be_split():
    """No sign ends a sentence here, so the segments do. One began before the page, and one comes after it."""
    words = [(n * 0.3, n * 0.3 + 0.2, "word") for n in range(60)]
    lines, _ = clip_tools._split(_page(words, first=100, of=400, segments=[90, 120, 140, 300]), by_sentence=True)
    assert [len(line.text.split()) for line in lines] == [20, 20, 20]
    assert [line.whole for line in lines] == [True, True, False]  # the last one goes on after the page


def test_a_word_without_a_length_stays_on_its_line():
    """``word_range`` takes the words that start before the end, so its own start is too early an end."""
    def words(*times):
        return StoredTranscript([s for s, _, _ in times], [e for _, e, _ in times], [], [t for _, _, t in times], [])

    # The next word starts later: a moment more takes the last word in, and no other.
    said = [(0.0, 0.5, "It"), (0.5, 0.5, "worked."), (0.9, 1.4, "Then")]
    lines, _ = clip_tools._split(_page(said), by_sentence=True)
    assert [(line.start, line.end, line.text) for line in lines] == [(0.0, 0.501, "It worked."), (0.9, 1.4, "Then")]
    assert words(*said).word_range(0.0, 0.501) == (0, 2)
    # It starts at the same moment: no time lies between the two, so they stay together.
    said[2] = (0.5, 1.4, "Then")
    lines, _ = clip_tools._split(_page(said), by_sentence=True)
    assert [(line.start, line.end, line.text) for line in lines] == [(0.0, 1.4, "It worked. Then")]


@pytest.mark.parametrize("said, line", [
    (["今", "天", "我", "们", "说", "。"], "今天我们说。"), (["パン", "を", "焼く"], "パンを焼く"),
    (["ขนม", "ปัง"], "ขนมปัง"), (["ເຂົ້າ", "ຈີ່"], "ເຂົ້າຈີ່"), (["នំ", "បុ័ង"], "នំបុ័ង"), (["ပေါင်", "မုန့်"], "ပေါင်မုန့်"),
    (["우리는", "빵을", "굽습니다."], "우리는 빵을 굽습니다."), (["我们", "love", "bread", "面包"], "我们 love bread 面包"),
])
def test_words_are_joined_as_their_script_writes_them(said, line):
    [found], _ = clip_tools._split(_page([(n * 1.0, n + 0.9, text) for n, text in enumerate(said)]), by_sentence=False)
    assert found.text == line


@pytest.mark.parametrize("said, text", [
    (["今", "天", "我", "们", "说"], "今天我们说"), (["ขนม", "ปัง", "สด"], "ขนมปังสด"), (["우리는", "빵을"], "우리는 빵을"),
    (["We", "sell", "面", "包", "today"], "We sell 面包 today"),
])
async def test_titles_and_the_source_of_posts_are_joined_as_their_script_writes_them(world, studio, said, text):
    from app.services.clipping.clip_campaign import clip_source_text

    recording = await studio.said([(n * 5.0, n * 5.0 + 4.5, word) for n, word in enumerate(said)])
    data = (await _on(world, studio, "create_clip", recording, start_seconds=0, end_seconds=len(said) * 5)).data if len(said) > 3 else None
    clip = await studio.clip(recording, start_seconds=0.0, end_seconds=len(said) * 5.0, title="T")
    assert data is None or data["title"] == text
    async with world.sessions() as s:
        assert f"Clip transcript: {text}" in await clip_source_text(s, clip)


def test_other_scripts_are_joined_exactly_as_before():
    pick = random.Random(35)
    words = ["We", "sold", "", " ", "a.", "café", "Über", "빵을", "है।", "جيد؟", "\U0001f389", "it's", "-", "5%"]
    for _ in range(2000):
        said = [pick.choice(words) for _ in range(pick.randrange(12))]
        assert join_words(said) == " ".join(said)


@pytest.mark.parametrize("last", ["है।", "॥", "جيد؟", "ہے۔", "៕។", "သည်။", "です。", "ﾃﾞｽ｡", "です．", "end.", "end!"])
def test_a_sentence_ends_with_the_sign_of_its_script(last):
    lines, _ = clip_tools._split(_page([(0.0, 0.5, "word"), (0.6, 1.0, last), (1.1, 1.5, "word"), (1.6, 2.0, last)]), True)
    assert [line.whole for line in lines] == [True, True]


async def test_a_long_range_keeps_its_end_from_page_to_page(world, studio, monkeypatch):
    monkeypatch.setattr(clip_tools, "_PAGE_WORDS", 300)
    ids = studio.ids(await studio.recording())
    data = (await world.call("get_transcript", studio.token, **ids, end_seconds=400)).data
    found = re.search(r"start_seconds ([\d.]+) and end_seconds 400 ", data["next"])
    assert found and float(found[1]) > _lines(data)[-1][1]


async def test_a_page_with_one_line_only_still_says_there_is_more(world, studio, monkeypatch):
    monkeypatch.setattr(clip_tools, "_PAGE_WORDS", 5)
    ids = studio.ids(await studio.recording(seconds=30.0))
    said, more = [], {}
    for _ in range(40):
        data = (await world.call("get_transcript", studio.token, **ids, **more)).data
        said += [w for _, _, text in _lines(data) for w in text.split()]
        found = re.search(r"start_seconds ([\d.]+)", data["next"])
        if not found:
            break
        assert "This is the end" not in data["next"]
        more = {"start_seconds": float(found[1])}
    assert said == [w for w in stored(30.0).text] and "This is the end of the transcript" in data["next"]


async def test_a_range_nobody_speaks_in(world, studio):
    ids = studio.ids(await studio.recording())
    data = (await world.call("get_transcript", studio.token, **ids, start_seconds=599)).data
    assert data["lines"] == [] and "600 seconds long" in data["next"]
    reply = await world.call("get_transcript", studio.token, **ids, start_seconds=50, end_seconds=20)
    assert reply.error["code"] == "INVALID_RANGE" and "after the start" in reply.payload["next"]


# ── Clips ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("start, end, code, said", [
    (10, 14, "CLIP_TOO_SHORT", "at least 15 seconds"), (10, 200, "CLIP_TOO_LONG", "at most 90 seconds"),
    (40, 20, "INVALID_RANGE", "before the end"), (597, 599, "RANGE_NO_WORDS", "no spoken words"),
])
async def test_a_range_that_makes_no_clip(world, studio, start, end, code, said):
    recording = await studio.recording()
    reply = await world.call("create_clip", studio.token, **studio.ids(recording), start_seconds=start, end_seconds=end)
    assert reply.error["code"] == code and said in reply.error["message"] and reply.payload["next"]
    assert await _all(world, Clip, client_id=studio.client_id) == []


async def test_a_new_clip_counts_as_kept_and_takes_its_first_words_as_title(world, studio):
    recording = await studio.recording()
    data = (await world.call("create_clip", studio.token, **studio.ids(recording), start_seconds=0, end_seconds=30)).data
    row = await world.load(Clip, data["id"])
    assert (row.status, row.origin) == ("accepted", "manual") and row.title.startswith("We opened the first")
    assert studio.url(recording, data["id"]) in data["next"] and "Chrome or Edge" in data["next"]


async def test_the_most_clips_a_recording_holds(world, studio, monkeypatch):
    monkeypatch.setattr(router("clips"), "MAX_CLIPS_PER_RECORDING", 1)
    clip = await studio.clip(recording := await studio.recording(), status="discarded")
    ids = studio.ids(recording)
    reply = await world.call("create_clip", studio.token, **ids, start_seconds=0, end_seconds=30)
    assert reply.error["code"] == "CLIP_LIMIT" and "status discarded" in reply.payload["next"]
    [found] = (await world.call("list_clips", studio.token, **ids, status="discarded")).data["clips"]
    assert found["id"] == str(clip.id) and found["needs"] == "Discarded."


async def test_the_list_leaves_out_discarded_clips_and_pages(world, studio):
    recording = await studio.recording()
    kept = await studio.clip(recording, score=50)
    await studio.clip(recording, status="suggested", origin="suggested", score=90)
    await studio.clip(recording, status="discarded", score=99)
    await studio.clip(recording, score=None)  # made by hand: after the ones with a score
    ids = studio.ids(recording)
    data = (await world.call("list_clips", studio.token, **ids, page_size=1)).data
    assert data["counts"] == {"suggested": 1, "accepted": 2, "discarded": 1}
    assert data["total"] == 3 and data["clips"][0]["score"] == 90 and "page 2" in data["next"]
    [second] = (await world.call("list_clips", studio.token, **ids, page=2, page_size=1)).data["clips"]
    assert second["id"] == str(kept.id)


async def test_an_edit_of_one_end_keeps_the_other_and_the_text(world, studio):
    clip = await studio.clip(recording := await studio.recording(), status="suggested", origin="suggested")
    ids = studio.ids(recording, clip)
    data = (await world.call("edit_clip", studio.token, **ids, end_seconds=clip.end_seconds + 10)).data
    assert data["start_seconds"] == clip.start_seconds and data["end_seconds"] > clip.end_seconds
    assert (data["title"], data["hook"], data["status"]) == ("The clock", "Look", "accepted")
    end = data["end_seconds"]
    data = (await world.call("edit_clip", studio.token, **ids, start_seconds=clip.start_seconds + 8)).data
    assert data["end_seconds"] == end and data["start_seconds"] > clip.start_seconds
    data = (await world.call("edit_clip", studio.token, **ids, hook="")).data
    assert "hook" not in data and (await world.load(Clip, clip.id)).hook is None
    reply = await world.call("edit_clip", studio.token, **ids)
    assert reply.error["code"] == "INVALID_INPUT" and writes(world) == []


async def test_a_new_start_keeps_a_last_word_without_a_length(world, studio):
    recording = await studio.recording()
    talk = stored(600.0)
    last = next(i for i, text in enumerate(talk.text) if text == "plan." and talk.starts[i] > 30)
    assert talk.starts[last] == talk.ends[last]
    clip = await studio.clip(recording, start_seconds=talk.starts[last - 60], end_seconds=talk.ends[last])
    data = (await _on(world, studio, "edit_clip", recording, clip, title=None, start_seconds=talk.starts[last - 50])).data
    assert (data["start_seconds"], data["end_seconds"]) == (talk.starts[last - 50], talk.ends[last])
    # With another word right behind it, that one stays out.
    ends = await studio.said([(0.0, 0.5, "One"), (10.0, 10.5, "two"), (20.0, 20.5, "three"), (20.5, 21.0, "four")])
    clip = await studio.clip(ends, start_seconds=0.0, end_seconds=20.5)
    data = (await _on(world, studio, "edit_clip", ends, clip, title=None, start_seconds=0.2)).data
    assert data["end_seconds"] == 20.5


async def test_a_refused_time_saves_nothing_and_a_refused_text_says_what_was_saved(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    ids = studio.ids(recording, clip)
    reply = await world.call("edit_clip", studio.token, **ids, end_seconds=400, title="New")
    assert reply.error["code"] == "CLIP_TOO_LONG"
    row = await world.load(Clip, clip.id)
    assert (row.title, row.end_seconds, row.export_stale) == ("The clock", clip.end_seconds, False)

    reply = await world.call("edit_clip", studio.token, **ids, end_seconds=60, title="\U0001f389", hook="New hook")
    row = await world.load(Clip, clip.id)
    assert reply.error["code"] == "TITLE_REQUIRED" and row.end_seconds > clip.end_seconds and row.hook == "Look"
    assert "new times are saved" in reply.error["message"] and "title and hook not:" in reply.error["message"]
    assert "only the title and hook" in reply.payload["next"] and "out of date" in reply.payload["next"]


async def test_a_change_after_the_export_says_where_to_export_again(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    ids = studio.ids(recording, clip)
    for tool, change in (
        ("edit_clip", {"end_seconds": 60}), ("set_clip_captions", {"enabled": True}),
        ("set_clip_pause_cleanup", {"enabled": True, "threshold_seconds": 0.3}), ("set_clip_pause_cleanup", {"enabled": False}),
    ):
        await studio.export(clip.id)
        data = (await world.call(tool, studio.token, **ids, **change)).data
        assert data["video"] == "out_of_date" and "out of date" in data["next"], tool
        assert studio.url(recording, clip) in data["next"], tool
        reply = await world.call("create_campaign_from_clip", studio.token, **ids, platforms=["linkedin"])
        assert reply.error["code"] == "EXPORT_STALE" and studio.url(recording, clip) in reply.payload["next"]
    await studio.export(clip.id)
    # The same values again change nothing, so the export stays good.
    row = await world.load(Clip, clip.id)
    for tool, same in (
        ("edit_clip", {"start_seconds": row.start_seconds, "end_seconds": row.end_seconds, "title": row.title}),
        ("set_clip_captions", {"enabled": True}), ("set_clip_pause_cleanup", {"enabled": False}),
    ):
        assert (await world.call(tool, studio.token, **ids, **same)).data["video"] == "ready", tool
    data = (await world.call("edit_clip", studio.token, **ids, title="Only the title")).data
    assert data["video"] == "ready" and "create_campaign_from_clip" in data["next"]
    assert await _all(world, Campaign, client_id=studio.client_id) == []


@pytest.mark.parametrize("state, stale, video, said", [
    ("exporting", False, "exporting", "exporting it now"), ("exporting", True, "exporting", "exported once more"),
    ("failed", False, "export_failed", "The last export failed. The browser ran out of memory."),
])
async def test_an_export_that_is_not_done(world, studio, state, stale, video, said):
    clip = await studio.clip(recording := await studio.recording(), export_state=state, export_stale=stale, export={
        "id": "e1", "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        **({"error_message": "The browser ran out of memory."} if state == "failed" else {}),
    })
    listed = (await world.call("list_clips", studio.token, **studio.ids(recording))).data
    [item] = listed["clips"]
    assert item["id"] == str(clip.id) and item["video"] == video
    assert studio.url(recording, "CLIP_ID") in listed["next"]
    assert item.get("video_problem") == ("The browser ran out of memory." if state == "failed" else None)
    # The same clip, asked for a Campaign: the answer knows that an export is going on.
    reply = await world.call("create_campaign_from_clip", studio.token, **studio.ids(recording, clip), platforms=["linkedin"])
    assert reply.error["code"] == "CLIP_NOT_EXPORTED" and said in reply.payload["next"]
    assert studio.url(recording, clip) in reply.payload["next"]
    if state == "exporting":
        assert "export the clip there" not in reply.payload["next"] and "in some minutes" in reply.payload["next"]


async def test_an_export_that_never_ended_counts_as_failed(world, studio):
    """The person closed the page. The clean-up of the server says so only hours later."""
    clip = await studio.clip(recording := await studio.recording(), export_state="exporting", export={
        "id": "e1", "expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    })
    [item] = (await world.call("list_clips", studio.token, **studio.ids(recording))).data["clips"]
    assert item["video"] == "export_failed" and "took too long" in item["video_problem"]
    data = (await world.call("edit_clip", studio.token, **studio.ids(recording, clip), title="New")).data
    assert studio.url(recording, clip) in data["next"] and "exporting it now" not in data["next"]


async def test_a_discarded_clip_must_be_restored_first(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    ids = studio.ids(recording, clip)
    data = (await world.call("set_clip_status", studio.token, **ids, action="discard")).data
    assert data["status"] == "discarded" and "restore" in data["next"]
    for tool, change in (
        ("edit_clip", {"title": "New"}), ("edit_clip", {"end_seconds": 60}), ("set_clip_status", {"action": "keep"}),
        ("set_clip_captions", {"enabled": True}), ("set_clip_captions", {"enabled": False}),
        ("set_clip_pause_cleanup", {"enabled": True}), ("set_clip_pause_cleanup", {"enabled": False}),
        ("create_campaign_from_clip", {"platforms": ["linkedin"]}),
    ):
        reply = await world.call(tool, studio.token, **ids, **change)
        assert reply.error["code"] == "CLIP_DISCARDED", tool
        assert reply.payload["next"] == "Call set_clip_status with restore first.", tool
    row = await world.load(Clip, clip.id)
    assert (row.title, row.captions, row.keep_segments, row.end_seconds) == ("The clock", None, None, clip.end_seconds)
    assert (await world.call("set_clip_status", studio.token, **ids, action="restore")).data["status"] == "accepted"
    assert (await world.call("edit_clip", studio.token, **ids, title="New")).data["title"] == "New"


# ── Captions and pauses ──────────────────────────────────────────────────────


async def test_captions_keep_what_is_not_named_and_the_persons_corrections(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    ids = studio.ids(recording, clip)
    data = (await world.call("set_clip_captions", studio.token, **ids, enabled=True)).data
    assert data["captions"] == {"style": "bold_outline", "position": "bottom", "size": "medium", "uppercase": True}
    talk = stored(600.0)
    first, last = talk.word_range(clip.start_seconds, clip.end_seconds)
    # One word is in the clip, one was trimmed off.
    stored_now = {"v": 1, "enabled": True, "style": "boxed", "position": "top", "size": "large", "uppercase": True,
                  "corrections": {str(first): "Acme", str(last + 3): "gone"}}
    await studio.change(clip.id, captions=stored_now)
    data = (await world.call("set_clip_captions", studio.token, **ids, enabled=True, size="small")).data
    assert data["captions"] == {"style": "boxed", "position": "top", "size": "small", "uppercase": True}
    assert (await world.load(Clip, clip.id)).captions["corrections"] == {str(first): "Acme"}
    data = (await world.call("set_clip_captions", studio.token, **ids, enabled=False)).data
    row = await world.load(Clip, clip.id)
    assert data["captions"] == "off" and row.captions["enabled"] is False
    assert (row.captions["style"], row.captions["corrections"]) == ("boxed", {str(first): "Acme"})
    # A new style brings its own capitals, as in the editor.
    data = (await world.call("set_clip_captions", studio.token, **ids, enabled=True, style="clean")).data
    assert data["captions"]["uppercase"] is False


async def test_captions_read_the_transcript_only_when_a_corrected_word_was_trimmed_off(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    first, last = stored(600.0).word_range(clip.start_seconds, clip.end_seconds)
    now = {"v": 1, "enabled": True, "style": "boxed", "position": "top", "size": "large", "uppercase": False}
    route = f"/clients/{studio.client_id}/recordings/{recording.id}/clips/{clip.id}"
    for corrections, calls in (
        ({str(first): "Acme"}, [("GET", route), ("PUT", f"{route}/captions")]),
        ({str(first): "Acme", str(last + 3): "gone"}, [
            ("GET", route), ("PUT", f"{route}/captions"),
            ("GET", f"/clients/{studio.client_id}/recordings/{recording.id}/transcript"), ("PUT", f"{route}/captions"),
        ]),
    ):
        await studio.change(clip.id, captions={**now, "corrections": corrections})
        assert (await _on(world, studio, "set_clip_captions", recording, clip, size="small")).data["captions"]["size"] == "small"
        assert world.inner == calls
        assert (await world.load(Clip, clip.id)).captions["corrections"] == {str(first): "Acme"}


async def test_what_is_stored_about_captions_goes_back_whole(world, studio, monkeypatch):
    """A setting the editor gets later must not be lost here: the route is told about it, or refuses."""
    clip = await studio.clip(recording := await studio.recording())
    now = {"v": 1, "enabled": False, "style": "clean", "position": "top", "size": "large", "uppercase": True, "later": "x"}
    await studio.change(clip.id, captions={**now, "corrections": {}})
    sent = {}
    real = ApiCaller._send

    async def _send(self, method, path, query, body):
        if method == "PUT":
            sent.update(body)
            body = {k: v for k, v in body.items() if k != "later"}
        return await real(self, method, path, query, body)

    monkeypatch.setattr(ApiCaller, "_send", _send)
    await _on(world, studio, "set_clip_captions", recording, clip)
    assert sent == {**now, "enabled": True, "corrections": {}}


@pytest.mark.parametrize("tool", ["set_clip_captions", "set_clip_pause_cleanup"])
async def test_captions_and_pauses_keep_a_suggested_clip(world, studio, monkeypatch, tool):
    recording = await studio.recording()
    clip = await studio.clip(recording, status="suggested", origin="suggested")
    data = (await _on(world, studio, tool, recording, clip)).data
    assert data["status"] == "accepted" == (await world.load(Clip, clip.id)).status and "is now kept" in data["next"]
    # A kept clip is not kept once more.
    data = (await _on(world, studio, tool, recording, clip, enabled=False)).data
    assert "now kept" not in data["next"] and len(writes(world)) == 1
    # Only the second half fails: the change is saved, and next says what is missing.
    other = await studio.clip(recording, status="suggested", origin="suggested")
    # Whether it is kept is not known after every failure, so the person's agent has to look.
    for answer in ((500, {}), TimeoutError, _refusal("CLIP_DISCARDED"), _refusal("CLIP_NOT_FOUND", status=404)):
        with monkeypatch.context() as patch:
            _answers(patch, "POST", "/accept", answer)
            data = (await _on(world, studio, tool, recording, other)).data
        row = await world.load(Clip, other.id)
        assert (row.status, bool(row.captions or row.keep_segments)) == ("suggested", True)
        assert "may not be kept" in data["next"] and "Call list_clips to look" in data["next"]
        assert "set_clip_status with keep if it is still suggested" in data["next"]


async def test_a_pause_threshold_left_out_stays(world, studio):
    clip = await studio.clip(recording := await studio.recording())

    async def threshold(**more) -> float:
        return (await _on(world, studio, "set_clip_pause_cleanup", recording, clip, **more)).data["pause_cleanup"]["threshold_seconds"]

    assert await threshold() == clip_tools.PAUSE_THRESHOLD_DEFAULT_SECONDS
    assert (await threshold(threshold_seconds=0.3), await threshold()) == (0.3, 0.3)
    # Off forgets it, as the description says.
    await _on(world, studio, "set_clip_pause_cleanup", recording, clip, enabled=False)
    assert await threshold() == clip_tools.PAUSE_THRESHOLD_DEFAULT_SECONDS
    text = json.dumps(inspect.get_annotations(clip_tools.set_clip_pause_cleanup)["threshold_seconds"].__metadata__[0].description)
    assert "0.6 when cleanup is off now" in text and "never set" not in text
    # One from before the limits changed is brought inside them.
    for old, now in ((5.0, 3.0), (0.01, clip_tools.PAUSE_THRESHOLD_MIN_SECONDS)):
        await studio.change(clip.id, pause_threshold=old)
        assert await threshold() == now


async def test_a_second_run_replaces_only_what_nobody_touched(world, studio, workers, monkeypatch):
    if not world.is_postgres:
        pytest.skip("What a run replaces is decided by a filter written for Postgres")
    real_workers(world, monkeypatch)
    recording = await studio.recording(seconds=1800.0)
    talk = stored(1800.0)

    async def suggested(n: int) -> Clip:
        start, end = talk.snap_range(600.0 + 100 * n, 630.0 + 100 * n)
        return await studio.clip(recording, status="suggested", origin="suggested", score=50, start_seconds=start, end_seconds=end)

    clips = {name: await suggested(n) for n, name in enumerate((
        "kept", "trimmed", "renamed", "captioned", "paused", "discarded", "exported", "in a Campaign", "untouched",
    ))}
    for name, tool, more in (
        ("kept", "set_clip_status", {}), ("trimmed", "edit_clip", {"title": None, "end_seconds": clips["trimmed"].end_seconds + 5}),
        ("renamed", "edit_clip", {}), ("captioned", "set_clip_captions", {}), ("paused", "set_clip_pause_cleanup", {}),
        ("discarded", "set_clip_status", {"action": "discard"}),
    ):
        assert (await _on(world, studio, tool, recording, clips[name], **more)).data, name
    for name in ("exported", "in a Campaign"):
        await studio.export(clips[name].id)
    made = (await _on(world, studio, "create_campaign_from_clip", recording, clips["in a Campaign"])).data
    await _job(world, studio.token, made)

    job = await _job(world, studio.token, (await _on(world, studio, "suggest_clips", recording)).data)
    after = {c.id: c for c in await _all(world, Clip, recording_id=recording.id)}
    assert {name for name, c in clips.items() if c.id not in after} == {"untouched"}
    assert after[clips["captioned"].id].captions["enabled"] and after[clips["paused"].id].keep_segments
    new = set(after) - {c.id for c in clips.values()}
    assert new and job["clips_to_review"] >= len(new)


def test_the_capitals_of_a_style_are_the_editors():
    styles = Path(__file__).resolve().parents[3] / "frontend/lib/clipping/captions/styles.ts"
    found = re.findall(r'id: "(\w+)",.*?uppercase: (true|false),', styles.read_text(encoding="utf-8"), re.S)
    assert len(found) == 6 and {name for name, capitals in found if capitals == "true"} == clip_tools.CAPITAL_STYLES


async def test_pauses_are_cut_and_put_back(world, studio):
    clip = await studio.clip(recording := await studio.recording())
    ids = studio.ids(recording, clip)
    data = (await world.call("set_clip_pause_cleanup", studio.token, **ids, enabled=True, threshold_seconds=0.3)).data
    assert data["pause_cleanup"]["threshold_seconds"] == 0.3 and data["pause_cleanup"]["removed_seconds"] > 0
    assert data["length_seconds"] < data["end_seconds"] - data["start_seconds"]
    data = (await world.call("set_clip_pause_cleanup", studio.token, **ids, enabled=False)).data
    assert data["pause_cleanup"] == "off" and (await world.load(Clip, clip.id)).keep_segments is None


# ── A Campaign from a clip ───────────────────────────────────────────────────


async def test_a_clip_without_a_video_makes_no_campaign(world, studio, workers):
    clip = await studio.clip(recording := await studio.recording())
    reply = await world.call("create_campaign_from_clip", studio.token, **studio.ids(recording, clip), platforms=["linkedin"])
    assert reply.error["code"] == "CLIP_NOT_EXPORTED" and studio.url(recording, clip) in reply.payload["next"]
    assert await _all(world, Campaign, client_id=studio.client_id) == []


async def test_a_clip_makes_one_campaign_only(world, studio, workers, monkeypatch):
    fakes = real_workers(world, monkeypatch)
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    ids = studio.ids(recording, clip)
    made = (await world.call("create_campaign_from_clip", studio.token, **ids, platforms=["linkedin"])).data
    reply = await world.call("create_campaign_from_clip", studio.token, **ids, platforms=["x"])
    assert reply.error["code"] == "CLIP_ALREADY_IN_CAMPAIGN" and made["campaign_id"] in reply.payload["next"]
    assert reply.error["detail"]["campaign_id"] == made["campaign_id"]
    assert len(await _all(world, Campaign, client_id=studio.client_id)) == len(fakes.store.copies) == 1
    # A later change to the clip does not reach that Campaign.
    keeps = "later changes to the clip and new exports are not in it"
    data = (await world.call("edit_clip", studio.token, **ids, end_seconds=60)).data
    assert made["campaign_id"] in data["next"] and keeps in data["next"]
    # Neither does a new export.
    await studio.export(clip.id)
    data = (await world.call("edit_clip", studio.token, **ids, title="New")).data
    assert data["video"] == "ready" and keeps in data["next"]


async def test_a_platform_that_cannot_be_used_is_named(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    client_id = await world.client(studio.user_id, "x", "instagram", "linkedin")
    studio.client_id = client_id
    clip = await studio.clip(recording := await studio.recording())
    path = await studio.export(clip.id)
    row = await world.load(Clip, clip.id)
    # Too few frames for Instagram, and fine for the others.
    await studio.change(clip.id, export={**row.export, "video": {**row.export["video"], "frame_rate": 15.0}})
    ids = studio.ids(recording, clip)
    reply = await world.call("create_campaign_from_clip", studio.token, **ids, platforms=["x", "threads"])
    assert reply.error["code"] == "PLATFORM_NOT_CONNECTED" and "Reload" not in reply.error["message"]
    choices = reply.error["detail"]
    named = [*choices["can_get_the_video"], *(p["platform"] for p in choices["can_get_text_only"] + choices["cannot_be_used"])]
    assert sorted(named) == ["instagram", "linkedin", "x"] and "threads" not in named
    assert [p["platform"] for p in choices["cannot_be_used"]] == ["instagram"] and choices["cannot_be_used"][0]["reason"]
    reply = await world.call("create_campaign_from_clip", studio.token, **ids, platforms=["x", "instagram"])
    assert reply.error["code"] == "TEXT_ONLY_UNAVAILABLE" and "can_get_the_video" in reply.payload["next"]
    assert await _all(world, Campaign, client_id=client_id) == [] and path
    assert f"/clients/{client_id}/connections" in reply.payload["next"]


async def test_when_no_platform_takes_the_video(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    studio.client_id = await world.client(studio.user_id, "instagram")
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    row = await world.load(Clip, clip.id)
    fine, slow = row.export, {**row.export, "video": {**row.export["video"], "frame_rate": 15.0}}

    async def refused(code="NO_VIDEO_PLATFORM"):
        reply = await _on(world, studio, "create_campaign_from_clip", recording, clip, platforms=["instagram"])
        assert reply.error["code"] == code
        return reply

    # None fits: each reason, and what the person can do.
    await studio.change(clip.id, export=slow)
    reply = await refused("TEXT_ONLY_UNAVAILABLE")  # Instagram takes no text alone
    assert reply.error["detail"]["can_get_the_video"] == [] and reply.error["detail"]["cannot_be_used"][0]["reason"]
    assert "No connected platform takes this video" in reply.payload["next"]
    assert f"/clients/{studio.client_id}/connections" in reply.payload["next"]
    # One fits by now: choose it.
    await studio.change(clip.id, export=fine)
    _answers(monkeypatch, "POST", "/campaign", _refusal("NO_VIDEO_PLATFORM", status=422))
    reply = await refused()
    assert reply.error["detail"]["can_get_the_video"] == ["instagram"] and "Choose from can_get_the_video" in reply.payload["next"]
    # The clip changed meanwhile: that is the thing to mend.
    await studio.change(clip.id, export_stale=True)
    reply = await refused()
    assert "can_get_the_video" not in json.dumps(reply.payload) and studio.url(recording, clip) in reply.payload["next"]
    # Nothing is known just now.
    _answers(monkeypatch, "GET", "/campaign", (500, {}))
    reply = await refused()
    assert "Call this again" in reply.payload["next"] and "detail" not in reply.error


async def test_text_only_and_left_out_platforms_are_named_with_the_reason(world, studio, workers, monkeypatch):
    real_workers(world, monkeypatch)
    plan = clip_plan_with_text_only
    monkeypatch.setattr(router("clips").clip_campaign, "plan_platforms", plan)
    clip = await studio.clip(recording := await studio.recording())
    await studio.export(clip.id)
    made = (await world.call(
        "create_campaign_from_clip", studio.token, **studio.ids(recording, clip), platforms=["linkedin", "x"],
    )).data
    assert [p["platform"] for p in made["gets_the_video"]] == ["linkedin"]
    assert made["text_only"] == [{"platform": "x", "reason": "X: too long."}]
    assert made["left_out"] == [{"platform": "threads", "reason": "Threads: too long."}]
    assert "do not publish to them" in made["next"]


def clip_plan_with_text_only(connected, video, **_):
    from app.services.clipping.clip_campaign import PlatformPlan

    return PlatformPlan(
        selected=[{"platform": "linkedin", "post_format": "video", "label": "LinkedIn video"}],
        skipped=[{"platform": "x", "label": "X", "reason": "X: too long.", "text_only": True},
                 {"platform": "threads", "label": "Threads", "reason": "Threads: too long.", "text_only": True}],
    )


# ── Someone else's ids ───────────────────────────────────────────────────────


async def test_someone_elses_ids_answer_like_unknown_ones(world, setup, studio, workers):
    user_id, own_client, draft, _ = setup
    other = await world.user()
    theirs = Studio(world, other, await world.client(other, "x"))
    recording = await theirs.recording(file_name="secret plan.mp4")
    clip = await theirs.clip(recording, title="Secret title")
    await theirs.export(clip.id)
    before = await world.load(Clip, clip.id)
    own_recording = await studio.recording()

    more = {
        "create_clip": {"start_seconds": 0, "end_seconds": 30}, "edit_clip": {"title": "Mine", "end_seconds": 60},
        "set_clip_status": {"action": "discard"}, "set_clip_captions": {"enabled": True},
        "set_clip_pause_cleanup": {"enabled": True}, "create_campaign_from_clip": {"platforms": ["x"]},
    }
    tried = set()
    for tool in CLIP_TOOLS - {"get_clipping_usage"}:
        takes = TOOLS[tool].fn.__annotations__
        # Their Client, then their recording and their clip under ids that are this person's own.
        for client_id, recording_id in ((theirs.client_id, recording.id), (own_client, recording.id), (own_client, own_recording.id)):
            real = {"client_id": client_id, "recording_id": recording_id, "clip_id": clip.id}
            mine = {own_client, own_recording.id}
            unknown = {k: v if v in mine else uuid.uuid4() for k, v in real.items()}
            if not {k: v for k, v in real.items() if k in takes and v not in mine}:
                continue  # everything this tool takes is this person's own
            answers = []
            for ids in (real, unknown):
                reply = await world.call(tool, draft, **{k: v for k, v in ids.items() if k in takes}, **more.get(tool, {}))
                text = json.dumps([reply.error, reply.payload["next"]])
                for value in ids.values():
                    text = text.replace(str(value), "ID")
                answers.append(text)
                assert reply.error["code"].endswith("NOT_FOUND"), tool
            assert answers[0] == answers[1] and "ecret" not in answers[0], tool
            tried.add(tool)
    assert tried == CLIP_TOOLS - {"get_clipping_usage"}
    job = await world.add(Job(
        client_id=theirs.client_id, user_id=other, job_type="clip_suggestion", status="complete",
        result={"recording_id": str(recording.id)},
    ))
    assert (await world.call("get_job", draft, job_id=job.id)).error["code"].endswith("NOT_FOUND")
    after = await world.load(Clip, clip.id)
    assert after.model_dump() == before.model_dump()
    async with world.sessions() as s:
        assert (await s.execute(select(func.count(Clip.id)).where(Clip.client_id == theirs.client_id))).scalar() == 1


# ── What the descriptions promise ────────────────────────────────────────────


def test_the_descriptions_state_the_rules_the_routes_have():
    from app.mcp.server import AgentServer
    from app.services.clipping_limits import MAX_CLIPS_PER_RECORDING
    from tests.mcp.real_app import app

    built = {t.name: t for t in AgentServer(app).server._tool_manager.list_tools()}
    for name in ("create_clip", "edit_clip"):
        text = json.dumps(built[name].parameters)
        assert "15 to 90 seconds" in built[name].description
        assert "80 characters at most. No emoji" in text and "160" in text and "seconds" in text
    assert f"at most {MAX_CLIPS_PER_RECORDING} clips" in built["create_clip"].description
    assert "minutes" in built["transcribe_recording"].description
    assert "one of the month's suggestion runs" in " ".join(built["suggest_clips"].description.split())
    assert {n for n in CLIP_TOOLS if TOOLS[n].annotations.destructive_hint} == {
        "suggest_clips", "edit_clip", "set_clip_captions", "set_clip_pause_cleanup",
    }
    assert not any(r.method == "DELETE" and not r.path.endswith("/pause-cleanup") for n in CLIP_TOOLS for r in TOOLS[n].routes)
    assert not any(part in r.path for n in CLIP_TOOLS for r in TOOLS[n].routes for part in ("/export", "/crop", "/audio"))
