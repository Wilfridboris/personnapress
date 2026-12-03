"""Plan My Week in the client timezone (spec-plan-my-week-timezone).

The slot rules run on the client's wall time; every slot comes back as naive
UTC. One test per service row of the I/O matrix, plus the zone helpers.
"""
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.services.roadmap import (
    client_zone,
    distribute_schedule,
    effective_week_start,
    load_zone,
    local_today,
    with_zone,
)

NY = ZoneInfo("America/New_York")


def _campaign(**fields):
    base = dict(blog_html=None, linkedin_post=None, x_post=None, instagram_caption=None, facebook_post=None)
    base.update(fields)
    return SimpleNamespace(id=uuid.uuid4(), **base)


# ── Zone helpers ──────────────────────────────────────────────────────────────

def test_load_zone_accepts_iana_names_and_refuses_the_rest():
    assert load_zone("America/New_York") == NY
    assert load_zone("Mars/Base") is None
    assert load_zone("") is None
    assert load_zone(None) is None
    assert load_zone("A" * 65) is None
    assert load_zone("../../etc/passwd") is None
    # Windows tzdata loads a wrong-case name that Linux does not: refused.
    assert load_zone("america/new_york") is None
    assert load_zone("AMERICA/NEW_YORK") is None
    assert load_zone(42) is None


def test_client_zone_falls_back_to_utc():
    assert client_zone(SimpleNamespace(roadmap_config={"timezone": "America/New_York"})) == NY
    assert client_zone(SimpleNamespace(roadmap_config=None)) is timezone.utc
    assert client_zone(SimpleNamespace(roadmap_config={"linkedin_count": 2})) is timezone.utc
    # A stored zone that no longer loads.
    assert client_zone(SimpleNamespace(roadmap_config={"timezone": "Old/Gone"})) is timezone.utc
    assert client_zone(None) is timezone.utc
    # A stored UTC name takes the exact UTC path.
    assert client_zone(SimpleNamespace(roadmap_config={"timezone": "UTC"})) is timezone.utc
    assert client_zone(SimpleNamespace(roadmap_config={"timezone": "Etc/UTC"})) is timezone.utc


def test_with_zone_keeps_a_good_stored_zone_and_drops_a_bad_one():
    counts = {"linkedin_count": 2}
    assert with_zone(counts, "Europe/Paris", {"timezone": "America/New_York"}) == {
        "linkedin_count": 2, "timezone": "Europe/Paris",
    }
    assert with_zone(counts, None, {"timezone": "America/New_York"})["timezone"] == "America/New_York"
    assert "timezone" not in with_zone(counts, None, {"timezone": "Old/Gone"})
    assert "timezone" not in with_zone(counts, None, {"timezone": 5})
    assert "timezone" not in with_zone(counts, None, None)
    assert counts == {"linkedin_count": 2}  # the input is not changed


# ── Matrix rows ───────────────────────────────────────────────────────────────

def test_new_york_plan_runs_on_local_hours():
    li, x = _campaign(linkedin_post="li"), _campaign(x_post="x")
    now = datetime(2026, 12, 1, 12, 0)  # approved the week before
    result = distribute_schedule([li, x], date(2026, 12, 7), now=now, tz=NY)
    assert result[li.id] == datetime(2026, 12, 7, 14, 0)  # 09:00 EST
    assert result[x.id] == datetime(2026, 12, 7, 13, 0)  # 08:00 EST


def test_no_zone_gives_the_utc_times():
    li, x = _campaign(linkedin_post="li"), _campaign(x_post="x")
    now = datetime(2026, 12, 1, 12, 0)
    assert distribute_schedule([li, x], date(2026, 12, 7), now=now) == {
        li.id: datetime(2026, 12, 7, 9, 0),
        x.id: datetime(2026, 12, 7, 8, 0),
    }
    assert distribute_schedule([li, x], date(2026, 12, 7), now=now, tz=timezone.utc) == (
        distribute_schedule([li, x], date(2026, 12, 7), now=now)
    )


def test_local_sunday_night_keeps_the_week_and_the_local_cutoff():
    # Sun 13 Dec 22:00 EST is Mon 14 Dec 03:00 UTC: in UTC the week is over,
    # locally it is not.
    now = datetime(2026, 12, 14, 3, 0)
    week = date(2026, 12, 7)
    assert effective_week_start(week, now) == date(2026, 12, 14)
    assert effective_week_start(week, now, NY) == week

    x = _campaign(x_post="x")
    lis = [_campaign(linkedin_post=f"li{i}") for i in range(3)]
    result = distribute_schedule([x, *lis], week, now=now, tz=NY)
    # 22:05 and 22:06 EST, then the next LinkedIn hour (23:06) is past 23:00
    # local: Monday from 08:00 EST.
    assert result[x.id] == datetime(2026, 12, 14, 3, 5)
    assert result[lis[0].id] == datetime(2026, 12, 14, 3, 6)
    assert result[lis[1].id] == datetime(2026, 12, 14, 13, 0)
    assert result[lis[2].id] == datetime(2026, 12, 14, 14, 0)


def _daily_linkedin(week_start: date) -> dict:
    lis = [_campaign(linkedin_post=f"li{i}") for i in range(7)]  # 7 posts: Mon to Sun
    now = datetime(2027, 1, 1, 12, 0)
    result = distribute_schedule(lis, week_start, now=now, tz=NY)
    return {result[c.id].date(): result[c.id] for c in lis}


def test_spring_forward_keeps_nine_local():
    by_day = _daily_linkedin(date(2027, 3, 8))
    assert by_day[date(2027, 3, 8)] == datetime(2027, 3, 8, 14, 0)  # Mon 09:00 EST
    assert by_day[date(2027, 3, 14)] == datetime(2027, 3, 14, 13, 0)  # Sun 09:00 EDT


def test_fall_back_keeps_nine_local():
    by_day = _daily_linkedin(date(2027, 11, 1))
    assert by_day[date(2027, 11, 1)] == datetime(2027, 11, 1, 13, 0)  # Mon 09:00 EDT
    assert by_day[date(2027, 11, 7)] == datetime(2027, 11, 7, 14, 0)  # Sun 09:00 EST


# ── Kept invariants on the UTC result ─────────────────────────────────────────

def test_local_slots_never_before_now_plus_five_and_never_share_a_minute():
    kinds = ["blog_html", "linkedin_post", "linkedin_post", "x_post", "x_post", "x_post",
             "instagram_caption", "facebook_post"]
    campaigns = [_campaign(**{k: "t"}) for k in kinds]
    now = datetime(2026, 12, 7, 15, 0)  # Mon 10:00 EST
    result = distribute_schedule(campaigns, date(2026, 12, 7), now=now, tz=NY)
    values = list(result.values())
    assert len(values) == len(set(values)) == len(campaigns)
    assert min(values) >= datetime(2026, 12, 7, 15, 5)
    for value in values:
        local = value.replace(tzinfo=timezone.utc).astimezone(NY)
        assert 8 <= local.hour <= 23


# ── Other offsets ─────────────────────────────────────────────────────────────

AUCKLAND = ZoneInfo("Pacific/Auckland")


def test_auckland_monday_while_utc_is_still_sunday():
    now = datetime(2026, 12, 13, 20, 0)  # Sun 20:00 UTC is Mon 14 Dec 09:00 NZDT
    assert local_today(AUCKLAND, now) == date(2026, 12, 14)
    assert local_today(timezone.utc, now) == date(2026, 12, 13)
    # The plan week of 7 Dec is over in Auckland, not in UTC.
    assert effective_week_start(date(2026, 12, 7), now) == date(2026, 12, 7)
    assert effective_week_start(date(2026, 12, 7), now, AUCKLAND) == date(2026, 12, 14)


def test_kolkata_half_hour_offset():
    li, x = _campaign(linkedin_post="li"), _campaign(x_post="x")
    result = distribute_schedule([li, x], date(2026, 12, 7), now=datetime(2026, 12, 1, 12, 0),
                                 tz=ZoneInfo("Asia/Kolkata"))
    assert result[li.id] == datetime(2026, 12, 7, 3, 30)  # 09:00 IST
    assert result[x.id] == datetime(2026, 12, 7, 2, 30)  # 08:00 IST


def test_local_cutoff_applies_when_it_crosses_the_utc_date():
    # Mon 7 Dec 22:50 EST is Tue 8 Dec 03:50 UTC. Eight LinkedIn posts: Monday
    # has two (09:00, 12:00), both passed. The first moves to 22:55 EST; the
    # second (23:55 EST) is past the local 23:00 cut-off, although 04:55 UTC
    # is early in the UTC day: it goes to Tuesday 08:00 EST.
    lis = [_campaign(linkedin_post=f"li{i}") for i in range(8)]
    result = distribute_schedule(lis, date(2026, 12, 7), now=datetime(2026, 12, 8, 3, 50), tz=NY)
    assert result[lis[0].id] == datetime(2026, 12, 8, 3, 55)
    assert result[lis[7].id] == datetime(2026, 12, 8, 13, 0)
