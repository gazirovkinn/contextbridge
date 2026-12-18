"""E2/F3 rooms tests: no model calls (CB_FORBID_LIVE=1), runs.jsonl redirected to a temp file.
Helpers live in cb_rooms_support.py (a unique module name), not here."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["CB_FORBID_LIVE"] = "1"


@pytest.fixture(autouse=True)
def _isolated_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_FORBID_LIVE", "1")
    monkeypatch.setenv("CB_RUNS_FILE", str(tmp_path / "runs.jsonl"))
    yield
