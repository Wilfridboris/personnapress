"""The demo-film seed's local guard and its transcript, clip and schedule builders (no database)."""

from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from scripts import seed_demo_video as seed

TALK = (
    "Most customers decide in the first week whether your product is worth the effort. "
    "If they go quiet by Friday, they rarely come back. "
    "Look at every step between sign-up and the first useful result."
)


def _clip(phrase: str, until: str, title: str = "A clip") -> dict:
    return {"phrase": phrase, "until": until, "title": title}


# ---------------------------------------------------------------------------
# Local guard


@pytest.mark.parametrize(
    ("database_url", "supabase_url"),
    [
        ("postgresql+asyncpg://u:p@localhost:54322/postgres", "http://localhost:54321"),
        ("postgresql+asyncpg://u:p@127.0.0.1:54322/postgres", "http://127.0.0.1:54321"),
    ],
)
def test_guard_passes_local_hosts(database_url, supabase_url):
    seed.check_local(database_url, supabase_url)


@pytest.mark.parametrize(
    ("database_url", "supabase_url", "named"),
    [
        ("postgresql+asyncpg://u:p@db.example.org:5432/postgres", "http://localhost:54321", "DATABASE_URL"),
        ("postgresql+asyncpg://u:p@localhost:54322/postgres", "https://abc.supabase.co", "SUPABASE_URL"),
        ("", "http://localhost:54321", "DATABASE_URL"),
        (None, "http://localhost:54321", "DATABASE_URL"),
        ("postgresql+asyncpg://u:p@localhost:54322/postgres", "", "SUPABASE_URL"),
        ("postgresql+asyncpg://u:p@localhost:54322/postgres", None, "SUPABASE_URL"),
        ("not a url", "http://localhost:54321", "DATABASE_URL"),
        ("postgresql://u:p@[::1/postgres", "http://localhost:54321", "DATABASE_URL"),
    ],
)
def test_guard_refuses_remote_and_empty_hosts(database_url, supabase_url, named):
    with pytest.raises(SystemExit) as exc:
        seed.check_local(database_url, supabase_url)
    assert named in str(exc.value)
    assert "Refusing to run" in str(exc.value)


def test_guard_reads_the_settings_the_app_uses(monkeypatch):
    from app.core import config

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:54322/postgres")
    monkeypatch.setattr(
        config,
        "settings",
        SimpleNamespace(DATABASE_URL="postgresql+asyncpg://u:p@db.example.org/postgres", SUPABASE_URL="http://localhost:54321"),
    )
    with pytest.raises(SystemExit, match="db.example.org"):
        seed._guard_local()

    monkeypatch.setattr(
        config,
        "settings",
        SimpleNamespace(DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1/postgres", SUPABASE_URL="http://127.0.0.1:54321"),
    )
    seed._guard_local()


# ---------------------------------------------------------------------------
# Transcript and clips


def test_transcript_words_cover_the_recording_inside_lead_and_tail():
    words, segments, text, ranges = seed.build_transcript(
        60.0, TALK, 1.0, 1.5, [_clip("Most customers decide", "come back.")]
    )
    assert words["text"] == TALK.split()
    assert words["start"][0] == pytest.approx(1.0)
    assert words["end"][-1] <= 60.0 - 1.5
    assert segments["first_word"] == [0, 14, 24]
    assert text == TALK
    (start, end) = ranges[0]
    assert start == pytest.approx(1.0)
    assert end - start >= seed.MIN_CLIP_SECONDS


def test_every_shipped_clip_is_at_least_the_editor_minimum():
    talk = seed.load_talk()
    _, _, _, ranges = seed.build_transcript(
        float(talk["seconds"]), talk["talk"], float(talk["leadSeconds"]), float(talk["tailSeconds"])
    )
    assert len(ranges) == len(seed.CLIPS)
    for start, end in ranges:
        assert end - start >= seed.MIN_CLIP_SECONDS


def test_missing_clip_phrase_raises_a_clear_message():
    with pytest.raises(SystemExit, match="start phrase.*Nobody reads"):
        seed.build_transcript(60.0, TALK, 1.0, 1.5, [_clip("Nobody reads", "come back.")])


def test_missing_clip_end_raises_a_clear_message():
    with pytest.raises(SystemExit, match="end text.*not in the script"):
        seed.build_transcript(60.0, TALK, 1.0, 1.5, [_clip("Most customers", "not in the script")])


def test_short_clip_raises():
    with pytest.raises(SystemExit, match="at least 15"):
        seed.build_transcript(20.0, TALK, 1.0, 1.5, [_clip("Most customers", "the effort.")])


def test_recording_too_short_for_lead_and_tail_raises():
    with pytest.raises(SystemExit, match="too short"):
        seed.build_transcript(2.0, TALK, 1.0, 1.5, [])


# ---------------------------------------------------------------------------
# Scheduled days


@pytest.mark.parametrize(
    "today",
    [date(2026, 12, 16), date(2026, 12, 20), date(2026, 12, 26), date(2026, 12, 27), date(2027, 3, 6), date(2027, 2, 21)],
)
def test_scheduled_days_share_one_week_row_inside_one_month(today):
    days = seed.scheduled_days(today, [1, 3, 5])
    assert all(d > today for d in days)
    sunday = days[0].toordinal() - 1
    assert {(d.toordinal() - sunday) for d in days} == {1, 3, 5}
    assert date.fromordinal(sunday).weekday() == 6
    assert date.fromordinal(sunday).month == date.fromordinal(sunday + 6).month


def test_scheduled_times_keep_wall_clock_hours_across_dst():
    tz = ZoneInfo("America/New_York")
    times = seed.scheduled_times(date(2027, 3, 6), tz)  # the week of the March DST change
    assert [t.hour for t in times] == [item["hour"] for item in seed.SCHEDULED]
    assert all(t.tzinfo is tz for t in times)
