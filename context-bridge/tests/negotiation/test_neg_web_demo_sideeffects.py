"""F4: `cb demo` and `cb demo --record` leave the checked page sample web/sample (and the kept runs/) byte-identical
and start no web server as a side effect; re-exporting the sample is an explicit act (`--export-sample` /
`--export-dir` / `cb web --export-static`). The command runs in a subprocess: a started server would block and
hit the timeout, which fails the test."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from contextbridge.negotiation import orchestrator as orch

PROJECT = Path(orch.PROJECT_DIR)
SAMPLE = PROJECT / "web" / "sample"


def _tree_hash(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


def _cb_demo(*args: str) -> str:
    env = {**os.environ, "CB_FORBID_LIVE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("CB_GEO_MCP_CMD", None)
    p = subprocess.run([sys.executable, "-m", "contextbridge.cli", "demo", *args], cwd=PROJECT, env=env,
                       capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


def test_demo_record_leaves_web_sample_identical_and_starts_no_server(tmp_path):
    before_sample, before_runs = _tree_hash(SAMPLE), _tree_hash(PROJECT / "runs")
    # no --no-web on purpose: --record alone must not serve (a server would block until the timeout)
    out = _cb_demo("--record", "--skip-agent-cards", "--runs-dir", str(tmp_path / "runs"),
                   "--state-dir", str(tmp_path / "state"))
    assert _tree_hash(SAMPLE) == before_sample
    assert _tree_hash(PROJECT / "runs") == before_runs
    assert "static sample: not exported" in out and "web server not started" in out
    assert "cb demo --record rewrote these tracked files" in out
    assert str(tmp_path / "runs" / "demo-mock-aiclub-geo" / "result.json") in out
    assert (tmp_path / "runs" / "demo-mock-mira-jonas" / "result.json").exists()


def test_plain_demo_writes_only_under_its_state_dir(tmp_path):
    before_sample, before_runs = _tree_hash(SAMPLE), _tree_hash(PROJECT / "runs")
    out = _cb_demo("--no-web", "--state-dir", str(tmp_path / "state"))
    assert _tree_hash(SAMPLE) == before_sample
    assert _tree_hash(PROJECT / "runs") == before_runs
    assert (tmp_path / "state" / "_demo" / "runs" / "demo-mock-mira-jonas" / "result.json").exists()
    assert "static sample: not exported" in out


def test_sample_export_is_explicit(tmp_path):
    out_dir = tmp_path / "sample"
    out = _cb_demo("--record", "--skip-agent-cards", "--runs-dir", str(tmp_path / "runs"),
                   "--state-dir", str(tmp_path / "state"), "--export-dir", str(out_dir))
    assert (out_dir / "api" / "runs" / "demo-mock-mira-jonas.json").exists()
    assert "static sample exported:" in out
