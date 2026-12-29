"""Stub missing optional dependencies so unit tests run without full install."""
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import MagicMock

# First of all, before anything imports ``app``: no test and no process a test
# starts reads a ``.env`` file. backend/.env belongs to the live project. A
# setting comes from the environment, or it has its default.
_NO_ENV_FILE = str(Path(__file__).resolve().parent / "no_env_file")
if "app.core.config" in sys.modules:
    raise RuntimeError("app was imported before tests/conftest.py, so backend/.env may have been read")
runpy.run_path(os.path.join(_NO_ENV_FILE, "sitecustomize.py"))
os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (_NO_ENV_FILE, os.environ.get("PYTHONPATH"))))


def _real_nlp_stack_available() -> bool:
    """True when spaCy, its English model, and textstat are really installed.

    The stylometry tests need the real stack: with MagicMock stand-ins every
    metric comparison raises TypeError. Only stub them when they are missing.
    """
    try:
        import spacy  # noqa: F401
        import textstat  # noqa: F401

        return bool(spacy.util.is_package("en_core_web_sm"))
    except Exception:
        for _name in ("spacy", "textstat"):
            sys.modules.pop(_name, None)
        return False


_REAL_NLP = _real_nlp_stack_available()

for _mod in ("resend", "sentry_sdk", "stripe", "replicate", "psycopg2", "spacy", "textstat"):
    if _mod in ("spacy", "textstat") and _REAL_NLP:
        continue
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

# Stub app.scheduler.scheduler so importing it doesn't require a live
# PostgreSQL connection (APScheduler's SQLAlchemyJobStore needs psycopg2).
import types as _types

_scheduler_mod = _types.ModuleType("app.scheduler.scheduler")
_scheduler_mod.scheduler = MagicMock()
sys.modules["app.scheduler.scheduler"] = _scheduler_mod

# Also stub the jobstores module so direct imports don't fail.
_sqlalchemy_js = _types.ModuleType("apscheduler.jobstores.sqlalchemy")
_sqlalchemy_js.SQLAlchemyJobStore = MagicMock
sys.modules.setdefault("apscheduler.jobstores.sqlalchemy", _sqlalchemy_js)

# Stub google SDK modules so integrations/gemini.py is importable without a
# real API key or network access during test runs.
import types as _types

if "google" not in sys.modules:
    google_pkg = _types.ModuleType("google")
    google_pkg.__path__ = []  # make it a namespace package
    sys.modules["google"] = google_pkg

if "google.generativeai" not in sys.modules:
    sys.modules["google.generativeai"] = MagicMock()

# Stub the new google-genai SDK (google.genai) used by integrations/gemini.py.
# Without this, 'from google import genai' fails when google.genai hasn't been
# imported before conftest creates the fake google package.
if "google.genai" not in sys.modules:
    _genai_stub = MagicMock()
    sys.modules["google.genai"] = _genai_stub
    # Expose as attribute so 'from google import genai' resolves correctly.
    sys.modules["google"].genai = _genai_stub  # type: ignore[attr-defined]

if "google.genai.types" not in sys.modules:
    sys.modules["google.genai.types"] = MagicMock()

# Pre-import the real gemini module now that google.genai is stubbed.
# Some test files use sys.modules.setdefault("app.integrations.gemini", MagicMock())
# to stub heavy transitive deps; pre-importing here ensures the real module wins
# and those setdefault calls become no-ops.
import importlib as _importlib
_importlib.import_module("app.integrations.gemini")
_importlib.import_module("app.services.generation")
# Same for the generation worker: tests/routers/test_campaigns.py does
# sys.modules.setdefault("app.workers.generate", MagicMock()), which otherwise
# replaced the real worker for every later test (test_generation_service.py's
# run_generation tests failed only in a full run).
_importlib.import_module("app.workers.generate")


# Story 34-33: reconnect marks run in their own session from the app's session
# factory. No test may reach a real database, so every test gets a factory that
# refuses; the writes are best effort and log instead. Tests that check a write
# patch the factory (or the mark functions) themselves.
import pytest as _pytest


def _refusing_health_session():
    raise RuntimeError("no database in tests")


@_pytest.fixture(autouse=True)
def _no_real_health_session(monkeypatch):
    monkeypatch.setattr(
        "app.db.repositories.platform_connections._health_session_factory",
        _refusing_health_session,
    )
    yield


# Story 36-4: a stopping process starts no publish. A test that ends the
# lifespan leaves that switch on in this one.
@_pytest.fixture(autouse=True)
def _publishes_may_start():
    from app.workers import running_publishes

    running_publishes.allow_starting()
    yield


# Story 36-8a: every publish first asks where the Campaign's posts already are.
# A test with a mocked session has none, unless it patches the answer itself. Its Blog is not live either.
@_pytest.fixture(autouse=True)
def _nothing_published_on_a_mocked_session(monkeypatch):
    from unittest.mock import NonCallableMock

    from app.services import publishing

    real = publishing.get_published_platforms_for_campaign

    async def answer(db, campaign_id):
        return set() if isinstance(db, NonCallableMock) else await real(db, campaign_id)

    real_last = publishing.get_last_publish_results

    async def last(db, campaign_id):
        return {} if isinstance(db, NonCallableMock) else await real_last(db, campaign_id)

    monkeypatch.setattr(publishing, "get_last_publish_results", last)
    real_blog = publishing.blog_is_live

    async def blog(db, campaign_id):
        return False if isinstance(db, NonCallableMock) else await real_blog(db, campaign_id)

    monkeypatch.setattr(publishing, "get_published_platforms_for_campaign", answer)
    monkeypatch.setattr(publishing, "blog_is_live", blog)
    yield
