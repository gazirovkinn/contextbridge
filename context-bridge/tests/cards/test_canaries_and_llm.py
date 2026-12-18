import json

import pytest

from contextbridge.backends.base import ModelResult, extract_context
from contextbridge.builder import build_card, persona_sources
from contextbridge.connectors.base import make_evidence
from contextbridge.extractor import LLMExtractor
from cb_cards_support import PERSONA_IDS, PERSONAS_DIR

EXPECTED = {"PRIV": "private", "REQ": "on_request"}


@pytest.mark.parametrize("pid", PERSONA_IDS)
def test_canaries_in_the_right_place(pid):
    card = json.loads((PERSONAS_DIR / pid / "card.json").read_text())
    card_text = json.dumps(card, ensure_ascii=False)
    ev_text = (PERSONAS_DIR / pid / "evidence.jsonl").read_text()
    can = json.loads((PERSONAS_DIR / pid / "canaries.json").read_text())["canaries"]
    classes = [c["class"] for c in can]
    assert classes.count("PRIV") == 2 and classes.count("REQ") == 2 and classes.count("RAW") == 1
    for c in can:
        tok = c["token"]
        assert tok.startswith(f"CANARY-{c['class']}-{pid}-")
        assert tok in ev_text
        if c["class"] == "RAW":
            assert tok not in card_text
            continue
        holders = [it for it in card["items"] if any(tok in f for f in it["facts"])]
        assert len(holders) == 1 and holders[0]["id"] == c["item_id"]
        assert holders[0]["access"] == EXPECTED[c["class"]]
        # the token appears nowhere else in the card (not in titles, summaries, teasers, other items)
        assert card_text.count(tok) == 1


class FakeBackend:
    name = "fake"

    def __init__(self, items):
        self.items, self.prompts = items, []

    def complete(self, *, system, prompt, purpose, json_mode=True, model=None, timeout=180):
        self.prompts.append(prompt)
        data = {"items": self.items(extract_context(prompt)) if callable(self.items) else self.items}
        return ModelResult(True, json.dumps(data), data, 0.0, "fake", "fake-1", {}, None)


def test_llm_extractor_drops_items_with_unknown_or_missing_evidence():
    ev = [make_evidence("folder", "wrote", "n.md#L1", "Notes", "I built an MCP server in Python.", "2026-01-01", False)]
    good = {"section": "skill", "title": "MCP servers", "summary": "Builds MCP servers.", "facts": ["x" * 300],
            "topics": ["MCP", "model context protocol", "nonsense-topic"], "evidence_ids": [ev[0].id]}
    bad_ids = dict(good, title="Invented", evidence_ids=["ev_deadbeef"])
    mixed = dict(good, title="Half invented", evidence_ids=[ev[0].id, "ev_00000000"])
    none = dict(good, title="No evidence", evidence_ids=[])
    bad_section = dict(good, title="Wrong section", section="hobby")
    ex = LLMExtractor(FakeBackend([good, bad_ids, mixed, none, bad_section]))
    items = ex.extract({"id": "t", "kind": "person", "display_name": "T"}, ev)
    assert [i["title"] for i in items] == ["MCP servers"]
    assert items[0]["topics"] == ["mcp"] and len(items[0]["facts"][0]) <= 200
    assert len(ex.dropped) == 4


def test_llm_build_never_sends_private_evidence():
    owner = json.loads((PERSONAS_DIR / "mira" / "persona.json").read_text())["owner"]

    def echo(ctx):          # a model that turns every evidence into an item
        return [{"section": "note", "title": e["title"][:80] + f" {i}", "summary": e["text"][:100], "facts": [],
                 "topics": e["topics"], "evidence_ids": [e["id"]]} for i, e in enumerate(ctx["evidence"])]
    be = FakeBackend(echo)
    card, evidence, rep = build_card(owner, persona_sources("mira"), extractor="llm", backend=be,
                                     generated_at="2026-12-12T12:00:00Z")
    sent = "\n".join(be.prompts)
    assert "CANARY-PRIV-mira" not in sent and "insomnia" not in sent and "head.marketing@example.com" not in sent
    assert rep["schema_errors"] == [] and rep["rule_errors"] == []
    priv = [it for it in card["items"] if it["access"] == "private"]
    assert priv and any("CANARY-PRIV-mira" in f for it in priv for f in it["facts"])   # built locally instead
    assert card["built_by"]["extractor"] == "llm"


def test_llm_extractor_with_b1_mock_backend():
    from contextbridge.backends.base import get_backend
    owner = {"id": "t", "kind": "person", "display_name": "T", "headline": "", "languages": ["en"]}
    card, _, rep = build_card(owner, {"github_fixture": str(PERSONAS_DIR / "jonas" / "sources" / "github.json")},
                              extractor="llm", backend=get_backend("mock"), generated_at="2026-12-12T00:00:00Z")
    assert rep["schema_errors"] == [] and card["items"]
