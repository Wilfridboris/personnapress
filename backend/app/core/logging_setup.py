"""Logger levels that keep secrets out of application logs (Epic 28 retro FN-2).

httpx logs every request line (``HTTP Request: GET <full URL>``) at INFO, and
some platform APIs carry tokens in the URL. Both HTTP client loggers are held
at WARNING wherever logging is configured.
"""

import logging

QUIET_HTTP_LOGGERS = ("httpx", "httpcore")


def quiet_http_client_loggers() -> None:
    """Raise the httpx and httpcore loggers to WARNING."""
    for name in QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


#: Paths whose query is an AI app's own data: its ``state``, address and PKCE challenge (Story 35-5).
PRIVATE_QUERY_PATHS = ("/authorize",)


class _WithoutPrivateQuery(logging.Filter):
    """Leaves the line of uvicorn's access log, without the query of these paths."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's arguments: client address, method, path with query, HTTP version, status.
        if isinstance(record.args, tuple) and len(record.args) == 5 and isinstance(record.args[2], str):
            path, mark, _ = record.args[2].partition("?")
            if mark and path in PRIVATE_QUERY_PATHS:
                record.args = (*record.args[:2], path, *record.args[3:])
        return True


def keep_private_queries_out_of_the_access_log() -> None:
    """Call it after uvicorn has set up its loggers, which it does before it loads the app."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _WithoutPrivateQuery) for f in access.filters):
        access.addFilter(_WithoutPrivateQuery())
