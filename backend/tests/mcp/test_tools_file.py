"""The list of tools on the public guide says what the registry says."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.mcp.auth import RATE_LIMIT_CALLS, USER_RATE_LIMIT_CALLS
from app.mcp.registry import TOOL_LEVELS, TOOLS
from scripts import mcp_tools_file

SHARED, COPY = (path.read_text(encoding="utf-8") for path in mcp_tools_file.FILES)
DATA = json.loads(SHARED)
LISTED = {tool["name"]: tool for group in DATA["groups"] for tool in group["tools"]}


def test_both_files_are_the_same():
    assert SHARED == COPY


def test_names_titles_and_levels_are_the_registrys():
    assert {n: (t["title"], t["level"]) for n, t in LISTED.items()} == {n: (s.title, TOOL_LEVELS[n]) for n, s in TOOLS.items()}
    assert sum(len(group["tools"]) for group in DATA["groups"]) == len(TOOLS)


def test_the_limits_are_the_backends():
    assert DATA["limits"] == mcp_tools_file.build()["limits"]
    assert (DATA["limits"]["callsPerMinute"], DATA["limits"]["accountCallsPerMinute"]) == (RATE_LIMIT_CALLS, USER_RATE_LIMIT_CALLS)


def test_the_file_is_what_the_script_writes():
    assert mcp_tools_file.out_of_date(mcp_tools_file.text(mcp_tools_file.build())) == [], (
        "Run python -m scripts.mcp_tools_file from backend/."
    )


def test_a_tool_without_a_sentence_stops_the_script(monkeypatch):
    monkeypatch.setattr(mcp_tools_file, "GROUPS", mcp_tools_file.GROUPS[1:])
    with pytest.raises(SystemExit, match="list_clients"):
        mcp_tools_file.build()


def test_the_sentences_are_plain_and_say_what_stays_with_the_person():
    for name, tool in LISTED.items():
        sentence = tool["sentence"]
        assert sentence.endswith(".") and not re.search(r"—|–|--|_|PersonnaPress|\bAPI\b|\bthe person\b", sentence), name
    assert "Only you can open a new recording" in LISTED["list_recordings"]["sentence"]
    assert "You export the clip first" in LISTED["create_campaign_from_clip"]["sentence"]


@pytest.mark.parametrize("arguments", [["--chek"], ["check"]])
def test_a_wrong_argument_writes_nothing(monkeypatch, arguments):
    monkeypatch.setattr(sys, "argv", ["mcp_tools_file", *arguments])
    monkeypatch.setattr(mcp_tools_file, "FILES", ())
    with pytest.raises(SystemExit) as stop:
        mcp_tools_file.main()
    assert stop.value.code == 2


def test_the_script_reads_no_settings_file(tmp_path):
    """Run where a .env file lies that would break it."""
    (tmp_path / ".env").write_text("TRIAL_DAYS=broken\nDATABASE_URL=broken\nAPP_URL=\n", encoding="utf-8")
    backend = Path(mcp_tools_file.__file__).resolve().parents[1]
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")
    done = subprocess.run(
        [sys.executable, "-m", "scripts.mcp_tools_file", "--check"], cwd=tmp_path, capture_output=True, text=True, timeout=100,
        env={**{k: os.environ[k] for k in keep if k in os.environ}, "PYTHONPATH": str(backend)},
    )
    assert done.returncode == 0, done.stderr[-2000:]
    assert "up to date" in done.stdout
