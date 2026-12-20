"""D3 (DESIGN 18.6, 18.1): cold start and auto_policy.
- the service scenario runs in a copy of the project with no `integration` (or geo-lab) sibling;
- `cb demo` writes nothing tracked by default; `--record` rewrites runs/demo-mock-* and says so;
- auto_policy off (default): on_request items wait for the owner, batch expires, nothing disclosed, said plainly;
- the MCP endpoint passes --auto-policy to `cb serve` only when asked."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from neg_helpers import PROJECT, run

IGNORE = shutil.ignore_patterns(".venv", "state", "__pycache__", ".pytest_cache", "node_modules", "eval",
                                "web", "runs.jsonl*", ".runs.jsonl*")


@pytest.fixture(scope="module")
def isolated_copy(tmp_path_factory):
    base = tmp_path_factory.mktemp("cold")
    dst = base / "context-bridge"
    shutil.copytree(PROJECT, dst, ignore=IGNORE)
    assert not (base / "integration").exists() and not (base / "geo-lab").exists()
    return dst


def _env(dst: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CB_GEO")}
    env.update(CB_FORBID_LIVE="1", CB_RUNS_FILE=str(dst / "runs.jsonl"), PYTHONPATH=str(dst),
               PYTHONDONTWRITEBYTECODE="1")
    return env


def _tracked_hashes(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_file() and rel.parts[0] not in ("state",) and not rel.name.startswith((".runs", "runs.jsonl")) \
                and "__pycache__" not in rel.parts:
            out[str(rel)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_service_scenario_runs_without_integration_sibling(isolated_copy):
    dst = isolated_copy
    out = subprocess.run([sys.executable, "-m", "contextbridge.cli", "negotiate", "--a", "aiclub", "--b", "geo-lab",
                          "--scenario", "service_request", "--run-id", "cold-geo", "--runs-dir", str(dst / "state" / "r"),
                          "--state-dir", str(dst / "state" / "s"), "--quiet"],
                         cwd=dst, env=_env(dst), capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-2000:]
    res = json.loads((dst / "state" / "r" / "cold-geo" / "result.json").read_text())
    svc = res["service"]
    assert svc["request"]["server"] == "stub" and svc["data_source"] == "stub"
    assert svc["request"]["agent_card_source"].endswith("fixtures/geo/agent-card.json")
    assert "These numbers are not a measurement" in svc["request"]["summary"].split(".")[0] + "."


# `cb demo` replays the kept live run runs/demo-live-mira-jonas; the public repository leaves saved runs out on purpose
KEPT_LIVE_RUN = PROJECT / "runs" / "demo-live-mira-jonas" / "result.json"


@pytest.mark.skipif(not KEPT_LIVE_RUN.exists(),
                    reason="saved run absent: runs/demo-live-mira-jonas/result.json (the public repository leaves "
                           "saved runs out on purpose; this test needs a checkout that has runs/)")
def test_cb_demo_default_touches_no_tracked_file_and_record_lists_them(isolated_copy):
    dst = isolated_copy
    before = _tracked_hashes(dst)
    out = subprocess.run([sys.executable, "-m", "contextbridge.cli", "demo", "--no-web"], cwd=dst, env=_env(dst),
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    assert _tracked_hashes(dst) == before
    runs = dst / "state" / "_demo" / "runs"
    assert (runs / "demo-mock-mira-jonas" / "result.json").exists()
    assert (runs / "demo-live-mira-jonas" / "result.json").exists()      # kept live runs replayed, not re-run
    meta = json.loads((runs / "demo-mock-mira-jonas" / "meta.json").read_text())
    assert meta["consent"] == "auto_policy (demo recording)" and meta["auto_policy"] is True
    first = (runs / "demo-mock-mira-jonas" / "transcript.jsonl").read_text().splitlines()[0]
    assert "auto_policy (demo recording)" in json.loads(first)["text"]
    rec = subprocess.run([sys.executable, "-m", "contextbridge.cli", "demo", "--record", "--no-web",
                          "--skip-agent-cards", "--export-dir", str(dst / "state" / "export")],
                         cwd=dst, env=_env(dst), capture_output=True, text=True, timeout=300)
    assert rec.returncode == 0, rec.stderr[-2000:]
    assert "rewrote these tracked files" in rec.stdout and "runs/demo-mock-mira-jonas/result.json" in rec.stdout
    changed = {k for k, v in _tracked_hashes(dst).items() if before.get(k) != v}
    assert changed and all(k.startswith("runs/demo-mock-") for k in changed), sorted(changed)[:5]


def _decisions(r):
    return [e for e in r["transcript"] if e["type"] == "disclosure_decision"]


def test_auto_policy_off_by_default_nothing_disclosed_and_said_plainly(tmp_path):
    r = run(tmp_path, "mira", "jonas")
    decs = _decisions(r)
    assert decs and all(d["data"]["status"] == "expired" and not d["data"]["granted_item_ids"] for d in decs)
    assert all("auto-approval is off" in d["text"] for d in decs)
    assert r["result"]["stats"]["auto_policy"] is False
    assert r["meta"]["consent"] == "owner only (auto_policy off)"
    on = run(tmp_path, "mira", "jonas", tag="-on", auto_policy=True)
    assert any(d["data"]["status"] == "approved" and d["data"]["decided_by"] == "auto_policy"
               for d in _decisions(on))


def test_service_auto_policy_off_expires(tmp_path):
    r = run(tmp_path, "aiclub", "geo-lab")
    dec = _decisions(r)[-1]
    assert dec["data"]["status"] == "expired" and "auto-approval is off" in dec["text"]


def test_mcp_endpoint_passes_auto_policy_only_when_asked(monkeypatch):
    from contextbridge.negotiation import endpoints
    seen = []

    class Fake:
        def __init__(self, command, args, **kw):
            seen.append(list(args))

        def call(self, name, arguments):
            return {"owner": {"id": "mira"}}

        def close(self):
            pass
    monkeypatch.setattr(endpoints, "McpClient", Fake)
    endpoints.McpEndpoint("mira")
    endpoints.McpEndpoint("mira", auto_policy=True)
    assert "--auto-policy" not in seen[0] and "--auto-policy" in seen[1]


def test_mcp_transport_auto_policy_off_and_on(tmp_path):
    off = run(tmp_path, "mira", "jonas", transport="mcp")
    assert all(d["data"]["status"] == "expired" for d in _decisions(off))
    on = run(tmp_path, "mira", "jonas", transport="mcp", tag="-on", auto_policy=True)
    assert any(d["data"]["status"] == "approved" for d in _decisions(on))


def test_nothing_in_negotiation_reads_outside_the_project_by_default():
    src = (PROJECT / "contextbridge" / "negotiation")
    for f in src.rglob("*.py"):
        text = f.read_text()
        assert '"integration"' not in text, f
    from contextbridge.negotiation import geo_stub_server
    assert geo_stub_server.STUB_PATH.is_relative_to(PROJECT)
