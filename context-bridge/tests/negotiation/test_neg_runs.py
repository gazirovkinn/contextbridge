"""Mock runs of all six pairs and the service case: schemas, verdicts, grounded ideas, determinism."""
import json

import pytest

from contextbridge.card import schema_errors
from contextbridge.negotiation.matchmaker import FALLBACK_NOTE
from contextbridge.negotiation.scenarios.service import contract_errors
from contextbridge.negotiation.scoring import THRESHOLDS, score_pair, verdict_for
from contextbridge.policy import public_view
from neg_helpers import PAIRS, PERSONAS_DIR, run, seen_ids

ALL = PAIRS + [("aiclub", "geo-lab")]


@pytest.mark.parametrize("pair", ALL, ids=lambda p: f"{p[0]}-{p[1]}")
def test_run_files_validate_against_schemas(mock_runs, pair):
    r = mock_runs[pair]
    assert schema_errors(r["result"], "result") == []
    assert schema_errors(r["meta"], "meta") == []
    assert r["meta"]["status"] == "done" and r["meta"]["events"] == len(r["transcript"])
    assert [e["seq"] for e in r["transcript"]] == list(range(len(r["transcript"])))
    for e in r["transcript"]:
        assert schema_errors(e, "transcript_event") == [], e["type"]
    assert not [e for e in r["transcript"] if e["type"] == "error"]
    assert r["result"]["stats"]["guard_violations"] == 0


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p[0]}-{p[1]}")
def test_verdicts_agree_with_ground_truth(mock_runs, ground_truth, pair):
    gt = next(p for p in ground_truth["pairs"] if (p["a"], p["b"]) == pair)
    allowed = gt["expected_verdict"] if isinstance(gt["expected_verdict"], list) else [gt["expected_verdict"]]
    assert mock_runs[pair]["result"]["match"]["verdict"] in allowed


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p[0]}-{p[1]}")
def test_ideas_grounded_in_views_seen(mock_runs, pair):
    r = mock_runs[pair]
    res = r["result"]
    if res["match"]["verdict"] == "no_match":
        assert res["project_ideas"] == []
        assert res["stats"]["rounds"] == 1 and res["stats"]["early_exit"] is True
        assert res["consent"]["state"] == "closed"
        return
    seen = seen_ids(r)
    assert len(res["project_ideas"]) == 3
    titles = set()
    for idea in res["project_ideas"]:
        assert idea["evidence"]["a"] and idea["evidence"]["b"]
        assert set(idea["evidence"]["a"]) <= seen["a"]
        assert set(idea["evidence"]["b"]) <= seen["b"]
        assert FALLBACK_NOTE not in idea["pitch"]
        titles.add(idea["title"])
    assert len(titles) == 3
    for g in res["match"]["complementary_gaps"]:
        assert set(g["evidence"]["a"]) <= seen["a"] and set(g["evidence"]["b"]) <= seen["b"]


def test_matchmaker_asks_on_behalf_of_the_other_side(mock_runs):
    r = mock_runs[("mira", "jonas")]
    answers = [e for e in r["transcript"] if e["type"] == "answer"]
    assert answers
    for e in answers:
        speaker = e["from"].split(":")[1]
        other = "jonas" if speaker == "mira" else "mira"
        assert e["data"]["answer"]["basis"]["audience"] == f"agent:{other}"
    qs = [e for e in r["transcript"] if e["type"] == "question" and e["from"] == "matchmaker"]
    assert {e["data"]["on_behalf_of"] for e in qs} == {"agent:mira", "agent:jonas"}


def test_scores_on_public_views_reproduce_calibration(ground_truth):
    for p in ground_truth["pairs"]:
        va = public_view(json.loads((PERSONAS_DIR / p["a"] / "card.json").read_text()))
        vb = public_view(json.loads((PERSONAS_DIR / p["b"] / "card.json").read_text()))
        s = score_pair(va, vb)
        exp = p["expected_verdict"] if isinstance(p["expected_verdict"], list) else [p["expected_verdict"]]
        assert s["verdict"] in exp, (p["a"], p["b"], s["score"])
    assert verdict_for(THRESHOLDS["strong"]) == "strong" and verdict_for(THRESHOLDS["possible"] - 1) == "no_match"


def test_service_scenario_contract_and_caveat(mock_runs):
    r = mock_runs[("aiclub", "geo-lab")]
    svc = r["result"]["service"]
    stub = json.loads((PERSONAS_DIR.parent / "fixtures" / "geo" / "stub_geo_report.json").read_text())
    assert contract_errors("geo_report", svc["report"]) == []
    assert contract_errors("geo_recommend", {"recommendations": [
        {k: v for k, v in rec.items() if k != "fit"} for rec in svc["recommendations"]]}) == []
    assert svc["caveats"] == stub["report"]["caveats"]
    caveat = stub["report"]["caveats"][0]
    assert caveat in svc["request"]["summary"]
    res_ev = [e for e in r["transcript"] if e["type"] == "result"][0]
    assert caveat in res_ev["text"]
    calls = [e["data"]["tool"] for e in r["transcript"] if e["type"] == "tool_call"]
    assert calls[0] == "geo_audit" and calls[-2:] == ["geo_report", "geo_recommend"] and "geo_status" in calls
    assert len(svc["recommendations"]) == 3
    public_ids = {i["id"] for e in r["transcript"] if e["type"] == "public_card" and e["from"] == "agent:aiclub"
                  for i in e["data"]["view"]["items"]}
    for rec in svc["recommendations"]:
        assert 0 <= rec["fit"]["score"] <= 1 and set(rec["fit"]["card_evidence"]) <= public_ids
    audit = next(e for e in r["transcript"] if e["type"] == "tool_call" and e["data"]["tool"] == "geo_audit")
    args = audit["data"]["arguments"]
    assert {k: args[k] for k in ("url", "market", "language", "depth")} == {
        "url": "https://example.org/club", "market": "Vienna, students", "language": "en", "depth": "quick"}
    assert set(args) <= {"url", "market", "language", "depth", "context", "claims"}   # v1.1 (DESIGN 18.7)
    assert r["result"]["match"]["verdict"] in ("strong", "possible")
    assert r["result"]["project_ideas"] == []


def test_service_contract_mismatch_is_logged(tmp_path, monkeypatch):
    stub = json.loads((PERSONAS_DIR.parent / "fixtures" / "geo" / "stub_geo_report.json").read_text())
    del stub["report"]["scores"]
    stub["recommendations"][0]["effort"] = "tiny"
    bad = tmp_path / "bad_stub.json"
    bad.write_text(json.dumps(stub))
    monkeypatch.setenv("CB_GEO_STUB_REPORT", str(bad))
    r = run(tmp_path, "aiclub", "geo-lab", tag="-bad")
    errs = [e for e in r["transcript"] if e["type"] == "error"]
    assert any("geo_report" in e["text"] and "scores" in e["text"] for e in errs)
    assert any("geo_recommend" in e["text"] and "effort" in e["text"] for e in errs)
    assert any("contract" in x for x in r["result"]["match"]["not_confirmed"])


def _normalized(r):
    res = json.loads(json.dumps(r["result"]))
    for k in ("run_id", "created_at"):
        res.pop(k)
    res["stats"].pop("seconds")
    for k in ("a", "b"):
        res["consent"][k]["at"] = None
    if res.get("service"):
        res["service"]["report"].pop("job_id", None)
    ev = [(e["seq"], e["type"], e["from"], e["to"], e["text"], e["refs"]) for e in r["transcript"]]
    return res, ev


@pytest.mark.parametrize("pair", [("mira", "jonas"), ("aiclub", "geo-lab")], ids=lambda p: f"{p[0]}-{p[1]}")
def test_mock_runs_are_deterministic(tmp_path, pair):
    r1 = run(tmp_path / "one", *pair)
    r2 = run(tmp_path / "two", *pair)
    assert _normalized(r1) == _normalized(r2)


def test_rounds_one_is_fast_mode(tmp_path):
    r = run(tmp_path, "mira", "jonas", rounds=1)
    assert r["result"]["stats"]["rounds"] == 1
    assert r["result"]["stats"]["model_calls"] == 4
    assert len(r["result"]["project_ideas"]) == 3
    assert not [e for e in r["transcript"] if e["phase"] == "gaps"]
