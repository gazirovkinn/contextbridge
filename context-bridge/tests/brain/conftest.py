"""E1 brain tests: no model calls (CB_FORBID_LIVE=1), runs.jsonl redirected, every brain built in tmp_path."""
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

