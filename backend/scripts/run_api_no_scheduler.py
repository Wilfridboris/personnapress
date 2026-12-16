"""Local only: run the API for the demo film capture with nothing running in the background.

The scheduler (publishing, platform polling, analytics) is replaced with no-ops
before the app is imported, and ``ANALYTICS_ENABLED`` is forced to ``false``,
so the approved demo Campaigns the seed writes are never published.

    cd backend
    set -a && . ./.env.test.local && set +a
    APP_URL=http://localhost:3001 .venv/Scripts/python -m scripts.run_api_no_scheduler [port]

The port comes from the first argument, else ``DEMO_API_PORT``, else 8001. It
listens on 127.0.0.1 only and refuses to start unless the configured database
and storage are local (the same check as the seed).
"""

from __future__ import annotations

import os
import sys


def _port(argv: list[str]) -> int:
    raw = argv[1] if len(argv) > 1 else os.environ.get("DEMO_API_PORT", "8001")
    try:
        port = int(raw)
    except ValueError:
        raise SystemExit(f"Port must be a number, got {raw!r}.") from None
    if not 1 <= port <= 65535:
        raise SystemExit(f"Port {port} is out of range.")
    return port


def main() -> None:
    port = _port(sys.argv)
    # Before any app import: settings read the environment once.
    os.environ["ANALYTICS_ENABLED"] = "false"

    from scripts.seed_demo_video import _guard_local  # noqa: PLC0415

    _guard_local()

    from app.scheduler.scheduler import scheduler  # noqa: PLC0415

    def _no_start(*_args, **_kwargs) -> None:
        print("Scheduler disabled for the demo capture: nothing publishes or polls platforms.")

    scheduler.start = _no_start
    scheduler.shutdown = lambda *_args, **_kwargs: None

    import uvicorn  # noqa: PLC0415

    from app.main import app  # noqa: PLC0415

    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
