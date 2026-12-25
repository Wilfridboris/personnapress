"""A Clipping Studio for the tests: talks of any length, and stand-ins for the transcriber, the suggester, the writer
and the person's browser. The database, the routes and the workers are the real ones."""
import inspect
import json
import re
import uuid
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, create_autospec

from app.core.config import settings
from app.db.repositories.models import (
    Clip,
    ClipSuggestionUsage,
    SourceRecording,
    SourceTranscript,
    TranscriptionUsage,
)
from app.integrations import supabase_storage
from app.services.clipping import clip_export
from app.services.transcription.base import PartTranscript, TranscribedSegment, TranscribedWord
from app.services.transcription.merge import MergedTranscript, PartWords, merge_parts
from app.services.transcription.store import StoredTranscript, encode_segments, encode_words
from app.services.transcription.usage import month_start
from tests.mcp.real_app import router
from tests.services.test_media_staging import FACTS

SENTENCES = (
    "We opened the first bakery with one oven and no plan.", "People asked us why the bread costs more.",
    "Honestly, that question changed how we talk about the work.",
    "The dough rests for two whole days, and nobody sees that part when they stand at the counter in the morning.",
    "So we put a clock on the wall.", "It worked.", "Sales went up by a third in the first month, and the queue got longer.",
    "What surprised me most is that customers started to explain it to each other.",
    "You do not need a big budget for this, you need one honest sentence and the patience to repeat it every day.",
    "Try it for a week.",
)
PART_SECONDS = 600.0


def talk(seconds: float, *, punctuated: bool = True) -> tuple[list[TranscribedWord], list[TranscribedSegment]]:
    """What a transcriber makes of somebody who speaks for this long, about 160 words a minute.

    Its times have many decimals, some words overlap the next one, and some have no length: in the middle of a
    sentence, and at its end.
    """
    words: list[TranscribedWord] = []
    segments: list[TranscribedSegment] = []
    at, n = 0.347, 0
    while at < seconds - 12:
        first = len(words)
        for i, word in enumerate(SENTENCES[n % len(SENTENCES)].split()):
            length = 0.183 + 0.031 * (len(word) % 6)
            text = word if punctuated else re.sub(r"\W", "", word).lower()
            length = 0.0 if text.lower().strip(".") in ("the", "plan", "worked") else length + 0.00049
            overlap = 0.0171 if i % 5 == 4 and length else 0.0
            words.append(TranscribedWord(at, at + length + overlap, text.strip(".,?").lower(), text))
            at += length + (0.0 if i % 3 else 0.04137)
        segments.append(TranscribedSegment(
            words[first].start, words[-1].end, " ".join(w.text for w in words[first:]), first,
        ))
        at += 0.61283
        n += 1
    return words, segments


def merged(seconds: float, **kwargs) -> MergedTranscript:
    """The same talk as the worker stores it. No seconds: nobody speaks."""
    words, segments = talk(seconds, **kwargs)
    return merge_parts([PartWords(0, 0.0, seconds, words, segments)], seconds)


def stored(seconds: float, **kwargs) -> StoredTranscript:
    made = merged(seconds, **kwargs)
    return StoredTranscript.from_columns(
        encode_words(made.words), encode_segments(made.segments), language="en", duration_seconds=seconds
    )


class Transcriber:
    name = model = "fake"

    def __init__(self):
        self.parts = 0
        self.failure: Optional[Exception] = None
        self.silent = False
        self.languages: list[Optional[str]] = []

    def is_configured(self):
        return True

    async def transcribe(self, audio, *, content_type, filename, language=None, prompt=None):
        self.parts += 1
        if self.failure:
            raise self.failure
        self.languages.append(language)
        words, segments = talk(0 if self.silent else PART_SECONDS)
        return PartTranscript(words, " ".join(w.text for w in words), "english", PART_SECONDS, segments)


class Suggester:
    name = "fake"

    def __init__(self):
        self.prompts = 0
        self.empty = False
        self.failure: Optional[Exception] = None

    def is_configured(self):
        return True

    async def complete(self, prompt, *, max_tokens):
        self.prompts += 1
        if self.failure:
            raise self.failure
        times = [float(t) for t in re.findall(r"^\[(\d+\.\d+)-", prompt, re.M)]
        if self.empty or not times:
            return json.dumps({"clips": []})
        return json.dumps({"clips": [
            {"start": start, "end": start + 24, "title": "The clock on the wall", "hook": "Why does good bread cost more?",
             "score": 91 - i, "reason": "It stands on its own and ends with a result."}
            for i, start in enumerate(times[2:40:18])
        ]})


async def write_posts(source, voice, attempt=0, **_kwargs):
    return {
        "x_post": "Two days of rest. One clock on the wall.", "linkedin_post": "What a clock taught us about price.",
        "facebook_post": "Why does our bread cost more? Watch.", "instagram_caption": "Two days in every loaf.",
        "threads_post": "One honest sentence, every day.",
    }


class Store:
    """The files in storage. A copy finds its file in the bucket it is told, or not at all."""

    def __init__(self):
        self.files: dict[tuple[str, str], bytes] = {}
        self.copies: list[tuple[str, str]] = []

    async def info(self, bucket, path):
        return {"size": 10, "content_type": "audio/webm"}

    async def download(self, bucket, path):
        return b"x" * 10

    async def copy(self, bucket, from_path, to_bucket, to_path, *, timeout=60.0):
        if (bucket, from_path) not in self.files:
            raise supabase_storage.StorageObjectMissing(from_path)
        self.files[to_bucket, to_path] = self.files[bucket, from_path]
        self.copies.append((from_path, to_path))
        return to_path

    async def read_range(self, bucket, object_path, offset, length):
        content = self.files[bucket, object_path]
        return supabase_storage.RangeRead(data=content[offset:offset + length], total_size=len(content), etag="e1")


def store_of(world) -> Store:
    """The one storage of a test, for the person's browser and for the workers."""
    return vars(world).setdefault("store", Store())


class Studio:
    """Recordings and clips of one Client, and what the person's browser does with them."""

    def __init__(self, world, user_id, client_id):
        self.world, self.user_id, self.client_id = world, user_id, client_id
        self.store = store_of(world)
        self.exports = 0

    async def recording(self, status: str = "transcribed", seconds: float = 600.0, *, punctuated: bool = True, **fields):
        starts = range(0, max(1, int(seconds)), int(PART_SECONDS))
        rec = await self.world.add(SourceRecording(**{
            "client_id": self.client_id, "user_id": self.user_id, "file_name": "founder talk.mp4", "byte_size": 10,
            "duration_seconds": seconds, "width": 1920, "height": 1080, "container": "mp4", "has_audio": True,
            "fingerprint": f"v1:10:{uuid.uuid4().hex}{uuid.uuid4().hex}", "status": status, "audio_part_count": len(starts),
            "audio_parts": [
                {"index": i, "start_seconds": float(at), "duration_seconds": min(PART_SECONDS, seconds - at),
                 "byte_size": 10, "content_type": "audio/webm", "object_path": f"audio/{uuid.uuid4().hex}/part-{i:03d}.webm",
                 "confirmed_at": "2026-12-24T09:00:00"}
                for i, at in enumerate(starts)
            ],
            **fields,
        }))
        if status == "transcribed":
            await self.transcript(rec, merged(seconds, punctuated=punctuated))
        return rec

    async def transcript(self, recording, made: MergedTranscript) -> None:
        await self.world.add(SourceTranscript(
            recording_id=recording.id, client_id=self.client_id, provider="fake", model="fake", language="en",
            duration_seconds=recording.duration_seconds, word_count=len(made.words), words=encode_words(made.words),
            segments=encode_segments(made.segments), text=" ".join(w.text for w in made.words),
        ))

    async def said(self, words: list[tuple[float, float, str]], seconds: float = 600.0):
        """A transcribed recording with exactly these words."""
        rec = await self.recording("audio_ready", seconds)
        await self.transcript(rec, MergedTranscript(
            [TranscribedWord(start, end, text, text) for start, end, text in words], [], "", "en",
        ))
        async with self.world.sessions() as s:
            (await s.get(SourceRecording, rec.id)).status = "transcribed"
            await s.commit()
        return rec

    async def clip(self, recording, **fields):
        words = stored(recording.duration_seconds)
        start, end = words.snap_range(20.0, 50.0)
        return await self.world.add(Clip(**{
            "recording_id": recording.id, "client_id": self.client_id, "user_id": self.user_id, "start_seconds": start,
            "end_seconds": end, "title": "The clock", "hook": "Look", "status": "accepted", "origin": "manual", **fields,
        }))

    async def export(self, clip_id) -> str:
        """What the person's browser does: the finished video is in storage. Returns its path."""
        self.exports += 1
        number = f"e{self.exports}"
        async with self.world.sessions() as s:
            clip = await s.get(Clip, uuid.UUID(str(clip_id)))
            path = f"{clip_export.recording_export_prefix(clip.client_id, clip.recording_id)}/{clip.id}-export-{number}.mp4"
            clip.export_state, clip.export_stale = "exported", False
            clip.export = {
                "id": number, "storage_path": path, "url": "https://store.example/clip.mp4", "video": dict(FACTS),
                "fingerprint": clip_export.output_fingerprint(clip),
            }
            await s.commit()
        self.store.files[clip_export.CLIP_EXPORT_BUCKET, path] = f"video {path} ".encode().ljust(FACTS["byte_size"], b".")
        return path

    async def change(self, clip_id, **fields) -> None:
        async with self.world.sessions() as s:
            clip = await s.get(Clip, uuid.UUID(str(clip_id)))
            for name, value in fields.items():
                setattr(clip, name, value)
            await s.commit()

    async def use_up(self, *, seconds: float = 0, runs: int = 0) -> None:
        month = month_start(None)
        if seconds:
            await self.world.add(TranscriptionUsage(
                user_id=self.user_id, client_id=self.client_id, month=month, seconds=seconds, recordings=1,
            ))
        if runs:
            await self.world.add(ClipSuggestionUsage(
                user_id=self.user_id, client_id=self.client_id, month=month, runs=runs,
            ))

    def ids(self, recording, clip=None) -> dict:
        ids = {"client_id": self.client_id, "recording_id": recording.id}
        return {**ids, "clip_id": getattr(clip, "id", clip)} if clip is not None else ids

    def url(self, recording, clip=None) -> str:
        base = f"{settings.APP_URL.rstrip('/')}/clients/{self.client_id}/clips/{recording.id}"
        return base + (f"?clip={getattr(clip, 'id', clip)}" if clip is not None else "")


def stand_ins(monkeypatch, module, **answers) -> SimpleNamespace:
    """Stand-ins with the real functions' signatures: an answer, or a function that gives one."""
    made = SimpleNamespace()
    for name, answer in answers.items():
        fake = create_autospec(getattr(module, name))
        assert isinstance(fake, AsyncMock) or inspect.iscoroutinefunction(fake), name
        fake.side_effect = answer if callable(answer) else None
        if not callable(answer):
            fake.return_value = answer
        monkeypatch.setattr(module, name, fake)
        setattr(made, name, fake)
    return made


def real_workers(world, monkeypatch) -> SimpleNamespace:
    """The real workers of the studio, with a transcriber, a suggester, a writer and a storage that need no network."""
    from app.services.clipping import clip_copy, suggestion_job
    from app.services.transcription import job as transcription_job
    from app.workers import clip_copy as copy_worker
    from app.workers import clip_suggestions, recording_transcription

    fakes = SimpleNamespace(transcriber=Transcriber(), suggester=Suggester(), store=store_of(world), writer_fails=False)

    async def _write(*args, **kwargs):
        if fakes.writer_fails:
            raise ValueError("no answer")
        return await write_posts(*args, **kwargs)

    async def _nothing(*args, **kwargs):
        return None

    storage = "app.integrations.supabase_storage"
    for name, fake in (
        ("object_info", fakes.store.info), ("download_file", fakes.store.download),
        ("copy_object", fakes.store.copy), ("read_range", fakes.store.read_range), ("ensure_public_bucket", _nothing),
        ("delete_file", _nothing), ("delete_prefix", _nothing), ("remove_object", _nothing),
        ("storage_configured", lambda: True),
    ):
        monkeypatch.setattr(f"{storage}.{name}", fake)
    monkeypatch.setattr(transcription_job, "get_transcription_provider", lambda: fakes.transcriber)
    for module in (suggestion_job, router("clips")):
        monkeypatch.setattr(module, "get_suggestion_llm", lambda: fakes.suggester)
    monkeypatch.setattr(clip_copy, "get_copy_generator", lambda: _write)
    if not world.is_postgres:  # it looks for a key in a JSON column with a Postgres operator
        monkeypatch.setattr("app.db.repositories.clips._REPLACEABLE", Clip.status == "suggested")
    for worker, function, (where, name) in (
        (recording_transcription, "run_recording_transcription", ("recordings", "run_recording_transcription")),
        (clip_suggestions, "run_clip_suggestions", ("clips", "run_clip_suggestions")),
        (copy_worker, "run_clip_copy_generation", ("clips", "run_clip_copy_generation")),
    ):
        monkeypatch.setattr(worker, "AsyncSessionLocal", world.sessions)
        monkeypatch.setattr(router(where), name, getattr(worker, function))
    return fakes

