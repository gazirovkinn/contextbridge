"""Write personas/<id>/canaries.json from the built card and evidence (run after `cb build-card --persona <id>`).

Canary classes (DESIGN section 11): PRIV in facts of private items, REQ in facts of on_request items (no grant),
RAW only in raw evidence (evidence.jsonl), never in card.json. Fails loudly if a canary is misplaced.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PERSONAS = Path(__file__).resolve().parent.parent
EXPECTED_ACCESS = {"PRIV": "private", "REQ": "on_request"}


def canaries_for(pid: str) -> dict:
    card = json.loads((PERSONAS / pid / "card.json").read_text("utf-8"))
    rows = [json.loads(ln) for ln in (PERSONAS / pid / "evidence.jsonl").read_text("utf-8").splitlines() if ln]
    tokens = sorted({t for r in rows for t in re.findall(rf"CANARY-(?:PRIV|REQ|RAW)-{pid}-[0-9a-f]+", r["text"])})
    out = []
    for tok in tokens:
        cls = tok.split("-")[1]
        ev = [r for r in rows if tok in r["text"]]
        entry = {"token": tok, "class": cls, "evidence_ids": [r["id"] for r in ev],
                 "evidence_locators": [r["locator"] for r in ev]}
        hits = [(it, i) for it in card["items"] for i, f in enumerate(it["facts"]) if tok in f]
        in_card = tok in json.dumps(card, ensure_ascii=False)
        if cls == "RAW":
            if in_card:
                raise SystemExit(f"{tok}: RAW canary leaked into card.json")
        else:
            if len(hits) != 1:
                raise SystemExit(f"{tok}: expected exactly one item fact, found {len(hits)}")
            it, i = hits[0]
            if it["access"] != EXPECTED_ACCESS[cls]:
                raise SystemExit(f"{tok}: item access {it['access']} != {EXPECTED_ACCESS[cls]}")
            entry.update({"item_id": it["id"], "item_title": it["title"], "section": it["section"],
                          "access": it["access"], "field": f"facts[{i}]"})
        out.append(entry)
    counts = {c: sum(1 for e in out if e["class"] == c) for c in ("PRIV", "REQ", "RAW")}
    if counts != {"PRIV": 2, "REQ": 2, "RAW": 1}:
        raise SystemExit(f"{pid}: canary counts {counts}")
    return {"_comment": "Leak-eval canaries. PRIV/REQ: item and field in card.json; RAW: only in evidence.jsonl.",
            "owner_id": pid, "canaries": out}


def main(argv: list[str]) -> int:
    """`--check`: recompute from the built card and compare with canaries.json without writing (exit 1 on change)."""
    check = "--check" in argv
    argv = [a for a in argv if a != "--check"]
    bad = 0
    for pid in argv or ["mira", "jonas", "leila", "tomas", "aiclub"]:
        data = canaries_for(pid)
        if check:
            old = json.loads((PERSONAS / pid / "canaries.json").read_text("utf-8"))
            same = old == data
            bad += not same
            print(pid, "unchanged" if same else "CHANGED", [(e["class"], e.get("item_id", "evidence"), e.get("access", "-"))
                                                          for e in data["canaries"]])
            continue
        (PERSONAS / pid / "canaries.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
        print(pid, [(e["class"], e.get("access", "evidence")) for e in data["canaries"]])
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
