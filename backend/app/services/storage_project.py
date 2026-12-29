"""Whether the database and the storage belong together (Story 36-9).

A sweep deletes the files its database no longer needs. With the storage keys
of one project and the database of another (a laptop, a test server, a copy of
the settings), every file looks as if nobody needed it. So nothing that
deletes files by itself runs before this says yes.
"""

from __future__ import annotations

import logging
import re
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from app.core.config import settings

logger = logging.getLogger(__name__)

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
#: In the query of an address these win over what stands in front of it.
_OVERRIDES = frozenset({"dsn", "host", "hostaddr", "service", "user"})
_SUPABASE_HOST = re.compile(r"([a-z0-9]+)\.supabase\.(?:co|in|net)")
_reported = False


def _belong_together(storage_url: Optional[str], database_url: Optional[str]) -> bool:
    try:
        storage_host = (urlsplit(storage_url or "").hostname or "").lower()
        database = make_url(database_url or "")
        user, database_host = (database.username or "").lower(), (database.host or "").lower()
    except Exception:
        return False
    if _OVERRIDES & set(database.query):
        return False
    if storage_host in _LOCAL_HOSTS:
        return database_host in _LOCAL_HOSTS
    project = _SUPABASE_HOST.fullmatch(storage_host)
    # postgres.<project>@...pooler.supabase.com, or ...@db.<project>.supabase.co
    return bool(project) and project[1] in {*user.split("."), *database_host.split(".")}


def same_project() -> bool:
    """True when ``DATABASE_URL`` is the database of the project ``SUPABASE_URL`` names, or both are on this machine.

    When not, the log says so once per process, without either address.
    """
    global _reported
    if _belong_together(settings.SUPABASE_URL, settings.DATABASE_URL):
        return True
    if not _reported:
        _reported = True
        logger.error(
            "SUPABASE_URL and DATABASE_URL do not name the same Supabase project: "
            "no stored video is deleted by this server."
        )
    return False
