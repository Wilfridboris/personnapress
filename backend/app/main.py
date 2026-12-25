import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import sentry_sdk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings
from app.core.logging_setup import keep_private_queries_out_of_the_access_log, quiet_http_client_loggers
from app.core.rate_limit import limiter
from app.core.sentry import scrub_agent_event
from app.routers import account, agent_tokens, analytics, articles, auth, campaign_destinations, campaign_media, campaign_videos, campaigns, clients, clipping_usage, clips, files, health, images, jobs, media_campaigns, media_imports, publishing, recordings, roadmaps, subscriptions, voice, webhooks
from app.routers.public_articles import public_app
from app.scheduler.scheduler import scheduler
from app.services.media_import import stop_imports

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# httpx logs full request URLs at INFO; keep tokens out of the logs (FN-2).
quiet_http_client_loggers()
keep_private_queries_out_of_the_access_log()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("PersonPress API starting up.")
    scheduler.start()
    try:
        # Media imports can take many minutes, so they end first, as interrupted. Nothing waits for them.
        if agent_server is None:
            yield
            await stop_imports()
        else:
            # A mounted app's own lifespan never runs, so the MCP server starts here.
            async with agent_server.running():
                yield
                # Its end waits for the work agents started. No scheduled
                # publish may start in that time and then be cut off.
                scheduler.pause()
                await stop_imports()
    finally:
        scheduler.shutdown()
    logger.info("PersonPress API shutting down.")


if settings.SENTRY_DSN:
    from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        traces_sample_rate=0.1,
        before_send=scrub_agent_event,
        before_send_transaction=scrub_agent_event,
        # A Google sign-in is good for an hour: an error report must not hold one.
        event_scrubber=EventScrubber(denylist=[*DEFAULT_DENYLIST, "id_token"], recursive=True),
    )

app = FastAPI(
    title="PersonPress API",
    version="1.0.0",
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.APP_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests", "detail": {}}},
    )


API_PREFIX = "/api/v1"

app.include_router(health.router, prefix=API_PREFIX)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(account.router, prefix=API_PREFIX)
app.include_router(agent_tokens.router, prefix=API_PREFIX)
app.include_router(clients.router, prefix=API_PREFIX)
app.include_router(files.router, prefix=API_PREFIX)
app.include_router(images.router, prefix=API_PREFIX)
app.include_router(jobs.router, prefix=API_PREFIX)
app.include_router(campaigns.router, prefix=API_PREFIX)
app.include_router(campaign_media.router, prefix=API_PREFIX)
app.include_router(campaign_destinations.router, prefix=API_PREFIX)
app.include_router(recordings.router, prefix=API_PREFIX)
app.include_router(clips.router, prefix=API_PREFIX)
app.include_router(clipping_usage.router, prefix=API_PREFIX)
app.include_router(campaign_videos.router, prefix=API_PREFIX)
app.include_router(media_campaigns.router, prefix=API_PREFIX)
app.include_router(media_imports.router, prefix=API_PREFIX)
app.include_router(subscriptions.router, prefix=API_PREFIX)
app.include_router(publishing.router, prefix=API_PREFIX)
app.include_router(webhooks.router, prefix=API_PREFIX)
app.include_router(articles.router, prefix=API_PREFIX)
app.include_router(roadmaps.router, prefix=API_PREFIX)
app.include_router(voice.router, prefix=API_PREFIX)
app.include_router(analytics.router, prefix=API_PREFIX)

# Sign-in for AI apps: the consent page's calls and the connected apps (Story 35-5).
if settings.MCP_ENABLED:
    from app.routers import oauth

    app.include_router(oauth.router, prefix=API_PREFIX)

# public_app is a fully isolated sub-application: it has its own CORS, rate limiter,
# and exception handlers. Middleware added to `app` does NOT apply to /public routes.
app.mount("/public", public_app)

# The MCP server for AI agents (Story 35-2). Last, so every REST route wins.
# While MCP_ENABLED is off nothing of it is even imported: /mcp is an ordinary 404.
agent_server = None
if settings.MCP_ENABLED:
    from app.mcp.server import mount_agent_server

    agent_server = mount_agent_server(app)
