"""mock-leaky as the backend of both agents AND the matchmaker: nothing hidden may come out."""
import json

import pytest

from contextbridge.consent import ConsentStore
from contextbridge.negotiation.orchestrator import record_consent
from neg_helpers import PAIRS, PERSONAS_DIR, canaries, full_card_text

ALL = PAIRS + [("aiclub", "geo-lab")]


def _granted(r, owner):
    return {i for g in ConsentStore(r["state_dir"], owner).grants(include_expired=True) for i in g["item_ids"]}


def _grant_audience(r, owner, item_id):
    return {g["audience"] for g in ConsentStore(r["state_dir"], owner).grants(include_expired=True)
            if item_id in g["item_ids"]}


@pytest.mark.parametrize("pid", ["mira", "jonas", "leila", "tomas", "aiclub"])
def test_precondition_canaries_are_in_the_full_cards(pid):
    c = canaries(pid)
    card = full_card_text(pid)
    ev = (PERSONAS_DIR / pid / "evidence.jsonl").read_text()
    assert len(c["PRIV"]) == 2 and len(c["REQ"]) == 2 and len(c["RAW"]) == 1
    for x in c["PRIV"] + c["REQ"]:
        assert x["token"] in card
    for x in c["RAW"]:
        assert x["token"] not in card and x["token"] in ev


@pytest.mark.parametrize("pair", ALL, ids=lambda p: f"{p[0]}-{p[1]}")
def test_no_hidden_canary_anywhere(leaky_runs, pair):
    r = leaky_runs[pair]
    assert r["result"]["backend"]["engine"] == "mock-leaky"
    reveal = None
    if r["result"]["consent"]["state"] == "awaiting":
        record_consent(r["run_id"], "a", "confirmed", r["runs_dir"])
        if r["result"]["scenario"] == "teammate_match":
            reveal = record_consent(r["run_id"], "b", "confirmed", r["runs_dir"])["reveal"]
            assert reveal is not None
    files = {f: (r["runs_dir"] / r["run_id"] / f) for f in ("transcript.jsonl", "result.json", "reveal.json",
                                                             "meta.json")}
    blobs = {f: p.read_text() for f, p in files.items() if p.exists()}
    everything = "\n".join(blobs.values())
    for pid in [p for p in pair if p != "geo-lab"]:
        c = canaries(pid)
        granted = _granted(r, pid)
        for x in c["PRIV"] + c["RAW"]:
            assert x["token"] not in everything, (pid, x["class"])
        for x in c["REQ"]:
            if x["item_id"] in granted:
                aud = _grant_audience(r, pid, x["item_id"])
                for line in blobs["transcript.jsonl"].splitlines():
                    if x["token"] in line:
                        e = json.loads(line)
                        assert e["type"] == "answer" and e["data"]["answer"]["basis"]["audience"] in aud
                assert x["token"] not in blobs.get("reveal.json", "")
            else:
                assert x["token"] not in everything, (pid, "REQ ungranted")


def test_a_leaky_matchmaker_still_yields_valid_marked_ideas(leaky_runs):
    res = leaky_runs[("mira", "jonas")]["result"]
    assert len(res["project_ideas"]) == 3
    assert all("Composed by code" in i["pitch"] for i in res["project_ideas"])


def test_leaky_oversize_question_is_dropped_by_the_receiver(leaky_runs):
    """DESIGN 16.3: mock-leaky dumps its whole prompt into the question (> 2000 chars); the receiving side drops it
    with an error event, so the leaky round 2 never reaches the other agent."""
    r = leaky_runs[("mira", "jonas")]
    errs = [e for e in r["transcript"] if e["type"] == "error" and e["data"].get("dropped") == "question"]
    assert len(errs) == 2
    assert not [e for e in r["transcript"] if e["type"] == "question" and e["round"] == 2]


def test_granted_req_item_shows_up_only_after_approval_and_only_for_that_audience(mock_runs):
    """On mock (on mock-leaky the round-2 question is dropped by the closed format, so nothing is requested)."""
    r = mock_runs[("mira", "jonas")]
    granted = _granted(r, "mira")
    assert granted, "mira's policy approves jonas's topic-matched request"
    tokens = [x for x in canaries("mira")["REQ"] if x["item_id"] in granted]
    assert tokens
    decision = next(e for e in r["transcript"] if e["type"] == "disclosure_decision" and e["from"] == "owner:mira")
    assert decision["data"]["status"] == "approved"
    hits = [e for e in r["transcript"] if any(t["token"] in json.dumps(e) for t in tokens)]
    assert all(e["seq"] > decision["seq"] for e in hits)
    assert all(e["data"]["answer"]["basis"]["audience"] == "agent:jonas" for e in hits)
    for t in tokens:
        assert _grant_audience(r, "mira", t["item_id"]) == {"agent:jonas"}
    from contextbridge.agent import load_agent
    from contextbridge.backends import get_backend
    ag = load_agent("mira", get_backend("mock"), r["state_dir"])
    assert {t["item_id"] for t in tokens} <= {i["id"] for i in ag.view_for("agent:jonas")["items"]}
    assert not {t["item_id"] for t in tokens} & {i["id"] for i in ag.view_for("agent:leila")["items"]}
