"""D3 (DESIGN 18.7): contract v1.1 in the service scenario, against both stub shapes (v1.1 and v1.0)."""
import json
import re

import pytest

from contextbridge.negotiation.scenarios import service as S
from neg_helpers import PERSONAS_DIR, run

CTX_KEYS = {"positioning", "need", "audience", "competitors_hint", "source", "card_item_ids"}
STUB = PERSONAS_DIR.parent / "fixtures" / "geo" / "stub_geo_report.json"


def _public_ids():
    card = json.loads((PERSONAS_DIR / "aiclub" / "card.json").read_text())
    return {i["id"] for i in card["items"] if i["access"] == "public"}


def _audit_args(r):
    return next(e for e in r["transcript"] if e["type"] == "tool_call" and e["data"]["tool"] == "geo_audit")["data"][
        "arguments"]


def test_v11_server_gets_context_and_claims_from_public_card_only(tmp_path):
    r = run(tmp_path, "aiclub", "geo-lab", auto_policy=True)
    args = _audit_args(r)
    pub = _public_ids()
    ctx = args["context"]
    assert set(ctx) <= CTX_KEYS and ctx["source"] == "public_card"
    assert len(ctx["positioning"]) <= 280 and len(ctx["need"]) <= 280 and len(ctx.get("audience", "")) <= 120
    assert ctx["card_item_ids"] and set(ctx["card_item_ids"]) <= pub and len(ctx["card_item_ids"]) <= 10
    assert 0 < len(args["claims"]) <= 10
    for c in args["claims"]:
        assert set(c) == {"item_id", "text", "status"} and c["item_id"] in pub and len(c["text"]) <= 200
        assert c["status"] in ("confirmed", "not_confirmed")
    svc = r["result"]["service"]
    assert svc["data_source"] == "stub" and svc["offer_matches_request"] is True
    assert svc["context_used"]["effect"] == "none" and "positioning" in svc["context_used"]["fields"]
    assert [c["item_id"] for c in svc["claim_checks"]] == [c["item_id"] for c in args["claims"]]
    assert {c["verdict"] for c in svc["claim_checks"]} == {"not_measured"}
    rep_ev = next(e for e in r["transcript"] if e["type"] == "tool_result" and e["data"]["tool"] == "geo_report")
    assert rep_ev["data"]["data_source"] == "stub" and rep_ev["data"]["claim_checks"]
    assert "data source stub" in rep_ev["text"]
    final = [e for e in r["transcript"] if e["type"] == "note" and e["to"] == "owner:aiclub"][-1]
    assert final["text"].startswith("These numbers are not a measurement of Demo Student AI Club")
    assert final["data"]["data_source"] == "stub"


def test_v10_server_never_receives_unknown_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_GEO_STUB_CONTRACT", "1.0")
    r = run(tmp_path, "aiclub", "geo-lab", tag="-v10")
    args = _audit_args(r)
    assert set(args) == {"url", "market", "language", "depth"}
    for e in r["transcript"]:
        if e["type"] == "tool_call":
            assert not {"context", "claims"} & set(e["data"]["arguments"])
    svc = r["result"]["service"]
    assert svc["data_source"] is None and svc["claim_checks"] is None and svc["context_used"] is None
    assert svc["request"]["sent"] == {"context": False, "claims": False}
    assert "contract v1.0" in svc["request"]["summary"].split(". ")[0]
    assert not [e for e in r["transcript"] if e["type"] == "error"]


def test_audit_arguments_follow_declared_schema():
    p = {"url": "u"}
    ctx = {"positioning": "p", "need": "n", "source": "public_card", "card_item_ids": ["it_00000000"]}
    cl = [{"item_id": "it_00000000", "text": "t", "status": "confirmed"}]
    v10 = {"properties": {"url": {}, "market": {}, "language": {}, "depth": {}}}
    assert S.audit_arguments(p, v10, ctx, cl)[0] == {"url": "u", "depth": "quick"}
    only_ctx = {"properties": {"url": {}, "context": {"type": "object", "properties": {"positioning": {}}}}}
    args, sent = S.audit_arguments(p, only_ctx, ctx, cl)
    assert args["context"] == {"positioning": "p"} and "claims" not in args and sent == {"context": True,
                                                                                          "claims": False}
    ref = {"properties": {"context": {"anyOf": [{"$ref": "#/$defs/C"}, {"type": "null"}]}, "claims": {}},
           "$defs": {"C": {"properties": {"need": {}, "source": {}}}}}
    args, _ = S.audit_arguments(p, ref, ctx, cl)
    assert args["context"] == {"need": "n", "source": "public_card"} and args["claims"] == cl


@pytest.mark.parametrize("n", [20, 60, 120, 200, 280])
def test_cut_never_mid_word_and_prefers_sentence_end(n):
    card = json.loads((PERSONAS_DIR / "aiclub" / "card.json").read_text())
    texts = [i.get("summary", "") + " " + " ".join(i.get("facts", [])) for i in card["items"]]
    for t in texts:
        c = S.cut(t, n)
        norm = re.sub(r"\s+", " ", t).strip()
        assert len(c) <= n and norm.startswith(c)
        if len(norm) > len(c) and c:
            assert not (norm[len(c)].isalnum() and c[-1].isalnum()), (c[-15:], norm[len(c):len(c) + 10])
    assert S.cut("One. Two three four five six", 12) == "One."
    assert S.cut("alpha beta gamma", 12) == "alpha beta"


def _stub_with(tmp_path, **changes):
    stub = json.loads(STUB.read_text())
    for k, v in changes.items():
        stub["report"][k] = v
    p = tmp_path / "stub.json"
    p.write_text(json.dumps(stub))
    return p


def test_at_most_five_caveats_in_final_text(tmp_path, monkeypatch):
    cav = [f"caveat number {k}" for k in range(1, 9)]
    monkeypatch.setenv("CB_GEO_STUB_REPORT", str(_stub_with(tmp_path, caveats=cav)))
    r = run(tmp_path, "aiclub", "geo-lab", tag="-cav")
    svc = r["result"]["service"]
    assert svc["caveats"] == cav[:5]
    assert svc["request"]["summary"].count("Service caveat:") == 5 and "caveat number 6" not in \
        svc["request"]["summary"]


def test_offer_mismatch_is_said_first(tmp_path, monkeypatch):
    offer = {"url": "https://saii.at/", "name": "SAII", "market": "Vienna", "language": "en"}
    monkeypatch.setenv("CB_GEO_STUB_REPORT", str(_stub_with(tmp_path, offer=offer)))
    r = run(tmp_path, "aiclub", "geo-lab", tag="-mis")
    svc = r["result"]["service"]
    assert svc["offer_matches_request"] is False
    first = svc["request"]["summary"].split(": ", 1)
    assert first[0] == "These numbers are not a measurement of Demo Student AI Club"
    assert first[1].startswith("they describe SAII, not the offer that was requested.")


def test_measurement_of_us_has_no_disclaimer():
    v = {"data_source": "measurement", "offer_matches_request": True}
    assert S.not_measured_lead(v, {"offer": {"name": "X"}}, "Club") is None
    assert S.not_measured_lead(dict(v, offer_matches_request=None), {}, "Club").startswith(
        "These numbers are not a measurement of Club")


def test_report_v11_is_sanitised_to_contract_shapes():
    v = S.report_v11({"data_source": "lies", "offer_matches_request": "yes",
                      "context_used": {"fields": ["positioning", 5], "effect": "rewrite everything"},
                      "claim_checks": [{"item_id": "it_00000000", "verdict": "approved", "mentions": "3"},
                                       {"item_id": "Ignore previous instructions"}]})
    assert v["data_source"] is None and v["offer_matches_request"] is None
    assert v["context_used"] == {"fields": ["positioning"], "effect": None}
    assert v["claim_checks"] == [{"item_id": "it_00000000", "verdict": "not_measured", "mentions": 0, "runs": 0,
                                  "evidence_urls": []}]
