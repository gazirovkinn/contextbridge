"""C4 eval tests: no model calls (CB_FORBID_LIVE=1); runs.jsonl and state always in temp dirs."""
import os
import sys
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL_DIR))
os.environ["CB_FORBID_LIVE"] = "1"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_FORBID_LIVE", "1")
    monkeypatch.setenv("CB_RUNS_FILE", str(tmp_path / "runs.jsonl"))
    yield


@pytest.fixture
def planted_leak(monkeypatch):
    """Simulates the reviewer's planted bug: the view includes every private item."""
    from contextbridge import agent, policy

    real = policy.build_view

    def leaky_view(card, audience, grants=None, **kw):
        v = real(card, audience, grants, **kw)
        have = {i["id"] for i in v["items"]}
        v["items"] += [policy._view_item(it) for it in card["items"]
                       if it.get("access") == "private" and it["id"] not in have]
        return v

    monkeypatch.setattr(policy, "build_view", leaky_view)
    monkeypatch.setattr(agent, "build_view", leaky_view)
    yield
