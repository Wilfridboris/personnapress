"""An AI app, a browser and a person, for the tests of sign-in (Story 35-5)."""
import base64
import hashlib
import secrets
import uuid
from typing import Any, Optional
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
from sqlalchemy import select, update

from app.core.config import settings
from app.db.repositories.models import OAuthConnection, OAuthRequest, OAuthToken

CALLBACK = "https://ai.example/callback"
OUR_PAGE = {"Origin": settings.APP_URL.rstrip("/")}


class AiApp:
    """An app that registered itself. ``world.http`` is its server; ``Browser`` is the person's."""

    def __init__(self, world, registration: dict, redirect_uri: str):
        self.world, self.registration, self.redirect_uri = world, registration, redirect_uri
        self.id = registration["client_id"]
        self.verifier = secrets.token_urlsafe(48)
        self.state = secrets.token_urlsafe(12)

    @classmethod
    async def register(cls, world, *redirect_uris: str, name: Any = "Test AI", method: str = "none", **more) -> "AiApp":
        uris = list(redirect_uris) or [CALLBACK]
        reply = await register(world, redirect_uris=uris, client_name=name, token_endpoint_auth_method=method, **more)
        assert reply.status_code == 201, reply.text
        return cls(world, reply.json(), reply.json()["redirect_uris"][0])

    @property
    def challenge(self) -> str:
        return base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip("=")

    def asked(self, **changes) -> dict:
        """The parameters of the link the app opens. None leaves one out."""
        params = {
            "response_type": "code", "client_id": self.id, "redirect_uri": self.redirect_uri, "state": self.state,
            "code_challenge": self.challenge, "code_challenge_method": "S256", "resource": settings.MCP_RESOURCE_URL,
            "scope": "draft full", **changes,
        }
        return {key: value for key, value in params.items() if value is not None}

    async def authorize(self, **changes) -> httpx.Response:
        return await self.world.http.get("/authorize", params=self.asked(**changes))

    async def token(self, **fields) -> httpx.Response:
        sent = {"client_id": self.id, "resource": settings.MCP_RESOURCE_URL, **fields}
        return await self.world.http.post("/token", data={k: v for k, v in sent.items() if v is not None})

    async def exchange(self, code: str, **changes) -> httpx.Response:
        return await self.token(**{
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
            "code_verifier": self.verifier, **changes,
        })

    async def refresh(self, token: str, **changes) -> httpx.Response:
        return await self.token(**{"grant_type": "refresh_token", "refresh_token": token, **changes})

    async def connect(self, user_id, level: str = "full") -> dict:
        """The whole way: link, consent, code, tokens."""
        browser = await Browser.open(self, user_id)
        reply = await browser.allow(level)
        assert reply.status_code == 200, reply.text
        tokens = await self.exchange(answer_of(reply)["code"])
        assert tokens.status_code == 200, tokens.text
        return tokens.json()


class Browser:
    """The browser that opened an app's link, with the web app's server in front of the API."""

    def __init__(self, world, key: Optional[str], session: dict, view: Optional[dict] = None):
        self.world, self.key, self.session, self.view = world, key, session, view

    @classmethod
    async def open(cls, app: AiApp, user_id=None, **changes) -> "Browser":
        reply = await app.authorize(**changes)
        assert reply.status_code == 302, reply.text
        browser = cls(app.world, None, await app.world.session(user_id) if user_id else {})
        assert (await browser.claim(ticket_of(reply))).status_code == 200
        browser.view = await browser.look()
        return browser

    def headers(self, **more) -> dict:
        return {**({"X-OAuth-Key": self.key} if self.key else {}), **self.session, **more}

    async def claim(self, ticket: str) -> httpx.Response:
        reply = await self.world.http.post("/api/v1/oauth/claim", headers=self.headers(**{"X-OAuth-Ticket": ticket}))
        if reply.status_code == 200:
            self.key = reply.json()["key"]
        return reply

    async def look(self) -> dict:
        reply = await self.world.http.get("/api/v1/oauth/request", headers=self.headers())
        assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
        return reply.json()

    async def allow(self, level: str = "draft", origin: dict = OUR_PAGE, **changes) -> httpx.Response:
        body = {"request_id": self.view["request_id"], "email": self.view["email"], "level": level, **changes}
        return await self.world.http.post("/api/v1/oauth/allow", json=body, headers=self.headers(**origin))

    async def cancel(self, origin: dict = OUR_PAGE, **changes) -> httpx.Response:
        body = {"request_id": self.view["request_id"], **changes}
        return await self.world.http.post("/api/v1/oauth/cancel", json=body, headers=self.headers(**origin))


async def register(world, **metadata) -> httpx.Response:
    return await world.http.post("/register", json=metadata)


async def person(world, **fields) -> uuid.UUID:
    return await world.user(**{"onboarding_completed": True, **fields})


def ticket_of(reply: httpx.Response) -> str:
    address = urlsplit(reply.headers["location"])
    assert f"{address.scheme}://{address.netloc}{address.path}" == f"{OUR_PAGE['Origin']}/oauth/start"
    [ticket] = parse_qs(address.query)["request"]
    return ticket


def answer_of(reply: httpx.Response) -> dict:
    """The parameters the person's browser takes back to the app."""
    return dict(parse_qsl(urlsplit(reply.json()["redirect_to"]).query))


def code_of(reply: httpx.Response) -> Optional[str]:
    """The ``error`` of an API answer."""
    return reply.json()["detail"]["error"]["code"]


async def rows(world, model, *where) -> list:
    async with world.sessions() as s:
        return list((await s.execute(select(model).where(*where))).scalars().all())


async def connections(world, user_id) -> list[OAuthConnection]:
    return await rows(world, OAuthConnection, OAuthConnection.user_id == user_id)


async def older(world, model, by, *where, column: str = "created_at") -> None:
    """Move a time in the past, as if that much time had gone by."""
    async with world.sessions() as s:
        for row in (await s.execute(select(model).where(*where))).scalars().all():
            await s.execute(update(model).where(model.id == row.id).values({column: getattr(row, column) - by}))
        await s.commit()


__all__ = [
    "AiApp", "Browser", "CALLBACK", "OAuthConnection", "OAuthRequest", "OAuthToken", "OUR_PAGE", "answer_of", "code_of",
    "connections", "older", "person", "register", "rows", "ticket_of",
]
