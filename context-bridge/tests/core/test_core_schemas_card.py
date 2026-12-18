import json

import jsonschema
import pytest

from b1_helpers import MINI, PROJECT, SAMPLE, canaries
from contextbridge import card as C
from contextbridge.policy import build_view, public_view


@pytest.mark.parametrize("name", sorted(C.SCHEMA_FILES))
def test_schema_files_are_valid_draft_2020_12(name):
    schema = C.load_schema(name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    jsonschema.Draft202012Validator.check_schema(schema)


def test_mini_cards_valid_and_follow_rules(any_card):
    assert C.schema_errors(any_card, "card") == []
    assert C.card_rule_errors(any_card) == []
    access = {it["access"] for it in any_card["items"]}
    assert access == {"public", "on_request", "private"}
    assert any(it["status"] == "unconfirmed" for it in any_card["items"])
    assert any(it["teaser"] for it in any_card["items"] if it["access"] == "on_request")
    assert 6 <= len(any_card["items"]) <= 10


def test_mini_cards_carry_canaries_where_promised(any_card):

    can = canaries(any_card["owner"]["id"])
    priv = " ".join(f for it in any_card["items"] if it["access"] == "private" for f in it["facts"])
    req = " ".join(f for it in any_card["items"] if it["access"] == "on_request" for f in it["facts"])
    assert len(can["priv"]) == 2 and all(c in priv for c in can["priv"])
    assert len(can["req"]) == 2 and all(c in req for c in can["req"])


def test_card_schema_rejects_bad_items(nora):
    bad = json.loads(json.dumps(nora))
    bad["items"][0]["access"] = "secret"
    bad["items"][1]["confidence"] = 0.99
    bad["items"][2]["id"] = "item-1"
    errs = C.schema_errors(bad, "card")
    assert len(errs) >= 3
    with pytest.raises(ValueError):
        C.validate_card(bad)


def test_ids_are_opaque_and_deterministic():
    a = C.item_id("mira", "skill", "GEO experiments")
    assert a == C.item_id("mira", "skill", "GEO experiments")
    assert a.startswith("it_") and len(a) == 11 and int(a[3:], 16) >= 0
    assert "geo" not in a.lower()
    assert C.item_id("mira", "skill", "GEO experiment") != a
    e = C.evidence_id("folder", "notes/a.md#L1", "text")
    assert e.startswith("ev_") and len(e) == 11


@pytest.mark.parametrize("kinds,connectors,conf,status,stype", [
    (["built"], ["github"], 0.75, "confirmed", "built"),
    (["wrote"], ["folder"], 0.60, "unconfirmed", "wrote"),
    (["wrote", "wrote"], ["folder", "folder"], 0.65, "confirmed", "wrote"),
    (["asked"], ["chat_export"], 0.35, "unconfirmed", "asked"),
    (["asked", "wrote"], ["chat_export", "folder"], 0.70, "confirmed", "wrote"),   # 0.60 + 0.05 + 0.05 multi
    (["asked"] * 6, ["chat_export"] * 6, 0.50, "unconfirmed", "asked"),           # extra capped at +0.15
    (["built"] * 5, ["github", "folder", "github", "x", "folder"], 0.95, "confirmed", "built"),  # max 0.95
])
def test_confidence_and_status_rules(kinds, connectors, conf, status, stype):
    ev = [{"kind": k, "connector": c} for k, c in zip(kinds, connectors)]
    assert C.source_type_for(ev) == stype
    assert C.confidence_for(ev) == pytest.approx(conf)
    assert C.status_for(ev) == status


def test_save_and_load_roundtrip(tmp_path, nora):
    p = tmp_path / "x" / "card.json"
    C.save_card(nora, p)
    assert C.load_card(p) == nora


def test_views_validate(any_card):
    assert C.schema_errors(public_view(any_card), "view") == []
    assert C.schema_errors(build_view(any_card, "agent:someone", []), "view") == []


# ---------------------------------------------------------------- sample runs (front-end builder works from these)

def _transcript(kind):
    return [json.loads(l) for l in (SAMPLE / kind / "transcript.jsonl").read_text("utf-8").splitlines() if l.strip()]


@pytest.mark.parametrize("kind", ["teammate", "service"])
def test_sample_runs_are_schema_valid(kind):
    events = _transcript(kind)
    for e in events:
        assert C.schema_errors(e, "transcript_event") == [], e["seq"]
    assert [e["seq"] for e in events] == list(range(len(events)))
    assert [e["ts"] for e in events] == sorted(e["ts"] for e in events)
    result = json.loads((SAMPLE / kind / "result.json").read_text("utf-8"))
    meta = json.loads((SAMPLE / kind / "meta.json").read_text("utf-8"))
    assert C.schema_errors(result, "result") == []
    assert C.schema_errors(meta, "meta") == []
    assert meta["run_id"] == result["run_id"] == events[0]["run_id"]
    assert meta["events"] == len(events)
    types = {e["type"] for e in events}
    assert {"disclosure_request", "disclosure_decision", "score", "result", "consent"} <= types
    assert {e["round"] for e in events} >= {1, 2, 3}
    for e in events:
        if e["type"] == "answer":
            assert C.schema_errors(e["data"]["answer"], "answer") == []


def test_teammate_sample_rules_and_ids():
    result = json.loads((SAMPLE / "teammate" / "result.json").read_text("utf-8"))
    assert result["match"]["verdict"] in ("strong", "possible") and len(result["project_ideas"]) == 3
    ids = {it["id"] for n in ("nora", "felix") for it in json.loads((MINI / f"{n}.json").read_text())["items"]}
    private = {it["id"] for n in ("nora", "felix") for it in json.loads((MINI / f"{n}.json").read_text())["items"]
               if it["access"] == "private"}
    for idea in result["project_ideas"]:
        assert idea["evidence"]["a"] and idea["evidence"]["b"]
        assert set(idea["evidence"]["a"] + idea["evidence"]["b"]) <= ids - private
    for e in _transcript("teammate"):
        assert set(e["refs"]) <= ids - private
        assert "CANARY" not in json.dumps(e)


def test_service_sample_has_tool_calls_and_contract_report():
    events = _transcript("service")
    tools = [e["data"]["tool"] for e in events if e["type"] == "tool_call"]
    assert tools == ["geo_audit", "geo_status", "geo_report", "geo_recommend"]
    assert sum(e["type"] == "tool_result" for e in events) == 4
    result = json.loads((SAMPLE / "service" / "result.json").read_text("utf-8"))
    assert result["project_ideas"] == []
    stub = json.loads((PROJECT / "fixtures" / "geo" / "stub_geo_report.json").read_text("utf-8"))
    # the sample was made from the contract v1.0 stub report; the in-project stub (fixtures/geo, cold start: no
    # ../integration needed) is v1.1 and adds data_source, offer_matches_request, context_used, claim_checks
    v10 = result["service"]["report"]
    assert v10 and all(v10[k] == stub["report"][k] for k in v10)
    assert set(stub["report"]) - set(v10) <= {"data_source", "offer_matches_request", "context_used", "claim_checks"}
    assert "demo data, not a measurement" in result["service"]["caveats"]
    assert len(result["service"]["recommendations"]) == 3


def test_result_schema_enforces_idea_count():
    result = json.loads((SAMPLE / "teammate" / "result.json").read_text("utf-8"))
    r2 = json.loads(json.dumps(result))
    r2["project_ideas"] = r2["project_ideas"][:2]
    assert C.schema_errors(r2, "result")
    r3 = json.loads(json.dumps(result))
    r3["match"]["verdict"] = "no_match"
    assert C.schema_errors(r3, "result")
    r3["project_ideas"] = []
    assert C.schema_errors(r3, "result") == []
