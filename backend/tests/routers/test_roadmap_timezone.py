"""Plan My Week in the client timezone: router rows (spec-plan-my-week-timezone).

Create and Save settings store the browser zone in ``roadmap_config``; a
request without one keeps the stored zone; an unknown zone is a 422; the
review preview and approve run in the client's zone and agree.
"""
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.core.dependencies import get_current_user
from app.db.connection import get_session

from tests.routers.test_roadmap_approve import _approve, _campaign, _db, _get, _roadmap, _scalar

NY = ZoneInfo("America/New_York")
USER_ID = uuid.uuid4()


def _client(config=None):
    return SimpleNamespace(id=uuid.uuid4(), user_id=USER_ID, roadmap_config=config, updated_at=None)


def _create_body(**overrides):
    from app.routers.roadmaps import RoadmapCreateRequest

    fields = dict(
        brain_dump="A week of posts about our spring launch.",
        client_id=uuid.uuid4(),
        linkedin_count=2,
        blog_enabled=True,
    )
    fields.update(overrides)
    return RoadmapCreateRequest(**fields)


async def _create(client, body, now):
    from app.routers.roadmaps import create_roadmap

    db = AsyncMock()
    db.add = MagicMock()
    added: list = []
    db.add.side_effect = added.append
    with (
        patch("app.routers.roadmaps.get_client", AsyncMock(return_value=client)),
        patch("app.routers.roadmaps.check_trial_not_expired", AsyncMock()),
        patch("app.routers.roadmaps.check_roadmap_limit", AsyncMock()),
        patch("app.routers.roadmaps.utcnow", return_value=now),
    ):
        await create_roadmap(
            body=body, background_tasks=MagicMock(), current_user={"user_id": str(USER_ID)}, db=db,
        )
    return added[0]


# ── Create ────────────────────────────────────────────────────────────────────

async def test_create_late_monday_in_new_york_starts_this_week():
    # Mon 7 Dec 21:00 EST is Tue 8 Dec 02:00 UTC.
    client = _client()
    roadmap = await _create(client, _create_body(timezone="America/New_York"), datetime(2026, 12, 8, 2, 0))
    assert roadmap.week_start_date == date(2026, 12, 7)
    assert client.roadmap_config["timezone"] == "America/New_York"


async def test_create_without_a_zone_keeps_the_stored_one():
    client = _client({"linkedin_count": 1, "timezone": "America/New_York"})
    roadmap = await _create(client, _create_body(), datetime(2026, 12, 8, 2, 0))
    assert client.roadmap_config["timezone"] == "America/New_York"
    assert client.roadmap_config["linkedin_count"] == 2
    assert roadmap.week_start_date == date(2026, 12, 7)


async def test_create_in_auckland_when_utc_is_still_sunday():
    # Sun 13 Dec 20:00 UTC is Mon 14 Dec 09:00 in Auckland.
    client = _client()
    roadmap = await _create(client, _create_body(timezone="Pacific/Auckland"), datetime(2026, 12, 13, 20, 0))
    assert roadmap.week_start_date == date(2026, 12, 14)


async def test_create_drops_a_stored_zone_that_no_longer_loads():
    client = _client({"linkedin_count": 1, "timezone": "Old/Gone"})
    await _create(client, _create_body(), datetime(2026, 12, 8, 2, 0))
    assert "timezone" not in client.roadmap_config


async def test_create_with_no_zone_anywhere_uses_utc():
    client = _client()
    roadmap = await _create(client, _create_body(), datetime(2026, 12, 8, 2, 0))
    assert "timezone" not in client.roadmap_config
    assert roadmap.week_start_date == date(2026, 12, 14)  # UTC today is Tuesday


# ── Save settings ─────────────────────────────────────────────────────────────

async def _save(client, **fields):
    from app.routers.clients import RoadmapConfigRequest, patch_roadmap_config

    body = RoadmapConfigRequest(
        linkedin_count=3, twitter_count=1, blog_enabled=True, images_enabled=False, **fields,
    )
    db = _db(_scalar(None))
    with patch("app.routers.clients.get_client", AsyncMock(return_value=client)):
        return await patch_roadmap_config(
            client_id=client.id, body=body, current_user={"user_id": str(USER_ID)}, db=db,
        )


async def test_save_stores_the_zone():
    client = _client()
    response = await _save(client, timezone="Europe/Paris")
    assert response.roadmap_config["timezone"] == "Europe/Paris"


async def test_save_without_a_zone_keeps_the_stored_one():
    client = _client({"linkedin_count": 1, "timezone": "America/New_York"})
    response = await _save(client)
    assert response.roadmap_config["linkedin_count"] == 3
    assert response.roadmap_config["timezone"] == "America/New_York"


# ── Bad zone: 422, nothing saved ──────────────────────────────────────────────

def _http_client():
    from app.routers.clients import router as clients_router
    from app.routers.roadmaps import router as roadmaps_router

    app = FastAPI()
    app.include_router(clients_router)
    app.include_router(roadmaps_router)
    db = AsyncMock()
    app.dependency_overrides[get_current_user] = lambda: {"user_id": str(USER_ID)}
    app.dependency_overrides[get_session] = lambda: db
    return TestClient(app), db


@pytest.mark.parametrize("zone", ["Mars/Base", "A" * 65, "", "america/new_york"])
def test_bad_zone_on_create_and_save_is_422(zone):
    http, db = _http_client()
    create = http.post("/roadmaps", json={
        "brain_dump": "A week of posts about our spring launch.",
        "client_id": str(uuid.uuid4()),
        "linkedin_count": 2,
        "timezone": zone,
    })
    save = http.patch(f"/clients/{uuid.uuid4()}/roadmap-config", json={
        "linkedin_count": 2, "twitter_count": 0, "blog_enabled": True, "images_enabled": True,
        "timezone": zone,
    })
    assert create.status_code == 422
    assert save.status_code == 422
    # The zone is what failed, not the rest of the body.
    for response in (create, save):
        locs = [tuple(err["loc"]) for err in response.json()["detail"]]
        assert locs and all(loc[:2] == ("body", "timezone") for loc in locs), locs
    db.execute.assert_not_awaited()
    db.commit.assert_not_awaited()


# ── Preview and approve agree in the client zone ──────────────────────────────

async def test_new_york_preview_equals_approve_and_starts_at_eight_local():
    now = datetime(2026, 12, 7, 15, 0)  # Mon 10:00 EST
    kinds = ["blog", "linkedin", "linkedin", "x", "x", "x", "instagram", "facebook"]
    campaigns = [_campaign(k, created_offset=i) for i, k in enumerate(kinds)]
    roadmap = _roadmap()

    preview, _ = await _get(roadmap, campaigns, now, zone="America/New_York")
    previewed = {c.id: c.scheduled_for for c in preview.campaigns}
    assert all(previewed.values())

    _, jobs, _, _ = await _approve(
        roadmap, campaigns,
        connected=("wordpress", "linkedin", "x", "instagram", "facebook_page"),
        now=now, zone="America/New_York",
    )
    scheduled = {job.campaign_id: job.scheduled_at for job in jobs}
    assert scheduled == previewed
    for value in scheduled.values():
        local = value.replace(tzinfo=timezone.utc).astimezone(NY)
        assert local.hour >= 8
        assert value >= datetime(2026, 12, 7, 15, 5)


async def test_new_york_approve_before_the_week_uses_local_hours():
    li, x = _campaign("linkedin", created_offset=0), _campaign("x", created_offset=1)
    _, jobs, _, _ = await _approve(
        _roadmap(), [li, x], connected=("linkedin", "x"),
        now=datetime(2026, 12, 1, 12, 0), zone="America/New_York",
    )
    by_id = {job.campaign_id: job.scheduled_at for job in jobs}
    assert by_id[li.id] == datetime(2026, 12, 7, 14, 0)
    assert by_id[x.id] == datetime(2026, 12, 7, 13, 0)


async def test_new_york_sunday_night_keeps_the_plan_week_in_preview_and_approve():
    # Sun 13 Dec 22:00 EST is Mon 14 Dec 03:00 UTC: the week of 7 Dec is not
    # over locally, so neither the preview nor approve moves it.
    now = datetime(2026, 12, 14, 3, 0)
    week = date(2026, 12, 7)
    campaigns = [_campaign("linkedin", created_offset=0), _campaign("x", created_offset=1)]

    preview_roadmap = _roadmap(week_start=week)
    preview, _ = await _get(preview_roadmap, campaigns, now, zone="America/New_York")
    assert preview.week_start_date == week

    roadmap = _roadmap(week_start=week)
    _, jobs, _, _ = await _approve(
        roadmap, campaigns, connected=("linkedin", "x"), now=now, zone="America/New_York",
    )
    assert roadmap.week_start_date == week
    assert {job.scheduled_at for job in jobs} == {c.scheduled_for for c in preview.campaigns}
