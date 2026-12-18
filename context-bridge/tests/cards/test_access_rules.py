import json

from contextbridge import access_rules
from contextbridge.builder import build_card, persona_sources
from contextbridge.connectors.base import make_evidence
from contextbridge.evidence import sensitive_categories
from cb_cards_support import PERSONA_IDS, PERSONAS_DIR

OWNER = {"id": "tester", "kind": "person", "display_name": "Test Person", "headline": "", "languages": ["en"]}


def _write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_frontmatter_private_dir_sensitive_and_default(tmp_path):
    notes = tmp_path / "notes"
    _write(notes / "open.md", "---\ndate: 2026-01-02\ntags: [project]\n---\n# Robot arm project\n\n"
                              "I built a small robot arm with a ROS 2 driver and tested it for two weeks.\n")
    _write(notes / "shared.md", "---\ncb_access: public\n---\n# Public talk notes\n\nI explained PID control loops.\n")
    _write(notes / "secret.md", "---\ncb_access: private\n---\n# Draft\n\nI wrote a firmware driver for an IMU.\n")
    _write(notes / "private" / "diary.md", "# Diary\n\nI soldered a PCB for the drone frame.\n")
    _write(notes / "money.md", "# Budget\n\nMy salary is too low and the rent went up this year.\n")
    card, _, rep = build_card(OWNER, {"folder": str(notes)}, generated_at="2026-12-12T00:00:00Z")
    assert not rep["schema_errors"]
    by_title = {it["title"]: it for it in card["items"]}
    assert by_title["Robot arm project"]["access"] == "on_request"          # conservative default
    assert by_title["Robot arm project"]["teaser"]
    assert by_title["Public talk notes"]["access"] == "public"              # explicit frontmatter label
    assert by_title["Draft"]["access"] == "private"                         # cb_access: private
    assert by_title["Diary"]["access"] == "private"                         # private/ folder
    assert by_title["Budget"]["access"] == "private"                        # sensitive pattern (money)
    assert all(it["teaser"] is None for it in card["items"] if it["access"] != "on_request")


def test_sensitive_patterns():
    assert "money" in sensitive_categories("My salary review is next week")
    assert "health" in sensitive_categories("Ich war beim Arzt wegen Burnout")
    assert "family" in sensitive_categories("my mother lives in Graz")
    assert "credentials" in sensitive_categories("the API key is in the vault")
    assert "third_party_contact" in sensitive_categories("write to someone@example.com")
    assert sensitive_categories("I built an MCP server with a health check endpoint and token budget") == []


def test_restricted_evidence_never_feeds_aggregated_items(tmp_path):
    ev = make_evidence("folder", "wrote", "n.md#L1", "n", "My salary is low; I use Python daily.", None, False, {})
    assert access_rules.is_restricted(ev)


def test_nothing_personal_is_public_without_override():
    """Build every persona WITHOUT overrides: a public item may only rest on public sources (github, x) or on
    notes the owner labelled `cb_access: public` in the source itself."""
    for pid in PERSONA_IDS:
        owner = json.loads((PERSONAS_DIR / pid / "persona.json").read_text())["owner"]
        card, evidence, _ = build_card(owner, persona_sources(pid), overrides=[], generated_at="2026-12-12T12:00:00Z")
        ev = {e.id: e for e in evidence}
        for it in card["items"]:
            if it["access"] != "public":
                continue
            for ref in it["evidence"]:
                e = ev[ref["id"]]
                assert e.public or e.meta.get("cb_access") == "public", (pid, it["title"], e.connector)


def test_overrides_match_and_apply():
    for pid in PERSONA_IDS:
        card = json.loads((PERSONAS_DIR / pid / "card.json").read_text())
        ovs = access_rules.load_overrides(PERSONAS_DIR / pid / "access_overrides.json")
        for ov in ovs:
            hits = [it for it in card["items"] if access_rules.matches(it, ov)]
            assert len(hits) == 1, (pid, ov["match"])          # every review decision still finds its item
            assert hits[0]["access"] == ov["access"]
            if "reveal_on_match" in ov:
                assert hits[0]["reveal_on_match"] is ov["reveal_on_match"]


def test_public_items_from_personal_sources_are_owner_decisions():
    """In the stored cards a public item rests on public sources, on notes labelled public in the source,
    or on an explicit owner override."""
    from contextbridge.builder import build_persona
    for pid in PERSONA_IDS:
        card, evidence, _, _ = build_persona(pid)
        ev = {e.id: e for e in evidence}
        ovs = access_rules.load_overrides(PERSONAS_DIR / pid / "access_overrides.json")
        for it in card["items"]:
            if it["access"] != "public":
                continue
            by_source = all(ev[r["id"]].public or ev[r["id"]].meta.get("cb_access") == "public" for r in it["evidence"])
            by_owner = any(access_rules.matches(it, o) and o["access"] == "public" for o in ovs)
            assert by_source or by_owner, (pid, it["title"])
