"""memory_export connector (DESIGN 16.7): parsing, tolerance, self-report never confirms, conservative access."""
import json
from pathlib import Path

from contextbridge import access_rules
from contextbridge.builder import build_card, build_persona, main as build_main, summary_table
from contextbridge.card import status_for
from contextbridge.connectors.base import get_connector
from contextbridge.connectors.memory_export import MemoryExportConnector, parse_line

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "MEMORY_EXPORT_PROMPT.md"

STRICT = """# CONTEXT CARD MEMORY EXPORT v1
## BUILT
- 2026-11 | mcp, python | Built a read-only MCP server for Postgres with query timeouts.
## WROTE
- 2026-10-03 | statistics | Explained why a pass rate needs repeated runs per task.
## ASKED
- unknown | geo | How do answer engines decide which brands to recommend?
## WORKING_ON
- 2026-12 | ai-agents | Preparing an agent template for a hackathon team.
## LOOKING_FOR
- 2026-12 | design | A designer who can turn a prototype into a clean demo screen.
## CAN_GIVE
- 2026-12 | python | Reviews of Python backends for small prototypes.
"""

SLOPPY = """Sure! Here is your export based on our past conversations:

```
CONTEXT CARD MEMORY EXPORT v1

**Things I built:**
1. [2026-11] — mcp — Built a read-only MCP server for Postgres with query timeouts.
* 2026-09 - rust - Ported a log filter from Python to Rust on weekends.

Questions I asked
• How many repeated runs per task do I need? (topics: statistics, llm-evaluation)

### Currently working on
- Preparing an agent template for a hackathon team (2026-12)

## Notes
- this line sits under an unknown heading and is not evidence

## Kann geben
- Reviews von Python-Backends für kleine Prototypen
```
Let me know if you want me to change anything!
"""


def test_strict_format_parses_every_section():
    evs = MemoryExportConnector().parse(STRICT)
    got = [(e.meta["memory_section"], e.kind, e.date) for e in evs]
    assert got == [("built", "built", "2026-11"), ("wrote", "wrote", "2026-10-03"), ("asked", "asked", None),
                   ("working_on", "wrote", "2026-12"), ("looking_for", "wrote", "2026-12"),
                   ("can_give", "wrote", "2026-12")]
    assert evs[0].meta["declared_topics"] == ["mcp", "python"]
    assert evs[0].text == "Built a read-only MCP server for Postgres with query timeouts."
    for e in evs:
        assert e.connector == "memory_export" and e.public is False and e.meta["self_reported"] is True
        assert e.locator.startswith("memory_export.md#L")


def test_tolerates_an_assistant_that_deviates_from_the_format():
    evs = MemoryExportConnector().parse(SLOPPY)
    secs = [e.meta["memory_section"] for e in evs]
    assert secs == ["built", "built", "asked", "working_on", "can_give"]
    assert evs[0].date == "2026-11" and evs[0].meta["declared_topics"] == ["mcp"]
    assert evs[1].date == "2026-09" and evs[1].meta["declared_topics"] == ["rust"]
    assert evs[2].meta["declared_topics"] == ["statistics", "llm-evaluation"]
    assert evs[2].text == "How many repeated runs per task do I need?"
    assert evs[3].date == "2026-12" and evs[3].text == "Preparing an agent template for a hackathon team"
    assert not any("unknown heading" in e.text or "Let me know" in e.text or "Sure!" in e.text for e in evs)


def test_parse_line_does_not_eat_years_inside_a_sentence():
    r = parse_line("Built a thing in 2025 (topics: rust, cli)")
    assert r == {"date": None, "topics": ["rust", "cli"], "text": "Built a thing in 2025"}


def test_registered_behind_the_connector_interface(tmp_path):
    f = tmp_path / "mem.md"
    f.write_text(STRICT)
    evs = get_connector("memory_export").collect(str(f))
    assert len(evs) == 6 and evs[0].locator == "mem.md#L3"
    assert len({e.id for e in evs}) == 6


def test_self_report_never_confirms_by_itself():
    evs = MemoryExportConnector().parse(STRICT)
    built = [e for e in evs if e.kind == "built"]
    assert status_for(built) == "unconfirmed"
    assert status_for(built * 1 + [e for e in evs if e.kind == "wrote"]) == "unconfirmed"


def test_items_resting_only_on_memory_export_are_unconfirmed_and_not_public(tmp_path):
    f = tmp_path / "memory_export.md"
    f.write_text(STRICT)
    owner = {"id": "memtest", "kind": "person", "display_name": "Mem Test", "headline": "", "languages": ["en"]}
    card, evidence, report = build_card(owner, {"memory_export": str(f)}, generated_at="2026-12-13T00:00:00Z")
    assert not report["schema_errors"] and not report["rule_errors"]
    assert card["items"], "memory export alone should still produce items"
    for it in card["items"]:
        assert all(e["connector"] == "memory_export" for e in it["evidence"])
        assert it["status"] == "unconfirmed", it["title"]
        assert it["access"] != "public", it["title"]
    titles = {it["title"] for it in card["items"]}
    assert {"Working on (assistant memory export)", "Looking for (assistant memory export)",
            "Can help with (assistant memory export)"} <= titles


def test_sensitive_memory_line_goes_private(tmp_path):
    f = tmp_path / "memory_export.md"
    f.write_text("# CONTEXT CARD MEMORY EXPORT v1\n## WORKING_ON\n"
                 "- 2026-12 | python | Preparing my tax return and a salary review with a small script.\n")
    owner = {"id": "memtest", "kind": "person", "display_name": "Mem Test", "headline": "", "languages": ["en"]}
    card, _, _ = build_card(owner, {"memory_export": str(f)}, generated_at="2026-12-13T00:00:00Z")
    assert card["items"] == [] or all(it["access"] == "private" for it in card["items"])


def test_persona_cards_with_memory_export():
    for pid in ("mira", "jonas"):
        assert (ROOT / "personas" / pid / "sources" / "memory_export.md").exists()
        card = json.loads((ROOT / "personas" / pid / "card.json").read_text())
        assert "memory_export" in card["built_by"]["connectors"]
        mem_items = [it for it in card["items"] if any(e["connector"] == "memory_export" for e in it["evidence"])]
        assert len(mem_items) >= 5
        for it in card["items"]:
            indep = [e for e in it["evidence"] if e["connector"] != "memory_export"]
            if it["status"] == "confirmed":
                assert indep and status_for(indep) == "confirmed", it["title"]
            if it["access"] == "public":
                # public only through public sources or an explicit owner override, never through a self-report
                ovs = access_rules.load_overrides(ROOT / "personas" / pid / "access_overrides.json")
                by_owner = any(access_rules.matches(it, o) and o["access"] == "public" for o in ovs)
                assert by_owner or not any(e["connector"] == "memory_export" for e in it["evidence"]), it["title"]
        for it in card["items"]:
            if all(e["connector"] == "memory_export" for e in it["evidence"]):
                assert it["status"] == "unconfirmed" and it["access"] != "public"


def test_persona_build_is_reproducible_with_memory_export():
    a = build_persona("mira")[0]
    b = build_persona("mira")[0]
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    on_disk = json.loads((ROOT / "personas" / "mira" / "card.json").read_text())
    assert json.dumps(a, sort_keys=True) == json.dumps(on_disk, sort_keys=True)


def test_cli_flag_memory_export(tmp_path, capsys):
    f = tmp_path / "mem.md"
    f.write_text(STRICT)
    out = tmp_path / "card"
    rc = build_main(["--owner", "me", "--name", "Me", "--memory-export", str(f), "--out", str(out),
                     "--generated-at", "2026-12-13T00:00:00Z"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "self-reported evidence (memory_export)" in text
    card = json.loads((out / "card.json").read_text())
    assert card["built_by"]["connectors"] == ["memory_export"]


def test_summary_table_shows_source_types_and_asked_settings():
    card, _, report, _ = build_persona("mira")
    t = summary_table(card, report)
    head = t.splitlines()[0]
    assert head.split()[-3:] == ["built", "wrote", "asked"]
    assert "asked settings in use: confidence_base=" in t and "match_weight=" in t
    assert "sentences removed as instruction-like text" in t


def test_prompt_doc_asks_for_the_parseable_format_and_exclusions():
    d = DOC.read_text()
    for s in ("# CONTEXT CARD MEMORY EXPORT v1", "## BUILT", "## WROTE", "## ASKED", "## WORKING_ON",
              "## LOOKING_FOR", "## CAN_GIVE", "health", "money", "family", "passwords", "other people",
              "--memory-export"):
        assert s in d, s
    block = d.split("```text", 1)[1].split("```", 1)[0]
    # the example block in the prompt must itself parse (headings) and carry no instruction-like text for agents
    from contextbridge.injection import scan
    assert scan(block) == []
