"""B1 core tests: no model calls. CB_FORBID_LIVE=1 for the whole session; runs.jsonl redirected to a temp file."""
import copy
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["CB_FORBID_LIVE"] = "1"

from b1_helpers import load_mini  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_FORBID_LIVE", "1")
    monkeypatch.setenv("CB_RUNS_FILE", str(tmp_path / "runs.jsonl"))
    yield


@pytest.fixture
def nora():
    return copy.deepcopy(load_mini("nora"))


@pytest.fixture
def felix():
    return copy.deepcopy(load_mini("felix"))


@pytest.fixture(params=["nora", "felix"])
def any_card(request):
    return copy.deepcopy(load_mini(request.param))


@pytest.fixture
def state_dir(tmp_path):
    d = tmp_path / "state"
    d.mkdir()
    return d
