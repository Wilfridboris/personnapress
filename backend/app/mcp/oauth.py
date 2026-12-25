"""Sign-in for AI apps: the OAuth 2.1 server in front of our own ``/mcp`` (Story 35-5).

The MCP SDK's handlers speak the protocol; ``SignInProvider`` keeps the state
and ``SignIn`` stands at the door. Here an app registers, asks for a sign-in and
fetches its tokens. The person's answer is given on the consent page
(``app.routers.oauth``), never here.

- The level is the person's choice. Whatever scope an app asks for is accepted
  and has no effect; the token answer states the level given.
- ``/authorize`` only ever redirects to our own consent page. A request that is
  wrong in any way ends on a page of ours, so this address cannot be used to
  send people elsewhere.
- Nothing here writes a code, token, ticket or secret to a log, and errors of
  the database are reported by type and place only: their text holds the values.
"""
import base64
import binascii
import functools
import hashlib
import hmac
import logging
import re
import uuid
from contextvars import ContextVar
from datetime import timezone
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import Receive, Scope, Send

from app.core.config import settings
from app.core.sentry import error_place
from app.db import connection
from app.db.repositories import oauth as store
from app.db.repositories.agent_tokens import AGENT_TOKEN_SCOPES
from app.mcp.auth import (
    FailedTokens,
    SlidingWindow,
    client_address,
    hash_bearer,
    mark_known,
    too_many,
    watch_known,
)
from app.services.oauth_apps import (
    MAX_REDIRECT_URIS,
    clean_app_name,
    is_loopback,
    normal_address,
    redirect_problem,
    same_redirect,
    with_path,
)

logger = logging.getLogger(__name__)

METADATA_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE_PATH = "/authorize"
TOKEN_PATH = "/token"
REGISTER_PATH = "/register"

#: Per address and minute. An AI vendor registers and fetches tokens for many people from a few addresses.
REGISTRATIONS_PER_ADDRESS = 30
SIGN_INS_PER_ADDRESS = 30
#: Per app and address and minute. An app's id is no secret, so nobody elsewhere can use up what an app may do.
TOKEN_REQUESTS_PER_APP = 120
#: Per address and minute: apps, app secrets, codes and refresh tokens we never gave out. They are looked up
#: first, so this holds up only more of them, never somebody with a real one behind the same address.
UNKNOWN_PER_ADDRESS = 30

MAX_BODY_BYTES = 64 * 1024
#: What we keep for the app until its request is deleted. Claude Code sends 43 characters. An app that puts
#: a signed note to itself in it needs some hundred; this leaves room for a long one.
MAX_STATE = 2048
#: Ours, whatever the settings say. People know the old name too.
_OUR_DOMAINS = {"personpress.com", "personnapress.com"}
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)
_SECRET_PURPOSE = b"oauth-app-secret-v1"
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


#: The address in the token request at hand, to compare with the one of the link.
_sent_address: ContextVar[Optional[str]] = ContextVar("sent_redirect_uri", default=None)


class Unavailable(Exception):
    """Our side failed. The reason is in our log, without the values it was about."""


def _quiet(method):
    """An unexpected error leaves the provider without its text, its cause or its frames."""

    @functools.wraps(method)
    async def _wrapped(*args, **kwargs):
        try:
            return await method(*args, **kwargs)
        except (RegistrationError, AuthorizeError, TokenError, store.TooManyRefreshes):
            raise
        except Exception as exc:
            logger.error("sign-in %s failed: %s", method.__name__, error_place(exc))
        raise Unavailable()

    return _wrapped


def _app_id(client_id: str) -> Optional[uuid.UUID]:
    """The id as we gave it out, so one app never goes by two names."""
    try:
        parsed = uuid.UUID(client_id)
    except ValueError:
        return None
    return parsed if str(parsed) == client_id else None


def _app_secret(client_id: str) -> str:
    """The secret of an app that wanted one. Derived, so there is none to steal from the database."""
    key = hmac.new(settings.JWT_SECRET.encode(), _SECRET_PURPOSE, hashlib.sha256).digest()
    return hmac.new(key, client_id.encode(), hashlib.sha256).hexdigest()


class SignInApp(OAuthClientInformationFull):
    """A registered app as the SDK's handlers see it."""

    def validate_scope(self, requested_scope: Optional[str]) -> Optional[list[str]]:
        # The person chooses the level, so what the app asks for decides nothing.
        return None

    def validate_redirect_uri(self, redirect_uri: Optional[AnyUrl]) -> AnyUrl:
        registered = self.redirect_uris or []
        if redirect_uri is None and len(registered) == 1:
            return registered[0]
        if redirect_uri is not None and any(same_redirect(str(ours), str(redirect_uri)) for ours in registered):
            return redirect_uri
        raise InvalidRedirectUriError("The redirect address is not registered for this app")


class _Code(AuthorizationCode):
    request_id: uuid.UUID


class _Refresh(RefreshToken):
    token_id: uuid.UUID
    connection_id: uuid.UUID


def _timestamp(moment) -> float:
    return moment.replace(tzinfo=timezone.utc).timestamp()


class SignInProvider:
    """The SDK's ``OAuthAuthorizationServerProvider`` on our tables.

    ``issued`` is called with each new access token, so its first use is not
    held up behind other people's failures from the same vendor address.
    """

    def __init__(self, issued: Callable[[str], None]):
        self._issued = issued

    @_quiet
    async def get_client(self, client_id: str) -> Optional[SignInApp]:
        app_id = _app_id(client_id)
        if app_id is None:
            return None
        async with connection.AsyncSessionLocal() as session:
            app = await store.get_app(session, app_id)
        if app is None:
            return None
        return SignInApp(
            client_id=client_id,
            client_name=app.name,
            redirect_uris=app.redirect_uris,
            token_endpoint_auth_method=app.auth_method,
            client_secret=None if app.auth_method == "none" else _app_secret(client_id),
        )

    @_quiet
    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        """Keep the app. ``client_info`` is what the handler answers with, so it states what we kept."""
        addresses = [str(address) for address in client_info.redirect_uris or []]
        if not 1 <= len(addresses) <= MAX_REDIRECT_URIS:
            raise RegistrationError("invalid_redirect_uri", f"Send 1 to {MAX_REDIRECT_URIS} redirect addresses")
        for address in addresses:
            problem = redirect_problem(address) or _imitates_us(address)
            if problem:
                raise RegistrationError("invalid_redirect_uri", f"A redirect address is not accepted: {problem}")
        client_info.client_name = clean_app_name(client_info.client_name)
        client_info.grant_types = ["authorization_code", "refresh_token"]
        client_info.response_types = ["code"]
        if client_info.client_secret is not None:
            client_info.client_secret = _app_secret(client_info.client_id)
        async with connection.AsyncSessionLocal() as session:
            await store.create_app(
                session, uuid.UUID(client_info.client_id), client_info.client_name, addresses,
                client_info.token_endpoint_auth_method,
            )
            await session.commit()

    @_quiet
    async def authorize(self, client: SignInApp, params: AuthorizationParams) -> str:
        async with connection.AsyncSessionLocal() as session:
            ticket = await store.open_request(
                session, uuid.UUID(client.client_id), str(params.redirect_uri),
                params.redirect_uri_provided_explicitly, params.state, params.code_challenge,
            )
            await session.commit()
        return _entry(ticket)

    @_quiet
    async def load_authorization_code(self, client: SignInApp, authorization_code: str) -> Optional[_Code]:
        async with connection.AsyncSessionLocal() as session:
            request = await store.request_of_code(session, uuid.UUID(client.client_id), authorization_code)
            if request is None:
                return None
            mark_known()
            if request.code_used_at is not None:
                # Whoever sends it, and whatever else is wrong with the call: this code is known to two parties.
                await store.exchange_code(session, request)
                await session.commit()
                return None
        # The handler compares two texts. The app may have left the address out of the link, or its last slash
        # here: what it sends now is right when it is the same place.
        address, explicit = request.redirect_uri, request.redirect_uri_sent
        sent = _sent_address.get()
        if sent is not None and with_path(sent) == with_path(address):
            address, explicit = sent, True
        return _Code(
            code="", scopes=[request.scope], client_id=client.client_id, code_challenge=request.code_challenge,
            expires_at=_timestamp(request.decided_at + store.CODE_LIFETIME), redirect_uri=address,
            redirect_uri_provided_explicitly=explicit, request_id=request.id,
        )

    @_quiet
    async def exchange_authorization_code(self, client: SignInApp, authorization_code: _Code) -> OAuthToken:
        async with connection.AsyncSessionLocal() as session:
            request = await session.get(store.OAuthRequest, authorization_code.request_id)
            tokens = await store.exchange_code(session, request) if request is not None else None
            await session.commit()
        return self._answer(tokens)

    @_quiet
    async def load_refresh_token(self, client: SignInApp, refresh_token: str) -> Optional[_Refresh]:
        async with connection.AsyncSessionLocal() as session:
            found = await store.find_refresh_token(session, uuid.UUID(client.client_id), refresh_token)
        if found is None:
            return None
        mark_known()
        token, of = found
        return _Refresh(
            token="", client_id=client.client_id, scopes=[of.scope], token_id=token.id, connection_id=of.id,
        )

    @_quiet
    async def exchange_refresh_token(self, client: SignInApp, refresh_token: _Refresh, scopes: list[str]) -> OAuthToken:
        async with connection.AsyncSessionLocal() as session:
            tokens = await store.exchange_refresh_token(session, refresh_token.token_id, refresh_token.connection_id)
            await session.commit()
        return self._answer(tokens)

    def _answer(self, tokens: Optional[store.Tokens]) -> OAuthToken:
        if tokens is None:
            raise TokenError("invalid_grant", "The access was ended or has expired. Sign in again")
        self._issued(tokens.access)
        return OAuthToken(
            access_token=tokens.access, refresh_token=tokens.refresh, scope=tokens.scope,
            expires_in=int(store.ACCESS_TOKEN_LIFETIME.total_seconds()),
        )


def _imitates_us(address: str) -> Optional[str]:
    """Nobody's app lives on our own domains, and the consent page would show one of them as its host."""
    ours = {
        *_OUR_DOMAINS, (settings.COOKIE_DOMAIN or "").lstrip("."),
        (urlsplit(settings.APP_URL).hostname or "").removeprefix("www."),
        (urlsplit(settings.MCP_RESOURCE_URL).hostname or "").removeprefix("api."),
    } - {""}
    host = (urlsplit(address).hostname or "").rstrip(".")
    if is_loopback(address) or not any(host == domain or host.endswith(f".{domain}") for domain in ours):
        return None
    return "it is an address of PersonPress"


def _entry(ticket: str) -> str:
    """The web app's own address that takes the ticket and shows the consent page."""
    return f"{settings.APP_URL.rstrip('/')}/oauth/start?{urlencode({'request': ticket})}"


def _is_ours(resource: str) -> bool:
    """RFC 8707: a token for another server is never made here."""
    sent, ours = urlsplit(resource), urlsplit(settings.MCP_RESOURCE_URL)
    return (
        (sent.scheme.lower(), sent.netloc.lower(), sent.path.rstrip("/"), sent.query, sent.fragment)
        == (ours.scheme.lower(), ours.netloc.lower(), ours.path, "", "")
    )


def _single(pairs: list[tuple[str, str]]) -> Optional[dict[str, str]]:
    """The parameters, or None when one came twice (RFC 6749, 3.1 and 3.2). ``resource`` may."""
    seen: dict[str, str] = {}
    for key, value in pairs:
        if key in seen and not (key == "resource" and _is_ours(seen[key])):
            return None
        seen[key] = value
    return seen


def _page(status: int, title: str, text: str, **headers: str) -> HTMLResponse:
    """A page of ours without a script, a link elsewhere or a word from the request."""
    return HTMLResponse(status_code=status, content=f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | PersonPress</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;color:#1c1c1a;background:#fff;margin:0}}
main{{max-width:480px;margin:0 auto;padding:48px 16px}}h1{{font-size:24px;line-height:1.25;margin:32px 0 12px}}
a{{color:#1c1c1a}}</style></head>
<body><main><strong>PersonPress</strong><h1>{title}</h1><p>{text}</p>
<p><a href="{settings.APP_URL.rstrip('/')}/">Go to PersonPress</a></p></main></body></html>""", headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy":
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        **headers,
    })


def _not_valid() -> HTMLResponse:
    # An app that keeps an id we no longer know would send the person here every time.
    return _page(
        400, "This request is not valid",
        "PersonPress cannot tell which app sent you here. Go back to your AI app and connect again. "
        "If you see this again, remove PersonPress from the app and add it again.",
    )


def _refusal(status: int, error: str, description: str) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status, headers=_NO_STORE)


class SignIn:
    """The four public addresses of sign-in, each with its limits, as one ASGI app."""

    def __init__(self, failed: FailedTokens):
        self._provider = provider = SignInProvider(issued=lambda token: failed.remember(
            dict(hash_bearer([(b"authorization", f"Bearer {token}".encode())]))[b"authorization"]
        ))
        self._register = RegistrationHandler(provider, ClientRegistrationOptions(enabled=True))
        self._authorize = AuthorizationHandler(provider)
        self._token = TokenHandler(provider, ClientAuthenticator(provider))
        self._registrations = SlidingWindow(REGISTRATIONS_PER_ADDRESS)
        self._sign_ins = SlidingWindow(SIGN_INS_PER_ADDRESS)
        self._app_requests = SlidingWindow(TOKEN_REQUESTS_PER_APP)
        self._unknown = SlidingWindow(UNKNOWN_PER_ADDRESS)
        self.paths: dict[str, tuple[str, Callable[[Request], Awaitable[Response]]]] = {
            METADATA_PATH: ("GET", self.metadata),
            AUTHORIZE_PATH: ("GET", self.authorize),
            REGISTER_PATH: ("POST", self.register),
            TOKEN_PATH: ("POST", self.token),
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        method, endpoint = self.paths[scope["path"]]
        if scope["method"] != method:
            response: Response = JSONResponse({"detail": "Method Not Allowed"}, status_code=405, headers={"Allow": method})
        else:
            try:
                response = await endpoint(Request(scope, receive))
            except Exception as exc:
                if not isinstance(exc, Unavailable):  # which has been logged
                    logger.error("sign-in failed: %s", error_place(exc))
                response = self._down(scope["path"])
        await response(scope, receive, send)

    @staticmethod
    def _down(path: str) -> Response:
        if path == AUTHORIZE_PATH:
            return _page(503, "Something went wrong", "Go back to your AI app and connect again in a few minutes.")
        return _refusal(503, "temporarily_unavailable", "Something went wrong in PersonPress. Try again in a few minutes")

    async def metadata(self, request: Request) -> Response:
        """RFC 8414. No ``iss`` in our answers, so none is promised (ChatGPT would then expect another address)."""
        parts = urlsplit(settings.MCP_RESOURCE_URL)
        origin = f"{parts.scheme}://{parts.netloc}"
        return JSONResponse({
            "issuer": origin,
            "authorization_endpoint": origin + AUTHORIZE_PATH,
            "token_endpoint": origin + TOKEN_PATH,
            "registration_endpoint": origin + REGISTER_PATH,
            "scopes_supported": list(AGENT_TOKEN_SCOPES),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            # "none" goes last: some apps use the first method listed even when they hold a secret.
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            "code_challenge_methods_supported": ["S256"],
        }, headers={"Cache-Control": "public, max-age=3600"})

    async def register(self, request: Request) -> Response:
        address = client_address(request.scope)
        wait = self._registrations.wait(address)
        if wait:
            return too_many(wait)
        self._registrations.add(address)
        body = await _body(request)
        if body is None:
            return _refusal(413, "invalid_client_metadata", "The registration is too large")
        return await self._register.handle(_with_body(request, body))

    async def authorize(self, request: Request) -> Response:
        address = client_address(request.scope)
        wait = self._sign_ins.wait(address)
        if wait:
            return _page(
                429, "Too many tries", "Wait a minute. Then go back to your AI app and connect again.",
                **{"Retry-After": str(wait)},
            )
        self._sign_ins.add(address)
        asked = _single(request.query_params.multi_items())
        if (
            asked is None
            # Without the method an app means "plain" (RFC 7636, 4.3), which gives no protection.
            or asked.get("code_challenge_method") != "S256"
            or not _CHALLENGE.fullmatch(asked.get("code_challenge", ""))
            or len(asked.get("state", "")) > MAX_STATE or "\x00" in asked.get("state", "")
            or not _is_ours(asked.get("resource") or settings.MCP_RESOURCE_URL)
        ):
            return _not_valid()
        answer = await self._authorize.handle(request)
        # The handler sends an app its errors by redirect. Only the way to our own page leaves here.
        if answer.status_code == 302 and answer.headers.get("location", "").startswith(_entry("")):
            answer.headers["Referrer-Policy"] = "no-referrer"
            return answer
        if b'"server_error"' in answer.body or "error=server_error" in answer.headers.get("location", ""):
            return self._down(AUTHORIZE_PATH)
        return _not_valid()

    async def token(self, request: Request) -> Response:
        body = await _body(request)
        if body is None:
            return _refusal(413, "invalid_request", "The request is too large")
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/x-www-form-urlencoded":
            return _refusal(400, "invalid_request", "Send the parameters as application/x-www-form-urlencoded")
        try:
            sent = _single(parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=50))
        except ValueError:
            sent = None
        if sent is None:
            return _refusal(400, "invalid_request", "A parameter is repeated or cannot be read")
        if not _is_ours(sent.get("resource") or settings.MCP_RESOURCE_URL):
            return _refusal(400, "invalid_target", "Tokens from here only work for the PersonPress MCP server")
        # A connection keeps the level the person chose; asking again changes nothing.
        sent.pop("scope", None)

        app = (sent.get("client_id") or _basic_id(request) or "unknown")[:100]
        address = client_address(request.scope)
        key = f"{app} {address}"
        wait = self._app_requests.wait(key)
        if wait:
            return too_many(wait)
        reset = _sent_address.set(normal_address(sent["redirect_uri"]) if sent.get("redirect_uri") else None)
        try:
            with watch_known() as known:
                answer = await self._token.handle(_with_body(request, urlencode(sent).encode()))
        except store.TooManyRefreshes as exc:
            return too_many(exc.wait)
        finally:
            _sent_address.reset(reset)
        if answer.status_code == 200:
            # Only what was given counts for the app. Refused calls would let one person use up the others' share.
            self._app_requests.add(key)
        elif not known:
            wait = self._unknown.wait(address)
            if wait:
                return too_many(wait)
            self._unknown.add(address)
        return answer


def _basic_id(request: Request) -> Optional[str]:
    """The app's id when it comes in the header only. The SDK checks it; here it is just a name to count by."""
    kind, _, value = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "basic":
        return None
    try:
        return base64.b64decode(value).decode("utf-8").partition(":")[0]
    except (binascii.Error, ValueError):
        return None


async def _body(request: Request) -> Optional[bytes]:
    """The body, or None when it is over the limit."""
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


def _with_body(request: Request, body: bytes) -> Request:
    """The same request with this body, for a handler that reads it itself."""

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(request.scope, receive)
