"""One successful call through ``/mcp`` for every tool, checked by what it stored or sent.

A tool without a case here fails the run, and so does a case that never got a
good answer from its own tool.
"""
import json
import uuid
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.core.safe_fetch import FetchedMedia
from app.db.repositories.models import (
    Article,
    ArticleRevision,
    Campaign,
    CampaignPost,
    Client,
    Clip,
    Job,
    MediaItem,
    PostFormat,
    Roadmap,
)
from app.mcp.registry import TOOLS
from tests.mcp.media_world import PNG, MemoryStorage
from tests.mcp.real_app import router
from tests.mcp.studio import Studio, real_workers, stored
from tests.services.test_media_staging import FACTS

IDEA = "We open a second bakery in Lyon this spring."
SOON = "2030-01-15T09:00:00+01:00"


class Bench:
    """What a case works with: one user, one Client on every platform, and calls that must succeed."""

    def __init__(self, world, workers, monkeypatch, user_id, client_id, token):
        self.world, self.workers, self.monkeypatch = world, workers, monkeypatch
        self.user_id, self.client_id, self.token = user_id, client_id, token
        self.answered: dict[str, dict] = {}

    async def call(self, tool: str, **arguments) -> dict:
        data = (await self.world.call(tool, self.token, **arguments)).data
        self.answered[tool] = data
        return data

    async def campaign(self, **fields) -> uuid.UUID:
        return await self.world.campaign(self.client_id, **fields)

    async def row(self, model, row_id):
        return await self.world.load(model, row_id)

    async def post(self, campaign_id, platform: str) -> CampaignPost:
        async with self.world.sessions() as s:
            return (await s.execute(select(CampaignPost).where(
                CampaignPost.campaign_id == campaign_id, CampaignPost.platform == platform,
            ))).scalar_one()

    async def image(self, campaign_id) -> uuid.UUID:
        item = await self.world.add(MediaItem(
            campaign_id=campaign_id, client_id=self.client_id, url="https://store.example/a.png", media_type="image", meta={},
        ))
        return item.id

    async def video(self, campaign_id) -> uuid.UUID:
        item = await self.world.add(MediaItem(
            campaign_id=campaign_id, client_id=self.client_id, url="https://store.example/a.mp4", media_type="video",
            meta={**FACTS, "storage_path": "x/a.mp4", "mime_type": "video/mp4"},
        ))
        return item.id

    async def article(self, **fields) -> Article:
        campaign_id = await self.campaign(status="published")
        return await self.world.add(Article(**{
            "client_id": self.client_id, "campaign_id": campaign_id, "slug": "hi", "title": "Hi", "html": "<p>Old</p>",
            "status": "published", **fields,
        }))

    async def clip(self, **fields) -> tuple[Studio, dict]:
        """A clip of a transcribed recording, with the ids its tools take."""
        studio = Studio(self.world, self.user_id, self.client_id)
        recording = await studio.recording()
        return studio, studio.ids(recording, await studio.clip(recording, **fields))

    async def week_plan(self) -> uuid.UUID:
        plan = await self.world.add(Roadmap(
            user_id=self.user_id, client_id=self.client_id, brain_dump=IDEA, status="ready", week_start_date=date(2030, 1, 7),
        ))
        return plan.id


CASES = {}


def case(fn):
    """The case of the tool it is named after."""
    CASES[fn.__name__] = fn
    return fn


# ── Clients and voice ────────────────────────────────────────────────────────


@case
async def list_clients(t: Bench):
    assert [c["id"] for c in (await t.call("list_clients"))["clients"]] == [str(t.client_id)]


@case
async def get_client(t: Bench):
    data = await t.call("get_client", client_id=t.client_id)
    assert "x" in {p["platform"] for p in data["connected_platforms"]} and "encrypted" not in json.dumps(data)


@case
async def create_client(t: Bench):
    data = await t.call("create_client", name="Bakery", website_url="https://bakery.example.com")
    row = await t.row(Client, data["id"])
    assert (row.name, row.user_id) == ("Bakery", t.user_id) and "bakery.example.com" in row.website_url
    assert str(t.workers.ingest.call_args.kwargs["job_id"]) == data["job_id"]


@case
async def update_client(t: Bench):
    await t.call("update_client", client_id=t.client_id, name="New name", brand_voice_profile={"tone": "dry"})
    row = await t.row(Client, t.client_id)
    assert row.name == "New name" and row.brand_voice_profile["tone"] == "dry"


@case
async def analyze_voice(t: Bench):
    data = await t.call("analyze_voice", client_id=t.client_id)
    job = await t.row(Job, data["job_id"])
    assert (job.job_type, job.client_id) == ("ingestion", t.client_id)
    assert t.workers.ingest.call_args.kwargs["client_id"] == t.client_id


@case
async def submit_voice_questionnaire(t: Bench):
    sliders = {"formal_casual": 4, "professional_friendly": 5, "concise_elaborate": 2}
    data = await t.call(
        "submit_voice_questionnaire", client_id=t.client_id, tone_sliders=sliders,
        sample_texts=["We bake at four in the morning."], reference_urls=["https://brand.example.com"],
    )
    assert t.world.last[3] == {
        "tone_sliders": sliders, "sample_texts": ["We bake at four in the morning."],
        "reference_urls": ["https://brand.example.com"],
    }
    assert (await t.row(Job, data["job_id"])).client_id == t.client_id
    t.workers.questionnaire.assert_awaited_once()


@case
async def preview_voice(t: Bench):
    t.monkeypatch.setattr(router("clients"), "_call_llm_preview", AsyncMock(return_value="Warm bread, warm words."))
    assert "Warm bread" in (await t.call("preview_voice", client_id=t.client_id))["preview"]


# ── Campaigns ────────────────────────────────────────────────────────────────


@case
async def create_campaign(t: Bench):
    data = await t.call(
        "create_campaign", client_id=t.client_id, brain_dump=IDEA, campaign_type="social_only", target_keyword="bread",
        skip_image=True,
    )
    row = await t.row(Campaign, data["campaign_id"])
    assert (row.brain_dump, row.campaign_type, row.target_keyword, row.skip_image) == (IDEA, "social_only", "bread", True)
    t.workers.generation.assert_awaited_once()


@case
async def list_campaigns(t: Bench):
    wanted = await t.campaign(status="approved")
    await t.campaign()
    data = await t.call("list_campaigns", client_id=t.client_id, status=["approved"], page_size=10)
    assert [c["id"] for c in data["campaigns"]] == [str(wanted)] and data["total"] == 1
    assert t.world.last[2] == f"client_id={t.client_id}&status=approved&page=1&per_page=10"


@case
async def get_campaign(t: Bench):
    data = await t.call("get_campaign", campaign_id=await t.campaign())
    assert data["x_post"] == "Plant early." and "approve_campaign" in data["next"]


@case
async def update_campaign_text(t: Bench):
    campaign_id = await t.campaign()
    await t.call("update_campaign_text", campaign_id=campaign_id, x_post="Bread day.")
    assert (await t.row(Campaign, campaign_id)).x_post == "Bread day."


@case
async def update_campaign_image(t: Bench):
    campaign_id = await t.campaign(image_url="https://store.example/a.png")
    data = await t.call("update_campaign_image", campaign_id=campaign_id, image_alt="A loaf")
    assert (await t.row(Campaign, campaign_id)).image_alt == data["image_alt"] == "A loaf"


@case
async def regenerate_campaign_image(t: Bench):
    campaign_id = await t.campaign()
    made = AsyncMock(return_value=("https://store.example/new.png", "A new loaf", 1))
    t.monkeypatch.setattr(router("campaigns").image_service, "regenerate_image", made)
    data = await t.call("regenerate_campaign_image", campaign_id=campaign_id)
    assert data["image_url"] == "https://store.example/new.png" and data["image_alt"] == "A new loaf"
    assert made.call_args.args[:2] == (campaign_id, t.user_id)


@case
async def reject_campaign(t: Bench):
    campaign_id = await t.campaign()
    await t.call("reject_campaign", campaign_id=campaign_id, reason="Too early in the year")
    row = await t.row(Campaign, campaign_id)
    assert row.status == "rejected" and row.rejection_reason == "Too early in the year"


@case
async def restore_campaign(t: Bench):
    campaign_id = await t.campaign(roadmap_id=await t.week_plan(), status="rejected")
    await t.call("restore_campaign", campaign_id=campaign_id)
    assert (await t.row(Campaign, campaign_id)).status == "pending_approval"


@case
async def regenerate_campaign(t: Bench):
    campaign_id = await t.campaign(status="rejected", brain_dump=IDEA)
    data = await t.call("regenerate_campaign", campaign_id=campaign_id)
    assert data["campaign_id"] != str(campaign_id)
    assert (await t.row(Campaign, data["campaign_id"])).brain_dump == IDEA
    assert (await t.row(Campaign, campaign_id)).status == "rejected"
    assert str(t.workers.generation.call_args.args[0]) == data["job_id"]


# ── Post formats ─────────────────────────────────────────────────────────────


@case
async def set_post_format(t: Bench):
    campaign_id = await t.campaign()
    data = await t.call("set_post_format", campaign_id=campaign_id, platform="x", post_format="thread")
    assert (await t.post(campaign_id, "x")).post_format == PostFormat.thread
    assert str(t.workers.format_draft.call_args.args[0]) == data["job_id"]


@case
async def set_post_content(t: Bench):
    campaign_id = await t.campaign()
    await t.world.add(CampaignPost(
        campaign_id=campaign_id, client_id=t.client_id, platform="linkedin", post_format=PostFormat.poll, content={},
    ))
    await t.call(
        "set_post_content", campaign_id=campaign_id, platform="linkedin", poll_question="Which bread?",
        poll_options=["Rye", "Wheat"], poll_duration_minutes=4320,
    )
    stored = (await t.post(campaign_id, "linkedin")).content
    assert (stored["question"], stored["options"], stored["duration_minutes"]) == ("Which bread?", ["Rye", "Wheat"], 4320)


@case
async def set_platform_inclusion(t: Bench):
    campaign_id = await t.campaign()
    await t.call("set_platform_inclusion", campaign_id=campaign_id, platform="linkedin", included=False)
    assert (await t.row(Campaign, campaign_id)).excluded_platforms == ["linkedin"]
    await t.call("set_platform_inclusion", campaign_id=campaign_id, platform="linkedin", included=True)
    assert not (await t.row(Campaign, campaign_id)).excluded_platforms


@case
async def regenerate_document(t: Bench):
    campaign_id = await t.campaign()
    await t.world.add(CampaignPost(
        campaign_id=campaign_id, client_id=t.client_id, platform="linkedin", post_format=PostFormat.document,
        content={"title": "Old slides"},
    ))
    data = await t.call("regenerate_document", campaign_id=campaign_id, redraft=True)
    assert (await t.post(campaign_id, "linkedin")).content == {}
    assert str(t.workers.format_draft.call_args.args[0]) == data["job_id"]


@case
async def write_media_post_text(t: Bench):
    campaign_id = await t.campaign(
        x_post=None, linkedin_post=None, origin={"type": "media", "title": "Our oven", "platforms": ["linkedin"], "item_count": 1},
    )
    data = await t.call("write_media_post_text", campaign_id=campaign_id)
    assert data["campaign_id"] == str(campaign_id)
    assert (await t.row(Job, data["job_id"])).campaign_id == campaign_id
    t.workers.copy_again.assert_awaited_once()


# ── Media ────────────────────────────────────────────────────────────────────


@case
async def list_campaign_media(t: Bench):
    campaign_id = await t.campaign()
    image, video = await t.image(campaign_id), await t.video(campaign_id)
    data = await t.call("list_campaign_media", campaign_id=campaign_id)
    assert [i["id"] for i in data["images"]] == [str(image)] and [v["id"] for v in data["videos"]] == [str(video)]
    assert data["images"][0]["cover_only"] is False
    cover = await t.image(campaign_id)
    await t.world.add(CampaignPost(
        campaign_id=campaign_id, client_id=t.client_id, platform="linkedin", post_format="video", status="pending",
        media_refs=[str(video)], content={"caption": "", "cover_media_id": str(cover)},
    ))
    data = await t.call("list_campaign_media", campaign_id=campaign_id)
    assert {i["id"]: i["cover_only"] for i in data["images"]} == {str(image): False, str(cover): True}
    assert data["video_upload_rules"]["max_bytes"] > 0


@case
async def update_image_alt(t: Bench):
    image = await t.image(campaign_id := await t.campaign())
    await t.call("update_image_alt", campaign_id=campaign_id, media_id=image, alt="A loaf")
    assert (await t.row(MediaItem, image)).alt == "A loaf"


@case
async def remove_campaign_media(t: Bench):
    campaign_id = await t.campaign()
    for kind, media_id in (("image", await t.image(campaign_id)), ("video", await t.video(campaign_id))):
        data = await t.call("remove_campaign_media", campaign_id=campaign_id, media_id=media_id, media_type=kind)
        assert data["removed"] == str(media_id) and await t.row(MediaItem, media_id) is None, kind


@case
async def set_post_media(t: Bench):
    campaign_id = await t.campaign()
    await t.world.add(CampaignPost(
        campaign_id=campaign_id, client_id=t.client_id, platform="instagram", post_format=PostFormat.carousel, content={},
    ))
    first, second = await t.image(campaign_id), await t.image(campaign_id)
    await t.call(
        "set_post_media", campaign_id=campaign_id, platform="instagram", caption="Two loaves",
        media=[{"media_id": second, "caption": "Rye"}, {"media_id": first}],
    )
    post = await t.post(campaign_id, "instagram")
    assert post.media_refs == [str(second), str(first)] and "Two loaves" in json.dumps(post.content)

    # A Reel with a cover and as a trial (Story 36-8a), then neither.
    reel = await t.campaign()
    await t.world.add(CampaignPost(
        campaign_id=reel, client_id=t.client_id, platform="instagram", post_format=PostFormat.reel, content={},
    ))
    cover, choice = await t.image(reel), {"platform": "instagram", "media": [{"media_id": await t.video(reel)}]}
    cover_file = AsyncMock(return_value=FetchedMedia(data=b"\xff\xd8\xff", content_type="image/jpeg"))
    with patch("app.services.video_cover.fetch_media", cover_file):
        data = await t.call("set_post_media", campaign_id=reel, **choice, cover_image_id=cover, trial_reel="manual")
    assert (data["content"]["cover_media_id"], data["content"]["trial"]) == (str(cover), "manual")
    await t.call("set_post_media", campaign_id=reel, **choice, caption="A loaf")
    assert (await t.post(reel, "instagram")).content["cover_media_id"] == str(cover)
    await t.call("set_post_media", campaign_id=reel, **choice, cover_image_id="none", trial_reel="off")
    assert not {"cover_media_id", "cover_offset_ms", "trial"} & set((await t.post(reel, "instagram")).content)


@case
async def start_video_upload(t: Bench):
    campaign_id = await t.campaign()
    data = await t.call(
        "start_video_upload", campaign_id=campaign_id, filename="oven.mp4", content_type="video/mp4", byte_size=5_000_000,
    )
    item = await t.row(MediaItem, data["video_id"])
    assert item.campaign_id == campaign_id and item.meta["status"] == "pending" and item.meta["declared_bytes"] == 5_000_000
    assert item.meta["storage_path"] in data["upload"]["url"] and "video_id" in data["next"]


@case
async def confirm_video_upload(t: Bench):
    campaign_id = await t.campaign()
    started = await t.call(
        "start_video_upload", campaign_id=campaign_id, filename="oven.mp4", content_type="video/mp4", byte_size=5_000_000,
    )
    data = await t.call("confirm_video_upload", campaign_id=campaign_id, video_id=started["video_id"])
    assert data["video"]["status"] == "ready" and data["video"]["duration_seconds"] == 20.0
    assert (await t.row(MediaItem, started["video_id"])).meta["status"] == "ready"


@case
async def import_media_from_link(t: Bench):
    campaign_id = await t.campaign()
    link = "https://files.example.com/oven.mp4?key=1"
    for target, about in (({"client_id": t.client_id}, {}), ({"campaign_id": campaign_id}, {"campaign_id": str(campaign_id)})):
        data = await t.call("import_media_from_link", link=link, **target)
        job = await t.row(Job, data["job_id"])
        assert (job.job_type, job.status, job.user_id) == ("media_import", "pending", t.user_id)
        assert job.result.pop("_alive") and job.result == about
        job_id, sent, where = t.workers.media_import.call_args.args
        assert (job_id, sent.get_secret_value(), where.client_id) == (job.id, link, t.client_id)
        assert where.campaign_id == target.get("campaign_id") and "get_job" in data["next"]


async def _uploaded_image(t: Bench, **target) -> str:
    """Start an image upload and put the file there."""
    data = await t.call("start_image_upload", filename="oven.png", content_type="image/png", **target)
    t.storage.files["image-uploads", data["upload"]["url"].split("/image-uploads/")[1].split("?")[0]] = PNG
    return data["upload_token"]


@case
async def start_image_upload(t: Bench):
    t.storage = MemoryStorage(t.monkeypatch)
    for target in ({"client_id": t.client_id}, {"campaign_id": await t.campaign()}):
        assert await _uploaded_image(t, **target)
        upload = t.answered["start_image_upload"]["upload"]
        assert upload["method"] == "PUT" and "/image-uploads/unchecked/" in upload["url"]


@case
async def confirm_image_upload(t: Bench):
    t.storage = MemoryStorage(t.monkeypatch)
    campaign_id = await t.campaign()
    data = await t.call(
        "confirm_image_upload", campaign_id=campaign_id, upload_token=await _uploaded_image(t, campaign_id=campaign_id)
    )
    assert (await t.row(MediaItem, data["media_id"])).url == data["url"]
    data = await t.call(
        "confirm_image_upload", client_id=t.client_id, upload_token=await _uploaded_image(t, client_id=t.client_id)
    )
    assert data["media_token"] and list(t.storage.files.values()) == [PNG, PNG]


async def _staged(t: Bench) -> str:
    started = await t.call(
        "start_video_upload", client_id=t.client_id, filename="oven.mp4", content_type="video/mp4", byte_size=5_000_000,
    )
    ready = await t.call(
        "confirm_video_upload", client_id=t.client_id, staged_id=started["staged_id"], upload_token=started["upload_token"],
    )
    return ready["media_token"]


@case
async def plan_media_campaign(t: Bench):
    data = await t.call("plan_media_campaign", client_id=t.client_id, media_tokens=[await _staged(t)])
    assert "reel" in next(p for p in data["platforms"] if p["platform"] == "instagram")["formats"]


@case
async def create_media_campaign(t: Bench):
    data = await t.call(
        "create_media_campaign", client_id=t.client_id, media_tokens=[await _staged(t)], note="Our new oven.",
        platforms=[{"platform": "instagram", "post_format": "reel"}],
    )
    row = await t.row(Campaign, data["campaign_id"])
    assert row.origin["type"] == "media" and row.origin["platforms"] == ["instagram"]
    assert (await t.post(row.id, "instagram")).post_format == PostFormat.reel
    t.workers.clip_copy.assert_awaited_once()


# ── Clipping studio ──────────────────────────────────────────────────────────

START, END = stored(600.0).snap_range(10.8, 38.8)


@case
async def list_recordings(t: Bench):
    recording = await Studio(t.world, t.user_id, t.client_id).recording(file_name="talk.mp4")
    [item] = (await t.call("list_recordings", client_id=t.client_id))["recordings"]
    assert (item["id"], item["file_name"], item["status"]) == (str(recording.id), "talk.mp4", "transcribed")


@case
async def transcribe_recording(t: Bench):
    real_workers(t.world, t.monkeypatch)
    t.monkeypatch.setattr(router("recordings"), "run_recording_transcription", t.workers.transcription)
    recording = await Studio(t.world, t.user_id, t.client_id).recording("audio_ready")
    data = await t.call("transcribe_recording", client_id=t.client_id, recording_id=recording.id, language="fr")
    job = await t.row(Job, data["job_id"])
    assert (job.job_type, job.result["recording_id"], job.result["language"]) == ("recording_transcription", str(recording.id), "fr")
    t.workers.transcription.assert_awaited_once_with(job.id)


@case
async def get_transcript(t: Bench):
    recording = await Studio(t.world, t.user_id, t.client_id).recording()
    data = await t.call("get_transcript", client_id=t.client_id, recording_id=recording.id, start_seconds=0, end_seconds=5)
    assert data["lines"][0].endswith("] We opened the first bakery with one oven and no plan.")
    assert data["lines"][0].startswith("[0.347-")


@case
async def suggest_clips(t: Bench):
    real_workers(t.world, t.monkeypatch)
    t.monkeypatch.setattr(router("clips"), "run_clip_suggestions", t.workers.suggestions)
    recording = await Studio(t.world, t.user_id, t.client_id).recording()
    data = await t.call("suggest_clips", client_id=t.client_id, recording_id=recording.id)
    job = await t.row(Job, data["job_id"])
    assert (job.job_type, data["runs_used"]) == ("clip_suggestion", 1)
    t.workers.suggestions.assert_awaited_once_with(job.id)


@case
async def list_clips(t: Bench):
    _, ids = await t.clip()
    clip_id = ids.pop("clip_id")
    assert [c["id"] for c in (await t.call("list_clips", **ids))["clips"]] == [str(clip_id)]


@case
async def create_clip(t: Bench):
    recording = await Studio(t.world, t.user_id, t.client_id).recording()
    data = await t.call(
        "create_clip", client_id=t.client_id, recording_id=recording.id, start_seconds=START, end_seconds=END,
        title="A clock", hook="Look",
    )
    row = await t.row(Clip, data["id"])
    assert (row.start_seconds, row.end_seconds, row.title, row.hook) == (START, END, "A clock", "Look")


@case
async def edit_clip(t: Bench):
    _, ids = await t.clip()
    await t.call("edit_clip", **ids, start_seconds=START, end_seconds=END, title="A clock", hook="New")
    row = await t.row(Clip, ids["clip_id"])
    assert (row.start_seconds, row.end_seconds, row.title, row.hook) == (START, END, "A clock", "New")


@case
async def set_clip_status(t: Bench):
    _, ids = await t.clip(status="suggested", origin="suggested")
    for action, status in (("keep", "accepted"), ("discard", "discarded"), ("restore", "accepted")):
        await t.call("set_clip_status", **ids, action=action)
        assert (await t.row(Clip, ids["clip_id"])).status == status


@case
async def set_clip_captions(t: Bench):
    _, ids = await t.clip()
    await t.call("set_clip_captions", **ids, enabled=True, style="boxed", position="top", size="large", uppercase=True)
    assert (await t.row(Clip, ids["clip_id"])).captions == {
        "v": 1, "enabled": True, "style": "boxed", "position": "top", "size": "large", "uppercase": True, "corrections": {},
    }


@case
async def set_clip_pause_cleanup(t: Bench):
    _, ids = await t.clip()
    await t.call("set_clip_pause_cleanup", **ids, enabled=True, threshold_seconds=0.4)
    row = await t.row(Clip, ids["clip_id"])
    assert row.pause_threshold == 0.4 and len(row.keep_segments) > 1


@case
async def create_campaign_from_clip(t: Bench):
    studio, ids = await t.clip()
    await studio.export(ids["clip_id"])
    data = await t.call("create_campaign_from_clip", **ids, platforms=["linkedin"])
    assert str((await t.row(Clip, ids["clip_id"])).campaign_id) == data["campaign_id"]
    assert (await t.row(Campaign, data["campaign_id"])).status == "pending_approval"
    assert (await t.post(uuid.UUID(data["campaign_id"]), "linkedin")).post_format == PostFormat.video
    assert str(t.workers.clip_campaign_copy.call_args.args[0]) == data["job_id"]


@case
async def get_clipping_usage(t: Bench):
    await Studio(t.world, t.user_id, t.client_id).use_up(seconds=600, runs=2)
    data = await t.call("get_clipping_usage")
    assert (data["transcription_minutes"]["used"], data["suggestion_runs"]["used"]) == (10.0, 2)


# ── Week plans ───────────────────────────────────────────────────────────────


@case
async def create_week_plan(t: Bench):
    data = await t.call(
        "create_week_plan", client_id=t.client_id, brain_dump=IDEA, linkedin_count=1, x_count=3, facebook_count=2,
        instagram_count=4, blog=False, images=False, week_start_date="2030-01-07", timezone="Europe/Paris",
    )
    assert set(data) == {"week_plan_id", "next"}
    row = await t.row(Roadmap, data["week_plan_id"])
    asked = (await t.row(Client, t.client_id)).roadmap_config
    assert [asked[f"{k}_count"] for k in ("linkedin", "twitter", "facebook", "instagram")] == [1, 3, 2, 4]
    assert (row.generate_images, row.skip_blog, row.week_start_date) == (False, True, date(2030, 1, 7))
    t.workers.week_plan.assert_awaited_once()


@case
async def list_week_plans(t: Bench):
    plan_id = await t.week_plan()
    data = await t.call("list_week_plans", client_id=t.client_id)
    assert [p["id"] for p in data["week_plans"]] == [str(plan_id)]


@case
async def get_week_plan(t: Bench):
    plan_id = await t.week_plan()
    post = await t.campaign(roadmap_id=plan_id)
    data = await t.call("get_week_plan", week_plan_id=plan_id)
    assert data["status"] == "ready" and [p["id"] for p in data["posts"]] == [str(post)]


@case
async def approve_week_plan(t: Bench):
    plan_id = await t.week_plan()
    post = await t.campaign(roadmap_id=plan_id)
    await t.call("approve_week_plan", week_plan_id=plan_id)
    assert (await t.row(Campaign, post)).status == "approved" and (await t.row(Roadmap, plan_id)).status == "approved"


# ── Publishing ───────────────────────────────────────────────────────────────


@case
async def approve_campaign(t: Bench):
    campaign_id = await t.campaign()
    assert (await t.call("approve_campaign", campaign_id=campaign_id))["status"] == "approved"
    assert (await t.row(Campaign, campaign_id)).status == "approved"


@case
async def publish_campaign(t: Bench):
    campaign_id = await t.campaign(status="approved")
    data = await t.call("publish_campaign", campaign_id=campaign_id, platforms=["x"])
    job_id, sent_id, platforms, _ = t.workers.publish.call_args.args
    assert (str(job_id), sent_id, platforms) == (data["job_id"], campaign_id, ["x"])


@case
async def schedule_campaign(t: Bench):
    campaign_id = await t.campaign(status="approved")
    await t.call("schedule_campaign", campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON)
    assert str((await t.row(Campaign, campaign_id)).scheduled_at) == "2030-01-15 08:00:00"


@case
async def cancel_schedule(t: Bench):
    campaign_id = await t.campaign(status="approved")
    await t.call("schedule_campaign", campaign_id=campaign_id, platforms=["x"], scheduled_at=SOON)
    await t.call("cancel_schedule", campaign_id=campaign_id)
    assert (await t.row(Campaign, campaign_id)).scheduled_at is None


@case
async def retry_publish(t: Bench):
    campaign_id = await t.campaign(status="failed")
    job = await t.world.add(Job(
        campaign_id=campaign_id, client_id=t.client_id, job_type="publish", status="failed", attempt_count=1,
        error_details=json.dumps({"x": "x returned 500: down"}),
    ))
    await t.call("retry_publish", campaign_id=campaign_id, platform="x")
    assert t.workers.retry.call_args.args == (job.id, campaign_id, "x")


@case
async def publish_blog(t: Bench):
    blog = {"status": "approved", "campaign_type": "blog_full", "blog_html": "<h1>Second bakery</h1><p>Lyon.</p>"}
    campaign_id = await t.campaign(**blog)
    data = await t.call("publish_blog", campaign_id=campaign_id, destination="hosted_blog")
    article = await t.row(Article, data["article_id"])
    assert (article.campaign_id, article.status, article.title) == (campaign_id, "published", "Second bakery")
    # Its social posts were not sent yet.
    assert data["campaign_status"] == (await t.row(Campaign, campaign_id)).status == "approved"

    ready = {"repo_full_name": "acme/site", "detected_framework": "astro"}
    t.monkeypatch.setattr(router("publishing"), "decrypt_credential", lambda _stored: json.dumps(ready))
    for destination, mode in (("github_pull_request", "pr"), ("github_commit", "commit")):
        campaign_id = await t.campaign(**blog)
        data = await t.call(
            "publish_blog", campaign_id=campaign_id, destination=destination, author="Ana", categories=["News"],
        )
        job_id, *sent = t.workers.github.call_args.args
        assert str(job_id) == data["job_id"] and sent == [campaign_id, mode, "Ana", ["News"]], destination


# ── Articles, results and jobs ───────────────────────────────────────────────


@case
async def create_article(t: Bench):
    data = await t.call("create_article", client_id=t.client_id, title="Bread", html="<p>Rye</p>")
    row = await t.row(Article, data["article_id"])
    assert (row.client_id, row.title, row.html, row.status, row.campaign_id) == (t.client_id, "Bread", "<p>Rye</p>", "hidden", None)


@case
async def publish_article(t: Bench):
    article = await t.article(status="hidden")
    await t.call("publish_article", article_id=article.id)
    assert (await t.row(Article, article.id)).status == "published"


@case
async def schedule_article(t: Bench):
    article = await t.article(status="hidden")
    await t.call("schedule_article", article_id=article.id, scheduled_at=SOON)
    row = await t.row(Article, article.id)
    assert (row.status, str(row.scheduled_at)) == ("hidden", "2030-01-15 08:00:00")


@case
async def cancel_article_schedule(t: Bench):
    article = await t.article(status="hidden")
    await t.call("schedule_article", article_id=article.id, scheduled_at=SOON)
    await t.call("cancel_article_schedule", article_id=article.id)
    row = await t.row(Article, article.id)
    assert (row.status, row.scheduled_at) == ("hidden", None)


@case
async def list_articles(t: Bench):
    article = await t.article()
    await t.article(slug="b", status="hidden")
    data = await t.call("list_articles", client_id=t.client_id, status="published")
    assert [a["id"] for a in data["articles"]] == [str(article.id)] and data["total"] == 1


@case
async def get_article(t: Bench):
    article = await t.article()
    assert (await t.call("get_article", article_id=article.id))["html"] == "<p>Old</p>"


@case
async def update_article(t: Bench):
    article = await t.article()
    await t.call("update_article", article_id=article.id, html="<p>New</p>", status="hidden")
    row = await t.row(Article, article.id)
    assert (row.html, row.status) == ("<p>New</p>", "hidden")


@case
async def restore_article_revision(t: Bench):
    article = await t.article(html="<p>New</p>")
    await t.world.add(ArticleRevision(
        article_id=article.id, revision_number=1, title="Hi", html="<p>First</p>", source="initial",
    ))
    await t.call("restore_article_revision", article_id=article.id, revision_number=1)
    assert (await t.row(Article, article.id)).html == "<p>First</p>"


@case
async def get_analytics(t: Bench):
    data = await t.call("get_analytics", client_id=t.client_id)
    assert data["posts"] == [] and data["total_posts"] == 0 and data["summary"]


@case
async def get_job(t: Bench):
    job = await t.world.add(Job(client_id=t.client_id, job_type="ingestion", status="complete"))
    assert (await t.call("get_job", job_id=job.id))["status"] == "complete"


#: The queries behind these are written for Postgres alone.
_POSTGRES_ONLY = {"list_articles", "get_analytics"}


@pytest.mark.parametrize("name", list(CASES))
async def test_the_tool_does_its_work(world, workers, storage, monkeypatch, name):
    if name in _POSTGRES_ONLY and not world.is_postgres:
        pytest.skip("needs Postgres: set TEST_POSTGRES_URL")
    user_id = await world.user()
    client_id = await world.client(user_id, "x", "linkedin", "instagram", "github_pages")
    bench = Bench(world, workers, monkeypatch, user_id, client_id, await world.token(user_id))
    await CASES[name](bench)
    assert name in bench.answered, "the case never called its own tool"
    # Every answer tells the agent what usually comes next.
    assert all(answer.get("next") for answer in bench.answered.values())


def test_every_tool_has_a_case():
    assert set(CASES) == set(TOOLS)
