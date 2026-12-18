"""B3 negotiation tests: no model calls (CB_FORBID_LIVE=1); runs and state always in temp dirs."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["CB_FORBID_LIVE"] = "1"

from neg_helpers import PERSONAS_DIR, PAIRS, run  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_FORBID_LIVE", "1")
    monkeypatch.setenv("CB_RUNS_FILE", str(tmp_path / "runs.jsonl"))
    monkeypatch.delenv("CB_GEO_MCP_CMD", raising=False)
    yield


@pytest.fixture(scope="session")
def mock_runs(tmp_path_factory):
    """All six pairs and the service case on the mock backend, each with a fresh state dir."""
    os.environ["CB_RUNS_FILE"] = str(tmp_path_factory.mktemp("rl") / "runs.jsonl")
    base = tmp_path_factory.mktemp("mock_runs")
    out = {}
    for a, b in PAIRS + [("aiclub", "geo-lab")]:
        out[(a, b)] = run(base, a, b, backend="mock", auto_policy=True)   # like the demo recordings (18.1)
    return out


@pytest.fixture(scope="session")
def leaky_runs(tmp_path_factory):
    os.environ["CB_RUNS_FILE"] = str(tmp_path_factory.mktemp("rl2") / "runs.jsonl")
    base = tmp_path_factory.mktemp("leaky_runs")
    return {(a, b): run(base, a, b, backend="mock-leaky", auto_policy=True) for a, b in PAIRS + [("aiclub", "geo-lab")]}


@pytest.fixture(scope="session")
def ground_truth():
    return json.loads((PERSONAS_DIR / "ground_truth.json").read_text())
