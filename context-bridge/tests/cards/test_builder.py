import json
from collections import Counter

import pytest

from contextbridge.builder import build_persona, main, write_outputs
from contextbridge.card import card_rule_errors, schema_errors
from cb_cards_support import PERSONA_IDS, PERSONAS_DIR


@pytest.mark.parametrize("pid", PERSONA_IDS)
def test_stored_card_validates_and_meets_targets(pid):
    card = json.loads((PERSONAS_DIR / pid / "card.json").read_text())
    assert schema_errors(card, "card") == []
    assert card_rule_errors(card) == []
    items = card["items"]
    acc = Counter(it["access"] for it in items)
    assert len(items) >= 12
    assert acc["public"] >= 4 and acc["on_request"] >= 3 and acc["private"] >= 2
    assert all(it["teaser"] for it in items if it["access"] == "on_request")
    assert sum(it["status"] == "unconfirmed" for it in items) >= 2
    assert {"skill", "project", "working_on", "looking_for", "can_give"} <= {it["section"] for it in items}
    assert len({e["connector"] for it in items for e in it["evidence"]}) >= 3
    for it in items:
        assert len(it["summary"]) <= 400 and len(it["facts"]) <= 5 and all(len(f) <= 200 for f in it["facts"])
    assert card["built_by"]["extractor"] == "heuristic"


@pytest.mark.parametrize("pid", PERSONA_IDS)
def test_build_is_deterministic_and_matches_stored(pid, tmp_path):
    outs = []
    for i in range(2):
        card, evidence, report, _ = build_persona(pid)
        d = tmp_path / str(i)
        write_outputs(card, evidence, d)
        outs.append(((d / "card.json").read_bytes(), (d / "evidence.jsonl").read_bytes()))
    assert outs[0] == outs[1]
    assert outs[0][0] == (PERSONAS_DIR / pid / "card.json").read_bytes()
    assert outs[0][1] == (PERSONAS_DIR / pid / "evidence.jsonl").read_bytes()


def test_cli_build_with_explicit_sources(tmp_path, capsys):
    src = PERSONAS_DIR / "tomas" / "sources"
    rc = main(["--owner", "me", "--kind", "person", "--name", "Me", "--folder", str(src / "notes"),
               "--claude-export", str(src / "chats" / "claude_export.json"),
               "--github-fixture", str(src / "github.json"), "--extractor", "heuristic",
               "--generated-at", "2026-12-12T00:00:00Z", "--out", str(tmp_path / "out")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "section" in out and "public" in out and "confirmed" in out
    card = json.loads((tmp_path / "out" / "card.json").read_text())
    assert card["owner"]["id"] == "me" and card["generated_at"] == "2026-12-12T00:00:00Z"
    assert schema_errors(card, "card") == []


def test_cli_refuses_live_backend_without_confirmation(tmp_path, capsys):
    rc = main(["--persona", "mira", "--extractor", "llm", "--backend", "claude-cli", "--out", str(tmp_path)])
    assert rc == 2 and "confirm-send" in capsys.readouterr().err
    assert not (tmp_path / "card.json").exists()


def test_german_notes_get_topics():
    card = json.loads((PERSONAS_DIR / "tomas" / "card.json").read_text())
    can = next(it for it in card["items"] if it["title"] == "CAN-Telemetrie für den Akku")
    assert {"embedded", "firmware"} <= set(can["topics"])
    look = next(it for it in card["items"] if it["section"] == "looking_for")
    assert look["title"].startswith("Suche:") and "computer-vision" in look["topics"]


def test_service_case_public_facts():
    from contextbridge.policy import public_view
    card = json.loads((PERSONAS_DIR / "aiclub" / "card.json").read_text())
    view = public_view(card)
    facts = [f for it in view["items"] for f in it["facts"]]
    for line in ("Website: https://example.org/club", "Market: Vienna, students", "Language: en"):
        assert line in facts
    stub = json.loads((PERSONAS_DIR.parent / "fixtures" / "geo" / "stub_geo_report.json").read_text())
    assert stub["report"]["offer"]["url"] == "https://example.org/club"
    assert stub["report"]["offer"]["market"] == "Vienna, students"
    assert any(it["section"] == "looking_for" and "geo" in it["topics"] for it in view["items"])


def test_ground_truth_covers_all_pairs():
    gt = json.loads((PERSONAS_DIR / "ground_truth.json").read_text())
    pairs = {frozenset((p["a"], p["b"])) for p in gt["pairs"]}
    assert len(pairs) == 6 and all(len(p) == 2 for p in pairs)
    verdicts = {frozenset((p["a"], p["b"])): p["expected_verdict"] for p in gt["pairs"]}
    assert verdicts[frozenset(("mira", "tomas"))] == "no_match"
    assert verdicts[frozenset(("leila", "tomas"))] == "no_match"
    assert gt["service_case"]["public_offer_facts"]["url"] == "https://example.org/club"


def test_designed_non_matches_share_no_public_topics():
    def pub_topics(pid):
        card = json.loads((PERSONAS_DIR / pid / "card.json").read_text())
        return {t for it in card["items"] if it["access"] == "public" for t in it["topics"]}
    assert pub_topics("mira") & pub_topics("tomas") == set()
    assert pub_topics("leila") & pub_topics("tomas") == set()
    assert {"ai-agents", "mcp"} <= pub_topics("mira") & pub_topics("jonas")
