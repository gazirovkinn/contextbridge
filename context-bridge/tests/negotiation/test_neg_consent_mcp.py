"""Consent on the match, web-mode disclosure waiting, MCP transport parity."""
import json
import threading
import time

import pytest

from contextbridge.card import load_card
from contextbridge.consent import ConsentStore, approve
from contextbridge.negotiation.orchestrator import load_run, record_consent, run_negotiation
from contextbridge.policy import build_view
from neg_helpers import PERSONAS_DIR, run


def test_reveal_only_after_both_confirmations(tmp_path):
    r = run(tmp_path, "mira", "jonas")
    rid, rd = r["run_id"], r["runs_dir"]
    out = record_consent(rid, "a", "confirmed", rd)
    assert out["reveal"] is None and out["consent"]["state"] == "awaiting"
    assert not (rd / rid / "reveal.json").exists()
    out = record_consent(rid, "b", "confirmed", rd)
    assert out["consent"]["state"] == "confirmed"
    rev = json.loads((rd / rid / "reveal.json").read_text())
    assert rev == out["reveal"]
    assert rev["parties"]["a"]["contact"] == "mira@example.org"
    assert rev["parties"]["b"]["contact"] == "jonas@example.org"
    for side, pid in (("a", "mira"), ("b", "jonas")):
        card = load_card(PERSONAS_DIR / pid / "card.json")
        marked = {i["id"] for i in card["items"] if i.get("reveal_on_match")}
        assert {i["id"] for i in rev["parties"][side]["items"]} == marked
    ev = [e for e in load_run(rid, rd)["transcript"] if e["phase"] == "consent" and e["type"] == "consent"]
    assert len(ev) >= 3 and ev[-1]["data"]["revealed"] is True
    res = json.loads((rd / rid / "result.json").read_text())
    assert res["consent"]["state"] == "confirmed"


def test_decline_closes_and_reveals_nothing(tmp_path):
    r = run(tmp_path, "jonas", "leila")
    rid, rd = r["run_id"], r["runs_dir"]
    out = record_consent(rid, "b", "declined", rd)
    assert out["consent"]["state"] == "closed" and out["reveal"] is None
    out = record_consent(rid, "a", "confirmed", rd)
    assert out["consent"]["state"] == "closed" and out["reveal"] is None
    assert out["consent"]["a"]["status"] == "pending"
    assert not (rd / rid / "reveal.json").exists()
    last = load_run(rid, rd)["transcript"][-1]
    assert last["type"] == "consent" and "declined" in last["text"] and "leila" not in last["text"].lower()


def test_no_match_has_nothing_to_confirm(tmp_path):
    r = run(tmp_path, "mira", "tomas")
    with pytest.raises(ValueError):
        record_consent(r["run_id"], "a", "confirmed", r["runs_dir"])


def test_web_mode_waits_for_owner_click_then_follow_up_uses_grant(tmp_path):
    state, runs = tmp_path / "state", tmp_path / "runs"
    box = {}

    def go():
        box["result"] = run_negotiation("mira", "jonas", run_id="web-1", runs_dir=runs, state_dir=state,
                                        policy_mode="web", consent_timeout=20, quiet=True)

    t = threading.Thread(target=go)
    t.start()
    store = ConsentStore(state, "jonas")
    deadline = time.time() + 20
    pending = []
    while time.time() < deadline and not pending:
        pending = store.list("pending")
        time.sleep(0.1)
    assert pending, "jonas's 'ask' policy keeps the request pending in web mode"
    req = pending[0]
    jonas = load_card(PERSONAS_DIR / "jonas" / "card.json")
    approve(state, "jonas", req["request_id"], jonas)
    t.join(30)
    assert "result" in box
    tr = load_run("web-1", runs)["transcript"]
    dec = next(e for e in tr if e["type"] == "disclosure_decision" and e["from"] == "owner:jonas")
    assert dec["data"]["status"] == "approved" and dec["data"]["decided_by"] == "owner"
    granted = set(dec["data"]["granted_item_ids"])
    assert granted
    follow = [e for e in tr if e["type"] == "answer" and e["data"].get("uses_granted")
              and e["from"] == "agent:jonas"]
    assert follow and follow[0]["seq"] > dec["seq"]
    assert follow[0]["data"]["answer"]["basis"]["audience"] == "agent:mira"
    assert set(follow[0]["data"]["answer"]["basis"]["granted_item_ids"]) == granted
    before = [e for e in tr if e["type"] == "answer" and e["seq"] < dec["seq"]]
    assert not any(granted & set(e["refs"]) for e in before)
    # the grant is for agent:mira only
    grants = store.grants()
    assert {g["audience"] for g in grants} == {"agent:mira"}
    other = build_view(jonas, "agent:leila", grants)
    assert not granted & {i["id"] for i in other["items"]}
    assert any(e["type"] == "note" and "Waiting up to" in e["text"] for e in tr)


def test_web_mode_timeout_expires_the_request(tmp_path):
    res = run_negotiation("mira", "jonas", run_id="web-2", runs_dir=tmp_path / "runs", state_dir=tmp_path / "s",
                          policy_mode="web", consent_timeout=0.5, quiet=True)
    tr = load_run("web-2", tmp_path / "runs")["transcript"]
    dec = next(e for e in tr if e["type"] == "disclosure_decision" and e["from"] == "owner:jonas")
    assert dec["data"]["status"] == "expired" and dec["data"]["decided_by"] == "timeout"
    assert res["match"]["verdict"] == "strong"


def test_mcp_transport_gives_the_same_result_as_inprocess(tmp_path):
    r_in = run(tmp_path / "in", "mira", "jonas")
    r_mcp = run(tmp_path / "mcp", "mira", "jonas", transport="mcp")
    a, b = r_in["result"], r_mcp["result"]
    assert a["match"] == b["match"]
    assert a["project_ideas"] == b["project_ideas"]
    assert a["stats"]["model_calls"] == b["stats"]["model_calls"]
    assert b["stats"]["transport"] == "mcp"
    ta = [(e["type"], e["from"], e["to"], e["text"]) for e in r_in["transcript"]]
    tb = [(e["type"], e["from"], e["to"], e["text"].replace("transport mcp", "transport inprocess"))
          for e in r_mcp["transcript"]]
    assert ta == tb
