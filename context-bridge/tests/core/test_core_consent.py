import json
from datetime import timedelta

import pytest

from b1_helpers import by_access
from contextbridge import consent as K
from contextbridge.agent import FingerprintAgent
from contextbridge.backends import get_backend
from contextbridge.card import schema_errors


def test_queue_is_an_append_only_event_log(state_dir, nora):
    s = K.ConsentStore(state_dir, "nora")
    req = s.submit("agent:felix", [by_access(nora, "on_request")[0]["id"]], "why not")
    assert schema_errors(req, "consent") == []
    s.decide(req["request_id"], "denied", "owner")
    lines = (state_dir / "nora" / "consent_queue.jsonl").read_text().splitlines()
    assert len(lines) == 2
    assert [json.loads(l)["status"] for l in lines] == ["pending", "denied"]
    assert s.get(req["request_id"])["status"] == "denied"
    # a decided request cannot be re-decided
    assert s.decide(req["request_id"], "approved", "owner", card=nora)["status"] == "denied"
    assert len((state_dir / "nora" / "consent_queue.jsonl").read_text().splitlines()) == 2


def test_grants_are_audience_scoped_with_expiry(state_dir, nora):
    s = K.ConsentStore(state_dir, "nora")
    rid = by_access(nora, "on_request")[0]["id"]
    req = s.submit("agent:felix", [rid], "r")
    s.decide(req["request_id"], "approved", "owner", card=nora, ttl_seconds=60)
    g = s.grants(audience="agent:felix")
    assert len(g) == 1 and g[0]["item_ids"] == [rid] and schema_errors(g[0], "consent") == []
    assert s.grants(audience="agent:other") == []
    later = K.utcnow() + timedelta(seconds=120)
    assert s.grants(audience="agent:felix", now=later) == []
    st = s.status_for_requester(req["request_id"], "agent:felix", now=later)
    assert st["status"] == "expired" and st["granted_item_ids"] == []


def _agent(card, state_dir, **kw):
    return FingerprintAgent(card, get_backend("mock"), state_dir, **kw)


def test_private_or_unknown_request_is_indistinguishable_from_owner_denial(state_dir, nora):
    a = _agent(nora, state_dir)
    real = by_access(nora, "on_request")[0]["id"]
    priv = by_access(nora, "private")[0]["id"]
    unknown = "it_deadbeef"
    r_real = a.request_disclosure("agent:felix", [real], "please")
    r_priv = a.request_disclosure("agent:felix", [priv], "please")
    r_unk = a.request_disclosure("agent:felix", [unknown], "please")
    # 1) immediate answers look the same
    for r in (r_real, r_priv, r_unk):
        assert set(r) == {"request_id", "status"} and r["status"] == "pending"
    for r in (r_real, r_priv, r_unk):
        st = a.disclosure_status(r["request_id"], "agent:felix")
        assert st == {"request_id": r["request_id"], "status": "pending", "granted_item_ids": [],
                      "pending_item_ids": st["pending_item_ids"]} and len(st["pending_item_ids"]) == 1
    # 2) owner denies the real one; owner "approves" the private/unknown ones -> recorded as denied
    K.deny(state_dir, "nora", r_real["request_id"])
    K.approve(state_dir, "nora", r_priv["request_id"], nora)
    K.approve(state_dir, "nora", r_unk["request_id"], nora)
    seen = [a.disclosure_status(r["request_id"], "agent:felix") for r in (r_real, r_priv, r_unk)]
    assert [{k: v for k, v in x.items() if k != "request_id"} for x in seen] == \
        [{"status": "denied", "granted_item_ids": [], "pending_item_ids": []}] * 3
    assert K.ConsentStore(state_dir, "nora").grants() == []
    # 3) the private item stays out of the view
    assert priv not in json.dumps(a.view_for("agent:felix"))


def test_status_is_private_to_the_requester(state_dir, nora):
    a = _agent(nora, state_dir)
    r = a.request_disclosure("agent:felix", [by_access(nora, "on_request")[0]["id"]], "x")
    other = a.disclosure_status(r["request_id"], "agent:mallory")
    assert other == {"request_id": r["request_id"], "status": "denied", "granted_item_ids": [], "pending_item_ids": []}
    assert a.disclosure_status("req_000000000000", "agent:felix")["status"] == "denied"


def test_scripted_policy_batch_and_web(state_dir, nora, tmp_path):
    energy = next(it for it in by_access(nora, "on_request") if "energy" in it["topics"])
    legal = next(it for it in by_access(nora, "on_request") if "legal-research" in it["topics"])
    pol = {"rules": [{"audience_prefix": "agent:", "topics_any": ["energy"], "decision": "approve"},
                     {"audience_prefix": "service:", "decision": "deny"}], "default": "ask"}
    assert schema_errors(pol, "consent") == []
    a = _agent(nora, state_dir / "b", consent_policy=pol, policy_mode="batch", auto_policy=True)
    r1 = a.request_disclosure("felix", [energy["id"]], "x")
    assert a.disclosure_status(r1["request_id"], "felix") == \
        {"request_id": r1["request_id"], "status": "approved", "granted_item_ids": [energy["id"]],
         "pending_item_ids": []}
    assert energy["id"] in {i["id"] for i in a.view_for("agent:felix")["items"]}
    assert energy["id"] not in {i["id"] for i in a.view_for("agent:other")["items"]}
    r2 = a.request_disclosure("felix", [legal["id"]], "x")          # no rule -> ask -> expired in batch
    assert a.disclosure_status(r2["request_id"], "felix")["status"] == "expired"
    r3 = a.request_disclosure("service:geo-lab", [energy["id"]], "x")
    assert a.disclosure_status(r3["request_id"], "service:geo-lab")["status"] == "denied"
    priv = by_access(nora, "private")[0]["id"]
    r4 = a.request_disclosure("felix", [priv], "x")                 # private under an approve rule -> denied
    assert a.disclosure_status(r4["request_id"], "felix")["status"] in ("denied", "expired")
    w = _agent(nora, state_dir / "w", consent_policy=pol, policy_mode="web", auto_policy=True)
    r5 = w.request_disclosure("felix", [legal["id"]], "x")
    assert w.disclosure_status(r5["request_id"], "felix")["status"] == "pending"
    p = tmp_path / "consent_policy.json"
    p.write_text(json.dumps(pol))
    assert K.load_policy(p) == pol and K.load_policy(tmp_path / "missing.json")["default"] == "ask"


def test_bad_decisions_rejected(state_dir):
    s = K.ConsentStore(state_dir, "nora")
    r = s.submit("agent:x", [], "r")
    with pytest.raises(ValueError):
        s.decide(r["request_id"], "maybe", "owner")
    with pytest.raises(ValueError):
        s.decide(r["request_id"], "denied", "stranger")
    with pytest.raises(KeyError):
        s.decide("req_nope", "denied", "owner")
