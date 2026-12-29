"""Post my media post text (batch 10): the shared copy job's media mode, image input for both
providers, image leg captions, origin and list source, and the clip guards applied to media."""
import json
import uuid
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.sql import Select

from app.db.repositories.models import Campaign, CampaignPost, Client, Job, MediaItem, PostFormat
from app.integrations.generation_prompts import (
    SOURCE_MODE_MEDIA,
    apply_source_mode,
    build_media_source_text,
)
from app.schemas.campaign import CampaignResponse
from app.schemas.content_schemas import validate_content
from app.services import campaign_list
from app.services.clipping import clip_copy
from tests.services.test_clip_copy import BVP, REPLY, FakeDB

# ── Prompt ───────────────────────────────────────────────────────────────────


def test_media_source_text_lists_media_alt_text_and_note_without_dashes():
    text = build_media_source_text(
        "Launch -- day", image_count=3, video_count=0, alts=[(1, "Our new mug"), (2, None), (3, "  ")], shown=[1, 3]
    )
    assert "Attached media: 3 images." in text and "Image 1 alt text: Our new mug" in text
    assert "Images shown with this request, in this order: Image 1, Image 3." in text
    assert "Image 2" not in text and "Author's note: Launch" in text and "--" not in text
    video = build_media_source_text("", image_count=0, video_count=1)
    assert "1 video" in video and "Author's note: none." in video


def test_media_directive_is_appended_for_media_mode():
    out = apply_source_mode("P", SOURCE_MODE_MEDIA)
    assert out.startswith("P\nSOURCE FOR THESE POSTS (the author's own images or video)")
    assert "SHORT posts" in out and "—" not in out and "--" not in out


# ── Providers: images go with the prompt ─────────────────────────────────────

IMAGES = [{"data": b"\xff\xd8\xffjpeg", "media_type": "image/jpeg"}, {"data": b"\x89PNGpng", "media_type": "image/png"}]


async def _run(provider, images):
    with ExitStack() as stack:
        stack.enter_context(patch("app.core.config.settings.ANTHROPIC_API_KEY", "test-key"))
        stack.enter_context(patch("app.core.config.settings.GEMINI_API_KEY", "test-key"))
        client = MagicMock()
        if provider == "anthropic":
            client.messages.create = AsyncMock(return_value=MagicMock(content=[MagicMock(text=json.dumps(REPLY))]))
            stack.enter_context(patch("app.integrations.anthropic_client._client", client))
        else:
            client.aio.models.generate_content = AsyncMock(return_value=MagicMock(text=json.dumps(REPLY)))
            stack.enter_context(patch("app.integrations.gemini._client", client))
            part = stack.enter_context(patch("app.integrations.gemini.types.Part.from_bytes", MagicMock(side_effect=lambda **kw: kw)))
        fn = clip_copy.get_copy_generator(provider)
        out = await fn("Attached media: 2 images.", BVP, 0, generation_mode="generate", source_mode=SOURCE_MODE_MEDIA, images=images)
    if provider == "anthropic":
        return out, client.messages.create.await_args.kwargs["messages"][0]["content"]
    return out, client.aio.models.generate_content.await_args.kwargs["contents"]


async def test_anthropic_sends_image_blocks_before_the_prompt():
    out, content = await _run("anthropic", IMAGES)
    assert [b["type"] for b in content] == ["image", "image", "text"]
    assert content[0]["source"]["type"] == "base64" and content[0]["source"]["media_type"] == "image/jpeg"
    assert "SOURCE FOR THESE POSTS (the author's own images or video)" in content[2]["text"]
    for text in out.values():
        assert "--" not in text and "—" not in text


async def test_gemini_sends_image_parts_before_the_prompt():
    _, contents = await _run("gemini", IMAGES)
    assert isinstance(contents, list) and len(contents) == 3
    assert contents[0] == {"data": IMAGES[0]["data"], "mime_type": "image/jpeg"}
    assert "SOURCE FOR THESE POSTS (the author's own images or video)" in contents[2]


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
async def test_without_images_the_prompt_is_sent_as_before(provider):
    _, content = await _run(provider, None)
    assert isinstance(content, str)


# ── Job media mode ───────────────────────────────────────────────────────────


class MediaDB(FakeDB):
    def __init__(self, job, campaign, client, items):
        super().__init__(job, campaign, client)
        self.items = items
        self.posts = []

    async def execute(self, stmt):
        rows = {MediaItem: self.items, CampaignPost: self.posts}
        if isinstance(stmt, Select) and stmt.column_descriptions[0]["entity"] in rows:
            result = MagicMock()
            result.scalars.return_value.all.return_value = list(rows[stmt.column_descriptions[0]["entity"]])
            return result
        return await super().execute(stmt)


def _media_fixtures(items, note="Our new mug is here"):
    campaign = Campaign(
        id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump=note, status="pending_approval",
        campaign_type="social_only", origin={"type": "media", "platforms": ["instagram", "x"], "item_count": len(items)},
    )
    job = Job(id=uuid.uuid4(), job_type="clip_copy_generation", status="pending", campaign_id=campaign.id)
    client = Client(id=campaign.client_id, user_id=uuid.uuid4(), name="Acme", brand_voice_profile=BVP, voice_samples=None)
    return job, campaign, client


def _image(i, alt=None, ext="jpg"):
    return MediaItem(
        id=uuid.uuid4(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url=f"https://cdn/{i}.{ext}", alt=alt,
        media_type="image", position=i, meta={"storage_bucket": "article-images", "storage_path": f"c/{i}_p.{ext}"},
    )


async def test_media_job_writes_from_the_note_with_up_to_four_images_and_their_alt_text():
    items = [_image(i, alt="A mug" if i == 0 else None) for i in range(6)]
    job, campaign, client = _media_fixtures(items)
    db = MediaDB(job, campaign, client, items)
    generate = AsyncMock(return_value=dict(REPLY))
    download = AsyncMock(return_value=b"\xff\xd8\xffbytes")
    written = []

    async def fake_write(db_, campaign_id, texts):
        written.append(dict(texts))
        return list(texts)

    with patch.object(clip_copy.supabase_storage, "download_file", download), patch.object(
        clip_copy, "write_texts", fake_write
    ), patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, db, generate=generate)
    assert job.status == "complete"
    kwargs = generate.await_args.kwargs
    assert kwargs["source_mode"] == SOURCE_MODE_MEDIA and len(kwargs["images"]) == 4
    assert kwargs["images"][0]["media_type"] == "image/jpeg"
    source = generate.await_args.args[0]
    assert "Attached media: 6 images." in source and "Image 1 alt text: A mug" in source
    assert "Image 1, Image 2, Image 3, Image 4." in source
    assert "Author's note: Our new mug is here" in source
    assert download.await_count == 4 and download.await_args_list[0].args == ("article-images", "c/0_p.jpg")
    assert set(written[0]) == {"instagram", "x"}  # only the chosen platforms


async def test_a_video_with_no_note_is_written_without_images_and_an_unreadable_image_is_left_out():
    video = MediaItem(id=uuid.uuid4(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="https://cdn/v.mp4",
                      media_type="video", position=0, meta={"status": "ready"})
    job, campaign, client = _media_fixtures([video], note="")
    generate = AsyncMock(return_value=dict(REPLY))
    with patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, [video]), generate=generate)
    assert job.status == "complete"
    assert "images" not in generate.await_args.kwargs
    assert "1 video" in generate.await_args.args[0] and "Author's note: none." in generate.await_args.args[0]

    items = [_image(0), _image(1)]
    job, campaign, client = _media_fixtures(items)
    generate = AsyncMock(return_value=dict(REPLY))
    with patch.object(clip_copy.supabase_storage, "download_file", AsyncMock(side_effect=[RuntimeError("x"), b"ok"])), \
         patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, items), generate=generate)
    assert job.status == "complete" and len(generate.await_args.kwargs["images"]) == 1


async def test_alt_text_names_the_right_image_when_the_first_download_fails():
    items = [_image(0, alt="First mug"), _image(1, alt="Second mug"), _image(2)]
    job, campaign, client = _media_fixtures(items)
    generate = AsyncMock(return_value=dict(REPLY))
    download = AsyncMock(side_effect=[RuntimeError("x"), b"two", b"three"])
    with patch.object(clip_copy.supabase_storage, "download_file", download), \
         patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, items), generate=generate)
    source = generate.await_args.args[0]
    assert [i["data"] for i in generate.await_args.kwargs["images"]] == [b"two", b"three"]
    assert "in this order: Image 2, Image 3." in source
    assert "Image 1 alt text: First mug" in source and "Image 2 alt text: Second mug" in source


async def test_the_model_is_not_told_about_covers_of_a_video():
    # Story 36-8a: neither the cover in use nor a replaced one is an image of the Campaign.
    cover = _image(0, alt="A loaf")
    items = [cover, _image(1, alt="Our mug"), _image(2, alt="Frame at 0:04.2 of v.mp4"), _image(3, alt="Our cup")]
    job, campaign, client = _media_fixtures(items)
    db = MediaDB(job, campaign, client, items)
    db.posts = [CampaignPost(
        campaign_id=campaign.id, client_id=campaign.client_id, platform="instagram", post_format="reel",
        media_refs=["a-video"], content={"cover_media_id": str(cover.id)},
    )]
    download = AsyncMock(side_effect=[b"one", b"two"])
    with patch.object(clip_copy.supabase_storage, "download_file", download):
        source = await clip_copy.media_source(db, campaign)
    assert [call.args[1] for call in download.await_args_list] == ["c/1_p.jpg", "c/3_p.jpg"]
    for text in (source.text, source.text_without_images):
        assert "Attached media: 2 images." in text
        assert "Image 1 alt text: Our mug" in text and "Image 2 alt text: Our cup" in text
        assert "Frame at" not in text and "loaf" not in text


async def test_images_over_the_size_limits_are_left_out():
    big = b"x" * (clip_copy.MEDIA_IMAGE_MAX_BYTES + 1)
    fits = b"y" * (clip_copy.MEDIA_IMAGE_MAX_BYTES - 10)
    items = [_image(i) for i in range(7)]
    job, campaign, client = _media_fixtures(items)
    generate = AsyncMock(return_value=dict(REPLY))
    # One over the per-image limit, then four that fit alone; the fourth would pass the 12 MB total.
    download = AsyncMock(side_effect=[big, fits, fits, fits, fits, b"small", b"unused"])
    with patch.object(clip_copy.supabase_storage, "download_file", download), \
         patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, items), generate=generate)
    images = generate.await_args.kwargs["images"]
    assert [len(i["data"]) for i in images] == [len(fits)] * 3 + [5]
    assert sum(len(i["data"]) for i in images) <= clip_copy.MEDIA_IMAGES_TOTAL_MAX_BYTES
    assert len(images) <= 4 and download.await_count == 6
    assert "in this order: Image 2, Image 3, Image 4, Image 6." in generate.await_args.args[0]


async def test_a_refusal_with_images_retries_once_without_them():
    items = [_image(0, alt="A mug")]
    job, campaign, client = _media_fixtures(items)
    generate = AsyncMock(side_effect=[ValueError("image refused"), dict(REPLY)])
    with patch.object(clip_copy.supabase_storage, "download_file", AsyncMock(return_value=b"jpeg")), \
         patch.object(clip_copy, "write_leg_captions", AsyncMock(return_value=[])):
        await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, items), generate=generate)
    assert job.status == "complete" and generate.await_count == 2
    first, second = generate.await_args_list
    assert "images" in first.kwargs and "images" not in second.kwargs
    assert second.kwargs["source_mode"] == SOURCE_MODE_MEDIA
    assert "Images shown" not in second.args[0] and "Image 1 alt text: A mug" in second.args[0]
    assert "Author's note: Our new mug is here" in second.args[0]


async def test_a_refusal_without_images_is_not_retried():
    video = MediaItem(id=uuid.uuid4(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), url="https://cdn/v.mp4",
                      media_type="video", position=0, meta={"status": "ready"})
    job, campaign, client = _media_fixtures([video])
    generate = AsyncMock(side_effect=ValueError("bad"))
    await clip_copy.run_clip_copy(job.id, MediaDB(job, campaign, client, [video]), generate=generate)
    assert job.status == "failed" and generate.await_count == 1


async def test_image_legs_get_captions_only_while_they_hold_their_exact_seed():
    def leg(platform, fmt, refs, content=None):
        seed = clip_copy.seed_content(platform, fmt, len(refs))
        return CampaignPost(
            id=uuid.uuid4(), campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform=platform, post_format=fmt,
            status="pending", media_refs=refs, content=content if content is not None else validate_content(PostFormat(fmt), seed),
        )

    refs = [str(uuid.uuid4()) for _ in range(3)]
    edited = validate_content(PostFormat.multi_image, {"caption": "Mine", "slides": [{}, {}, {}]})
    legs = [
        leg("instagram", "carousel", refs),
        leg("linkedin", "multi_image", refs, content=edited),
        leg("facebook_page", "story", refs[:1]),  # a Story shows no caption
        leg("x", "multi_image", refs[:2]),
    ]
    db = SeedGuardDB(legs)
    with patch.object(clip_copy, "list_campaign_posts_for_campaign", AsyncMock(return_value=legs)):
        written = await clip_copy.write_leg_captions(db, uuid.uuid4(), {"instagram": "IG", "linkedin": "LI", "facebook_page": "FB", "x": "X"})
    assert written == ["instagram", "x"]
    assert legs[0].content["caption"] == "IG" and legs[3].content["caption"] == "X"
    # The user's LinkedIn caption is kept: the guarded update matches only the exact seed.
    assert legs[1].content == edited


class SeedGuardDB:
    """Applies ``write_leg_captions``' guarded update like Postgres: only where content equals the seed."""

    def __init__(self, legs):
        self.legs = {str(leg.id): leg for leg in legs}

    async def execute(self, stmt):
        from sqlalchemy.dialects import postgresql

        params = stmt.compile(dialect=postgresql.dialect()).params
        leg = self.legs[str(params["id_1"])]
        result = MagicMock()
        result.rowcount = 0
        if leg.content == params["content_1"]:
            leg.content = params["content"]
            result.rowcount = 1
        return result


async def test_a_media_campaign_is_a_copy_job_campaign_and_others_are_not():
    assert clip_copy.is_copy_job_campaign(Campaign(origin={"type": "media"}, brain_dump="", client_id=uuid.uuid4()))
    assert clip_copy.is_media_campaign(Campaign(origin={"type": "media"}, brain_dump="", client_id=uuid.uuid4()))
    assert not clip_copy.is_copy_job_campaign(Campaign(origin={"type": "other"}, brain_dump="", client_id=uuid.uuid4()))
    assert clip_copy.chosen_text_columns(Campaign(origin={"type": "media", "platforms": ["threads"]}, brain_dump="", client_id=uuid.uuid4())) == {"threads": "threads_post"}


# ── Origin and Content source ────────────────────────────────────────────────


def test_campaign_response_keeps_a_media_origin():
    assert CampaignResponse._origin_or_none({"type": "media", "platforms": ["x"], "item_count": 2}) is not None
    assert CampaignResponse._origin_or_none({"type": "unknown"}) is None
    from app.schemas.campaign import CampaignOrigin

    origin = CampaignOrigin.model_validate({"type": "media", "platforms": ["x"], "item_count": 2, "copy_job_id": str(uuid.uuid4())})
    assert origin.type == "media" and origin.item_count == 2 and origin.platforms == ["x"]


def test_dashboard_title_keeps_a_media_origin():
    from app.schemas.dashboard import DashboardCampaignTitle

    assert DashboardCampaignTitle._origin_or_none({"type": "media"}) == {"type": "media"}


def test_content_lists_a_media_campaign_as_from_media_and_its_copy_job_as_writing():
    assert campaign_list.campaign_source(MagicMock(origin={"type": "media"}, roadmap_id=None)) == "media"
    # The writing rule counts open copy jobs by job type, which media Campaigns share with clips.
    from app.services.clipping.clip_campaign import CLIP_COPY_JOB_TYPE

    sql = str(campaign_list.active_copy_job_condition(clip_copy._utcnow()).compile())
    assert "jobs.job_type" in sql and CLIP_COPY_JOB_TYPE == "clip_copy_generation"


# ── Guards shared with clip Campaigns ────────────────────────────────────────

CR = "app.routers.campaigns"


def _campaign(client_id, status="pending_approval"):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = client_id
    c.status = status
    c.origin = {"type": "media", "platforms": ["x"]}
    for col in ("x_post", "linkedin_post", "instagram_caption", "facebook_post", "threads_post"):
        setattr(c, col, None)
    return c


def _owner():
    user_id = uuid.uuid4()
    client = MagicMock()
    client.id, client.user_id = uuid.uuid4(), user_id
    return user_id, client


async def test_approve_waits_for_the_media_copy_job():
    from app.routers.campaigns import approve_campaign

    user_id, client = _owner()
    campaign = _campaign(client.id)
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ), patch(f"{CR}.clip_copy.active_copy_job", AsyncMock(return_value=MagicMock())):
        with pytest.raises(HTTPException) as exc:
            await approve_campaign(campaign.id, {"user_id": str(user_id)}, AsyncMock())
    assert exc.value.status_code == 409 and exc.value.detail["error"]["code"] == "CLIP_COPY_RUNNING"


async def test_regenerate_and_revoice_point_media_campaigns_to_the_retry():
    from app.routers.campaigns import regenerate_campaign, revoice_campaign

    user_id, client = _owner()
    campaign = _campaign(client.id, status="rejected")
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ):
        for route in (regenerate_campaign, revoice_campaign):
            with pytest.raises(HTTPException) as exc:
                await route(campaign.id, BackgroundTasks(), {"user_id": str(user_id)}, AsyncMock())
            assert exc.value.status_code == 409
            assert "made from your media" in exc.value.detail["error"]["message"]
            assert exc.value.detail["error"]["code"] == "MEDIA_CAMPAIGN_USE_RETRY"


async def test_retry_route_starts_the_copy_job_for_a_media_campaign():
    from app.routers.campaigns import retry_clip_copy

    user_id, client = _owner()
    campaign = _campaign(client.id)
    job = MagicMock(id=uuid.uuid4())
    tasks = BackgroundTasks()
    with patch(f"{CR}.get_campaign", AsyncMock(return_value=campaign)), patch(
        f"{CR}.get_client", AsyncMock(return_value=client)
    ), patch(f"{CR}.check_trial_not_expired", AsyncMock()), patch(
        f"{CR}.clip_copy.ensure_copy_job", AsyncMock(return_value=(job, True))
    ):
        res = await retry_clip_copy(campaign.id, tasks, {"user_id": str(user_id)}, AsyncMock())
    assert res.job_id == job.id and len(tasks.tasks) == 1
