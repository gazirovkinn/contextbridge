"""Helpers of the E1 brain tests."""
import hashlib
import json
import shutil
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PERSONAS = PROJECT / "personas"


def build_persona_brain(dest: Path, persona: str, sources_dir: Path | None = None, backend="mock"):
    """Build a brain of a fictional persona from a (possibly modified) copy of its sources."""
    import json
    from contextbridge.brain import Brain
    from contextbridge.brain import sources as src
    owner = json.loads((PERSONAS / persona / "card.json").read_text())["owner"]
    b = Brain.init(dest, persona, "company" if owner["kind"] == "company" else "person", owner["display_name"],
                   backend=backend)
    parts, _ = src.read_persona(sources_dir or PERSONAS / persona / "sources")
    for name, stype, label, docs, selfrep in parts:
        b.ingest(name, stype, f"persona {persona}: {label}", docs, self_reported=selfrep)
    return b


def copy_sources(persona: str, dest: Path) -> Path:
    out = dest / f"{persona}-sources"
    shutil.copytree(PERSONAS / persona / "sources", out)   # copy2 keeps mtimes, so dates match across copies
    return out


def tree_state(folder: Path) -> dict:
    """{relative path: sha256} of every entry (files and dirs) under folder, symlinks included as entries."""
    out = {}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        out[rel] = "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
    return out
