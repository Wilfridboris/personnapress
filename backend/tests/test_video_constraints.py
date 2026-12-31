"""Story 29.1: the per-platform video constraint-map (AD-9, OQ-7)."""

import dataclasses

import pytest

from app.db.repositories.models import Platform, PostFormat
from app.schemas.campaign import VideoLimits
from app.services import video_constraints as vc
from app.services.platform_limits import THREADS_CAROUSEL_RANGE
from app.services.post_formats import PUBLISHABLE_FORMATS_BY_PLATFORM, VALID_FORMATS_BY_PLATFORM
from app.services.video_constraints import (
    PLANNED_VIDEO_CONSTRAINTS,
    REQUIRED_FIELDS,
    VIDEO_CONSTRAINTS,
    IngestMethod,
    VideoMetadata,
    check_video,
    format_bytes,
    format_duration,
    planned_video_constraints,
    validate_video,
    video_constraints,
    video_constraints_complete,
    video_format_blocker,
    video_limits_payload,
)

EPIC_29_KEYS = {
    ("instagram", "reel"),
    ("instagram", "story"),
    ("facebook_page", "reel"),
    ("facebook_page", "story"),
    ("x", "video"),
    ("linkedin", "video"),
    ("threads", "video"),
    ("threads", "carousel"),
    ("youtube", "short"),
}

# Pairs that only ever carry video (a Story or a Threads carousel may also hold images).
VIDEO_ONLY_FORMATS = {PostFormat.reel.value, PostFormat.video.value, PostFormat.short.value}


def _good(**overrides) -> VideoMetadata:
    base = dict(
        duration_seconds=30.0,
        width=1080,
        height=1920,
        container="mp4",
        video_codec="h264",
        audio_codec="aac",
        frame_rate=30.0,
        byte_size=20_000_000,
        has_audio=True,
    )
    base.update(overrides)
    return VideoMetadata(**base)


# --- shape of the map -------------------------------------------------------


def test_map_covers_every_epic_29_format_and_nothing_else():
    assert set(VIDEO_CONSTRAINTS) == EPIC_29_KEYS


def test_keys_use_existing_enum_values_so_no_migration_is_needed():
    platforms = {p.value for p in Platform}
    formats = {f.value for f in PostFormat}
    for platform, fmt in VIDEO_CONSTRAINTS:
        assert platform in platforms
        assert fmt in formats


def test_entries_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        vc.INSTAGRAM_REEL.max_bytes = 1  # type: ignore[misc]
    assert isinstance(vc.INSTAGRAM_REEL.containers, frozenset)


def test_every_entry_cites_a_dated_official_source():
    for entry in [*VIDEO_CONSTRAINTS.values(), *PLANNED_VIDEO_CONSTRAINTS.values()]:
        assert entry.sources
        for source in entry.sources:
            assert source.url.startswith("https://")
            assert source.checked_on == (
                vc.YOUTUBE_CHECKED_ON if entry.platform == "youtube" else vc.VIDEO_CONSTRAINTS_CHECKED_ON
            )


def test_complete_flag_matches_known_fields():
    """An entry is complete only when every required field is actually set."""
    def known(entry, name):
        if name == "aspect_ratio":
            return entry.min_aspect_ratio is not None or entry.max_aspect_ratio is not None
        if name == "dimensions":
            if entry is vc.YOUTUBE_SHORT:  # Google documents that it has none, and the entry says so
                return any("size in pixels" in note for note in entry.notes)
            return any(
                v is not None for v in (entry.min_width, entry.max_width, entry.min_height, entry.max_height)
            )
        value = getattr(entry, name)
        return bool(value) if isinstance(value, frozenset) else value is not None

    for entry in [*VIDEO_CONSTRAINTS.values(), *PLANNED_VIDEO_CONSTRAINTS.values()]:
        for name in REQUIRED_FIELDS:
            if name in entry.missing:
                assert not known(entry, name), (entry.key, name)
            else:
                assert known(entry, name), (entry.key, name)


def test_verified_values():
    assert vc.INSTAGRAM_REEL.max_duration_seconds == 900
    assert vc.INSTAGRAM_REEL.min_duration_seconds == 3
    assert vc.INSTAGRAM_REEL.max_bytes == 300_000_000
    assert vc.INSTAGRAM_VIDEO_STORY.max_duration_seconds == 60
    assert vc.INSTAGRAM_VIDEO_STORY.max_bytes == 100_000_000
    assert vc.FACEBOOK_REEL.max_duration_seconds == 90
    assert vc.FACEBOOK_VIDEO_STORY.max_duration_seconds == 60
    assert vc.X_VIDEO.max_duration_seconds == 1200
    assert vc.X_VIDEO.max_bytes == 8_000_000_000
    assert vc.LINKEDIN_VIDEO.max_bytes == 500_000_000
    assert vc.LINKEDIN_VIDEO.min_bytes == 75_000
    assert vc.THREADS_VIDEO.max_duration_seconds == 300
    assert vc.THREADS_VIDEO.max_bytes == 1_000_000_000
    assert THREADS_CAROUSEL_RANGE.min_items == 2 and THREADS_CAROUSEL_RANGE.max_items == 20


def test_ingest_methods_decide_the_publish_flows():
    assert vc.INSTAGRAM_REEL.ingest is IngestMethod.PULL_URL
    assert vc.INSTAGRAM_VIDEO_STORY.ingest is IngestMethod.PULL_URL
    assert vc.THREADS_VIDEO.ingest is IngestMethod.PULL_URL
    assert vc.FACEBOOK_REEL.ingest is IngestMethod.UPLOAD_SESSION
    assert vc.FACEBOOK_VIDEO_STORY.ingest is IngestMethod.UPLOAD_SESSION
    assert vc.X_VIDEO.ingest is IngestMethod.PUSH_CHUNKS
    assert vc.LINKEDIN_VIDEO.ingest is IngestMethod.PUSH_CHUNKS


def test_no_epic_29_format_needs_a_new_scope():
    for entry in VIDEO_CONSTRAINTS.values():
        assert entry.new_scopes == (), entry.key


def test_minimum_above_maximum_is_refused():
    with pytest.raises(ValueError):
        dataclasses.replace(vc.INSTAGRAM_REEL, min_duration_seconds=1000)
    with pytest.raises(ValueError):
        dataclasses.replace(vc.INSTAGRAM_REEL, missing=("bitrate",))


# --- lookup and planned entries ----------------------------------------------


def test_lookup_accepts_strings_and_enums():
    assert video_constraints("instagram", "reel") is vc.INSTAGRAM_REEL
    assert video_constraints("instagram", PostFormat.reel) is vc.INSTAGRAM_REEL
    assert video_constraints("instagram", "feed") is None
    assert video_constraints("x", "multi_image") is None


def test_planned_epic_32_entries_are_recorded_but_never_registered():
    assert set(PLANNED_VIDEO_CONSTRAINTS) == {("tiktok", "video")}
    for entry in PLANNED_VIDEO_CONSTRAINTS.values():
        assert entry.planned_epic == 32
        assert video_constraints(entry.platform, entry.post_format) is None
        assert video_limits_payload(entry.platform, entry.post_format) is None
        assert entry.platform not in VALID_FORMATS_BY_PLATFORM
        assert entry.platform not in {p.value for p in Platform}
    assert planned_video_constraints("tiktok", "video") is vc.TIKTOK_VIDEO
    assert vc.TIKTOK_VIDEO.new_scopes == ("video.publish",)


# --- phase gate (AC 3) -------------------------------------------------------


def _incomplete(entry):
    """The entry as Story 29.1 left it: no documented maximum file size."""
    return dataclasses.replace(entry, max_bytes=None, max_bytes_source=None, missing=("max_bytes",))


def test_incomplete_entries_block_their_format(monkeypatch):
    # Story 29.6 filled Facebook's size with the app cap; an entry that still
    # lacks a required field must keep blocking its format.
    incomplete = dict(VIDEO_CONSTRAINTS)
    incomplete[("facebook_page", "reel")] = _incomplete(vc.FACEBOOK_REEL)
    monkeypatch.setattr(vc, "VIDEO_CONSTRAINTS", incomplete)
    assert not video_constraints_complete("facebook_page", "reel")
    message = video_format_blocker("facebook_page", "reel")
    assert message is not None
    assert "Facebook Reels" in message and "maximum file size" in message
    assert video_limits_payload("facebook_page", "reel")["complete"] is False


def test_publishable_guard_fails_for_an_incomplete_video_pair(monkeypatch):
    """29.1's guard stays meaningful: an incomplete publishable video pair is caught."""
    incomplete = dict(VIDEO_CONSTRAINTS)
    incomplete[("facebook_page", "reel")] = _incomplete(vc.FACEBOOK_REEL)
    monkeypatch.setattr(vc, "VIDEO_CONSTRAINTS", incomplete)
    assert PostFormat.reel in PUBLISHABLE_FORMATS_BY_PLATFORM["facebook_page"]
    with pytest.raises(AssertionError):
        test_every_publishable_video_format_has_complete_constraints()


def test_facebook_size_is_the_app_cap_and_says_so():
    """Story 29.6: Meta documents no maximum, so the app's own cap is enforced and labelled."""
    for entry in (vc.FACEBOOK_REEL, vc.FACEBOOK_VIDEO_STORY):
        assert entry.complete
        assert entry.max_bytes == vc.VIDEO_UPLOAD_DEFAULT_MAX_BYTES
        assert entry.max_bytes_source == vc.APP_UPLOAD_CAP_SOURCE
        assert "not documented by Meta" in entry.max_bytes_source
    messages = check_video(vc.FACEBOOK_REEL, _good(byte_size=vc.VIDEO_UPLOAD_DEFAULT_MAX_BYTES + 1))
    assert messages == [
        "This video file is 1,000,000,001 bytes. PersonPress accepts Facebook Reels files up to 1 GB."
    ]
    assert "Up to 1 GB (the PersonPress limit)" in vc.requirements_summary(vc.FACEBOOK_REEL)
    # An app-cap entry never raises the upload cap it comes from.
    assert vc.largest_complete_max_bytes() == vc.YOUTUBE_SHORT.max_bytes


def test_facebook_size_follows_the_configured_upload_cap(monkeypatch):
    """One number: the Facebook fit uses the same cap the upload enforces."""
    from app.core.config import settings

    for configured, expected in ((2_000_000_000, 2_000_000_000), (500_000_000, 500_000_000), (None, 1_000_000_000)):
        monkeypatch.setattr(settings, "VIDEO_UPLOAD_MAX_BYTES", configured)
        cap = vc.video_upload_max_bytes(settings.VIDEO_UPLOAD_MAX_BYTES)
        assert cap == expected
        assert vc.effective_max_bytes(vc.FACEBOOK_REEL) == cap
        assert check_video(vc.FACEBOOK_REEL, _good(byte_size=cap)) == []
        assert check_video(vc.FACEBOOK_REEL, _good(byte_size=cap + 1))
        assert video_limits_payload("facebook_page", "reel")["max_bytes"] == cap
    # A documented platform limit is never moved by the setting.
    monkeypatch.setattr(settings, "VIDEO_UPLOAD_MAX_BYTES", 2_000_000_000)
    assert vc.effective_max_bytes(vc.INSTAGRAM_REEL) == vc.INSTAGRAM_REEL.max_bytes


def test_complete_entries_do_not_block():
    for key in (
        ("instagram", "reel"), ("instagram", "story"), ("x", "video"),
        ("linkedin", "video"), ("threads", "video"), ("threads", "carousel"),
        ("facebook_page", "reel"), ("facebook_page", "story"),
    ):
        assert video_constraints_complete(*key)
        assert video_format_blocker(*key) is None


def test_unknown_pair_blocks():
    assert video_format_blocker("instagram", "video") is not None
    assert not video_constraints_complete("instagram", "video")


def test_only_shipped_video_formats_are_selectable():
    # Story 29.4 made the Instagram Reel selectable; every other video-only
    # format stays unselectable until its own story ships it.
    shipped = {
        ("instagram", PostFormat.reel.value),
        ("facebook_page", PostFormat.reel.value),
        ("x", PostFormat.video.value),  # Story 29.8
        ("linkedin", PostFormat.video.value),  # Story 29.9
        ("threads", PostFormat.video.value),  # Story 29.10
        ("youtube", PostFormat.short.value),  # Story 32-5
    }
    for platform, formats in VALID_FORMATS_BY_PLATFORM.items():
        values = {f.value for f in formats}
        unshipped = {v for v in values & VIDEO_ONLY_FORMATS if (platform, v) not in shipped}
        assert not unshipped, platform
    # Story 29.10 shipped the Threads Carousel (images and videos mixed).
    assert PostFormat.carousel in VALID_FORMATS_BY_PLATFORM["threads"]


def test_every_publishable_video_format_has_complete_constraints():
    """The guard later stories trip: a video pair may only become publishable once complete."""
    for platform, formats in PUBLISHABLE_FORMATS_BY_PLATFORM.items():
        for fmt in formats:
            value = fmt.value if hasattr(fmt, "value") else fmt
            if value in VIDEO_ONLY_FORMATS or (platform, value) == ("threads", "carousel"):
                assert video_format_blocker(platform, value) is None, (platform, value)


# --- validation --------------------------------------------------------------


def test_a_fitting_video_passes_every_complete_format():
    video = _good(width=1080, height=1920, duration_seconds=30, byte_size=20_000_000)
    for key, entry in VIDEO_CONSTRAINTS.items():
        assert check_video(entry, video) == [], key
        if entry.complete:
            assert validate_video(*key, video) == [], key
        else:
            assert validate_video(*key, video) == [video_format_blocker(*key)], key


def test_too_long_names_the_limit_in_plain_words():
    messages = validate_video("instagram", "reel", _good(duration_seconds=200 + 15 * 60))
    assert messages == [
        "This video is 18 minutes 20 seconds long. Instagram Reels can be at most 15 minutes long."
    ]
    # Just over the limit never reads the same as the limit.
    assert validate_video("instagram", "reel", _good(duration_seconds=900.4)) == [
        "This video is 15 minutes 1 second long. Instagram Reels can be at most 15 minutes long."
    ]
    assert validate_video("instagram", "story", _good(duration_seconds=200)) == [
        "This video is 3 minutes 20 seconds long. Instagram video Stories can be at most 1 minute long."
    ]


def test_too_short():
    assert check_video(vc.FACEBOOK_REEL, _good(duration_seconds=2)) == [
        "This video is 2 seconds long. Facebook Reels must be at least 3 seconds long."
    ]


def test_too_big():
    assert validate_video("instagram", "reel", _good(byte_size=412_000_000)) == [
        "This video file is 412 MB. Instagram Reels accept files up to 300 MB."
    ]
    assert validate_video("instagram", "reel", _good(byte_size=300_040_000)) == [
        "This video file is 300,040,000 bytes. Instagram Reels accept files up to 300 MB."
    ]
    assert validate_video("linkedin", "video", _good(byte_size=10_000, width=1080, height=1080)) == [
        "This video file is 10 KB. LinkedIn videos need a file of at least 75 KB."
    ]


def test_wrong_file_type_and_formats():
    messages = validate_video(
        "instagram", "reel", _good(container="matroska,webm", video_codec="vp9", audio_codec="opus")
    )
    assert messages == [
        "This video is a WEBM file. Instagram Reels accept MP4 or MOV files.",
        "This video uses the VP9 video format. Instagram Reels accept H.264 or HEVC (H.265) video, "
        "so export it again in one of those formats.",
        "The sound in this video uses the OPUS format. Instagram Reels accept AAC sound, "
        "so export it again with AAC sound.",
    ]


def test_probe_names_are_normalized():
    video = _good(container="mov,mp4,m4a,3gp,3g2,mj2", video_codec="hvc1", audio_codec="mp4a")
    assert validate_video("instagram", "reel", video) == []
    assert validate_video("threads", "video", _good(container="qt")) == []


def test_silent_video_skips_the_sound_check():
    assert validate_video("instagram", "reel", _good(has_audio=False, audio_codec=None)) == []


def test_facebook_needs_vertical_nine_sixteen():
    assert check_video(vc.FACEBOOK_REEL, _good(width=1920, height=1080)) == [
        "This video is 1,920 by 1,080 pixels, a landscape 16:9 shape. "
        "Facebook Reels need a vertical 9:16 video."
    ]
    assert check_video(vc.FACEBOOK_VIDEO_STORY, _good(width=720, height=1280)) == []


def test_facebook_minimum_size():
    messages = check_video(vc.FACEBOOK_REEL, _good(width=360, height=640))
    assert messages == [
        "This video is 360 pixels wide. Facebook Reels need at least 540 pixels wide.",
        "This video is 640 pixels tall. Facebook Reels need at least 960 pixels tall.",
    ]


def test_x_shape_range():
    assert validate_video("x", "video", _good(width=4000, height=1000)) == [
        "This video is 4,000 by 1,000 pixels, too wide for X videos. "
        "They accept shapes up to 3:1 (width to height)."
    ]


def test_instagram_width_cap():
    assert validate_video("instagram", "reel", _good(width=2160, height=3840)) == [
        "This video is 2,160 pixels wide. Instagram Reels accept at most 1,920 pixels wide."
    ]


def test_frame_rate():
    assert validate_video("instagram", "reel", _good(frame_rate=15)) == [
        "This video plays at 15 frames per second. Instagram Reels need 23 to 60 frames per second."
    ]
    assert validate_video("x", "video", _good(frame_rate=120)) == [
        "This video plays at 120 frames per second. X videos need at most 60 frames per second."
    ]


def test_unreadable_metadata_is_reported_not_passed():
    blank = VideoMetadata(None, None, None, None, None, None, None, None, has_audio=True)
    messages = validate_video("instagram", "reel", blank)
    assert len(messages) == 7
    assert all(m.startswith("We could not") for m in messages)


def test_unknown_pair_message():
    assert validate_video("instagram", "feed", _good()) == [
        "This video cannot be checked for this format yet, so it cannot be published here."
    ]


def test_planned_entries_can_be_checked_directly():
    assert check_video(vc.TIKTOK_VIDEO, _good()) == []
    assert check_video(vc.YOUTUBE_SHORT, _good(width=1920, height=1080)) != []


def test_messages_have_no_dashes_emoji_or_exclamation_marks():
    bad = VideoMetadata(9999, 50, 5000, "avi", "mpeg2", "mp3", 5, 50_000_000_000, True)
    blank = VideoMetadata(None, None, None, None, None, None, None, None, True)
    for entry in [*VIDEO_CONSTRAINTS.values(), *PLANNED_VIDEO_CONSTRAINTS.values()]:
        texts = check_video(entry, bad) + check_video(entry, blank) + vc.requirements_summary(entry)
        texts.append(vc._blocker_for(entry) or "")
        texts.append(video_format_blocker(entry.platform, entry.post_format) or "")
        texts.append(validate_video(entry.platform, entry.post_format, bad)[0])
        for text in texts:
            assert "—" not in text and "--" not in text and "–" not in text, text
            assert "!" not in text, text
            assert all(ord(ch) < 0x2000 for ch in text), text


def test_article_follows_the_label():
    assert validate_video("instagram", "reel", _good(container="avi"))[0].startswith("This video is an AVI file.")
    assert check_video(vc.LINKEDIN_VIDEO, _good(container="mov", width=1080, height=1080))[0].startswith(
        "This video is a MOV file."
    )
    assert check_video(vc.LINKEDIN_VIDEO, _good(container="ts", width=1080, height=1080))[0].startswith(
        "This video is an MPEG-TS file."
    )


def test_non_finite_metadata_is_unreadable():
    nan = float("nan")
    messages = validate_video("instagram", "reel", _good(duration_seconds=nan, frame_rate=float("inf")))
    assert "We could not read how long this video is. Instagram Reels need a video with a known length." in messages
    assert any(m.startswith("We could not read the frame rate") for m in messages)


def test_ntsc_frame_rates_count_as_the_whole_rate():
    assert check_video(vc.FACEBOOK_REEL, _good(frame_rate=23.976)) == []
    assert check_video(vc.FACEBOOK_REEL, _good(frame_rate=59.94)) == []
    assert check_video(vc.FACEBOOK_REEL, _good(frame_rate=23.5)) == [
        "This video plays at 23.5 frames per second. Facebook Reels need 24 to 60 frames per second."
    ]


def test_ranged_shapes_allow_encoder_rounding_and_report_too_tall():
    assert check_video(vc.LINKEDIN_VIDEO, _good(width=1078, height=1920)) == []
    assert check_video(vc.LINKEDIN_VIDEO, _good(width=600, height=1920)) == [
        "This video is 600 by 1,920 pixels, too tall for LinkedIn videos. "
        "They accept shapes down to 9:16 (width to height)."
    ]
    assert check_video(vc.LINKEDIN_VIDEO, _good(width=2560, height=1440)) == [
        "This video is 2,560 pixels wide. LinkedIn videos accept at most 1,920 pixels wide."
    ]


def test_mime_and_brand_names_normalize():
    assert vc.normalize_container("video/mp4; codecs=avc1") == "mp4"
    assert vc.normalize_container("mp42") == "mp4"
    assert vc.normalize_container("qt") == "mov"
    assert vc.normalize_container("  ") is None
    assert vc.normalize_codec("H.264") == "h264"


def test_lookup_accepts_platform_enums():
    assert video_constraints(Platform.instagram, PostFormat.reel) is vc.INSTAGRAM_REEL
    assert video_format_blocker(Platform.x, PostFormat.video) is None


def test_maps_are_read_only():
    with pytest.raises(TypeError):
        VIDEO_CONSTRAINTS[("instagram", "feed")] = vc.INSTAGRAM_REEL  # type: ignore[index]
    with pytest.raises(TypeError):
        PLANNED_VIDEO_CONSTRAINTS[("tiktok", "video")] = vc.INSTAGRAM_REEL  # type: ignore[index]


def test_entries_refuse_non_positive_ratios():
    with pytest.raises(ValueError):
        dataclasses.replace(vc.X_VIDEO, min_aspect_ratio=0)
    with pytest.raises(ValueError):
        dataclasses.replace(vc.X_VIDEO, recommended_aspect_ratio=(9, 0))


def test_threads_carousel_follows_threads_video():
    for name in ("containers", "video_codecs", "audio_codecs", "max_duration_seconds", "max_bytes",
                 "max_width", "min_frame_rate", "max_frame_rate", "min_aspect_ratio", "max_aspect_ratio"):
        assert getattr(vc.THREADS_CAROUSEL_VIDEO, name) == getattr(vc.THREADS_VIDEO, name), name


def test_post_format_state_carries_video_limits_on_story_legs_only():
    """The API surface: video_limits travels with the leg like media_limits."""
    import uuid

    from app.db.repositories.models import CampaignPost, CampaignPostStatus
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    def story_leg(platform):
        return CampaignPost(
            campaign_id=uuid.uuid4(),
            client_id=uuid.uuid4(),
            platform=platform,
            post_format=PostFormat.story,
            media_refs=[str(uuid.uuid4())],
            content={"caption": "", "slides": [{}]},
            status=CampaignPostStatus.pending,
            meta={},
        )

    ig = build_post_format_state("instagram", available_formats("instagram"), story_leg("instagram"))
    assert ig.video_limits is not None
    assert ig.video_limits.label == "Instagram video Stories"
    assert ig.video_limits.max_bytes == vc.INSTAGRAM_VIDEO_STORY.max_bytes
    assert ig.video_limits.complete is True
    assert ig.video_limits.summary == vc.requirements_summary(vc.INSTAGRAM_VIDEO_STORY)

    fb = build_post_format_state("facebook_page", available_formats("facebook_page"), story_leg("facebook_page"))
    assert fb.video_limits is not None and fb.video_limits.complete is True

    feed = build_post_format_state("instagram", available_formats("instagram"), None)
    assert feed.post_format == "feed"
    assert feed.video_limits is None
    assert "video_limits" in feed.model_dump()


def test_payload_includes_the_minimum_size():
    payload = video_limits_payload("linkedin", "video")
    assert payload["min_bytes"] == 75_000
    assert payload["audio_codecs"] == ["aac"]
    assert "75 KB to 500 MB" in payload["summary"]


def test_format_helpers():
    assert format_duration(200) == "3 minutes 20 seconds"
    assert format_duration(60) == "1 minute"
    assert format_duration(0.5) == "0.5 seconds"
    assert format_duration(3725) == "1 hour 2 minutes 5 seconds"
    assert format_bytes(300_000_000) == "300 MB"
    assert format_bytes(1_000_000_000) == "1 GB"
    assert format_bytes(75_000) == "75 KB"
    assert format_bytes(50) == "50 bytes"
    assert format_duration(0.97) == "0.97 seconds"
    assert format_duration(1.0) == "1 second"
    assert format_duration(900.4, round_up=True) == "15 minutes 1 second"


# --- API payload ---------------------------------------------------------------


def test_payload_carries_the_map_numbers_and_summary():
    payload = video_limits_payload("instagram", "reel")
    model = VideoLimits(**payload)
    assert model.max_bytes == vc.INSTAGRAM_REEL.max_bytes
    assert model.max_duration_seconds == vc.INSTAGRAM_REEL.max_duration_seconds
    assert model.containers == ["mov", "mp4"]
    assert model.container_summary == "MP4 or MOV"
    assert model.recommended_aspect_ratio == "9:16"
    assert model.complete is True
    assert model.summary == [
        "MP4 or MOV file",
        "H.264 or HEVC (H.265) video with AAC sound",
        "Up to 300 MB",
        "3 seconds to 15 minutes long",
        "Shapes from 1:100 to 10:1 (width to height)",
        "Vertical 9:16 works best",
        "At most 1,920 pixels wide",
        "23 to 60 frames per second",
    ]


def test_payload_marks_incomplete_formats():
    assert video_limits_payload("facebook_page", "reel")["complete"] is True
    assert video_limits_payload("instagram", "feed") is None
