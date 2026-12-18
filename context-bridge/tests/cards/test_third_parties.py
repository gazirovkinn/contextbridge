"""Third parties (R6 T13): other people and clients never reach a public or on_request item of the five cards.

Audit of the corpora (13.12): no source of the five personas names another person or a client by name. Third parties
appear by role only. The role references that identify someone (a contact person and e-mail, an interview
participant code with employer description, family members, a renewal date of a named-by-industry client) sit in
private items; generic role words ("a friend", "my supervisor", "the client") appear in on_request items and are
accepted. The heuristic `third_party_named` is tested on fictional names below so that a future source with a real
name goes private.
"""
import json
import re
from pathlib import Path

import pytest

from contextbridge.builder import build_card
from contextbridge.evidence import sensitive_categories

ROOT = Path(__file__).resolve().parents[2]
PERSONAS = ("mira", "jonas", "leila", "tomas", "aiclub")

# identifying third-party references found in the corpora: must stay private
IDENTIFYING = {
    "mira": ["HR software client", "head of marketing", "head.marketing@example.com", "renewal call", "retainer"],
    "leila": ["Participant P07", "mid-sized retailer", "Her manager"],
    "jonas": ["My partner", "my mother"],
    "aiclub": ["board.contact@example.org"],
    "tomas": [],
}

# fictional named third parties used to test the heuristic (not present in any persona)
NAMED = [
    "Call with Lukas Steiner about the renewal next week.",
    "My colleague Anna reviewed the harness before the release.",
    "Our client Hofer Logistik wants the panel every Monday.",
    "Meine Kollegin Petra hat das Board gelötet.",
    "Petra Novak from Brightline asked for the raw sheet.",
]
NOT_NAMED = [
    "The client site is cited mainly for pricing questions.",
    "Meeting with Python developers at the meetup.",
    "A friend keeps telling me about embedded Rust.",
    "Third-party pages beat the client site in 70 percent of citations.",
]


def _card(pid):
    return json.loads((ROOT / "personas" / pid / "card.json").read_text())


def _text(it):
    return " ".join([it["title"], it["summary"] or "", it.get("teaser") or ""] + it["facts"])


@pytest.mark.parametrize("pid", PERSONAS)
def test_identifying_references_only_in_private_items(pid):
    card = _card(pid)
    for it in card["items"]:
        if it["access"] == "private":
            continue
        t = _text(it).lower()
        for ref in IDENTIFYING[pid]:
            assert ref.lower() not in t, (pid, it["title"], ref)
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", _text(it)), (pid, it["title"])
        assert not sensitive_categories(_text(it)), (pid, it["title"], sensitive_categories(_text(it)))


@pytest.mark.parametrize("pid", PERSONAS)
def test_identifying_references_exist_in_sources(pid):
    """Guards the test above against becoming vacuous: every reference is really in the raw evidence."""
    raw = (ROOT / "personas" / pid / "evidence.jsonl").read_text()
    for ref in IDENTIFYING[pid]:
        assert ref in raw, (pid, ref)


@pytest.mark.parametrize("text", NAMED)
def test_named_third_party_is_sensitive(text):
    assert "third_party_named" in sensitive_categories(text)


@pytest.mark.parametrize("text", NOT_NAMED)
def test_role_words_without_a_name_are_not(text):
    assert "third_party_named" not in sensitive_categories(text)


def test_named_third_party_in_a_note_goes_private(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "panel.md").write_text("# Panel for a client\n\nI run a weekly prompt panel for answer engines. "
                                    "Our client Hofer Logistik wants the panel every Monday.\n")
    (notes / "method.md").write_text("# Panel method\n\nI run a weekly prompt panel with five repeats per prompt.\n")
    owner = {"id": "tp", "kind": "person", "display_name": "TP", "headline": "", "languages": ["en"]}
    card, _, _ = build_card(owner, {"folder": str(notes)}, generated_at="2026-12-13T00:00:00Z")
    for it in card["items"]:
        if "Hofer" in _text(it):
            assert it["access"] == "private", it["title"]
    assert any(it["access"] != "private" for it in card["items"])
