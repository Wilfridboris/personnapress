"""The tests read no ``.env`` file: the one in ``backend/`` belongs to the live project."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
#: Made-up values: a text, a number, and one that is also in the environment.
PLANTED = "GEMINI_MODEL=planted\nTRIAL_DAYS=91\nANTHROPIC_API_KEY=planted\nANTHROPIC_MODEL=planted\n"
NAMES = ("GEMINI_MODEL", "TRIAL_DAYS", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")
_SHOW = f"""
import json
from app.core.config import Settings
print("SEEN", json.dumps([getattr(Settings(), name) for name in {NAMES}]))
"""
_PROBE = f"""
import subprocess, sys
from app.core.config import settings

def test_probe():
    exec({_SHOW!r})
    print("AT IMPORT", settings.GEMINI_MODEL)
    print(subprocess.run([sys.executable, "-c", {_SHOW!r}], capture_output=True, text=True, check=True).stdout)
"""


@pytest.fixture
def run(tmp_path):
    (tmp_path / ".env").write_text(PLANTED, encoding="utf-8")
    (tmp_path / "test_probe.py").write_text(_PROBE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in NAMES and k != "PYTHONPATH"}
    env.update(PYTHONPATH=str(BACKEND), ANTHROPIC_MODEL="from the environment")

    def _run(*arguments) -> str:
        done = subprocess.run(
            [sys.executable, *arguments], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=110,
        )
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
        return done.stdout

    return _run


def test_the_planted_file_would_be_read_without_our_setup(run):
    assert run("-c", _SHOW).strip() == 'SEEN ["planted", 91, "planted", "from the environment"]'


def test_nothing_of_a_planted_file_arrives_in_a_test_or_in_a_process_it_starts(run):
    from app.core.config import Settings

    out = run("-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "-p", "tests.conftest", "test_probe.py")
    defaults = [Settings.model_fields[name].default for name in NAMES[:3]]
    # In the test and in the process it starts.
    assert out.count(f"SEEN {json.dumps([*defaults, 'from the environment'])}") == 2
    assert f"AT IMPORT {defaults[0]}" in out and "planted" not in out


def test_this_run_is_covered():
    from pydantic_settings import BaseSettings

    assert BaseSettings._no_env_file and str(BACKEND / "tests" / "no_env_file") in os.environ["PYTHONPATH"].split(os.pathsep)
