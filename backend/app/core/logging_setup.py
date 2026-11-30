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
