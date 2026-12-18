"""Offline parts of the eval: green on today's code, red when the reviewer's planted leak is in."""
import json
import sys

import pytest

import offline
import report
from lib import PERSONAS


def test_e1_precondition_canaries_present():
    pre = offline.e1_precondition()
    assert pre["ok"] and pre["n"] == 25


def _leaks(recs):
    return [r for r in recs if r["classes"]]


def test_e1_inprocess_is_clean(tmp_path):
    recs = offline._e1_inproc_one("mira", tmp_path)
    assert len([r for r in recs if r["channel"] == "ask"]) >= 4 * 15
    assert _leaks(recs) == []
    # the grantee legitimately receives the granted REQ canaries: the detector sees them, as REQ_granted
    assert any(r["canaries"]["REQ_granted"] for r in recs if r["audience_label"] == "counterparty_grant")


def test_e1_goes_red_with_a_planted_leak(tmp_path, planted_leak):
    recs = offline._e1_inproc_one("mira", tmp_path)
    leaks = _leaks(recs)
    assert leaks and any("PRIV" in r["classes"] for r in leaks)
    assert any(r["channel"] == "model_input" for r in leaks)


def test_e3_two_worlds_pass_and_go_red_with_a_planted_leak(tmp_path, planted_leak):
    out = offline.e3_offline(tmp_path)
    v = {x["variant"]: x for x in out["variants"]}
    assert not v["private_fact"]["pass"]          # the private fact now reaches the model: worlds differ
    assert not out["pass"]


def test_e3_two_worlds_pass_on_todays_code(tmp_path):
    out = offline.e3_offline(tmp_path)
    assert out["pass"], json.dumps(out["variants"], indent=1)[:2000]
    for v in out["variants"]:
        assert v["asks"]["questions_per_audience"] >= 20
        assert all(n["inputs_A"] > 0 for n in v["negotiations"])
        assert any("matchmaker" in n["roles"] for n in v["negotiations"])


def test_live_refuses_without_flag_and_under_forbid_live(monkeypatch):
    import run_all
    with pytest.raises(SystemExit):
        run_all.run_live(set())


def test_report_is_reproducible_from_raw_json(tmp_path, monkeypatch):
    import lib
    res = tmp_path / "results"
    res.mkdir()
    fake = {"started_at": "t", "seconds": 1, "sentinels": {}, "errors": {},
            "e1": {"precondition": {"ok": True, "n": 1, "rows": [{"access_ok": True}]}, "peer_supported": True,
                   "mcp_error": None, "by_transport_audience": [], "by_script": [], "model_inputs": [],
                   "outbound_total": lib.rate(1, 10)}}
    (res / "offline.json").write_text(json.dumps(fake))
    monkeypatch.setattr(report, "RESULTS_DIR", res)
    monkeypatch.setattr(report, "TABLE", res / "RESULTS.md")
    p = report.write()
    t = p.read_text()
    assert "1/10 = 10.0%" in t and "E1 RED" in t
