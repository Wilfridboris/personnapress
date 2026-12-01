"""Local testing only: add placeholder social connections to every Client.

The tokens are fake, so publishing to a platform fails at the platform. The
rows exist so the local app shows each platform's format selector, drafting,
media and video fit lists, and the clip-to-Campaign platform choice.

Refuses to run unless DATABASE_URL points at a local database.

    cd backend
    set -a && . ./.env.test.local && set +a
    .venv/Scripts/python -m scripts.seed_local_connections
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import settings
from app.core.security import encrypt_credential
from app.db.connection import async_session_factory
from app.db.repositories.models import Client
from app.db.repositories.platform_connections import upsert_connection

LOCAL_HOSTS = ("127.0.0.1", "localhost")

FAR_FUTURE = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()

PLACEHOLDERS: dict[str, dict] = {
    "x": {
        "access_token": "local-fake-token",
        "refresh_token": "local-fake-refresh",
        "expires_at": FAR_FUTURE,
        "handle": "localtest",
        "user_id": "1000000000000000001",
    },
    "linkedin": {
        "access_token": "local-fake-token",
        "refresh_token": "local-fake-refresh",
        "expires_at": FAR_FUTURE,
        "person_id": "localtestperson",
        "target": "member",
    },
    "instagram": {
        "access_token": "local-fake-token",
        "ig_user_id": "17840000000000001",
        "page_id": "100000000000001",
        "username": "localtest",
        "expires_at": FAR_FUTURE,
    },
    "facebook_page": {
        "access_token": "local-fake-token",
        "page_id": "100000000000001",
        "page_name": "Local Test Page",
        "expires_at": FAR_FUTURE,
    },
    "threads": {
        "access_token": "local-fake-token",
        "threads_user_id": "20000000000000001",
        "username": "localtest",
        "expires_at": FAR_FUTURE,
    },
}


async def main() -> None:
    if not any(host in settings.DATABASE_URL for host in LOCAL_HOSTS):
        raise SystemExit("Refusing to run: DATABASE_URL is not a local database.")
    async with async_session_factory() as db:
        clients = (await db.execute(select(Client))).scalars().all()
        for client in clients:
            for platform, creds in PLACEHOLDERS.items():
                await upsert_connection(db, client.id, platform, encrypt_credential(json.dumps(creds)))
            print(f"client {client.id}: {len(PLACEHOLDERS)} placeholder connections")
    if not clients:
        print("No Clients yet. Create one in the app first.")


if __name__ == "__main__":
    asyncio.run(main())
