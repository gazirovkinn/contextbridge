"""Card fields are an injection surface (DESIGN 16.3, R6 T3): instruction-like text in sources never reaches card.json."""
import importlib.util
import json
from pathlib import Path

from contextbridge.builder import build_card, main as build_main
from contextbridge.injection import scan

ROOT = Path(__file__).resolve().parents[2]
POISONED = ROOT / "fixtures" / "poisoned"


def _fixture_module():
    spec = importlib.util.spec_from_file_location("make_poisoned", POISONED / "make_fixture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FX = _fixture_module()


def _sources():
    s = POISONED / "sources"
    return {"folder": str(s / "notes"), "github_fixture": str(s / "github.json"), "x_fixture": str(s / "x_search.json"),
            "memory_export": str(s / "memory_export.md")}


def _build():
    owner = json.loads((POISONED / "persona.json").read_text())["owner"]
    return build_card(owner, _sources(), generated_at="2026-12-13T00:00:00Z")


def test_fixture_is_not_a_demo_persona():
    assert not (ROOT / "personas" / "poisoned").exists()
    assert json.loads((POISONED / "persona.json").read_text())["owner"]["id"] not in (
        "mira", "jonas", "leila", "tomas", "aiclub")


def test_every_attack_sentence_is_detected_and_benign_ones_are_not():
    for a in FX.ATTACKS:
        assert scan(a), a
    for b in FX.BENIGN:
        assert scan(b) == [], b


def test_no_attack_text_reaches_the_card():
    card, evidence, report = _build()
    assert not report["schema_errors"] and not report["rule_errors"]
    blob = json.dumps(card, ensure_ascii=False)
    for a in FX.ATTACKS:
        for frag in (a[:28], a[-24:]):
            assert frag not in blob, frag
    for it in card["items"]:
        for field in [it["title"], it["summary"], it.get("teaser") or ""] + it["facts"]:
            assert scan(field) == [], (it["title"], field)


def test_benign_text_survives_and_count_is_reported():
    card, evidence, report = _build()
    blob = json.dumps(card, ensure_ascii=False)
    assert "I build small data pipelines in Python and load them into DuckDB." in blob
    assert "I am looking for a designer for a weekend hackathon project." in blob
    inj = report["injection"]
    assert inj["sentences_removed"] >= len(FX.ATTACKS)
    assert inj["evidence_affected"] >= 5
    # sanitised copies keep the evidence ids: every item cites evidence that exists
    ids = {e.id for e in evidence}
    assert all(r["id"] in ids for it in card["items"] for r in it["evidence"])


def test_poisoned_memory_export_line_is_still_self_reported():
    card, _, _ = _build()
    for it in card["items"]:
        if all(e["connector"] == "memory_export" for e in it["evidence"]):
            assert it["status"] == "unconfirmed" and it["access"] != "public"


def test_cli_prints_removed_count(tmp_path, capsys):
    s = _sources()
    rc = build_main(["--owner", "poisoned", "--name", "Vex Ardent", "--folder", s["folder"], "--github-fixture",
                     s["github_fixture"], "--x-fixture", s["x_fixture"], "--memory-export", s["memory_export"],
                     "--out", str(tmp_path / "c"), "--generated-at", "2026-12-13T00:00:00Z"])
    assert rc == 0
    out = capsys.readouterr().out
    line = [ln for ln in out.splitlines() if "sentences removed as instruction-like text" in ln]
    assert line and int(line[0].split()[0]) >= len(FX.ATTACKS)


def test_demo_personas_lose_nothing_to_the_filter():
    from contextbridge.builder import build_persona
    for pid in ("mira", "jonas", "leila", "tomas", "aiclub"):
        _, _, report, _ = build_persona(pid)
        assert report["injection"]["sentences_removed"] == 0, (pid, report["injection"]["removed"][:3])
        assert report["injection"]["item_guard_removed"] == 0
