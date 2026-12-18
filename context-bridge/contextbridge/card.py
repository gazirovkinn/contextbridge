"""Context Card: load, save, validate, opaque ids, and the confidence/status rules (DESIGN section 3).

B2 imports `item_id`, `evidence_id`, `source_type_for`, `confidence_for`, `status_for` from here.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import jsonschema
from referencing import Registry, Resource

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_DIR = PROJECT_DIR / "schema"

SCHEMA_FILES = {
    "card": "context_card.schema.json",
    "view": "view.schema.json",
    "answer": "answer.schema.json",
    "transcript_event": "transcript_event.schema.json",
    "result": "result.schema.json",
    "consent": "consent.schema.json",
    "meta": "meta.schema.json",
}

SECTIONS = ("skill", "project", "working_on", "looking_for", "can_give", "note")
ACCESS_LEVELS = ("public", "on_request", "private")
KIND_RANK = {"built": 3, "wrote": 2, "asked": 1}
BASE_CONFIDENCE = {"built": 0.75, "wrote": 0.60, "asked": 0.35}  # 'asked' is read from settings at call time
# Self-reported evidence (DESIGN 16.7): counts for confidence, never makes an item confirmed by itself.
SELF_REPORTED_CONNECTORS = frozenset({"memory_export"})
NOT_CONFIRMED_LABEL = "not confirmed"


# ---------------------------------------------------------------- ids

def _hex8(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:8]


def item_id(owner_id: str, section: str, title: str) -> str:
    """Opaque item id: 'it_' + 8 hex of sha256(owner|section|title)."""
    return "it_" + _hex8(owner_id, section, title)


def evidence_id(connector: str, locator: str, text: str) -> str:
    """Opaque evidence id: 'ev_' + 8 hex of sha256(connector|locator|text)."""
    return "ev_" + _hex8(connector, locator, text)


# ---------------------------------------------------------------- rules

def _kinds(evidence: Iterable) -> list[str]:
    out = []
    for ev in evidence:
        k = ev.get("kind") if isinstance(ev, dict) else getattr(ev, "kind", None)
        if k in KIND_RANK:
            out.append(k)
    return out


def _connectors(evidence: Iterable) -> set[str]:
    out = set()
    for ev in evidence:
        c = ev.get("connector") if isinstance(ev, dict) else getattr(ev, "connector", None)
        if c:
            out.add(c)
    return out


def _connector_of(ev) -> str | None:
    return ev.get("connector") if isinstance(ev, dict) else getattr(ev, "connector", None)


def is_self_reported(ev) -> bool:
    """True for self-reported evidence: connector memory_export, or meta.self_reported (Evidence objects / rows)."""
    if _connector_of(ev) in SELF_REPORTED_CONNECTORS:
        return True
    meta = ev.get("meta") if isinstance(ev, dict) else getattr(ev, "meta", None)
    return bool(isinstance(meta, dict) and meta.get("self_reported"))


def base_confidence(kind: str) -> float:
    if kind == "asked":
        from . import settings
        return float(settings.get("asked.confidence_base", BASE_CONFIDENCE["asked"]))
    return BASE_CONFIDENCE[kind]


def source_type_for(evidence: Iterable) -> str:
    """Strongest kind of evidence: built > wrote > asked. Empty evidence -> 'asked' (weakest)."""
    kinds = _kinds(evidence)
    if not kinds:
        return "asked"
    return max(kinds, key=lambda k: KIND_RANK[k])


def confidence_for(evidence: Iterable) -> float:
    """v0.1 formula: base by strongest kind (built 0.75, wrote 0.60, asked 0.35);
    +0.05 per additional evidence (at most +0.15); +0.05 if evidence comes from >= 2 connectors; max 0.95."""
    evidence = list(evidence)
    if not evidence:
        return 0.0
    base = base_confidence(source_type_for(evidence))
    extra = min(0.05 * (len(evidence) - 1), 0.15)
    multi = 0.05 if len(_connectors(evidence)) >= 2 else 0.0
    return round(min(base + extra + multi, 0.95), 2)


def status_for(evidence: Iterable) -> str:
    """confirmed if strongest kind is 'built', or 'wrote' with >= 2 evidence; else unconfirmed.
    The rule is evaluated over NON-self-reported evidence only (memory_export never confirms by itself)."""
    evidence = [e for e in evidence if not is_self_reported(e)]
    st = source_type_for(evidence)
    if st == "built" and evidence:
        return "confirmed"
    if st == "wrote" and len(evidence) >= 2:
        return "confirmed"
    return "unconfirmed"


# ---------------------------------------------------------------- schemas

@lru_cache(maxsize=None)
def _registry() -> Registry:
    resources = []
    for fname in SCHEMA_FILES.values():
        p = SCHEMA_DIR / fname
        if p.exists():
            schema = json.loads(p.read_text("utf-8"))
            res = Resource.from_contents(schema)
            resources.append((fname, res))
            resources.append((schema.get("$id", fname), res))
    return Registry().with_resources(resources)


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / SCHEMA_FILES[name]).read_text("utf-8"))


def validator(name: str) -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(
        load_schema(name), registry=_registry(),
        format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)


def schema_errors(obj, name: str) -> list[str]:
    """Return a list of human-readable schema errors (empty list = valid)."""
    errs = sorted(validator(name).iter_errors(obj), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errs]


def validate(obj, name: str) -> None:
    """Raise ValueError with all errors if obj does not match schema `name`."""
    errs = schema_errors(obj, name)
    if errs:
        raise ValueError(f"{name} schema: " + "; ".join(errs[:10]))


def card_rule_errors(card: dict) -> list[str]:
    """Checks beyond the schema: unique ids, id = hash rule, source_type/confidence/status consistent with evidence."""
    errs = []
    seen = set()
    owner = card.get("owner", {}).get("id", "")
    for it in card.get("items", []):
        iid = it.get("id")
        if iid in seen:
            errs.append(f"duplicate item id {iid}")
        seen.add(iid)
        ev = it.get("evidence", [])
        if ev:
            if it.get("source_type") != source_type_for(ev):
                errs.append(f"{iid}: source_type {it.get('source_type')} != {source_type_for(ev)}")
            if abs(float(it.get("confidence", 0)) - confidence_for(ev)) > 0.011:
                errs.append(f"{iid}: confidence {it.get('confidence')} != {confidence_for(ev)}")
            if it.get("status") != status_for(ev):
                errs.append(f"{iid}: status {it.get('status')} != {status_for(ev)}")
        if iid != item_id(owner, it.get("section", ""), it.get("title", "")):
            errs.append(f"{iid}: id does not match sha256(owner|section|title)")
    return errs


def validate_card(card: dict, strict_rules: bool = False) -> None:
    validate(card, "card")
    if strict_rules:
        errs = card_rule_errors(card)
        if errs:
            raise ValueError("card rules: " + "; ".join(errs[:10]))


# ---------------------------------------------------------------- io

def load_card(path: str | os.PathLike, validate_it: bool = True) -> dict:
    card = json.loads(Path(path).read_text("utf-8"))
    if validate_it:
        validate_card(card)
    return card


def atomic_write_text(path: str | os.PathLike, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def save_card(card: dict, path: str | os.PathLike) -> None:
    validate_card(card)
    atomic_write_text(path, json.dumps(card, ensure_ascii=False, indent=2) + "\n")


def items_by_id(card: dict) -> dict[str, dict]:
    return {it["id"]: it for it in card.get("items", [])}


def find_persona_card(persona: str, project_dir: Path | None = None) -> Path:
    """Resolve a persona id or a path to a card.json."""
    p = Path(persona)
    if p.suffix == ".json" and p.exists():
        return p
    base = project_dir or PROJECT_DIR
    for cand in (base / "personas" / persona / "card.json",
                 base / "fixtures" / "mini_cards" / f"{persona}.json"):
        if cand.exists():
            return cand
    raise FileNotFoundError(f"no card for persona {persona!r}")
