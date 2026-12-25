"""Sign-in for AI apps (Story 35-5): limits, what is kept and for how long, and what the web app relies on."""
import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import exists, or_, update

from app.core.logging_setup import keep_private_queries_out_of_the_access_log
from app.db.repositories import oauth as store
from app.db.repositories.agent_tokens import hash_token
from app.db.repositories.models import AgentToken, Campaign, OAuthApp, OAuthConnection, OAuthRequest, OAuthToken, utcnow
from app.mcp import oauth
from app.mcp.auth import SlidingWindow
from app.services import account_service, auth_service
from app.services.account_service import wipe_user
from tests.mcp.conftest import ORIGIN
from tests.mcp.real_app import router
from tests.mcp.sign_in_world import (
    CALLBACK,
    AiApp,
    Browser,
    answer_of,
    code_of,
    connections,
    older,
    person,
    rows,
    ticket_of,
)
from tests.mcp.test_startup import _python

consent = router("oauth")

ROOT = Path(__file__).resolve().parents[3]
CONTRACT = json.loads((ROOT / "shared" / "fixtures" / "oauth-routes.json").read_text(encoding="utf-8"))


async def _store(world, function, *args):
    async with world.sessions() as s:
        result = await function(s, *args)
        await s.commit()
        return result


@asynccontextmanager
async def _from(world, address: str):
    """The same calls from another address."""
    usual = world.http
    async with httpx.AsyncClient(transport=ASGITransport(app=world.gate, client=(address, 1)), base_url=ORIGIN) as http:
        world.http = http
        try:
            yield
        finally:
            world.http = usual


async def _app_of(world, app: AiApp) -> list[OAuthApp]:
    return await rows(world, OAuthApp, OAuthApp.id == uuid.UUID(app.id))


async def _unknown_token(world) -> int:
    return (await world.rpc("ping", token="ppo_" + "x" * 43)).status


# ── Limits: nobody uses up somebody else's ───────────────────────────────────


@pytest.mark.parametrize("method", ["none", "client_secret_post"])
async def test_a_stranger_who_knows_an_apps_id_cannot_use_up_its_allowance(world, monkeypatch, method):
    """The id is in every link the app opens, so it is no secret."""
    monkeypatch.setattr(store, "REFRESHES_PER_HOUR", 1000)
    app = await AiApp.register(world, method=method)
    user_id = await person(world)
    browser = await Browser.open(app, user_id)
    secret = {"client_secret": app.registration["client_secret"]} if method != "none" else {}
    code = answer_of(await browser.allow())["code"]
    tokens = (await app.exchange(code, **secret)).json()
    async with _from(world, "198.51.100.7"):
        seen = [(await app.refresh(f"ppr_{i:043}")).status_code for i in range(oauth.TOKEN_REQUESTS_PER_APP + 5)]
        assert seen[:30] == [401 if secret else 400] * 30 and set(seen[30:]) == {429}
    for _ in range(3):
        reply = await app.refresh(tokens["refresh_token"], **secret)
        assert reply.status_code == 200
        tokens = reply.json()


async def test_refused_calls_do_not_count_as_the_apps_own(world, monkeypatch):
    monkeypatch.setattr(oauth, "TOKEN_REQUESTS_PER_APP", 3)
    monkeypatch.setattr(oauth, "UNKNOWN_PER_ADDRESS", 100)
    sign_in = _sign_in(world)
    app = await AiApp.register(world, method="client_secret_post")
    for _ in range(10):
        assert (await app.refresh("ppr_x", client_secret="wrong")).status_code == 401
        assert (await app.refresh("ppr_x", client_secret=app.registration["client_secret"])).status_code == 400
    assert not sign_in._app_requests._events


async def test_junk_never_holds_up_somebody_with_a_real_code_or_token(world, monkeypatch):
    """One AI vendor, one app id and one address for many people. One of them sends junk."""
    monkeypatch.setattr(oauth, "TOKEN_REQUESTS_PER_APP", 5)
    monkeypatch.setattr(store, "REFRESHES_PER_HOUR", 1)
    _sign_in(world)
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    noisy = await person(world)
    mine = answer_of(await (await Browser.open(app, noisy)).allow())["code"]
    over = (await app.exchange(mine)).json()
    over = (await app.refresh(over["refresh_token"])).json()
    junk = [(await app.refresh(f"ppr_{i:043}")).status_code for i in range(20)]
    junk += [(await app.exchange(f"{i:043}")).status_code for i in range(20)]
    assert junk == [400] * oauth.UNKNOWN_PER_ADDRESS + [429] * (40 - oauth.UNKNOWN_PER_ADDRESS)
    # Real ones that are refused fill nothing either, and are told why.
    assert {(await app.refresh(over["refresh_token"])).status_code for _ in range(10)} == {429}
    assert {(await app.exchange(mine)).status_code for _ in range(10)} == {400}
    code = answer_of(await (await Browser.open(app, await person(world))).allow())["code"]
    assert (await app.exchange(code)).status_code == 200
    assert (await app.refresh(tokens["refresh_token"])).status_code == 200
    assert (await app.refresh("ppr_" + "x" * 43)).status_code == 429


def _sign_in(world) -> oauth.SignIn:
    """A new one, with the limits as they are patched now, in place of the one at the door."""
    door = world.gate.router.routes[-1]
    door._sign_in = oauth.SignIn(door._failed)
    return door._sign_in


async def test_guessed_apps_hold_up_guesses_only(world):
    """The people of one AI vendor share its few addresses."""
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    for _ in range(oauth.UNKNOWN_PER_ADDRESS):
        assert (await app.token(client_id=str(uuid.uuid4()), grant_type="refresh_token")).status_code == 401
    assert (await app.token(client_id=str(uuid.uuid4()), grant_type="refresh_token")).status_code == 429
    assert (await app.refresh(tokens["refresh_token"])).status_code == 200
    assert await (await AiApp.register(world)).connect(await person(world))


async def test_a_connection_fetches_60_tokens_an_hour_and_keeps_its_access(world, monkeypatch):
    assert store.REFRESHES_PER_HOUR == 60
    monkeypatch.setattr(store, "REFRESHES_PER_HOUR", 3)
    app = await AiApp.register(world)
    user_id = await person(world)
    other = await app.connect(user_id)
    tokens = await app.connect(user_id)
    for _ in range(3):
        tokens = (await app.refresh(tokens["refresh_token"])).json()
    for _ in range(2):
        reply = await app.refresh(tokens["refresh_token"])
        assert reply.status_code == 429 and 3500 < int(reply.headers["retry-after"]) <= 3601
    # The token it could not use is as good as before, and nobody else waits.
    assert (await world.rpc("ping", token=tokens["access_token"])).status == 200
    assert (await app.refresh(other["refresh_token"])).status_code == 200
    [of] = await rows(world, OAuthToken, OAuthToken.token_hash == hash_token(tokens["refresh_token"]))
    assert of.replaced_at is None
    await older(world, OAuthToken, timedelta(minutes=61), OAuthToken.connection_id == of.connection_id)
    assert (await app.refresh(tokens["refresh_token"])).status_code == 200


async def test_over_the_limit_a_copied_token_still_ends_the_connection(world, monkeypatch):
    monkeypatch.setattr(store, "REFRESHES_PER_HOUR", 1)
    app = await AiApp.register(world)
    first = await app.connect(await person(world))
    second = (await app.refresh(first["refresh_token"])).json()
    await older(world, OAuthToken, timedelta(minutes=3), OAuthToken.token_hash == hash_token(first["refresh_token"]),
                column="replaced_at")
    assert (await app.refresh(first["refresh_token"])).status_code == 400
    assert (await world.rpc("ping", token=second["access_token"])).status == 401


async def test_the_web_servers_address_is_held_up_for_unknown_requests_only(world, monkeypatch):
    """Everybody's consent page comes from the web app's few addresses."""
    monkeypatch.setattr(consent, "_unknown", SlidingWindow(3))
    user_id = await person(world)
    app = await AiApp.register(world)
    browser, waiting = await Browser.open(app, user_id), ticket_of(await app.authorize())
    guess = Browser(world, "g" * 43, browser.session, browser.view)
    assert (await guess.claim("t" * 43)).status_code == 404
    assert (await guess.look())["state"] == "invalid"
    assert (await guess.cancel()).status_code == 404
    for reply in (await guess.claim("t" * 43), await guess.allow(), await guess.cancel(),
                  await world.http.get("/api/v1/oauth/request", headers=guess.headers())):
        assert reply.status_code == 429 and 1 <= int(reply.headers["retry-after"]) <= 61
    new = Browser(world, None, browser.session)
    assert (await new.claim(waiting)).status_code == 200
    new.view = await new.look()
    assert new.view["state"] == "ready" and (await new.cancel()).status_code == 200
    assert (await browser.look())["state"] == "ready" and (await browser.allow()).status_code == 200


async def test_known_requests_never_fill_that_bucket(world, monkeypatch):
    monkeypatch.setattr(consent, "_unknown", SlidingWindow(1))
    browser = await Browser.open(await AiApp.register(world), await person(world))
    for _ in range(5):
        assert (await browser.look())["state"] == "ready"
    guess = Browser(world, "g" * 43, browser.session, browser.view)
    assert (await guess.look())["state"] == "invalid"


async def test_each_step_of_the_page_has_its_own_limit(world):
    """Per sign-in: 20 claims, 60 reads and 20 cancels a minute. Per session: 10 times Allow."""
    user_id = await person(world)
    app = await AiApp.register(world)
    consent.limiter.reset()

    async def _statuses(call, count):
        return [(await call()).status_code for _ in range(count)]

    ticket = ticket_of(await app.authorize())
    browser = Browser(world, None, await world.session(user_id))
    assert (await browser.claim(ticket)).status_code == 200
    assert await _statuses(lambda: Browser(world, None, {}).claim(ticket), 20) == [410] * 19 + [429]
    browser.view = await browser.look()
    look = lambda: world.http.get("/api/v1/oauth/request", headers=browser.headers())  # noqa: E731
    assert await _statuses(look, 60) == [200] * 59 + [429]
    wrong = {"request_id": str(uuid.uuid4())}
    assert await _statuses(lambda: browser.cancel(**wrong), 21) == [409] * 20 + [429]
    assert await _statuses(lambda: browser.allow(**wrong), 11) == [409] * 10 + [429]
    # Somebody else at the same address goes on.
    assert (await (await Browser.open(app, await person(world))).allow()).status_code == 200


async def test_a_revoked_pasted_token_that_keeps_calling_holds_up_no_other(world):
    """Pasted tokens of many people come from one address too."""
    revoked, good = await world.token(await person(world)), await world.token(await person(world))
    async with world.sessions() as s:
        await s.execute(update(AgentToken).where(AgentToken.token_hash == hash_token(revoked)).values(revoked_at=utcnow()))
        await s.commit()
    seen = [(await world.rpc("ping", token=revoked)).status for _ in range(35)]
    assert seen == [401] * 30 + [429] * 5
    assert (await world.rpc("ping", token=good)).status == 200  # not seen before


# ── Connections ──────────────────────────────────────────────────────────────


async def test_disconnecting_one_of_twenty_makes_room(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    async with world.sessions() as s:
        s.add_all([
            OAuthConnection(user_id=user_id, app_id=uuid.UUID(app.id), redirect_uri=CALLBACK, scope="draft")
            for _ in range(store.MAX_CONNECTED_APPS)
        ])
        await s.commit()
    browser = await Browser.open(app, user_id)
    assert code_of(await browser.allow()) == "APP_LIMIT_REACHED"
    first = (await connections(world, user_id))[0]
    path = f"/api/v1/account/connected-apps/{first.id}"
    assert (await world.http.delete(path, headers=browser.session)).status_code == 204
    reply = await browser.allow()
    assert reply.status_code == 200 and (await app.exchange(answer_of(reply)["code"])).status_code == 200


async def test_scheduled_posts_stay_when_an_app_is_disconnected(world):
    user_id = await person(world)
    at = utcnow().replace(microsecond=0) + timedelta(days=2)
    campaign_id = await world.campaign(await world.client(user_id, "x"), status="approved", scheduled_at=at)
    await (await AiApp.register(world)).connect(user_id)
    [made] = await connections(world, user_id)
    reply = await world.http.delete(f"/api/v1/account/connected-apps/{made.id}", headers=await world.session(user_id))
    assert reply.status_code == 204
    kept = await world.load(Campaign, campaign_id)
    assert (kept.status, kept.scheduled_at) == ("approved", at)


async def test_changing_the_password_keeps_the_apps(world):
    """The guide says so. A reset, for an account out of its owner's hands, ends them."""
    user_id = await person(world, hashed_password=auth_service._hash_password("old-password"))
    app = await AiApp.register(world)
    tokens = await app.connect(user_id)
    async with world.sessions() as s:
        await account_service.change_password(user_id, "old-password", "a-new-password", s)
    assert (await world.rpc("ping", token=tokens["access_token"])).status == 200
    assert (await app.refresh(tokens["refresh_token"])).status_code == 200


async def test_a_request_and_a_code_live_as_long_as_they_should(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    browser = await Browser.open(app, user_id)
    mine = OAuthRequest.app_id == uuid.UUID(app.id)
    await older(world, OAuthRequest, timedelta(minutes=9, seconds=50), mine)
    view = await browser.look()
    assert view["state"] == "ready" and 1 <= view["expires_in"] <= 10
    code = answer_of(await browser.allow())["code"]
    await older(world, OAuthRequest, timedelta(seconds=50), mine, column="decided_at")
    assert (await app.exchange(code)).status_code == 200


@pytest.mark.parametrize("step", ["allow", "exchange"])
async def test_an_account_deleted_at_the_same_moment_leaves_nothing(world, step):
    if not world.is_postgres:
        pytest.skip("SQLite has no row locks")
    app = await AiApp.register(world)
    for _ in range(6):
        user_id = await person(world)
        browser = await Browser.open(app, user_id)
        call = browser.allow("full")
        if step == "exchange":
            call = app.exchange(answer_of(await call)["code"])
        await asyncio.gather(call, _store(world, wipe_user, user_id))
        assert await connections(world, user_id) == []
        assert await rows(world, OAuthRequest, OAuthRequest.user_id == user_id) == []


async def test_deleting_an_account_waits_for_an_answer_being_given(world):
    """The lock itself: a timing test can pass by luck."""
    if not world.is_postgres:
        pytest.skip("SQLite has no row locks")
    user_id = await person(world)
    app = await AiApp.register(world)
    browser = await Browser.open(app, user_id)
    async with world.sessions() as answering:
        await store.lock_user(answering, user_id)
        asked = await store.request_of_browser(answering, browser.key, lock=True)
        deleting = asyncio.create_task(_store(world, store.delete_user_connections, user_id))
        await asyncio.sleep(0.5)
        assert not deleting.done()
        await store.allow_request(answering, asked, user_id, "full")
        await answering.commit()
        await deleting
    assert await rows(world, OAuthRequest, OAuthRequest.user_id == user_id) == []


# ── Clean-up ─────────────────────────────────────────────────────────────────


async def _pass(world, app: AiApp, time: timedelta) -> None:
    """``time`` goes by for everything about this app, and the clean-up runs."""
    app_id = uuid.UUID(app.id)
    of = [c.id for c in await rows(world, OAuthConnection, OAuthConnection.app_id == app_id)]
    for model, mine, columns in (
        (OAuthApp, OAuthApp.id == app_id, ("created_at", "connected_at")),
        (OAuthRequest, OAuthRequest.app_id == app_id, ("created_at", "decided_at", "code_used_at")),
        (OAuthConnection, OAuthConnection.app_id == app_id, ("created_at", "last_used_at", "ended_at")),
        (OAuthToken, OAuthToken.connection_id.in_(of), ("created_at", "replaced_at")),
    ):
        for column in columns:
            await older(world, model, time, mine, getattr(model, column).is_not(None), column=column)
    await _store(world, store.clean_up)


async def test_an_app_is_forgotten_30_days_after_its_last_connection(world):
    """Its address can be specific to one person."""
    first, second = await person(world), await person(world)
    app = await AiApp.register(world, name="Person one")
    await app.connect(first)
    await app.connect(second)
    await _store(world, wipe_user, first)
    await _pass(world, app, timedelta(days=40))
    assert await _app_of(world, app), "somebody still uses it"
    await _store(world, wipe_user, second)
    await _pass(world, app, timedelta(days=29))
    assert await _app_of(world, app)
    await _pass(world, app, timedelta(days=2))
    assert await _app_of(world, app) == []


async def test_an_app_stays_30_days_after_the_connection_a_person_ended_was_deleted(world):
    """Privacy says it like this: 30 days for the connection, and then 30 for the app."""
    app = await AiApp.register(world)
    user_id = await person(world)
    await app.connect(user_id)
    [made] = await connections(world, user_id)
    await _store(world, store.end_connection, made.id)
    await _pass(world, app, timedelta(days=31))
    assert await connections(world, user_id) == []
    await _pass(world, app, timedelta(days=29))
    assert await _app_of(world, app)
    await _pass(world, app, timedelta(days=2))
    assert await _app_of(world, app) == []


async def test_apps_in_use_do_not_stand_in_the_way_of_forgotten_ones(world, monkeypatch):
    """The clean-up takes a number of apps at a time. Old ones in use must not fill it."""
    user_id = await person(world)
    apps = [await AiApp.register(world) for _ in range(4)]
    for app in apps[:3]:
        await app.connect(user_id)
    await older(world, OAuthApp, timedelta(days=91), OAuthApp.id.in_([uuid.UUID(app.id) for app in apps]))
    await older(world, OAuthApp, timedelta(days=31), OAuthApp.connected_at.is_not(None), column="connected_at")
    # Room for ours and for what other tests left in this database, but for no app in use.
    alone = await rows(world, OAuthApp, ~exists().where(OAuthConnection.app_id == OAuthApp.id), or_(
        OAuthApp.connected_at < utcnow() - store.DISCONNECTED_APP_KEPT,
        OAuthApp.created_at < utcnow() - store.UNCONNECTED_APP_KEPT,
    ))
    monkeypatch.setattr(store, "_BATCH", len(alone))
    await _store(world, store.clean_up)
    assert [len(await _app_of(world, app)) for app in apps] == [1, 1, 1, 0]


async def test_an_app_nobody_connected_stays_90_days(world):
    app = await AiApp.register(world)
    await app.authorize()
    await _pass(world, app, timedelta(days=89))
    assert await _app_of(world, app)
    await _pass(world, app, timedelta(days=2))
    assert await _app_of(world, app) == []


async def test_an_app_somebody_is_connecting_is_not_taken_away(world):
    app = await AiApp.register(world)
    await older(world, OAuthApp, timedelta(days=91), OAuthApp.id == uuid.UUID(app.id))
    browser = await Browser.open(app, await person(world))
    await _store(world, store.clean_up)
    assert (await app.exchange(answer_of(await browser.allow())["code"])).status_code == 200


async def test_requests_go_after_an_hour_or_a_day(world):
    user_id = await person(world)
    app = await AiApp.register(world)
    await Browser.open(app, user_id)
    answered = await Browser.open(app, user_id)
    await answered.allow()
    left = lambda: rows(world, OAuthRequest, OAuthRequest.app_id == uuid.UUID(app.id))  # noqa: E731
    await _pass(world, app, timedelta(minutes=59))
    assert len(await left()) == 2
    await _pass(world, app, timedelta(minutes=2))
    [kept] = await left()
    assert kept.decided_at is not None
    await _pass(world, app, timedelta(hours=22, minutes=50))
    assert len(await left()) == 1
    await _pass(world, app, timedelta(minutes=10))
    assert await left() == []


async def test_connections_go_30_days_after_they_ended_or_expired(world):
    user_id = await person(world)
    ended, unused = await AiApp.register(world, name="ended"), await AiApp.register(world, name="unused")
    await ended.connect(user_id)
    await unused.connect(user_id)
    [made] = await rows(world, OAuthConnection, OAuthConnection.app_id == uuid.UUID(ended.id))
    await _store(world, store.end_connection, made.id)
    left = lambda app: rows(world, OAuthConnection, OAuthConnection.app_id == uuid.UUID(app.id))  # noqa: E731
    for app, days in ((ended, 30), (unused, 120)):
        await _pass(world, app, timedelta(days=days) - timedelta(minutes=5))
        assert len(await left(app)) == 1
        await _pass(world, app, timedelta(minutes=10))
        assert await left(app) == []
    assert (days, store.UNUSED_CONNECTION_KEPT.days) == (120, 120)


async def test_a_replaced_refresh_token_is_remembered_for_90_days(world):
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    await app.refresh(tokens["refresh_token"])
    first = OAuthToken.token_hash == hash_token(tokens["refresh_token"])
    await older(world, OAuthToken, timedelta(days=89), first, column="replaced_at")
    await _store(world, store.clean_up)
    assert len(await rows(world, OAuthToken, first)) == 1
    await older(world, OAuthToken, timedelta(days=2), first, column="replaced_at")
    await _store(world, store.clean_up)
    assert await rows(world, OAuthToken, first) == []


async def test_siblings_of_a_repeated_refresh_go_30_days_after_the_app_went_on(world):
    app = await AiApp.register(world)
    first = await app.connect(await person(world))
    lost = (await app.refresh(first["refresh_token"])).json()
    held = (await app.refresh(first["refresh_token"])).json()
    late = (await app.refresh(first["refresh_token"])).json()
    is_left = lambda t: rows(world, OAuthToken, OAuthToken.token_hash == hash_token(t["refresh_token"]))  # noqa: E731

    async def _go_on(tokens: dict) -> dict:
        tokens = (await app.refresh(tokens["refresh_token"])).json()
        assert (await world.rpc("ping", token=tokens["access_token"])).status == 200
        return tokens

    # None was used yet, so any of the three may be the one the app kept.
    await _pass(world, app, timedelta(days=60))
    assert [len(await is_left(t)) for t in (lost, held, late)] == [1, 1, 1]
    held = await _go_on(held)
    await _pass(world, app, timedelta(days=29))
    assert len(await is_left(lost)) == 1
    held = await _go_on(held)
    await _pass(world, app, timedelta(days=2))
    assert await is_left(lost) == []
    await _pass(world, app, timedelta(days=29))
    assert await is_left(late) == []
    assert (await app.refresh(held["refresh_token"])).status_code == 200


async def test_a_second_window_may_be_quiet_for_weeks(world):
    """Two windows of an app refreshed at the same moment, and each kept its own answer."""
    app = await AiApp.register(world)
    first = await app.connect(await person(world))
    quiet, busy = [(await app.refresh(first["refresh_token"])).json() for _ in range(2)]
    for _ in range(4):
        busy = (await app.refresh(busy["refresh_token"])).json()
        await _pass(world, app, timedelta(days=7))
    assert (await app.refresh(quiet["refresh_token"])).status_code == 200


@pytest.mark.parametrize("quiet", [timedelta(hours=1), timedelta(days=29), timedelta(days=31), timedelta(days=89)])
async def test_clean_up_never_takes_the_token_an_app_holds(world, quiet):
    """However long it is quiet between two uses, and also when one answer got lost."""
    app = await AiApp.register(world)
    tokens = await app.connect(await person(world))
    for turn in range(6):
        await _pass(world, app, quiet)
        if turn % 2:
            assert (await app.refresh(tokens["refresh_token"])).status_code == 200  # never arrived
        reply = await app.refresh(tokens["refresh_token"])
        assert reply.status_code == 200, (turn, reply.text)
        tokens = reply.json()
        assert (await world.rpc("ping", token=tokens["access_token"])).status == 200


def test_the_clean_up_runs_every_hour():
    assert _python("""
import json
from app.scheduler.scheduler import create_scheduler
print(json.dumps([[j.func.__name__, j.trigger.interval.total_seconds()] for j in create_scheduler().get_jobs()
                  if j.id == "oauth_cleanup"]))
""") == [["oauth_cleanup", 3600]]


# ── What the web app and the public texts rely on ────────────────────────────


def test_the_web_app_calls_the_routes_that_exist():
    """The other half: ``frontend/__tests__/app/oauth/routes.test.ts`` and ``connectedAppsApi.test.ts``."""
    ours = {(method, route.path) for route in consent.router.routes for method in route.methods}
    assert ours == {tuple(call) for call in CONTRACT.values() if isinstance(call, list)}
    assert store.REQUEST_LIFETIME.total_seconds() == CONTRACT["request_seconds"]


def test_privacy_states_how_long_we_keep_things():
    """Every number in the words about AI agents."""
    text = " ".join((ROOT / "frontend/app/(public)/privacy/page.tsx").read_text(encoding="utf-8").split())
    assert store.ENDED_CONNECTION_KEPT == timedelta(days=30) and "30 days after you disconnect the app" in text
    assert timedelta(days=115) < store.UNUSED_CONNECTION_KEPT < timedelta(days=125)
    assert "about four months without use" in text
    assert store.REQUEST_KEPT == timedelta(days=1) and "deleted after about a day" in text
    assert store.DISCONNECTED_APP_KEPT == timedelta(days=30) and store.UNCONNECTED_APP_KEPT == timedelta(days=90)
    assert "stays until 30 days after we delete the last person&apos;s connection to it, or 90 days if nobody connected it" in text
    assert store.REQUEST_LIFETIME == timedelta(minutes=10) and "httpOnly, 10-minute expiry" in text


def test_privacy_names_all_we_keep_of_an_access_token():
    """A new column belongs in the sentence too."""
    assert set(AgentToken.__table__.columns.keys()) - {"id", "user_id"} == {
        "name", "scope", "token_hash", "token_prefix", "created_at", "expires_at", "revoked_at", "last_used_at",
    }
    text = " ".join((ROOT / "frontend/app/(public)/privacy/page.tsx").read_text(encoding="utf-8").split())
    assert ("we store the name and access level you choose, a hashed access key and its first characters, "
            "when you created it, when it expires or was revoked, and when it was last used.") in text


def test_the_access_log_leaves_out_what_an_app_sent():
    keep_private_queries_out_of_the_access_log()
    keep_private_queries_out_of_the_access_log()
    access = logging.getLogger("uvicorn.access")
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    access.addHandler(handler)
    level = access.level
    access.setLevel(logging.INFO)
    try:
        for path in ("/authorize?state=SECRET&client_id=1", "/authorize", "/api/v1/clients?page=2", "/authorized?x=1"):
            access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", path, "1.1", 302)
    finally:
        access.removeHandler(handler)
        access.setLevel(level)
    assert [line.split()[3] for line in lines] == ["/authorize", "/authorize", "/api/v1/clients?page=2", "/authorized?x=1"]
    assert len(access.filters) == 1


def test_the_app_sets_that_filter():
    assert _python("""
import json, logging
from app import main
print(json.dumps([type(f).__name__ for f in logging.getLogger("uvicorn.access").filters]))
""") == ["_WithoutPrivateQuery"]
